#!/usr/bin/env python3
"""Declared external inputs: the files the paper starts from that git doesn't hold (declared inputs spec §3).

  inputs.py add <param> [--files '<pattern> | ...'] --made-by <text> --why <text> --access <text> [--project P]
      add or replace <param>'s entry in analysis/inputs.yml, with its file's SHA-256, size and today's date, and
      copy the check script for each of the project's languages into analysis/; commits nothing. --made-by names a
      build that one command reruns, another repo, or an outside source; it is refused when it names explore,
      scratch or archived code (a folder too), a step of the paper's run-all, or a runner that runs explore,
      scratch or archived code. With --files,
      <param> names a folder: every file the patterns match is listed with its SHA-256 in
      analysis/inputs/<param>.sha256 (folder inputs spec)
  inputs.py accept (<param>... | --changed) [--project P]
      record the files' current SHA-256, size and date, after the user has agreed to take the new versions
  inputs.py check [--project P]
      the check the project's analysis/check_inputs.* runs: exit 0 all match, 1 a problem

Each path is the param's value in analysis/params.yml (relative to the project root, or absolute).
Exit: 0 ok, 1 an input doesn't match (check), 2 error.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import posixpath
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_format  # noqa: E402
import frozen  # noqa: E402
import kit_params  # noqa: E402
import pipeline  # noqa: E402
from check_inputs import HEADER, KEYS, LISTINGS, MARKER, TEXT, InputsError, parse, problems, sha256  # noqa: E402
from check_inputs import lines as check_lines  # noqa: E402
from check_inputs import listing_sha256, listing_text, matching, parse_listing, patterns  # noqa: E402
from code_scan import (CALL, READER_FILES, classify, git_names, kits_reader, library_folders, lines_of,  # noqa: E402
                       literals, own_path, parse_python, split_comment, top_level_definitions)
from kitlib import KitError, find_project, git, load_config  # noqa: E402

MANIFEST = Path("analysis") / "inputs.yml"
LISTING_DIR = Path("analysis") / LISTINGS                  # the folder entries' listings
ATTRIBUTES = "analysis/inputs/*.sha256 text eol=lf"        # literal: so sha256sum -c works on a Windows checkout
CHECKS = {"r": "analysis/check_inputs.R", "python": "analysis/check_inputs.py"}
KIT = Path(__file__).resolve().parent


RAW = "_raw"                                       # an entry's text as read, kept when the entry doesn't change


def load(project: Path) -> tuple[list[dict], str]:
    """The manifest's entries, each with its text as read (RAW), and its text before the first entry (the kit's
    header when the file is new)."""
    path = project / MANIFEST
    if not path.is_file():
        return [], HEADER
    text = path.read_text(encoding="utf-8-sig")
    try:
        entries = parse(text)
    except InputsError as e:
        raise KitError(str(e)) from None
    rows = check_lines(text)
    starts = [n for n, line in enumerate(rows) if line.startswith("- ")]
    for e, a, b in zip(entries, starts, starts[1:] + [len(rows)]):
        block = rows[a:b]
        while block and not block[-1].strip():
            block.pop()
        e[RAW] = (dict(e), "\n".join(block))
    return entries, "\n".join(rows[:starts[0]]).rstrip("\n") + "\n" if starts else (text or HEADER)


def path_of(project: Path, pipe: dict):
    """param_path for the kit: the param's value, from the project root unless absolute."""
    def resolve(name: str) -> Path:
        if name not in pipe:
            raise KeyError(f"no parameter {name} in {kit_params.PIPELINE}")
        value = pipe[name][0]
        if not isinstance(value, str):
            raise TypeError(f"parameter {name} is {value!r}, not one path")
        p = Path(value).expanduser()
        return p if p.is_absolute() else project / p
    return resolve


def quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def dump(entries: list[dict], head: str) -> str:
    lines = [head.rstrip("\n")]
    for e in entries:
        was, block = e.get(RAW, (None, None))
        if was is not None and all(was[k] == e[k] for k in KEYS) and was.get("files") == e.get("files"):
            lines.append(block)                  # unchanged: as it was written
            continue
        lines.append(f"- param: {e['param']}")
        if e.get("files"):
            lines.append(f"  files: {quote(e['files'])}")   # always quoted: a plain *.csv is a YAML alias
        lines += [f"  {k}: {quote(e[k])}" for k in TEXT]
        lines += [f"  sha256: {e['sha256']}", f"  bytes: {e['bytes']}", f"  accepted: {quote(e['accepted'])}"]
    return "\n".join(lines) + "\n"


def write(project: Path, entries: list[dict], head: str) -> None:
    (project / MANIFEST).write_text(dump(entries, head), encoding="utf-8")


def pipeline_params(project: Path) -> dict:
    pipe, _, found = kit_params.load(project)
    if found:
        raise KitError("fix the parameter files first: " + "; ".join(found))
    return pipe


def require_formatters(project: Path, languages: list[str]) -> None:
    """Refuse, before anything changes, when the check scripts' copies need a formatter the kit's environment can't
    run: where the project has turned the formatting check on for their language (code rules spec §4)."""
    for lang in languages:
        if code_format.has_settings(project, lang):
            code_format.need(lang)


def copy_checks(project: Path, languages: list[str]) -> list[str]:
    """The project's check scripts, copied from the kit where missing and laid out by the project's settings where the
    formatting check is on (a copy the project has is its own, never overwritten); the paths written."""
    out = []
    for lang in languages:
        rel, kit = CHECKS[lang], KIT / Path(CHECKS[lang]).name
        text = code_format.as_copied(project, rel, kit.read_bytes().decode("utf-8")).encode("utf-8")
        if (project / rel).exists():
            if (project / rel).read_bytes() != text:
                print(f"inputs: kept {rel}: it differs from this kit's copy; to take this kit's, delete it and rerun "
                      "inputs.py add")
            continue
        (project / rel).write_bytes(text)
        out.append(rel)
    return out


# Calls that only build a path: an input's path inside them is still the path (declared inputs spec §5).
PATH_CALLS = {"param_path", "param", "Path", "PurePath", "PurePosixPath", "file.path", "os.path.join", "str", "here",
              "here::here", "normalizePath", "path.expand", "expanduser", "resolve", "fs::path", "os.fspath"}
# Writers the pipeline reader doesn't list (its WRITE pattern covers the rest).
MORE_WRITERS = {"write_parquet", "write_csv", "write_table", "write_feather", "write_fst", "fst::write_fst", "qsave",
                "qs::qsave", "joblib.dump", "feather.write_feather", "pq.write_table", "os.replace", "os.rename",
                "file.rename", pipeline.TABLE_CALL}
# Calls whose first argument is a source: an input there is read, and only a later argument is written.
MOVES = {"shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copytree", "shutil.move", "copyfile", "file.copy",
         "os.replace", "os.rename", "file.rename"}
