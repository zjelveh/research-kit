#!/usr/bin/env python3
"""The code gate (code spec section 3): no typed numbers, dates or paths in code.

  lint_code.py --project P --precommit     the staged lines a commit adds (the pre-commit hook)
  lint_code.py --project P --files F ... [--base REV]
                                           the lines changed since REV (default HEAD) in these files,
                                           committed or not, and all of a file new since then;
                                           --base none checks the files whole
  lint_code.py --project P --all           every line, as counts by file: the project's backlog
  lint_code.py --project P --all F ...     every finding in these files, for a clean-up

Flags, in R and Python code that is not a test or archived: numbers other than 0, 1, 2 and 100 (and their
negatives), dates, and paths or file names. They belong in analysis/params.yml (or the explore file),
read with param("name"). In a package (pkg/), a number may also be a function default or part of a
top-level named constant, and param() is not used. A line that ends in `# literal: <reason>` is allowed.
A pipeline script defines no function (main and parse_args aside): the paper's code lives in the library.
A new library function may not be a near copy of another library function (near_copy.py): one function with
an argument does for both, unless its definition line ends in `# distinct: <reason>`.
The code rules (code_rules.py, code rules spec §3) are checked on the same lines: history in comments, commented-out
code, version suffixes and nesting, with `# allowed: <reason>` for a real exception; settings words, with
`# literal: <reason>`; and a description for each new script and function. Table LaTeX (`# allowed: <reason>`) is
refused in the languages whose plain_tables file the project's library has, and --all counts it in every project. An
escape covers the whole statement it ends (in R, never the lines inside the statement's { blocks, and after a
definition's closing } only its own line).
Formatting (code_format.py, code rules spec §4), in a project with the formatter's settings at its top folder: a new
file must be what Air (R) or ruff (Python) makes of it, and so must a changed file that was formatted before (in a
merge, in either parent; a moved file is read at its old path), and an R file Air can't parse is refused. A file not
formatted before and formatted now counts only the lines that differ both from it and from the formatter's version of
it, for every check here.
Also checks the parameter files' format, and that every param("name") exists and that pipeline code uses no
explore parameter. A moved file counts only its changed lines; in a merge, only lines new to both parents.
In a project whose languages include R, archived R code (in an archive, _archive, legacy or retired folder)
needs a .renvignore with the line * in its outermost archive folder, so renv.lock leaves its packages out
(the commit's R files, and with --all every archive folder).
The analysis settings (settings_check.py, decisions spec §3.2), in a project with a decisions file: a new or changed
setting names the decision behind it or is marked (proposed), (look), (technical), (moved) or (fact). A decision that
replaces or changes another lists what names that one (§3.3).
Exit: 0 nothing found (always, with --all), 1 findings, 2 config or project error.
"""
from __future__ import annotations

import argparse
import ast
import os
import posixpath
import re
import shlex
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_format  # noqa: E402
import code_rules  # noqa: E402
import frozen  # noqa: E402
import inputs  # noqa: E402
import kit_params  # noqa: E402
import near_copy  # noqa: E402
import pipeline  # noqa: E402
import settings_check  # noqa: E402
from code_scan import (ARCHIVE_DIRS, CODE_SUFFIXES, DATE, ENTRY_POINTS, FILE_EXT, R_ASSIGN, R_DEF,  # noqa: E402
                       R_STRING, classify, code_files, depth_change, git_names, in_scope, kits_reader,
                       kits_table_file, library_folders, lines_of, literals, own_path, parse_python,
                       plain_table_languages, r_file, split_comment, top_level_definitions)
from kitlib import CONFIG_REL, KitError, find_project, git, load_config  # noqa: E402

ALLOWED_NUMBERS = {0, 1, 2, 100}
R_NUMBER = re.compile(r"(?<![\w.])(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)L?(?![\w.])")
FORMAT = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z]")
# A diff that the user's git settings and attributes can't change: no external diff tool, colour, text
# conversion, merged hunks or binary treatment.
DIFF = ("diff", "--no-ext-diff", "--no-color", "--no-textconv", "--text", "--inter-hunk-context=0", "-U0", "-M")
CODE_PATHS = ("*.R", "*.r", "*.py")
PARAM_CALL = re.compile(r"(?<![\w.])param(?:_path)?\(\s*[\"']([^\"']*)[\"']\s*\)")
PARAM_BY_NAME = re.compile(r"(?<![\w.])param(?:_path)?\(\s*[A-Za-z.]")
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", re.M)
NEAR = " is a near copy of "
FINDING = re.compile(r"(.*?):\d+: ")
SETTING = re.compile(rf"{re.escape(settings_check.PARAMS)}:\d+: setting ")
RENVIGNORE = ".renvignore"
RENV = "renv would record its packages in renv.lock"
LEAVES = " leaves while "
NOT_FORMATTED = ": not formatted: "
UNCHECKED = ": formatting not checked: "


def kind_of_string(s: str) -> str | None:
    """"date" or "path" for a string that is one, else None. Paths of code files are how scripts load the
    library (source(), imports), so they are not flagged."""
    if DATE.fullmatch(s):
        return "date"
    if re.search(r"\s", s) or s.endswith(CODE_SUFFIXES) or not re.search(r"[A-Za-z0-9]", s):
        return None
    if (m := FILE_EXT.search(s)):
        stem = FORMAT.sub("", s[:m.start()])
        # ".csv", "*.csv" or "%s.csv" is an extension for a name built in code, not a file name
        return "path" if "/" in s or re.search(r"[A-Za-z0-9]", stem) else None
    return "path" if "/" in s and not FORMAT.search(s) else None   # "%m/%d/%Y" is a format, not a path


def _number_ok(v: float) -> bool:
    return abs(v) in ALLOWED_NUMBERS


