"""The lines that didn't run and whose names mean something else in the new code (cleanup_names.py), on small invented
files: what is reported for sure, what is for the user to look at, and the ordinary changes that aren't reported."""
import shutil
from pathlib import PurePosixPath

import pytest

import cleanup_defs as defs
import cleanup_names as names
import cleanup_read as reader
from build_fixture import write

R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")


def look(tmp_path, old, new, moved=(), ran=(), params=(), now_at=None, package=""):
    """The report on two versions of a project ({path: text}), its changed lines aside. ran: the first words of the
    lines that ran."""
    sides = []
    for word, files in (("old", old), ("new", new)):
        for f, text in files.items():
            write(tmp_path / word / f, text)
        found = reader.statements([(f, tmp_path / word / f, None) for f in files])
        sides.append(names.Version(files, found, ["code/lib"], package))
    at = {f: f for f in old if f in new} | (now_at or {})

    def did(f, s):
        return any(line_of(new, f, s).startswith(r) for r in ran)
    changes = names.Changes(*sides, at, set(moved), did)
    gone = {f for f in old if f not in new}
    judged = {id(s) for a, b in at.items() for s in reader.changed(sides[0].files[a], sides[1].files[b])[1]}
    found = names.Look(changes, did, lambda f, s: f"{PurePosixPath(f).name}:{s.line}", {}, judged, set(params), gone)()
    return found.sure, found.maybe


def line_of(files, f, s):
    return files[f].split("\n")[s.line - 1].strip()


LIB, USE = "code/lib/tools.py", "code/use.py"


def py(tmp_path, lib, new_lib, use, new_use=None, **more):
    return look(tmp_path, {LIB: lib, USE: use}, {LIB: new_lib, USE: new_use or use}, **more)


# -- names -------------------------------------------------------------------------------------------------------------------

def test_nothing_is_reported_when_nothing_changed(tmp_path):
    lib = "from math import log\nBASE = 2\n\n\nclass Fit:\n    def go(self, n=BASE):\n        return log(n)\n"
    use = "import tools\nfrom tools import Fit\nx = [r for r in Fit().go(3)]\nprint(tools.BASE, x, nowhere)\n"
    assert py(tmp_path, lib, lib, use) == ([], [])


@pytest.mark.parametrize("use", ["from tools import load\nload(1)\n", "import tools\ntools.load(1)\n",
                                 "from lib import tools as t\nmap(t.load, [])\n", "from tools import *\nload(1)\n",
                                 "import tools\ngetattr(tools, 'load')(1)\n"])
def test_a_renamed_function_is_found_however_it_is_taken(tmp_path, use):
    sure, maybe = py(tmp_path, "def load(x):\n    return x\n", "def read(x):\n    return x\n", use)
    assert sure and maybe == [] and all("load" in line for line in sure)


def test_the_same_name_of_another_module_is_not_reported(tmp_path):
    lib = "from math import log\n\n\ndef load(x):\n    return x\n\n\ndef mean(x):\n    return log(x)\n"
    new = "import math\n\n\ndef read(x):\n    return x\n\n\ndef average(x):\n    return math.log(x)\n"
    use = ("import json\nimport statistics as st\nfrom scipy.stats import log\n"
           "json.load(open('a'))\nprint(st.mean([1]), log(2))\n")
    assert py(tmp_path, lib, new, use) == ([], [])


def test_a_file_in_another_folder_needs_its_new_place(tmp_path):
    lib, core = "def load(x):\n    return x\n", "code/lib/core/tools.py"
    old = {LIB: lib, USE: "from tools import load\nprint(load(1))\n"}
    moved = {"now_at": {LIB: core}}
    assert look(tmp_path, old, {core: lib, USE: "from core.tools import load\nprint(load(1))\n"}, **moved) == ([], [])
    sure, _ = look(tmp_path, old, {core: lib, USE: old[USE]}, **moved)
    assert sure == [f"use.py:{n} (load: {LIB} is gone, and {core} is in another folder)" for n in (1, 2)]


