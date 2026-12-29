"""Tables as plain data (plain tables spec, section 3): plain_tables.py directly, plain_tables.R through Rscript on the
same cases, compared byte for byte, and the tables they write compiled and passing the paper's table check.

A case is written once, as the calls a library function would make: Python runs them, and r_text() writes the same calls
as R code for tests/r/plain_tables_cases.R."""
import importlib.util
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from functools import partial

import pytest

import kit_params
import lint_tables
import near_copy
import scaffold
import tables_add
from build_fixture import minimal_project, write
from kitlib import PLUGIN_ROOT

KIT = PLUGIN_ROOT.parents[1]
FILES = PLUGIN_ROOT / "templates" / "tables"
HARNESS = KIT / "tests" / "r" / "plain_tables_cases.R"
DEFAULT = PLUGIN_ROOT / "defaults" / "table-style.yml"
R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")

sys.path.insert(0, str(FILES))
import plain_tables as pt  # noqa: E402
import tex_tables as tt  # noqa: E402

STARS = {"table_star_thresholds": "[0.1, 0.05, 0.01]", "table_star_markers": "['*', '**', '***']"}
FOLDER = {"table_numbers_folder": "'out/numbers'"}
STYLES = {
    "stars": {**STARS, **FOLDER},
    "dagger": {**FOLDER, "table_star_thresholds": "[0.1, 0.05, 0.01]", "table_star_markers": "['\\dagger', '*', '**']",
               "table_p_leading_zero": "false", "table_se_brackets": "['[', ']']", "table_missing": "''",
               "table_notes_lead": "''", "table_notes_size": "''", "table_below_size": "'scriptsize'",
               "table_row_gap": "'2pt'", "table_size": "'small'", "table_interval_units": "true"},
    "none": {**FOLDER, "table_star_thresholds": "[]", "table_star_markers": "[]", "table_decimals": "2",
             "table_thousands": "'{,}'"},
}


# --- the cases, as calls both languages make --------------------------------------------------------------------------
@dataclass
class Call:
    """One call of a function of the second file."""
    name: str
    args: tuple
    named: dict


def calls(name):
    return lambda *args, **named: Call(name, args, named)


form, column, group, row, panel, table = map(calls, (
    "layout_form", "layout_column", "layout_group", "layout_row", "layout_panel", "plain_table"))


@dataclass
class Frame:
    """One data frame: a list of dicts in Python, a data.frame in R with NA where a dict has no such key."""
    rows: list
    names: list = field(default_factory=list)

    def __post_init__(self):
        self.names = list(dict.fromkeys(name for r in self.rows for name in r))


@dataclass
class Frames:
    """A list of data frames."""
    frames: list


@dataclass
class Own:
    """A value each language writes its own way."""
    python: object
    r: str


def cell(row, column, value=None, **others):
    return {"row": row, "column": column, "value": value, **others}


def built(x, mod=pt):
    """The case's calls made in Python."""
    if isinstance(x, Call):
        return getattr(mod, x.name)(*(built(a, mod) for a in x.args), **{k: built(v, mod) for k, v in x.named.items()})
    if isinstance(x, Frame):
        return [{k: built(v, mod) for k, v in r.items()} for r in x.rows]
    if isinstance(x, Frames):
        return [built(f, mod) for f in x.frames]
    if isinstance(x, Own):
        return x.python
    if isinstance(x, list):
        return [built(a, mod) for a in x]
    if isinstance(x, dict):
        return {k: built(v, mod) for k, v in x.items()}
    return x


def r_text(x):
    """The case's calls as R code."""
    if isinstance(x, Call):
        return f"{x.name}({', '.join([r_text(a) for a in x.args] + [f'{k} = {r_text(v)}' for k, v in x.named.items()])})"
    if isinstance(x, Frame):
        columns = [f"`{n}` = {r_vector([r.get(n) for r in x.rows])}" for n in x.names]
        return f"data.frame({', '.join(columns)}, stringsAsFactors = FALSE, check.names = FALSE)"
    if isinstance(x, Frames):
        return f"list({', '.join(map(r_text, x.frames))})"
    if isinstance(x, Own):
        return x.r
    if isinstance(x, dict):
        return f"list({', '.join(f'`{k}` = {r_text(v)}' for k, v in x.items())})"
    if isinstance(x, list):
        return r_vector(x) if x and all(isinstance(a, str) for a in x) else f"list({', '.join(map(r_text, x))})"
    if x is None or isinstance(x, bool):
        return {None: "NULL", True: "TRUE", False: "FALSE"}[x]
    if isinstance(x, float) and x != x:
        return "NaN"
    return json.dumps(x, ensure_ascii=False) if isinstance(x, str) else repr(x)


def r_vector(values):
    return f"c({', '.join('NA' if v is None else r_text(v) for v in values)})"


TWO = [column("early", "Early"), column("late", "Late")]
FULL = {"std_error": 0.4, "p_value": 0.004}


def simple(cells, **named):
    """A table of one row over two columns."""
    return table(Frame(cells), **{"columns": TWO, "rows": [row("a", "Alpha")], **named})


def numbers(rows, columns, **others):
    """A cell for each row and column, each with another value."""
    return [cell(r, c, 1.5 + i + 10 * j, **others) for i, r in enumerate(rows) for j, c in enumerate(columns)]


def letters(names):
    return [column(k, k.upper()) for k in names]


GROUPED = [group("Pair", letters("xy"), key="xy"), *letters("z")]
UNITS = table(
    Frame([cell(r, c, v if c != "ci" else None, interval_low=low, interval_high=high) for r, v, low, high in
           (("share", 20.4, 18.7, 22), ("pay", 2, -1.5, 1234.5), ("near", 0.5, -0.0004, 0.04), ("tenth", 0, -0.0004, 0),
            ("count", 7, 6, 8)) for c in ("below", "beside", "ci")]),
    columns=[column("below", "Below", form=form(below="interval")), column("beside", "Beside", form=form(beside="interval")),
             column("ci", "CI", form=form(show="interval"))],
    rows=[row("share", "Share", form=form(suffix="%")), row("pay", "Pay", form=form(prefix="$", suffix="k")),
          row("near", "Near", form=form(prefix="$")), row("tenth", "Tenth", form=form(suffix="/10")), row("count", "Count")],
    form=form(decimals=1))


