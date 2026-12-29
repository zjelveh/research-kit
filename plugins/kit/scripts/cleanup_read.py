"""Reads R and Python code for cleanup.py (cleanup spec §3.3 and §3.4): whether two versions of a file are the same
code once layout and comments are set aside, and a file's statements, each with what shows that it ran.

R code is read by cleanup_code.R, in one Rscript for all the files of a call.
"""
from __future__ import annotations

import ast
import builtins
import copy
import difflib
import re
import subprocess
import symtable
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit_params  # noqa: E402
from code_scan import lines_of, r_file, split_comment  # noqa: E402
from kitlib import KitError  # noqa: E402

R_READER = Path(__file__).resolve().with_name("cleanup_code.R")
# The roxygen tags that write a package's NAMESPACE: comments that change what the package exports and imports.
NAMESPACE_TAG = re.compile(r"@(?:export\w*|import\w*|useDynLib|evalNamespace|rawNamespace|method)\b")
ROXYGEN = re.compile(r"^\s*#'\s?(.*)")
# The packages a script asks `uv run` for, in comments (PEP 723).
SCRIPT_BLOCK = re.compile(r"(?m)^# /// script\s*$\n((?:#(?: .*)?\n)+?)# ///\s*$")
BELOW = 40                                                      # literal: characters that name the code below a tag
HELP = ("description", "epilog", "usage", "help")               # arguments whose text is only shown as help
MODULE_NAMES = {"__file__", "__name__", "__doc__", "__builtins__", "__spec__", "__loader__", "__package__", "__path__",
                "__annotations__", "__class__", "__qualname__", "__module__", "__debug__"}
SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
TRIES = (ast.Try, getattr(ast, "TryStar", ast.Try))
NAME = re.compile(r"(?<![\w.])[A-Za-z.][\w.]*")
QUOTED = re.compile(r"\"(?:\\.|[^\"\\])*\"")
R_WORDS = {"if", "else", "for", "while", "repeat", "function", "return", "in", "next", "break", "TRUE", "FALSE", "NULL",
           "NA", "Inf", "NaN"}
R_PIPES = ("|>", "%>%", "%<>%", "%T>%", "%$%")
# R functions that look a name up in a data frame first, so a bare word in their call may be a column.
MASKING = re.compile(r"subset|with|within|transform|filter\w*|mutate\w*|transmute\w*|select\w*|arrange\w*|group_by\w*|"
                     r"ungroup|summari[sz]e\w*|reframe|count|add_count|tally|distinct\w*|aes\w*|vars|facet_\w+|"
                     r"rename\w*|relocate|pull|slice\w*|across|pivot_\w+|nest\w*|unnest\w*|separate\w*|unite|fill|"
                     r"drop_na|complete|expand|crossing|\w+_join|join_by|top_n|setorder\w*|quo|quos|enquo|expr|bquote|"
                     r"quote|substitute|tibble")
R_BY_NAME = re.compile(r"\b(?:do\.call|match\.fun|get|get0|exists) \( \"([\w.]+)\"")   # functions named in a string
R_ARROWS, R_RIGHT = ("<-", "<<-"), ("->", "->>")
R_LISTS = ("list", "c")                                         # calls that give each item a name and a value
# A file that uses data.table: a bare word between its brackets may be a column.
USES_TABLE = re.compile(r"\bdata\.table\b|\bfread \(|\bsetDT \(|(?:^| )(?::=|\.N|\.SD|\.BY|\.I|\.GRP|\.EACHI)(?: |$)"
                        r"|\[ (?:[^\[\]]* )?, \. \(")
MANY = 99                                                       # literal: arguments of a call that unpacks a list
UNESCAPED = {"\\\\": "\\", "\\t": "\t", "\\n": "\n", "\\r": "\r"}


@dataclass(frozen=True)
class Compared:
    status: str                     # same, differs or unreadable
    old_line: int = 0
    new_line: int = 0
    old: str = ""                   # the old line where the two first differ, or the parser's message
    new: str = ""
    note: str = ""


@dataclass
class Call:
    fun: str                        # the function's name, in Python with its module's or object's (tools.load)
    named: set[str] = field(default_factory=set)        # the arguments given by name
    placed: int = 0                 # how many are given by place
    passed: set[str] = field(default_factory=set)       # the names that are arguments by themselves
    piped: bool = False             # R: whether a pipe gives its first argument
    unpacks: bool = False           # Python: whether a dictionary gives it arguments (**values)


@dataclass(frozen=True)
class Argument:
    name: str
    needed: bool                    # whether it has no default
    placed: bool                    # whether it can be given by place


