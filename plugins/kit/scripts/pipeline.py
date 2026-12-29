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

from code_scan import (ARCHIVE_DIRS, PLAIN_TABLES, READER_FILES, classify, depth_change, kits_table_file, lines_of,
                       literals, own_path, parse_python, split_comment, top_level_definitions)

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
# calls that build a path or put values together: a name passed to them is the caller's own
PATH_MAKERS = NOT_MAKERS | {"param", "param_path", "joinpath", "path", "abspath", "realpath", "fspath", "expanduser",
                            "as_posix", "c", "list", "dict", "tuple", "zip", "unlist", "as.character", "setNames"}
STATEMENT_LINES = 30     # a call spread over more lines than this is read in pieces
# write_plain_table() writes three files (plain tables spec section 3.5): the table at its path, the table's plain
# numbers (<name>.csv) in the folder this parameter gives, and the commands file beside the table.
TABLE_CALL = "write_plain_table"
NUMBERS_FOLDER = "table_numbers_folder"
NUMBERS_COLUMNS = ("panel", "row", "column", "part", "value", "std_error", "p_value", "interval_low", "interval_high",
                   "text", "tex")                              # the first line of a file of plain numbers
STYLE_CALL = re.compile(r"(?<!\w)plain_table_style\s*\(")   # its numbers_folder= takes the setting's place
COMMANDS_FILE = "table_commands.tex"
COMMANDS_LINE = re.compile(r"% write_plain_table\(\) writes this file\b")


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
    tables: dict = field(default_factory=lambda: defaultdict(list))    # the tables write_plain_table() writes, "" for
                                                                       # one whose path the text doesn't give
    numbers: set = field(default_factory=set)                          # where it may write their plain numbers
    sure: set = field(default_factory=set)                             # those it writes: the path and the folder are
                                                                       # known (a loop's name has a *)
    folders: list = field(default_factory=list)                        # and the folders for these (numbers_folders)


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


def _outside_calls(c: str) -> str:
    """The code with what it gives to other functions blanked, but for those that build a path (PATH_MAKERS)."""
    bare = _unquoted(c)
    out = list(c)
    for m in CALL.finditer(bare):
        if m.group(1) not in PATH_MAKERS and m.group(1).rsplit(".", 1)[-1] not in PATH_MAKERS:
            end = m.end() - 1 + len(_span(bare, m.end() - 1))
            out[m.end():end - 1] = " " * max(0, end - 1 - m.end())
    return "".join(out)


def _unquoted(c: str) -> str:
    """The code with the strings' contents blanked, but for what is inside {...} (f-strings, glue)."""
    def blank(m: re.Match) -> str:
        s = m.group()
        kept = "".join(x if x.startswith("{") else " " * len(x) for x in re.split(r"(\{[^{}]*\})", s[1:-1]))
        return s[0] + kept + s[-1]
    return QUOTED.sub(blank, c)


# --- reading helpers: functions that read a parameter (a read through a helper's argument) --------------------