CASES = {
    "simple": simple([cell("a", "early", 1.5), cell("a", "late", -0.25)]),
    # panels: shared headings, their own, a title over titled blocks, a title in bold or as written
    "panels_shared": table(
        Frame([cell("a", c, v, panel=p) for p, v in (("men", 1), ("women", 2)) for c in ("early", "late")]),
        columns=TWO, stub="Outcome",
        panels=[panel("men", "Panel A. Men", [row("a", "Alpha")]), panel("women", "Panel B. Women", [row("a", "Alpha")])]),
    "panels_own": table(
        Frames([
            Frame([cell("a", c, 12.3, panel="shares") for c in "wxyz"]),
            Frame([cell("b", c, 0.5, panel="loadings", std_error=0.1) for c in "uvw"]),
            Frame([cell("a", c, 3, panel="other") for c in "klmn"])]),
        stub="Item", form=form(decimals=1),
        panels=[
            panel("shares", "Shares", [row("a", "Alpha")], form=form(suffix="%"),
                  columns=[group("First", letters("wx")), group("Second", letters("yz"))]),
            panel("loadings", "Loadings", [row("b", "Beta")], columns=letters("uvw"), stub=["Block of", "items"],
                  form=form(below="se")),
            panel("other", "Others", [row("a", "Alpha", form=form(decimals=0))], columns=letters("klmn"), stub="",
                  font="bold", above="space")]),
    "panels_nested": table(
        Frame([cell("a", "early", 1, panel="one"), cell("a", "late", 2, panel="one"), cell("a", "early", 3, panel="two"),
               cell("a", "late", 4, panel="two"), cell("a", "x", 5, panel="three")]),
        columns=TWO,
        panels=[panel("top", "Adults", []), panel("one", "Men", [row("a", "Alpha")], font="none"),
                panel("two", "Women", [row("a", "Alpha")], above="line"), panel("gap", "Children", [], above="space"),
                panel("three", None, [row("a", "Alpha")], columns=letters("x"))]),
    # headings on two levels and of several lines; a group that only has a key; one column in a group
    "headings": table(
        Frame(numbers(["a"], "vwxyz")), stub=["Sample", "(people)"], rows=[row("a", "Alpha")],
        columns=[group(["Both", "periods"], [group("Early", letters("vw")), group("Late", [column("x", ["Third", "[95\\% CI]"])])]),
                 group(None, letters("y"), key="only"), column("z", ["*Last", "one", "of all"], align="r")]),
    # a group without a label takes no line, so the group around it is as low as the one beside it
    "headings_low": table(
        Frame(numbers(["a"], "wxyz")), rows=[row("a", "Alpha")],
        columns=[group("Left", [group("", letters("wx"), key="wx")]), group("Right", letters("yz"))]),
    # the form of the table, the panel, the column, the row, and the row's form for that column, each over the last
    "forms": table(
        Frame([cell(r, c, 1 / 3, panel=q) for q in "pq" for r in "ab" for c in "xy"]
              + [cell("c", c, 1 / 3, panel="q") for c in "xy"] + [cell("d", "xy", 1 / 3, panel="q"), cell("e", "xy", 1 / 3, panel="q")]),
        columns=[group("Pair", [column("x", "X"), column("y", "Y", form=form(decimals=2))], key="xy")], form=form(decimals=0),
        panels=[panel("p", "P", [row("a", "A"), row("b", "B", form=form(decimals=3))]),
                panel("q", "Q", [row("a", "A"), row("b", "B", form=form(decimals=3)),
                                 row("c", "C", form=form(decimals=3), forms={"y": form(decimals=4)}), row("d", "D"),
                                 row("e", "E", forms={"xy": form(decimals=5)})],
                      form=form(decimals=1))]),
    "column_types": table(
        Frame([cell("a", c, 1, panel="p") for c in "xy"] + [cell("a", c, 1, panel="q") for c in "uvw"]),
        columns=[column("x", "X", align="l"), column("y", "Y", width="2cm")],
        panels=[panel("p", "P", [row("a", "A")]),
                panel("q", "Q", [row("a", "A")], columns=[column("u", "U"), column("v", ["V", "v"]), column("w", "W", align="r")])]),
    "no_headings": table(Frame(numbers(["a", "b"], "xy")), columns=[column("x", ""), column("y", None)],
                         rows=[row("a", "Alpha"), row("b", None)]),
    # what is beside and below a number, and columns of their own
    "se_below": simple([cell("a", "early", 1.234, **FULL), cell("a", "late", -2.5, std_error=1.04, p_value=0.0996)],
                       form=form(stars=True, below="se", decimals=2)),
    "beside": simple(
        [cell("a", "early", -1.5, **FULL), cell("a", "late", 1.5, **FULL)],
        columns=[column("early", "Early", form=form(beside="se", stars=True)),
                 column("late", "Late", form=form(beside="p", below="se"))]),
    "interval_below": simple([cell("a", c, 4.5, interval_low=-0.0004, interval_high=9) for c in ("early", "late")],
                             form=form(below="interval", prefix="$", suffix="k"),
                             rows=[row("a", "Alpha", forms={"late": form(below="none", beside="interval")})]),
    # an interval with decimals other than the style's; a column of p-values under a table form with SEs and decimals
    "interval_decimals": simple([cell("a", c, 4.5, interval_low=0.25, interval_high=9) for c in ("early", "late")],
                                columns=[column("early", "Early", form=form(below="interval", decimals=1)),
                                         column("late", "Late", form=form(beside="interval", decimals=2))]),
    "p_beside_se": simple([cell("a", "early", 1.25, std_error=0.5), {"row": "a", "column": "late", "p_value": 0.25}],
                          columns=[column("early", "Early"), column("late", "$p$", form=form(show="p"))],
                          form=form(below="se", decimals=1)),
    # values at the ends of what is accepted: no SE at all, a p-value of 1 and of 0, an interval of one point, zeros
    "edges": table(
        Frame([cell("a", "x", 0, std_error=0, p_value=1), cell("a", "y", 1, std_error=0.5, p_value=0),
               {"row": "a", "column": "ci", "interval_low": 2, "interval_high": 2},
               cell("b", "x", 0, std_error=0, p_value=0), cell("b", "y", 0, std_error=0, p_value=0.5),
               {"row": "b", "column": "ci", "interval_low": 0, "interval_high": 0}]),
        columns=[*letters("xy"), column("ci", "CI", form=form(show="interval"))],
        rows=[row("a", "Alpha"), row("b", "Beta")], form=form(below="se", stars=True, decimals=1)),
    # the unit on an interval's bounds: below, beside and in a column of its own; a negative bound, and one near zero
    "interval_units": UNITS, "interval_no_units": UNITS,
    "own_columns": table(
        Frame([cell("a", "b", 0.5), {"row": "a", "column": "se", "std_error": 0.2}, {"row": "a", "column": "p", "p_value": 0.03},
               {"row": "a", "column": "ci", "interval_low": 0.1, "interval_high": 0.9}]),
        columns=[column("b", "Estimate"), column("se", "SE", form=form(show="se")),
                 column("ci", "95\\% CI", form=form(show="interval")), column("p", "$p$", form=form(show="p"))],
        rows=[row("a", "Alpha")], form=form(suffix="%", beside="none")),
    "signs_and_units": table(
        Frame([cell("plus", "early", 2.5), cell("plus", "late", -2.5), cell("money", "early", 1234.5, std_error=20),
               cell("money", "late", -9.4, std_error=1), cell("share", "early", 0), cell("share", "late", 100)]),
        columns=TWO, form=form(decimals=1),
        rows=[row("plus", "Change", form=form(plus=True)), row("money", "Pay", form=form(prefix="$", suffix="k", below="se")),
              row("share", "Share", form=form(suffix="%", decimals=0))]),
    # two numbers in one cell
    "parts": table(
        Frame([cell(r, "early", v, part=p, p_value=q) for r in ("a", "b", "c") for p, v, q in
               (("after", 2.5, 0.2), ("before", -1.5, 0.03))] + [cell(r, "late", 7) for r in ("a", "b", "c")]),
        columns=[column("early", "Early", form=form(parts=["before", "after"], join="arrow", stars=True)),
                 column("late", "Late")],
        rows=[row("a", "Alpha"), row("b", "Beta", forms={"early": form(join="comma")}),
              row("c", "Gamma", forms={"early": form(join="slash", decimals=1)})]),
    "parts_none": table(
        Frame([cell("a", "early", 1, part="x"), cell("a", "early", None, part="y"), cell("b", "early", 3)]),
        columns=TWO[:1], form=form(parts=["x", "y"], join="comma"), rows=[row("a", "Alpha"), row("b", "B", form=form(parts="none"))]),
    # one cell across a group, and across every column
    "spanning": table(
        Frame(numbers(["a"], "xyz", **FULL) + [cell("n", "all", 12345), {"row": "note", "column": "all", "text": "50% & up"},
                                               cell("half", "xy", 1.25, **FULL), cell("half", "z", 2, **FULL)]),
        columns=[group(None, [group("Pair", letters("xy"), key="xy"), *letters("z")], key="all")],
        rows=[row("a", "Alpha"), row("half", "Half", forms={"xy": form(decimals=2)}),
              row("n", "People", above="line", form=form(decimals=0, stars=False, below="none")), row("note", "Who")],
        form=form(stars=True, below="se", decimals=1)),
    # nothing below the spanning cell and SEs after it; a spanning cell doesn't take the form of its first column
    "spanning_no_se": table(
        Frame([cell("a", "xy", 1.25), cell("a", "z", 2, std_error=0.5)]), columns=GROUPED, form=form(below="se", decimals=1),
        rows=[row("a", "Alpha", forms={"xy": form(below="none")})]),
    "spanning_own_form": table(
        Frame([cell("a", "xy", 1.25), cell("b", "x", 1.25), cell("b", "y", 1.25)]), form=form(decimals=2),
        columns=[group("Pair", [column("x", "X", form=form(decimals=0, suffix="%")), column("y", "Y")], key="xy")],
        rows=[row("a", "Alpha"), row("b", "Beta")]),
    # empty places, and places that aren't available
    "blanks": table(
        Frame([cell("a", "x", 1), cell("a", "y", None), cell("b", "z", 3), {"row": "c", "column": "x", "text": ""},
               {"row": "c", "column": "y", "tex": "n/a$^{a}$"}, cell("c", "z", float("nan"))]),
        columns=[group("Pair", letters("xy"), key="xy"), *letters("z")], form=form(below="se"),
        rows=[row("a", "Alpha", blank="z", form=form(below="none")), row("b", "Beta", blank=["xy"], form=form(below="none")),
              row("c", "Gamma")]),
    # rows in italics and bold, indented, with a line or a space above, labels of two and three lines
    "row_looks": table(
        Frame(numbers(["a", "b", "c", "d", "e"], ["early", "late"], **FULL)), columns=TWO,
        form=form(below="se", stars=True, decimals=1),
        rows=[row("a", ["Alpha", "(states = 28)"], font="italic"), row("b", "Beta", font="bold", indent=True, above="space"),
              row("c", ["Gamma", "", "third line"], above="line", indent=True),
              row("d", ["[Delta]", "* second", "[third]"]),
              row("e", "* Epsilon", form=form(stars=False, below="p", beside="se"))]),
    "label_lines": simple([cell("a", "early", 1), cell("a", "late", 2), cell("b", "early", 3), cell("b", "late", 4)],
                          rows=[row("a", ["Alpha", "(first)"]), row("b", ["Beta", "", "third"])]),
    # lines given as a list of texts, which R has beside its vectors; no line at all
    "lists_of_lines": table(
        Frame([cell(r, "x", 1) for r in "ab"]), stub=Own(["Town", "(county)"], 'list("Town", "(county)")'), form=form(decimals=2.0),
        columns=[column("x", Own(["People", "(n = 5)"], 'list("People", "(n = 5)")'))],
        rows=[row("a", Own(["Elm", "(north)"], 'list("Elm", "(north)")')), row("b", Own([], "list()"))]),
    # columns of text at the left and with a width, and words that need LaTeX or escaping
    "words": table(
        Frame([{"row": "a", "column": "who", "text": "Men & boys, \"all\""}, {"row": "a", "column": "why", "tex": "See\\footnotemark{}"},
               {"row": "a", "column": "n", "value": 5}, {"row": "café", "column": "who", "text": "≥ 5 years_"},
               {"row": "café", "column": "why", "text": "long words"}, {"row": "café", "column": "n", "value": 6}]),
        columns=[column("who", "Who", align="l"), column("why", ["What", "for"], width="3cm"), column("n", "$N$", align="r")],
        rows=[row("a", "Alpha"), row("café", "Café", font="bold")], stub_width="2.5cm", form=form(decimals=0)),
    "numbers": table(
        Frame([cell("a", c, v) for c, v in zip("uvwxyz", (1 / 3, 123456789012345678, 1e-7, -0.0, 2.675, 1e22))]),
        columns=letters("uvwxyz"), rows=[row("a", "Alpha")], form=form(decimals=2)),
    "blank_rows": table(Own([], "list()"), columns=TWO, rows=[row("a", None, font="bold", indent=True, blank=["early", "late"]),
                                                              row("b", ["Beta", "two"], font="italic", blank=["early", "late"])]),
    "override": simple([cell("a", c, 1234.5, **FULL) for c in ("early", "late")], form=form(below="se", stars=True)),
}
OVERRIDES = {"override": {"size": "scriptsize", "row_gap": "3pt", "below_size": "tiny", "decimals": 1},
             "interval_units": {"interval_units": True}}

PAIR = [cell("a", "early", 1), cell("a", "late", 2)]
PANELS = [panel("men", "Men", [row("a", "Alpha")]), panel("women", "Women", [row("a", "Alpha")])]


def one(**values):
    """A table of one cell, with these values and form."""
    how = values.pop("how", None)
    return table(Frame([{"row": "a", "column": "early", **values}]), columns=TWO[:1], rows=[row("a", "Alpha")], form=how)