def test_a_name_a_packages_front_no_longer_has(tmp_path):
    front, use = "code/lib/rates/__init__.py", "from rates import load\nload(1)\n"
    core = "def load(x):\n    pass\ndef save():\n    pass\n"
    old = {front: "from .core import load, save\n", "code/lib/rates/core.py": core, USE: use}
    sure, _ = look(tmp_path, old, old | {front: "from .core import save\n"})
    assert sure == [f"use.py:{n} (load: {front} no longer has it)" for n in (1, 2)]


def test_a_moved_functions_names_can_mean_another_function(tmp_path):
    shown = "def shown(x):\n    return label(x)\n"
    old = {LIB: "def label(x):\n    return x\n", USE: "def label(x):\n    return str(x)\n\n\n" + shown}
    new = {LIB: old[LIB] + "\n\n" + shown, USE: "from tools import shown\n"}
    sides = [names.Version(files, {f: reader.python_statements(t.encode()) for f, t in files.items()}, ["code/lib"])
             for files in (old, new)]
    changes = names.Changes(*sides, {LIB: LIB, USE: USE}, {(USE, LIB, "shown")})
    assert changes.name(USE, LIB, "label", ("shown",), ("shown",), True, True) == \
        "label: label in code/use.py in the old code, label in code/lib/tools.py in the new"
    # The same function in both places is the same, and so is one that both files import.
    for text in ("def label(x):\n    return x\n\n\n", "from tools import label\n"):
        old[USE] = text + shown
        sides[0] = names.Version(old, {f: reader.python_statements(t.encode()) for f, t in old.items()}, ["code/lib"])
        changes = names.Changes(*sides, {LIB: LIB, USE: USE}, {(USE, LIB, "shown")})
        assert changes.name(USE, LIB, "label", ("shown",), ("shown",), True, True) == ""


def test_an_import_of_another_function_under_the_same_name(tmp_path):
    use = "from math import log\n\n\ndef f(x):\n    return log(x)\n"
    sure, _ = look(tmp_path, {USE: use}, {USE: use.replace("import log", "import log10 as log")}, ran=("from", "def"))
    assert sure == ["use.py:5 (log: math.log in the old code, math.log10 in the new)"]
    other = {USE: use.replace("from math import log", "import math").replace("log(x)", "math.log(x)")}
    assert look(tmp_path, {USE: use.replace("from math import log", "from math import *")}, {USE: use}) == ([], [])
    assert look(tmp_path, other, other) == ([], [])


def test_a_changed_value_needs_a_line_that_uses_it(tmp_path):
    old = "CUT = 5\n\n\ndef f(x):\n    if x:\n        return CUT\n    low = 1\n    if not x:\n        return low\n"
    new = old.replace("CUT = 5", "CUT = 6").replace("low = 1", "low = 2")
    why = "its value is given in another way, and no line that uses it ran"
    ran = ("CUT", "def", "if", "low")
    assert look(tmp_path, {USE: old}, {USE: new}, ran=ran)[0] == [f"use.py:6 (CUT: {why})", f"use.py:9 (low: {why})"]
    more = "print(CUT)\n"
    assert look(tmp_path, {USE: old + more}, {USE: new + more}, ran=(*ran, "print"))[0] == [f"use.py:9 (low: {why})"]


def test_a_method_that_is_gone_may_be_another_objects(tmp_path):
    lib = "class Fit:\n    def go(self):\n        self.done = 1\n"
    use = ("from tools import Fit\nm = Fit()\nm.go()\nprint(m.done)\nimport os\nos.go()\nFit().go()\n"
           "def f(x):\n    x.go()\n")
    sure, maybe = py(tmp_path, lib, lib.replace("def go", "def run"), use)
    assert sure == ["use.py:3 (m.go: Fit no longer has it)", "use.py:7 (Fit().go: Fit no longer has it)"]
    assert maybe == [f"use.py:9 (.go: Fit in {LIB} no longer has it)"]