OPEN_MODE = re.compile(r",\s*(?:mode\s*=\s*|open\s*=\s*)?[\"'][wax]")
RECEIVER = re.compile(r"\s*\.(?:write_text|write_bytes|open\s*\(\s*[\"'][wax])")
PARAM_CALL = re.compile(r"(?<![\w.])param(?:_path)?\(\s*[\"']([^\"']+)[\"']\s*")
FUNCTION = re.compile(r"^\s*(?:async\s+)?def\s|(?:<-|=)\s*function\s*\(")
ALLOWED = "input-ok:"                                # a line ending # input-ok: <reason> may write an input


def _blank(c: str) -> str:
    """The statement with each string's contents blanked (quotes kept), so names and brackets in strings don't count."""
    return pipeline.QUOTED.sub(lambda m: m.group()[0] + " " * (len(m.group()) - 2) + m.group()[-1], c)


def _call_end(c: str, open_at: int) -> int:
    """The index just past the parenthesis that closes the one at c[open_at]."""
    depth = 0
    for j in range(open_at, len(c)):
        depth += (c[j] == "(") - (c[j] == ")")
        if depth == 0:
            return j + 1
    return len(c)


def _argument(c: str, open_at: int, pos: int) -> int:
    """Which argument (0 first) of the call opened at c[open_at] holds position pos."""
    depth, index = 0, 0
    for ch in c[open_at + 1:pos]:
        depth += (ch in "([{") - (ch in ")]}")
        index += ch == "," and depth == 0
    return index


def _target(c: str, cb: str, start: int, end: int) -> bool:
    """Whether the path at c[start:end] is what the statement writes: a path object written to, or inside a write call
    (a copy's destination) with nothing but path builders around it. cb is c with its strings blanked, for the
    brackets and names; the modes ("w") are read from c."""
    if RECEIVER.match(c, end):
        return True
    depth = 0
    for j in range(start - 1, -1, -1):
        ch = cb[j]
        if ch in ")]}":
            depth += 1
        elif ch in "([{":
            if depth:
                depth -= 1
                continue
            if ch != "(":
                return False                     # inside a list or a dict: held, not written to
            name = (m.group(1) if (m := re.search(r"([\w.$:]+)\s*$", cb[:j])) else "")
            base = name.rsplit(".", 1)[-1]
            if name in PATH_CALLS or base in PATH_CALLS:
                if RECEIVER.match(c, _call_end(cb, j)):
                    return True                  # Path(param_path("x")).write_text(...)
                continue
            if name in MOVES or base in ("copy", "copy2", "copyfile", "move", "rename", "replace") and \
                    name.startswith(("shutil.", "os.", "file.")):
                return _argument(cb, j, start) >= 1
            if base in ("open", "file"):         # open(path, "w") or R file(path, "w"): the mode says
                return bool(OPEN_MODE.search(c[j:_call_end(cb, j)]))
            if base == "cat":                    # cat(..., file = path)
                return bool(re.search(r"file\s*=\s*$", cb[j:start]))
            return bool(pipeline.WRITE.search(name + "(")) or name in MORE_WRITERS or base in MORE_WRITERS
    return False


OP_PIECE = re.compile(r"\s*/\s*([\"'])((?:(?!\1)[^\\\n])*)\1")   # / "piece" after a path object


def _args(cb: str, open_at: int, close: int) -> list[tuple[int, int]]:
    """The spans of the call's top-level arguments (cb: the statement with strings blanked)."""
    out, depth, s = [], 0, open_at + 1
    for j in range(open_at + 1, close - 1):
        depth += (cb[j] in "([{") - (cb[j] in ")]}")
        if cb[j] == "," and depth == 0:
            out.append((s, j))
            s = j + 1
    out.append((s, close - 1))
    return out


def written_name(c: str, cb: str, start: int, end: int) -> str | None:
    """The name inside a folder input's folder that a write builds from its path at c[start:end], when literals
    spell it out: the path builder's later arguments around it, or / "piece" after it (Path(x) / "a.csv"); None
    when it can't be known (a template, a variable, or the folder's path itself)."""
    def pieces(j: int) -> tuple[list[str], int]:
        out = []
        while (m := OP_PIECE.match(c, j)):
            out.append(m.group(2))
            j = m.end()
        return out, j

    def done(parts: list[str], j: int) -> str | None:
        return None if not parts or re.match(r"\s*/", c[j:]) else "/".join(parts)

    parts, j = pieces(end)
    if parts:
        return done(parts, j)
    depth = 0
    for k in range(start - 1, -1, -1):
        ch = cb[k]
        if ch in ")]}":
            depth += 1
            continue
        if ch not in "([{":
            continue
        if depth:
            depth -= 1
            continue
        if ch != "(":
            return None
        name = (m.group(1) if (m := re.search(r"([\w.$:]+)\s*$", cb[:k])) else "")
        if name not in PATH_CALLS and name.rsplit(".", 1)[-1] not in PATH_CALLS:
            return None
        close = _call_end(cb, k)
        spans = _args(cb, k, close)
        at = next((i for i, (s, e) in enumerate(spans) if s <= start < e), None)
        rest = [c[s:e].strip() for s, e in spans[at + 1:]] if at is not None else []
        if any(not pipeline.QUOTED.fullmatch(r) for r in rest):
            return None
        more, j = pieces(close)
        return done([r[1:-1] for r in rest] + more, j)
    return None