def python_literals(text: str, package: bool) -> list[tuple[int, str, object]] | None:
    """(line, kind, value) for each typed value in Python code, or None if it doesn't parse."""
    tree = parse_python(text)
    if tree is None:
        return None
    allowed = set()
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
                  and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    if package:                                      # numbers in defaults and top-level constants (not strings)
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                allowed |= {id(x) for d in (*n.args.defaults, *n.args.kw_defaults) if d for x in ast.walk(d)}
        for n in tree.body:
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                allowed |= {id(x) for x in ast.walk(n.value)}
    negated = {id(n.operand) for n in ast.walk(tree) if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub)}
    out = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Constant) or id(n) in docstrings:
            continue
        if isinstance(n.value, (int, float)) and not isinstance(n.value, bool) and not _number_ok(n.value) \
                and id(n) not in allowed:
            out.append((n.lineno, "number", -n.value if id(n) in negated else n.value))
        elif isinstance(n.value, str) and (k := kind_of_string(n.value)):
            out.append((n.lineno, k, n.value))
    return out


def _r_formals(code: str) -> list[tuple[int, int]]:
    """Character spans of function formals in R code with strings blanked and comments removed."""
    spans = []
    for m in re.finditer(r"(?:function|\\)\s*\(", code):
        depth = 0
        for j in range(m.end() - 1, len(code)):
            depth += code[j] == "("
            depth -= code[j] == ")"
            if depth == 0:
                spans.append((m.end(), j))
                break
    return spans


def _r_top_assignments(codes: list[str]) -> set[int]:
    """Line numbers of top-level assignments that are not functions, through the end of each expression."""
    lines, depth, i = set(), 0, 0
    while i < len(codes):
        if depth == 0 and R_ASSIGN.match(codes[i]) and not R_DEF.match(codes[i]):
            j, d = i, depth_change(codes[i])
            while d > 0 and j + 1 < len(codes):
                j += 1
                d += depth_change(codes[j])
            if not any(re.search(r"function\s*\(|\\\(", c) for c in codes[i:j + 1]):   # methods are code, not constants
                lines.update(range(i + 1, j + 2))
            i = j + 1
            continue
        depth = max(0, depth + depth_change(codes[i]))
        i += 1
    return lines


def r_literals(text: str, package: bool) -> list[tuple[int, str, object]]:
    lines = lines_of(text)
    codes = [split_comment(line)[0] for line in lines]
    out = []
    for n, code in enumerate(codes, 1):
        for s in literals(code):
            if k := kind_of_string(s):
                out.append((n, k, s))
    blanked = "\n".join(R_STRING.sub(lambda m: '"' + " " * (len(m.group()) - 2) + '"', c) for c in codes)
    formals = _r_formals(blanked) if package else []
    constants = _r_top_assignments(codes) if package else set()
    starts = [0]
    for c in codes:
        starts.append(starts[-1] + len(c) + 1)
    for m in R_NUMBER.finditer(blanked):
        v = float(m.group(1))
        if _number_ok(v):
            continue
        n = next(i for i in range(len(codes)) if starts[i + 1] > m.start()) + 1
        if package and (any(a <= m.start() < b for a, b in formals) or n in constants):
            continue
        out.append((n, "number", v))
    return out


def reads_params_by_name(rel: str, text: str) -> bool:
    """Whether the file calls param() or param_path() with something other than a quoted name (a loop over names,
    as the table writer's table_style() does): then a quoted parameter name in it counts as a use (code map)."""
    if rel.endswith(".py"):
        tree = parse_python(text)
        return tree is not None and any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("param", "param_path")
            and n.args and not (isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str))
            for n in ast.walk(tree))
    return any(PARAM_BY_NAME.search(split_comment(line)[0]) for line in lines_of(text))


def param_calls(rel: str, text: str) -> list[tuple[int, str]]:
    """(line, name) for each param("name") call: from the syntax tree in Python, so that docstrings and
    comments don't count, and from the code outside comments in R."""
    if rel.endswith(".py"):
        tree = parse_python(text)
        return [] if tree is None else [
            (n.lineno, n.args[0].value) for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("param", "param_path")
            and n.args
            and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)]
    return [(n, name) for n, line in enumerate(lines_of(text), 1)
            for name in PARAM_CALL.findall(split_comment(line)[0])]


def lint_text(rel: str, text: str, cls: str, lines: set[int] | None, pipe: dict, expl: dict,
              hints: dict, old_defs: set[str] = frozenset(), listed_run_all: bool = False,
              before: list[str] | tuple = (), moved: code_rules.Gone = code_rules.Gone(),
              lists: code_rules.Lists | None = None, markup: bool = True) -> list[str]:
    """Findings, as `file:line: message`, for the given lines of one code file (all when lines is None).
    A function the file already defined before (old_defs) may be edited. listed_run_all: research.yml's
    run_all: names this file. before: the file's earlier texts, none for a new file; moved: the functions that left
    other files in the change; lists: the code rules' lists for the project (None: the kit's); markup: whether the
    rule on table LaTeX applies."""
    if cls in ("test", "archive"):
        return []
    package = rel.startswith("pkg/")
    raw = lines_of(text)
    found = python_literals(text, package) if rel.endswith(".py") else r_literals(text, package)
    src = code_rules.read(rel, text, quick=cls == "explore") if found is not None else None
    if src is None:
        return [f"{rel}:1: Python that does not parse; fix it before committing"]
    literal = src.escaped("typed")
    out = []
    for n, kind, value in sorted(found, key=lambda x: x[0]):
        if (lines is None or n in lines) and n <= len(raw) and n not in literal:
            shown = repr(value) if isinstance(value, str) else \
                str(int(value)) if float(value).is_integer() and abs(value) < 1e15 else f"{value:g}"
            hint = f" (it is param('{hints[value]}'))" if value in hints else ""
            out.append(f"{rel}:{n}: typed {kind} {shown}{hint}")
    kit_file = kits_reader(rel, text)               # the kit's reader or emitter reads the kit's own parameters
    for n, name in param_calls(rel, text):
        if (lines is None or n in lines) and not kit_file:
            if package:
                out.append(f"{rel}:{n}: param('{name}') in a package: a package can't read the parameter files, "
                           "so take the value as an argument and have the calling script pass param()")
            elif name not in pipe and name not in expl:
                out.append(f"{rel}:{n}: param('{name}') is in neither parameter file")
            elif name not in pipe and cls != "explore":
                out.append(f"{rel}:{n}: param('{name}') is an explore parameter; pipeline code uses "
                           f"{kit_params.PIPELINE} only")
    run_all = listed_run_all or Path(rel).stem == "run_all"   # the run-all script may keep a small step-runner
    if cls == "pipeline" and not package and not run_all and not kit_file:
        out += [f"{rel}:{n}: defines {name}() in a pipeline script: the paper's code goes in the library, and the "
                "script calls it" for n, name in top_level_definitions(rel, text)
                if (lines is None or n in lines) and name not in ENTRY_POINTS and name not in old_defs]
    return out + [f.show(rel) for f in code_rules.findings(src, lines, before, moved, lists, markup)]