def test_a_method_is_followed_in_its_own_class(tmp_path):
    lib = ("class Table:\n    def save(self, name):\n        pass\n\n\nclass Figure:\n    def save(self, name):\n"
           "        pass\n\n\nclass Wide(Table):\n    pass\n")
    new = lib.replace("def save(self, name)", "def write(self, name)", 1).replace("save(self, name)", "save(self, n, d)")
    use = ("from tools import Table, Figure, Wide\nTable().save(1)\nFigure().save(1)\nWide().save(1)\n"
           "names = set()\nnames.save(1)\nFigure.save(Figure(), 1)\n")
    sure, maybe = py(tmp_path, lib, new, use)
    assert sure == ["use.py:2 (Table().save: Table no longer has it)", "use.py:3 (Figure().save() needs the argument d)",
                    "use.py:4 (Wide().save: Wide no longer has it)", "use.py:7 (Figure.save() needs the argument d)"]
    assert maybe == []


GIVEN = "its value is given in another way, and no line that uses it ran"


@pytest.mark.parametrize("old, new, line", [
    ("CUT = 5\n", "CUT = 6\n", "print(tools.CUT)"),
    ("CFG = {}\nCFG['b'] = 2\n", "CFG = {}\nCFG['b'] = 4\n", "print(tools.CFG['b'])"),
    ("CFG = {'a': 1, 'b': 2}\n", "CFG = {'a': 1, 'b': 4}\n", "print(tools.CFG['b'])"),
    ("class Fit:\n    low = 1\n", "class Fit:\n    low = 3\n", "print(tools.Fit.low)"),
    ("class Fit:\n    def __init__(self):\n        self.low = 1\n",
     "class Fit:\n    def __init__(self):\n        self.low = 3\n", "print(tools.Fit().low)")])
def test_a_value_that_another_file_uses(tmp_path, old, new, line):
    use = f"import tools\nif tools:\n    {line}\n"
    ran = ("import", "CUT", "CFG", "class", "low", "def", "self", "if")
    sure, maybe = py(tmp_path, old, new, use, ran=ran)
    assert [x.split(" (")[0] for x in sure + maybe] == ["use.py:3"] and GIVEN in (sure + maybe)[0]
    assert py(tmp_path, old, new, use + f"{line}  # again\n", ran=(*ran, "print")) == ([], [])


def test_the_item_of_another_functions_list(tmp_path):
    old = ("def f():\n    info = {'n': 1}\n    return info\n\n\ndef g():\n    info = {'n': 1}\n    print(info['n'])\n\n\n"
           "def h(info):\n    print(info['n'])\n")
    new = old.replace("1", "2", 1)
    sure, maybe = look(tmp_path, {USE: old}, {USE: new}, ran=("def", "info"))
    assert sure == [f"use.py:3 (info: {GIVEN})"] and maybe == [f"use.py:12 (info[n]: {GIVEN})"]


def test_a_line_that_still_gives_the_old_name_a_value(tmp_path):
    old = ("def f(n):\n    if n > 1:\n        kept = 1 / n\n    else:\n        kept = 0\n    return kept\n\n\n"
           "total = 0\nif total:\n    total += 1\nprint(total)\n")
    new = old.replace("kept = 1 / n", "share = 1 / n").replace("return kept", "return share") \
        .replace("total = 0", "count = 0").replace("if total", "if count").replace("print(total)", "print(count)")
    sure, _ = look(tmp_path, {USE: old}, {USE: new}, ran=("def", "if", "share", "return", "count", "print"))
    assert sure == ["use.py:5 (kept: no line of the new code uses it)", f"use.py:11 (total: {GIVEN})"]


