"""For cleanup.py rerun (cleanup spec §3.4): the lines that didn't run and whose names mean something else in the new
code. A line that ran gave results, which are compared; for one that didn't, this follows each name it uses to its
definition in the old code and in the new (cleanup_defs.py), and each function it calls to its arguments."""
from __future__ import annotations

import ast
import re
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cleanup_read as reader  # noqa: E402
import kit_params  # noqa: E402
import lint_code  # noqa: E402
from cleanup_defs import (  # noqa: E402
    BUILTIN, FILE, GONE, LOCAL, MODULE, OUTSIDE, UNKNOWN, UNNAMED, Import, Place, Version, files_of, imports_of,
    is_import, named)
from cleanup_read import Argument, Call, Statement  # noqa: E402

PARAM_FILES = (kit_params.PIPELINE.name, kit_params.EXPLORE.name)
# What gives the parameters, besides param(): a name assigned on a line with that word in it, but not param() itself.
PARAMS_IN = re.compile(r"(?im)^\s*([A-Za-z_]\w*)\s*(?:<-|=(?!=))(?!.*\bparam(?:_path)?\s*\().*param")
# R code that gives a function without spelling one out.
GIVES_FUNCTION = re.compile(r"\b(?:approxfun|splinefun|ecdf|Vectorize|memoi[sz]e|compose|partial|colorRampPalette|"
                            r"match\.fun|get|Reduce|possibly|safely|quietly)\b")
CALL, PASSED, VALUE = "call", "passed", "value"                 # how a statement uses a name


@dataclass
class Found:
    """What a rerun can't show about lines that didn't run: sure, or for the user to look at."""
    sure: list[str] = field(default_factory=list)
    maybe: list[str] = field(default_factory=list)

    def add(self, sure: bool, text: str) -> None:
        (self.sure if sure else self.maybe).append(text)


# --- the two versions ------------------------------------------------------------------------------------------------

@dataclass
class Signature:
    """How a function's arguments changed. takes_self: a method called through its class is given the object too."""
    was: list[Argument]
    now: list[Argument]
    takes_self: bool = False

    def lost(self) -> set[str]:
        return {a.name for a in self.was} - {a.name for a in self.now}

    def trouble(self, c: Call, through_class: bool = False) -> str:
        """What is wrong with a call that was right for the old arguments."""
        if gone := sorted(self.lost() & c.named):
            return f"no longer has the argument {', '.join(gone)}"
        a, b = ([x.name for x in side if x.placed] for side in (self.was, self.now))
        new = {x.name for x in self.now} - {x.name for x in self.was}
        renamed = {y for x, y in zip(a, b) if x in self.lost() and y in new}
        both = min(len(a), len(b))
        shift = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y and y not in renamed), both)
        placed = c.placed - (through_class and self.takes_self)
        beyond = len(a) < min(placed, len(b)) and placed < reader.MANY      # what `...` took has a name now
        if placed > shift and (shift < both or len(a) > len(b) or beyond):
            return "has its arguments in another order"
        had = {x.name for x in self.was if not x.needed}
        missing = [x.name for x in self.now if x.needed and (x.name in new - renamed or x.name in had)
                   and x.name not in c.named and not (x.placed and b.index(x.name) < placed)]
        return f"needs the argument {', '.join(missing)}" if missing else ""


@dataclass
class Given:
    """Where a version gives an attribute or an item its values."""
    f: str
    cls: str                                                    # an attribute's class; the function of an item's list
    by: list[tuple[str, Statement]]                             # the values, each with its statement