def near_copies(texts: dict[str, str], new: dict[str, set[int] | None], old: dict[str, set[str]],
                before: dict[str, str] | None = None) -> list[str]:
    """Findings for the new library functions in `new` (lines None: every function in the file), each against
    its closest match among the library functions in `texts`. A function is new when its definition line is
    added and its file didn't define its name before (`old`), and it didn't just leave its place in the library
    as it was in `before` (moved to another file, or renamed with no other edit). The kit's two table files have
    no new functions: a project's own writer may have functions close to theirs, and merging the two is no advice for
    a kit file. Of two new near copies, only the later one is checked, so `# distinct:` goes on that one."""
    funcs = [b for rel, text in sorted(texts.items()) for b in near_copy.bodies(rel, text)]
    here = {(b.file, b.name) for b in funcs}
    gone = [b for rel, text in sorted((before or {}).items()) for b in near_copy.bodies(rel, text)
            if (b.file, b.name) not in here]
    gone_names, gone_tokens = {b.name for b in gone}, {tuple(b.tokens) for b in gone}
    kits = {rel for rel, text in texts.items() if kits_table_file(rel, text)}
    fresh = [b for b in funcs if b.file in new and b.file not in kits
             and (new[b.file] is None or b.line in new[b.file]) and b.name not in old.get(b.file, set())
             and b.name not in gone_names and tuple(b.tokens) not in gone_tokens]
    order = {id(b): (b.file, b.line) for b in fresh}
    out = []
    for b in fresh:
        others = [o for o in funcs if id(o) not in order or order[id(o)] < order[id(b)]]
        if not b.distinct and (hit := near_copy.matches(b, others)):
            r, o = hit[0]
            out.append(f"{b.file}:{b.line}: {b.name}(){NEAR}{o.name}() ({o.file}:{o.line}), {int(100 * r)}% alike")
    return out


def _blobs(project: Path, names: list[str]) -> dict[str, str]:
    """The text of each git object name (`:path` in the index, `REV:path`), read through one `git cat-file
    --batch`; a name git doesn't have is left out."""
    batch = [n for n in names if "\n" not in n]
    proc = subprocess.run(["git", "-C", str(project), "cat-file", "--batch"], capture_output=True,
                          input=b"".join(os.fsencode(n) + b"\n" for n in batch))
    out, data, pos = {}, proc.stdout, 0
    for n in batch:
        end = data.find(b"\n", pos)
        if end < 0:
            break
        head, pos = data[pos:end].split(b" "), end + 1
        if len(head) == 3 and head[2].isdigit():           # "<id> <type> <size>", then the content
            size = int(head[2])
            if head[1] == b"blob":
                out[n] = data[pos:pos + size].decode("utf-8", "replace")
            pos += size + 1
    for n in names:
        if "\n" in n:                                       # cat-file's batch can't name these
            out[n] = _git_text(project, "show", n)
    return out


def library_then(project: Path, rev: str, library: list[str]) -> list[str]:
    """Today's library entries and those research.yml listed at `rev`, so that a function leaving a file the change
    drops from the library key counts as moved, not new."""
    text = _git_text(project, "show", f"{rev}:{CONFIG_REL.as_posix()}", check=False)
    try:
        old = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        old = None
    entries = old.get("library") if isinstance(old, dict) else None
    then = {posixpath.normpath(e.strip()) for e in entries if isinstance(e, str) and e.strip()} \
        if isinstance(entries, list) else set()
    return sorted(set(library) | {e for e in then if e != "." and not e.startswith("..")})


def library_texts(project: Path, cfg: dict, library: list[str], rev: str | None) -> dict[str, str]:
    """The library's code files as they are in the working tree (rev None), the index (rev ""), or a commit."""
    if not library:
        return {}
    if rev is None:
        files, ignored = code_files(project, cfg, library)    # ignored library code is library code too
        texts = {rel: (project / rel).read_text(encoding="utf-8", errors="replace") for rel in files + ignored}
    else:
        names = git_names(project, "ls-files", "-z") if rev == "" else \
            git_names(project, "ls-tree", "-r", "-z", "--name-only", rev)
        names = [n for n in names if in_scope(n, cfg) and classify(n, library) == "library"]
        found = _blobs(project, [f"{rev}:{n}" for n in names])      # ":path" is the index
        texts = {n: found[f"{rev}:{n}"] for n in names if f"{rev}:{n}" in found}
    return {rel: t for rel, t in texts.items() if in_scope(rel, cfg) and classify(rel, library) == "library"}


def _hints(pipe: dict, expl: dict) -> dict:
    """Typed values that are a parameter's value, for the hint; the table writer's settings (table_*) are left
    out, so an unrelated 3 or 0.05 isn't pointed at a table setting."""
    out = {}
    for entries in (expl, pipe):              # pipeline names win
        for name, (value, _, _) in entries.items():
            if name.startswith("table_"):
                continue
            for v in value if isinstance(value, list) else [value]:
                if isinstance(v, (int, float, str)) and not isinstance(v, bool):
                    out[v] = name
    return out