HAS = "an unescaped %, # or &, a line break, \\\\ or table LaTeX"
ESCAPE = "; escape plain text with tex_text() or table_label(), and give several lines as a list"
LACKS = "which its form prints or uses (a row or column without says so in its form)"
GIVE_PART = 'give the part, or parts="none" in the row\'s form'
KEYED_FORMS = "layout_row: forms has to be made by layout_form(), each named by a column's or a group's key"
NO_CELL = "forms has a key at which the row has no cell of its own"
AT = 'row "a", column "early"'
# Each refused case, and the message both languages give.
REFUSED = {
    # a cell the layout lacks
    "panel_unknown": (table(Frame([cell("a", "early", 1, panel="boys")]), columns=TWO, panels=PANELS),
                      f'plain_table: a cell\'s panel is not in the layout: panel "boys", {AT}'),
    "panel_not_given": (table(Frame(PAIR), columns=TWO, panels=PANELS),
                        f'plain_table: a cell\'s panel is not in the layout: {AT}; row "a", column "late"'),
    "panel_not_wanted": (simple([{**c, "panel": "men"} for c in PAIR]),
                         f'plain_table: a cell\'s panel is not in the layout: panel "men", {AT}; panel "men", row "a", column "late"'),
    "row_unknown": (simple([*PAIR, cell("b", "late", 1)]),
                    'plain_table: a cell\'s row is not in the layout: row "b", column "late"'),
    "column_unknown": (simple([*PAIR, cell("a", "never", 1)]),
                       'plain_table: a cell\'s column is not in the layout: row "a", column "never"'),
    "group_without_key": (table(Frame([cell("a", "Pair", 1)]), columns=[group("Pair", letters("xy"))], rows=[row("a", "A")]),
                          'plain_table: a cell\'s column is not in the layout: row "a", column "Pair"'),
    "part_unknown": (one(value=1, part="before"),
                     f'plain_table: a cell\'s part is not in its form: {AT}, part "before"'),
    "part_not_given": (one(value=1, how=form(parts=["before", "after"], join="slash")),
                       f'plain_table: a cell\'s part is not in its form ({GIVE_PART}): {AT}'),
    "part_not_given_for_words": (
        table(Frame([cell("a", "early", 1, part="x"), cell("a", "early", 2, part="y"), {"row": "b", "column": "early", "text": "none"}]),
              columns=[column("early", "Early", form=form(parts=["x", "y"], join="comma"))], rows=[row("a", "Alpha"), row("b", "Beta")]),
        f'plain_table: a cell\'s part is not in its form ({GIVE_PART}): row "b", column "early"'),
    # a place without a cell, and a cell at a blank
    "place_empty": (simple(PAIR[:1], rows=[row("a", "Alpha"), row("b", "Beta")]),
                    'plain_table: a place in the layout with no cell: row "a", column "late"; row "b", column "early"; '
                    'row "b", column "late"'),
    "no_cells": (table(Own([], "list()"), columns=TWO[:1], rows=[row("a", "Alpha")]),
                 f"plain_table: a place in the layout with no cell: {AT}"),
    "places_many": (table(Frame([cell("a", "c1", 1)]), columns=[column(f"c{k}", "C") for k in range(1, 15)],
                          rows=[row("a", "Alpha")]),
                    "plain_table: a place in the layout with no cell: "
                    + "; ".join(f'row "a", column "c{k}"' for k in range(2, 12)) + "; and 3 more"),
    "part_empty": (one(value=1, part="before", how=form(parts=["before", "after"], join="slash")),
                   f'plain_table: a place in the layout with no cell: {AT}, part "after"'),
    "blank_filled": (simple(PAIR, rows=[row("a", "Alpha", blank="late")]),
                     'plain_table: a cell at a place its row leaves blank: row "a", column "late"'),
    "blank_group_filled": (table(Frame(numbers(["a"], "xz")), columns=GROUPED, rows=[row("a", "Alpha", blank=["xy"])]),
                           'plain_table: a cell at a place its row leaves blank: row "a", column "x"'),
    # two cells for one place
    "place_twice": (simple([*PAIR, cell("a", "late", 3)]),
                    'plain_table: two cells for one place: row "a", column "late"'),
    "places_twice": (simple([cell("a", "late", 1), cell("a", "early", 1), cell("a", "early", 2), cell("a", "late", 2)]),
                     f'plain_table: two cells for one place: row "a", column "late"; {AT}'),       # as the cells come
    "span_over_a_cell": (table(Frame(numbers(["a"], ["xy", "y", "z"])), columns=GROUPED, rows=[row("a", "Alpha")]),
                         'plain_table: a spanning cell over a place that has another cell: row "a", column "y"'),
    # values a number column can't have
    "number_text": (simple([cell("a", "early", "1"), cell("a", "late", "2")]),
                    f'plain_table: value: text, not a number: {AT}; row "a", column "late"'),
    "number_empty_text": (one(value=1, std_error=""), f"plain_table: std_error: text, not a number: {AT}"),
    "number_true": (one(value=True), f"plain_table: value: true or false, not a number: {AT}"),
    "number_infinite": (one(value=Own(float("-inf"), "-Inf")), f"plain_table: value: an infinite value: {AT}"),
    "text_a_number": (one(text=5), f"plain_table: text: not text: {AT}"),
    "key_a_number": (simple([cell(1, "early", 1), cell(2, "late", 1)]), "plain_table: row: not text: cell 1; cell 2"),
    "key_missing": (simple([*PAIR, cell("a", None, 1)]), "plain_table: column: a missing key: cell 3"),
    "column_absent": (table(Frame([{"row": "a", "value": 1}]), columns=TWO, rows=[row("a", "A")]),
                      "plain_table: column: a missing key: cell 1"),
    "column_misspelled": (one(value=1, std_err=2, pvalue=3),
                          "plain_table: cells has no column named std_err, pvalue; it has panel, row, column, part, value, "
                          "std_error, p_value, interval_low, interval_high, text, tex"),
    # a number and words
    "number_and_text": (one(value=1, text="one"), f"plain_table: a number and a text in one cell: {AT}"),
    "se_and_tex": (one(std_error=1, tex="one"), f"plain_table: a number and a text in one cell: {AT}"),
    "zero_and_text": (one(value=0, text="none"), f"plain_table: a number and a text in one cell: {AT}"),
    "text_and_tex": (one(text="one", tex="one"), f"plain_table: both text and tex: {AT}"),
    # numbers and the form
    "se_lacking": (one(value=1, how=form(below="se")),
                   f"plain_table: a cell has no std_error, {LACKS}: {AT}"),
    "interval_lacking": (one(value=1, how=form(beside="interval")),
                         f"plain_table: a cell has no interval_low and interval_high, {LACKS}: {AT}"),
    "p_lacking_for_stars": (one(value=1, how=form(stars=True)),
                            f"plain_table: a cell has no p_value, {LACKS}: {AT}"),
    "se_lacking_in_its_column": (one(p_value=0.5, how=form(show="se")),
                                 f"plain_table: a cell has no std_error, {LACKS}: {AT}"),
    "se_unused": (one(value=1, std_error=0.5, p_value=0.5),
                  f"plain_table: a cell's form doesn't print or use its std_error and p_value: {AT}"),
    "value_unused": (one(value=1, std_error=0.5, how=form(show="se")),
                     f"plain_table: a cell's form doesn't print or use its value: {AT}"),
    "stars_unused_beside_show": (one(p_value=0.5, interval_low=1, interval_high=2, how=form(show="interval", stars=True)),
                                 f"plain_table: a cell's form doesn't print or use its p_value: {AT}"),
    "value_withheld": (one(value=None, std_error=0.5, p_value=0.5, how=form(below="se", stars=True)),
                       f"plain_table: a cell with no value has std_error and p_value: {AT}"),
    "interval_one_bound": (one(value=1, interval_low=0), f"plain_table: an interval with one bound: {AT}"),
    "interval_reversed": (one(value=1, interval_low=2, interval_high=1),
                          f"plain_table: an interval with its low bound above its high bound: {AT}"),
    "se_negative": (one(value=1, std_error=-0.1), f"plain_table: a negative std_error: {AT}"),
    "p_too_big": (one(value=1, p_value=1.1), f"plain_table: a p_value outside 0 to 1: {AT}"),
    "p_negative": (one(value=1, p_value=-0.1), f"plain_table: a p_value outside 0 to 1: {AT}"),
    # keys given twice
    "row_twice": (simple(PAIR, rows=[row("a", "Alpha"), row("a", "Beta")]), 'plain_table: a row\'s key given twice: row "a"'),
    "panel_twice": (table(Frame(PAIR), columns=TWO, panels=PANELS[:1] * 2), 'plain_table: a panel\'s key given twice: panel "men"'),
    "column_and_group_twice": (table(Frame(PAIR), columns=[group("X", letters("xy"), key="y")], rows=[row("a", "A")]),
                               'plain_table: a key given twice in one set of headings: column "y"'),
    "part_twice": (one(value=1, how=form(parts=["x", "x"])), 'layout_form: parts has the key "x" twice'),
    "blank_twice": (simple(PAIR, rows=[row("a", "Alpha", blank=["x", "x"])]), 'layout_row: blank has the key "x" twice'),
    "forms_unknown_key": (simple(PAIR, rows=[row("a", "Alpha", forms={"soon": form(decimals=1)}, blank="never")]),
                          'plain_table: forms or blank has a key that no column or group of the row\'s headings has: '
                          'row "a", column "soon"; row "a", column "never"'),
    # a form at a key where the row has no cell: a group over separate cells, under a spanning cell, at a blank
    "forms_group_of_single_cells": (
        table(Frame(numbers(["a", "b"], "xyz")), columns=GROUPED,
              rows=[row(k, "Alpha", forms={"xy": form(decimals=1), "z": form(decimals=1)}) for k in "ab"]),
        "plain_table: forms has a group's key, but no cell of the row spans the group (name the group's columns instead): "
        'row "a", column "xy"; row "b", column "xy"'),
    "forms_under_a_span": (table(Frame(numbers(["a"], ["xy", "z"])), columns=GROUPED,
                                 rows=[row("a", "Alpha", forms={"y": form(decimals=1), "xy": form(decimals=1)})]),
                           f'plain_table: {NO_CELL}: row "a", column "y"'),
    # a group of one column: the row's cell is at the group's key, the form at the column's
    "forms_under_a_group_of_one": (
        table(Frame([cell("a", "one", 1)]), columns=[group("One", letters("x"), key="one")],
              rows=[row("a", "Alpha", forms={"x": form(decimals=1)})]),
        'plain_table: forms has a key at which the row has no cell of its own: row "a", column "x"'),
    "forms_at_a_blank": (simple(PAIR[:1], rows=[row("a", "Alpha", forms={"late": form(decimals=1)}, blank="late")]),
                         f'plain_table: {NO_CELL}: row "a", column "late"'),
    "forms_group_at_a_blank": (
        table(Frame([cell("a", "z", 1, panel="men")]), columns=GROUPED,
              panels=[panel("men", "Men", [row("a", "Alpha", forms={"xy": form(decimals=1)}, blank="xy")])]),
        f'plain_table: {NO_CELL}: panel "men", row "a", column "xy"'),
    # what words can have
    **{f"tex_{name}": (one(tex=text), f"plain_table: tex has {HAS}: {AT}") for name, text in {
        "percent": "5%", "hash": "#1", "ampersand": "a & b", "line_end": "a\\\\", "rule": "\\midrule", "span": "\\multicolumn{2}{c}{a}",
        "tabular": "\\begin {tabular}{c}a\\end{tabular}", "line_break": "a\nb"}.items()},
    "text_line_break": (one(text="a\nb"), f"plain_table: a line break in text: {AT}"),
    # labels, titles and stubs
    "label_percent": (row("a", "50% up"), f'layout_row: label "50% up" has {HAS}{ESCAPE}'),
    "label_second_line": (column("a", ["Up", "a \\\\ b"]), f'layout_column: label "a \\\\ b" has {HAS}{ESCAPE}'),
    "title_ampersand": (panel("a", "Men & women", []), f'layout_panel: title "Men & women" has {HAS}{ESCAPE}'),
    "title_list": (panel("a", ["Men", "women"], []), "layout_panel: title has to be one piece of LaTeX"),
    "stub_hash": (simple(PAIR, stub="#"), f'plain_table: stub "#" has {HAS}{ESCAPE}'),
    "label_list_of_numbers": (row("a", Own(["Alpha", 5], 'list("Alpha", 5)')), "layout_row: label has to be LaTeX, or a list of lines"),
    "label_list_of_lists": (row("a", Own(["Alpha", ["Beta", "Gamma"]], 'list("Alpha", c("Beta", "Gamma"))')),
                            "layout_row: label has to be LaTeX, or a list of lines"),
    "label_list_percent": (row("a", Own(["Up", "50%"], 'list("Up", "50%")')), f'layout_row: label "50%" has {HAS}{ESCAPE}'),
    "label_number": (row("a", 5), "layout_row: label has to be LaTeX, or a list of lines"),
    # arguments
    "key_number": (row(2016, "Year"), "layout_row: key has to be text"),
    "key_empty": (column("", "Year"), 'layout_column: key has to be text, not ""'),
    "key_none": (panel(None, "Title", []), "layout_panel: key has to be text"),
    "decimals_half": (form(decimals=2.5), "layout_form: decimals has to be a whole number from 0 to 6"),
    "decimals_negative": (form(decimals=-1), "layout_form: decimals has to be a whole number from 0 to 6"),
    "decimals_many": (form(decimals=7), "layout_form: decimals has to be a whole number from 0 to 6"),
    "decimals_true": (form(decimals=True), "layout_form: decimals has to be a whole number from 0 to 6"),
    "decimals_of_p": (form(show="p", decimals=2), "layout_form: a p-value has the decimals of table_p_decimals; leave out decimals"),
    "prefix_number": (form(prefix=5), "layout_form: prefix has to be text"),
    "stars_text": (form(stars="yes"), 'layout_form: stars has to be true or false, not "yes"'),
    "show_unknown": (form(show="ci"), 'layout_form: show has to be one of value, se, interval, p, not "ci"'),
    "below_unknown": (form(below="value"), 'layout_form: below has to be one of se, interval, p, none, not "value"'),
    "join_unknown": (form(join="and"), 'layout_form: join has to be one of arrow, comma, slash, not "and"'),
    "align_unknown": (column("a", "A", align="centre"), 'layout_column: align has to be one of l, c, r, not "centre"'),
    "align_and_width": (column("a", "A", align="l", width="2cm"),
                        "layout_column: a column with a width is aligned at the left; leave out align"),
    "row_font_none": (row("a", "A", font="none"), 'layout_row: font has to be one of italic, bold, not "none"'),
    "row_above_unknown": (row("a", "A", above="rule"), 'layout_row: above has to be one of space, line, not "rule"'),
    "panel_font_unknown": (panel("a", "A", [], font="big"), 'layout_panel: font has to be one of italic, bold, none, not "big"'),
    "form_not_a_form": (row("a", "A", form="bold"), 'layout_row: form has to be made by layout_form(), not "bold"'),
    "forms_not_forms": (row("a", "A", forms={"x": "bold"}),
                        KEYED_FORMS),
    "columns_of_rows": (group("A", [row("a", "A")]), "layout_group: columns has to be a list made by layout_column() and "
                                                     "layout_group(), with one or more in it"),
    "columns_empty": (group("A", []), "layout_group: columns has to be a list made by layout_column() and layout_group(), "
                                      "with one or more in it"),
    "rows_of_columns": (panel("a", "A", TWO), "layout_panel: rows has to be a list made by layout_row()"),
    "stub_without_columns": (panel("a", "A", [], stub="B"),
                             "layout_panel: a stub is part of a panel's own headings; give columns too"),
    "parts_beside": (table(Frame([cell("a", "early", 1, part=k, std_error=1) for k in "xy"]), columns=TWO[:1],
                           rows=[row("a", "Alpha", form=form(parts=["x", "y"], join="comma"))], form=form(below="se")),
                     f"plain_table: a form with parts has a beside or below other than none: {AT}"),
    "parts_no_join": (table(Frame([cell("a", "early", 1, part=k) for k in "xy"]), columns=TWO[:1],
                            rows=[row("a", "Alpha")], form=form(parts=["x", "y"])),
                      f"plain_table: a form with parts has no join: {AT}"),
    "rows_and_panels": (table(Frame(PAIR), columns=TWO, rows=[row("a", "A")], panels=PANELS),
                        "plain_table: give the table's rows or its panels, one of the two"),
    "no_rows": (table(Frame(PAIR), columns=TWO), "plain_table: give the table's rows or its panels, one of the two"),
    "columns_twice": (table(Frame(PAIR), columns=TWO, panels=[panel("men", "Men", [row("a", "A")], columns=TWO)]),
                      "plain_table: give columns to the table or to its first panel, one of the two"),
    "no_columns": (table(Frame(PAIR), rows=[row("a", "A")]),
                   "plain_table: give columns to the table or to its first panel, one of the two"),
    "align_differs": (table(Frame([cell("a", c, 1, panel=q) for q in ("men", "women") for c in ("early", "late")]), columns=TWO,
                            panels=[PANELS[0], panel("women", "Women", [row("a", "Alpha")],
                                                     columns=[column("early", "E", align="c"), column("late", "L", align="l")])]),
                      'plain_table: a column\'s align or width differs from the one the table has there: panel "women", column "late"'),
    "width_differs": (table(Frame([cell("a", c, 1, panel=q) for q in ("men", "women") for c in ("early", "late")]),
                            columns=[column("early", "E", width="2cm"), column("late", "L", width="2cm")],
                            panels=[PANELS[0], panel("women", "Women", [row("a", "Alpha")], columns=[
                                column("early", "E", width="2cm"), column("late", "L", width="3cm")])]),
                      'plain_table: a column\'s align or width differs from the one the table has there: panel "women", column "late"'),
    "cells_not_a_frame": (table("numbers", columns=TWO, rows=[row("a", "A")]),
                          "plain_table: cells has to be a data frame, or a list of them"),
}
# What a Python dict can't have: the same key twice, or no key. R's lists can.
REFUSED_IN_R = {
    "forms_twice": (row("a", "A", forms=Own(None, "list(x = layout_form(decimals = 1), x = layout_form(decimals = 2))")),
                    'layout_row: forms has the key "x" twice'),
    "forms_without_a_key": (row("a", "A", forms=Own(None, "list(x = layout_form(decimals = 1), layout_form())")), KEYED_FORMS),
    "forms_without_keys": (row("a", "A", forms=Own(None, "list(layout_form())")), KEYED_FORMS),
}
# A misspelled argument, or one by position, which Python refuses in its own words; the message R gives.
FULL_NAME = "; give each argument after the first ones by its full name"
REFUSED_CALLS = {
    "argument_unknown": (form(decimal=2), "layout_form: no argument named decimal" + FULL_NAME),
    "argument_shortened": (row("a", "A", ind=True), "layout_row: no argument named ind" + FULL_NAME),
    "argument_by_position": (column("a", "A", form()), "layout_column: an argument without a name" + FULL_NAME),
    "rows_by_position": (table(Frame(PAIR), TWO), "plain_table: an argument without a name" + FULL_NAME),
}