class Changes:
    """The two versions side by side. now_at: each old file's path in the new code; moved: (old file, new file,
    function) for each function that only moved; ran: whether a statement of the new code ran."""

    def __init__(self, old: Version, new: Version, now_at: dict[str, str], moved: set[tuple[str, str, str]],
                 ran: Callable | None = None) -> None:
        self.old, self.new, self.now_at, self.moved = old, new, now_at, moved
        self.was_at = {b: a for a, b in now_at.items()}
        self.ran = ran or (lambda f, s: False)
        self._wrong: dict[tuple, str] = {}
        self.used = self._used(new, self.ran) if ran else set()     # where a name in a line that ran leads
        self.read_by = [self._used(v, lambda f, s: True) if ran else set() for v in (old, new)]
        self.given = self._given()
        self.signatures = self._signatures()
        self.methods = defaultdict(list)                        # a method's name -> its signatures
        for (_, kind, name), g in self.signatures.items():
            if kind == "method":
                self.methods[name.split(".")[-1]].append(g)

    # -- names --

    def _place(self, v: Version, f: str, name: str, path: tuple[str, ...]) -> list[tuple]:
        """The (file, function, name) that a name's value is given in."""
        root = name.split(".")[0] if f.endswith(".py") else name
        if here := v.scope(f, root, path):
            return [(f, here, root)]
        m = v.meaning(f, name, path)
        return [(h, (), m[2]) for h in files_of(m)] if m and m[0] == FILE else []

    def _used(self, v: Version, ran: Callable) -> set[tuple]:
        """Where the names lead in the statements that ran."""
        return {place for f, found in v.files.items() for s, at in zip(found, v.places[f])
                if (s.names or s.dotted) and ran(f, s)
                for name in s.names | s.dotted if name[:1] != "." and "(" not in name
                for place in self._place(v, f, name, at.path)}

    def _given_otherwise(self, was: list[tuple[str, Statement]], now: list[tuple[str, Statement]], f: str) -> bool:
        """Whether a value is given in another way: by a statement that ran, or by one statement less."""
        a, b = sorted(text for text, _ in was), sorted(text for text, _ in now)
        if not a or not b or a == b:
            return False
        return any(self.ran(f, s) for text, s in now if text not in a) or len(b) < len(a) and set(b) <= set(a)

    def unused(self, f0: str, f: str, name: str, path0: tuple, path: tuple) -> bool:
        """Whether a name is given its value in another way now, and no line that uses it ran."""
        places = self._place(self.new, f, name, path)
        if not places or set(places) & self.used:
            return False
        was = self._place(self.old, f0, name, path0)
        sides = [[(h, [(s.text, s) for s in v.value(h, here, n)]) for h, here, n in side]
                 for v, side in ((self.old, was), (self.new, places))]
        return bool(was) and all(any(self._given_otherwise(a, b, h) for _, a in sides[0]) for h, b in sides[1])

    def leftover(self, f0: str, f: str, name: str, path0: tuple, path: tuple) -> bool:
        """Whether a statement gives a value to a name that the old code used and the new code doesn't, and the old
        code's other statement that did has another name now."""
        here, now = self.old.scope(f0, name, path0), self.new.scope(f, name, path)
        if bool(here) != bool(now) or (f0, here, name) not in self.read_by[0] or (f, now, name) in self.read_by[1]:
            return False
        left = {s.text for s in self.new.value(f, now, name)}
        if all(s.text in left for s in self.old.value(f0, here, name)) and not (
                here and name in self.old.args[f0].get(here, ()) and name not in self.new.args[f].get(now, ())):
            return False
        word = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
        return bool(now) or not any(word.search(t) for h, t in self.new.texts.items() if h not in self.new.files)

    def exchanged(self, f0: str, f: str, name: str, path0: tuple, path: tuple) -> bool:
        """Whether a name is another definition's now: the old one has another name, or the new one had."""
        for h, here, n in self._place(self.new, f, name, path):
            h0 = f0 if h == f else self.was_at.get(h)
            if h0 is None or h0 not in self.old.files or h not in self.new.files:
                continue
            was = self.old.bodies(h0, self.old.scope(f0, name, path0) if here else ())
            now = self.new.bodies(h, here)
            if n in was and n in now and was[n] != now[n] and (
                    any(m not in now and body == now[n] for m, body in was.items())
                    or any(m not in was and body == was[n] for m, body in now.items())):
                return True
        return False

    def newly(self, h0: str | None, h: str, name: str) -> bool:
        """Whether a file has a name that it lacked, in place of the definition in the old file."""
        before = self.was_at.get(h)
        if before is not None and self.old.has(before, name):
            return False
        at = self.now_at.get(h0) if h0 else None
        if at is None or at == h:
            return True
        if h.endswith(".py"):
            return self.new.python_meaning(at, name) in (None, (FILE, h, name), (OUTSIDE, BUILTIN + name))
        return name not in self.new.tops(at)

    def same_definition(self, h0: str, h: str, name0: str, name: str, seen: frozenset) -> bool:
        a, b = self.old.tops(h0).get(name0), self.new.tops(h).get(name)
        if not a or a != b:
            return False
        if not h.endswith(".py") or (h0, h, name) in seen:
            return True
        nodes = self.old.python(h0).defined.get(name0, ())
        used = {x.id for n in nodes for x in ast.walk(n) if isinstance(x, ast.Name)}
        return all(self.same(self.old.python_meaning(h0, x), self.new.python_meaning(h, x), seen | {(h0, h, name)})
                   for x in used - {name0})

    def same(self, a: tuple | None, b: tuple | None, seen: frozenset = frozenset()) -> bool:
        """Whether a name leads to the same definition in both versions, or to the one that replaced it."""
        if a == b and (a is None or a[0] not in (FILE, MODULE)) or a is not None and a[0] == GONE:
            return True
        if a is None or b is None:
            return False
        if a == (LOCAL,) and b[0] == FILE:                      # a name of the function's own is now the file's
            return any(self.newly(None, h, b[2]) for h in files_of(b))
        if a[0] != b[0]:
            return {a[0], b[0]} == {UNKNOWN, OUTSIDE}           # import * of another package, or not
        if a[0] == MODULE:
            return self.now_at.get(a[1]) == b[1]
        return a[0] == FILE and any(
            self.now_at.get(h0) == h and a[2] == b[2] or (h0, h, b[2]) in self.moved or self.newly(h0, h, b[2])
            or self.same_definition(h0, h, a[2], b[2], seen) for h0 in files_of(a) for h in files_of(b))

    def before(self, f0: str, f: str, path: tuple[str, ...], root: str) -> tuple[str, ...]:
        """A function's path in the old code: when it was renamed, that of one with this name of its own."""
        local = self.old.local.get(f0, {})
        if not path or path in local:
            return path
        return next((k for k, names in local.items() if root in names and k not in self.new.local[f]
                     and len(k) <= len(path) and (k[-1] == UNNAMED) == (path[len(k) - 1] == UNNAMED)), path)

    def taken_in(self, a: tuple | None, f: str, name: str, path: tuple[str, ...]) -> bool:
        """Whether a name that was a file's is the function's own now because it is an argument, or because the file has
        it no more."""
        if a is None or a[0] != FILE or not (here := self.new.scope(f, name, path)):
            return False
        return name in self.new.args[f].get(here, ()) or not any(
            self.new.has(h, a[2]) for h0 in files_of(a) if (h := self.now_at.get(h0)))

    def name(self, f0: str, f: str, name: str, path0: tuple, path: tuple, how: str = VALUE, moved: bool = False) -> str:
        """What is wrong with a name in a statement of the new code, or ""."""
        k = f0, f, name, path0, path, how, moved
        if k not in self._wrong:
            self._wrong[k] = self._name(*k)
        return self._wrong[k]

    def _name(self, f0: str, f: str, name: str, path0: tuple, path: tuple, how: str, moved: bool) -> str:
        python = f.endswith(".py")
        root = name.split(".")[0] if python else name
        path0 = path0 if moved else self.before(f0, f, path0, root)
        a, b = self.old.meaning(f0, name, path0), self.new.meaning(f, name, path)
        if python and not moved and a != (LOCAL,):
            was, now = (v.python(g) and v.python(g).brings(root, p)
                        for v, g, p in ((self.old, f0, path0), (self.new, f, path)))
            if was and now and (why := self.misplaced(f0, f, was[0], now[0])):
                return f"{root}: {why}"
        if not python:
            x, y = self.old.r_function(f0, name, path0), self.new.r_function(f, name, path)
            if how == CALL:
                if x and not y and b and not self.same(x, b) and not self.taken_in(x, f, name, path):
                    return f"{name}: {described(x)} in the old code, no function in the new"
                if not x and not y and not self.gives_function(f0, name, path0):
                    return ""                                   # R's own: a value can't hide it
                a, b = x or a, y or b
            if a is None:                                       # a column, or a function that the paper's hides now
                return f"{name}: not the paper's in the old code, {described(y)} in the new" \
                    if y and how != VALUE else ""
        if self.same(a, b) or b == (LOCAL,) and self.taken_in(a, f, root, path):
            if self.exchanged(f0, f, name, path0, path):
                return f"{name}: another definition has this name now"
            return f"{name}: its value is given in another way, and no line that uses it ran" \
                if self.unused(f0, f, name, path0, path) else ""
        if b is None or b[0] == GONE:
            return f"{name}: " + (f"{b[1]} no longer has it" if b else "the new code no longer defines it")
        return f"{name}: {described(a)} in the old code, {described(b)} in the new"

    def gives_function(self, f0: str, name: str, path0: tuple[str, ...]) -> bool:
        """Whether a value that R code calls may be a function: an argument, or what a function gives."""
        here = self.old.scope(f0, name, path0)
        if here and name in self.old.args[f0].get(here, ()):
            return True
        return any(GIVES_FUNCTION.search(s.text) for h, p, n in self._place(self.old, f0, name, path0)
                   for s in self.old.value(h, p, n))

    # -- imports --

    def misplaced(self, f0: str, f: str, was: Import, now: Import) -> str:
        """What is wrong with an import that is written as before and leads to another file. A file in another folder
        may be out of its reach."""
        x, y = self.old.file_of(f0, was), self.new.file_of(f, now)
        if not x or was.what != now.what or y and x[0] == y[0] or x[0] in self.new.texts:
            return ""
        if y and (PurePosixPath(y[0]).parent == PurePosixPath(f).parent or any(
                s.line == now.line and is_import(s) and self.ran(f, s) for s in self.new.files.get(f, ()))):
            return ""
        return f"{x[0]} is gone" + (f", and {y[0]} is in another folder" if y else "")

    def imports(self, f0: str, f: str, s: Statement) -> list[str]:
        """What is wrong with an import statement."""
        out, node = [], ast.parse(s.text).body[0]
        found = imports_of(node) if isinstance(node, ast.ImportFrom) else \
            [(a.asname or a.name, Import(a.name, "", 0, s.line)) for a in node.names]
        for name, i in found:
            i = Import(i.module, i.item, i.level, s.line)
            if why := self.misplaced(f0, f, i, i):
                out.append(f"{name}: {why}")
                continue
            a, b = self.old.lead(f0, i), self.new.lead(f, i)
            if not self.same(a, b):
                out.append(f"{name}: {b[1]} no longer has it" if b[0] == GONE else
                           f"{name}: {described(a)} in the old code, {described(b)} in the new")
        return out

    # -- attributes and items --

    def _givers(self, v: Version) -> dict[tuple[str, str], list[Given]]:
        """{(file, attribute or item): where it is given its values, for each class or function}."""
        found: dict[tuple, Given] = {}
        for f, statements in v.files.items():
            for s, at in zip(statements, v.places[f]):
                sets = dict(s.sets)
                if at.body and s.kind != "function":
                    sets |= {f".{n}": s.text for n in s.assigns}
                for key, text in sets.items():
                    cls = at.cls if key[0] == "." else self._list(v, f, key, at)
                    found.setdefault((f, key, cls), Given(f, cls, [])).by.append((text, s))
        out = defaultdict(list)
        for (f, key, _), g in found.items():
            out[f, key].append(g)
        return out

    def _list(self, v: Version, f: str, key: str, at: Place) -> str:
        """The function that an item's list or data frame is one of the own names of."""
        return " ".join(v.scope(f, key.split("[")[0], at.path))

    def _given(self) -> dict[str, list[Given]]:
        """The attributes and items that are given a value in another way, and that no line that ran uses."""
        was, now = self._givers(self.old), self._givers(self.new)
        gets, whole = set(), set()                              # what the lines that ran use
        for f, found in self.new.files.items():
            for s in found:
                if (s.gets or s.whole) and self.ran(f, s):
                    gets |= s.gets
                    whole |= {(f, n) for n in s.whole}
        out = defaultdict(list)
        for (f, key), found in now.items():
            before = {g.cls: g for g in was.get((self.was_at.get(f), key), ())}
            for g in found:
                if g.cls in before and key not in gets and (f, key.split("[")[0]) not in whole \
                        and self._given_otherwise(before[g.cls].by, g.by, f):
                    out[key].append(g)
        return out

    def items(self, f: str, s: Statement, at: Place, why: Found) -> None:
        """The attributes and items of a statement that are given a value in another way."""
        for key in sorted(s.gets & self.given.keys()):
            homes, name = self.given[key], key
            if key[0] == ".":
                heads = [d.rpartition(".")[0] for d in s.dotted if d.endswith(key)]
                owners = [self.new.receiver(f, h, at) or self._class(f, h, at) for h in heads]
                if owners and all(k and not any(not g.cls or (g.f, g.cls) in self.new.chain(*k)[0]
                                                for g in homes if k[0]) for k in owners):
                    continue                                    # another class's
                sure = any(k and k[0] for k in owners)
                name = next((d for d in sorted(s.dotted) if d.endswith(key)), key)
            else:
                owner, here = key.split("[")[0], self._list(self.new, f, key, at)
                if here and owner not in self.new.args[f].get(tuple(here.split(" ")), ()):
                    homes = [g for g in homes if (g.f, g.cls) == (f, here)]     # another function's list
                sure = any((g.f, g.cls) == (f, here) for g in homes)
                if not homes:
                    continue
            why.add(sure, f"{name}: its value is given in another way, and no line that uses it ran")

    def _class(self, f: str, head: str, at: Place) -> tuple[str, str] | None:
        """The class that a name is."""
        m = self.new.meaning(f, head, at.path) if head and "(" not in head else None
        known = m and m[0] == FILE and f.endswith(".py") and m[2] == head.split(".")[-1]
        return (m[1], m[2]) if known and m[2] in self.new.python(m[1]).classes else None

    # -- arguments --

    def _functions(self, v: Version, f: str) -> dict[tuple[str, str], list[Argument]]:
        """{(kind, name): arguments} for a file's functions, its methods aside."""
        found = v.files[f]
        return {("inner" if at.path else "top", name): s.args for i, (s, at) in enumerate(zip(found, v.places[f]))
                if s.kind == "function" and not at.body and (name := named(found, i)) != UNNAMED}

    def _signatures(self) -> dict[tuple[str, str, str], Signature]:
        was = {f: self._functions(self.old, f) for f in self.old.files}
        now = {f: self._functions(self.new, f) for f in self.new.files}
        out = {}
        for f0, found in was.items():
            for k, args in found.items():
                f = self.now_at.get(f0)
                if k not in now.get(f, {}):                     # it moved, and changed on the way
                    f = next((h for h, ks in now.items() if k in ks and k not in was.get(self.was_at.get(h), {})), None)
                if f is not None and now[f][k] != args:
                    out[(f, *k)] = Signature(args, now[f][k])
        for f0, name in self.classes():
            if (home := self.home(f0, name)) is None:
                continue
            a, b = self.old.init(f0, name), self.new.init(*home)
            if a is not None and b is not None and a != b:
                out[home[0], "top", name] = Signature(a, b)
            methods = self.new.python(home[0]).classes[name].methods
            for m, (args, takes_self) in self.old.python(f0).classes[name].methods.items():
                if m in methods and methods[m][0] != args:
                    out[home[0], "method", f"{name}.{m}"] = Signature(args, methods[m][0], takes_self)
        return out

    def classes(self) -> list[tuple[str, str]]:
        """The old code's classes, when a file that was read has one: (file, name)."""
        def has_class(f: str) -> bool:
            return f.endswith(".py") and bool((p := self.old.python(f)) and p.classes)
        if not any(map(has_class, self.old.files)):
            return []
        return [(f, name) for f in self.old.texts if has_class(f) for name in self.old.python(f).classes]

    def home(self, f0: str, name: str) -> tuple[str, str] | None:
        """The new code's file and name of an old class."""
        def has_class(f: str | None) -> bool:
            return f in self.new.texts and bool((p := self.new.python(f)) and name in p.classes)
        if has_class(f := self.now_at.get(f0)):
            return f, name
        return next(((f, name) for f in self.new.texts if f.endswith(".py") and has_class(f)), None)

    def _signature(self, f: str, name: str, at: Place) -> list[tuple[Signature, bool, bool]]:
        """How the arguments changed of the function that a name leads to: each with whether it is that one for sure,
        and whether it is a method called through its class."""
        if not f.endswith(".py"):
            m = self.new.r_function(f, name, at.path) or self.new.meaning(f, name, at.path)
            kind, last = "top", name
        else:
            head, _, last = name.rpartition(".")
            m = self.new.meaning(f, name, at.path) if name[:1] != "." and "(" not in name else None
            if head and not (m and m[0] == FILE and m[2] == last):
                return self._method(f, head, last, m, at)
            kind = "top"
            if name == "cls" and at.cls:
                m = FILE, f, at.cls
        if m == (LOCAL,):
            m, kind = (FILE, f, name), "inner"
        found = [self.signatures.get((h, kind, m[2])) for h in files_of(m)] if m and m[0] == FILE else []
        return [(g, True, False) for g in found if g][:1]

    def _method(self, f: str, head: str, last: str, m: tuple | None, at: Place) -> list[tuple[Signature, bool, bool]]:
        if not self.methods and last != "__init__" or m and m[0] in (OUTSIDE, MODULE, GONE):
            return []
        through = self._class(f, head, at)
        own = through or ((f, at.cls) if head == "super()" and at.cls else self.new.receiver(f, head, at))
        if own is None:
            return [(g, False, False) for g in self.methods.get(last, ())]
        chain = self.new.chain(*own)[0][head == "super()":] if own[0] else []
        for h, k in chain:
            if last == "__init__" and (g := self.signatures.get((h, "top", k))):
                g = Signature(g.was, g.now, True)
                return [(g, True, bool(through))]
            if last in self.new.python(h).classes[k].methods:
                g = self.signatures.get((h, "method", f"{k}.{last}"))
                return [(g, True, bool(through))] if g else []
        return []

    def calls(self, f: str, s: Statement, at: Place) -> Found:
        """The calls of functions whose arguments changed."""
        out = Found()
        if not self.signatures:
            return out
        for c in s.calls:
            for g, sure, through in self._signature(f, c.fun, at):
                if why := g.trouble(c, through):
                    out.add(sure and not c.unpacks, f"{c.fun}() {why}")
            for name in sorted(c.passed):
                for g, sure, _ in self._signature(f, name, at):
                    if gone := sorted(g.lost() & c.named):
                        out.add(sure, f"{name}() no longer has the argument {', '.join(gone)}")
        given = {n for c in s.calls for n in c.named}
        for name in sorted(s.names if not out.sure and given else ()):
            for g, *_ in self._signature(f, name, at):
                if gone := sorted(g.lost() & given):
                    out.maybe.append(f"{name}() no longer has the argument {', '.join(gone)}")
        return out