@dataclass
class Statement:
    """One statement without those nested in it. Its text leaves out layout and comments."""
    line: int
    last: int
    depth: int
    kind: str                       # its place in the statement around it: top, body, then, else, loop, function, ...
    fun: str                        # the function it is in, or ""
    text: str
    seen: bool                      # whether the count can show that it ran
    mark: int = 0                   # R: its mark's number
    lines: set[int] = field(default_factory=set)        # Python: the lines its own code is on
    shared: set[int] = field(default_factory=set)       # Python: those an earlier statement's code is on too
    place: str = ""                 # Python: a function's place in the statement around it
    called: tuple[str, int] | None = None               # Python: the function whose call shows it, by name and line
    default: str = ""               # Python: the argument whose default this is
    idle: bool = False              # Python: it runs no code (pass, or a declaration outside a function)
    assigns: set[str] = field(default_factory=set)      # the names it gives a value, a header's arguments included
    names: set[str] = field(default_factory=set)        # the names it uses
    values: set[str] = field(default_factory=set)       # R: those it doesn't only call
    whole: set[str] = field(default_factory=set)        # those it uses by themselves, not for an item of theirs
    dotted: set[str] = field(default_factory=set)       # the names with what is before them (tools.load, stats::sd)
    sets: dict[str, str] = field(default_factory=dict)  # the attributes (.cut) and items (opts[cut]) it gives a value
    gets: set[str] = field(default_factory=set)         # those it uses
    calls: list[Call] = field(default_factory=list, repr=False)
    columns: set[str] = field(default_factory=set)      # R: the names that may be a data frame's columns
    args: list[Argument] = field(default_factory=list, repr=False)      # a function's
    nested: list[Statement] = field(default_factory=list, repr=False)

    def key(self) -> tuple[int, str, str]:
        return self.depth, f"{self.kind} {self.place}", self.text


def readable(rel: str) -> bool:
    return rel.endswith(".py") or r_file(rel)


# --- R ---------------------------------------------------------------------------------------------------------------

def _r(mode: str, jobs: list[tuple[str, str]], first: int = 0) -> list[list[str]]:
    """The R reader's result lines, each as its fields."""
    with tempfile.TemporaryDirectory() as tmp:
        table = Path(tmp, "jobs")
        table.write_text("".join(f"{a}\t{b}\n" for a, b in jobs), encoding="utf-8")
        try:
            proc = subprocess.run(["Rscript", "--vanilla", str(R_READER), mode, str(table), str(first)],
                                  capture_output=True)
        except FileNotFoundError:
            raise KitError("Rscript is not on the PATH, and reading R code needs it") from None
    if proc.returncode != 0:
        raise KitError(f"cleanup_code.R failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return [[re.sub(r"\\[\\tnr]", lambda m: UNESCAPED[m.group()], f) for f in line.split("\t")]
            for line in proc.stdout.decode("utf-8", "replace").splitlines()]


def _compare_r(pairs: list[tuple[Path, Path]]) -> list[Compared]:
    out = []
    for _, _, status, a, b, old, new in _r("same", [(str(a), str(b)) for a, b in pairs]):
        if status == "unreadable":
            out.append(Compared(status, old=old, note=f"the {a} version can't be parsed"))
        else:
            out.append(Compared(status, int(a or 0), int(b or 0), old, new))
    return out


def _r_statements(jobs: list[tuple[Path, Path | None]], first: int = 0) -> list[list[Statement] | str]:
    """first: the number that the marks start after."""
    out: list = [[] for _ in jobs]
    for row in _r("statements", [(str(a), str(b) if b else "") for a, b in jobs], first):
        job = int(row[1]) - 1
        if row[0] == "unreadable":
            out[job] = row[2]
            continue
        mark, line, last, seen, depth = (int(x) for x in row[2:7])
        out[job].append(Statement(line, last, depth, *row[7:10], seen == 1, mark))
    for found in out:
        if not isinstance(found, str):
            table = any(USES_TABLE.search(s.text) for s in found)
            for s in found:
                _r_names(s, table)
    return out


def _r_names(s: Statement, table: bool) -> None:
    """The names an R statement assigns and uses, and its calls, from its tokens, which are one space apart. Not a
    column after $, an argument's name in a call, or another package's function (stats::sd). table: whether a word in
    brackets may be a column."""
    texts: list[str] = []

    def keep(m: re.Match) -> str:
        texts.append(m.group()[1:-1])
        return f'"{len(texts) - 1}"'
    words = QUOTED.sub(keep, s.text).replace("`", "").split(" ")
    if s.kind == "function":
        s.assigns = {w for w in words if NAME.fullmatch(w) and w != "function"}
        placed = True
        for w, after in zip(words, [*words[1:], ""]):
            if NAME.fullmatch(w) and w != "function":
                placed = placed and w != "..."
                s.args.append(Argument(w, after != "=" and w != "...", placed))
        return
    s.names = set(R_BY_NAME.findall(s.text))
    called, bare, masked = set(s.names), set(), set()
    formula = "~" in words
    around: list[Call] = []
    for i, w in enumerate(words):
        before, after = words[i - 1] if i else "", words[i + 1] if i + 1 < len(words) else ""
        if around and (before == "," or before == "(" and w != ")"):
            # With nothing between two commas, the argument is a function: a statement of its own.
            around[-1].placed += after != "=" or w in (",", ")")
        if w == "(":
            c = Call(before if NAME.fullmatch(before) and before not in R_WORDS else "")
            if i > 2 and words[i - 2] in ("::", ":::"):
                c.fun = f"{words[i - 3]}::{before}"
            c.placed = int(any(i > k and words[i - k] in R_PIPES for k in (2, 4 if "::" in c.fun else 2)))
            c.piped = bool(c.placed)
            around.append(c)
            s.calls += [c] if c.fun else []
            s.dotted |= {c.fun} if "::" in c.fun else set()
        elif w in ("[", "[["):
            around += [Call(w)] * len(w)
        elif w in (")", "]") and around:
            around.pop()
        elif w in (".", "_") and around and around[-1].piped:   # what the pipe gives has its own place
            around[-1].placed, around[-1].piped = around[-1].placed - 1, False
        elif not NAME.fullmatch(w) or before in ("$", "@", "::", ":::"):
            continue
        elif after == "=" and around:
            around[-1].named.add(w)
        elif after in R_ARROWS or i > 1 and words[i - 2:i] == ["for", "("] \
                or before in R_RIGHT and after not in ("$", "@", "[", "[["):
            s.assigns.add(w)
        elif after not in ("::", ":::", ":=", "="):
            s.names.add(w)
            if after == "(":
                called.add(w)
            else:
                s.values.add(w)
                (masked if formula or any(MASKING.fullmatch(c.fun.split("::")[-1]) or table and c.fun == "["
                                          for c in around) else bare).add(w)
                if after not in ("$", "@", "[", "[["):
                    s.whole.add(w)
            if around and before in ("(", ",", "=") and after in (",", ")"):
                around[-1].passed.add(w)
    s.columns = masked - called - bare
    _r_items(s, words, texts)