# --- the Python harness, the same steps as tests/r/plain_tables_cases.R -------------------------------------------------
def params_text(overrides):
    """A params.yml with the kit's default table settings, these entries replaced or added."""
    raw = {n: v for n, (v, _) in tables_add.style_entries(DEFAULT.read_text(encoding="utf-8"), "default").items()}
    lines = ["# Parameters for a test (research-kit)", ""]
    for name, value in {**raw, **overrides}.items():
        lines += [f"# {name}", f"{name}: {value}", ""]
    return "\n".join(lines)


def style_project(root, style="stars"):
    """A project whose parameters are the style's; its tables go to out/tables and their numbers to out/numbers."""
    write(root / "analysis" / "params.yml", params_text(STYLES[style]))
    for name in ("params.R", "params.py"):
        shutil.copyfile(PLUGIN_ROOT / "templates" / "params" / name, root / "analysis" / name)
    return root


def params_of(project):
    """The project's own params.py."""
    spec = importlib.util.spec_from_file_location(f"params_{abs(hash(project))}", project / "analysis" / "params.py")
    params = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(params)
    return params


def run_cases(project, cases, mod=pt):
    """Each case written with the project's style; the refused ones' messages, one per line, in out/errors.txt."""
    params, errors = params_of(project), []
    for name, case in cases.items():
        try:
            style = mod.plain_table_style(params.param, params.param_path, **OVERRIDES.get(name, {}))
            mod.write_plain_table(built(case, mod), project / "out" / "tables" / f"{name}.tex", style, made_by="case.R")
        except (TypeError, ValueError, KeyError) as e:
            errors.append(f"{name}\t{e.args[0]}")
    write(project / "out" / "errors.txt", "".join(e + "\n" for e in errors))
    return project / "out"


@pytest.fixture(scope="session")
def written(tmp_path_factory):
    """The folder of every case written by Python in each style."""
    return {s: run_cases(style_project(tmp_path_factory.mktemp(s), s), CASES) for s in STYLES}


def lines(out, name):
    """A written table's lines between its rules."""
    text = (out / "tables" / f"{name}.tex").read_text(encoding="utf-8")
    return text.split("\\toprule\n")[1].split("\n\\bottomrule")[0].split("\n")


# --- the settings -----------------------------------------------------------------------------------------------------
def test_a_library_function_with_its_labels_from_the_parameters(tmp_path):
    """The numbers from the results, the labels and the lists of rows and columns from the parameters."""
    project = style_project(tmp_path)
    with open(project / "analysis" / "params.yml", "a", encoding="utf-8") as settings:
        settings.write("outcomes: ['employed', 'wage']\nperiods: ['first_year', 'later']\nlabel_employed: 'Employed (%)'\n"
                       "label_wage: 'Wage'\nlabel_first_year: 'First year'\nlabel_later: 'Later'\nlabel_n: 'People'\n"
                       "label_after_start: 'After the start'\n")
    param = params_of(project).param
    label = partial(tt.table_label, param=param)
    cells = [{"row": o, "column": p, "value": 2.25, "std_error": 1, "p_value": 0.03} for o in ("wage", "employed")
             for p in ("later", "first_year")]
    cells += [{"row": "n", "column": p, "value": n} for p, n in (("first_year", 1200), ("later", 950))]
    made = pt.plain_table(
        cells,
        columns=[pt.layout_group(label("after_start"), [pt.layout_column(p, label(p)) for p in param("periods")])],
        rows=[pt.layout_row(o, label(o)) for o in param("outcomes")]
        + [pt.layout_row("n", label("n"), above="line", form=pt.layout_form(decimals=0, stars=False, below="none"))],
        form=pt.layout_form(decimals=1, stars=True, below="se"))
    assert [(c["row"], c["column"]) for c in made.cells][:3] == [("employed", "first_year"), ("employed", "later"), ("wage", "first_year")]
    path = pt.write_plain_table(made, project / "out" / "tables" / "effects.tex", pt.plain_table_style(param, params_of(project).param_path))
    assert path == project / "out" / "tables" / "effects.tex"
    assert lines(project / "out", "effects") == [
        " & \\multicolumn{2}{c}{After the start} \\\\", "\\cmidrule(lr){2-3}", " & First year & Later \\\\", "\\midrule",
        "Employed (\\%) & 2.2$^{**}$ & 2.2$^{**}$ \\\\", " & (1.0) & (1.0) \\\\", "Wage & 2.2$^{**}$ & 2.2$^{**}$ \\\\",
        " & (1.0) & (1.0) \\\\", "\\midrule", "People & 1,200 & 950 \\\\"]


def test_the_default_style_has_the_second_files_settings_with_a_comment_each():
    values = {n: v for n, (v, _, _) in kit_params.read_file(DEFAULT)[0].items()}
    assert {n: values[n] for n in tables_add.PLAIN_TABLE_SETTINGS} == {
        "table_numbers_folder": "analysis/table_numbers", "table_below_size": "", "table_row_gap": "", "table_interval_units": False}
    written = tables_add.style_entries(DEFAULT.read_text(encoding="utf-8"), "default")
    assert all(written[n][1] for n in tables_add.PLAIN_TABLE_SETTINGS)
    assert pt.PLAIN_TABLE_SETTINGS == tables_add.PLAIN_TABLE_SETTINGS


# --- what a table's file contains -------------------------------------------------------------------------------------
def test_a_simple_table_is_the_tabular_alone(written):
    assert (written["stars"] / "tables" / "simple.tex").read_text() == (
        "% Generated by case.R; edit the code that writes it, not this file.\n\\begingroup\n\\begin{tabular}{lcc}\n"
        "\\toprule\n & Early & Late \\\\\n\\midrule\nAlpha & 1.500 & $-$0.250 \\\\\n\\bottomrule\n\\end{tabular}\n"
        "\\endgroup\n")
    assert (written["stars"] / "numbers" / "simple.csv").read_bytes() == (
        b"panel,row,column,part,value,std_error,p_value,interval_low,interval_high,text,tex\n"
        b",a,early,,1.5,,,,,,\n,a,late,,-0.25,,,,,,\n")