R_DEF = re.compile(r"^\s*([A-Za-z.][\w.]*)\s*(?:<-|=)\s*(?:function|\\)\s*\(")
R_NAME = re.compile(r"^\s*([A-Za-z.][\w.]*)\s*(?:<-|=)\s*$")             # a definition whose function( comes later
R_PIPE = re.compile(r"(?:\|>|%>%)\s*$")
R_PACKAGE = re.compile(r"[\w.]+:::?$")                                   # townslib:: before a function's name
R_FUNCTION = re.compile(r"^\s*(?:function|\\)\s*\(")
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
    modules: dict       # what an import may call a Python file of the project -> the files (module_index)
    tables: dict = field(default_factory=dict)   # (lang, name) -> the library files whose function of that name writes
                                                 # a plain table (table_functions)
    bound: dict = field(default_factory=dict)    # file -> what its imports bind (_imports)

    def table_names(self, lang: str, caller: str, text: str, own: set) -> tuple[set[str], set[str]]:
        """How this file writes the calls that write a plain table: the other names an import gives write_plain_table(),
        and the names of the library's functions that call it. In Python a library function counts under the name the
        file's imports give it, and after a module of the project that the file imports; not one of the same name that
        the file defines itself, or that comes from another module."""
        library = {name: files for (la, name), files in self.tables.items() if la == lang}
        bare = {name for name, files in library.items() if name not in own or caller in files}
        if lang == "r" or not any(name in text for name in (TABLE_CALL, *library)):
            return set(), bare
        if caller not in self.bound:
            self.bound[caller] = _imports(caller, text, self.modules)
        names, modules = self.bound[caller]

        def gives(files: set, name: str) -> bool:
            """A module with these files gives the library's function: it defines it, or no other function so named."""
            return bool(files & library[name] or files and not any(name in self.defined.get(f, ()) for f in files))

        names = {local: at for local, at in names.items() if local not in own}
        renamed = {local for local, (name, _) in names.items() if name == TABLE_CALL}
        found = {name for name in bare if name not in names}
        found |= {local for local, (name, files) in names.items() if name in library and gives(files, name)}
        found |= {f"{module}.{name}" for module, files in modules.items() for name in library if gives(files, name)}
        return renamed, found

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


def _written_words(c: str, lang: str, renamed=frozenset(), before: str = "") -> set[str]:
    """The names a statement writes to: a write's target, which is its path argument (the first for ggsave(), pdf(),
    open() and the .to_csv()-like methods, else the second, after the data or a copy's source; or file=, path=,
    filename=, con= and the like) and the receiver of a .to_csv()-like method; not a name shown or plotted.
    renamed: the other names the file gives write_plain_table(); before: the statement whose pipe leads to this one."""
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
    return out.union(*(_words(call.path or "", lang) for call in table_calls(c, lang, renamed, before=before)))


def piped(stmts: list) -> list[tuple[int, str, str]]:
    """The statements, each with the one before it when that ends in an R pipe, else ""."""
    out, last = [], ""
    for n, c in stmts:
        out.append((n, c, last if R_PIPE.search(last) else ""))
        last = c if c.strip() else last
    return out


@dataclass
class TableCall:
    direct: bool        # write_plain_table() itself; else one of the library's functions
    args: list          # its arguments; none when the function is passed on by name (Map(write_plain_table, ...))
    before: str         # in R, the code whose value a pipe makes the first argument; else ""

    @property
    def path(self) -> str | None:
        """The path argument of write_plain_table(): path=, or the second argument, which is the first of the unnamed
        ones when the table is given by name or by a pipe; None when the call has none that can be told."""
        named = {k.group(1): a[k.end():] for a in self.args if (k := KEYWORD.match(a))}
        unnamed = [a.strip() for a in self.args if not KEYWORD.match(a)]
        at = 0 if "table" in named or (self.before and "." not in unnamed) else 1
        if "path" in named:
            return named["path"]
        return unnamed[at] if len(unnamed) > at and not any(a.startswith("*") for a in unnamed[:at + 1]) else None


def table_calls(c: str, lang: str, renamed=frozenset(), library=frozenset(), before: str = "") -> list[TableCall]:
    """The calls in a statement to write_plain_table(), in Python after any module's name, or by one of its other names
    in the file (renamed), and to the library's functions that call it, as the file writes them. before: the statement
    whose pipe leads to this one. A name in a string, in an import or where the function is defined is no call."""
    names = {*renamed, *library}
    if not any(name in c for name in (TABLE_CALL, *names)) or (lang == "py" and py_imports(c)):
        return []
    bare, out = _unquoted(c), []
    called = "|".join(r"(?<![\w.])" + re.escape(name) for name in sorted(names)) or r"(?!)"
    after = r"(?![\w.])(?!\s*(?:<-|=(?!=)))\s*(\()?"          # not a keyword argument's name or an assignment's target
    for m in re.finditer(rf"((?<![\w{'' if lang == 'py' else '.'}]){TABLE_CALL}|{called}){after}", bare):
        if not DEF_BEFORE.search(bare[:m.start()]):
            start = R_PACKAGE.sub("", bare[:m.start()])
            given = before if not start.strip() else c[:len(start)] if R_PIPE.search(start) else ""
            out.append(TableCall(m.group(1) not in library, _args(_span(c, m.end() - 1)) if m.group(2) else [], given))
    return out