def _r_items(s: Statement, words: list[str], texts: list[str]) -> None:
    """The items of a list or a data frame that an R statement gives a value, and those it uses."""
    for i, w in enumerate(words[1:-1], 1):
        item, end = words[i + 1], i + 2
        if w in ("[", "[["):
            if not item.startswith('"') or words[end:end + len(w)] != ["]"] * len(w):
                continue
            item, end = texts[int(item[1:-1])], end + len(w)
        elif w not in ("$", "@") or not NAME.fullmatch(item):
            continue
        key = f"{words[i - 1]}[{item}]"
        if i == 1 and words[end:end + 1] and words[end] in R_ARROWS:
            s.sets[key] = " ".join(words[end + 1:])
        else:
            s.gets.add(key)
    if len(words) > 4 and words[1] in R_ARROWS and words[2] in R_LISTS and words[3] == "(":
        depth, start = 0, 4
        for i, w in enumerate(words[4:], 4):
            if depth == 0 and w in (",", ")"):
                if start + 1 < i and words[start + 1] == "=":
                    s.sets[f"{words[0]}[{words[start]}]"] = " ".join(
                        texts[int(x[1:-1])] if x.startswith('"') else x for x in words[start + 2:i])
                start = i + 1
            depth += (w in ("(", "[", "[[")) * len(w) - (w in (")", "]"))


# --- Python ----------------------------------------------------------------------------------------------------------

def _without_docstrings(tree: ast.Module) -> ast.Module:
    """The tree without what runs no code: docstrings, and a string or number that is a statement by itself, which is
    how some code is commented out."""
    for node in ast.walk(tree):
        for name in ("body", "orelse", "finalbody"):
            body = getattr(node, name, None)
            if isinstance(body, list) and any(map(_is_constant, body)):
                kept = [n for n in body if not _is_constant(n)]
                setattr(node, name, kept or ([] if isinstance(node, ast.Module) else [ast.Pass()]))
        if isinstance(node, ast.Constant):
            node.kind = None                                       # the u of u"text"
        if isinstance(node, ast.Delete):
            node.targets = [t for target in node.targets
                            for t in (target.elts if isinstance(target, ast.Tuple) else [target])]
    return tree


def _is_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)


def _docstrings(tree: ast.Module) -> dict[str, str | None]:
    """{the module, or a function's or class's full name: its docstring}."""
    out: dict[str, str | None] = {}
    todo = [("", tree)]
    while todo:
        name, node = todo.pop()
        if isinstance(node, SCOPES):
            out[name] = ast.get_docstring(node)
        for n in ast.iter_child_nodes(node):
            todo.append((f"{name}.{n.name}" if isinstance(n, SCOPES) else name, n))
    return out


def _reads_docstrings(tree: ast.Module) -> tuple[bool, bool]:
    """Whether code shows a docstring as a program's help, and whether it uses one in another way."""
    shown = {id(k.value) for n in ast.walk(tree) if isinstance(n, ast.Call) for k in n.keywords if k.arg in HELP}
    reads = [id(n) in shown for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "__doc__"
             or isinstance(n, ast.Attribute) and n.attr in ("__doc__", "getdoc")
             or isinstance(n, ast.Name) and n.id == "getdoc"]
    return any(reads), not all(reads)


def _tree(data: bytes) -> ast.Module | str:
    """The file's syntax tree, or why it has none. Read as bytes, so a coding line counts."""
    try:
        return ast.parse(data)
    except (SyntaxError, ValueError, RecursionError) as e:
        return f"{type(e).__name__}: {e}"