def test_a_value_that_no_line_uses_any_more(tmp_path):
    old = "def f(n, low=1):\n    if n:\n        low = 5\n    if n:\n        high = 2\n        print(high)\n    return low\n"
    new = old.replace("        print(high)\n", "").replace("low=1", "least=1").replace("return low", "return least")
    sure, _ = look(tmp_path, {USE: old}, {USE: new}, ran=("def", "return"))
    assert sure == ["use.py:3 (low: no line of the new code uses it)"]


def test_each_import_of_a_name_is_followed_by_itself(tmp_path):
    lib, two = "def go(x):\n    return x\n", "code/lib/two.py"
    use = "def first():\n    from tools import go\n    go(1)\ndef second():\n    from two import go\n    go(1)\n"
    old = {LIB: lib, two: lib, USE: use}
    sure, _ = look(tmp_path, old, old | {two: lib.replace("go", "run")})
    assert sure == [f"use.py:{n} (go: {two} no longer has it)" for n in (5, 6)]
    use = "try:\n    from missing_fast import go\nexcept ImportError:\n    from tools import go\ngo(1)\n"
    sure, _ = py(tmp_path, lib, lib.replace("go", "run"), use)
    assert sure == [f"use.py:{n} (go: {LIB} no longer has it)" for n in (4, 5)]


def test_a_new_name_that_was_another_functions(tmp_path):
    lib = "def rate(x):\n    return x\n\n\ndef rate_all(x):\n    return sum(x)\n\n\nLOW = 1\nLOW_ALL = 2\n"
    new = lib.replace("rate(", "rate_one(").replace("rate_all(", "rate(").replace("LOW =", "LOW_ONE =") \
        .replace("LOW_ALL =", "LOW =")
    sure, _ = py(tmp_path, lib, new, "from tools import rate, LOW\nprint(rate(9))\nprint(LOW)\n")
    assert sure == ["use.py:2 (rate: another definition has this name now)",
                    "use.py:3 (LOW: another definition has this name now)"]
    old = "def f(x):\n    low = 1\n    high = 2\n    if x:\n        return low\n    return high\n"
    new = old.replace("low = 1", "first = 1").replace("high = 2", "low = 2").replace("return high", "return low")
    sure, _ = look(tmp_path, {USE: old}, {USE: new}, ran=("def", "low", "first", "if"))
    assert sure == ["use.py:5 (low: another definition has this name now)"]


@pytest.mark.parametrize("old, new, use", [
    ("", "", ("from math import *\nprint(len([floor(2)]))\n", "from math import floor\nprint(len([floor(2)]))\n")),
    ("import math\ndef go(n):\n    return math.floor(n)\n", None,
     ("from tools import *\nprint(math.floor(go(1)))\n",
      "import math\nfrom tools import go\nprint(math.floor(go(1)))\n"))])
def test_a_star_import_replaced_by_names(tmp_path, old, new, use):
    assert py(tmp_path, old, old if new is None else new, *use) == ([], [])


def test_a_script_and_the_file_beside_it_move_together(tmp_path):
    lib, use = "def load(x):\n    return x\n", "from helpers import load\nload(9)\n"
    old = {"code/helpers.py": lib, USE: use}
    new = {"code/tables/helpers.py": lib, "code/tables/use.py": use}
    at = {"code/helpers.py": "code/tables/helpers.py", USE: "code/tables/use.py"}
    assert look(tmp_path, old, new, now_at=at) == ([], [])


def test_a_new_file_with_the_name_of_a_python_module(tmp_path):
    use = "import io\nimport statistics\nio.StringIO()\nstatistics.mean([1])\n"
    old = {LIB: "", USE: use}
    assert look(tmp_path, old, old | {"code/lib/io.py": "def read(x):\n    return x\n"}) == ([], [])
    sure, _ = look(tmp_path, old, old | {"code/lib/statistics.py": "def mean(x):\n    return 0\n"})
    assert sure == ["use.py:4 (statistics.mean: statistics.mean in the old code, mean in code/lib/statistics.py in the "
                    "new)"]