EXPECTED = {
    "panels_shared": ["Outcome & Early & Late \\\\", "\\midrule", "\\multicolumn{3}{l}{\\textit{Panel A. Men}} \\\\",
                      "Alpha & 1.000 & 1.000 \\\\", "\\addlinespace", "\\multicolumn{3}{l}{\\textit{Panel B. Women}} \\\\",
                      "Alpha & 2.000 & 2.000 \\\\"],
    "panels_own": ["\\multicolumn{5}{l}{\\textit{Shares}} \\\\",
                   " & \\multicolumn{2}{c}{First} & \\multicolumn{2}{c}{Second} \\\\", "\\cmidrule(lr){2-3} \\cmidrule(lr){4-5}",
                   "Item & W & X & Y & Z \\\\", "\\midrule", "Alpha & 12.3\\% & 12.3\\% & 12.3\\% & 12.3\\% \\\\", "\\midrule",
                   "\\multicolumn{5}{l}{\\textit{Loadings}} \\\\",
                   "\\begin{tabular}[b]{@{}l@{}}Block of\\\\items\\end{tabular} & U & V & W &  \\\\", "\\midrule",
                   "Beta & 0.5 & 0.5 & 0.5 &  \\\\", " & (0.1) & (0.1) & (0.1) &  \\\\", "\\addlinespace",
                   "\\multicolumn{5}{l}{\\textbf{Others}} \\\\", " & K & L & M & N \\\\", "\\midrule",
                   "Alpha & 3 & 3 & 3 & 3 \\\\"],
    "panels_nested": [" & Early & Late \\\\", "\\midrule", "\\multicolumn{3}{l}{\\textit{Adults}} \\\\",
                      "\\multicolumn{3}{l}{Men} \\\\", "Alpha & 1.000 & 2.000 \\\\", "\\midrule",
                      "\\multicolumn{3}{l}{\\textit{Women}} \\\\", "Alpha & 3.000 & 4.000 \\\\", "\\addlinespace",
                      "\\multicolumn{3}{l}{\\textit{Children}} \\\\", " & X &  \\\\", "\\midrule", "Alpha & 5.000 &  \\\\"],
    "headings": [" & \\multicolumn{3}{c}{\\begin{tabular}[b]{@{}c@{}}Both\\\\periods\\end{tabular}} &  &  \\\\",
                 "\\cmidrule(lr){2-4}", " & \\multicolumn{2}{c}{Early} & \\multicolumn{1}{c}{Late} &  &  \\\\",
                 "\\cmidrule(lr){2-3} \\cmidrule(lr){4-4}",
                 "\\begin{tabular}[b]{@{}l@{}}Sample\\\\(people)\\end{tabular} & V & W & "
                 "\\begin{tabular}[b]{@{}c@{}}Third\\\\{[}95\\% CI]\\end{tabular} & Y & "
                 "\\begin{tabular}[b]{@{}r@{}}{*}Last\\\\one\\\\of all\\end{tabular} \\\\",
                 "\\midrule", "Alpha & 1.500 & 11.500 & 21.500 & 31.500 & 41.500 \\\\"],
    "headings_low": [" & \\multicolumn{2}{c}{Left} & \\multicolumn{2}{c}{Right} \\\\", "\\cmidrule(lr){2-3} \\cmidrule(lr){4-5}",
                     " & W & X & Y & Z \\\\", "\\midrule", "Alpha & 1.500 & 11.500 & 21.500 & 31.500 \\\\"],
    "forms": [" & \\multicolumn{2}{c}{Pair} \\\\", "\\cmidrule(lr){2-3}", " & X & Y \\\\", "\\midrule",
              "\\multicolumn{3}{l}{\\textit{P}} \\\\", "A & 0 & 0.33 \\\\", "B & 0.333 & 0.333 \\\\", "\\addlinespace",
              "\\multicolumn{3}{l}{\\textit{Q}} \\\\", "A & 0.3 & 0.33 \\\\", "B & 0.333 & 0.333 \\\\", "C & 0.333 & 0.3333 \\\\",
              "D & \\multicolumn{2}{c}{0.3} \\\\", "E & \\multicolumn{2}{c}{0.33333} \\\\"],
    "column_types": [" & X & Y &  \\\\", "\\midrule", "\\multicolumn{4}{l}{\\textit{P}} \\\\", "A & 1.000 & 1.000 &  \\\\",
                     "\\midrule", "\\multicolumn{4}{l}{\\textit{Q}} \\\\",
                     " & U & \\begin{tabular}[b]{@{}l@{}}V\\\\v\\end{tabular} & W \\\\", "\\midrule", "A & 1.000 & 1.000 & 1.000 \\\\"],
    "no_headings": ["Alpha & 1.500 & 11.500 \\\\", " & 2.500 & 12.500 \\\\"],
    "se_below": [" & Early & Late \\\\", "\\midrule", "Alpha & 1.23$^{***}$ & $-$2.50$^{*}$ \\\\", " & (0.40) & (1.04) \\\\"],
    "beside": [" & Early & Late \\\\", "\\midrule", "Alpha & $-$1.500$^{***}$ (0.400) & 1.500 (0.004) \\\\",
               " &  & (0.400) \\\\"],
    "interval_below": [" & Early & Late \\\\", "\\midrule", "Alpha & \\$4.500k & \\$4.500k [$-$0.0004, 9.000] \\\\",
                       " & [$-$0.0004, 9.000] &  \\\\"],
    "interval_decimals": [" & Early & Late \\\\", "\\midrule", "Alpha & 4.5 & 4.50 [0.25, 9.00] \\\\", " & [0.2, 9.0] &  \\\\"],
    "p_beside_se": [" & Early & $p$ \\\\", "\\midrule", "Alpha & 1.2 & 0.250 \\\\", " & (0.5) &  \\\\"],
    "edges": [" & X & Y & CI \\\\", "\\midrule", "Alpha & 0.0 & 1.0$^{***}$ & [2.0, 2.0] \\\\", " & (0.0) & (0.5) &  \\\\",
              "Beta & 0.0$^{***}$ & 0.0 & [0.0, 0.0] \\\\", " & (0.0) & (0.0) &  \\\\"],
    "spanning_no_se": [" & \\multicolumn{2}{c}{Pair} &  \\\\", "\\cmidrule(lr){2-3}", " & X & Y & Z \\\\", "\\midrule",
                       "Alpha & \\multicolumn{2}{c}{1.2} & 2.0 \\\\", " &  &  & (0.5) \\\\"],
    "spanning_own_form": [" & \\multicolumn{2}{c}{Pair} \\\\", "\\cmidrule(lr){2-3}", " & X & Y \\\\", "\\midrule",
                          "Alpha & \\multicolumn{2}{c}{1.25} \\\\", "Beta & 1\\% & 1.25 \\\\"],
    "interval_units": [" & Below & Beside & CI \\\\", "\\midrule",
                       "Share & 20.4\\% & 20.4\\% [18.7\\%, 22.0\\%] & [18.7\\%, 22.0\\%] \\\\", " & [18.7\\%, 22.0\\%] &  &  \\\\",
                       "Pay & \\$2.0k & \\$2.0k [$-$\\$1.5k, \\$1,234.5k] & [$-$\\$1.5k, \\$1,234.5k] \\\\",
                       " & [$-$\\$1.5k, \\$1,234.5k] &  &  \\\\",
                       "Near & \\$0.5 & \\$0.5 [$-$\\$0.0004, \\$0.04] & [$-$\\$0.0004, \\$0.04] \\\\",
                       " & [$-$\\$0.0004, \\$0.04] &  &  \\\\",
                       "Tenth & 0.0/10 & 0.0/10 [$-$0.0004/10, 0.0/10] & [$-$0.0004/10, 0.0/10] \\\\",
                       " & [$-$0.0004/10, 0.0/10] &  &  \\\\", "Count & 7.0 & 7.0 [6.0, 8.0] & [6.0, 8.0] \\\\",
                       " & [6.0, 8.0] &  &  \\\\"],
    "interval_no_units": [" & Below & Beside & CI \\\\", "\\midrule",
                          "Share & 20.4\\% & 20.4\\% [18.7, 22.0] & [18.7, 22.0] \\\\", " & [18.7, 22.0] &  &  \\\\",
                          "Pay & \\$2.0k & \\$2.0k [$-$1.5, 1,234.5] & [$-$1.5, 1,234.5] \\\\", " & [$-$1.5, 1,234.5] &  &  \\\\",
                          "Near & \\$0.5 & \\$0.5 [$-$0.0004, 0.04] & [$-$0.0004, 0.04] \\\\", " & [$-$0.0004, 0.04] &  &  \\\\",
                          "Tenth & 0.0/10 & 0.0/10 [$-$0.0004, 0.0] & [$-$0.0004, 0.0] \\\\", " & [$-$0.0004, 0.0] &  &  \\\\",
                          "Count & 7.0 & 7.0 [6.0, 8.0] & [6.0, 8.0] \\\\", " & [6.0, 8.0] &  &  \\\\"],
    "own_columns": [" & Estimate & SE & 95\\% CI & $p$ \\\\", "\\midrule",
                    "Alpha & 0.500\\% & (0.200\\%) & [0.100, 0.900] & 0.030 \\\\"],
    "signs_and_units": [" & Early & Late \\\\", "\\midrule", "Change & +2.5 & $-$2.5 \\\\",
                        "Pay & \\$1,234.5k & $-$\\$9.4k \\\\", " & (\\$20.0k) & (\\$1.0k) \\\\", "Share & 0\\% & 100\\% \\\\"],
    "parts": [" & Early & Late \\\\", "\\midrule", "Alpha & $-$1.500$^{**}$$\\rightarrow$2.500 & 7.000 \\\\",
              "Beta & $-$1.500$^{**}$, 2.500 & 7.000 \\\\", "Gamma & $-$1.5$^{**}$/2.5 & 7.000 \\\\"],
    "parts_none": [" & Early \\\\", "\\midrule", "Alpha & 1.000, --- \\\\", "B & 3.000 \\\\"],
    "spanning": [" & \\multicolumn{2}{c}{Pair} &  \\\\", "\\cmidrule(lr){2-3}", " & X & Y & Z \\\\", "\\midrule",
                 "Alpha & 1.5$^{***}$ & 11.5$^{***}$ & 21.5$^{***}$ \\\\", " & (0.4) & (0.4) & (0.4) \\\\",
                 "Half & \\multicolumn{2}{c}{1.25$^{***}$} & 2.0$^{***}$ \\\\", " & \\multicolumn{2}{c}{(0.40)} & (0.4) \\\\",
                 "\\midrule", "People & \\multicolumn{3}{c}{12,345} \\\\", "Who & \\multicolumn{3}{c}{50\\% \\& up} \\\\"],
    "blanks": [" & \\multicolumn{2}{c}{Pair} &  \\\\", "\\cmidrule(lr){2-3}", " & X & Y & Z \\\\", "\\midrule",
               "Alpha & 1.000 & --- &  \\\\", "Beta &  &  & 3.000 \\\\", "Gamma & --- & n/a$^{a}$ & --- \\\\"],
    "row_looks": [" & Early & Late \\\\", "\\midrule",
                  "\\textit{Alpha} & \\textit{1.5$^{***}$} & \\textit{11.5$^{***}$} \\\\",
                  "\\textit{(states = 28)} & \\textit{(0.4)} & \\textit{(0.4)} \\\\", "\\addlinespace",
                  "\\quad \\textbf{Beta} & \\textbf{2.5$^{***}$} & \\textbf{12.5$^{***}$} \\\\",
                  " & \\textbf{(0.4)} & \\textbf{(0.4)} \\\\", "\\midrule",
                  "\\quad Gamma & 3.5$^{***}$ & 13.5$^{***}$ \\\\", " & (0.4) & (0.4) \\\\", "\\quad third line &  &  \\\\",
                  "{[}Delta] & 4.5$^{***}$ & 14.5$^{***}$ \\\\", "{*} second & (0.4) & (0.4) \\\\", "{[}third] &  &  \\\\",
                  "{*} Epsilon & 5.5 (0.4) & 15.5 (0.4) \\\\", " & (0.004) & (0.004) \\\\"],
    "label_lines": [" & Early & Late \\\\", "\\midrule", "Alpha & 1.000 & 2.000 \\\\", "(first) &  &  \\\\",
                    "Beta & 3.000 & 4.000 \\\\", "third &  &  \\\\"],
    "lists_of_lines": ["\\begin{tabular}[b]{@{}l@{}}Town\\\\(county)\\end{tabular} & "
                       "\\begin{tabular}[b]{@{}c@{}}People\\\\(n = 5)\\end{tabular} \\\\", "\\midrule", "Elm & 1.00 \\\\",
                       "(north) &  \\\\", " & 1.00 \\\\"],
    "blank_rows": [" & Early & Late \\\\", "\\midrule", " &  &  \\\\", "\\textit{Beta} &  &  \\\\", "\\textit{two} &  &  \\\\"],
    "words": [" & Who & \\begin{tabular}[b]{@{}l@{}}What\\\\for\\end{tabular} & $N$ \\\\", "\\midrule",
              "Alpha & Men \\& boys, \"all\" & See\\footnotemark{} & 5 \\\\",
              "\\textbf{Caf\u00e9} & \\textbf{\u2265 5 years\\_} & \\textbf{long words} & \\textbf{6} \\\\"],
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_lines_of_a_table(written, name):
    assert lines(written["stars"], name) == EXPECTED[name]


def test_every_case_is_written_and_the_columns_types_are_the_layouts(written):
    assert {s: (out / "errors.txt").read_text() for s, out in written.items()} == dict.fromkeys(STYLES, "")
    types = {n: (written["stars"] / "tables" / f"{n}.tex").read_text().split("\\begin{tabular}{")[1].split("}\n")[0]
             for n in ("words", "headings", "panels_own", "column_types")}
    assert types == {"words": "p{2.5cm}lp{3cm}r", "headings": "lccccr", "panels_own": "lcccc", "column_types": "llp{2cm}r"}


def test_the_size_and_the_space_of_a_line_under_a_number(written):
    assert lines(written["dagger"], "se_below")[2:] == ["Alpha & 1.23$^{**}$ & $-$2.50$^{\\dagger}$ \\\\",
                                                        " & {\\scriptsize [0.40]} & {\\scriptsize [1.04]} \\\\[2pt]"]
    looks = lines(written["dagger"], "row_looks")
    assert looks[3] == "\\textit{(states = 28)} & {\\scriptsize \\textit{[0.4]}} & {\\scriptsize \\textit{[0.4]}} \\\\[2pt]"
    assert looks[9:11] == [" & {\\scriptsize [0.4]} & {\\scriptsize [0.4]} \\\\", "\\quad third line &  &  \\\\[2pt]"]
    assert lines(written["dagger"], "simple")[-1] == "Alpha & 1.500 & $-$0.250 \\\\"          # one line, so no gap
    text = (written["stars"] / "tables" / "override.tex").read_text()
    assert "\\begingroup\n\\scriptsize\n" in text and "1,234.5$^{***}$" in text and "{\\tiny (0.4)} \\\\[3pt]\n" in text


def test_the_papers_setting_puts_the_unit_on_every_intervals_bounds(written):
    assert lines(written["dagger"], "interval_no_units")[2:4] == [
        "Share & 20.4\\% & 20.4\\% [18.7\\%, 22.0\\%] & [18.7\\%, 22.0\\%] \\\\", " & {\\scriptsize [18.7\\%, 22.0\\%]} &  &  \\\\[2pt]"]
    assert lines(written["dagger"], "own_columns")[-1] == "Alpha & 0.500\\% & [0.200\\%] & [0.100\\%, 0.900\\%] & .030 \\\\"


def test_the_star_rule_is_a_comment_on_the_second_line_when_a_cell_can_have_a_star(written):
    def second(style, name):
        return (written[style] / "tables" / f"{name}.tex").read_text().split("\n")[1]
    assert second("stars", "se_below") == "% Stars: * p<0.10, ** p<0.05, *** p<0.01"
    assert second("dagger", "se_below") == "% Stars: \\dagger p<.10, * p<.05, ** p<.01"
    assert second("none", "se_below") == "% Stars: none" and second("stars", "simple") == "\\begingroup"
    # a mark in a tex cell is no star, and no table has a legend of its own
    for style, out in written.items():
        assert not any("minipage" in f.read_text(encoding="utf-8") for f in (out / "tables").glob("[!t]*.tex")), style


def test_the_commands_file(written):
    text = (written["stars"] / "tables" / "table_commands.tex").read_text()
    assert text == (
        "% write_plain_table() writes this file from the table_* settings in analysis/params.yml; change them there.\n"
        "\\newcommand{\\tabnotes}[1]{\\par\\vspace{6pt}\\begin{minipage}{\\linewidth}\\footnotesize \\textit{Notes:} "
        "#1\\end{minipage}}\n"
        "\\newcommand{\\starlegend}{$^{*}p<0.10$, $^{**}p<0.05$, $^{***}p<0.01$.}\n")
    plain = (written["dagger"] / "tables" / "table_commands.tex").read_text()
    assert "{\\begin{minipage}{\\linewidth}#1\\end{minipage}}" in plain.replace("\\par\\vspace{6pt}", "")
    assert "\\starlegend}{$^{\\dagger}p<.10$, $^{*}p<.05$, $^{**}p<.01$.}" in plain
    assert "\\newcommand{\\starlegend}{}\n" in (written["none"] / "tables" / "table_commands.tex").read_text()


def test_the_saved_numbers(written):
    def saved(name):
        return (written["none"] / "numbers" / f"{name}.csv").read_text(encoding="utf-8").split("\n")[1:]
    assert saved("numbers") == [",a,u,,0.333333333333333,,,,,,", ",a,v,,1.23456789012346e+17,,,,,,", ",a,w,,1e-07,,,,,,",
                                ",a,x,,0,,,,,,", ",a,y,,2.675,,,,,,", ",a,z,,1e+22,,,,,,", ""]
    assert saved("words")[:3] == [',a,who,,,,,,,"Men & boys, ""all""",', ",a,why,,,,,,,,See\\footnotemark{}", ",a,n,,5,,,,,,"]
    # the layout's order: a row's columns, then its parts, whatever order the cells came in
    assert saved("parts")[:3] == [",a,early,before,-1.5,,0.03,,,,", ",a,early,after,2.5,,0.2,,,,", ",a,late,,7,,,,,,"]
    assert saved("own_columns")[:4] == [",a,b,,0.5,,,,,,", ",a,se,,,0.2,,,,,", ",a,ci,,,,,0.1,0.9,,", ",a,p,,,,0.03,,,,"]


# --- what is refused --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(REFUSED))
def test_a_refusal_names_the_fault_and_the_places(name):
    case, message = REFUSED[name]
    with pytest.raises((ValueError, TypeError)) as error:
        built(case)
    assert error.value.args[0] == message


@pytest.mark.parametrize("name", sorted(REFUSED_CALLS))
def test_an_argument_is_given_by_its_full_name(name):
    with pytest.raises(TypeError):
        built(REFUSED_CALLS[name][0])


# --- pandas and numpy values ------------------------------------------------------------------------------------------
def python_with_pandas():
    """A Python that has pandas: the one running the tests, or the one on the PATH; None without either."""
    for python in (sys.executable, shutil.which("python3")):
        if python and subprocess.run([python, "-c", "import pandas"], capture_output=True).returncode == 0:
            return python
    return None


PANDAS = """
import sys
sys.path.insert(0, sys.argv[1])
import numpy as np, pandas as pd
from plain_tables import layout_column, layout_form, layout_row, plain_table
columns = [layout_column(k, k.upper()) for k in "xyz"]
def table(frame, **how):
    return plain_table(frame, columns=columns, rows=[layout_row("a", "A")], form=layout_form(**how))
frame = pd.DataFrame({"row": pd.Categorical(["a"] * 3), "column": pd.array(["x", "y", "z"], dtype="string"),
                      "value": pd.array([1, None, 3], dtype="Int64"), "std_error": np.array([0.5, np.nan, 0.25], dtype="float32"),
                      "text": [None, "word", pd.NA], "p_value": pd.array([pd.NaT] * 3), "tex": [np.nan, "", None]})
print([[c["value"], c["std_error"], c["text"], c["p_value"], c["tex"]] for c in table(frame, below="se").cells])
print([c["value"] for c in table([frame[["row", "column", "value"]].iloc[:2], {"row": "a", "column": "z", "value": np.int8(4)}]).cells])
for column, values in [("value", np.array([True] * 3)), ("value", [np.bool_(True)] * 3), ("value", pd.to_datetime(["2001-02-03"] * 3)),
                       ("value", [np.inf] * 3), ("row", [1, 2, 3]), ("row", pd.Categorical([1, 2, 3])), ("values", [1] * 3)]:
    try:
        table(frame[["row", "column"]].assign(**{column: values}))
    except (TypeError, ValueError) as error:
        print(error)
print([type(layout_form(decimals=x).decimals).__name__ for x in (np.int64(2), np.float64(2), 2.0, 2)])
twice = pd.concat([frame[["row", "column", "value"]], frame[["value"]]], axis=1)
try:
    table(twice)
except ValueError as error:
    print(error)
"""


def test_pandas_and_numpy_values_are_read_without_importing_either():
    python = python_with_pandas()
    if python is None:
        pytest.skip("pandas is not installed")
    out = subprocess.run([python, "-c", PANDAS, str(FILES)], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    where = 'row "a", column "x"; row "a", column "y"; row "a", column "z"'
    assert out.stdout.splitlines() == [
        "[[1.0, 0.5, None, None, None], [None, None, 'word', None, None], [3.0, 0.25, None, None, None]]",
        "[1.0, None, 4.0]",
        *[f"plain_table: value: true or false, not a number: {where}"] * 2,
        f"plain_table: value: not a number: {where}", f"plain_table: value: an infinite value: {where}",
        *["plain_table: row: not text: cell 1; cell 2; cell 3"] * 2,
        "plain_table: cells has no column named values; it has panel, row, column, part, value, std_error, p_value, "
        "interval_low, interval_high, text, tex",
        "['int', 'int', 'int', 'int']",
        "plain_table: cells has the column value twice"]


def test_a_numpy_true_or_false_is_refused_where_numpy_is_not_installed():
    numpys = type("bool_", (), {"__bool__": lambda self: True})()
    with pytest.raises(ValueError, match="value: true or false, not a number"):
        built(one(value=Own(numpys, "")))


# --- R writes the same files ------------------------------------------------------------------------------------------
def run_r_cases(project, cases, writer=FILES / "tex_tables.R"):
    """The cases written by the R file in the same project layout; the folder they went to."""
    named = [f"`{n}` = function() {r_text(case)}" for n, case in cases.items()]
    settings = [f"`{n}` = {r_text(values)}" for n, values in OVERRIDES.items()]
    write(project / "cases.R", f"cases <- list(\n{(',' + chr(10)).join(named)}\n)\noverrides <- list({', '.join(settings)})\n")
    out = subprocess.run(["Rscript", "--vanilla", str(HARNESS), str(writer), str(FILES / "plain_tables.R"),
                          str(project / "cases.R")], cwd=project, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    return project / "out"


def files_of(folder):
    return {f.relative_to(folder).as_posix(): f.read_bytes() for f in sorted(folder.rglob("*")) if f.is_file()}


@R
@pytest.mark.parametrize("style", sorted(STYLES))
def test_r_and_python_write_the_same_files(tmp_path, written, style):
    ours = files_of(run_r_cases(style_project(tmp_path, style), CASES))
    theirs = files_of(written[style])
    assert ours["errors.txt"].decode() == ""
    assert sorted(ours) == sorted(theirs)
    assert {n: ours[n].decode() for n in ours if ours[n] != theirs[n]} == {}


@R
def test_r_and_python_refuse_the_same_cases_in_the_same_words(tmp_path):
    refused = {**REFUSED, **REFUSED_IN_R, **REFUSED_CALLS}
    out = run_r_cases(style_project(tmp_path), {n: case for n, (case, _) in refused.items()})
    got = dict(line.split("\t", 1) for line in (out / "errors.txt").read_text(encoding="utf-8").splitlines())
    assert {n: got.get(n) for n, (_, message) in refused.items() if got.get(n) != message} == {}
    assert not (out / "tables").exists()


R_TYPES = """
source("analysis/params.R"); source("{files}/tex_tables.R"); source("{files}/plain_tables.R")
columns <- lapply(c("x", "y", "z"), function(key) layout_column(key, toupper(key)))
table_of <- function(cells, ...) plain_table(cells, columns = columns, rows = list(layout_row("a", "A")), form = layout_form(...))
has <- function(name) requireNamespace(name, quietly = TRUE)
say <- function(...) cat(paste0(..., "\\n"), sep = "")
said <- function(expr) say(tryCatch({{ expr; "accepted" }}, error = conditionMessage))
values <- function(table) paste(table$cells$value, table$cells$std_error, table$cells$text, collapse = " | ")
frame <- data.frame(row = factor(rep("a", 3)), column = factor(c("x", "y", "z"), levels = c("z", "y", "x")), value = c(1L, NA, 3L),
                    std_error = c(0.5, NaN, 0.25), text = factor(c(NA, "word", "")), tex = NA)
say(values(table_of(frame, below = "se")))
said(table_of(transform(frame, value = value > 1)))
said(table_of(transform(frame, value = as.Date("2001-02-03"))))
said(table_of(transform(frame, value = factor(1:3), text = NA)))
said(table_of(transform(frame, row = 1:3)))
said(table_of(cbind(frame, value = 1)))
said(table_of(list(row = "a", column = "x", value = 1)))
said(table_of(transform(frame, value = I(list(1, 2, 3)), text = NA)))
if (has("tibble")) say("tibble ", values(table_of(tibble::as_tibble(frame), below = "se")))
if (has("data.table")) say("data.table ", values(table_of(list(data.table::as.data.table(frame)[1:2], frame[3, ]), below = "se")))
if (has("bit64")) saveRDS(list(bit64::as.integer64(c(1, -5, NA)), bit64::as.integer64(c(NA, NA, NA))), "whole.rds")
"""
# bit64 stores its missing value in a way is.na() reads only once the package is loaded, so a session without it is a case.
R_WHOLE = """
source("analysis/params.R"); source("{files}/tex_tables.R"); source("{files}/plain_tables.R")
{load}
whole <- readRDS("whole.rds")
cells <- data.frame(row = "a", column = c("x", "y", "z"), value = 1)
columns <- lapply(c("x", "y", "z"), function(key) layout_column(key, toupper(key)))
table_of <- function(cells) plain_table(cells, columns = columns, rows = list(layout_row("a", "A")))
said <- function(expr) cat(tryCatch({{ expr; "accepted" }}, error = conditionMessage), "\\n", sep = "")
cells$value <- whole[[1]]
said(table_of(cells))
cells$value <- 1; cells$std_error <- whole[[2]]
said(table_of(cells))
"""


def run_r(project, code):
    out = subprocess.run(["Rscript", "--vanilla", "-e", code], cwd=project, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return out.stdout.splitlines()


@R
def test_r_values_of_every_kind(tmp_path):
    project = style_project(tmp_path)
    got = run_r(project, R_TYPES.format(files=FILES))
    read = "1 0.5 NA | NA NA word | 3 0.25 NA"
    where = 'row "a", column "x"; row "a", column "y"; row "a", column "z"'
    ends = 'row "a", column "x"; row "a", column "z"'
    assert got[:8] == [
        read, f"plain_table: value: true or false, not a number: {ends}", f"plain_table: value: not a number: {where}",
        f"plain_table: value: text, not a number: {where}", "plain_table: row: not text: cell 1; cell 2; cell 3",
        "plain_table: cells has the column value twice", "plain_table: cells has to be a data frame, or a list of them",
        f"plain_table: value: not a number: {where}"]
    assert set(got[8:]) <= {f"tibble {read}", f"data.table {read}"}
    if not (project / "whole.rds").exists():
        pytest.skip("bit64 is not installed")
    whole = "plain_table: value: integer64, which R prints wrongly here; convert it with as.numeric()"
    for load in ("", "invisible(loadNamespace('bit64'))"):
        assert run_r(project, R_WHOLE.format(files=FILES, load=load)) == [
            f'{whole}: row "a", column "x"; row "a", column "y"', "accepted"], load


# --- the style --------------------------------------------------------------------------------------------------------
STYLE_CASES = {
    "star_markers": ({"star_markers": []}, "plain_table_style: star_markers can't change for one table: \\starlegend and "
                                           "\\tabnotes are the same under every table of the paper; change the setting in "
                                           "analysis/params.yml"),
    "several": ({"notes_size": "tiny", "p_leading_zero": False, "size": "small"}, "notes_size, p_leading_zero can't change"),
    "below_size": ({"below_size": "\\tiny"}, "plain_table_style: table_below_size has to be a size name without the backslash"),
    "row_gap": ({"row_gap": 2}, "plain_table_style: table_row_gap has to be text"),
    "interval_units": ({"interval_units": "yes"}, "plain_table_style: table_interval_units has to be true or false"),
    "interval_units_number": ({"interval_units": 1}, "plain_table_style: table_interval_units has to be true or false"),
    "unknown": ({"sise": "small"}, "table_style: no setting named sise"),
}


@pytest.mark.parametrize("name", sorted(STYLE_CASES))
def test_the_style_refuses_what_is_the_same_for_the_whole_paper(tmp_path, name):
    overrides, message = STYLE_CASES[name]
    params = params_of(style_project(tmp_path))
    with pytest.raises((ValueError, TypeError)) as error:
        pt.plain_table_style(params.param, params.param_path, **overrides)
    assert message in error.value.args[0]


R_STYLE = """
source("analysis/params.R"); source("{files}/tex_tables.R"); source("{files}/plain_tables.R")
said <- function(expr) cat(tryCatch({{ expr; "accepted" }}, error = conditionMessage), "\\n", sep = "")
{calls}
said(plain_table_style(param, param_path, "small"))
said(write_plain_table(1, "x.tex", plain_table_style(param, param_path)))
table <- plain_table(data.frame(row = "a", column = "x", value = 1), columns = list(layout_column("x", "X")),
                     rows = list(layout_row("a", "A")))
said(write_plain_table(table, "x.tex", table_style(param)))
"""


@R
def test_the_style_refuses_the_same_in_r(tmp_path):
    calls = [f"said(plain_table_style(param, param_path, {', '.join(f'{k} = {r_text(v)}' for k, v in values.items())}))"
             for values, _ in STYLE_CASES.values()]
    got = run_r(style_project(tmp_path), R_STYLE.format(files=FILES, calls="\n".join(calls)))
    assert [message in line for line, (_, message) in zip(got, STYLE_CASES.values())] == [True] * len(STYLE_CASES)
    assert got[len(STYLE_CASES):] == [
        "table_style: name each override, as in size = \"scriptsize\"",
        "write_plain_table: table has to be what plain_table() returns",
        "write_plain_table: style has to be what plain_table_style() returns"]


def test_write_plain_table_needs_a_plain_table_and_its_style(tmp_path):
    params = params_of(style_project(tmp_path))
    with pytest.raises(TypeError, match="table has to be what plain_table"):
        pt.write_plain_table([], tmp_path / "x.tex", pt.plain_table_style(params.param, params.param_path))
    with pytest.raises(TypeError, match="style has to be what plain_table_style"):
        pt.write_plain_table(built(CASES["simple"]), tmp_path / "x.tex", tt.table_style(params.param))


def written_in(project, language, code, files=FILES):
    """Runs a script of the project that has the functions of the two files in the folder `files`, param() and param_path(),
    and a table `table` in it."""
    made = {"python": f"import sys\nsys.path[:0] = ['analysis', {str(files)!r}]\nfrom params import param, param_path\n"
                      "from plain_tables import *\n"
                      "table = plain_table([{'row': 'a', 'column': 'x', 'value': 1.5}], columns=[layout_column('x', 'X')], "
                      "rows=[layout_row('a', 'A')])\n",
            "r": f'source("analysis/params.R"); source("{files}/tex_tables.R"); source("{files}/plain_tables.R")\n'
                 'table <- plain_table(data.frame(row = "a", column = "x", value = 1.5), columns = list(layout_column("x", "X")), '
                 'rows = list(layout_row("a", "A")))\n'}[language]
    name = {"python": "make_it.py", "r": "make_it.R"}[language]
    write(project / "code" / name, made + code)
    command = [sys.executable] if language == "python" else ["Rscript", "--vanilla"]
    return subprocess.Popen([*command, f"code/{name}"], cwd=project, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def finished(process):
    out, err = process.communicate(timeout=120)
    assert process.returncode == 0, err
    return out


LANGUAGES = ["python", pytest.param("r", marks=R)]


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_folder_of_the_numbers(tmp_path, language):
    """An empty setting writes none, where param_path() would turn it into the project's folder; a quick question's
    script gives its own folder; the table names the script that runs."""
    project = style_project(tmp_path)
    settings = project / "analysis" / "params.yml"
    settings.write_text(settings.read_text().replace("table_numbers_folder: 'out/numbers'", "table_numbers_folder: ''"))
    style = "plain_table_style(param, param_path{})"
    finished(written_in(project, language, f"write_plain_table(table, 'out/a.b.tex', {style.format('')})\n"
                                           f"write_plain_table(table, 'out/c.tex', {style.format(', numbers_folder=' + repr('out/quick'))})\n"))
    names = sorted(f.relative_to(project).as_posix() for f in project.rglob("*") if f.is_file() and f.suffix in (".tex", ".csv"))
    assert names == ["out/a.b.tex", "out/c.tex", "out/quick/c.csv", "out/table_commands.tex"]
    maker = "make_it.py" if language == "python" else "make_it.R"
    assert (project / "out" / "c.tex").read_text().startswith(f"% Generated by {maker};")
    settings.write_text(settings.read_text().replace("table_numbers_folder: ''", "table_numbers_folder: 'numbers here'"))
    finished(written_in(project, language, f"write_plain_table(table, 'out/a.b.tex', {style.format('')})\n"))
    assert (project / "numbers here" / "a.b.csv").is_file()


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_missing_setting_is_named(tmp_path, language):
    project = style_project(tmp_path)
    settings = project / "analysis" / "params.yml"
    settings.write_text(settings.read_text().replace("table_row_gap: ''\n", ""))
    process = written_in(project, language, "plain_table_style(param, param_path)\n")
    assert "no parameter 'table_row_gap' in analysis/params.yml" in process.communicate(timeout=120)[1]


# --- the commands file ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("language", LANGUAGES)
def test_the_commands_file_is_written_only_when_its_text_changes(tmp_path, language):
    project = style_project(tmp_path)
    code = "write_plain_table(table, 'out/a.tex', plain_table_style(param, param_path))\n"
    finished(written_in(project, language, code))
    commands = project / "out" / "table_commands.tex"
    first = commands.stat()
    finished(written_in(project, language, code))
    assert (commands.stat().st_ino, commands.stat().st_mtime_ns) == (first.st_ino, first.st_mtime_ns)
    settings = project / "analysis" / "params.yml"
    settings.write_text(settings.read_text().replace("[0.1, 0.05, 0.01]", "[0.05, 0.01, 0.001]"))
    finished(written_in(project, language, code))
    assert "\\newcommand{\\starlegend}{$^{*}p<0.05$, $^{**}p<0.01$, $^{***}p<0.001$.}\n" in commands.read_text()


MINE = {"csv": "town,people\nElm,1200\n", "tex": "\\newcommand{\\people}{1,200}\n"}
WRITE_A = "write_plain_table(table, 'out/a.tex', plain_table_style(param, param_path))\n"


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("rel,text,what", [
    ("out/numbers/a.csv", MINE["csv"], "a table's plain numbers"),
    ("out/numbers/a.csv", "\npanel,row\n", "a table's plain numbers"),                       # an empty first line
    ("out/table_commands.tex", MINE["tex"], "the file with \\tabnotes and \\starlegend")])
def test_a_file_of_the_projects_own_is_never_replaced(tmp_path, language, rel, text, what):
    """The script stops before it writes the first of its three files."""
    project = style_project(tmp_path)
    write(project / rel, text)
    process = written_in(project, language, WRITE_A)
    err = process.communicate(timeout=120)[1]
    assert process.returncode != 0
    assert f"write_plain_table: {rel} is another file, not {what}; move or rename it, then run the script again" in \
        err.replace(f"{project}/", "")
    assert files_of(project / "out") == {rel.removeprefix("out/"): text.encode()}


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_empty_file_and_the_files_of_an_earlier_run_are_replaced(tmp_path, language):
    project = style_project(tmp_path)
    for rel in ("out/numbers/a.csv", "out/table_commands.tex"):
        write(project / rel, "")
    finished(written_in(project, language, WRITE_A))
    first = files_of(project / "out")
    assert first["numbers/a.csv"].startswith(b"panel,row,") and first["table_commands.tex"].startswith(b"% write_plain_table()")
    for rel in ("numbers/a.csv", "table_commands.tex"):                       # as git checks them out on Windows
        (project / "out" / rel).write_bytes(first[rel].replace(b"\n", b"\r\n"))
    finished(written_in(project, language, WRITE_A))
    assert files_of(project / "out") == first


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_table_under_the_commands_files_name_is_refused(tmp_path, language):
    project = style_project(tmp_path)
    process = written_in(project, language, WRITE_A.replace("a.tex", "table_commands.tex"))
    assert "write_plain_table: table_commands.tex is the name of the file with \\tabnotes and \\starlegend; give the table " \
        "another name" in process.communicate(timeout=120)[1]
    assert process.returncode != 0 and not (project / "out").exists()


@R
def test_scripts_that_run_at_the_same_time_leave_the_commands_file_whole(tmp_path):
    """Two Python scripts and an R one write it over and over, two of them with another text, while it is read."""
    project = style_project(tmp_path)
    other = style_project(tmp_path / "other", "dagger")
    loop = {"python": "for k in range(300):\n    write_plain_table(table, {path!r}, plain_table_style(param, param_path))\n",
            "r": "for (k in 1:100) write_plain_table(table, {path!r}, plain_table_style(param, param_path))\n"}
    folder = project / "out"
    finished(written_in(project, "python", "write_plain_table(table, 'out/a.tex', plain_table_style(param, param_path))\n"))
    finished(written_in(other, "python", "write_plain_table(table, 'out/a.tex', plain_table_style(param, param_path))\n"))
    texts = {(p / "out" / "table_commands.tex").read_text() for p in (project, other)}
    running = [written_in(project, "python", loop["python"].format(path=str(folder / "a.tex"))),
               written_in(other, "python", loop["python"].format(path=str(folder / "b.tex"))),
               written_in(other, "r", loop["r"].format(path=str(folder / "c.tex")))]
    seen = set()
    while any(p.poll() is None for p in running):
        seen.add((folder / "table_commands.tex").read_text())
    for process in running:
        finished(process)
    assert len(texts) == 2 and seen == texts
    assert sorted(f.name for f in folder.iterdir() if f.is_file()) == ["a.tex", "b.tex", "c.tex", "table_commands.tex"]


# --- the project's own writer, and the places the files are copied to ---------------------------------------------------
def edited_writer(folder, language):
    """A project's copy of the writer with one function that takes two more arguments."""
    name, old, new = {
        "python": ("tex_tables.py", 'def star_marker(p, style):\n', 'def star_marker(p, style, raised=True, space=""):\n'),
        "r": ("tex_tables.R", "star_marker <- function(p, style) {\n", 'star_marker <- function(p, style, raised = TRUE, space = "") {\n'),
    }[language]
    text = (FILES / name).read_text(encoding="utf-8")
    assert text.count(old) == 1
    write(folder / name, text.replace(old, new))
    shutil.copyfile(FILES / name.replace("tex_tables", "plain_tables"), folder / name.replace("tex_tables", "plain_tables"))
    return folder


def older_writer(folder, language):
    """A project's copy of the writer from before interval_cell() took a prefix and a suffix."""
    name, pairs = {
        "python": ("tex_tables.py", [('def interval_cell(lo, hi, style, decimals=None, prefix="", suffix=""):',
                                      "def interval_cell(lo, hi, style, decimals=None):"),
                                     ("_signed(x, w, style, prefix=prefix, suffix=suffix)", "_signed(x, w, style)")]),
        "r": ("tex_tables.R", [('interval_cell <- function(lo, hi, style, decimals = NULL, prefix = "", suffix = "") {',
                                "interval_cell <- function(lo, hi, style, decimals = NULL) {"),
                               (".tex_tables_signed(x, w, style, prefix = prefix, suffix = suffix)",
                                ".tex_tables_signed(x, w, style)")])}[language]
    text = (FILES / name).read_text(encoding="utf-8")
    for new, old in pairs:
        assert text.count(new) == 1
        text = text.replace(new, old)
    write(folder / name, text)
    shutil.copyfile(FILES / name.replace("tex_tables", "plain_tables"), folder / name.replace("tex_tables", "plain_tables"))
    return folder


UNIT_TABLE = {
    "python": "table = plain_table([{{'row': 'a', 'column': 'x', 'value': 3, 'interval_low': 2, 'interval_high': 4}}], "
              "columns=[layout_column('x', 'X')], rows=[layout_row('a', 'A')], form=layout_form({}))\n",
    "r": "table <- plain_table(data.frame(row = 'a', column = 'x', value = 3, interval_low = 2, interval_high = 4), "
         "columns = list(layout_column('x', 'X')), rows = list(layout_row('a', 'A')), form = layout_form({}))\n"}


@pytest.mark.parametrize("language", LANGUAGES)
def test_an_older_writer_is_enough_until_a_bound_needs_a_unit(tmp_path, language):
    project = style_project(tmp_path)
    folder = older_writer(project / "analysis" / "lib", language)
    true = {"python": "True", "r": "TRUE"}[language]

    def script(how, **style):
        given = "".join(f", {name}={value}" for name, value in style.items())
        return UNIT_TABLE[language].format(how) + f"write_plain_table(table, 'out/t.tex', plain_table_style(param, param_path{given}))\n"
    for how, style in (("beside='interval', suffix='%'", {}), ("beside='interval', decimals=1", {"interval_units": true})):
        finished(written_in(project, language, script(how, **style), folder))
        assert "[2.0" in (project / "out" / "t.tex").read_text()
    shutil.rmtree(project / "out")
    process = written_in(project, language, script("beside='interval', suffix='%'", interval_units=true), folder)
    err = process.communicate(timeout=120)[1]
    suffix = {"python": "py", "r": "R"}[language]
    assert ("write_plain_table: interval_cell() in the project's table writer takes no prefix and suffix, which "
            "table_interval_units needs to print a unit on an interval's bounds; copy interval_cell() into it from "
            f"research-kit's templates/tables/tex_tables.{suffix}") in err
    assert process.returncode != 0 and not (project / "out").exists()


IMPORTS = """
import sys
sys.path[:0] = {path!r}
import {module} as module
from params import param, param_path
table = module.plain_table([{{"row": "a", "column": "x", "value": 1.5, "p_value": 0.02}}], columns=[module.layout_column("x", "X")],
                           rows=[module.layout_row("a", "A")], form=module.layout_form(stars=True))
module.write_plain_table(table, "out/t.tex", module.plain_table_style(param, param_path))
print(module.tex_tables.__name__)
"""


@pytest.mark.parametrize("folder,path,module,writer", [
    ("analysis/py", ["analysis", "analysis/py"], "plain_tables", "tex_tables"),
    ("pkg/python/src/demo", ["analysis", "pkg/python/src"], "demo.plain_tables", "demo.tex_tables"),
    ("analysis/lib", ["analysis"], "lib.plain_tables", "lib.tex_tables")])                  # a folder without __init__.py
def test_python_calls_the_projects_own_writer_from_every_kind_of_folder(tmp_path, folder, path, module, writer):
    project = style_project(tmp_path)
    edited_writer(project / folder, "python")
    if "pkg" in folder:
        write(project / folder / "__init__.py", "")
    out = subprocess.run([sys.executable, "-c", IMPORTS.format(path=path, module=module)], cwd=project, capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout == writer + "\n" and "A & 1.500$^{**}$ \\\\" in (project / "out" / "t.tex").read_text()


@R
def test_r_calls_the_projects_own_writer_through_the_librarys_loader(tmp_path):
    project = style_project(tmp_path)
    edited_writer(project / "analysis" / "R", "r")
    shutil.copyfile(PLUGIN_ROOT / "templates" / "lib" / "load.R", project / "analysis" / "R" / "load.R")
    write(project / "make.R", 'source("analysis/params.R"); source("analysis/R/load.R")\n'
          'table <- plain_table(data.frame(row = "a", column = "x", value = 1.5, p_value = 0.02), form = layout_form(stars = TRUE),\n'
          '                     columns = list(layout_column("x", "X")), rows = list(layout_row("a", "A")))\n'
          'write_plain_table(table, "out/t.tex", plain_table_style(param, param_path))\n')
    out = subprocess.run(["Rscript", "--vanilla", "make.R"], cwd=project, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    text = (project / "out" / "t.tex").read_text()
    assert "A & 1.500$^{**}$ \\\\" in text and text.startswith("% Generated by make.R;")


@pytest.mark.parametrize("suffix", [".py", ".R"])
def test_no_function_is_a_near_copy_of_another_in_the_two_files(suffix):
    functions = [b for name in ("tex_tables", "plain_tables")
                 for b in near_copy.bodies(name + suffix, (FILES / (name + suffix)).read_text(encoding="utf-8"))]
    assert len(functions) > 50
    assert [(round(ratio, 2), a.name, b.name) for ratio, a, b in near_copy.pairs(functions)] == []


def test_the_most_decimals_are_the_writers_in_both_languages():
    assert pt.MAX_DECIMALS == tt.MAX_DECIMALS
    for name, constant in (("plain_tables.R", ".plain_tables_max_decimals"), ("tex_tables.R", ".tex_tables_max")):
        assert f"\n{constant} <- {tt.MAX_DECIMALS}L # literal" in (FILES / name).read_text(encoding="utf-8")


def test_the_files_have_the_kits_mark_in_their_first_lines():
    assert scaffold.kits_file(FILES / "plain_tables.py") and scaffold.kits_file(FILES / "plain_tables.R")


# --- in a paper and a talk --------------------------------------------------------------------------------------------
PREAMBLE = "\\usepackage[T1]{fontenc}\n\\usepackage{booktabs}\n\\DeclareUnicodeCharacter{2265}{$\\geq$}\n"
NOTES = "\\tabnotes{Invented numbers, %s.\n\n A second paragraph. LEGEND}"
FLOAT = "\\begin{table}[htbp]\n\\centering\n\\caption{%s.}\n\\label{tab:%s}\n\\input{tables/%s}\n" + NOTES + "\n\\end{table}\n\\clearpage\n"
FRAME = "\\begin{frame}{%s}\n\\centering\n\\input{tables/%s}\n" + NOTES + "\n\\end{frame}\n"


def document(kind, extra="", legend="\\starlegend"):
    """A paper or a talk with every case's table, its notes and its legend."""
    named = [(n, n.replace("_", " ")) for n in CASES]
    body = "".join(FLOAT % (words, n, n, words) if kind == "article" else FRAME % (words, n, words) for n, words in named)
    return (f"\\documentclass{{{kind}}}\n{PREAMBLE}{extra}\\input{{tables/table_commands}}\n\\begin{{document}}\n"
            f"{body.replace('LEGEND', legend)}\\end{{document}}\n")


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex is not installed")
@pytest.mark.parametrize("style", sorted(STYLES))
@pytest.mark.parametrize("kind,extra", [("article", ""), ("article", "\\usepackage{threeparttable}\n"), ("beamer", ""),
                                        ("beamer", "\\usepackage{threeparttable}\n")])
def test_a_paper_and_a_talk_compile_with_every_table(tmp_path, written, kind, extra, style):
    shutil.copytree(written[style] / "tables", tmp_path / "tables")
    write(tmp_path / "main.tex", document(kind, extra))
    out = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "main.tex"], cwd=tmp_path,
                         capture_output=True, text=True, errors="replace", timeout=300)
    assert out.returncode == 0, out.stdout[-3000:]
    pages = len(CASES)
    assert f"Output written on main.pdf ({pages} page" in out.stdout


def table_check(project, written, legend):
    """The paper's table check on every case, with this legend in each table's notes."""
    shutil.copytree(written / "tables", project / "paper" / "tables", dirs_exist_ok=True)
    write(project / "paper" / "main.tex", document("article", legend=legend))
    write(project / "paper" / ".lint_baseline", "0\n")
    return lint_tables.check(project, lint_tables.load_config(project), "worktree")


@pytest.mark.parametrize("style", sorted(STYLES))
def test_the_tables_pass_the_papers_table_check(tmp_path, written, style):
    project = minimal_project(tmp_path)
    result = table_check(project, written[style], "\\starlegend")
    assert [(f.file, f.line, f.detail) for f in result.findings] == [] and result.warnings == []
    texts = [f.read_text(encoding="utf-8") for f in (written[style] / "tables").glob("*.tex")]
    starred = [text for text in texts if "\n% Stars: " in text and "\n% Stars: none\n" not in text]
    assert len(table_check(project, written[style], "").findings) == len(starred)     # the check reads their stars