def _compare_py(old: bytes, new: bytes) -> Compared:
    a, b = _tree(old), _tree(new)
    if isinstance(a, str) or isinstance(b, str):
        return Compared("unreadable", old=a if isinstance(a, str) else b,
                        note=f"the {'old' if isinstance(a, str) else 'new'} version can't be parsed")
    read, note = _docstring_change(a, b, old, new)
    if ast.dump(_without_docstrings(a)) == ast.dump(_without_docstrings(b)):
        return read or Compared("same", note=note)
    x, y = python_statements(old), python_statements(new)
    at = next((i for i, (s, t) in enumerate(zip(x, y)) if s.key() != t.key()), min(len(x), len(y)))
    lines = [(s[min(at, len(s) - 1)].line if s else 1) for s in (x, y)]
    return Compared("differs", *lines, *(_line(t, n) for t, n in zip((old, new), lines)), note)


def _docstring_change(a: ast.Module, b: ast.Module, old: bytes, new: bytes) -> tuple[Compared | None, str]:
    """The first changed docstring, when the code reads docstrings; and a note, when it shows one or reads one."""
    docs, now = _docstrings(a), _docstrings(b)
    pairs = [(x or "", now[k] or "") for k, x in docs.items() if k in now and x != now[k]]
    if not pairs:
        return None, ""
    shown, uses = _reads_docstrings(b)
    if not uses:
        return None, "it prints its docstring (__doc__), which changed" if shown else ""
    texts = [text.split("\n") for text in pairs[0]]
    at = next((i for i, (s, u) in enumerate(zip(*texts)) if s != u), min(map(len, texts)))
    lines = [s[at].strip() if at < len(s) else "" for s in texts]
    note = "the code reads a docstring (__doc__), and one changed"
    return Compared("differs", *(_line_of(data, s) for data, s in zip((old, new), lines)), *lines, note), note


def _line_of(data: bytes, text: str) -> int:
    lines = lines_of(data.decode("utf-8", "replace"))
    return next((n for n, line in enumerate(lines, 1) if text and text in line), 1)


def _line(data: bytes, n: int) -> str:
    lines = lines_of(data.decode("utf-8", "replace"))
    return lines[n - 1].strip() if n <= len(lines) else ""


def python_statements(data: bytes) -> list[Statement]:
    """A file's statements in the order they are written. A function's header, a default argument, a lambda, an except
    clause and a case are statements too."""
    tree = _tree(data)
    if isinstance(tree, str):
        raise KitError(tree)
    out: list[Statement] = []
    _block(_without_docstrings(tree).body, "top", 0, None, out)
    _shared_lines(out)
    return out


def _block(body: list[ast.stmt], kind: str, depth: int, fun: tuple[str, int] | None,
           out: list[Statement]) -> list[Statement]:
    found = []
    for node in body:
        found.append(_statement(node, kind, depth, fun, out))
    return found


def _statement(node: ast.stmt, kind: str, depth: int, fun: tuple[str, int] | None, out: list[Statement]) -> Statement:
    """fun: the function the statement is in, by its name and first line."""
    head = copy.copy(node)
    parts: list[tuple[str, list]] = []
    for name in ("body", "handlers", "orelse", "finalbody", "cases"):
        value = getattr(node, name, None)
        if isinstance(value, list):
            parts.append((name, value))
            setattr(head, name, [ast.Pass()] if name == "body" else [])
    defaults = _take_defaults(head) if isinstance(node, FUNCTIONS) else []
    first = _first(node)
    s = Statement(first, node.end_lineno, depth, kind, fun[0] if fun else "", _text(head, node), True)
    _python_names(s, head)
    s.idle = isinstance(node, ast.Pass)
    if isinstance(node, (ast.Global, ast.Nonlocal)) or \
            isinstance(node, ast.AnnAssign) and node.value is None and isinstance(node.target, ast.Name) and fun:
        s.called, s.idle = fun, fun is None                     # a declaration, in effect when its function is called
    if isinstance(node, FUNCTIONS):
        s.args = _arguments(node.args)
        s.place, s.kind, s.fun, s.called = kind, "function", node.name, (node.name, first)
        fun = s.called
    out.append(s)
    inner = [_first(n) for _, value in parts for n in value]
    s.lines = _own_lines(first, inner, node, [head, *(value for _, value in defaults)])
    for arg, value in defaults:
        d = Statement(value.lineno, value.end_lineno, depth + 1, "default", s.fun, f"{arg}={ast.unparse(value)}", True,
                      called=s.called, default=arg)
        _python_names(d, value)
        out.append(d)
    if not isinstance(node, (*TRIES, ast.Match)):
        _lambdas([head, *(value for _, value in defaults)], depth, fun, out)
    for name, value in parts:
        if name in ("handlers", "cases"):
            s.nested += [_clause(x, name, depth + 1, fun, out) for x in value]
        else:
            s.nested += _block(value, name, depth + 1, fun, out)
    return s