def test_a_function_edited_on_its_way_to_the_packages_front(tmp_path):
    front, core = "code/lib/rates/__init__.py", "code/lib/rates/core.py"
    old = {front: "from .core import load\n", core: "def load(x):\n    return x\n", USE: "import rates\nrates.load(1)\n"}
    new = old | {front: "def load(x):\n    return x + 0\n", core: ""}
    assert look(tmp_path, old, new) == ([], [])


def test_a_file_that_starts_with_a_byte_order_mark(tmp_path):
    lib = "def load(x):\n    return x\n"
    old = {LIB: lib, USE: "\ufefffrom tools import load\nload(1)\n"}
    sure, _ = look(tmp_path, old, old | {LIB: lib.replace("load", "read")})
    assert len(sure) == 2


# -- arguments ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("old, new, call, why", [
    ("x, low=1", "x, lowest=1", "f(1, low=3)", "no longer has the argument low"),
    ("x, low=1", "x, lowest=1", "map(f, [1], low=3)", "no longer has the argument low"),
    ("x, low=1", "low=1, x=2", "f(1)", "has its arguments in another order"),
    ("x, y, low=1", "x, low=1", "f(1, 2)", "has its arguments in another order"),
    ("x", "x, y", "f(1)", "needs the argument y"),
    ("x, low=1", "x, low", "f(1)", "needs the argument low"),
    ("x", "x, *, y", "f(1)", "needs the argument y"),
    ("x, low=1", "x, lowest=1", "f(1, 3)", ""),
    ("x, low=1", "x, low=1, high=2", "f(1, low=3)", ""),
    ("x, low=1", "y, low=1", "f(1, low=3)", ""),
    ("x, low=1", "x, lowest=1", "g(1, low=3)", ""),
    ("x, low", "x, low, high=2", "f(*pair)", ""),
    ("x, low", "low, x", "f(*pair)", "has its arguments in another order")])
def test_a_call_that_did_not_run_and_the_functions_new_arguments(tmp_path, old, new, call, why):
    lib = f"def f({old}):\n    return 1\n\n\ndef g(x, low):\n    return x\n"
    sure, maybe = py(tmp_path, lib, lib.replace(f"f({old})", f"f({new})"), f"from tools import f, g\n{call}\n")
    assert sure == ([f"use.py:2 (f() {why})"] if why else []) and maybe == []


def test_a_dictionary_may_give_the_argument(tmp_path):
    lib = "def f(x):\n    return 1\n"
    sure, maybe = py(tmp_path, lib, lib.replace("(x)", "(x, y)"), "from tools import f\nf(1, **more)\nf(1)\n")
    assert sure == ["use.py:3 (f() needs the argument y)"] and maybe == ["use.py:2 (f() needs the argument y)"]


def test_a_methods_and_a_classs_arguments(tmp_path):
    lib = "class Fit:\n    def __init__(self, low=1):\n        pass\n\n    def go(self, n, k=1):\n        return n\n"
    new = lib.replace("low=1", "lowest=1").replace("n, k=1", "k=1, n=2")
    sure, _ = py(tmp_path, lib, new, "from tools import Fit\nm = Fit(low=3)\nm.go(5)\nm.go(k=2)\n")
    assert sure == ["use.py:2 (Fit() no longer has the argument low)",
                    "use.py:3 (m.go() has its arguments in another order)"]


@pytest.mark.parametrize("old, new, calls, wrong", [
    ("@dataclass\nclass Fit:\n    low: int = 1\n    high: int = 2\n", ("low", "lowest"),
     "Fit(low=3)\nFit(3)\nFit(high=3)\n", [2]),
    ("class Base:\n    def __init__(self, low=1):\n        pass\n\n\nclass Fit(Base):\n    pass\n", ("low", "lowest"),
     "Fit(low=3)\nFit(3)\n", [2]),
    ("class Fit:\n    def __init__(self, low=1):\n        pass\n", ("low=1", "low"), "Fit(3)\nFit()\n", [3]),
    ("class Fit(NamedTuple):\n    low: int\n", ("low", "lowest"), "Fit(low=3)\n", [2])])
