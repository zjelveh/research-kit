"""What the pipeline runs, which code reads and writes each data file, and the files the pipeline reads but
doesn't make (frozen results spec). Everything is found by text, not by running code.

The pipeline is the run-all scripts (run_all: in research.yml, or files named run_all.R / run_all.py), the
make_numbers scripts, the library, and every code file reached from those by an invocation or an import.
"""
from __future__ import annotations

import ast
import bisect
import fnmatch
import posixpath
import re
import shlex
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from code_scan import (ARCHIVE_DIRS, READER_FILES, classify, lines_of, literals, own_path, parse_python,
                       split_comment)

CODE = (".R", ".r", ".py", ".sh")
NUMBERS = {"r": "analysis/numbers/make_numbers.R", "python": "analysis/numbers/make_numbers.py"}
DATA = re.compile(r"\.(csv|tsv|txt|parquet|feather|rds|rda|rdata|dta|xls|xlsx|json|pkl|pickle|sqlite|db|gz|zip|"
                  r"pdf|png|svg|tex|npy|npz|h5|arrow)$", re.I)
SCRIPT = re.compile(r"[\w./*{}()$-]+\.(?:R|r|py|sh)(?![\w.])")
LONG_LINE = 4000         # longer lines are skipped when looking for script names (a minified or data line)
WORD = re.compile(r"[A-Za-z_][\w-]*")
QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'")
INVOKE = re.compile(r"(?<![\w.])(?:source|sys\.source|system2?|subprocess\.\w+|Popen|runpy\.run_path|exec)\s*\(")
# python -m pkg.mod in a shell line: a word holding python (a path, $(which python)) or a $PY-like variable, with
# options before -m (-X and -W take a value)
PY_MODULE = re.compile(r"(?<![\w-])(?:\S*python[\d.]*\S*|[\"']?\$\{?\w*py\w*\}?[\"']?)"
                       r"(?:\s+(?:(?-i:-[XW])\s+[^\s-]\S*|-[A-Za-z]+))*?\s+-m\s+(\w+(?:\.\w+)*)(?![\w.])", re.I)
IMPORT = re.compile(r"^\s*(?:from\s+(\.*[\w.]*)\s+import\s+\(?\s*(\*|[\w\s,]+)|"
                    r"import\s+([\w.]+(?:\s+as\s+\w+)?(?:\s*,\s*[\w.]+(?:\s+as\s+\w+)?)*))")
PARAM = re.compile(r"(?<![\w.])param(?:_path)?\(\s*[\"']([^\"']+)[\"']")
ASSIGN = re.compile(r"^\s*([A-Za-z_.][\w.]*)\s*(?::\s*[\w.\[\], |]+?)?\s*(?:<-|=(?!=)|:=)")
TEMPLATE = re.compile(r"%[-+ 0#]*\d*(?:\.\d+)?[sdifg]|\{[^{}]*\}|\*")
READ = re.compile(r"(?<!\w)(?:read\.csv|read\.table|read\.dta|read_csv|read_tsv|read_delim|fread|readRDS|read_rds|"
                  r"read_parquet|read_feather|read_dta|read_sav|read_excel|open_dataset|readLines|load|"
                  r"read_(?:csv|parquet|feather|stata|excel|pickle|json|table|fwf|spss|hdf|sas|ipc)|"
                  r"np\.load|pickle\.load|json\.load|read_text|read_bytes|fromJSON|read_json|"
                  r"scan_csv|scan_parquet)\s*\(|(?<![\w.])open\((?![^)]*[\"'][wax][bt+]{0,2}[\"'])")
WRITE = re.compile(r"(?<![\w.])(?:write\.csv|write\.table|write_csv|write_tsv|write_delim|fwrite|saveRDS|"
                   r"write_rds|save|ggsave|pdf|png|svg|writeLines|sink|write_parquet|write_feather|write_dta|"
                   r"write_xlsx|np\.save|np\.savez|pickle\.dump|json\.dump|write_table|write_ipc|write_json|"
                   r"save_kable|gtsave|shutil\.copy\w*|shutil\.move|copyfile|file\.copy)\s*\(|"
                   r"\.(?:to_csv|to_parquet|to_feather|to_pickle|to_excel|to_stata|to_json|to_latex|savefig|"
                   r"write_text|write_bytes|save)\s*\(|"
                   r"(?<![\w.])cat\([^)]*\bfile\s*=|(?<![\w.])open\([^)]*[\"'][wax][bt+]{0,2}[\"']")
CALL = re.compile(r"([\w.$]+)\s*\(")
COPY = re.compile(r"(?<![\w.])(?:shutil\.copy\w*|shutil\.move|copyfile|file\.copy)\s*\(")
# calls that build, test or show a path: a name passed to them isn't being made
NOT_MAKERS = {"Path", "PurePath", "PurePosixPath", "file.path", "os.path.join", "os.path.exists", "exists",
              "os.path.isfile", "file.exists", "dir.exists", "print", "message", "cat", "paste", "paste0",
              "sprintf", "format", "str", "glue", "here", "normalizePath", "basename", "dirname",
              "stopifnot", "assert", "warning", "warn", "stop", "log", "info", "debug", "logging.info",
              "logging.warning", "logger.info", "relative_to", "resolve", "with_name", "with_suffix", "len"}
STATEMENT_LINES = 30     # a call spread over more lines than this is read in pieces


# --- files and the pipeline ------------------------------------------------------------------------------

def code_files(names: list[str], cfg: dict) -> list[str]:
    """The R, Python and shell files among these names that are the project's own, and the run-all files."""
    extra = set(cfg.get("run_all", []))
    return sorted(f for f in names if (f.endswith(CODE) or f in extra) and own_path(f, cfg))


def run_alls(cfg: dict, files: list[str], library: list[str]) -> list[str] | None:
    """The run-all scripts: run_all: in research.yml, or the files named run_all.R or run_all.py that aren't
    tests, explore or archived. None when the project has none."""
    if "run_all" in cfg:
        found = [f for f in cfg["run_all"] if f in set(files)]
    else:
        found = [f for f in files if PurePosixPath(f).name in ("run_all.R", "run_all.py")
                 and classify(f, library) not in ("test", "explore", "archive")]
    return found or None


def is_run_all(rel: str, cfg: dict) -> bool:
    return PurePosixPath(rel).stem == "run_all" or rel in cfg.get("run_all", [])


def _shell_code(line: str) -> str:
    """A shell line without its comment: # at the start of a word (also after ` ; ( |, as in `# note`)."""
    m = re.search(r"(?:^|[\s`;(|])#", line)
    return line[:m.start()] if m else line


def _parsed(text: str) -> ast.Module | None:
    """The syntax tree, when its lines are the text's lines split at \\n (a lone \\r ends a line for Python, not
    for git); None when it doesn't parse."""
    if "\r" in text.replace("\r\n", ""):
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return parse_python(text)


def _blocks(tree: ast.Module):
    """The tree's statements, block by block (ast.walk would visit every expression too)."""
    todo = [tree]
    while todo:
        node = todo.pop()
        yield node
        for name in ("body", "orelse", "finalbody", "handlers", "cases"):
            if isinstance(block := getattr(node, name, None), list):
                todo += [s for s in block if isinstance(s, ast.AST)]