def numbers_folders(stmts: list, params: dict[str, str]) -> list[str | None]:
    """The folders where a file's calls to write_plain_table() write the plain numbers ("" for none): the one each of
    its plain_table_style() calls names (numbers_folder=), as a literal or a parameter, and the setting's when a call
    names none or the file has no such call. For a folder the text doesn't give: the setting's, and None."""
    setting, found = params.get(NUMBERS_FOLDER, ""), set()
    for _, c in stmts:
        for m in STYLE_CALL.finditer(c):
            named = [a[k.end():].strip() for a in _args(_span(c, m.end() - 1))
                     if (k := KEYWORD.match(a)) and k.group(1) == "numbers_folder"]
            if not named:
                found.add(setting)
            elif QUOTED.fullmatch(named[0]):
                found.add(named[0][1:-1])
            elif (p := PARAM.match(named[0])) and p.group(1) in params and named[0][p.end():].strip() == ")":
                found.add(params[p.group(1)])
            else:
                found |= {setting, None}
    return sorted(found, key=str) or [setting]


def numbers_file(table: str, folder: str | None, root: str | None = None) -> str | None:
    """Where write_plain_table() writes the plain numbers of the table at this path, in this folder; None when it writes
    none (no folder), or writes them outside the project."""
    return data_name(f"{posixpath.normpath(folder)}/{PurePosixPath(table).stem}.csv", root) if folder else None


def commands_beside(table: str) -> str:
    """The commands file write_plain_table() writes beside the table at this path."""
    return PurePosixPath(table).with_name(COMMANDS_FILE).as_posix()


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
    """The functions an R file defines at a statement's start: name <- function(...) or name <- \\(...), whose second
    half may be on a later line."""
    out = []
    for i, (n, c) in enumerate(stmts):
        if (m := R_DEF.match(c)):
            name = m.group(1)
        elif (at := R_NAME.match(c)):
            i = next((j for j in range(i + 1, len(stmts)) if stmts[j][1].strip()), i)
            name, c = at.group(1), stmts[i][1]
            m = R_FUNCTION.match(c)
        if not m:
            continue
        span = _span(c, m.end() - 1)
        params, defaults = [], {}
        for a in _args(span):
            k = KEYWORD.match(a)
            params.append(k.group(1) if k else a.strip())
            if k:
                defaults[k.group(1)] = a[k.end():]
        body, top = _r_body(stmts, i, c[m.end() - 1 + len(span):])
        out.append((name, Helper(f, n, "r", params, set(params) - {"..."}, defaults, body, top)))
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
    out = Helpers(known, {**(base.defined if base else {}), **defined}, set(files) | (base.files if base else set()),
                  base.modules if base else module_index(texts), base.tables if base else {})
    wanted = {lang: {name for (la, name) in known if la == lang} for lang in ("py", "r")}
    steps = []                                   # per helper: [(line, names read, calls, (assigned name, uses itself))]
    for h in every:
        steps.append([(n, _read_words(c, h.lang), _calls(c, h.lang, wanted[h.lang]),
                       (m.group(1), m.group(1) in _words(c[m.end():], h.lang)) if (m := ASSIGN.match(c))
                       else (None, False)) for n, c in h.body])
        renamed, _ = out.table_names(h.lang, h.file, texts[h.file], defined[h.file])
        h.written = set().union(*(_written_words(c, h.lang, renamed, before) for _, c, before in piped(h.body)))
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