def described(m: tuple | None) -> str:
    if m is None or m[0] == UNKNOWN:
        return "not the paper's"
    if m[0] == FILE:
        return f"{m[2]} in {', '.join(files_of(m))}"
    return "the function's own" if m[0] == LOCAL else "Python's own" if m[1].startswith(BUILTIN) else m[1]


# --- parameters and files --------------------------------------------------------------------------------------------

class Parameters:
    """Which code reads a parameter."""

    def __init__(self, texts: dict[str, str]) -> None:
        self.holders = {m for t in texts.values() for m in PARAMS_IN.findall(t)}
        self.by_name = {f for f, t in texts.items() if reader.readable(f) and lint_code.reads_params_by_name(f, t)}

    def reads(self, f: str, text: str, name: str) -> str:
        """"sure" when a statement reads a parameter, "maybe" when it reads a column or an item with that name."""
        n = re.escape(name)
        if re.search(rf"(?<!\w)param(?:_path)?\s*\(\s*[\"']{n}[\"']", text) or \
                f in self.by_name and re.search(rf"[\"']{n}[\"']", text) or \
                any(name in text for name in PARAM_FILES) and re.search(rf"(?<!\w){n}(?!\w)", text):
            return "sure"
        item = rf"(?:\[\s*(?:\[\s*)?[^\[\]]*?|\.\s*get\s*\(\s*)[\"']{n}[\"']"
        attribute = rf"\.{n}(?!\w)" if f.endswith(".py") else rf"[$@]\s*`?{n}`?(?![\w.])"
        found = [m.group(1) or "" for m in re.finditer(
            rf"([A-Za-z_][\w.]*?)?\s*(?:\([^()]*\))?\s*(?:{item}|{attribute})", text)]
        if any("param" in h.lower() or h in self.holders for h in found):
            return "sure"
        return "maybe" if found else ""