def _blanked(lines: list[str], tree: ast.Module) -> list[str]:
    """The lines with the tree's docstrings blanked."""
    lines = list(lines)
    for node in _blocks(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
            d = body[0]
            for i in range(d.lineno - 1, (d.end_lineno or d.lineno)):
                lines[i] = ""
    return lines


def without_docstrings(text: str) -> str:
    """Python source with its docstrings blanked (line numbers kept); the text itself if it doesn't parse."""
    tree = _parsed(text)
    return text if tree is None else "\n".join(_blanked(text.split("\n"), tree))


def _code(f: str, line: str, shell: bool = False) -> str:
    return _shell_code(line) if shell or f.endswith(".sh") else split_comment(line)[0]


def _by_path(files: list[str], m: str) -> set[str]:
    pat = re.sub(r"\$(?:\{\w+\}|\(\w+\)|\w+)/", "*/", m).removeprefix("./")
    if "*" in pat:
        return {g for g in files if fnmatch.fnmatch(g, pat) or fnmatch.fnmatch(g, "*/" + pat)}
    return {g for g in files if g == pat or g.endswith("/" + pat)}


def _in_list(files: set[str], reader: str, name: str) -> str | None:
    """A path as one of these files, tried from the reader's folder and each folder above, `..` normalised, as
    resolve() does on the disk."""
    if name.startswith("/"):
        return None
    folder = PurePosixPath(reader).parent
    for d in [folder, *folder.parents]:
        if (cand := posixpath.normpath(f"{d.as_posix()}/{name}")) in files:
            return cand
    return None


def _shell_names(c: str, reader: str, folders: set[str]) -> list[str]:
    """A shell line's bare words that may name scripts: a path gives only its last part, when that has no extension
    and the path isn't one of the project's folders (after a leading $VAR/, from the reader's folder and up); a data
    file name, a module after -m and a folder after cd give none."""
    tokens = SHELL_WORD.findall(QUOTED.sub('""', c))
    words = []
    for before, t in zip(["", *tokens], tokens):
        if before in ("-m", "cd"):
            continue
        if "/" in t:
            rest = re.sub(r'^(?:""|\$(?:\{\w+\}|\(\w+\)|\w+))/', "", t).rstrip("/")
            last = t.rsplit("/", 1)[1]
            words += [last] if WORD.fullmatch(last) and not _in_list(folders, reader, rest) else []
        elif not DATA.search(t):
            words += WORD.findall(t)
    return [w for w in words if len(w) > 3]


def _pieces(c: str) -> list[str]:
    """A statement split at ; outside quotes."""
    bare = QUOTED.sub(lambda m: "_" * len(m.group()), c)
    cuts = [i for i, ch in enumerate(bare) if ch == ";"]
    return [c[a + 1:b] for a, b in zip([-1, *cuts], [*cuts, len(c)])]


def py_imports(c: str) -> list[tuple[str, list[str]]]:
    """The imports in a Python statement: (module as written, the names imported from it); relative modules keep
    their dots, and `import a as x, b` gives each module with no names."""
    out = []
    for piece in _pieces(c):
        if not (m := IMPORT.match(piece)):
            continue
        if m.group(1) is not None:
            items = [] if m.group(2) == "*" else [x.split()[0] for x in m.group(2).split(",") if x.split()]
            out.append((m.group(1), items))
        else:
            out += [(x.split()[0], []) for x in m.group(3).split(",") if x.split()]
    return out


def _relative(importer: str, module: str) -> str | None:
    """A relative import's module as a path without .py: one dot is the importer's folder, each further dot one
    folder up; None above the project root."""
    dots = len(module) - len(module.lstrip("."))
    parts = list(PurePosixPath(importer).parent.parts)
    if dots - 1 > len(parts):
        return None
    rest = module[dots:]
    return "/".join(parts[:len(parts) - dots + 1] + (rest.split(".") if rest else []))


def follow(texts: dict[str, str], starts: list[str], library: list[str], numbers: list[str] = (),
           cleaned: bool = False, unique_stems: bool = False) -> set[str]:
    """The pipeline: the starting scripts, the make_numbers scripts, the library, and every code file they reach.
    cleaned: Python texts already have their docstrings blanked; unique_stems: a shell word reaches a script by its
    stem only when no other code file shares that stem."""
    files = sorted(texts)
    known = set(files)
    cls = {g: classify(g, library) for g in files}
    stems = defaultdict(set)
    for g in files:
        if not g.endswith(".sh") and cls[g] != "archive":
            stems[PurePosixPath(g).stem].add(g)
    modules = {g.removesuffix(".py").removesuffix("/__init__"): g for g in files if g.endswith(".py")}
    folders = {d.as_posix() for g in files for d in PurePosixPath(g).parents if d.parts}
    start_set = set(starts)

    def shell_like(f: str) -> bool:
        return f.endswith(".sh") or (f in start_set and not f.endswith((".R", ".r", ".py")))

    def module(name: str, importer: str) -> set[str]:
        dotted = name.replace(".", "/")
        found = {g for mod, g in modules.items() if mod == dotted or mod.endswith("/" + dotted)}
        if len(found) > 1:   # several by that name: the one beside the importer, then the library's
            here = PurePosixPath(importer).parent.as_posix()
            beside = {g for g in found if g.removesuffix(".py").removesuffix("/__init__") ==
                      (dotted if here == "." else f"{here}/{dotted}")}
            found = beside or {g for g in found if cls[g] == "library"} or found
        return found

    def exact(path: str) -> set[str]:
        return {g for g in (f"{path}.py", f"{path}/__init__.py" if path else "__init__.py") if g in known}

    def script_path(m: str, reader: str) -> set[str]:
        """A shell file's script path: after a leading $VAR/, resolved from the file's folder and each folder above
        as a run-all's steps are, else by its ending (for $VAR/x.py, not an archived copy); a path with another
        variable or a glob by its pattern."""
        rest = m[v.end():] if (v := LEADING_VAR.match(m)) else m
        if "$" in rest or "*" in rest:
            return _by_path(files, m)
        if (hit := _in_list(known, reader, rest)):
            return {hit}
        if v is None:
            return _by_path(files, m)
        rest = rest.removeprefix("./")
        return {g for g in files if (g == rest or g.endswith("/" + rest)) and cls[g] != "archive"}

    def reached(f: str) -> set[str]:
        out = set()
        shell, run_all = shell_like(f), f in start_set
        text = without_docstrings(texts[f]) if f.endswith(".py") and not cleaned else texts[f]
        if shell:
            for line in lines_of(text):
                c = _code(f, line, True)
                # "$SRC"/x.py and "$(dirname "$0")/x.py" read as $SRC/x.py and $CMD/x.py
                unquoted = re.sub(r"[\"'](\$\{?\w+\}?)[\"']", r"\1", SHELL_SUBST.sub("$CMD", c))
                for m in (SCRIPT.findall(unquoted) if len(c) < LONG_LINE else []):
                    out |= script_path(m, f)
                for w in _shell_names(c, f, folders):
                    if not unique_stems or len(stems.get(w, ())) == 1:
                        out |= stems.get(w, set())
                for m in PY_MODULE.finditer(c):
                    out |= module(m.group(1), f)
            return out - {f}
        for _, c in statements(f, text):
            if (run_all or INVOKE.search(c)) and len(c) < LONG_LINE:
                for m in SCRIPT.findall(c):
                    out |= _by_path(files, m)
            for mod, items in (py_imports(c) if f.endswith(".py") else []):
                if not mod.startswith("."):
                    for name in [mod, *(f"{mod}.{n}" for n in items)]:
                        out |= module(name, f)
                elif (base := _relative(f, mod)) is not None:   # from . import x: the folder's __init__.py
                    out |= exact(base) if mod.strip(".") else {"/".join(filter(None, (base, "__init__.py")))} & known
                    for n in items:
                        out |= exact("/".join(filter(None, (base, n))))
        return out - {f}

    lib = [f for f in files if cls[f] == "library"]
    run, todo = set(), [f for f in [*starts, *numbers, *lib] if f in texts]
    while todo:
        f = todo.pop()
        if f not in run:
            run.add(f)
            todo += sorted(reached(f) - run)
    return run


# --- reads and writes ------------------------------------------------------------------------------------

def statements(f: str, text: str) -> list[tuple[int, str]]:
    """The file's code as statements: lines joined while a ( or [ is open, or in Python after a line ending in \\,
    with the first line's number."""
    out, cur, start, depth = [], [], 0, 0
    py = f.endswith(".py")
    for n, line in enumerate(lines_of(text), 1):
        c = _code(f, line)
        if not cur:
            start = n
        more = py and c.rstrip().endswith("\\")
        cur.append(c.rstrip()[:-1] if more else c)
        bare = QUOTED.sub("", c)
        depth += sum(ch in "([" for ch in bare) - sum(ch in ")]" for ch in bare)
        if (depth <= 0 and not more) or len(cur) >= STATEMENT_LINES:
            out.append((start, " ".join(cur)))
            cur, depth = [], 0
    if cur:
        out.append((start, " ".join(cur)))
    return out


def data_name(s: str, root: str | None = None) -> str | None:
    """A string as a data name: templates read as globs, an absolute path inside the project made relative;
    None when it isn't one (no data extension, no real stem, or outside the project)."""
    s = s.strip()
    if not DATA.search(s):
        return None
    if s.startswith("/"):
        if not root or not s.startswith(root.rstrip("/") + "/"):
            return None
        s = s[len(root.rstrip("/")) + 1:]
    s = TEMPLATE.sub("*", s).removeprefix("./")
    stem = PurePosixPath(s).name.rsplit(".", 1)[0].replace("*", "")
    return s if re.search(r"[A-Za-z0-9]", stem) else None


def _span(c: str, open_at: int) -> str:
    """The text inside the parentheses that open at c[open_at]."""
    d = 0
    for j in range(open_at, len(c)):
        d += c[j] == "("
        d -= c[j] == ")"
        if d == 0:
            return c[open_at:j + 1]
    return c[open_at:]


@dataclass
class Uses:
    reads: dict = field(default_factory=lambda: defaultdict(list))     # name -> [line]
    writes: dict = field(default_factory=lambda: defaultdict(list))    # strict
    loose: dict = field(default_factory=lambda: defaultdict(list))     # strict, plus names passed to any call


def _first_arg(span: str) -> str:
    """The first top-level argument inside a call's parentheses (span starts at the "(")."""
    d = 0
    for j, ch in enumerate(span):
        d += ch in "([{"
        d -= ch in ")]}"
        if ch == "," and d == 1:
            return span[1:j]
    return span[1:-1]


def _args(span: str) -> list[str]:
    """The top-level arguments inside a call's parentheses (span starts at the "("), commas in strings kept."""
    bare = QUOTED.sub(lambda m: "_" * len(m.group()), span)
    out, d, start = [], 0, 1
    for j, ch in enumerate(bare):
        d += ch in "([{"
        d -= ch in ")]}"
        if (ch == "," and d == 1) or d == 0:
            out.append(span[start:j])
            start = j + 1
        if d == 0:
            break
    else:
        out.append(span[start:])
    return out[:-1] if out and not out[-1].strip() else out


def _unquoted(c: str) -> str:
    """The code with the strings' contents blanked, but for what is inside {...} (f-strings, glue)."""
    def blank(m: re.Match) -> str:
        s = m.group()
        kept = "".join(x if x.startswith("{") else " " * len(x) for x in re.split(r"(\{[^{}]*\})", s[1:-1]))
        return s[0] + kept + s[-1]
    return QUOTED.sub(blank, c)


# --- reading helpers: functions that read a parameter (a read through a helper's argument) --------------------

R_DEF = re.compile(r"^\s*([A-Za-z.][\w.]*)\s*(?:<-|=)\s*function\s*\(")
DEF_BEFORE = re.compile(r"(?:^|\s)def\s+$")              # before the name a Python def line defines
KEYWORD = re.compile(r"^\s*([A-Za-z_.][\w.]*)\s*=(?!=)")
FILE_KEYS = {"file", "path", "con", "filepath_or_buffer", "fname", "source"}   # a read call's file argument
WRITE_KEYS = {"file", "path", "filename", "con", "fname", "path_or_buf", "dst", "to"}   # a write call's target
PATH_FIRST = {"ggsave", "pdf", "png", "svg", "sink", "np.save", "np.savez", "open"}   # writes whose path comes first
WORDS = {"py": re.compile(r"(?<![\w.])[A-Za-z_]\w*(?!\w)(?!\s*=(?!=))"),     # names, not keywords or attributes
         "r": re.compile(r"(?<![\w.$])[A-Za-z.][\w.]*(?![\w.])(?!\s*=(?!=))")}


def _lang(f: str) -> str:
    return "py" if f.endswith(".py") else "r"


def _words(text: str, lang: str) -> set[str]:
    return set(WORDS[lang].findall(_unquoted(text)))


def _receiver(c: str, dot: int) -> str:
    """The expression before the "." at c[dot]: a name, or a bracketed call or group with the name before it."""
    j = len(c[:dot].rstrip())
    if j and c[j - 1] in ")]":
        d = 0
        for k in range(j - 1, -1, -1):
            d += (c[k] in ")]") - (c[k] in "([")
            if d == 0:
                return c[k - len(re.search(r"[\w.]*$", c[:k]).group()):j]
        return c[:j]
    return re.search(r"[\w.]*$", c[:j]).group()


def _calls(c: str, lang: str, wanted) -> list[tuple[str, list[str]]]:
    """The calls in a statement to these names (by the name's last part): (name, its arguments); not the name a
    def line defines."""
    out = []
    for m in CALL.finditer(c):
        name = re.split(r"\." if lang == "py" else r"\$", m.group(1))[-1]
        if name in wanted and not DEF_BEFORE.search(c[:m.start()]):
            out.append((name, _args(_span(c, m.end() - 1))))
    return out


@dataclass
class Helper:
    file: str
    line: int
    lang: str
    params: list        # the parameters filled by position, in order (Python: no self or cls; R: up to ...)
    names: set          # the parameters a call can give by name
    defaults: dict      # parameter -> its default value's text
    body: list          # the body's statements [(line, code)]
    top: set            # the lines of the statements at the body's top level (not inside an if or a loop)
    reads: set = field(default_factory=set)     # the read positions
    written: set = field(default_factory=set)   # the names the body writes to


@dataclass
class Helpers:
    by_name: dict       # (lang, name) -> [Helper] that read a parameter
    defined: dict       # file -> the names of the functions it defines
    files: set          # the files the definitions were read from

    def of(self, lang: str, name: str, caller: str, own: set) -> list:
        """The helpers a call names: the calling file's own definition first, else every pipeline one."""
        found = self.by_name.get((lang, name), [])
        return [h for h in found if h.file == caller] if name in own else found


def _bound(h: Helper, args: list[str]) -> list[str]:
    """The arguments a call passes to the helper's read positions: keywords by name, the others by position (in R,
    filling the parameters not given by name)."""
    named, pos, starred = {}, [], False
    for a in args:
        if (k := KEYWORD.match(a)):
            named[k.group(1)] = a[k.end():]
        elif a.lstrip().startswith("*"):
            starred = True                       # *xs: the later positions are unknown
        elif not starred:
            pos.append(a)
    free = h.params if h.lang == "py" else [p for p in h.params if p not in named]
    out = [v for k, v in named.items() if k in h.reads and k in h.names]
    for p, a in zip(free, pos):
        if p == "...":
            break
        if p in h.reads:
            out.append(a)
    return out


def _read_words(c: str, lang: str) -> set[str]:
    """The names a statement reads from: a read call's first argument or file argument, the receiver of
    .read_text() or .read_bytes(), a copy's source. An open() whose mode isn't a literal may write: not a read."""
    texts = []
    for m in READ.finditer(c):
        args = _args(_span(c, m.end() - 1))
        pos = [a for a in args if not KEYWORD.match(a)]
        if m.group().startswith("open"):
            mode = pos[1:2] + [a[k.end():] for a in args if (k := KEYWORD.match(a)) and k.group(1) == "mode"]
            if mode and not QUOTED.fullmatch(mode[0].strip()):
                continue
        texts += pos[:1] + [a[k.end():] for a in args if (k := KEYWORD.match(a)) and k.group(1) in FILE_KEYS]
        if m.group().startswith(("read_text", "read_bytes")) and c[:m.start()].rstrip().endswith("."):
            texts.append(_receiver(c, len(c[:m.start()].rstrip()) - 1))
    for m in COPY.finditer(c):
        texts += _args(_span(c, m.end() - 1))[:1]
    return set().union(*(_words(t, lang) for t in texts))


def _written_words(c: str, lang: str) -> set[str]:
    """The names a statement writes to: a write's target, which is its path argument (the first for ggsave(), pdf(),
    open() and the .to_csv()-like methods, else the second, after the data or a copy's source; or file=, path=,
    filename=, con= and the like) and the receiver of a .to_csv()-like method; not a name shown or plotted."""
    out = set()
    for m in WRITE.finditer(c):
        args = _args(_span(c, c.index("(", m.start())))
        pos = [a for a in args if not KEYWORD.match(a)]
        method, call = m.group().startswith("."), re.match(r"\.?([\w.]+)", m.group()).group(1)
        if call in ("write_text", "write_bytes") or (call in ("cat", "save") and not method):
            targets = []                         # the content, or R's objects: the file is file=
        else:
            targets = pos[0 if method or call in PATH_FIRST else 1:][:1]
        targets += [a[k.end():] for a in args if (k := KEYWORD.match(a)) and k.group(1) in WRITE_KEYS]
        if method:
            targets.append(_receiver(c, m.start()))
        out = out.union(*(_words(t, lang) for t in targets))
    return out


def _r_dangling(c: str) -> bool:
    """An R if (...), for (...), while (...) or else whose body is the next line's statement."""
    s = re.sub(r"^\}\s*", "", QUOTED.sub('""', c).strip())
    m = re.match(r"(?:else\s+)?(?:if|for|while)\s*\(", s)
    return s == "else" or bool(m) and m.end() - 1 + len(_span(s, m.end() - 1)) == len(s)


def _r_body(stmts: list, i: int, rest: str) -> tuple[list, set]:
    """An R function's body: the braces after its parameters (cut at the closing one), or the one statement after;
    and the lines of the statements at its top level (not under an if, a loop or an else)."""
    n = stmts[i][0]
    if not rest.strip():
        if i + 1 >= len(stmts):
            return [], set()
        i += 1
        n, rest = stmts[i]
    if not rest.lstrip().startswith("{"):
        return [(n, rest)], {n}
    body, top, depth, c, dangling = [], set(), 0, rest, False
    while True:
        if depth <= 1 and not dangling:
            top.add(n)
        dangling = depth == 1 and _r_dangling(c)
        for at, ch in enumerate(QUOTED.sub(lambda m: "_" * len(m.group()), c)):
            depth += (ch == "{") - (ch == "}")
            if ch == "}" and depth <= 0:         # the closing brace: what the joiner carried past it isn't body
                return body + [(n, c[:at + 1])], top
        body.append((n, c))
        i += 1
        if i >= len(stmts):
            return body, top
        n, c = stmts[i]


def _r_defs(f: str, stmts: list) -> list[tuple[str, Helper]]:
    """The functions an R file defines at a statement's start (name <- function(...))."""
    out = []
    for i, (n, c) in enumerate(stmts):
        if not (m := R_DEF.match(c)):
            continue
        span = _span(c, m.end() - 1)
        params, defaults = [], {}
        for a in _args(span):
            k = KEYWORD.match(a)
            params.append(k.group(1) if k else a.strip())
            if k:
                defaults[k.group(1)] = a[k.end():]
        body, top = _r_body(stmts, i, c[m.end() - 1 + len(span):])
        out.append((m.group(1), Helper(f, n, "r", params, set(params) - {"..."}, defaults, body, top)))
    return out


def _segment(lines: list[str], node: ast.AST) -> str:
    """A node's text (ast's columns count UTF-8 bytes); ast.get_source_segment splits the whole file each time."""
    chunk = "\n".join(lines[node.lineno - 1:node.end_lineno]).encode("utf-8")
    cut = len(chunk) - len(lines[node.end_lineno - 1].encode("utf-8")) + node.end_col_offset
    return chunk[node.col_offset:cut].decode("utf-8", errors="replace")


def _py_defs(f: str, text: str, stmts: list) -> list[tuple[str, Helper]]:
    """The functions a Python file defines, at any nesting, by ast (parsed from the text itself: blanking a
    docstring-only body would leave it unparsable); their bodies are the file's statements (docstrings blanked)
    from the body's first line to the function's last, split again where a statement runs past either end."""
    text = text.removeprefix("﻿")
    if (tree := _parsed(text)) is None:
        return []
    raw, starts = lines_of(text), [n for n, _ in stmts]
    lines, out = _blanked(raw, tree), []

    def split(chunk: list[str], start: int) -> list:
        return [(n + start - 1, c) for n, c in statements(f, "\n".join(chunk))]

    for node in _blocks(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        a = node.args
        positional = a.posonlyargs + a.args
        defaults = {x.arg: _segment(raw, d) for x, d in
                    [*zip(positional[len(positional) - len(a.defaults):], a.defaults),
                     *((x, d) for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None)]}
        params, names = [x.arg for x in positional], {x.arg for x in a.args + a.kwonlyargs}
        if params and params[0] in ("self", "cls"):
            names.discard(params.pop(0))
        b, end = node.body[0], node.end_lineno   # b's line is empty when a docstring was blanked
        k = bisect.bisect_left(starts, b.lineno)
        k += k < len(starts) and starts[k] == node.lineno      # def f(p): return x, the def line's own statement
        j = bisect.bisect_right(starts, end)
        body = stmts[k:j]
        if k == len(starts) or starts[k] != b.lineno:          # the body starts on the def's (last) line
            first = lines[b.lineno - 1].encode("utf-8")[b.col_offset:].decode("utf-8", errors="replace")
            body = split([first, *lines[b.lineno:min(starts[k] - 1 if k < len(starts) else end, end)]],
                         b.lineno) + body
        if j > k and (starts[j] - 1 if j < len(starts) else len(lines)) > end:   # carried past the end
            body = body[:-1] + split(lines[starts[j - 1] - 1:end], starts[j - 1])
        out.append((node.name, Helper(f, node.lineno, "py", params, names, defaults, body,
                                      {s.lineno for s in node.body})))
    return out


def reading_helpers(texts: dict[str, str], stmts: dict[str, list], files, base: Helpers | None = None) -> Helpers:
    """The functions these files define, R and Python, and which of their parameters they read: a parameter in a
    read call's first or file argument, or passed to another helper's read position (repeated until nothing
    changes); not one the body writes, or reassigns at its top level from something that doesn't use it.
    base: helpers already read (the pipeline's), which these files' calls may use too."""
    defined, defs = defaultdict(set), defaultdict(list)
    for f in sorted(files):
        if f.endswith(".py"):
            found = _py_defs(f, texts[f], stmts[f] if f in stmts else statements(f, without_docstrings(texts[f])))
        elif f.endswith((".R", ".r")) and f in stmts:
            found = _r_defs(f, stmts[f])
        else:
            continue
        for name, h in found:
            defined[f].add(name)
            defs[(h.lang, name)].append(h)
    every = [h for hs in defs.values() for h in hs]
    known = defaultdict(list)                    # what a call may name: these definitions and base's helpers
    for key, hs in [*(base.by_name.items() if base else []), *defs.items()]:
        known[key] += hs
    out = Helpers(known, {**(base.defined if base else {}), **defined}, set(files) | (base.files if base else set()))
    wanted = {lang: {name for (la, name) in known if la == lang} for lang in ("py", "r")}
    steps = []                                   # per helper: [(line, names read, calls, (assigned name, uses itself))]
    for h in every:
        steps.append([(n, _read_words(c, h.lang), _calls(c, h.lang, wanted[h.lang]),
                       (m.group(1), m.group(1) in _words(c[m.end():], h.lang)) if (m := ASSIGN.match(c))
                       else (None, False)) for n, c in h.body])
        h.written = set().union(*(_written_words(c, h.lang) for _, c in h.body))
    changed = True
    while changed:
        changed = False
        for h, st in zip(every, steps):
            params, reads, dropped = set(h.params) | h.names, set(), set()
            for n, words, calls, (target, keeps) in st:
                for name, args in calls:
                    for g in out.of(h.lang, name, h.file, defined[h.file]):
                        words = words | set().union(*(_words(a, h.lang) for a in _bound(g, args)))
                reads |= (words & params) - dropped
                if target in params and not keeps and n in h.top:
                    dropped.add(target)
            reads -= h.written | {"..."}
            if reads != h.reads:
                h.reads, changed = reads, True
    out.by_name = {key: [h for h in hs if h.reads] for key, hs in known.items() if any(h.reads for h in hs)}
    return out


def uses(f: str, text: str, params: dict[str, str], root: str | None = None, cleaned: bool = False,
         stmts: list | None = None, helpers: Helpers | None = None) -> Uses:
    """The data names one R or Python file reads and writes, with the line each statement starts on.
    cleaned: docstrings already blanked; stmts: the file's statements, when already split; helpers: the pipeline's
    reading helpers, whose calls read what their read positions are given (the file's own definitions first)."""
    u = Uses()
    if not f.endswith((".R", ".r", ".py")):
        return u
    if stmts is None:
        stmts = statements(f, without_docstrings(text) if f.endswith(".py") and not cleaned else text)
    lang, own, wanted = _lang(f), set(), set()
    if helpers is not None:
        if f not in helpers.files:               # a file outside the pipeline: its own definitions too
            helpers = reading_helpers({f: text}, {f: stmts}, [f], helpers)
        own = helpers.defined.get(f, set())
        wanted = {name for (la, name) in helpers.by_name if la == lang}

    def direct(c: str) -> set[str]:
        names = {n for s in literals(c) if (n := data_name(s, root))}
        return names | {n for p in PARAM.findall(c) if p in params and (n := data_name(params[p], root))}

    def through_helpers(c: str, names_of) -> set[str]:
        out = set()
        for name, args in (_calls(c, lang, wanted) if wanted else []):
            for h in helpers.of(lang, name, f, own):
                for a in _bound(h, args):
                    out |= names_of(a)
        return out

    held = defaultdict(set)
    for _, c in stmts:      # a frame read from a file, directly or by a helper, holds nothing, nor does a definition
        if (m := ASSIGN.match(c)) and (names := direct(c)) and not READ.search(c) and not WRITE.search(c) \
                and not R_DEF.match(c) and not through_helpers(c, direct):
            held[m.group(1)] |= names
    used = re.compile(r"(?<![\w.])(" + "|".join(re.escape(v) for v in sorted(held, key=len, reverse=True))
                      + r")(?!\w)") if held else None

    def names_in(c: str, assigned: str | None = None) -> set[str]:
        names = direct(c)
        if used:
            for v in set(used.findall(_unquoted(c))) - {assigned}:
                names |= held[v]
        return names

    written = set()                              # templates a write statement names (resume files read back)
    direct_reads, helper_reads = set(), defaultdict(list)
    for h in (h for hs in (helpers.by_name.values() if helpers is not None else []) for h in hs if h.file == f):
        for p in h.reads & set(h.defaults):      # def load(path=param_path("x")): read at the definition
            for name in names_in(h.defaults[p]):
                u.reads[name].append(h.line)
                helper_reads[name].append(h.line)
    for n, c in stmts:
        target = (m.group(1) if (m := ASSIGN.match(c)) else None)
        names = names_in(c, target)
        if not names:
            continue
        read = set()
        for m in READ.finditer(c):
            read |= names_in(_span(c, m.end() - 1) if c[m.end() - 1] == "(" else c[m.end() - 1:], target)
        for m in COPY.finditer(c):                   # copy(src, dest): the source is read
            read |= names_in(_first_arg(_span(c, m.end() - 1)), target)
        by_helper = through_helpers(c, lambda a: names_in(a, target))
        direct_reads |= read
        for name in read | by_helper:
            u.reads[name].append(n)
        for name in by_helper - read:
            helper_reads[name].append(n)
        if WRITE.search(c):
            for name in names - read - by_helper:
                if "*" not in name:              # a template can't be a strict write of one file
                    u.writes[name].append(n)
                else:
                    written.add(name)
                u.loose[name].append(n)
        elif not read and not target:            # an assignment only holds its names; a def line calls nothing
            for m in CALL.finditer(c):
                if m.group(1) not in NOT_MAKERS and m.group(1).rsplit(".", 1)[-1] not in NOT_MAKERS \
                        and not DEF_BEFORE.search(c[:m.start()]):
                    for name in names_in(_span(c, m.end() - 1), target) - by_helper:
                        u.loose[name].append(n)
    for n, c in stmts:                           # a param's name in a string: param_path(key) over a list of keys
        if not READ.search(c):
            for s in set(literals(c)) - set(PARAM.findall(c)):
                if s in params and (name := data_name(params[s], root)):
                    u.loose[name].append(n)
    for name in list(u.loose):    # a file doesn't make what it reads, unless it writes it; a read through a helper
        first = min(u.loose[name])  # counts only before the make (not a checksum of the file's own output)
        if name not in u.writes and name not in written and (any(same(name, r) for r in direct_reads) or any(
                same(name, r) and min(at) <= first for r, at in helper_reads.items())):
            del u.loose[name]
    return u


def same(a: str, b: str) -> bool:
    """Two data names name the same file: equal, or one ends with "/" plus the other; globs match as globs."""
    a, b = a.removeprefix("./"), b.removeprefix("./")
    if "*" in a or "*" in b:
        return any(fnmatch.fnmatchcase(x, y) or fnmatch.fnmatchcase(x, "*/" + y)
                   for x, y in ((a, b), (b, a)) if "*" in y)
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


# --- what the pipeline reads but doesn't make ------------------------------------------------------------

@dataclass
class Unmade:
    name: str
    readers: list     # [(file, line)]
    writers: list     # [(file, line)]
    note: str = ""    # the paper's: a header note, or what to do about an include the kit can't follow
    prose: bool = False   # the paper's: a .tex holding no table, perhaps part of the text
    kind: str = "file"    # "include": an include the kit can't follow, named by its place and text


@dataclass
class Graph:
    run: set
    uses: dict        # file -> Uses
    cls: dict         # file -> class
    stmts: dict       # file -> statements (R and Python files)
    helpers: Helpers | None = None    # the pipeline's reading helpers, for a file read later (the gate's)


def graph(texts: dict[str, str], starts: list[str], library: list[str], params: dict[str, str],
          numbers: list[str] = (), root: str | None = None, only_run: bool = False) -> Graph:
    """The pipeline and every file's reads and writes (only_run: just the pipeline's files)."""
    clean = {f: without_docstrings(t) if f.endswith(".py") else t for f, t in texts.items()}
    run = follow(clean, starts, library, numbers, cleaned=True)
    keep = [f for f in clean if f.endswith((".R", ".r", ".py")) and (not only_run or f in run)]
    stmts = {f: statements(f, clean[f]) for f in keep}
    helpers = reading_helpers(texts, stmts, run)
    return Graph(run, {f: uses(f, texts[f], params, root, False, stmts[f], helpers) for f in keep},
                 {f: classify(f, library) for f in texts}, stmts, helpers)


def readers_of(g: Graph) -> dict[str, list]:
    """Data name -> [(file, line)] read by pipeline files that aren't tests, explore or archived."""
    out = defaultdict(list)
    for f in g.run:
        if g.cls[f] not in ("test", "explore", "archive") and f in g.uses:
            for name, lines in g.uses[f].reads.items():
                out[name] += [(f, n) for n in lines]
    return out


def made_by_pipeline(g: Graph, name: str) -> list:
    """(file, line) where a pipeline file that isn't archived writes this name (loose). A reached file named like
    a test (run_x_test.py) counts: being generous here only removes findings."""
    return sorted((f, n) for f in g.run if g.cls[f] != "archive" and f in g.uses
                  for m, lines in g.uses[f].loose.items() if same(m, name) for n in lines)


def strict_writers(g: Graph, name: str) -> list:
    return sorted((f, n) for f, u in g.uses.items() for m, lines in u.writes.items() if same(m, name)
                  for n in lines)


def unmade(g: Graph, frozen_paths: list[str]) -> list[Unmade]:
    """Files the pipeline reads, that some code file writes, that no pipeline file writes, and that frozen.yml
    doesn't declare; same-file names merged into the longest."""
    out = []
    for name, at in readers_of(g).items():
        if any(same(name, fz) for fz in frozen_paths) or made_by_pipeline(g, name):
            continue
        ws = strict_writers(g, name)
        if ws:
            out.append(Unmade(name, sorted(set(at)), ws))
    return merged(out)


def merged(items: list[Unmade]) -> list[Unmade]:
    out: list[Unmade] = []
    for x in sorted(items, key=lambda x: (-len(x.name), x.name)):
        hit = next((o for o in out if same(o.name, x.name)), None)
        if hit:
            hit.readers = sorted(set(hit.readers) | set(x.readers))
            hit.writers = sorted(set(hit.writers) | set(x.writers))
        else:
            out.append(Unmade(x.name, list(x.readers), list(x.writers)))
    return sorted(out, key=lambda x: x.name)


# --- the paper's results (the release audit's and the map's) ---------------------------------------------

WRITER_HEADER = re.compile(r"% Generated by ([^;]+);")       # the kit table writer's first line
MARKUP = re.compile(r"\\(?:toprule|midrule|bottomrule|hline|cline|cmidrule|multicolumn|multirow|addlinespace|"
                    r"includegraphics|addplot|draw)\b|&[^\n]*\\\\")    # a table's or figure's body, unwrapped
TABLE_TEX = re.compile(r"\\begin\{(?:tabular|tabularx|longtable|table|threeparttable|tikzpicture|figure)")
OK_LINE = re.compile(r"[#%]\s*release-ok:\s*\S")
UNFOLLOWED = ("an include the kit can't follow: write its path out (or as a plain path macro) so the package knows "
              "the file, or clear it with % release-ok: <reason> on that line (or release_ok: keyed by the include's "
              "text)")


@dataclass
class PaperFile:
    path: Path                # resolved
    rel: str | None           # as the project names it: <paper_dir>/... in the paper folder, else from the project
    at: list                  # [(rel, line)] where the manuscript includes it; includers outside both left out
    writers: list = field(default_factory=list)   # the pipeline files that write it
    note: str | None = None   # its header names a script the pipeline doesn't run
    kept: bool = False        # cleared by release_ok: or by % release-ok: on an include line


@dataclass
class PaperResults:
    doc: object               # check_bib.manuscript's reading of the paper
    files: list               # [PaperFile]
    unfollowed: list          # [(include, the file naming it as the project names it or its path, line, kept)]


def paper_results(project: Path, cfg: dict, paper: Path, g: Graph, run: list[str], texts: dict[str, str],
                  params: dict[str, str], doc=None) -> PaperResults:
    """paper_included's files, each with its pipeline writers. run: the pipeline files that aren't tests or
    archived; params: the pipeline's parameters; doc: the manuscript, when already read."""
    found = paper_included(project, cfg, paper, doc)
    for x in found.files:
        if x.rel is not None:
            x.writers, x.note = paper_writers(g, run, texts, params, x.path, x.rel)
    return found


def paper_included(project: Path, cfg: dict, paper: Path, doc=None) -> PaperResults:
    """The files the manuscript includes, archive folders skipped, but the main files, numbers.tex, the notation
    file and a .tex that includes others; and the includes the kit can't follow. Their writers aren't looked for.
    doc: the manuscript, when already read (an earlier call's .doc), so a map walks it once."""
    import check_bib
    root, real = project.resolve(), paper.resolve()      # the paper folder may be a link elsewhere
    pdir = PurePosixPath(cfg["paper_dir"]).as_posix().rstrip("/")
    ok, seen = cfg.get("release_ok", {}), {}

    def rel_of(f: Path) -> str | None:
        """A reached file as the project names it: <paper_dir>/... inside the paper folder, else from the root."""
        if real in f.parents:
            return f"{pdir}/{f.relative_to(real).as_posix()}"
        if root in f.parents:
            return f.relative_to(root).as_posix()
        return None

    def cleared(rel: str, n: int) -> bool:
        """The line ends with % release-ok: <reason>."""
        if rel not in seen:
            try:
                seen[rel] = lines_of((project / rel).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                seen[rel] = []
        return 0 < n <= len(seen[rel]) and bool(OK_LINE.search(seen[rel][n - 1]))

    globs = cfg["lint"]["paper"]["globs"]
    skip = frozenset(ARCHIVE_DIRS)
    if doc is None:
        doc = check_bib.manuscript(paper, globs, skip)
    roots = {q.resolve() for gl in globs for q in paper.glob(gl)
             if q.is_file() and not check_bib.in_dirs(q.relative_to(paper), skip)}
    kit = {(project / cfg[k]).resolve() for k in ("numbers_tex", "notation_tex")}
    parents = {q for ats in doc.included_at.values() for q, _ in ats}
    files = []
    for f in sorted(set(doc.files) | set(doc.graphics)):
        if f in roots or f in kit or (f.suffix == ".tex" and f in parents):
            continue                                    # manuscript: a section, or a float around a body
        x = PaperFile(f, rel_of(f), [(r, n) for q, n in doc.included_at.get(f, []) if (r := rel_of(q))])
        if x.rel is not None:
            x.kept = x.rel in ok or any(cleared(q, n) for q, n in x.at)
        files.append(x)
    unfollowed = [(name, r or str(f), n, name in ok or bool(r and cleared(r, n)))
                  for name, f, n in doc.unresolved_at for r in [rel_of(f)]]
    return PaperResults(doc, files, unfollowed)


def paper_writers(g: Graph, run: list[str], texts: dict[str, str], params: dict[str, str], f: Path,
                  rel: str) -> tuple[list, str | None]:
    """The pipeline files that write a paper file, and a note when its header names a script the pipeline
    doesn't run."""
    run = set(run)
    if f.suffix == ".tex":
        try:
            first = f.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        except OSError:
            first = ""
        if (m := WRITER_HEADER.match(first)):
            name = m.group(1).strip()
            by = sorted(p for p in run if PurePosixPath(p).name == name)
            return by, (None if by else f"its header names {name}, which the pipeline doesn't run")
    by = {p for p, _ in naming(g, texts, params, run, f, rel)}
    by |= {p for p, _ in made_by_pipeline(g, rel) if p in run}
    return sorted(by), None


def naming(g: Graph, texts: dict[str, str], params: dict[str, str], files, f: Path, rel: str) -> list:
    """(file, line) where one of these files names a paper file: quotes its name or stem (not a script's name; R
    and Python), or quotes a parameter whose value names it."""
    quoted = re.compile(r"[\"'](?:[^\"'\n]*/)?" + re.escape(f.stem) + r"(?:\.(?!(?:R|r|py|sh)[\"'])\w+)?[\"']")
    out = {(p, n) for p in files if p in g.stmts for n, c in g.stmts[p] if quoted.search(c)}
    users = [n for n, v in params.items() if same(v.removeprefix("./"), rel)]
    if users:
        pat = re.compile(r"[\"'](" + "|".join(re.escape(n) for n in users) + r")[\"']")
        out |= {(p, n) for p in files if pat.search(texts.get(p, ""))
                for n, line in enumerate(lines_of(texts[p]), 1) if pat.search(line)}
    return sorted(out)


def paper_unmade(project: Path, cfg: dict, texts: dict[str, str], g: Graph, params: dict[str, str],
                 every: dict[str, str], doc=None) -> list[Unmade]:
    """What the release audit says of the paper's results that the pipeline doesn't make (the paper folder need
    not be a clone): each file no pipeline file writes and nothing clears, but one outside the project and the
    paper folder; and each include the kit can't follow that nothing clears. params: the pipeline's parameters,
    which decide the pipeline's writers as in the audit. A file's writers are the files outside the pipeline, not
    tests or archived, that name it, also through an explore parameter (every: the pipeline's and explore's).
    doc: the manuscript, when already read."""
    paper = project / cfg["paper_dir"]
    if not paper.is_dir():
        return []
    run = sorted(f for f in g.run if g.cls.get(f) not in ("test", "archive"))
    found = paper_results(project, cfg, paper, g, run, texts, params, doc)
    others = [f for f in texts if f not in g.run and g.cls.get(f) not in ("test", "archive")]
    out = []
    for x in found.files:
        if x.rel is None or x.writers or x.kept:
            continue
        try:
            prose = x.path.suffix == ".tex" and not TABLE_TEX.search(x.path.read_text(encoding="utf-8",
                                                                                       errors="replace"))
        except OSError:
            prose = False
        out.append(Unmade(x.rel, [("paper", 0)], naming(g, texts, every, others, x.path, x.rel), x.note or "",
                          prose))
    out += [Unmade(f"{where}:{n}: {name}", [], [], UNFOLLOWED, kind="include")
            for name, where, n, kept in found.unfollowed if not kept]
    return out



# --- the run-all rules (run-all rules spec) --------------------------------------------------------------

CHECKS = ("check_inputs.R", "check_inputs.py")          # the input check, the kit's or a project's own, by file name
RUN_ALL_OK = re.compile(r"(?<![\w-])run-all-ok:")
SETUP = re.compile(r"(?<![\w.])(?:source|sys\.source)\s*\(|^\s*(?:from\s+\S+\s+)?import\s")
SHELL_SETUP = re.compile(r"^\s*(?:source|\.)\s")
SHELL_WORD = re.compile(r"[^\s;|&()`<>]+")
SHELL_SUBST = re.compile(r"\$\((?:[^()]|\([^()]*\))*\)")     # $(dirname "$0"), read as one variable
LEADING_VAR = re.compile(r"\$(?:\{\w+\}|\(\w+\)|\w+)/")


@dataclass
class Step:
    run_all: str
    line: int
    path: str
    role: str                  # "check", "numbers" or "step"


def _step_paths(project: Path, reader: str, value: str, files: list[str], known: set[str]) -> list[str]:
    """The project file a step names: resolved from the run-all's folder and each one above (after a leading
    $VAR/, as in "$ROOT/analysis/x.py"); failing that, a path with a variable or a glob by its ending."""
    rest = value[m.end():] if (m := LEADING_VAR.match(value)) else value.removeprefix("./")
    if "$" not in rest and "*" not in rest:
        found = resolve(project, reader, rest)
        if found in known:
            return [found]
    return sorted(_by_path(files, value)) if "$" in value or "*" in value else []


def run_all_steps(project: Path, texts: dict[str, str], starts: list[str], library: list[str]) -> list[Step]:
    """What the run-alls run, in order (spec §2): each script path written as a whole string (R, Python) or word
    (shell), at its own line, resolved from the run-all's folder; not a run-all itself, the library, tests, archived
    code, the kit's own files or a sourced or imported setup file, and not on a line marked # run-all-ok:. A check
    script and a numbers script count wherever they are. A run-all that isn't R, Python or shell is not read."""
    files, known, out = sorted(texts), set(texts), []
    numbers = set(NUMBERS.values())
    for f in starts:
        if not f.endswith(CODE):
            continue
        shell = f.endswith(".sh")
        text = without_docstrings(texts[f]) if f.endswith(".py") else texts[f]
        for n, line in enumerate(lines_of(text), 1):
            c = _code(f, line)
            if RUN_ALL_OK.search(line[len(c):]):
                continue
            if shell:
                words = SHELL_WORD.findall(SHELL_SUBST.sub("$CMD", c))
                values, setup = [w.replace("'", "").replace('"', "") for w in words], bool(SHELL_SETUP.match(c))
            else:
                values = [q[1:-1].replace("\\\\", "/").replace("\\", "/") for q in QUOTED.findall(c)]
                setup = bool(SETUP.search(c))
            for v in values:
                if not SCRIPT.fullmatch(v):
                    continue
                for path in _step_paths(project, f, v, files, known):
                    if path in starts:
                        continue
                    if PurePosixPath(path).name in CHECKS:
                        role = "check"
                    elif path in numbers:
                        role = "numbers"
                    elif setup or path in READER_FILES or classify(path, library) in ("library", "test", "archive"):
                        continue
                    else:
                        role = "step"
                    out.append(Step(f, n, path, role))
    return out


def run_all_rules(project: Path, cfg: dict, texts: dict[str, str], starts: list[str], library: list[str],
                  declares_inputs: bool) -> list[str]:
    """The run-all rules a project's run-alls break (spec §3): the input check first when the project declares
    inputs, each numbers script after every step, and each numbers script able to run on its own."""
    if any(not f.endswith(CODE) for f in starts):  # a Makefile or another runner the kit doesn't read: not checked
        return []
    steps = run_all_steps(project, texts, starts, library)
    out, said = [], set()
    if declares_inputs:
        first = next((i for i, s in enumerate(steps) if s.role == "check"), None)
        if first is None:
            out.append("no run-all runs the input check (check_inputs.R or .py) first; analysis/inputs.yml declares "
                       "the project's inputs")
        elif (s := next((s for s in steps[:first] if s.role == "step"), None)) is not None:
            out.append(f"{s.run_all}:{s.line} runs {s.path} before the input check")
    for lang in ("r", "python"):
        script = NUMBERS[lang]
        if lang not in cfg["languages"] or script not in texts:
            continue
        runs = [i for i, s in enumerate(steps) if s.path == script]
        if not runs:
            out.append(f"no run-all runs {script}")
        elif (s := next((s for s in steps[runs[-1] + 1:] if s.role == "step"), None)) is not None and \
                (s.run_all, s.line, s.path) not in said:  # one step after both numbers scripts is one line
            said.add((s.run_all, s.line, s.path))
            out.append(f"{s.run_all}:{s.line} runs {s.path} after {script}")
        emitter = script.replace("make_numbers", "numbers_emit")
        if not (project / emitter).is_file():
            out.append(f"{script} can't run on its own: no {emitter} (scaffold.py add-numbers)")
    return out

# --- what a declared input's maker runs (input makers spec, after its code review) ------------------------------------

INTERPRETERS = {"python", "rscript", "r", "bash", "sh", "zsh", "source", "."}   # a command that runs a script
PASS_OVER = {"time", "nohup", "exec", "env", "command", "then", "do", "else"}   # words before the command
VALUED = {"-X", "-W", "-O", "--default-packages"}    # an interpreter option that takes the next word
CALL_NAME = re.compile(r"(?<![\w.$])([A-Za-z_][\w.]*)\s*\(")
EXEC = re.compile(r"(?<![\w.])exec\s*\(")
SOURCE_TEXT = re.compile(r"\.read_text\s*\(|(?<![\w.])open\s*\(")       # a script's text read, for exec()


class Runs:
    """What a script runs by real invocation, never by a word that only shares a script's stem. A command (a shell
    line, or the command a call is given) runs the script an interpreter (python, Rscript, R CMD BATCH, bash, sh,
    source, uv run) is given after its options, or its first word when that is a script path; a path is read from
    a literal cd's folder, else the runner's folder and each above. Python: such a command in a subprocess or os
    call (a list, or a string for the shell), runpy.run_path(), a script path inside exec(), or a script whose
    text is read into a variable that an exec() call uses; and imports (the module beside the file, else the only
    module of that name). R: source(), sys.source(), and the command system() or system2() is given; Rscript -e
    is read as R. A path built at run time isn't followed. files: the project's code files; read(f): a file's text,
    or None."""

    def __init__(self, files, read):
        self.files, self.known, self.read, self.memo, self.imported = sorted(files), set(files), read, {}, {}
        self.folders = {d.as_posix() for g in self.files for d in PurePosixPath(g).parents if d.parts}
        self.modules = defaultdict(set)
        for g in self.files:
            if g.endswith(".py"):
                self.modules[g.removesuffix(".py").removesuffix("/__init__")].add(g)

    def reach(self, starts, imports: bool = True) -> set[str]:
        """The starts and every file they run (and import, with imports), and so on."""
        out, todo = set(), [f for f in starts if f in self.known]
        while todo:
            f = todo.pop()
            if f not in out:
                out.add(f)
                todo += sorted(self.steps(f, imports) - out)
        return out

    def steps(self, f: str, imports: bool = True) -> set[str]:
        """The scripts a file runs, and with imports the modules it imports."""
        if f not in self.memo:
            text = self.read(f)
            self.imported[f] = set()
            self.memo[f] = set() if text is None else (
                self._shell(f, text) if f.endswith(".sh") else self._code(f, text)) - {f}
            self.imported[f] -= {f}
        return self.memo[f] | self.imported[f] if imports else self.memo[f]

    def path(self, name: str, reader: str, cwd: str | None = None) -> str | None:
        """A script path as a project file: from a literal cd's folder, else the reader's folder and each above."""
        rest = name[m.end():] if (m := LEADING_VAR.match(name)) else name
        if not SCRIPT.fullmatch(name) or not rest or "$" in rest or "*" in rest or rest.startswith("/"):
            return None
        if cwd is not None and (hit := posixpath.normpath(f"{cwd}/{rest}")) in self.known:
            return hit
        return _in_list(self.known, reader, rest)

    def module(self, name: str, importer: str) -> set[str]:
        dotted = name.replace(".", "/")
        here = PurePosixPath(importer).parent.as_posix()
        beside = dotted if here == "." else f"{here}/{dotted}"
        if beside in self.modules:
            return self.modules[beside]
        found = [g for mod, gs in self.modules.items() if mod == dotted or mod.endswith("/" + dotted) for g in gs]
        return set(found) if len(found) == 1 else set()   # several of that name: which one runs is unknown

    def command(self, words: list[str], f: str, cwd: str | None = None) -> set[str]:
        """What one command runs: the script its interpreter is given, or its first word as a script path."""
        while words and (re.fullmatch(r"\w+=\S*", words[0]) or words[0] in PASS_OVER):
            words = words[1:]
        if words[:2] == ["uv", "run"]:
            words = words[2:]
        if not words:
            return set()
        head = PurePosixPath(words[0]).name.lower()
        head = "python" if re.fullmatch(r"python[\d.]*", head) or words[0] == "sys.executable" else head
        if head not in INTERPRETERS:
            return {hit} if (hit := self.path(words[0], f, cwd)) else set()
        args = words[1:]
        if head == "r" and args[:2] == ["CMD", "BATCH"]:
            args = args[2:]
        i = 0
        while i < len(args):
            a = args[i]
            if head == "python" and a == "-m":
                return self.module(args[i + 1], f) if i + 1 < len(args) else set()
            if a == "-e" and head in ("rscript", "r"):
                return self._code(f, args[i + 1], r=True) if i + 1 < len(args) else set()
            if a == "-c":
                return set()                     # code on the command line
            if a.startswith("-"):
                i += 2 if a in VALUED else 1
                continue
            return {hit} if (hit := self.path(a, f, cwd)) else set()
        return set()

    def line(self, text: str, f: str, cwd: str | None = None) -> tuple[set[str], str | None]:
        """What a shell line runs, quotes respected, and the folder a literal cd leaves it in."""
        lexer = shlex.shlex(SHELL_SUBST.sub("$CMD", text), posix=True, punctuation_chars=";&|()`")
        lexer.commenters, lexer.wordchars = "#", lexer.wordchars + "$-./{}:=~*@%+,"
        try:
            tokens = list(lexer)
        except ValueError:                           # an unclosed quote: the plain words
            tokens = text.split()
        out, words = set(), []
        for t in tokens + [";"]:
            if t and set(t) <= set(";&|()`"):
                if words[:1] == ["cd"]:
                    cwd = self._cd(f, cwd, words[1] if len(words) > 1 else "")
                elif words:
                    out |= self.command(words, f, cwd)
                words = []
            else:
                words.append(t)
        return out, cwd

    def _cd(self, f: str, cwd: str | None, target: str) -> str | None:
        if not target or "$" in target or target.startswith(("/", "~", "-")):
            return None
        folder = PurePosixPath(f).parent
        for d in ([cwd] if cwd else []) + [folder.as_posix(), *(x.as_posix() for x in folder.parents)]:
            if (cand := posixpath.normpath(f"{d}/{target}")) in self.folders:
                return cand
        return None

    def _shell(self, f: str, text: str) -> set[str]:
        out, cwd = set(), None
        for line in lines_of(text):
            ran, cwd = self.line(line, f, cwd)
            out |= ran
        return out

    def _words(self, arg: str) -> list[str] | None:
        """A call's command given as a list ([sys.executable, "x.py"], c("x.R")): its items as words, an item that
        isn't a string as its script path if it holds one (str(HERE / "x.py")), else as a placeholder."""
        arg = arg.strip()
        m = re.match(r"(?:c\s*)?([\[(])", arg)
        if not m:
            return None
        items = _args(arg[m.end() - 1:]) if arg.endswith(("]", ")")) else []
        out = []
        for item in (x.strip() for x in items):
            if QUOTED.fullmatch(item):
                out.append(item[1:-1])
            elif item == "sys.executable":
                out.append(item)
            else:
                paths = [s for q in QUOTED.findall(item) for s in SCRIPT.findall(q[1:-1])]
                out.append(paths[-1] if paths else "$?")
        return out

    def _code(self, f: str, text: str, r: bool | None = None) -> set[str]:
        py = f.endswith(".py") if r is None else not r
        out, held = set(), {}                       # held: a variable -> the scripts whose text it was read from
        body = without_docstrings(text) if py and r is None else text
        for _, c in statements(f if r is None else "x.R", body):
            for m in CALL_NAME.finditer(c):
                name, span = m.group(1), _span(c, m.end() - 1)
                base, args = name.rsplit(".", 1)[-1], _args(span)
                first = args[0].strip() if args else ""
                if name in ("source", "sys.source", "runpy.run_path") or base == "run_path":
                    out |= {hit for q in QUOTED.findall(first) for s in SCRIPT.findall(q[1:-1])
                            if (hit := self.path(s, f))}
                elif EXEC.match(c, m.start()) and py:
                    out |= {hit for q in QUOTED.findall(span) for s in SCRIPT.findall(q[1:-1])
                            if (hit := self.path(s, f))}
                    out |= {g for var, gs in held.items() if re.search(rf"(?<![\w.]){re.escape(var)}(?!\w)", span)
                            for g in gs}
                elif name in ("system", "os.system", "os.popen") or name.startswith("subprocess.") or \
                        base in ("Popen", "system2"):
                    if base == "system2":
                        words = [first[1:-1] if QUOTED.fullmatch(first) else first] + \
                            (self._words(args[1]) or [args[1].strip()[1:-1]] if len(args) > 1 else [])
                        out |= self.command(words, f)
                    elif (words := self._words(first)) is not None:
                        out |= self.command(words, f)
                    elif QUOTED.fullmatch(first):
                        out |= self.line(first[1:-1], f)[0]
            if py and SOURCE_TEXT.search(c) and (a := ASSIGN.match(c)):
                read = {hit for q in QUOTED.findall(c) for s in SCRIPT.findall(q[1:-1]) if (hit := self.path(s, f))}
                if read:
                    held[a.group(1)] = read
            imported = self.imported.setdefault(f, set())
            for mod, items in (py_imports(c) if py and r is None else []):
                if not mod.startswith("."):
                    for name in [mod, *(f"{mod}.{n}" for n in items)]:
                        imported |= self.module(name, f)
                elif (base := _relative(f, mod)) is not None:
                    for name in [base, *("/".join(filter(None, (base, n))) for n in items)]:
                        imported |= {g for g in (f"{name}.py", f"{name}/__init__.py") if g in self.known}
        return out


def run_reach(texts: dict[str, str], starts: list[str], library: list[str], cfg: dict) -> set[str]:
    """What the paper's pipeline runs, as the maker checks read it: what follow() reaches, but a script that a shell
    word names only by a stem other code files share (an ambiguous stem); tests and archived code aside."""
    numbers = [NUMBERS[lang] for lang in cfg["languages"]]
    return {f for f in follow(texts, starts, library, numbers, unique_stems=True)
            if classify(f, library) not in ("test", "archive")}


def reparam(g: Graph, texts: dict[str, str], params: dict[str, str], root: str, dropped: set[str]) -> Graph:
    """The graph as these parameters read it, when they are g's less the dropped names: only the files that quote a
    dropped name are read again (a parameter counts only where its name is quoted)."""
    if not dropped:
        return g
    quoted = re.compile(r"[\"'](" + "|".join(re.escape(n) for n in sorted(dropped)) + r")[\"']")
    return Graph(g.run, {f: uses(f, texts[f], params, root, False, g.stmts[f], g.helpers) if quoted.search(texts[f])
                         else u for f, u in g.uses.items()}, g.cls, g.stmts, g.helpers)


# --- for the printed fix ---------------------------------------------------------------------------------

def resolve(project: Path, reader: str, name: str) -> str:
    """The name as a project path: tried from the folder of the file that names it and each folder above it."""
    root = project.resolve()
    folder = PurePosixPath(reader).parent
    for d in [folder, *folder.parents]:
        cand = (root / d / name).resolve()
        if root in cand.parents and cand.is_file():
            return cand.relative_to(root).as_posix()
    return name