def input_writes(project: Path, texts: dict[str, str], entries: list[dict], params: dict[str, str],
                 makers: bool = False) -> list[tuple]:
    """(file, line, param) where a code file writes a declared input (declared inputs spec §5): the input's path,
    as param_path("<param>"), a variable assigned from a path expression of it (until it is reassigned or a function
    starts), or a literal equal to its path, is the target of a write; the file its entry's made_by names may write
    it, as may a file a path in it names and the files that one runs (input makers spec, after its code review), and
    a line ending # input-ok: <reason> is allowed. makers: for the maker checks (input makers spec §8), nothing is
    allowed, and a literal is also read from the writer's folder and each one above, as the graph does."""
    root = project.resolve()
    by_path = {}                                 # resolved path -> param
    for e in entries:
        value = params.get(e["param"])
        if isinstance(value, str):
            q = Path(value).expanduser()
            by_path[(q if q.is_absolute() else root / q).resolve()] = e["param"]
    names = {q.name for q in by_path}            # a literal is resolved only when its file name is an input's
    declared = {e["param"] for e in entries}
    made_by, exempt, runs = {e["param"]: e["made_by"] for e in entries}, {}, []

    def maker_of(param: str, f: str) -> bool:
        """The file the entry's made_by names (its whole text, or a path in it), or one such a file runs; never a
        file the paper's pipeline runs."""
        if param not in exempt:
            if not runs:
                cfg = load_config(project)
                library = library_folders(project, cfg)
                names = [g for g in git_names(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
                         if (project / g).is_file()]
                code = {g: t for g in pipeline.code_files(names, cfg) if (t := _read(project / g)) is not None}
                starts = pipeline.run_alls(cfg, sorted(code), library)
                runs.extend([pipeline.Runs(code, code.get),
                             pipeline.run_reach(code, starts, library, cfg) if starts else set()])
            paths = made_by_paths(project, made_by[param])
            exempt[param] = ({posixpath.normpath(made_by[param]), *paths} | runs[0].reach(paths)) - runs[1]
        return f in exempt[param]
    from check_inputs import pattern_regex
    folder_rx = {}                               # a folder entry: a write counts when its name matches or is unknown
    for e in entries:
        if e.get("files"):
            try:
                folder_rx[e["param"]] = [pattern_regex(x) for x in patterns(e["files"])]
            except InputsError:
                folder_rx[e["param"]] = []
    out = []
    for f, text in sorted(texts.items()):
        if not f.endswith((".R", ".r", ".py")) or not any(x in text for x in declared | names):
            continue                             # it names no input: it writes none
        raw = text.splitlines()
        body = pipeline.without_docstrings(text) if f.endswith(".py") else text
        folder = PurePosixPath(f).parent
        bases = [root / d for d in [folder, *folder.parents]] if makers else [root]
        held: dict[str, str] = {}                # variable -> the input param its path expression names
        for n, c in pipeline.statements(f, body):
            if FUNCTION.search(c):
                held = {}
            cb = _blank(c)
            strings = [(m.start(), m.end()) for m in pipeline.QUOTED.finditer(c)]
            spots = [(m.start(), _call_end(cb, cb.index("(", m.start())), m.group(1)) for m in PARAM_CALL.finditer(c)
                     if m.group(1) in declared and not any(s < m.start() < e for s, e in strings)]
            for m in pipeline.QUOTED.finditer(c):
                text_ = m.group()[1:-1]
                if text_ and PurePosixPath(text_).name in names:
                    lit = Path(text_).expanduser()
                    tried = [lit] if lit.is_absolute() else [b / lit for b in bases]
                    if hit := next((by_path[q] for q in map(Path.resolve, tried) if q in by_path), None):
                        spots.append((m.start(), m.end(), hit))
            target = (m.group(1) if (m := pipeline.ASSIGN.match(cb)) else None)
            if target is not None:
                rhs_at = m.end()
                named = {p for st, _, p in spots if st >= rhs_at}
                calls = set(pipeline.CALL.findall(cb[rhs_at:]))
                if len(named) == 1 and all(x in PATH_CALLS or x.rsplit(".", 1)[-1] in PATH_CALLS for x in calls):
                    held[target] = named.pop()
                    continue
                held.pop(target, None)           # reassigned: it no longer holds an input's path
            for var, param in held.items():
                spots += [(m.start(), m.end(), param)
                          for m in re.finditer(r"(?<![\w.$])" + re.escape(var) + r"(?![\w.])(?!\s*=(?!=))", cb)
                          if m.start() != (cb.index(var) if target == var else -1)]
            if not makers and n <= len(raw) and ALLOWED in raw[n - 1]:
                continue
            for start, end, param in spots:
                if _target(c, cb, start, end) and (makers or not maker_of(param, f)):
                    if param in folder_rx and (name := written_name(c, cb, start, end)) is not None \
                            and not any(r.fullmatch(name) for r in folder_rx[param]):
                        continue                 # a file the folder input's patterns don't take
                    out.append((f, n, param))
    return sorted(set(out))


# --- a declared input's maker (input makers spec) ---------------------------------------------------------------------

MAKER_CODE = (".R", ".r", ".py", ".sh", ".ipynb", ".Rmd", ".qmd")   # the code a made_by may name
MAKER_FIX = ("a declared input is made by a build that one command reruns, outside explore, scratch and archive "
             "folders, or comes from outside the project; move the maker into such a build, or the step into the "
             "paper's pipeline")
RUN_CAUSE = "which the paper's pipeline runs"
RUN_FIX = ("the pipeline would make its own input; drop the entry and let the pipeline make the file, or move the "
           "maker into a build of its own")
KINDS = {"explore": "explore or scratch code", "archive": "archived code"}
STARTS, ENDS = "([{<'\"`", ")]}>'\"`.,;:"          # stripped from a made_by word's ends: (dir), x.py,
ABSOLUTE = re.compile(r"(?:/|~|[A-Za-z]:[\\/])")


def maker_files(project: Path, cfg: dict) -> list[str]:
    """The project's own code files a made_by may name: R, Python and shell files, notebooks and R Markdown."""
    return sorted(f for f in git_names(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
                  if f.endswith(MAKER_CODE) and own_path(f, cfg) and (project / f).is_file())


def made_by_paths(project: Path, made_by: str) -> list[str]:
    """The paths a made_by holds, from the project root: each word with a / or a code suffix, its surrounding
    punctuation stripped, an absolute path inside the project made relative; not a URL or a path outside it."""
    root, out = project.resolve(), []
    for word in made_by.split():
        word = word.lstrip(STARTS).rstrip(ENDS)
        if not word or "://" in word or ("/" not in word and not word.endswith(MAKER_CODE)):
            continue
        if word.startswith(("/", "~")):
            p = Path(word).expanduser().resolve()
            if root not in p.parents:
                continue                         # another repo, or another machine's path
            word = p.relative_to(root).as_posix()
        rel = posixpath.normpath(word)
        if rel not in (".", "..") and not rel.startswith("../"):
            out.append(rel)
    return out


def named_files(project: Path, made_by: str, files: list[str]) -> list[tuple[list[str], bool]]:
    """The project's code files a made_by names (input makers spec §8), for each path in it, and whether the path
    names its file exactly from the project root; one that doesn't is matched by its ending, then by its bare name.
    A folder is named_folders'."""
    known, out = set(files), []
    for rel in made_by_paths(project, made_by):
        if rel in known:
            out.append(([rel], True))
        elif not (project / rel).is_dir():
            name = PurePosixPath(rel).name
            hits = [f for f in files if f.endswith("/" + rel)] or [f for f in files if PurePosixPath(f).name == name]
            if hits:
                out.append((hits, False))
    return out


def made_by_problems(project: Path, library: list[str], made_by: str, files: list[str], runs: pipeline.Runs,
                     run: set[str] | None) -> tuple[list[tuple[str, str]], set[str], set[str]]:
    """Check 2 (input makers spec §3, §8, and its code review) for one entry: (what made_by names, why it is a
    finding) for an explore or archive folder; files of that kind (a path that doesn't name its file exactly only
    when every file it matches is); a file the paper's pipeline runs (run: what it runs, None without a run-all);
    a file that runs explore or archived code (runs: what scripts run). With the files the findings name, and the
    makers: the files a path names exactly."""
    found, said, makers = [], set(), set()
    for rel in made_by_paths(project, made_by):
        if (project / rel).is_dir() and (kind := classify(f"{rel}/x", library)) in KINDS:
            found.append((f"{rel}/", KINDS[kind]))
    for hits, exact in named_files(project, made_by, files):
        kinds = {f: classify(f, library) for f in hits}
        if all(k in KINDS for k in kinds.values()):
            found += [(f, KINDS[kinds[f]]) for f in hits]
            said |= set(hits)
            makers |= set(hits) if exact else set()
            continue
        if not exact:
            continue                             # a bare name or an ending, not all explore: no finding, no maker
        f = hits[0]
        makers.add(f)
        if run is not None and f in run:
            found.append((f, RUN_CAUSE))
            said.add(f)
            continue
        reached = runs.reach([f]) - {f}
        if run is not None and (ours := sorted(g for g in (runs.reach([f], imports=False) - {f}) & run
                                               if classify(g, library) != "library" and g not in READER_FILES)):
            found.append((f, f"which runs {', '.join(near(g, f) for g in ours)}, "
                             f"{'a step' if len(ours) == 1 else 'steps'} of the paper's pipeline"))
            said |= {f, *ours}
        if (bad := sorted(g for g in reached if classify(g, library) in KINDS)):
            found.append((f, f"which runs {', '.join(near(g, f) for g in bad)}, {KINDS[classify(bad[0], library)]}"))
            said |= {f, *bad}
    return list(dict.fromkeys(found)), said, makers


def near(path: str, base: str) -> str:
    """A path as a line about base shows it: from base's folder when it lies inside it."""
    folder = PurePosixPath(base).parent.as_posix()
    return path[len(folder) + 1:] if folder != "." and path.startswith(folder + "/") else path


def named_line(params: list[str], named: str, cause: str) -> str:
    pipeline_ = cause == RUN_CAUSE or cause.endswith("of the paper's pipeline")
    return (f"{MANIFEST.as_posix()}: {', '.join(params)}: made_by names {named}, {cause}: "
            f"{RUN_FIX if pipeline_ else MAKER_FIX}")


def check_made_by(project: Path, cfg: dict, param: str, made_by: str) -> None:
    """Refuse a made_by that check 2 flags (input makers spec §3.4), with its text."""
    library = library_folders(project, cfg)
    names = [f for f in git_names(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
             if (project / f).is_file()]
    texts = {f: (project / f).read_text(encoding="utf-8", errors="replace") for f in pipeline.code_files(names, cfg)}
    runs = pipeline.Runs(texts, texts.get)
    starts = pipeline.run_alls(cfg, sorted(texts), library)
    run = None if starts is None else pipeline.run_reach(texts, starts, library, cfg)
    found, _, _ = made_by_problems(project, library, made_by, maker_files(project, cfg), runs, run)
    if found:
        raise KitError("; ".join(named_line([param], named, cause) for named, cause in found))


def library_code(texts: dict[str, str], library: list[str], own_r: str | None) -> dict:
    """The paper's library as check 4 reads it: "defs", each Python module of the library (its path from the
    project root, dotted) -> the names it defines at its top level or takes in from the library there (a package's
    __init__.py re-exports); "lib", each Python module that isn't a test or archived -> whether it is the library's;
    "r", the names the library's R files define; and the project's R package and the library's folders."""
    code = {"defs": {}, "lib": {}, "r": set(), "own_r": own_r, "library": library}
    trees = []
    for f, text in texts.items():
        cls = classify(f, library)
        lib = cls == "library" and not kits_reader(f, text)
        names = {n for _, n in top_level_definitions(f, text)} if lib else set()
        if f.endswith(".py") and cls not in ("test", "archive"):
            mod = f.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            code["lib"][mod] = code["lib"].get(mod, True) and lib
            code["defs"][mod] = code["defs"].get(mod, set()) | names
            if lib and (tree := parse_python(text)) is not None:
                trees.append((f, mod, tree))
        elif f.endswith((".R", ".r")):
            code["r"] |= names
    for f, mod, tree in trees:                       # from .rows import load_rows, in lib/__init__.py
        for node in (n for n in tree.body if isinstance(n, ast.ImportFrom)):
            src, exact = _imported(f, node)
            if src is not None and (taken := library_names(code, src, exact)) is not None:
                code["defs"][mod] |= {a.asname or a.name for a in node.names if a.name != "*"}
                code["defs"][mod] |= taken if any(a.name == "*" for a in node.names) else set()
    return code


def _imported(f: str, node: ast.ImportFrom) -> tuple[str | None, bool]:
    """The module a from-import names: a relative one as a path from the root (exact), else as written."""
    if not node.level:
        return node.module or "", False
    base = pipeline._relative(f, "." * node.level + (node.module or ""))
    return (None, True) if base is None else (base.replace("/", "."), True)


def library_names(code: dict, dotted: str, exact: bool) -> set[str] | None:
    """What an imported module defines, when every module the import may name is the library's; else None."""
    found = [m for m in code["lib"] if m == dotted or (not exact and m.endswith("." + dotted))]
    return set().union(*(code["defs"][m] for m in found)) if found and all(code["lib"][m] for m in found) else None


def library_calls(f: str, text: str, code: dict) -> list[tuple[int, str]]:
    """Where a code file calls the paper's library (code: library_code's): (line, function), each function once, in
    order. Python, by the syntax tree: a name imported from a library module, or module.name through a library
    module it imports; an import that may name a module outside the library doesn't count. R: a function a library
    file defines, once the file sources a library file or loads the project's package (library(), require(),
    requireNamespace()), not after $ or @; and <package>::<function> of the project's package. Neither counts a
    name the file defines itself."""
    hits = _r_library_calls(f, text, code) if f.endswith((".R", ".r")) else \
        _py_library_calls(f, text, code) if f.endswith(".py") else []
    out, seen = [], set()
    for n, name in sorted(hits):
        if name not in seen:
            seen.add(name)
            out.append((n, name))
    return out


def _r_library_calls(f: str, text: str, code: dict) -> list[tuple[int, str]]:
    own_pkg, root_lib = code["own_r"], code["library"]
    folder = PurePosixPath(f).parent

    def in_library(s: str) -> bool:
        return any((rel := posixpath.normpath(f"{d}/{s}")) == lib or rel.startswith(lib + "/")
                   for d in [folder.as_posix(), *(x.as_posix() for x in folder.parents)] for lib in root_lib)

    lines = [split_comment(line)[0] for line in lines_of(text)]
    load = re.compile(r"(?<![\w.])(?:library|require|requireNamespace)\s*\(\s*[\"']?" + re.escape(own_pkg) + r"\b") \
        if own_pkg else None
    loaded = any((load and load.search(c)) or (re.search(r"(?<![\w.$])(?:sys\.)?source\b", c)
                                               and any(in_library(s) for s in literals(c))) for c in lines)
    wanted = code["r"] - {name for _, name in top_level_definitions(f, text)}
    out = []
    for n, line in enumerate(lines, 1):
        c = pipeline.QUOTED.sub('""', line)
        for m in CALL.finditer(c):
            before = c[:m.start()]
            if (pkg := re.search(r"([A-Za-z][\w.]*):::?$", before)):
                if pkg.group(1) == own_pkg and m.group(1) in code["r"]:
                    out.append((n, m.group(1)))
            elif loaded and m.group(1) in wanted and not before.endswith(("$", "@")):
                out.append((n, m.group(1)))
    return out


def _py_library_calls(f: str, text: str, code: dict) -> list[tuple[int, str]]:
    if (tree := parse_python(text)) is None:
        return []
    own = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    bound, funcs, star = {}, {}, set()             # name -> (module, exact); name -> function; from m import *
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound |= {a.asname or a.name: (a.name, False) for a in node.names
                      if library_names(code, a.name, False) is not None}
        elif isinstance(node, ast.ImportFrom):
            mod, exact = _imported(f, node)
            if mod is None:
                continue
            for a in node.names:
                sub = f"{mod}.{a.name}" if mod else a.name
                if a.name == "*":
                    star |= library_names(code, mod, exact) or set()
                elif library_names(code, sub, exact) is not None:
                    bound[a.asname or a.name] = (sub, exact)
                elif a.name in (library_names(code, mod, exact) or ()):
                    funcs[a.asname or a.name] = a.name
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        parts, x = [], node.func
        while isinstance(x, ast.Attribute):
            parts.insert(0, x.attr)
            x = x.value
        if not isinstance(x, ast.Name):
            continue
        parts.insert(0, x.id)
        if len(parts) == 1:
            if x.id not in own and (x.id in funcs or x.id in star):
                out.append((node.lineno, funcs.get(x.id, x.id)))
            continue
        for k in range(len(parts) - 1, 0, -1):     # the longest bound prefix: lib.rows.load_rows, R.load_rows
            if (head := ".".join(parts[:k])) in bound:
                mod, exact = bound[head]
                if parts[-1] in (library_names(code, ".".join([mod, *parts[k:-1]]), exact) or ()):
                    out.append((node.lineno, parts[-1]))
                break
    return out


def built_outside(stmts: list, n: int, root: Path) -> bool:
    """The statement at line n builds its path on an absolute path outside the project: one written in it, or in an
    earlier assignment to a name it uses (RAW = Path("/srv/raw"), then RAW / "x.csv")."""
    inside = (str(root), str(root.resolve()))

    def outside(c: str) -> bool:
        for q in pipeline.QUOTED.findall(c):
            s = q[1:-1]
            if ABSOLUTE.match(s) and not any(s == r or s.startswith(r + "/") for r in inside):
                return True
        return False

    at = dict(stmts)
    if n not in at:
        return False
    if outside(at[n]):
        return True
    used = set(re.findall(r"(?<![\w.$])[A-Za-z_.][\w.]*", pipeline.QUOTED.sub('""', at[n])))
    return any(k < n and (m := pipeline.ASSIGN.match(c)) and m.group(1) in used and outside(c[m.end():])
               for k, c in stmts)


def maker_problems(project: Path, cfg: dict, library: list[str], texts: dict[str, str], entries: list[dict],
                   params: dict[str, str], starts: list[str] | None = None, graph=None) -> list[str]:
    """What the release audit and the code map say of the declared inputs' makers (input makers spec §3, §8, and
    its code review): 2 what made_by names; 1 an explore file that writes an input, the files 2 names aside; 3 a
    maker (found by 1, or a path made_by names exactly) or a script it runs that reads a file the paper's pipeline
    makes, or one only explore or archived code makes, other than a declared input or one read from outside the
    project; 4 a maker or a script it runs that calls the paper's library. One line per file and cause, naming every
    input it concerns, in the order found. params: the pipeline's parameters; starts: the run-all scripts (None: no
    run-all, so no check 3 and no run-all clause in 2); graph: builds the pipeline's graph with these parameters,
    called only when check 3 has a file to read. No line is cleared by # input-ok: or release_ok:."""
    if not entries:
        return []
    files = maker_files(project, cfg)
    runs = pipeline.Runs(texts, texts.get)
    run = None if starts is None else pipeline.run_reach(texts, starts, library, cfg)
    explore = {f: t for f, t in texts.items() if classify(f, library) == "explore"}
    writes = defaultdict(list)
    for f, n, param in input_writes(project, explore, entries, params, makers=True):
        writes[param].append((f, n))
    root = str(project.resolve())
    declared = [d for e in entries if "files" not in e and isinstance(params.get(e["param"]), str)
                and (d := pipeline.data_name(params[e["param"]], root))]
    folders = folder_entries(project, entries, params)
    built, reads, calls = {}, {}, {}
    found = {}                                    # a finding's key -> the inputs it concerns, in the order found
    first_write = {}
    direct, via = defaultdict(list), defaultdict(dict)   # file -> inputs it makes; file -> {input: makers running it}

    def made_from(c: str) -> dict:
        """Check 3 for one file: "pipeline" and "explore" -> [(line, file as its writer writes it, writer, line)]."""
        if c not in reads:
            if "g" not in built:
                g = built["g"] = graph()
                built["strict"] = [(w, n, m) for w, u in g.uses.items() for m, at in u.writes.items() for n in at]
            g, strict, reads[c] = built["g"], built["strict"], {}
            for name, at in sorted((g.uses[c].reads if c in g.uses else {}).items()):
                at = [n for n in at if not built_outside(g.stmts.get(c, []), n, project)]
                if not at or any(pipeline.same(name, d) for d in declared) or (folders and declares(folders, name)):
                    continue
                ws = sorted((w, n, m) for w, n, m in strict if w != c and pipeline.same(m, name))
                ours = [x for x in ws if x[0] in run]
                kind = "pipeline" if ours else "explore" if ws and all(g.cls.get(w) in KINDS for w, _, _ in ws) \
                    else None
                if kind:
                    w, n, m = (ours or ws)[0]
                    item = (min(at), pipeline.resolve(project, w, m), w, n)
                    if not any(x[1:] == item[1:] for x in reads[c].get(kind, [])):
                        reads[c].setdefault(kind, []).append(item)
                    if kind == "explore" and any(g.cls.get(x) == "explore" for x, _, _ in ws):
                        reads[c]["explore kind"] = KINDS["explore"]
            if "explore" in reads[c]:
                reads[c].setdefault("explore kind", KINDS["archive"])
        return reads[c]

    for e in entries:
        param = e["param"]
        named, said, makers = made_by_problems(project, library, e["made_by"], files, runs, run)
        for item in named:
            found.setdefault(("2", *item), []).append(param)
        for f, n in writes.get(param, []):
            makers.add(f)
            if f not in said:
                first_write[f] = min(first_write.get(f, n), n)
                if param not in found.setdefault(("1", f), []):
                    found[("1", f)].append(param)
        for m in sorted(makers):
            for c in sorted(runs.reach([m]) | {m}, key=lambda x: (x != m, x)):
                if c != m and classify(c, library) == "library":
                    continue                     # the library is check 4's
                if c == m and param not in direct[c]:
                    direct[c].append(param)
                elif c != m:
                    via[c].setdefault(param, set()).add(m)
                for kind in (("pipeline", "explore") if run is not None else ()):
                    if kind in made_from(c):
                        found.setdefault(("3", c, kind), [])
                if c not in calls:
                    if "library" not in built:
                        built["library"] = library_code(texts, library, cfg.get("packages", {}).get("r"))
                    calls[c] = library_calls(c, texts[c], built["library"]) if c in texts else []
                if calls[c]:
                    found.setdefault(("4", c), [])

    def subject(c: str) -> tuple[str, int]:
        """What the file is to the inputs (makes A; also run by M, which makes B), and how many inputs."""
        d, v = direct[c], [p for p in via[c] if p not in direct[c]]
        ms = [near(m, c) for m in sorted({m for p in v for m in via[c][p]})]
        run_by = f"run by {' and '.join(ms)}, which make{'' if len(ms) > 1 else 's'} {', '.join(v)}" if v else ""
        text = "; also ".join(x for x in (f"makes {', '.join(d)}" if d else "", run_by) if x)
        return text, len(d) + len(v)

    out = []
    for key, params_ in found.items():
        if key[0] == "2":
            out.append(named_line(params_, key[1], key[2]))
        elif key[0] == "1":
            whose = (f"{params_[0]}'s file, a declared input" if len(params_) == 1 else
                     f"the files of {', '.join(params_)}, declared inputs")
            out.append(f"{key[1]}:{first_write[key[1]]}: writes {whose}, from explore or scratch code: {MAKER_FIX}")
        elif key[0] == "3":
            c, kind = key[1], key[2]
            who, count = subject(c)
            items = made_from(c)[kind]
            what = ", ".join(f"{near(name, c)} ({near(w, c)}:{n})" for _, name, w, n in items)
            if kind == "pipeline":
                why = (f"which the paper's pipeline makes: an input can't be made from the paper's own outputs; build "
                       f"{'this input' if count == 1 else 'these inputs'} in the paper's pipeline")
            else:
                why = (f"which only {made_from(c)['explore kind']} makes: an input's build can't start from explore "
                       f"or scratch output; move {'that step' if len(items) == 1 else 'those steps'} into the build")
            out.append(f"{c}:{min(x[0] for x in items)} ({who}): reads {what}, {why}")
        else:
            c = key[1]
            who, count = subject(c)
            out.append(f"{c}:{calls[c][0][0]} ({who}): calls the paper's library ({', '.join(n for _, n in calls[c])})"
                       f": build {'this input' if count == 1 else 'these inputs'} in the paper's pipeline")
    return out


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def ignored(project: Path, rel: str) -> bool:
    """True when the project's .gitignore files ignore the path: .git/info/exclude and a global excludes file don't
    count, since a coauthor's clone has neither."""
    out = subprocess.run(["git", "-C", str(project), "ls-files", "-o", "-i", "--exclude-per-directory=.gitignore",
                          "--", rel], capture_output=True, text=True)
    return out.returncode == 0 and bool(out.stdout.strip())


def today() -> str:
    return dt.date.today().isoformat()


def _texts_ok(made_by: str, why: str, access: str) -> None:
    say = {"--made-by": "what writes the file", "--why": "what the paper uses it for",
           "--access": "how a replicator gets it, or restricted: <reason>"}
    for flag, text in (("--made-by", made_by), ("--why", why), ("--access", access)):
        t = " ".join(text.split())
        if not t or (t.startswith("<") and t.endswith(">")):
            raise KitError(f"{flag} is empty or the placeholder; say {say[flag]}")


def _git_set(project: Path, *args: str) -> set[str]:
    out = subprocess.run(["git", "-C", str(project), *args], capture_output=True)
    text = out.stdout.decode("utf-8", "surrogateescape")   # a name that isn't UTF-8 comes back as os.listdir gives it
    return {x for x in text.split("\0") if x} if out.returncode == 0 else set()


def _folder_files(project: Path, param: str, folder: Path, pats: list[str]) -> list[str]:
    """The files a new folder entry lists (folder inputs spec §1, §2): every pattern matches one, no dangling link,
    no name the listing can't hold; inside the project, each one git ignores and doesn't track."""
    from check_inputs import pattern_regex
    files, dangling = matching(folder, pats)
    for pat in pats:
        rx = pattern_regex(pat)
        if not any(rx.fullmatch(f) for f in files + dangling):
            raise KitError(f"--files: {pat!r} matches no file in {folder}")
    names_ok(folder, files, dangling)
    root = project.resolve()
    real = folder.resolve()
    if root in real.parents:                          # inside the project: git must never take them in
        rel = real.relative_to(root).as_posix()
        tracked = _git_set(project, "ls-files", "-z", "--", f":(literal){rel}")
        ignored_ = _git_set(project, "ls-files", "-z", "-o", "-i", "--exclude-per-directory=.gitignore", "--",
                            f":(literal){rel}")
        frozen_ = {e["path"] for e in frozen.load(project)}
        for f in files:
            frel = f"{rel}/{f}"
            if frel in tracked:
                raise KitError(f"git tracks {frel}; a declared input is data git doesn't hold")
            if frel in frozen_:
                raise KitError(f"{frel} is declared frozen in {frozen.FROZEN}; a file is frozen or an input, not both")
            if frel not in ignored_:
                raise KitError(f"the project's .gitignore doesn't ignore {frel}, so a commit (or a coauthor's) could "
                               "take in data it must not hold; add its folder to .gitignore first")
    return files


def names_ok(folder: Path, files: list[str], dangling: list[str]) -> None:
    """Refuse what a listing can't hold: a matching link that points nowhere, a name with a newline or CR, a name
    that is exactly -, a name that isn't UTF-8."""
    if dangling:
        raise KitError(f"a link that points nowhere matches: {dangling[0]!r} in {folder}; fix it or narrow the pattern")
    for f in files:
        try:
            f.encode("utf-8")
        except UnicodeEncodeError:
            raise KitError(f"{f.encode('utf-8', 'surrogateescape')!r} in {folder}: a name that isn't UTF-8, which the "
                           "listing can't hold; rename it") from None
        if "\n" in f or "\r" in f or f == "-":
            raise KitError(f"{f!r} in {folder}: a name the listing can't hold (a newline, or exactly -); rename it")


def _checks_predate(project: Path, languages: list[str]) -> list[str]:
    """The project's check scripts that can't read a folder entry (an older kit's copy, without the marker line)."""
    return [CHECKS[lang] for lang in languages if (project / CHECKS[lang]).is_file()
            and MARKER not in (project / CHECKS[lang]).read_text(encoding="utf-8", errors="replace").splitlines()]


def write_listing(project: Path, param: str, folder: Path, files: list[str],
                  hashes: dict[str, str] | None = None) -> tuple[str, int]:
    """Write analysis/inputs/<param>.sha256 for these files (hashing them unless given); its SHA-256 and the files'
    total size."""
    hashes = hashes if hashes is not None else {f: sha256(folder / f) for f in files}
    text = listing_text(hashes)
    out = project / LISTING_DIR / f"{param}.sha256"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))
    return listing_sha256(text), sum((folder / f).stat().st_size for f in hashes)


def _attributes(project: Path) -> bool:
    """The .gitattributes line that keeps the listings LF on any checkout; True when it was added."""
    path = project / ".gitattributes"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if ATTRIBUTES in text.splitlines():
        return False
    path.write_text(text + ("" if not text or text.endswith("\n") else "\n") + ATTRIBUTES + "\n", encoding="utf-8")
    return True


def add(project: Path, param: str, made_by: str, why: str, access: str,
        files: str | None = None) -> tuple[dict, list[str]]:
    """Add or replace param's entry; the entry, and the other files written (the folder listing, .gitattributes,
    the check scripts copied)."""
    _texts_ok(made_by, why, access)
    pipe = pipeline_params(project)
    try:
        path = path_of(project, pipe)(param)
    except (KeyError, TypeError) as e:
        raise KitError(e.args[0]) from None
    cfg = load_config(project)
    require_formatters(project, cfg["languages"])
    check_made_by(project, cfg, param, made_by)
    written: list[str] = []
    entries, head = load(project)
    entry = {"param": param, "made_by": " ".join(made_by.split()), "why": " ".join(why.split()),
             "access": " ".join(access.split())}
    if files is not None:
        try:
            pats = patterns(files)
        except InputsError as e:
            raise KitError(f"--files: {e}") from None
        if not path.is_dir():
            raise KitError(f"{param} names {path}, which isn't a folder; --files is for a folder of inputs")
        root, real = project.resolve(), path.resolve()
        if real == root or real in root.parents or real == root / "analysis" or (root / "analysis") in real.parents:
            raise KitError(f"{param} names {path}, which holds the project or its analysis/ folder; a folder input "
                           "is a folder of data")
        old = _checks_predate(project, cfg["languages"])
        if old:
            raise KitError(f"{', '.join(old)} can't read a folder entry (an older kit's copy): delete it and rerun "
                           "inputs.py add (if the project edited it, merge this kit's copy into it)")
        listed = _folder_files(project, param, path, pats)
        sha, size = write_listing(project, param, path, listed)
        written.append((LISTING_DIR / f"{param}.sha256").as_posix())
        if _attributes(project):
            written.append(".gitattributes")
        was = next((e for e in entries if e["param"] == param), None)
        if was is not None and was.get("files") and was["files"] != " | ".join(pats):
            print(f"inputs: {param}'s files were {was['files']!r}; now {' | '.join(pats)!r}")
        entry = {"param": param, "files": " | ".join(pats)} | entry | {"sha256": sha, "bytes": size}
    else:
        if path.is_dir():
            raise KitError(f"{param} names {path}, a folder: declare it with --files '<pattern>', the files in it the "
                           "paper reads")
        if not path.is_file():
            raise KitError(f"{param} names {path}, which isn't a file; a declared input is a file the pipeline reads")
        root = project.resolve()
        if root in path.resolve().parents:            # inside the project: git must never take it in
            rel = path.resolve().relative_to(root).as_posix()
            if git(project, "ls-files", "-z", "--", f":(literal){rel}").strip("\0"):
                raise KitError(f"git tracks {rel}; a result the repo holds is declared frozen (frozen.py add), not an "
                               "input")
            if any(e["path"] == rel for e in frozen.load(project)):
                raise KitError(f"{rel} is declared frozen in {frozen.FROZEN}; a file is frozen or an input, not both")
            if not ignored(project, rel):
                raise KitError(f"the project's .gitignore doesn't ignore {rel}, so a commit (or a coauthor's) could "
                               "take in data it must not hold; add it, or its folder, to .gitignore first")
        entry |= {"sha256": sha256(path), "bytes": path.stat().st_size}
    entry["accepted"] = today()
    if any(e["param"] == param for e in entries):
        entries = [entry if e["param"] == param else e for e in entries]
    else:
        entries.append(entry)
    write(project, entries, head)
    return entry, written + copy_checks(project, cfg["languages"])


def _listed(project: Path, param: str) -> tuple[dict, str | None]:
    """A folder entry's listing as {path: sha256}, and its text (None when it is missing or unreadable)."""
    try:
        text = (project / LISTING_DIR / f"{param}.sha256").read_text(encoding="utf-8")
        return parse_listing(text, f"{LISTING_DIR.as_posix()}/{param}.sha256"), text
    except (OSError, InputsError):
        return {}, None


def accept(project: Path, params: list[str], changed: bool) -> tuple[list[str], list[str]]:
    entries, head = load(project)
    if not entries:
        raise KitError(f"{MANIFEST} has no entries; declare an input with inputs.py add")
    resolve = path_of(project, pipeline_params(project))
    names = {e["param"] for e in entries}
    unknown = sorted(set(params) - names)
    if unknown:
        raise KitError(f"not in {MANIFEST}: {', '.join(unknown)}")
    skipped: list[str] = []
    hashed: dict[str, dict] = {}                   # a folder's files, hashed once for --changed
    if changed:                                    # a missing file or a gone param has no new version: named, skipped
        params = []
        for e in entries:
            if "files" not in e:
                p = problems([e], resolve)
                if p and ": missing (" not in p[0] and "no path parameter" not in p[0]:
                    params.append(e["param"])
                elif p:
                    skipped.append(p[0])
                continue
            try:
                folder = resolve(e["param"])
            except (KeyError, TypeError) as err:
                skipped.append(f"{e['param']}: no path parameter of that name ({err.args[0]})")
                continue
            if not folder.is_dir():
                skipped.append(f"{e['param']}: missing ({folder})")
                continue
            listed, text = _listed(project, e["param"])
            if text is None:
                skipped.append(f"{e['param']}: its listing {LISTING_DIR.as_posix()}/{e['param']}.sha256 is missing or "
                               f"unreadable; to write it afresh, accept it by name: inputs.py accept {e['param']}")
                continue
            now, dangling = matching(folder, patterns(e["files"]))
            try:
                names_ok(folder, now, dangling)
            except KitError as err:
                skipped.append(f"{e['param']}: {err}")
                continue
            if not now:
                skipped.append(f"{e['param']}: nothing in {folder} matches {e['files']!r}")
                continue
            gone = sorted(set(listed) - set(now))
            if gone:
                skipped.append(f"{e['param']}: {gone[0]} missing ({folder})"
                               + (f", and {len(gone) - 1} more" if len(gone) > 1 else "")
                               + f"; to drop it, accept it by name: inputs.py accept {e['param']}")
                continue
            hashes = {f: sha256(folder / f) for f in now}
            if hashes != listed or listing_sha256(text) != e["sha256"]:
                params.append(e["param"])
                hashed[e["param"]] = hashes
    done = []
    for e in entries:
        if e["param"] not in params:
            continue
        try:
            path = resolve(e["param"])
        except (KeyError, TypeError) as err:
            raise KitError(err.args[0]) from None
        if "files" in e:
            if not path.is_dir():
                raise KitError(f"{e['param']}: {path} is missing, so there is no new version to accept")
            hashes = hashed.get(e["param"])
            if hashes is not None:
                files = list(hashes)
            else:
                files, dangling = matching(path, patterns(e["files"]))
                names_ok(path, files, dangling)
            if not files:
                raise KitError(f"{e['param']}: nothing in {path} matches {e['files']!r}")
            sha, size = write_listing(project, e["param"], path, files, hashes)
            e.update(sha256=sha, bytes=size, accepted=today())
        else:
            if not path.is_file():
                raise KitError(f"{e['param']}: {path} is missing, so there is no new version to accept")
            e.update(sha256=sha256(path), bytes=path.stat().st_size, accepted=today())
        done.append(e["param"])
    if done:
        write(project, entries, head)
    return done, skipped


# --- which reads a folder entry declares (folder inputs spec §3) -----------------------------------------------------

def _folder_params_by_line(stmts: list, folder_params: set[str]) -> dict[int, set[str]]:
    """For each statement (by its first line), the folder params it names: in param()/param_path() directly, or
    through a variable assigned, earlier in the file, from an expression naming one (a function body sees the
    file's variables, so nothing is dropped there: generous, since the files on disk decide)."""
    held: dict[str, set[str]] = {}
    out: dict[int, set[str]] = {}
    for n, c in stmts:
        names = {m for m in pipeline.PARAM.findall(c) if m in folder_params}
        for var, ps in held.items():
            if re.search(r"(?<![\w.$])" + re.escape(var) + r"(?![\w.])", c):
                names |= ps
        out[n] = names
        if (m := pipeline.ASSIGN.match(c)):
            if names:
                held[m.group(1)] = set(names)
            else:
                held.pop(m.group(1), None)
    return out


def folder_entries(project: Path, entries: list[dict], params: dict) -> list[tuple]:
    """(param, the folder as params.yml names it, every file under it, the patterns' regexes) for each folder entry
    whose folder is on this machine."""
    from check_inputs import pattern_regex, walk
    out, root = [], project.resolve()
    for e in entries:
        value = params.get(e["param"])
        if "files" not in e or not isinstance(value, str):
            continue
        q = Path(value).expanduser()
        folder = q if q.is_absolute() else root / q
        if not folder.is_dir():
            continue
        try:
            rx = [pattern_regex(p) for p in patterns(e["files"])]
        except InputsError:
            continue
        out.append((e["param"], value.removeprefix("./").rstrip("/"), walk(folder)[0], rx))
    return out


def declared_by_folders(project: Path, g: pipeline.Graph, entries: list[dict], params: dict) -> set[str]:
    """The data names the pipeline reads that a folder entry declares: the files on disk in the folder that the read
    names all match the entry's patterns, and at least one does. A read's folder is the folder param its statement
    names (through variables too); when it names none, any folder entry may declare it."""
    folders = folder_entries(project, entries, params)
    if not folders:
        return set()
    fparams = {x[0] for x in folders}
    readers = pipeline.readers_of(g)
    by_line = {f: _folder_params_by_line(g.stmts.get(f, []), fparams)
               for f in {f for ats in readers.values() for f, _ in ats}}
    return {name for name, ats in readers.items()
            if declares(folders, name, set().union(*(by_line[f].get(n, set()) for f, n in ats)))}


def read_hits(folder: tuple, name: str) -> list[str]:
    """The files in a folder entry's folder (from folder_entries) that a read names: a name from the project root
    in that folder, or a name in the folder (a bare name or template at its top); * and ? within one name."""
    _, base, files, _ = folder
    rel = name.removeprefix("./")
    rel = rel[len(base) + 1:] if rel.startswith(base + "/") else rel
    read = re.compile("".join("[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch) for ch in rel))
    return [f for f in files if read.fullmatch(f)]


def strays(folder: tuple, name: str) -> list[str]:
    """The files a read names in a folder entry's folder that its patterns don't match."""
    return [f for f in read_hits(folder, name) if not any(r.fullmatch(f) for r in folder[3])]


def declares(folders: list[tuple], name: str, named: set[str] = frozenset()) -> str | None:
    """The folder entry's param that declares a data name (folders from folder_entries; named: the folder params
    the reading statement names, which narrow the candidates), or None: the files the read names there all match
    the entry's patterns, and at least one does."""
    for x in [x for x in folders if x[0] in named] or folders:
        hits = read_hits(x, name)
        if hits and all(any(r.fullmatch(f) for r in x[3]) for f in hits):
            return x[0]
    return None


def check(project: Path) -> list[str]:
    entries, _ = load(project)
    return problems(entries, path_of(project, pipeline_params(project)), listings=project / LISTING_DIR)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_ = sub.add_parser("add")
    a_.add_argument("param")
    a_.add_argument("--files", help="for a folder: the files in it the paper reads, as patterns separated by ' | '")
    a_.add_argument("--made-by", required=True, help="what makes the file: a build that one command reruns, another "
                    "repo, or an outside source; never explore, scratch or archived code")
    a_.add_argument("--why", required=True)
    a_.add_argument("--access", required=True)
    c_ = sub.add_parser("accept")
    c_.add_argument("params", nargs="*")
    c_.add_argument("--changed", action="store_true")
    k_ = sub.add_parser("check")
    for p in (a_, c_, k_):
        p.add_argument("--project", type=Path, default=Path.cwd())
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        if a.cmd == "add":
            e, copied = add(project, a.param, a.made_by, a.why, a.access, a.files)
            what = (f"{len(parse_listing((project / LISTING_DIR / (a.param + '.sha256')).read_text(encoding='utf-8'), a.param))} "
                    f"files listed in {LISTING_DIR.as_posix()}/{a.param}.sha256, " if a.files is not None else "")
            print(f"inputs: {a.param} recorded in {MANIFEST} ({what}sha256 {e['sha256'][:12]}, {e['bytes']} bytes, "
                  f"accepted {e['accepted']}). Commit {MANIFEST}{''.join(', ' + c for c in copied)}; the run-all "
                  f"script runs {' or '.join(CHECKS[lang] for lang in load_config(project)['languages'])} first.")
        elif a.cmd == "accept":
            if bool(a.params) == a.changed:
                raise KitError("name the inputs to accept, or give --changed")
            done, skipped = accept(project, a.params, a.changed)
            for line in skipped:
                print(f"inputs: not accepted: {line}")
            if done:
                listings = [f"{LISTING_DIR.as_posix()}/{p}.sha256" for p in done
                            if (project / LISTING_DIR / f"{p}.sha256").is_file()]
                print(f"inputs: accepted {', '.join(done)} in {MANIFEST}; commit it{''.join(', ' + x for x in listings)}, "
                      "saying why the new versions were taken")
            elif not skipped:
                print("inputs: nothing to accept: every input matches")
        else:
            found = check(project)
            if found:
                print("inputs: these don't match " + str(MANIFEST) + ":\n  " + "\n  ".join(found), file=sys.stderr)
                return 1
            print(f"inputs: {len(load(project)[0])} match {MANIFEST}")
    except KitError as e:
        print(f"inputs: ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