def names_file(text: str, gone: str, now: set[str]) -> str:
    """Whether code names a file that is gone: "sure"; "maybe", when another folder has a file with that name; or ""."""
    out = ""
    for m in re.finditer(rf"(?<![\w.-])((?:[^\s\"'(),;=]*/)?){re.escape(PurePosixPath(gone).name)}(?![\w.-])", text):
        path = re.sub(r"^(?:.*\$\{?\w+\}?/|(?:\.{1,2}/)+)", "", m.group())
        if not (gone == path or gone.endswith(f"/{path}") or path.endswith(f"/{gone}")):
            continue
        if not any(f == path or f.endswith(f"/{path}") or path.endswith(f"/{f}") for f in now):
            return "sure"
        out = out or ("maybe" if "/" not in path else "")
    return out


# --- the lines that didn't run ---------------------------------------------------------------------------------------

def changed_names(old: Version, new: Version, now_at: dict[str, str]) -> set[str]:
    """The names that the changed files define, import or take arguments for in another way, and the attributes and
    items they give another value: those to look for in the rest of the paper's code. files of the versions: the
    changed ones."""
    ch = Changes(old, new, now_at, set())
    out = {name.split(".")[-1] for _, _, name in ch.signatures} | lost_attributes(ch).keys()
    for f in old.files:
        g = now_at.get(f)
        was, now = old.tops(f), new.tops(g) if g else {}
        for n in was.keys() | now.keys():
            if (n in was) != (n in now) or bool(was.get(n)) != bool(now.get(n)):
                out.add(n)
            elif was.get(n) != now.get(n) and not (is_function(old, f, n) and is_function(new, g, n)):
                out.add(n)
        if f.endswith(".py"):
            a, b = old.python(f), new.python(g) if g else None
            if a and b:
                out |= {n for n in a.imports.keys() & b.imports.keys()
                        if {i.what for i in a.imports[n]} != {i.what for i in b.imports[n]}}
            if f != g:
                out.add(PurePosixPath(f.removesuffix("/__init__.py")).stem)
    for g in new.files:
        out |= new.tops(g).keys() if g not in ch.was_at else set()
    was, now = ch._givers(old), ch._givers(new)
    for (f, key), found in now.items():
        before = was.get((ch.was_at.get(f), key), [])
        texts = [sorted((g.cls, text) for g in side for text, _ in g.by) for side in (before, found)]
        if before and texts[0] != texts[1]:
            out.add(key[1:] if key[0] == "." else key.partition("[")[2][:-1])
    return out