def test_the_arguments_of_a_class_without_an_init_of_its_own(tmp_path, old, new, calls, wrong):
    sure, maybe = py(tmp_path, old, old.replace(*new), "from tools import Fit\n" + calls)
    assert [int(x.split(":")[1].split(" ")[0]) for x in sure] == wrong and maybe == []


def test_a_call_of_the_parents_init(tmp_path):
    lib = "class Base:\n    def __init__(self, low=1):\n        pass\n"
    use = ("from tools import Base\n\n\nclass Fit(Base):\n    def __init__(self):\n        super().__init__(low=3)\n"
           "        Base.__init__(self, low=3)\n        Base.__init__(self, 3)\n")
    sure, _ = py(tmp_path, lib, lib.replace("low", "lowest"), use)
    assert [x.split(" ")[0] for x in sure] == ["use.py:6", "use.py:7"]


def test_a_files_name_that_becomes_an_argument(tmp_path):
    old = "rows = [1]\n\n\ndef share():\n    if len(rows) > 9:\n        print(rows)\n    return 1\n\n\nshare()\n"
    new = old.replace("def share()", "def share(rows)").replace("\nshare()", "\nshare(rows)")
    assert look(tmp_path, {USE: old}, {USE: new}) == ([], [])


# -- R -----------------------------------------------------------------------------------------------------------------------

R_LIB, R_USE = "code/lib/rates.R", "code/use.R"


@R
def test_names_in_r_code(tmp_path):
    lib = "floor_n <- 3\nrates <- function(d, low = 1) {\n  if (d > 9) return(floor_n)\n  d\n}\n"
    new = lib.replace("floor_n <-", "smallest <-").replace("rates <-", "make_rates <-").replace("low", "lowest")
    use = ('source("code/lib/rates.R")\nrates(1)\nsapply(1:2, rates)\ndo.call("rates", list(1))\nprint(floor_n)\n'
           'title <- "rates by group"\nsubset(d, rates > 1)\nd$rates\nother::rates(2)\nlm(y ~ rates, d)\n')
    sure, maybe = look(tmp_path, {R_LIB: lib, R_USE: use}, {R_LIB: new, R_USE: use})
    gone = "the new code no longer defines it"
    assert sure == [f"rates.R:3 (floor_n: {gone})", *(f"use.R:{n} (rates: {gone})" for n in (2, 3, 4)),
                    f"use.R:5 (floor_n: {gone})"]
    assert maybe == [f"use.R:{n} (rates: {gone})" for n in (7, 10)]


@R
def test_a_columns_name_and_a_function_of_the_same_name_in_r(tmp_path):
    """A script's own names aren't another script's."""
    other = "f <- function(d) d[d$year > 1, ]\narrange(d, year)\nyear + 1\n"
    old = {R_USE: "year <- 2\nprint(year)\n", "code/other.R": other}
    assert look(tmp_path, old, old | {R_USE: "first <- 2\nprint(first)\n"}) == ([], [])


@R
def test_a_column_that_data_table_makes_in_a_renamed_function(tmp_path):
    old = "f <- function(d) {\n  d[, n := vapply(1:3, function(n) n + 1, 0)]\n  d[g > 1, .N]\n}\ng <- 3\n"
    new = old.replace("f <-", "add_n <-").replace("g <-", "smallest <-")
    sure, maybe = look(tmp_path, {R_LIB: old}, {R_LIB: new})
    assert sure == [] and maybe == ["rates.R:3 (g: the new code no longer defines it)"]