def _own_lines(first: int, inner: list[int], node: ast.AST, parts: list[ast.AST]) -> set[int]:
    """The lines of a statement's own code: to its end, or to where the statements in it start, and as far as its own
    expressions reach."""
    if not inner:
        return set(range(first, node.end_lineno + 1))
    last = max((n.end_lineno for part in parts for n in ast.walk(part)
                if n is not node and n is not parts[0] and getattr(n, "end_lineno", None)), default=first)
    return set(range(first, max(min(inner) - 1, last, first) + 1))


def _take_defaults(head) -> list[tuple[str, ast.expr]]:
    """Each argument's default, with `...` left in its place in the function's header."""
    a = head.args = copy.copy(head.args)
    names = [x.arg for x in [*a.posonlyargs, *a.args]]
    found = [*zip(names[len(names) - len(a.defaults):], a.defaults),
             *((x.arg, v) for x, v in zip(a.kwonlyargs, a.kw_defaults) if v is not None)]
    a.defaults = [ast.Constant(...) for _ in a.defaults]
    a.kw_defaults = [v and ast.Constant(...) for v in a.kw_defaults]
    return found


def _arguments(a: ast.arguments) -> list[Argument]:
    by_place = [x.arg for x in [*a.posonlyargs, *a.args]]
    needed = len(by_place) - len(a.defaults)
    return [*(Argument(x, i < needed, True) for i, x in enumerate(by_place)),
            *(Argument(x.arg, v is None, False) for x, v in zip(a.kwonlyargs, a.kw_defaults))]


def _python_names(s: Statement, node: ast.AST) -> None:
    """The names a statement gives a value and those it uses, and its calls, its nested statements aside. A lambda's
    arguments and a comprehension's names are its own."""
    if isinstance(node, (*TRIES, ast.Match)):
        node = getattr(node, "subject", None) or ast.Pass()
    nodes = list(ast.walk(node))
    own = {x.arg for n in nodes if isinstance(n, ast.Lambda) for x in ast.walk(n.args) if isinstance(x, ast.arg)}
    own |= {x.id for n in nodes if isinstance(n, ast.comprehension) for x in ast.walk(n.target)
            if isinstance(x, ast.Name)}
    held = {id(n.value) for n in nodes if isinstance(n, (ast.Attribute, ast.Subscript))}
    again = {id(n.target) for n in nodes if isinstance(n, ast.AugAssign)}       # used, and given a value
    for n in nodes:
        if isinstance(n, ast.Name) and n.id not in own:
            if isinstance(n.ctx, ast.Store):
                s.assigns.add(n.id)
            if not isinstance(n.ctx, ast.Store) or id(n) in again:
                s.names.add(n.id)
                s.whole |= {n.id} if id(n) not in held | again else set()
        elif isinstance(n, ast.arg) and n.arg not in own:
            s.assigns.add(n.arg)
        elif isinstance(n, ast.alias):
            s.assigns.add((n.asname or n.name).split(".")[0])
        elif isinstance(n, ast.Attribute):
            if isinstance(n.ctx, ast.Store):
                s.sets[f".{n.attr}"] = _given(node, s)
            if not isinstance(n.ctx, ast.Store) or id(n) in again:
                s.dotted.add(_dotted(n))
                s.gets.add(f".{n.attr}")
        elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant):
            key = _item(n.value, n.slice.value)
            if isinstance(n.ctx, ast.Store):
                s.sets[key] = _given(node, s)
            if not isinstance(n.ctx, ast.Store) or id(n) in again:
                s.gets.add(key)
        elif isinstance(n, ast.Call):
            c = Call(_dotted(n.func), {k.arg for k in n.keywords if k.arg}, len(n.args))
            c.placed = MANY if any(isinstance(x, ast.Starred) for x in n.args) else c.placed
            c.unpacks = any(k.arg is None for k in n.keywords)
            c.passed = {d for x in [*n.args, *(k.value for k in n.keywords)] if (d := _dotted(x)) and "(" not in d}
            s.calls.append(c)
            if c.fun == "getattr" and len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
                s.dotted.add(f"{_dotted(n.args[0])}.{n.args[1].value}")
                s.gets.add(f".{n.args[1].value}")
            elif isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args \
                    and isinstance(n.args[0], ast.Constant):
                s.gets.add(_item(n.func.value, n.args[0].value))
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        for name, value in _items(node.value):
            s.sets[_item(node.targets[0], name)] = ast.unparse(value)
    s.dotted = {d for d in s.dotted if re.split(r"[.(]", d)[0] not in own}


def _given(node: ast.AST, s: Statement) -> str:
    return ast.unparse(node.value) if isinstance(node, ast.Assign) else s.text


def _items(node: ast.AST) -> list[tuple[object, ast.AST]]:
    """A dictionary's keys and values, where the code spells them out."""
    if isinstance(node, ast.Dict):
        return [(k.value, v) for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)]
    if isinstance(node, ast.Call) and _dotted(node.func) == "dict":
        return [(k.arg, k.value) for k in node.keywords if k.arg]
    return []


def _item(owner: ast.AST, name: object) -> str:
    return f"{_dotted(owner).split('.')[-1]}[{name}]"