def is_function(v: Version, f: str, name: str) -> bool:
    """Whether a file's top-level name is a function or a class; its statements have to run when they change."""
    if f.endswith(".py"):
        return bool(p := v.python(f)) and not p.value(name)
    return name in v.functions.get(f, {}).get((), ())


def lost_attributes(ch: Changes) -> dict[str, list[tuple[str, str]]]:
    """{method or attribute: the old classes that had it, by file and name}, for those that the class has no more."""
    out = defaultdict(list)
    found = [(f, name) for f, name in ch.classes() if f in ch.old.files]
    everywhere = {n for f in ch.new.texts if f.endswith(".py") and (p := ch.new.python(f)) for c in p.classes.values()
                  for n in c.attributes} if found else set()
    for f0, name in found:
        home = ch.home(f0, name)
        now = attributes(ch.new, home) if home else everywhere
        for n in ch.old.python(f0).classes[name].attributes - now:
            out[n].append((f0, name))
    return out


def attributes(v: Version, k: tuple[str, str]) -> set[str]:
    return {n for f, name in v.chain(*k)[0] for n in v.python(f).classes[name].attributes}


@dataclass
class Look:
    """The search in the lines that didn't run. ran: whether a statement of the new code ran; where: its place and
    text; sources: for a statement of a function that only moved, each old one with its file and whether it ran; skip:
    the statements that are judged already; params and files: the parameters and the code files that are gone."""
    changes: Changes
    ran: Callable
    where: Callable
    sources: dict[int, list[tuple[str, Statement, bool]]]
    skip: set[int]
    params: set[str]
    files: set[str]

    def __call__(self) -> Found:
        ch, out = self.changes, Found()
        params, now = Parameters(ch.new.texts), set(ch.new.texts)
        self.lost = lost_attributes(ch)
        for f, found in ch.new.files.items():
            for s, at in zip(found, ch.new.places[f]):
                before = self.sources.get(id(s), [])
                if id(s) in self.skip or self.ran(f, s) and all(ran for *_, ran in before):
                    continue
                why = ch.calls(f, s, at)
                for name in sorted(n for n in self.params if n in s.text):
                    self._add(why, params.reads(f, s.text, name), f"{name} is no longer a parameter")
                for gone in sorted(self.files):
                    self._add(why, names_file(s.text, gone, now), f"{gone} is gone")
                self._names(f, s, at, before, why)
                ch.items(f, s, at, why)
                if self.lost and f.endswith(".py"):
                    self._attributes(f, s, at, why)
                side, more = (out.sure, why.sure) if why.sure else (out.maybe, why.maybe)
                if more:
                    side.append(f"{self.where(f, s)} ({'; '.join(dict.fromkeys(more))})")
        return out

    def _add(self, why: Found, how: str, text: str) -> None:
        if how:
            why.add(how == "sure", text)

    def _names(self, f: str, s: Statement, at: Place, before: list, why: Found) -> None:
        ch, python, f0 = self.changes, f.endswith(".py"), self.changes.was_at.get(f)
        olds = [(g, ch.old.place_of[id(s0)].path) for g, s0, _ in before] or \
            ([(f0, at.path)] if f0 in ch.old.files else [])
        if python and is_import(s):
            for g, _ in olds[:1]:
                why.sure += ch.imports(g, f, s)
            return
        called, passed = {c.fun for c in s.calls}, {n for c in s.calls for n in c.passed}
        told = set()
        for name in sorted(n for n in s.names | s.dotted if n[:1] != "." and "(" not in n):
            hows = [VALUE] if python else [*([CALL] if name in called or name not in s.values else []),
                                           *([PASSED if name in passed else VALUE] if name in s.values else [])]
            for (g, path0), how in ((o, h) for o in olds for h in hows):
                root = name.split(".")[0] if python else name
                if root not in told and (wrong := ch.name(g, f, name, path0, at.path, how, bool(before))):
                    told.add(root)
                    why.add(python or how == CALL or name not in s.columns, wrong)
        for name in sorted(s.assigns if s.kind != "function" and not at.body and not s.text.endswith("<-") else ()):
            for g, path0 in olds:
                if name not in told and ch.leftover(g, f, name, ch.before(g, f, path0, name), at.path):
                    told.add(name)
                    why.sure.append(f"{name}: no line of the new code uses it")

    def _attributes(self, f: str, s: Statement, at: Place, why: Found) -> None:
        """The methods and attributes that their class has no more."""
        new = self.changes.new
        for d in sorted(s.dotted):
            parts = d.split(".")
            for i in range(1, len(parts)):
                if (n := parts[i]) not in self.lost:
                    continue
                head, whole = ".".join(parts[:i]), ".".join(parts[:i + 1])
                m = new.meaning(f, whole, at.path) if head and "(" not in head else None
                if m and (m[0] in (OUTSIDE, MODULE, GONE) or m[0] == FILE and m[2] == n):
                    continue
                k = self.changes._class(f, head, at) or new.receiver(f, head, at)
                if k and (not k[0] or n in attributes(new, k)):
                    continue
                if k:
                    why.add(new.chain(*k)[1], f"{whole}: {k[1]} no longer has it")
                else:
                    had = ", ".join(sorted({f"{c} in {g}" for g, c in self.lost[n]}))
                    why.maybe.append(f".{n}: {had} no longer has it")