@R
def test_calls_in_r_code_and_the_functions_new_arguments(tmp_path):
    lib = "f <- function(d, low = 1, ...) d\n"
    use = ("f(d, low = 3)\nsapply(d, f, low = 3)\nd |> f(low = 3)\nf(d, 3)\ndo.call(f, list(d, low = 3))\n"
           "g(d, low = 3)\n")
    sure, maybe = look(tmp_path, {R_LIB: lib, R_USE: use}, {R_LIB: lib.replace("low", "lowest"), R_USE: use})
    why = "f() no longer has the argument low"
    assert sure == [f"use.R:{n} ({why})" for n in (1, 2, 3)] and maybe == [f"use.R:5 ({why})"]
    sure, _ = look(tmp_path, {R_LIB: lib, R_USE: use}, {R_LIB: "f <- function(low = 1, d, ...) d\n", R_USE: use})
    assert [line.split(" ")[0] for line in sure] == ["use.R:1", "use.R:3", "use.R:4"]


@R
def test_a_function_and_a_value_of_the_same_name_in_r(tmp_path):
    lib = "rates <- function(d) d\n"
    use = "d <- 1\nif (d > 9) {\n  rates <- rates(d)\n}\ntab <- table(d)\nprint(tab)\nif (d > 9) print(table(d))\n"
    sure, maybe = look(tmp_path, {R_LIB: lib, R_USE: use},
                       {R_LIB: lib.replace("rates", "group_rates"),
                        R_USE: use.replace("tab <-", "table <-").replace("print(tab)", "print(table)")})
    assert sure == [f"use.R:3 (rates: rates in {R_LIB} in the old code, no function in the new)"] and maybe == []
    inner = "f <- function(d, get_rate) {\n  if (d > 9) {\n    return(get_rate(d))\n  }\n  d\n}\n"
    sure, _ = look(tmp_path, {R_USE: inner}, {R_USE: inner.replace("(d, get_rate)", "(d, get_one)")})
    assert sure == ["use.R:3 (get_rate: the new code no longer defines it)"]


@R
@pytest.mark.parametrize("old, new, name", [
    ("d |> head(2) -> top\nif (d > 9) print(top)\n", ("-> top", "-> first"), "top"),
    ("a <- b <- 0\nif (a > 9) print(b)\n", ("a <- b", "a <- n"), "b"),
    ("while ((n <- step(1)) > 0) 1\nif (d > 9) print(n)\n", ("(n <-", "(k <-"), "n")])
def test_each_way_to_give_a_value_in_r(tmp_path, old, new, name):
    sure, _ = look(tmp_path, {R_USE: old}, {R_USE: old.replace(*new)})
    assert sure == [f"use.R:2 ({name}: the new code no longer defines it)"]
    assert set(defs.r_tops(old)[0]) >= {name} or old.startswith("while")


@R
def test_a_value_that_another_r_file_uses(tmp_path):
    lib = "floor_n <- 5\nopts <- list(cut = 5, low = 1)\nopts$high <- 3\n"
    use = "print(1)\nif (d > 9) {\n  cat(floor_n)\n  cat(opts$cut)\n  cat(opts[[\"high\"]])\n  cat(opts$low)\n}\n"
    new = {R_LIB: lib.replace("5", "6").replace("3", "4"), R_USE: use}
    ran = ("floor_n", "opts", "print")
    sure, maybe = look(tmp_path, {R_LIB: lib, R_USE: use}, new, ran=ran)
    assert sure == [f"use.R:3 (floor_n: {GIVEN})"]
    assert maybe == [f"use.R:4 (opts[cut]: {GIVEN})", f"use.R:5 (opts[high]: {GIVEN})"]
    assert look(tmp_path, {R_LIB: lib, R_USE: use}, new, ran=(*ran, "cat")) == ([], [])


@R
def test_an_r_file_reached_through_another_one(tmp_path):
    lib = "shown <- function(d) d\n"
    old = {"code/table.R": 'source("setup.R")\nsource("step.R")\n', "code/setup.R": 'source("helpers.R")\n',
           "code/helpers.R": lib, "code/step.R": "shown(9)\n"}
    sure, _ = look(tmp_path, old, old | {"code/helpers.R": lib.replace("shown", "label")})
    assert sure == ["step.R:1 (shown: the new code no longer defines it)"]