def _dotted(node: ast.AST) -> str:
    """tools.load for that code; .load when it isn't a name's attribute, and Fit().go for one of a call's result; ""
    for other code."""
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        return f"{name}()" if (name := _dotted(node.func)) else ""
    return node.id if isinstance(node, ast.Name) else ""


def _first(node: ast.AST) -> int:
    if isinstance(node, ast.match_case):
        return node.pattern.lineno
    return min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])


def _text(head: ast.stmt, node: ast.stmt) -> str:
    if isinstance(node, TRIES):
        return type(node).__name__
    if isinstance(node, ast.Match):
        return f"match {ast.unparse(node.subject)}"
    return ast.unparse(head)


def _clause(node, name: str, depth: int, fun: tuple[str, int] | None, out: list[Statement]) -> Statement:
    """An except clause or a case, with its body."""
    if name == "cases":
        guard = f" if {ast.unparse(node.guard)}" if node.guard else ""
        text, last, own = f"case {ast.unparse(node.pattern)}{guard}", node.body[-1].end_lineno, node.guard
    else:
        text, last, own = f"except {ast.unparse(node.type) if node.type else ''} as {node.name}", node.end_lineno, \
            node.type
    first = _first(node)
    s = Statement(first, last, depth, name, fun[0] if fun else "", text, True)
    if own is not None:
        _python_names(s, own)
    if name == "cases":
        s.assigns |= {x for n in ast.walk(node.pattern) for x in (getattr(n, "name", None), getattr(n, "rest", None))
                      if isinstance(x, str)}
    elif node.name:
        s.assigns.add(node.name)
    s.lines = _own_lines(first, [_first(node.body[0])], node,
                         [ast.Pass(), *(n for n in (getattr(node, "pattern", None), own) if n is not None)])
    out.append(s)
    s.nested = _block(node.body, "body", depth + 1, fun, out)
    return s


def _lambdas(nodes: list[ast.AST], depth: int, fun: tuple[str, int] | None, out: list[Statement]) -> None:
    """The lambdas in a statement's own code, each a statement that runs when it is called."""
    found = [n for node in nodes for n in ast.walk(node) if isinstance(n, ast.Lambda)]
    for n in found:
        alone = sum(m.lineno == n.lineno for m in found) == 1
        s = Statement(n.lineno, n.end_lineno, depth + 1, "lambda", fun[0] if fun else "", ast.unparse(n), alone,
                      called=("<lambda>", n.lineno))
        _python_names(s, n)
        out.append(s)


def _shared_lines(out: list[Statement]) -> None:
    """A line's count shows only that the first statement on it ran."""
    taken: set[int] = set()
    for s in out:
        s.shared = s.lines & taken
        taken |= s.lines


def ran(s: Statement, hits: Hits, path: str) -> bool | None:
    """Whether a statement ran, or None when the count can't show it. A header ran when a statement in its body did."""
    if s.idle:
        return True
    if not s.seen:
        return None
    if s.mark:
        return s.mark in hits.marks
    if s.default:
        return (path, *s.called, s.default) in hits.defaults
    if s.called is not None:
        return (path, *s.called) in hits.calls
    if any((path, n) in hits.lines for n in s.lines - s.shared) or any(ran(n, hits, path) for n in s.nested
                                                                       if not n.idle):
        return True
    return None if any((path, n) in hits.lines for n in s.shared) else False


@dataclass
class Hits:
    """What the count recorded: R's marks; Python's lines, calls and defaults used, by the file's path."""
    marks: set[int] = field(default_factory=set)
    lines: set[tuple[str, int]] = field(default_factory=set)
    calls: set[tuple[str, str, int]] = field(default_factory=set)
    defaults: set[tuple[str, str, int, str]] = field(default_factory=set)


# --- both languages --------------------------------------------------------------------------------------------------

def compare(pairs: list[tuple[str, bytes, bytes]]) -> list[Compared]:
    """For each (path, old text, new text), whether the two are the same code."""
    out: list[Compared | None] = [_compare_py(old, new) if rel.endswith(".py") else None for rel, old, new in pairs]
    todo = [i for i, c in enumerate(out) if c is None]
    if todo:
        with tempfile.TemporaryDirectory() as tmp:
            files = []
            for i in todo:
                files.append((Path(tmp, f"{i}-old.R"), Path(tmp, f"{i}-new.R")))
                for path, data in zip(files[-1], pairs[i][1:]):
                    path.write_bytes(data)
            for i, c in zip(todo, _compare_r(files)):
                out[i] = c
    return [_with_comments(c, *p) for c, p in zip(out, pairs)]


def _with_comments(c: Compared, rel: str, old: bytes, new: bytes) -> Compared:
    """The comments that do something: the #! line, a Python script's list of packages, and an R package's namespace
    tags."""
    if c.status != "same":
        return c
    if (first := _script_comments(rel, old, new)) is not None:
        return first
    if not r_file(rel):
        return c
    parts = [_namespace_tags(lines_of(t.decode("utf-8", "replace"))) for t in (old, new)]
    return _first_change(parts, "a tag that writes the package's NAMESPACE changed") or c