def _imports(f: str, text: str, modules: dict[str, set[str]]) -> tuple[dict, dict]:
    """What a Python file's imports bind, at any nesting: an imported name -> (its name in its module, the module's
    files); and a module of the project, as the file writes it before a dot -> its files."""
    def files(level: int, dotted: str) -> set[str]:
        if not level:
            return modules.get(dotted.replace(".", "/"), set())
        if (path := _relative(f, "." * level + dotted)) is None:
            return set()
        at = {f"{path}.py", f"{path}/__init__.py".lstrip("/")}
        return modules.get(path or "__init__", set()) & at

    names, found = {}, {}
    tree = _parsed(text.removeprefix("\ufeff"))
    for node in _blocks(tree) if tree is not None else []:
        if isinstance(node, ast.Import):
            found |= {a.asname or a.name: files(0, a.name) for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for a in node.names:
                names[a.asname or a.name] = (a.name, files(node.level, module))
                found[a.asname or a.name] = files(node.level, f"{module}.{a.name}".strip("."))
    return names, {local: at for local, at in found.items() if at}


def module_index(files) -> dict[str, set[str]]:
    """What an import may call each Python file: every ending of its path, without .py or /__init__.py -> the files."""
    out = defaultdict(set)
    for f in files:
        if f.endswith(".py"):
            parts = f.removesuffix(".py").removesuffix("/__init__").split("/")
            for i in range(len(parts)):
                out["/".join(parts[i:])].add(f)
    return dict(out)


def table_functions(texts: dict[str, str], stmts: dict[str, list], library: list[str], helpers: Helpers) -> None:
    """Finds the functions of the library's files, at their top level, that call write_plain_table(), or call one that
    does, and records them in helpers.tables. A script that calls one writes a plain table."""
    if not any(TABLE_CALL in texts[f] for f in library):
        return
    defs = []
    for f in library:
        if f.endswith(".py"):
            top = {n for n, _ in top_level_definitions(f, texts[f])}
            found = _py_defs(f, texts[f], stmts[f])
        else:
            top, depth, found = set(), 0, _r_defs(f, stmts[f])
            for n, c in stmts[f]:
                top |= {n} if depth == 0 else set()
                depth = max(0, depth + depth_change(c))
        defs += [(name, h) for name, h in found if h.line in top and name != TABLE_CALL]
    changed = True
    while changed:
        changed = False
        for name, h in defs:
            if h.file in helpers.tables.get((h.lang, name), ()):
                continue
            renamed, called = helpers.table_names(h.lang, h.file, texts[h.file], helpers.defined.get(h.file, set()))
            if any(table_calls(c, h.lang, renamed, called) for _, c in h.body):
                helpers.tables.setdefault((h.lang, name), set()).add(h.file)
                changed = True


def uses(f: str, text: str, params: dict[str, str], root: str | None = None, cleaned: bool = False,
         stmts: list | None = None, helpers: Helpers | None = None) -> Uses:
    """The data names one R or Python file reads and writes, with the line each statement starts on.
    cleaned: docstrings already blanked; stmts: the file's statements, when already split; helpers: the pipeline's
    reading helpers, whose calls read what their read positions are given (the file's own definitions first). The kit's
    plain_tables file has none: the files it writes are its callers'."""
    u = Uses()
    if not f.endswith((".R", ".r", ".py")) or kits_plain_tables(f, text):
        return u
    if stmts is None:
        stmts = statements(f, without_docstrings(text) if f.endswith(".py") and not cleaned else text)
    lang, own, wanted, renamed, writers = _lang(f), set(), set(), set(), set()
    if helpers is not None:
        if f not in helpers.files:               # a file outside the pipeline: its own definitions too
            helpers = reading_helpers({f: text}, {f: stmts}, [f], helpers)
        own = helpers.defined.get(f, set())
        wanted = {name for (la, name) in helpers.by_name if la == lang}
        renamed, writers = helpers.table_names(lang, f, text, own)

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

    held, held_outside = defaultdict(set), defaultdict(set)      # held_outside: but for what other functions are given
    for _, c in stmts:      # a frame read from a file, directly or by a helper, holds nothing, nor does a definition
        if (m := ASSIGN.match(c)) and (names := direct(c)) and not READ.search(c) and not WRITE.search(c) \
                and not R_DEF.match(c) and not through_helpers(c, direct):
            held[m.group(1)] |= names
            held_outside[m.group(1)] |= direct(_outside_calls(c))
    used = re.compile(r"(?<![\w.])(" + "|".join(re.escape(v) for v in sorted(held, key=len, reverse=True))
                      + r")(?!\w)") if held else None

    def names_in(c: str, assigned: str | None = None) -> set[str]:
        names = direct(c)
        if used:
            for v in set(used.findall(_unquoted(c))) - {assigned}:
                names |= held[v]
        return names

    def tables_of(call: TableCall, read: set[str]) -> set[str]:
        """The tables a call writes, "" when the text doesn't give their path: those the path of write_plain_table()
        names; and those a call to a library function names, but for the files it reads and those it gives to another
        function."""
        if call.direct:
            names = names_in(call.path or "")
        else:
            names, code = set(), " , ".join(map(_outside_calls, call.args))
            names |= direct(code).union(*(held_outside[v] for v in (used.findall(_unquoted(code)) if used else [])))
            names -= read
        return {name for name in names if name.endswith(".tex")} or {""}

    written = set()                              # templates a write statement names (resume files read back)
    known = set()                                # the tables some call writes for certain
    direct_reads, helper_reads = set(), defaultdict(list)
    for h in (h for hs in (helpers.by_name.values() if helpers is not None else []) for h in hs if h.file == f):
        for p in h.reads & set(h.defaults):      # def load(path=param_path("x")): read at the definition
            for name in names_in(h.defaults[p]):
                u.reads[name].append(h.line)
                helper_reads[name].append(h.line)
    for n, c, before in piped(stmts):
        target = (m.group(1) if (m := ASSIGN.match(c)) else None)
        names = names_in(c, target)
        calls = table_calls(c, lang, renamed, writers, before)
        if not names:
            if calls:
                u.tables[""].append(n)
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
        given = set()                            # a table call's other .tex files: it is given them, and makes none
        for call in calls:
            tables = tables_of(call, read | by_helper)
            for name in tables:
                u.tables[name].append(n)
            one = tables if call.direct or len(tables) == 1 else set()    # a library function's others may be read
            known |= one - {""}
            if "" not in tables:
                others = set().union(*map(names_in, [call.before, *call.args]))
                given |= {name for name in others if name.endswith(".tex")} - one
        if WRITE.search(c):
            for name in names - read - by_helper - given:
                if "*" not in name:              # a template can't be a strict write of one file
                    u.writes[name].append(n)
                else:
                    written.add(name)
                u.loose[name].append(n)
        elif not read and not target:            # an assignment only holds its names; a def line calls nothing
            for m in CALL.finditer(c):
                if m.group(1) not in NOT_MAKERS and m.group(1).rsplit(".", 1)[-1] not in NOT_MAKERS \
                        and not DEF_BEFORE.search(c[:m.start()]):
                    for name in names_in(_span(c, m.end() - 1), target) - by_helper - given:
                        u.loose[name].append(n)
    for n, c in stmts:                           # a param's name in a string: param_path(key) over a list of keys
        if not READ.search(c):
            for s in set(literals(c)) - set(PARAM.findall(c)):
                if s in params and (name := data_name(params[s], root)):
                    u.loose[name].append(n)
    named = [name for name in u.loose if name.endswith(".tex")]
    u.folders = numbers_folders(stmts, params) if u.tables else []
    for table, at in u.tables.items():           # a path the text doesn't give may be any table the file names
        for name in [table] if table else named:
            numbers = {x for folder in u.folders if (x := numbers_file(name, folder, root))}
            u.numbers |= numbers
            u.sure |= numbers if table in known and len(u.folders) == 1 else set()
            for made in [name, commands_beside(name), *numbers]:
                if table in known and "*" not in made and (made not in numbers or made in u.sure):
                    u.writes[made] = sorted({*u.writes[made], *at})
                elif table:
                    written.add(made)
                u.loose[made] = sorted({*u.loose[made], *at})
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
    kind: str = "file"    # "include": an include the kit can't follow, named by its place and text; "commands": the
                          # commands file write_plain_table() writes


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
    table_functions(texts, stmts, [f for f in keep if f in run and classify(f, library) == "library"], helpers)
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


def table_callers(g: Graph, files) -> list:
    """(file, line) where one of these files writes a table with write_plain_table(). A library file is no writer: its
    function writes the table for the file that calls it."""
    return sorted((f, n) for f in files if f in g.uses and g.cls[f] != "library"
                  for n in {n for at in g.uses[f].tables.values() for n in at})


def commands_writers(g: Graph, files, rel: str) -> list:
    """(file, line) where one of these files writes a table in the folder of this commands file, which
    write_plain_table() then writes too; or a table whose path the text doesn't give, which may be there."""
    lines = defaultdict(set)
    for f, n in table_callers(g, files):
        for table, at in g.uses[f].tables.items():
            if n in at and (not table or same(commands_beside(table), rel)):
                lines[f].add(n)
    return sorted((f, n) for f, at in lines.items() for n in at)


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


def is_commands_file(f: Path) -> bool:
    """The commands file write_plain_table() writes beside the tables, known by its name and its first line: a file of
    that name that a person wrote is an ordinary file."""
    if f.name != COMMANDS_FILE:
        return False
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            return bool(COMMANDS_LINE.match(fh.readline()))
    except OSError:
        return False


@dataclass
class PaperFile:
    path: Path                # resolved
    rel: str | None           # as the project names it: <paper_dir>/... in the paper folder, else from the project
    at: list                  # [(rel, line)] where the manuscript includes it; includers outside both left out
    writers: list = field(default_factory=list)   # the pipeline files that write it
    note: str | None = None   # its header names a script the pipeline doesn't run
    kept: bool = False        # cleared by release_ok: or by % release-ok: on an include line
    commands: bool = False    # the commands file write_plain_table() writes: no table in it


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
        x = PaperFile(f, rel_of(f), [(r, n) for q, n in doc.included_at.get(f, []) if (r := rel_of(q))],
                      commands=is_commands_file(f))
        if x.rel is not None:
            x.kept = x.rel in ok or any(cleared(q, n) for q, n in x.at)
        files.append(x)
    unfollowed = [(name, r or str(f), n, name in ok or bool(r and cleared(r, n)))
                  for name, f, n in doc.unresolved_at for r in [rel_of(f)]]
    return PaperResults(doc, files, unfollowed)


def paper_writers(g: Graph, run: list[str], texts: dict[str, str], params: dict[str, str], f: Path,
                  rel: str) -> tuple[list, str | None]:
    """The pipeline files that write a paper file, and a note when its header names a script the pipeline
    doesn't run. The commands file names no script: commands_writers() finds its writers."""
    run = set(run)
    if is_commands_file(f):
        by = sorted({p for p, _ in commands_writers(g, run, rel)})
        how = "writes a table in its folder with" if table_callers(g, run) else "calls"
        return by, (None if by else f"no pipeline file {how} {TABLE_CALL}(), which writes it")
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


def kits_plain_tables(rel: str, text: str) -> bool:
    """The kit's plain_tables file, whose strings are words of a table's layout and the name of its commands file."""
    return rel.rsplit("/", 1)[-1] in PLAIN_TABLES.values() and kits_table_file(rel, text)


def naming(g: Graph, texts: dict[str, str], params: dict[str, str], files, f: Path, rel: str) -> list:
    """(file, line) where one of these files names a paper file: quotes its name or stem (not a script's name; R
    and Python), or quotes a parameter whose value names it. The kit's plain_tables file names none: it quotes words
    such as "line" and the name of its own commands file."""
    files = [p for p in files if not kits_plain_tables(p, texts.get(p, ""))]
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
        if x.commands:
            out.append(Unmade(x.rel, [("paper", 0)], commands_writers(g, others, x.rel), x.note,
                              kind="commands"))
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
