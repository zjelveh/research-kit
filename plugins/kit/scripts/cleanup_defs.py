"""For cleanup_names.py (cleanup spec §3.4): one version of the paper's code, and what each name in it leads to: the
function's own names, its file's, and those of the files it imports or sources."""
from __future__ import annotations

import ast
import builtins
import functools
import re
import symtable
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cleanup_read as reader  # noqa: E402
from cleanup_read import Argument, Statement  # noqa: E402
from code_scan import classify, depth_change, lines_of, r_file, split_comment  # noqa: E402

R_TOP = re.compile(r"(?:^|;|(?<=<-))\s*`?([A-Za-z.][\w.]*)`?\s*(?:<<?-|=(?!=))|->>?\s*`?([A-Za-z.][\w.]*)`?\s*$")
R_FUNCTION = re.compile(r"\s*(?:function\b|\\\()")
CLASS = re.compile(r"(?m)^class (\w+)")
UNNAMED = "function"                                            # a function without a name, in a path of functions
DEEP = 20                                                       # literal: imports followed from file to file
LOCAL, FILE, MODULE, OUTSIDE, GONE, UNKNOWN = "local", "file", "module", "outside", "gone", "unknown"
BUILTIN = "builtins."
BUILTINS = reader.MODULE_NAMES | set(dir(builtins))
# Decorators and base classes that make a class's fields the arguments it is made with.
FIELD_MAKERS = {"dataclass", "define", "frozen", "mutable", "attrs"}
FIELD_BASES = {"NamedTuple", "BaseModel", "TypedDict", "Struct"}
INIT = ("__init__", "__new__")


def named(found: list[Statement], i: int) -> str:
    """A function's name, from its header."""
    s = found[i]
    known = s.called is not None or i and found[i - 1].depth == s.depth and s.fun in found[i - 1].assigns
    return s.fun if known else UNNAMED


@dataclass(frozen=True)
class Place:
    """Where a statement is: the functions it is in, from the outermost; the class it is in; and whether it is in the
    class's own body."""
    path: tuple[str, ...] = ()
    cls: str = ""
    body: bool = False


def places(found: list[Statement]) -> list[Place]:
    out, around = [], []                                        # around: (depth, the place of what is in it)
    for i, s in enumerate(found):
        while around and around[-1][0] >= s.depth:
            around.pop()
        here = around[-1][1] if around else Place()
        out.append(here)
        if s.kind == "function":
            around.append((s.depth, Place((*here.path, named(found, i)), here.cls)))
        elif s.text.startswith(("class ", "@")) and (m := CLASS.search(s.text)):
            around.append((s.depth, Place(here.path, m[1], True)))
        else:
            around.append((s.depth, here))
    return out


def files_of(m: tuple) -> tuple[str, ...]:
    """The files of a (FILE, one or several, name)."""
    return m[1] if isinstance(m[1], tuple) else (m[1],)


def prefixes(path: tuple[str, ...]) -> list[tuple[str, ...]]:
    """The functions around a statement as paths, from the innermost."""
    return [path[:n] for n in range(len(path), 0, -1)]


def is_import(s: Statement) -> bool:
    return s.text.startswith(("import ", "from ")) and s.kind != "function"


# --- Python files ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Import:
    module: str
    item: str                                                   # what is taken from the module, or ""
    level: int                                                  # the dots before it
    line: int = 0
    path: tuple[str, ...] = ()                                  # the functions it is in

    @property
    def parts(self) -> list[str]:
        return [*filter(None, [*self.module.split("."), self.item])]

    @property
    def what(self) -> tuple[str, str, int]:
        return self.module, self.item, self.level


@dataclass
class Class:
    name: str
    bases: list[str] = field(default_factory=list)
    attributes: set[str] = field(default_factory=set)           # its methods and what it gives a value
    methods: dict[str, tuple[list[Argument], bool]] = field(default_factory=dict)   # without self; whether it has one
    fields: list[Argument] | None = None                        # of a dataclass, a NamedTuple and the like