def _script_comments(rel: str, old: bytes, new: bytes) -> Compared | None:
    texts = [t.decode("utf-8", "replace") for t in (old, new)]
    first = [t[0] if t and t[0].startswith("#!") else "" for t in map(lines_of, texts)]
    if first[0] != first[1]:
        return Compared("differs", 1, 1, *first, "the #! line changed")
    if r_file(rel):
        return None
    found = [SCRIPT_BLOCK.search(t.replace("\r\n", "\n")) for t in texts]
    parts = [[(m.string[:m.start(1)].count("\n") + 1 + i, line) for i, line in enumerate(m[1].splitlines())]
             if m else [] for m in found]
    return _first_change(parts, "the packages the script asks for changed")


def _first_change(parts: list[list[tuple[int, str]]], why: str) -> Compared | None:
    """The first of two lists of (line number, text) where they differ."""
    if [t for _, t in parts[0]] == [t for _, t in parts[1]]:
        return None
    at = next((i for i, (x, y) in enumerate(zip(*parts)) if x[1] != y[1]), min(map(len, parts)))
    shown = [t[at] if at < len(t) else (1, "") for t in parts]
    return Compared("differs", shown[0][0], shown[1][0], shown[0][1], shown[1][1], why)


def beside_the_code(rel: str, old: bytes, new: bytes) -> Compared:
    """For a file whose statements changed too: the docstrings the code reads, and the comments that do something but
    for the namespace tags (changed_tags)."""
    out = None
    if rel.endswith(".py") and not isinstance(a := _tree(old), str) and not isinstance(b := _tree(new), str):
        out = _docstring_change(a, b, old, new)[0]
    return out or _script_comments(rel, old, new) or Compared("same")


def changed_tags(old: dict[str, bytes], new: dict[str, bytes]) -> list[tuple[str, int, str]]:
    """The namespace tags of R files that changed: (file, line, tag). A function that has another name or place takes
    its tags along."""
    sides = []
    for files in (old, new):
        tags: dict[str, Counter] = {}
        at = {}
        for f, data in files.items():
            for n, line in _namespace_tags(lines_of(data.decode("utf-8", "replace"))) if r_file(f) else ():
                tag, _, code = line.removesuffix(")").rpartition(" (above ")
                tags.setdefault(code, Counter())[tag] += 1
                at.setdefault((code, tag), (f, n))
        sides.append((tags, at))
    (a, where_a), (b, where_b) = sides
    out = []
    for code in a.keys() & b.keys():
        out += [(code, t) for t in (a[code] - b[code]) + (b[code] - a[code])]
    rest = [sum((v for k, v in side.items() if k not in other), Counter()) for side, other in ((a, b), (b, a))]
    for t in (rest[0] - rest[1]) + (rest[1] - rest[0]):
        code = next(k for k in (*(k for k in a if k not in b), *(k for k in b if k not in a))
                    if t in a.get(k, ()) or t in b.get(k, ()))
        out.append((code, t))
    return sorted((*(where_b.get(k) or where_a[k]), k[1]) for k in out)


def _namespace_tags(lines: list[str]) -> list[tuple[int, str]]:
    """Each namespace tag with its line, the lines that continue it, and the start of the code it is above."""
    out, block, i = [], [], 0
    for i, line in enumerate([*lines, ""]):
        if m := ROXYGEN.match(line):
            text = m.group(1).strip()
            if text.startswith("@"):
                block.append((i + 1, text))
            elif block and text:
                block[-1] = (block[-1][0], f"{block[-1][1]} {text}")
        elif block:
            below = ""
            for code in lines[i:]:
                below += re.sub(r"[\s{}]", "", split_comment(code)[0])
                if len(below) >= BELOW:
                    break
            below = re.sub(r"^([\w.]+)=(?!=)", r"\1<-", below.replace("'", '"'))[:BELOW]
            out += [(n, f"{' '.join(text.split())} (above {below})") for n, text in block if NAMESPACE_TAG.match(text)]
            block = []
    return out


def statements(files: list[tuple[str, Path, Path | None]], first: int = 0) -> dict[str, list[Statement] | str]:
    """{path: its statements, or why it can't be read} for each (path, the file, where an R file's marked copy goes).
    first: the number that the marks start after."""
    out: dict[str, list[Statement] | str] = {}
    r = [(rel, path, target) for rel, path, target in files if r_file(rel)]
    if r:
        out.update(zip((rel for rel, _, _ in r), _r_statements([(p, t) for _, p, t in r], first)))
    for rel, path, _ in files:
        if not r_file(rel):
            try:
                out[rel] = python_statements(path.read_bytes())
            except KitError as e:
                out[rel] = str(e)
    return out