@R
def test_a_word_that_may_be_a_column_in_r(tmp_path):
    old = ("library(data.table)\nrate <- 5\nprint(rate)\ndplyr::mutate(d, share = rate / 2)\n"
           "dt[, .(share = mean(rate)), by = g]\ndt[rate > 2]\n")
    new = old.replace("rate <- 5", "cutoff <- 5").replace("print(rate)", "print(cutoff)")
    sure, maybe = look(tmp_path, {R_USE: old}, {R_USE: new})
    assert sure == [] and [x.split(" ")[0] for x in maybe] == ["use.R:4", "use.R:5", "use.R:6"]


@R
def test_arguments_that_r_code_adds(tmp_path):
    lib = "smallest <- 5\nf <- function(d, n) {\n  if (d > 9) {\n    print(smallest)\n  }\n  d\n}\n"
    use = "d %>% f(., 3)\nd |> f(3)\nd |> f(n = _, 3)\n"
    new = lib.replace("(d, n)", "(d, n, smallest = 5)")
    assert look(tmp_path, {R_LIB: lib, R_USE: use}, {R_LIB: new, R_USE: use}) == ([], [])
    dots = "f <- function(d, ...) d\n"
    sure, _ = look(tmp_path, {R_LIB: dots, R_USE: "f(1, 2)\nf(1)\n"},
                   {R_LIB: dots.replace("...", "n = 1, ..."), R_USE: "f(1, 2)\nf(1)\n"})
    assert sure == ["use.R:1 (f() has its arguments in another order)"]


@R
def test_the_projects_own_package_is_not_another_package(tmp_path):
    old = {"code/lib/rates.R": "rates <- function(d) d\n", R_USE: "mine::rates(1)\nstats::rates(1)\n"}
    new = old | {"code/lib/rates.R": "make_rates <- function(d) d\n"}
    sure, _ = look(tmp_path, old, new, package="mine")
    assert sure == ["use.R:1 (mine::rates: the new code no longer defines it)"]


# -- parameters and files ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("line, how", [
    ("param('cutoff')", "sure"), ("x = param_path('cutoff')", "sure"), ("P['cutoff']", "sure"),
    ("P.get('cutoff', 1)", "sure"), ("load_params()['cutoff']", "sure"), ("self.params.cutoff", "sure"),
    ("d['cutoff']", "maybe"), ("d.cutoff", "maybe"),
    ("print('no cutoff here')", ""), ("cutoff = 1", ""), ("P['cutoff_low']", ""), ("P['low_cutoff']", "")])
def test_what_reads_a_parameter(line, how):
    files = {USE: "P = read_params()\nd = read(param('cutoff_file'))\n"}
    assert names.Parameters(files).reads(USE, line, "cutoff") == how


@pytest.mark.parametrize("line, how", [
    ('param ( "cutoff" )', "sure"), ("P $ cutoff", "sure"), ('P [[ "cutoff" ] ]', "sure"), ("d $ cutoff", "maybe"),
    ('d [ , "cutoff" ]', "maybe"), ("d $ cutoff_low", ""), ("my.cutoff", "")])
def test_what_reads_a_parameter_in_r(line, how):
    assert names.Parameters({R_USE: "P <- read_params()\n"}).reads(R_USE, line, "cutoff") == how


@pytest.mark.parametrize("code, how", [
    ('source("code/lib/rates.R")', "sure"), ('source("../code/lib/rates.R")', "sure"),
    ("Rscript $CODE/lib/rates.R", "sure"), ('source("lib/rates.R")', "sure"),
    ('file.path(lib, "rates.R")', "maybe"), ('source("code/lib/core/rates.R")', ""),
    ('source("old_rates.R")', ""), ('source("other/rates.R")', "")])
def test_code_that_names_a_file_that_is_gone(code, how):
    assert names.names_file(code, "code/lib/rates.R", {"code/lib/core/rates.R", "code/table.R"}) == how