class PythonFile:
    """The names of a Python file's top level with their definitions, what it imports, and its classes."""

    def __init__(self, text: str) -> None:
        tree = reader._without_docstrings(ast.parse(text))
        table = symtable.symtable(text, "file", "exec")
        self.own = {s.get_name() for s in table.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
        self.imports: dict[str, list[Import]] = defaultdict(list)
        self.stars: list[Import] = []
        self.classes: dict[str, Class] = {}
        todo: list[tuple[ast.AST, tuple[str, ...]]] = [(tree, ())]
        while todo:
            node, path = todo.pop()
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for name, i in imports_of(node, path):
                    self.stars += [i] if name == "*" else []
                    self.imports[name] += [i] if name != "*" else []
            elif isinstance(node, ast.ClassDef):
                self.classes[node.name] = class_of(node)
            inner = (*path, node.name) if isinstance(node, reader.FUNCTIONS) else path
            todo += [(n, inner) for n in reversed(list(ast.iter_child_nodes(node)))]
        self.defined: dict[str, list[ast.AST]] = defaultdict(list)
        self._define(tree)

    def _define(self, tree: ast.Module) -> None:
        todo = list(tree.body)
        while todo:
            n = todo.pop(0)
            if isinstance(n, (*reader.FUNCTIONS, ast.ClassDef)):
                self.defined[n.name].append(n)
                continue
            inner = [x for x in ast.iter_child_nodes(n) if isinstance(x, (ast.stmt, ast.excepthandler, ast.match_case))]
            todo += inner
            for x in ast.walk(n) if not inner else ():
                if isinstance(x, ast.Name) and not isinstance(x.ctx, ast.Load):
                    self.defined[x.id].append(n)

    def brings(self, name: str, path: tuple[str, ...]) -> list[Import]:
        """The imports that a name can come from: those of the innermost function that has one."""
        found = self.imports.get(name, [])
        for here in [*prefixes(path), ()] if found else ():
            if near := [i for i in found if i.path == here]:
                return near
        return []

    def value(self, name: str) -> bool:
        """Whether a top-level name is given a value, not a function or a class."""
        return bool(self.defined.get(name)) and not any(isinstance(n, (*reader.FUNCTIONS, ast.ClassDef))
                                                        for n in self.defined[name])


@functools.lru_cache(maxsize=None)
def python_file(text: str) -> PythonFile | None:
    try:
        return PythonFile(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def imports_of(node: ast.Import | ast.ImportFrom, path: tuple[str, ...] = ()) -> list[tuple[str, Import]]:
    """The names an import gives, each with what it leads to; * for a star."""
    out = []
    for a in node.names:
        if isinstance(node, ast.ImportFrom):
            item = "" if a.name == "*" else a.name
            out.append((a.asname or a.name, Import(node.module or "", item, node.level, node.lineno, path)))
        else:
            first = a.name.split(".")[0]
            out.append((a.asname or first, Import(a.name if a.asname else first, "", 0, node.lineno, path)))
    return out


def class_of(node: ast.ClassDef) -> Class:
    out = Class(node.name, [reader._dotted(b) for b in node.bases])
    for n in node.body:
        if isinstance(n, reader.FUNCTIONS):
            marks = {reader._dotted(d).split(".")[-1] for d in n.decorator_list}
            args, static = reader._arguments(n.args), "staticmethod" in marks
            out.methods[n.name] = (args if static else args[1:], not static and "classmethod" not in marks)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            out.attributes |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
    for n in ast.walk(node):
        if isinstance(n, reader.FUNCTIONS):
            out.attributes.add(n.name)
        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store):
            out.attributes.add(n.attr)
    makers = {reader._dotted(d).removesuffix("()").split(".")[-1] for d in node.decorator_list}
    if makers & FIELD_MAKERS or {b.split(".")[-1] for b in out.bases} & FIELD_BASES:
        named_only = any(isinstance(d, ast.Call) and any(k.arg == "kw_only" and getattr(k.value, "value", 0) is True
                                                         for k in d.keywords) for d in node.decorator_list)
        out.fields = [a for n in node.body if isinstance(n, ast.AnnAssign) and (a := _field(n, not named_only))]
    return out


def _field(n: ast.AnnAssign, placed: bool) -> Argument | None:
    if not isinstance(n.target, ast.Name) or "ClassVar" in ast.unparse(n.annotation):
        return None
    given = {k.arg: k.value for k in n.value.keywords} if isinstance(n.value, ast.Call) \
        and reader._dotted(n.value.func).split(".")[-1] in ("field", "ib", "Field") else None
    if given and getattr(given.get("init"), "value", True) is False:
        return None
    needed = n.value is None or given is not None and not {"default", "default_factory", "factory"} & given.keys() \
        and not n.value.args
    return Argument(n.target.id, needed, placed)


# --- R files ---------------------------------------------------------------------------------------------------------

def r_definitions(found: list[Statement], at: list[Place]) -> dict[str, tuple]:
    """The definitions of an R file's top-level names, each statement as (depth, kind, text)."""
    out: dict[str, tuple] = defaultdict(tuple)
    for i, s in enumerate(found):
        if at[i].path or s.kind == "function":
            continue
        end = i + 1
        if end < len(found) and found[end].kind == "function" and found[end].depth == s.depth and s.text.endswith("<-"):
            end = next((j for j in range(i + 2, len(found)) if found[j].depth <= s.depth), len(found))
        for name in s.assigns:
            out[name] += tuple((x.depth - s.depth, x.kind, x.text) for x in found[i:end])
    return dict(out)


def r_tops(text: str) -> tuple[dict[str, None], set[str]]:
    """The names that an R file's top level gives a value, from its lines; and those of them that are functions."""
    names, functions, depth, open_ = {}, set(), 0, []
    for line in lines_of(text):
        code = split_comment(line)[0]
        if open_ and code.strip():
            functions |= set(open_) if R_FUNCTION.match(code) else set()
            open_ = []
        after = max(0, depth + depth_change(code))
        for m in R_TOP.finditer(code) if depth == 0 else ():
            name = m[1] or m[2]
            if m[1] or after == 0:
                names[name] = None
                rest = code[m.end():]
                functions |= {name} if m[1] and R_FUNCTION.match(rest) else set()
                open_ += [name] if m[1] and not rest.strip() else []
        depth = after
    return names, functions


# --- one version -----------------------------------------------------------------------------------------------------

class Version:
    """The paper's code in one version. texts: every file; files: the statements of those that were read; package: the
    name of the project's own R package; run_alls: the scripts that run the others, which share no names through one."""

    def __init__(self, texts: dict[str, str], files: dict[str, list[Statement]], library: list[str],
                 package: str = "", run_alls: frozenset[str] = frozenset()) -> None:
        self.texts = {f: t.removeprefix("﻿") for f, t in texts.items()}
        self.files, self.library, self.package, self.run_alls = files, library, package, run_alls
        self.places = {f: places(found) for f, found in files.items()}
        self.place_of = {id(s): at for f, found in files.items() for s, at in zip(found, self.places[f])}
        self.local: dict[str, dict[tuple, set[str]]] = {}       # each function's own names
        self.args: dict[str, dict[tuple, set[str]]] = {}        # its arguments
        self.functions: dict[str, dict[tuple, set[str]]] = {}   # the functions defined in it; () for the top level
        for f in files:
            self._scopes(f)
        self.modules = {f.removesuffix(".py").removesuffix("/__init__"): f for f in texts if f.endswith(".py")}
        self._values: dict[tuple, dict[str, list[Statement]]] = {}
        self._tops: dict[str, dict[str, tuple | None]] = {}
        self._visible: dict[str, list[list[str]]] = {}
        self._meanings: dict[tuple, tuple | None] = {}
        self._links: dict[str, set[str]] | None = None
        self._bodies: dict[tuple, dict[str, str]] = {}
        self._called: dict[tuple[str, str], tuple | None] = {}
        self._found: dict[tuple, str | None] = {}

    def _scopes(self, f: str) -> None:
        own, shared, args, functions = (defaultdict(set) for _ in range(4))
        found = self.files[f]
        for i, (s, at) in enumerate(zip(found, self.places[f])):
            here = at.path
            if s.kind == "function":
                inner = (*here, named(found, i))
                args[inner] |= {a.name for a in s.args} | (s.assigns if s.called else set())
                own[inner] |= args[inner]
                if not at.body and inner[-1] != UNNAMED:
                    functions[here] |= {s.fun} if s.called else found[i - 1].assigns
                    if here and s.called:
                        own[here].add(s.fun)
            elif s.text.startswith("global "):
                shared[here] |= set(re.findall(r"\w+", s.text)[1:])
            elif here and not at.body and not (f.endswith(".py") and is_import(s)):
                own[here] |= s.assigns
        self.local[f] = {here: names - shared[here] for here, names in own.items()}
        self.args[f], self.functions[f] = dict(args), dict(functions)

    def scope(self, f: str, name: str, path: tuple[str, ...]) -> tuple[str, ...]:
        """The function that a name is one of the own names of; () for none."""
        local = self.local.get(f, {})
        return next((here for here in prefixes(path) if name in local.get(here, ())), ())

    def value(self, f: str, path: tuple[str, ...], name: str) -> list[Statement]:
        """The statements that give a name its value in a function, or at a file's top; none for a function's name."""
        if (f, path) not in self._values:
            found = self._values[f, path] = defaultdict(list)
            for s, at in zip(self.files.get(f, ()), self.places.get(f, ())):
                if at.path == path and not at.body and s.kind != "function" and not s.text.endswith("<-") \
                        and not (f.endswith(".py") and is_import(s)):
                    for n in s.assigns:
                        found[n].append(s)
        return self._values[f, path].get(name, [])

    def bodies(self, f: str, path: tuple[str, ...]) -> dict[str, str]:
        """What each name of a function, or of a file's top, is defined as, the name itself left out."""
        if (f, path) not in self._bodies:
            if path:
                self.value(f, path, "")
                found = {n: "\n".join(s.text for s in given) for n, given in self._values[f, path].items()}
            else:
                found = {n: str(d) for n, d in self.tops(f).items() if d}
            self._bodies[f, path] = {n: re.sub(rf"(?<![\w.]){re.escape(n)}(?![\w.])", "·", text)
                                     for n, text in found.items()}
        return self._bodies[f, path]

    def tops(self, f: str) -> dict[str, tuple | None]:
        """A file's top-level names, each with its definition: empty for a name a Python file only imports, None in an
        R file that was not read."""
        if f not in self._tops:
            if f.endswith(".py"):
                p = self.python(f)
                self._tops[f] = {n: tuple(map(ast.dump, p.defined.get(n, ()))) for n in p.own} if p else {}
            elif f in self.files:
                self._tops[f] = r_definitions(self.files[f], self.places[f])
            else:
                self._tops[f], functions = r_tops(self.texts.get(f, ""))
                self.functions[f] = {(): functions}
        return self._tops[f]

    def has(self, f: str, name: str) -> bool:
        """Whether a file defines a name at its top level; not for one that a Python file only imports."""
        return name in self.tops(f) and (not f.endswith(".py") or bool(self.tops(f)[name]))

    # -- Python --

    def python(self, f: str) -> PythonFile | None:
        return python_file(self.texts[f]) if f in self.texts else None

    def find(self, importer: str, parts: list[str], level: int) -> str | None:
        """The project's file that a module's name means: the one beside the importing file, then the library's."""
        here = PurePosixPath(importer).parent
        k = here.as_posix(), tuple(parts), level
        if k not in self._found:
            self._found[k] = self._find(here, parts, level)
        return self._found[k]

    def _find(self, here: PurePosixPath, parts: list[str], level: int) -> str | None:
        if level:
            for _ in range(level - 1):
                here = here.parent
            return self.modules.get("/".join(filter(None, ("" if here.as_posix() == "." else here.as_posix(), *parts))))
        name = "/".join(parts)
        hits = [f for m, f in self.modules.items() if m == name or m.endswith(f"/{name}")]
        beside = [f for f in hits if PurePosixPath(f).parent == here or f == f"{here.as_posix()}/{name}/__init__.py"]
        library = [f for f in hits if classify(f, self.library) == "library"]
        return next(iter(beside or sorted(library, key=len) or sorted(hits, key=len)), None)

    def file_of(self, f: str, i: Import) -> tuple[str, int] | None:
        """The project's file that an import leads to, and how many parts of the name are that file's."""
        for n in range(len(i.parts), -1 if i.level else 0, -1):
            if h := self.find(f, i.parts[:n], i.level):
                return h, n
        return None

    def lead(self, f: str, i: Import, rest: tuple[str, ...] = (), deep: int = 0) -> tuple:
        """What an import leads to, or an attribute of what it gives: (FILE, file, name), (MODULE, file), (OUTSIDE, its
        full name), or (GONE, file, name) for a name that a project's module lacks."""
        i = Import(".".join(filter(None, [i.module, i.item, *rest])), "", i.level)
        outside = OUTSIDE, "." * i.level + ".".join(i.parts)
        known = not i.level and i.parts[0] in sys.stdlib_module_names       # Python's own, unless the project's has it
        if (hit := self.file_of(f, i)) is None:
            return outside
        h, n = hit
        if n == len(i.parts):
            return outside if known else (MODULE, h)
        m = self.python_meaning(h, ".".join(i.parts[n:]), (), deep + 1)
        if m is None or m[0] == OUTSIDE and m[1].startswith(BUILTIN):
            return outside if known else (GONE, h, i.parts[n])
        return m

    def python_meaning(self, f: str, dotted: str, path: tuple[str, ...] = (), deep: int = 0) -> tuple | None:
        """What a name leads to: as lead(), or (UNKNOWN,), or None for a name that isn't defined."""
        p = self.python(f)
        if p is None or deep > DEEP:
            return (UNKNOWN,)
        root, *rest = dotted.split(".")
        if found := [self.lead(f, i, tuple(rest), deep) for i in p.brings(root, path)]:
            return next((m for m in found if m[0] != OUTSIDE), found[0])        # try: import a; except: import b
        if root in p.own:
            return FILE, f, root
        unknown = False
        for i in p.stars:
            hit = self.file_of(f, i)
            m = self.python_meaning(hit[0], dotted, (), deep + 1) if hit and hit[1] == len(i.parts) else (UNKNOWN,)
            if m == (UNKNOWN,):
                unknown = True
            elif m and not (m[0] == OUTSIDE and m[1].startswith(BUILTIN)):
                return m
        return (UNKNOWN,) if unknown else (OUTSIDE, BUILTIN + root) if root in BUILTINS else None

    # -- classes: each as (file, name) --

    def chain(self, f: str, name: str) -> tuple[list[tuple[str, str]], bool]:
        """A class with those it inherits from in the project; and whether that is all of them."""
        out, todo, whole = [], [(f, name)], True
        while todo:
            k = todo.pop(0)
            if k in out:
                continue
            out.append(k)
            for b in self.python(k[0]).classes[k[1]].bases:
                m = self.python_meaning(k[0], b) if b else None
                if m and m[0] == FILE and m[2] in self.python(m[1]).classes:
                    todo.append((m[1], m[2]))
                elif m != (OUTSIDE, f"{BUILTIN}object"):
                    whole = False
        return out, whole

    def init(self, f: str, name: str) -> list[Argument] | None:
        """The arguments a class is made with; None when they are another package's."""
        chain, whole = self.chain(f, name)
        fields: list[Argument] = []
        for h, k in chain:
            c = self.python(h).classes[k]
            if not fields and (first := next((m for m in INIT if m in c.methods), None)):
                return c.methods[first][0]
            if c.fields is not None:
                fields = [*(a for a in c.fields if a.name not in {x.name for x in fields}), *fields]
        return fields if fields or whole else None

    def receiver(self, f: str, head: str, at: Place) -> tuple[str, str] | None:
        """The class of the object that a method is called on: ("", a name) for another package's; None when the code
        doesn't show it."""
        if head in ("self", "cls") and at.cls:
            return f, at.cls
        if not head.endswith("()"):
            scope = self.scope(f, head, at.path)
            given = [s.text for s in self.value(f, scope, head)]
            makers = {m[1] if (m := re.match(rf"{re.escape(head)} = ([\w.]+)\(", text)) else "" for text in given}
            if len(makers) != 1 or "" in makers or head in self.args.get(f, {}).get(scope, ()):
                return None
            head = f"{makers.pop()}()"
        maker = head[:-2]
        m = self.meaning(f, maker, at.path) if maker and "(" not in maker else None
        if m and m[0] == FILE and m[2] in self.python(m[1]).classes:
            return m[1], m[2]
        return ("", maker) if m and m[0] == OUTSIDE else None

    # -- R --

    def visible(self, f: str) -> list[list[str]]:
        """The R files whose top-level names a file can use: the library's and those it loads, by itself or through
        another file; then those that load it, with what they load."""
        if self._links is None:
            files = [h for h in self.texts if r_file(h)]
            names = {h: PurePosixPath(h).name for h in files}
            self._links = {h: {g for g in files if g != h and names[g] in self.texts[h]}
                           if "source" in self.texts[h] and h not in self.run_alls else set() for h in files}
        if f not in self._visible:
            above = self._reach({f}, {h: {g for g, named_ in self._links.items() if h in named_} for h in self._links})
            near = self._reach({f}, self._links) | {h for h in self._links if classify(h, self.library) == "library"}
            far = self._reach(above, self._links) - near
            self._visible[f] = [sorted(near - {f}), sorted(far - {f})]
        return self._visible[f]

    def _hits(self, f: str, has) -> tuple[str, ...]:
        """The nearest visible files that have a name."""
        return next(filter(None, (tuple(filter(has, files)) for files in self.visible(f))), ())

    def _reach(self, start: set[str], links: dict[str, set[str]]) -> set[str]:
        out, todo = set(), set(start)
        while todo:
            out |= todo
            todo = {g for h in todo for g in links.get(h, ())} - out
        return out

    def r_name(self, name: str) -> str | None:
        """A name without the project's own package; None for another package's."""
        package, _, item = name.rpartition("::")
        return item if not package or package.rstrip(":") == self.package else None

    def r_meaning(self, f: str, name: str) -> tuple | None:
        """(FILE, the files that define a name, name), its own file first; None for a name of R's or of a package."""
        if (item := self.r_name(name)) is None:
            return OUTSIDE, name
        if item == name and name in self.tops(f):
            return FILE, (f,), name
        hits = self._hits(f, lambda h: item in self.tops(h))
        return (FILE, hits, item) if hits else None

    def r_function(self, f: str, name: str, path: tuple[str, ...]) -> tuple | None:
        """The function that a call leads to: R passes over a value with that name."""
        def defines(h: str, here: tuple = ()) -> bool:
            self.tops(h)
            return item in self.functions.get(h, {}).get(here, ())
        if (item := self.r_name(name)) is None:
            return None
        if item == name and any(defines(f, here) for here in prefixes(path)):
            return (LOCAL,)
        if (f, name) not in self._called:
            hits = (f,) if item == name and defines(f) else self._hits(f, defines)
            self._called[f, name] = (FILE, hits, item) if hits else None
        return self._called[f, name]

    def meaning(self, f: str, name: str, path: tuple[str, ...]) -> tuple | None:
        python = f.endswith(".py")
        root = name.split(".")[0] if python else name
        if self.scope(f, root, path):
            return (LOCAL,)
        p = self.python(f) if python else None
        here = path if p and any(i.path for i in p.imports.get(root, ())) else ()
        if (f, name, here) not in self._meanings:
            self._meanings[f, name, here] = self.python_meaning(f, name, here) if python else self.r_meaning(f, name)
        return self._meanings[f, name, here]