def changed(old: list[Statement], new: list[Statement]) \
        -> tuple[list[Statement], list[Statement], list[tuple[Statement, Statement]]]:
    """The statements of each version that the other doesn't have in that place; and the pairs that are the same in
    both, under a line that changed. A statement that moved from one block to another is in both lists."""
    matcher = difflib.SequenceMatcher(None, [s.key() for s in old], [s.key() for s in new], autojunk=False)
    same: dict[int, int] = {}
    gone, come, edited = set(), set(), {}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            same.update(zip(range(i1, i2), range(j1, j2)))
            continue
        gone |= set(range(i1, i2))
        come |= set(range(j1, j2))
        edited.update(_one_for_one(old, new, range(i1, i2), range(j1, j2), lambda s: s.key()[:2]))
    edited.update(_one_for_one(old, new, sorted(gone), sorted(come), Statement.key))
    above, below = _around(old), _around(new)

    def around(i: int, j: int) -> tuple[bool, bool]:
        """Whether two statements are in the same block, and whether a line above them changed."""
        p, q = above[i], below[j]
        if p is None or q is None:
            return p is q, False
        if same.get(p) != q and edited.get(p) != q:
            return False, True
        in_place, under = around(p, q)
        return in_place, under or same.get(p) != q

    pairs = []
    for i, j in same.items():
        in_place, under = around(i, j)
        if not in_place:
            gone.add(i)
            come.add(j)
        elif under:
            pairs.append((old[i], new[j]))
    return [old[i] for i in sorted(gone)], [new[j] for j in sorted(come)], pairs


def _one_for_one(old: list[Statement], new: list[Statement], left, right, key) -> dict[int, int]:
    """The changed statements that stand for each other: as many on both sides with one key, in order."""
    a, b = Counter(key(old[i]) for i in left), Counter(key(new[j]) for j in right)
    out = {}
    for k in a.keys() & b.keys():
        if a[k] == b[k]:
            out.update(zip((i for i in left if key(old[i]) == k), (j for j in right if key(new[j]) == k)))
    return out


def _around(found: list[Statement]) -> list[int | None]:
    """The place in the list of the statement each one is in. An R function's header is in the statement it is part of,
    which has its depth."""
    out: list[int | None] = []
    for i, s in enumerate(found):
        part = s.kind == "function" and s.called is None
        if s.depth == 0 and not part:
            out.append(None)
            continue
        out.append(next((j for j in range(i - 1, -1, -1) if found[j].depth < s.depth
                         or part and found[j].depth == s.depth and found[j].kind != "function"), None))
    return out


# --- names and values ------------------------------------------------------------------------------------------------

def undefined_names(data: bytes) -> dict[str, int]:
    """{name: line} for the names a Python file uses and doesn't define or import. None are given for a file with
    `import *`."""
    tree = _tree(data)
    if isinstance(tree, str) or any(isinstance(n, ast.ImportFrom) and n.names[0].name == "*" for n in ast.walk(tree)):
        return {}
    tables, todo = [], [symtable.symtable(data, "file", "exec")]
    while todo:
        tables.append(todo.pop())
        todo += tables[-1].get_children()
    top = tables[0]
    known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    known |= {s.get_name() for t in tables for s in t.get_symbols() if s.is_declared_global() and s.is_assigned()}
    known |= MODULE_NAMES | set(dir(builtins))
    lost = {s.get_name() for t in tables for s in t.get_symbols()
            if s.is_referenced() and (t is top or s.is_global())} - known
    out: dict[str, int] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id in lost:
            out[n.id] = min(n.lineno, out.get(n.id, n.lineno))
    return out


def changed_values(rel: str, old: bytes, new: bytes) -> tuple[dict[str, tuple[object, object]], list[str]]:
    """The parameters whose values differ between two versions of a parameter file, with both (None: not there); and
    the first difference in the lines the kit's reader gives no value for, which are compared as text."""
    texts = [t.decode("utf-8", "replace") for t in (old, new)]
    kits = all(kit_params.kits(t) or not t.strip() for t in texts)
    values, rest = [], []
    for t in texts:
        found = kit_params.read_text(t, rel)[0] if kits else {}
        values.append({name: v for name, (v, *_) in found.items() if v is not None})
        read = {n for v, n, _ in found.values() if v is not None}
        rest.append([line.rstrip() for n, (line, block) in enumerate(_blocks(t.removeprefix("\ufeff")), 1)
                     if block or line.strip() and not line.lstrip().startswith("#") and n not in read])
    a, b = values
    out = {n: (a.get(n), b.get(n)) for n in dict.fromkeys([*a, *b])
           if (type(a.get(n)), a.get(n)) != (type(b.get(n)), b.get(n))}
    x, y = rest
    if x == y:
        return out, []
    at = next((i for i, (s, u) in enumerate(zip(x, y)) if s != u), min(len(x), len(y)))
    return out, [t[at].strip() if at < len(t) else "not there" for t in (x, y)]


def _blocks(text: str) -> list[tuple[str, bool]]:
    """A YAML text's lines, each with whether it is in a block of text (`note: |`), where a # is no comment."""
    out, indent = [], None
    for line in text.splitlines():
        depth = len(line) - len(line.lstrip())
        if indent is not None and line.strip() and depth <= indent:
            indent = None
        out.append((line, indent is not None))
        if indent is None and re.search(r"(?:^|[:\-]\s+)(?:[!&]\S+\s+)*[|>][-+\d]*\s*(?:#.*)?$", line):
            indent = depth
    return out


def shown(value: object) -> str:
    return "not there" if value is None else repr(value)