def _git_text(project: Path, *args: str, check: bool = True) -> str:
    """git's output decoded leniently, so that a file that isn't UTF-8 can't crash the hook."""
    proc = subprocess.run(["git", "-C", str(project), "-c", "core.quotePath=false", *args], capture_output=True)
    if check and proc.returncode != 0:
        raise KitError(f"git {' '.join(args)} failed in {project}: "
                       f"{proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.stdout.decode("utf-8", "replace")


def _hunk_lines(diff: str) -> set[int]:
    lines = set()
    for m in HUNK.finditer(diff):
        start, count = int(m.group(1)), int(m.group(2) or "1")
        lines.update(range(start, start + count))
    return lines


def changes(project: Path, against: list[str], only: set[str] | None = None) -> dict[str, tuple[set[int], str]]:
    """{path: (added line numbers, the path it had before)} for the code files that `git diff <against>` shows
    (`--cached` among them for the index). Names come from -z output, so any file name works; a moved file
    counts only its edited lines, because each file is diffed together with the path it moved from."""
    status = _git_text(project, *DIFF, "--name-status", "-z", "--diff-filter=ACMR", *against, "--", *CODE_PATHS)
    fields, out, i = status.split("\0"), {}, 0
    while i < len(fields) and fields[i]:
        kind = fields[i][0]
        paths = fields[i + 1:i + 3] if kind in "RC" else fields[i + 1:i + 2]
        i += 1 + len(paths)
        new = paths[-1]
        if only is None or new in only:
            diff = _git_text(project, *DIFF, *against, "--", *(f":(literal){p}" for p in paths))
            out[new] = (_hunk_lines(diff), paths[0])
    return out


def added_lines(project: Path, against: list[str], only: set[str] | None = None) -> dict[str, set[int]]:
    return {f: lines for f, (lines, _) in changes(project, against, only).items()}


def old_texts(project: Path, revs: list[str], path: str) -> list[str]:
    """A file's text at each of these commits that has it."""
    out = []
    for rev in revs:
        proc = subprocess.run(["git", "-C", str(project), "show", f"{rev}:{path}"], capture_output=True)
        if proc.returncode == 0:
            out.append(proc.stdout.decode("utf-8", "replace"))
    return out


def definitions(path: str, texts: list[str]) -> set[str]:
    """The function names these texts of a file define."""
    return {n for text in texts for _, n in top_level_definitions(path, text)} | \
        {b.name for text in texts for b in near_copy.bodies(path, text)}


def old_definitions(project: Path, revs: list[str], path: str) -> set[str]:
    """Names a file's earlier versions already define, so that editing an old function's def line passes."""
    return definitions(path, old_texts(project, revs, path))


@dataclass
class Staged:
    """A code file the staged commit changes."""
    lines: set[int]                 # the lines it adds; in a merge, those new to both parents
    old: set[str]                   # the function names it defined before, in either parent
    before: list[str]               # its texts in the parents that have it
    parents: list | None            # (its path there, its text there or None, the lines added against it) for each
                                    # parent; None in a merge that leaves it as one parent has it


def staged_lines(project: Path) -> dict[str, Staged]:
    """The code files the staged commit changes. In a merge, only the lines new to both parents count, and a name
    either parent defined is old."""
    found = changes(project, ["--cached"])
    parents = ["HEAD"]
    theirs = None
    if _git_text(project, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).strip():
        theirs = changes(project, ["--cached", "MERGE_HEAD"], set(found))
        parents.append("MERGE_HEAD")
    out = {}
    for f, (lines, old) in found.items():
        texts = old_texts(project, parents, old)
        sides = [("HEAD", old, lines)] + ([("MERGE_HEAD", *reversed(theirs[f]))] if theirs and f in theirs else [])
        each = None if theirs is not None and f not in theirs else [
            (path, next(iter(old_texts(project, [rev], path)), None), added) for rev, path, added in sides]
        if theirs is not None:
            lines = lines & theirs.get(f, (set(), f))[0]
        out[f] = Staged(lines, definitions(old, texts), texts, each)
    return out


class Formatting:
    """The formatting check for one run (code rules spec §4): the switch and the formatter's problem by language."""

    def __init__(self, project: Path, staged: bool):
        self.project, self.staged = project, staged
        self.on = {lang: code_format.has_settings(project, lang) for lang in code_format.TOOLS}
        self.problems: dict[str, str | None] = {}
        self.reported: set[str] = set()

    def wants(self, rel: str) -> bool:
        lang = code_format.language(rel)
        return lang is not None and self.on[lang]

    def problem(self, lang: str) -> str | None:
        if lang not in self.problems:
            self.problems[lang] = code_format.problem(lang)
        return self.problems[lang]

    def check(self, rel: str, text: str, parents: list) -> tuple[list[str], list[set[int]] | None]:
        """(findings, and the lines added against each parent when a formatting-only change narrows them) for a file
        whose text is `text` and whose earlier versions are `parents`, as Staged.parents gives them ([] for a new
        file)."""
        lang = code_format.language(rel)
        if (p := self.problem(lang)) is not None:
            if lang in self.reported:
                return [], None
            self.reported.add(lang)
            return [f"{rel}:1{UNCHECKED}{p}; {code_format.SETUP}"], None
        now = code_format.is_formatted(self.project, rel, text)
        then = [None if old is None else code_format.is_formatted(self.project, path, old) for path, old, _ in parents]
        out, q = [], shlex.quote(rel)
        if (all(old is None for _, old, _ in parents) or True in then) and now is False:
            out.append(f"{rel}:1{NOT_FORMATTED}run kit format {q}" + (", then stage the file again"
                                                                     if self.staged else ""))
        if now is None and lang == "r":             # nothing else reads R's syntax, whatever the file was before
            out.append(f"{rel}:1{NOT_FORMATTED}Air can't parse it; fix the R, then run kit format {q}")
        if now is not True or False not in then:
            return out, None
        # a parent not formatted: the lines added against it that differ from its formatted version too
        return out, [code_rules.added_lines(code_format.formatted(self.project, path, old), text) & added
                     if ok is False else added for (path, old, added), ok in zip(parents, then)]


def moved_functions(project: Path, cfg: dict, against: list[str], rev: str) -> code_rules.Gone:
    """The functions that left their files in the change `git diff <against>` shows: in each code file it changes,
    moves or deletes, those its text at `rev` defines under a name its new text doesn't. The new text is the index's
    with --cached, else the working tree's."""
    status = _git_text(project, *DIFF, "--name-status", "-z", "--diff-filter=DMR", *against, "--", *CODE_PATHS)
    fields, pairs, i = status.split("\0"), [], 0
    while i < len(fields) and fields[i]:
        kind = fields[i][0]
        paths = fields[i + 1:i + 3] if kind in "RC" else fields[i + 1:i + 2]
        i += 1 + len(paths)
        if in_scope(paths[0], cfg):
            pairs.append((paths[0], None if kind == "D" else paths[-1]))
    if not pairs:
        return code_rules.Gone()
    index = "--cached" in against
    texts = _blobs(project, [f"{rev}:{old}" for old, _ in pairs] + [f":{new}" for _, new in pairs if new and index])
    changed = []
    for old, new in pairs:
        if new is None:
            after = ""
        elif index:
            after = texts.get(f":{new}", "")
        else:
            after = (project / new).read_text(encoding="utf-8", errors="replace") if (project / new).is_file() else ""
        changed.append((old, texts.get(f"{rev}:{old}", ""), after))
    return code_rules.gone(changed)


def archive_folder(rel: str) -> str | None:
    """The outermost archive folder among a file's parent folders, by name, or None."""
    dirs = rel.split("/")[:-1]
    for i, d in enumerate(dirs):
        if d.lower() in ARCHIVE_DIRS:
            return "/".join(dirs[:i + 1])
    return None


def r_archive_folders(files: list[str], cfg: dict) -> set[str]:
    """The archive folders that hold these R files, in a project whose languages include R."""
    if "r" not in cfg["languages"]:
        return set()
    return {a for f in files if r_file(f) and own_path(f, cfg) and (a := archive_folder(f))}


def ignores_all(text: str) -> bool:
    """A .renvignore line that leaves out the whole folder, read as renv reads it: lines split at \\n, \\r\\n or \\r,
    and only trailing ASCII whitespace stripped."""
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return any(re.sub(r"[ \t\f\v]+$", "", line) in ("*", "/*") for line in lines)


def renvignore_findings(texts: dict[str, str | None], on_disk: set[str] = frozenset(),
                        odd: set[str] = frozenset()) -> list[str]:
    """One finding for each archive folder whose .renvignore (its text, or None when it isn't there) doesn't
    leave the folder out. on_disk: folders whose file exists but isn't in the commit; odd: folders whose
    .renvignore is a link or a folder, not a file."""
    out = []
    for folder, text in sorted(texts.items()):
        f = f"{folder}/{RENVIGNORE}"
        q = shlex.quote(f)
        if folder in odd:
            out.append(f"{f}:1: is not a plain file, and {folder}/ holds R code; {RENV}. Replace it with a file "
                       f"with the one line *, and stage it: git add -- {q}")
        elif text is None and folder in on_disk:
            out.append(f"{f}:1: not in the commit, and {folder}/ holds R code; {RENV}. Stage it: git add -- {q}")
        elif text is None:
            out.append(f"{f}:1: missing, and {folder}/ holds R code; {RENV}. Add it with the one line *: "
                       f"printf '*\\n' > {q} && git add -- {q}")
        elif not ignores_all(text):
            out.append(f"{f}:1: has no line *, and {folder}/ holds R code; {RENV}. Add the line *")
    return out


def _staged_renvignores(project: Path, cfg: dict) -> list[str]:
    """Archive folders the commit puts R code in, or whose .renvignore it changes, moves or deletes while R code
    stays there."""
    if "r" not in cfg["languages"]:
        return []
    entries = git_names(project, "diff", "--cached", "--name-status", "--no-renames", "-z")
    changes = list(zip(entries[::2], entries[1::2]))
    folders = r_archive_folders([f for status, f in changes if status != "D"], cfg)
    for _, f in changes:
        folder = f.rsplit("/", 1)[0] if "/" in f else ""
        if f.endswith("/" + RENVIGNORE) and archive_folder(f) == folder and folder not in folders \
                and r_archive_folders(git_names(project, "ls-files", "-z", "--", f":(literal){folder}/"), cfg):
            folders.add(folder)
    texts, on_disk, odd = {}, set(), set()
    for folder in folders:
        rel = f"{folder}/{RENVIGNORE}"
        found = [e.split("\t", 1) for e in git_names(project, "ls-files", "-s", "-z", "--", f":(literal){rel}")]
        entry = next((info.split() for info, path in found if path == rel), None)
        texts[folder] = _git_text(project, "cat-file", "blob", entry[1]) \
            if entry and entry[0] in ("100644", "100755") else None
        if entry and entry[0] not in ("100644", "100755") or not entry and found:
            odd.add(folder)
        elif not entry and (project / rel).is_file():
            on_disk.add(folder)
    return renvignore_findings(texts, on_disk, odd)


def precommit(project: Path) -> list[str]:
    cfg = load_config(project)
    library = library_folders(project, cfg)
    texts = {}
    for rel in (kit_params.PIPELINE, kit_params.EXPLORE):
        in_index = git(project, "ls-files", "-z", "--", rel.as_posix()).strip("\0")
        texts[rel] = _git_text(project, "show", f":{rel.as_posix()}") if in_index else None
    pipe, expl, problems = kit_params.load(project, texts)
    for note in kit_params.foreign(project, texts):
        print(f"note: {note}", file=sys.stderr)
    hints = _hints(pipe, expl)
    out = list(problems)
    staged = staged_lines(project)
    lists = code_rules.lists(cfg)
    plain = plain_table_languages(project, cfg, library)
    moved = moved_functions(project, cfg, ["--cached"], "HEAD")
    fmt = Formatting(project, staged=True)
    for f, s in sorted(staged.items()):
        cls = classify(f, library)
        if not in_scope(f, cfg) or cls in ("test", "archive"):
            continue
        lines, text = s.lines, None
        if s.parents is not None and fmt.wants(f):
            text = _git_text(project, "show", f":{f}")
            found, narrowed = fmt.check(f, text, s.parents)
            out += found
            lines = set.intersection(*narrowed) if narrowed else lines
        if lines:
            out += lint_text(f, text if text is not None else _git_text(project, "show", f":{f}"), cls, lines, pipe,
                             expl, hints, s.old, f in cfg.get("run_all", []), s.before, moved, lists,
                             code_format.language(f) in plain)
    new = {f: s.lines for f, s in staged.items()
           if s.lines and in_scope(f, cfg) and classify(f, library) == "library"}
    if new:
        head = _git_text(project, "rev-parse", "-q", "--verify", "HEAD^{commit}", check=False).strip()
        out += near_copies(library_texts(project, cfg, library, ""), new,
                           {f: s.old for f, s in staged.items()},
                           library_texts(project, cfg, library_then(project, "HEAD", library), "HEAD")
                           if head else None)
    params = {n: v for n, (v, *_) in {**pipe, **expl}.items() if isinstance(v, str)}
    return out + _staged_renvignores(project, cfg) + _leaving(project, cfg, library, params) + \
        _inputs_written(project, cfg, library, params, staged) + settings_check.staged(project)


def _index_texts(project: Path, wanted: set[str]) -> dict[str, str]:
    """The index's text of these files (regular files at stage 0), read with one git cat-file --batch."""
    shas = {}
    for entry in git_names(project, "ls-files", "-s", "-z"):
        info, path = entry.split("\t", 1)
        mode, sha, stage = info.split()
        if path in wanted and stage == "0" and mode in ("100644", "100755"):
            shas[path] = sha
    if not shas:
        return {}
    paths = sorted(shas)
    proc = subprocess.run(["git", "-C", str(project), "cat-file", "--batch"], capture_output=True,
                          input=("\n".join(shas[p] for p in paths) + "\n").encode())
    if proc.returncode != 0:
        raise KitError(f"git cat-file --batch failed in {project}: {proc.stderr.decode('utf-8', 'replace')}")
    out, data, pos = {}, proc.stdout, 0
    for path in paths:
        end = data.index(b"\n", pos)
        size = int(data[pos:end].split()[2])
        out[path] = data[end + 1:end + 1 + size].decode("utf-8", errors="replace")
        pos = end + 1 + size + 1
    return out


def _leaving_scripts(project: Path, cfg: dict, library: list[str]) -> dict[str, str]:
    """The R and Python scripts the commit deletes, or moves into archived code or out of the code, mapped to
    where they are now. A move git pairs as a rename (any edit under its 50% threshold) to another code file is
    not a leave."""
    entries = git_names(project, "diff", "--cached", "--raw", "-M", "--no-abbrev", "-z")
    out, i = {}, 0
    while i < len(entries):
        status = entries[i].split()[4]
        if status[0] in "RC":
            old, new, i = entries[i + 1], entries[i + 2], i + 3
        else:
            old, new, i = entries[i + 1], None, i + 2
        if status[0] not in "RD" or not old.endswith((".R", ".r", ".py")) or not own_path(old, cfg) \
                or classify(old, library) in ("archive", "test", "explore"):
            continue
        if new and new.endswith((".R", ".r", ".py")) and own_path(new, cfg) \
                and classify(new, library) != "archive":
            continue                                # still code, somewhere else
        out[old] = new or old
    return out


def _manifest_entries(project: Path) -> list[dict]:
    """The staged analysis/inputs.yml's entries; none when it is missing or can't be read (its own check reports
    that)."""
    rel = inputs.MANIFEST.as_posix()
    text = _index_texts(project, {rel}).get(rel)
    if text is None:
        return []
    try:
        return inputs.parse(text)
    except inputs.InputsError:
        return []


def _declared_inputs(project: Path, params: dict[str, str]) -> list[tuple[str, str]]:
    """(param, path as params.yml writes it) for each input the staged analysis/inputs.yml declares."""
    entries = _manifest_entries(project)
    root, out = project.resolve(), []
    for e in entries:
        value = params.get(e["param"])
        if isinstance(value, str):                   # as a path from the project root when inside it: ./data/x.csv
            p = Path(value).expanduser()             # and data/x.csv are one file
            p = (p if p.is_absolute() else root / p).resolve()
            out.append((e["param"], p.relative_to(root).as_posix() if root in p.parents else value))
    return out


def _inputs_written(project: Path, cfg: dict, library: list[str], params: dict[str, str], staged: dict) -> list[str]:
    """A staged code file that writes a declared input (declared inputs spec §5), its maker aside; every code file
    when the commit stages the manifest itself. No pipeline graph: the staged files are read alone."""
    rel = inputs.MANIFEST.as_posix()
    text = _index_texts(project, {rel}).get(rel)
    if text is None:
        return []
    try:
        entries = inputs.parse(text)
    except inputs.InputsError as e:
        return [f"{rel}:1: {e}"]
    whole = rel in git_names(project, "diff", "--cached", "--name-only", "-z")
    files = pipeline.code_files(git_names(project, "ls-files", "-z"), cfg) if whole else list(staged)
    files = [f for f in files if in_scope(f, cfg) and classify(f, library) not in ("test", "archive", "explore")]
    return [f"{f}:{n}: writes {param}'s file, a declared input ({rel}): the paper reads inputs, never makes them"
            for f, n, param in inputs.input_writes(project, _index_texts(project, set(files)), entries, params)]


def _leaving(project: Path, cfg: dict, library: list[str], params: dict[str, str]) -> list[str]:
    """A script the commit deletes or archives may not leave while the pipeline still reads a file it writes
    that nothing left in the pipeline writes and frozen.yml doesn't declare (frozen results spec)."""
    leaving = _leaving_scripts(project, cfg, library)
    if not leaving:
        return []
    files = pipeline.code_files(git_names(project, "ls-files", "-z"), cfg)
    starts = pipeline.run_alls(cfg, files, library)
    if starts is None:
        return []
    frozen_text = _index_texts(project, {frozen.FROZEN}).get(frozen.FROZEN)
    try:
        frozen_paths = [e["path"] for e in frozen.parse(frozen_text)]
    except KitError as e:
        return [f"{frozen.FROZEN}:1: {e}"]
    frozen_paths += [value for _, value in _declared_inputs(project, params)]   # made elsewhere, as frozen ones
    root = str(project.resolve())
    texts = _index_texts(project, set(files) - set(leaving))
    g = pipeline.graph(texts, starts, library, params, [pipeline.NUMBERS[lang] for lang in cfg["languages"]],
                       root, only_run=True)
    frozen_paths += sorted(inputs.declared_by_folders(project, g, _manifest_entries(project), params))
    readers = pipeline.readers_of(g)
    out = []
    for script, now in sorted(leaving.items()):
        head = _git_text(project, "show", f"HEAD:{script}", check=False)
        seen = set()
        for name in sorted(pipeline.uses(script, head, params, root, helpers=g.helpers).writes):
            file = pipeline.resolve(project, script, name)
            known = (project / file).is_file()
            if file in seen or any(fz == file if known else pipeline.same(name, fz) for fz in frozen_paths):
                continue
            hits = sorted((sorted(ats)[0], rname) for rname, ats in readers.items() if pipeline.same(name, rname)
                          and not pipeline.made_by_pipeline(g, rname))
            if not hits:
                continue
            seen.add(file)
            (reader, line), rname = hits[0]
            out.append(f"{script}:1:{LEAVES}{reader}:{line} reads {rname}, which nothing left in the pipeline "
                       f"writes; keep the script, move the writing into the pipeline, or declare the file "
                       f"frozen: kit frozen.py add {shlex.quote(file)} --made-by {shlex.quote(now)} "
                       f"--why \"<reason>\"")
    return out




def changed(project: Path, files: list[str], base: str | None = "HEAD", everywhere: bool = False) -> list[str]:
    """Findings on the lines of these files that changed since `base`, committed or not, and in the whole of a
    file that base lacks. base None checks the files whole. The parameter files' own problems are left to
    the caller (kit_params.load), so that they are reported once. everywhere: count table LaTeX in a project without
    the kit's plain_tables file too, as the backlog does."""
    cfg = load_config(project)
    library = library_folders(project, cfg)
    pipe, expl, _ = kit_params.load(project)
    hints = _hints(pipe, expl)
    out, new, olds = [], {}, {}
    root = project.resolve()
    if base is not None and not git(project, "rev-parse", "--verify", "-q", f"{base}^{{tree}}",
                                    check=False).strip():   # a tree is enough: the review may start at the empty one
        if base != "HEAD":
            raise KitError(f"--base {base} is not a commit or tree in {project}")
        base = None                                   # no commit yet: everything is new
    lists = code_rules.lists(cfg)
    plain = set(code_format.TOOLS) if everywhere else plain_table_languages(project, cfg, library)
    moved = moved_functions(project, cfg, [base], base) if base is not None else code_rules.Gone()
    fmt = Formatting(project, staged=False)
    for f in files:
        p = (Path(f) if Path(f).is_absolute() else root / f).resolve()
        if not p.is_file() or root not in p.parents:
            continue
        rel = p.relative_to(root).as_posix()
        if rel == settings_check.PARAMS:
            out += settings_check.changed(project, base)
        if not in_scope(rel, cfg):
            continue
        tracked = git(project, "ls-files", "-z", "--", f":(literal){rel}").strip("\0")
        # a file new since base shows as wholly added; one unchanged since base isn't in the diff at all
        lines, old, before, parents = None, set(), [], []
        if base is not None and tracked:
            diff = changes(project, [base], {rel})
            lines, then = diff.get(rel, (set(), rel))
            before = old_texts(project, [base], then)
            old = definitions(then, before)
            parents = [(then, next(iter(before), None), lines)] if rel in diff else None
        text, cls = p.read_text(encoding="utf-8", errors="replace"), classify(rel, library)
        if parents is not None and cls not in ("test", "archive") and fmt.wants(rel):
            found, narrowed = fmt.check(rel, text, parents)
            out += found
            lines = set.intersection(*narrowed) if narrowed else lines
        out += lint_text(rel, text, cls, lines, pipe, expl, hints, old, rel in cfg.get("run_all", []), before, moved,
                         lists, code_format.language(rel) in plain)
        if cls == "library" and lines != set():
            new[rel], olds[rel] = lines, old
    if new:
        out += near_copies(library_texts(project, cfg, library, None), new, olds,
                           library_texts(project, cfg, library_then(project, base, library), base)
                           if base is not None else None)
    return out


def code_rule(finding: str) -> re.Match | None:
    """The code rule a finding line names (its group 1), or None."""
    names = "|".join(re.escape(code_rules.label(k)) for k in code_rules.KINDS)
    return re.match(rf"(?:.*?):\d+: ({names}): ", finding)


def all_findings(project: Path, only: set[str] | None = None) -> tuple[list[str], list[str], list[str]]:
    """Every finding in the project's code, or in the files `only` names; the parameter files' problems; and the notes
    on formatting."""
    cfg = load_config(project)
    library = library_folders(project, cfg)
    pipe, expl, problems = kit_params.load(project)
    lists = code_rules.lists(cfg)
    found = [line for rel in code_files(project, cfg, library)[0] if only is None or rel in only
             for line in lint_text(rel, (project / rel).read_text(encoding="utf-8", errors="replace"),
                                   classify(rel, library), None, pipe, expl, {}, frozenset(),
                                   rel in cfg.get("run_all", []), (), code_rules.Gone(), lists)]
    texts = library_texts(project, cfg, library, None)
    found += [line for line in near_copies(texts, {rel: None for rel in texts}, {})
              if only is None or FINDING.match(line).group(1) in only]
    if only is None:
        listed = git_names(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
        renv = {a: (project / a / RENVIGNORE).read_text(encoding="utf-8", errors="replace")
                if (project / a / RENVIGNORE).is_file() else None
                for a in r_archive_folders([f for f in listed if (project / f).is_file()], cfg)}
        found += renvignore_findings(renv)
    unformatted, notes = backlog_formatting(project, cfg, library, only)
    return found + unformatted, problems, notes


def kind_of_finding(line: str) -> str:
    return (line.split(": typed ", 1)[1].split(" ")[0] if ": typed " in line else
            rule.group(1) if (rule := code_rule(line)) else
            "not formatted" if NOT_FORMATTED in line else
            "function" if " in a pipeline script:" in line else
            "near copy" if NEAR in line else
            "renvignore" if RENV in line else
            "setting" if SETTING.match(line) else
            "decision" if line.startswith(f"{settings_check.DECISIONS}:") else "parameter use")


def backlog(project: Path) -> str:
    found, problems, notes = all_findings(project)
    per_file = Counter(FINDING.match(line).group(1) for line in found)
    kinds = Counter(map(kind_of_finding, found))
    head = (f"code gate backlog: {sum(per_file.values())} findings in "
            f"{len(per_file)} files ({', '.join(f'{k} {n}' for k, n in kinds.most_common()) or 'none'})")
    head += "".join(f"; {n}" for n in notes)
    return "\n".join([head, *problems, *(f"{n:6d}  {f}" for f, n in per_file.most_common())])


def backlog_formatting(project: Path, cfg: dict, library: list[str],
                       only: set[str] | None = None) -> tuple[list[str], list[str]]:
    """A finding for each file in scope that isn't formatted, in the languages where the check is on and the formatter
    can run; and a note for the project's languages whose files weren't counted, with what turns the count on."""
    langs = list(cfg["languages"])
    off = [lang for lang in langs if not code_format.has_settings(project, lang)]
    missing = [lang for lang in code_format.TOOLS if code_format.has_settings(project, lang)
               and code_format.problem(lang) is not None]
    out = []
    for rel in code_files(project, cfg, library)[0]:
        if only is not None and rel not in only:
            continue
        lang = code_format.language(rel)
        if lang is None or lang in off or lang in missing or not code_format.has_settings(project, lang) \
                or classify(rel, library) in ("test", "archive"):
            continue
        text = (project / rel).read_text(encoding="utf-8", errors="replace")
        ok = code_format.is_formatted(project, rel, text)
        if ok is False:
            out.append(f"{rel}:1{NOT_FORMATTED}run kit format {shlex.quote(rel)}")
        elif ok is None and lang == "r":
            out.append(f"{rel}:1{NOT_FORMATTED}Air can't parse it; fix the R, then run kit format {shlex.quote(rel)}")
    notes = []
    if missing := [lang for lang in langs if lang in missing]:
        notes.append(f"formatting not counted{code_format.for_languages(missing, langs)}: {code_format.SETUP}")
    if off:
        notes.append(f"formatting not counted{code_format.for_languages(off, langs)}: "
                     f"{code_format.TURN_ON.format(what='the check')}")
    return out, notes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", type=Path, required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    for stream in (sys.stdout, sys.stderr):      # a file name that isn't UTF-8 is shown escaped, not a crash
        getattr(stream, "reconfigure", lambda **_: None)(errors="backslashreplace")
    mode.add_argument("--precommit", action="store_true", help="lint the lines the staged commit adds")
    mode.add_argument("--files", nargs="+", help="lint the lines changed since --base in these files")
    mode.add_argument("--all", nargs="*", metavar="F", help="count every finding by file, or list them in F")
    ap.add_argument("--base", default="HEAD", help="with --files: the commit to compare with (none: whole files)")
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        if a.all == []:
            print(backlog(project))
            return 0
        if not a.precommit:
            for note in kit_params.foreign(project):
                print(f"note: {note}", file=sys.stderr)
        if a.all:
            print("\n".join(changed(project, a.all, base=None, everywhere=True)) or "code gate: nothing found")
            return 0
        if a.precommit:
            found = precommit(project)
        else:
            found = kit_params.load(project)[2] + changed(project, a.files, None if a.base == "none" else a.base)
    except KitError as e:
        print(f"lint_code: ERROR: {e}", file=sys.stderr)
        return 2
    if found:
        print("\n".join(found))
        remedy = (f" Move each typed value into {kit_params.PIPELINE} (pipeline) or {kit_params.EXPLORE} (quick "
                  "questions) with a comment saying what it is, or end the line with `# literal: <reason>`."
                  if any(": typed " in f for f in found) else "")
        if any(" in a pipeline script:" in f for f in found):
            has_library = bool(library_folders(project, load_config(project)))
            remedy += (" Move each function into the library (the package, or what library: in "
                       ".claude/research.yml names) and call it from the script." if has_library else
                       " The project has no library yet: name one with library: in .claude/research.yml, or add a "
                       "package, then move each function there.")
        if any(NEAR in f for f in found):
            remedy += (" Merge each near copy into the function it copies, with an argument for what differs, and "
                       "call that; if the two give different results, ask which definition is right first. A real "
                       "difference ends the definition line with `# distinct: <reason>`.")
        if any(LEAVES in f for f in found):
            remedy += (" A script that makes a file the pipeline still reads can't leave until the pipeline makes it "
                       "or the file is declared frozen (with the user's approval: its inputs or its run can't be "
                       "repeated); if neither fits, stop and ask.")
        if any(code_rule(f) for f in found):
            remedy += (" For a code rule (comment history, reference, commented-out code, version suffix, settings "
                       "word, missing description, nesting, table LaTeX), change the line as its finding says "
                       "(/kit:code, \"Comments and names\"). A real exception ends the line with `# allowed: <reason>`, or "
                       "`# literal: <reason>` for a settings word.")
        if any(NOT_FORMATTED in f for f in found):
            remedy += (" For a file that is not formatted, run kit format <file>, which lays it out by the project's "
                       "settings, then stage the file again.")
        if any(UNCHECKED in f for f in found):
            remedy += " Where formatting is not checked, run kit setup: it installs the formatters the kit pins."
        if any(RENV in f for f in found):
            remedy += (" Give each archive folder its .renvignore, then run renv::snapshot() in R so renv.lock drops "
                       "the packages only archived code used, and commit renv.lock with it (a commit of named paths "
                       "names the .renvignore too). Until then renv::status() reports those packages as out of sync, "
                       "and scaffold.py add-package refuses to run.")
        if any(SETTING.match(f) for f in found):
            remedy += (" For a setting, name the decision that sets its value, or mark it (proposed): the user then sees "
                       "it at each session's start until they decide. Never name a decision that doesn't say this "
                       "value.")
        if any(kind_of_finding(f) == "decision" for f in found):
            remedy += (" For a decision that replaces or changes another, run kit decisions.py rests D-NNN, search for "
                       "what rests on it without naming it, and show the user the whole list first (/kit:checkpoint).")
        print(f"code gate: {len(found)} finding{'s' if len(found) != 1 else ''}.{remedy}", file=sys.stderr)
        return 1
    if not a.precommit:
        print("code gate: nothing found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
