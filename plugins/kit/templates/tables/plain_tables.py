"""The paper's tables as plain data, written by research-kit's plain tables file (plain tables spec); the project owns
this file and may edit it. A library function returns a table's numbers with their layout, and a driver writes them:

    style = plain_table_style(param, param_path)      # the table_* settings in analysis/params.yml
    write_plain_table(wages_table(effects, param), param_path("wages_table_file"), style)

A plain table has one row per number the table prints, unrounded, and the layout says where and how each one prints:

    plain_table(
        [{"row": "wage", "column": "later", "value": 1.234, "std_error": 0.4, "p_value": 0.002}],
        columns=[layout_column("later", "Later")],
        rows=[layout_row("wage", table_label("wage", param))],
        form=layout_form(decimals=1, stars=True, below="se"),
    )

plain_table() refuses a number the layout has no place for, and a place that has no number. The caption and the notes
are in the manuscript, where \\tabnotes and \\starlegend come from table_commands.tex, written beside the tables.

The table writer in the same folder (tex_tables.py) formats every number. Standard library only, so the paper's
replication code needs no package for it.
"""

from __future__ import annotations

import dataclasses
import inspect
import math
import numbers
import os
import re
import types
from pathlib import Path

if __package__:
    from . import tex_tables
else:
    import tex_tables

# This file's own settings in analysis/params.yml; the style's fields drop the table_ prefix.
PLAIN_TABLE_SETTINGS = ("table_numbers_folder", "table_below_size", "table_row_gap", "table_interval_units")
COMMANDS_FILE = "table_commands.tex"  # literal: the manuscript loads it by this name
COMMANDS_FIRST_LINE = (
    "% write_plain_table() writes this file from the table_* settings in analysis/params.yml; change them there."
)
MAX_PLACES = 10  # literal: how many places an error lists
MAX_DECIMALS = 6  # literal: the most decimals the table writer prints

# The plain table's columns, in the order the saved numbers have them.
_KEYS = ("panel", "row", "column", "part")
_NUMBERS = ("value", "std_error", "p_value", "interval_low", "interval_high")
_WORDS = ("text", "tex")
_COLUMNS = _KEYS + _NUMBERS + _WORDS

# What a cell's form can print, and the columns each needs.
_PRINTS = {
    "value": ("value",),
    "se": ("std_error",),
    "interval": ("interval_low", "interval_high"),
    "p": ("p_value",),
    "none": (),
}
_JOINS = {"arrow": "$\\rightarrow$", "comma": ", ", "slash": "/"}
_FONTS = {"italic": "\\textit{%s}", "bold": "\\textbf{%s}", "none": "%s"}
_RULES = {"space": ["\\addlinespace"], "line": ["\\midrule"], "none": []}
# The form a table starts from; each narrower form replaces the fields it sets.
_FIRST_FORM = {
    "decimals": None,
    "prefix": "",
    "suffix": "",
    "plus": False,
    "stars": False,
    "show": "value",
    "beside": "none",
    "below": "none",
    "parts": (),
    "join": None,
}

# LaTeX that would break the table around it: a line end, an unescaped mark, or a table's own commands.
_BAD_TEX = re.compile(
    r"\\\\|[\r\n]|(?<!\\)[%#&]"
    r"|\\(?:toprule|midrule|bottomrule|cmidrule|hline|cline|addlinespace|multicolumn|multirow|makecell|tabularnewline)"
    r"(?![A-Za-z])"
    r"|\\begin\s*\{(?:tabular[xy*]?|longtable|table\*?|sidewaystable|threeparttable)\}"
)
_BAD_TEX_WORDS = "an unescaped %, # or &, a line break, \\\\ or table LaTeX"


class Layout(types.SimpleNamespace):
    """A piece of a table's layout: `maker`, the function that made it, and that function's arguments."""


@dataclasses.dataclass(frozen=True)
class PlainTable:
    """A table before any LaTeX, checked by plain_table(): `cells`, one dict per number or text in the layout's order,
    and the layout: the tabular's column types, the table's own headings (or None) and its panels."""

    cells: list
    column_types: list
    headings: Layout | None
    stub: tuple
    panels: list


@dataclasses.dataclass(frozen=True)
class PlainTableStyle:
    """The paper's table style: the writer's own style, and this file's settings without their table_ prefix."""

    writer: object
    numbers_folder: Path | None
    below_size: str
    row_gap: str
    interval_units: bool


# -- the layout -------------------------------------------------------------------------------------------------------


def layout_form(
    *,
    decimals=None,
    prefix=None,
    suffix=None,
    plus=None,
    stars=None,
    show=None,
    beside=None,
    below=None,
    parts=None,
    join=None,
):
    """How a cell prints. A field left out comes from the wider form: the table's, the panel's, the column's, the
    row's, then the row's form for that column.

    decimals: for the value, its SE and its interval. prefix, suffix: plain text around the digits ("$", "k"), on an
    interval's bounds only when table_interval_units is true.
    plus: a + on a positive value. stars: the value's stars, from its p-value. show: "value", or "se", "interval" or
    "p" for a column of its own. beside, below: "se", "interval", "p" or "none", after the value in its cell or on the
    line under it. parts: the keys of a cell's numbers in order, or "none" for one number. join: "arrow", "comma" or
    "slash", between the parts."""
    if show == "p" and decimals is not None:
        raise ValueError("layout_form: a p-value has the decimals of table_p_decimals; leave out decimals")
    return _make_piece(
        "layout_form",
        decimals=decimals,
        prefix=prefix,
        suffix=suffix,
        plus=plus,
        stars=stars,
        show=show,
        beside=beside,
        below=below,
        parts=parts,
        join=join,
    )


def layout_column(key, label, *, form=None, align=None, width=None):
    """A column and its heading. label: LaTeX, or a list of lines. align: "l", "c" (the default) or "r". width: a
    LaTeX length, for a column of paragraphs aligned at the left."""
    if align is not None and width is not None:
        raise ValueError("layout_column: a column with a width is aligned at the left; leave out align")
    return _make_piece("layout_column", key=key, label=label, form=form, align=align, width=width)


def layout_group(label, columns, *, key=None):
    """A heading over columns or groups, with a rule under it. With a key, one cell may span the group's columns.
    Without a label (None) it only gives its columns that key."""
    return _make_piece("layout_group", label=label, columns=columns, key=key)


def layout_row(key, label, *, form=None, forms=None, indent=None, font=None, above=None, blank=None):
    """A row and its label, LaTeX or a list of lines. forms: a form for single columns or groups in which the row has a
    cell, by key. font: "italic" or "bold". above: "space" or "line". blank: the keys of the columns or groups the row
    leaves empty."""
    return _make_piece(
        "layout_row", key=key, label=label, form=form, forms=forms, indent=indent, font=font, above=above, blank=blank
    )


def layout_panel(key, title, rows, *, columns=None, stub=None, form=None, font=None, above=None):
    """A panel: its title across the table, then its rows (none for a title over further panels). columns, stub: the
    panel's own headings; without them the headings printed last apply. font: "italic" (the default), "bold" or
    "none", for the title. above: "space", "line" or "none"."""
    if stub is not None and columns is None:
        raise ValueError("layout_panel: a stub is part of a panel's own headings; give columns too")
    return _make_piece(
        "layout_panel",
        key=key,
        title=title,
        rows=rows,
        columns=columns,
        stub=stub,
        form=form,
        font=font,
        above=above,
    )


def _make_piece(maker, **arguments):
    """The piece of the layout that the function `maker` returns, each argument checked."""
    return Layout(maker=maker, **{name: _check_argument(maker, name, value) for name, value in arguments.items()})


def _is_text(x):
    """Whether x is text with a character in it."""
    return isinstance(x, str) and x != ""


def _is_list(x, *makers):
    """Whether x is a list of the pieces that these functions make, or of text when none is given."""
    if not isinstance(x, (list, tuple)):
        return False
    return all(isinstance(item, Layout) and item.maker in makers if makers else isinstance(item, str) for item in x)


def _is_form(x):
    """Whether x is made by layout_form()."""
    return _is_list([x], "layout_form")


# For each argument: whether a value fits it, and what it has to be, in words.
_ARGUMENTS = {
    **dict.fromkeys(("key", "width", "stub_width"), (_is_text, "text")),
    **dict.fromkeys(("prefix", "suffix"), (lambda x: isinstance(x, str), "text")),
    **dict.fromkeys(("plus", "stars", "indent"), (lambda x: isinstance(x, bool), "true or false")),
    "decimals": (
        lambda x: isinstance(x, numbers.Real) and not isinstance(x, bool) and 0 <= x <= MAX_DECIMALS and x % 1 == 0,
        f"a whole number from 0 to {MAX_DECIMALS}",
    ),
    "title": (lambda x: isinstance(x, str), "one piece of LaTeX"),
    **dict.fromkeys(("label", "stub"), (lambda x: isinstance(x, str) or _is_list(x), "LaTeX, or a list of lines")),
    **dict.fromkeys(("parts", "blank"), (lambda x: _is_text(x) or (_is_list(x) and all(x)), "keys")),
    "form": (_is_form, "made by layout_form()"),
    "forms": (
        lambda x: isinstance(x, dict) and all(_is_text(key) and _is_form(form) for key, form in x.items()),
        "made by layout_form(), each named by a column's or a group's key",
    ),
    "columns": (
        lambda x: _is_list(x, "layout_column", "layout_group") and len(x) > 0,
        "a list made by layout_column() and layout_group(), with one or more in it",
    ),
    "rows": (lambda x: _is_list(x, "layout_row"), "a list made by layout_row()"),
    "panels": (lambda x: _is_list(x, "layout_panel"), "a list made by layout_panel()"),
}
_CHOICES = {
    "show": ("value", "se", "interval", "p"),
    "beside": ("se", "interval", "p", "none"),
    "below": ("se", "interval", "p", "none"),
    "join": tuple(_JOINS),
    "align": ("l", "c", "r"),
    "font": ("italic", "bold"),
    "above": ("space", "line"),
}
_NEEDED = {("layout_column", "key"), ("layout_row", "key"), ("layout_panel", "key"), ("layout_group", "columns")}


def _check_argument(maker, name, value):
    """An argument of the function `maker`, checked: labels and stubs as lines, lists of keys as tuples, decimals as an
    int whatever its type was, and None for an argument that isn't set."""
    if name in _CHOICES:
        choices = _CHOICES[name] + (("none",) if maker == "layout_panel" else ())
        fits, what = choices.__contains__, "one of " + ", ".join(choices)
    else:
        fits, what = _ARGUMENTS[name]
    if value is None and (maker, name) not in _NEEDED:
        return {"label": (), "title": ""}.get(name)
    if not fits(value):
        raise ValueError(f"{maker}: {name} has to be {what}" + (f', not "{value}"' if isinstance(value, str) else ""))
    if name in ("label", "stub", "title"):
        lines = (value,) if isinstance(value, str) else tuple(value)
        for line in lines:
            if _BAD_TEX.search(line):
                raise ValueError(
                    f'{maker}: {name} "{line}" has {_BAD_TEX_WORDS}; escape plain text with tex_text() or '
                    "table_label(), and give several lines as a list"
                )
        return value if name == "title" else lines if any(lines) else ()
    if name in ("parts", "blank"):
        keys = () if name == "parts" and value == "none" else (value,) if isinstance(value, str) else tuple(value)
        for key in _list_repeats(keys):
            raise ValueError(f'{maker}: {name} has the key "{key}" twice')
        return keys
    return int(value) if name == "decimals" else value


# -- the plain table --------------------------------------------------------------------------------------------------


def plain_table(cells, *, columns=None, rows=None, panels=None, stub=None, stub_width=None, form=None):
    """A table before any LaTeX: its numbers and its layout, checked against each other.

    cells: one row per number or text, as a pandas data frame, a list of dicts, or a list of either. Its columns:
    row and column (keys of the layout, required), panel and part (keys, where the layout has them), value, std_error,
    p_value, interval_low and interval_high (in the unit the table prints), text (plain) and tex (LaTeX).
    columns: the headings, unless the first panel has its own. rows or panels: the rows. stub: the heading of the
    label column. stub_width: a LaTeX length for that column. form: how every cell prints unless a narrower form says
    otherwise. An error names each place where the numbers and the layout disagree."""
    given = _make_piece(
        "plain_table", columns=columns, rows=rows, panels=panels, stub=stub, stub_width=stub_width, form=form
    )
    headings = _read_headings(given.columns) if given.columns else None
    panels = _lay_out_panels(given, headings)
    column_types = _read_column_types(headings, panels)
    filed = _file_cells(_read_cells(cells), panels)
    _check_coverage(filed, panels)
    _check_form_keys(filed, panels)
    for panel in panels:
        panel.rows = [
            Layout(**vars(row), places=_list_places(panel, row, filed[panel.key, row.key], form)) for row in panel.rows
        ]
    places = [place for panel in panels for row in panel.rows for place in row.places]
    _check_forms(places)
    return PlainTable(
        cells=[cell for place in places for cell in place.cells],
        column_types=["p{" + stub_width + "}" if stub_width else "l", *column_types],
        headings=headings,
        stub=given.stub or (),
        panels=panels,
    )


def _refuse(fault, places):
    """Raises an error that names the fault and the places that have it, unless there are none."""
    if places:
        more = f"; and {len(places) - MAX_PLACES} more" if len(places) > MAX_PLACES else ""
        raise ValueError(f"plain_table: {fault}: {'; '.join(places[:MAX_PLACES])}{more}")


def _refuse_each(faults, names):
    """Raises an error for the first fault in `faults`, one text or None for each name in `names`, with every name
    that has it."""
    for fault in dict.fromkeys(faults):
        if fault is not None:
            _refuse(fault, [name for name, other in zip(names, faults) if other == fault])


def _name_place(*keys):
    """A place in words, from its panel, row, column and part, None for those it lacks: row "wage", column "later"."""
    return ", ".join(f'{name} "{key}"' for name, key in zip(_KEYS, keys) if key is not None)


def _name_cell(cell):
    """A cell's place in words."""
    return _name_place(*(cell[key] for key in _KEYS))


def _list_repeats(keys):
    """The keys given more than once, each once."""
    return [key for key in dict.fromkeys(keys) if list(keys).count(key) > 1]


def _lay_out_panels(given, headings):
    """The layout's panels, each with its headings (`headings`, its own or those printed last), whether they are its
    own (`own`), its stub and the space above it. given: plain_table()'s arguments. headings: the table's own, or None.
    A table without panels is one panel without a key or title."""
    if bool(given.rows) == bool(given.panels):
        raise ValueError("plain_table: give the table's rows or its panels, one of the two")
    panels = given.panels or [
        Layout(key=None, title="", rows=given.rows, columns=None, stub=None, form=None, font="none", above=None)
    ]
    if (given.columns is None) == (panels[0].columns is None):
        raise ValueError("plain_table: give columns to the table or to its first panel, one of the two")
    _refuse("a panel's key given twice", [_name_place(key) for key in _list_repeats([p.key for p in panels])])
    laid_out = []
    for before, panel in zip([None, *panels], panels):
        headings = _read_headings(panel.columns) if panel.columns else headings
        settled = {
            "headings": headings,
            "own": panel.columns is not None,
            "stub": given.stub if panel.stub is None else panel.stub,
            "above": _choose_space(panel, before),
        }
        laid_out.append(Layout(**{**vars(panel), **settled}))
    _check_rows(laid_out)
    return laid_out


def _choose_space(panel, before):
    """What is above a panel's title: "space", "line" or "none". before: the panel above it, or None."""
    if panel.above is not None:
        return panel.above
    if before is None or not before.rows:
        return "none"
    return "line" if panel.columns else "space"


def _read_headings(pieces):
    """One set of headings from its columns and groups. columns: every column from left to right. spans: the positions
    each key covers, counted from 0. group_keys: the keys that are a group's. bands: each group with a label, with its
    first and last position and the number of its line above the columns' own headings."""
    columns, keys, bands = [], [], []

    def add(piece):
        """Adds a column or a group, and returns how many heading lines its columns have above them."""
        first, line = len(columns), 0
        if piece.maker == "layout_column":
            columns.append(piece)
        else:
            # a group without a label prints no heading, so it takes no line
            line = max([add(inner) for inner in piece.columns]) + (1 if piece.label else 0)
        if piece.maker == "layout_group" and piece.label:
            bands.append(Layout(label=piece.label, first=first, last=len(columns) - 1, line=line))
        if piece.key is not None:
            keys.append((piece.key, range(first, len(columns)), piece.maker == "layout_group"))
        return line

    for piece in pieces:
        add(piece)
    repeats = _list_repeats([key for key, _, _ in keys])
    _refuse("a key given twice in one set of headings", [_name_place(None, None, key) for key in repeats])
    return Layout(
        columns=columns,
        bands=bands,
        spans={key: positions for key, positions, _ in keys},
        group_keys={key for key, _, is_group in keys if is_group},
    )


def _check_rows(panels):
    """Refuses a row's key given twice in a panel, and a key in a row's forms or blank that its headings lack."""
    repeats, unknown = [], []
    for panel in panels:
        repeats += [_name_place(panel.key, key) for key in _list_repeats([row.key for row in panel.rows])]
        for row in panel.rows:
            named = [*(row.forms or ()), *(row.blank or ())]
            unknown += [_name_place(panel.key, row.key, key) for key in named if key not in panel.headings.spans]
    _refuse("a row's key given twice", repeats)
    _refuse("forms or blank has a key that no column or group of the row's headings has", unknown)


def _read_column_types(headings, panels):
    """The tabular's type for each data column: the table's own headings (or None) set it, then the widest panel's.
    Refuses a panel whose column sets another."""

    def name_type(column):
        """A column's type in a tabular: a letter, or p{...} for a width."""
        return "p{" + column.width + "}" if column.width else column.align or "c"

    widest = max((panel.headings.columns for panel in panels), key=len)
    first = headings.columns if headings else widest
    types_of = [name_type(column) for column in first + widest[len(first) :]]
    _refuse(
        "a column's align or width differs from the one the table has there",
        [
            _name_place(panel.key, None, column.key)
            for panel in panels
            if panel.own
            for column, settled in zip(panel.headings.columns, types_of)
            if (column.align or column.width) and name_type(column) != settled
        ],
    )
    return types_of


def _read_cells(cells):
    """The plain table's rows as dicts that have every column: text for the keys and words, floats for the numbers,
    None for a missing value. Refuses what a row can't have, whatever the layout."""
    pairs = [{name: _read_value(name, row.get(name)) for name in _COLUMNS} for row in _list_rows(cells)]
    read = [{name: value for name, (value, _) in pair.items()} for pair in pairs]
    numbered = [f"cell {k}" for k in range(1, len(read) + 1)]
    named = [_name_cell(cell) for cell in read]
    for name in _COLUMNS:
        _refuse_each([pair[name][1] for pair in pairs], numbered if name in _KEYS else named)
    for fault, has_fault in _CELL_FAULTS.items():
        _refuse(fault, [_name_cell(cell) for cell in read if has_fault(cell)])
    return read


def _list_rows(cells):
    """The rows of a pandas data frame, a list of dicts or a list of either, as dicts, their column names checked."""
    if hasattr(cells, "itertuples"):  # a pandas data frame, recognised without importing pandas
        names = _check_names(cells.columns)
        return [dict(zip(names, values)) for values in cells.itertuples(index=False, name=None)]
    if isinstance(cells, dict):
        return [dict(zip(_check_names(cells), cells.values()))]
    if isinstance(cells, (list, tuple)):
        return [row for item in cells for row in _list_rows(item)]
    raise TypeError("plain_table: cells has to be a data frame, or a list of them")


def _check_names(names):
    """The names of a data frame's columns as a list; refuses one that a plain table hasn't, and one given twice."""
    names = list(names)
    unknown = [str(name) for name in names if name not in _COLUMNS]
    if unknown:
        raise ValueError(f"plain_table: cells has no column named {', '.join(unknown)}; it has {', '.join(_COLUMNS)}")
    for name in _list_repeats(names):
        raise ValueError(f"plain_table: cells has the column {name} twice")
    return names


def _is_missing(x):
    """Whether x is None, a NaN of any float type, or pandas' NA or NaT (recognised without importing pandas)."""
    return type(x).__name__ in ("NoneType", "NAType", "NaTType") or (isinstance(x, numbers.Real) and bool(x != x))


def _read_value(name, x):
    """One value of the column `name` as (the value, what is wrong with it), None for a missing value or no fault."""
    if _is_missing(x) or (name in _WORDS and isinstance(x, str) and x == ""):
        return None, f"{name}: a missing key" if name in ("row", "column") else None
    if name not in _NUMBERS:
        return (str(x), None) if isinstance(x, str) else (None, f"{name}: not text")
    if isinstance(x, str):
        return None, f"{name}: text, not a number"
    if type(x).__name__ in ("bool", "bool_"):  # numpy's own too
        return None, f"{name}: true or false, not a number"
    if not isinstance(x, numbers.Real):
        return None, f"{name}: not a number"
    if math.isinf(x):
        return None, f"{name}: an infinite value"
    return float(x) + 0.0, None  # adding 0 turns a negative zero into zero, so the saved numbers have no -0


def _list_given(cell):
    """The number columns in which a cell has a value."""
    return [name for name in _NUMBERS if cell[name] is not None]


# What a cell can't have, whatever its form.
_CELL_FAULTS = {
    "an interval with one bound": lambda cell: (cell["interval_low"] is None) != (cell["interval_high"] is None),
    "an interval with its low bound above its high bound": lambda cell: (
        cell["interval_low"] is not None and cell["interval_low"] > cell["interval_high"]
    ),
    "a negative std_error": lambda cell: (cell["std_error"] or 0) < 0,
    "a p_value outside 0 to 1": lambda cell: not 0 <= (cell["p_value"] or 0) <= 1,
    "both text and tex": lambda cell: cell["text"] is not None and cell["tex"] is not None,
    "a number and a text in one cell": lambda cell: (
        (cell["text"] or cell["tex"]) is not None and len(_list_given(cell)) > 0
    ),
    "a line break in text": lambda cell: re.search(r"[\r\n]", cell["text"] or "") is not None,
    f"tex has {_BAD_TEX_WORDS}": lambda cell: _BAD_TEX.search(cell["tex"] or "") is not None,
}


def _file_cells(cells, panels):
    """The cells of each row, by panel and row key. Refuses a cell whose keys the layout lacks, and two cells with the
    same keys."""
    headings = {panel.key: panel.headings for panel in panels}
    filed = {(panel.key, row.key): [] for panel in panels for row in panel.rows}
    _refuse("a cell's panel is not in the layout", [_name_cell(c) for c in cells if c["panel"] not in headings])
    _refuse("a cell's row is not in the layout", [_name_cell(c) for c in cells if (c["panel"], c["row"]) not in filed])
    _refuse(
        "a cell's column is not in the layout",
        [_name_cell(c) for c in cells if c["column"] not in headings[c["panel"]].spans],
    )
    _refuse("two cells for one place", _list_repeats([_name_cell(c) for c in cells]))
    for c in cells:
        filed[c["panel"], c["row"]].append(c)
    return filed


def _check_coverage(filed, panels):
    """Refuses a place under two cells, a place with a cell that its row leaves blank, and a place with neither."""
    grid = []
    for panel in panels:
        spans = panel.headings.spans
        for row in panel.rows:
            covered = [k for key in dict.fromkeys(c["column"] for c in filed[panel.key, row.key]) for k in spans[key]]
            blank = {k for key in row.blank or () for k in spans[key]}
            for k, column in enumerate(panel.headings.columns):
                grid.append((_name_place(panel.key, row.key, column.key), covered.count(k), k in blank))
    _refuse("a spanning cell over a place that has another cell", [place for place, count, _ in grid if count > 1])
    _refuse("a cell at a place its row leaves blank", [place for place, count, blank in grid if count and blank])
    _refuse("a place in the layout with no cell", [place for place, count, blank in grid if not count and not blank])


def _check_form_keys(filed, panels):
    """Refuses a key in a row's forms at which the row has no cell, since that form would change no number."""
    split, idle = [], []
    for panel in panels:
        spans = panel.headings.spans
        for row in panel.rows:
            given = {cell["column"] for cell in filed[panel.key, row.key]}
            for key in [key for key in row.forms or () if key not in given]:
                inside = any(set(spans[other]) <= set(spans[key]) for other in given)
                unused = split if inside and key in panel.headings.group_keys else idle
                unused.append(_name_place(panel.key, row.key, key))
    _refuse(
        "forms has a group's key, but no cell of the row spans the group (name the group's columns instead)",
        split,
    )
    _refuse("forms has a key at which the row has no cell of its own", idle)


def _list_places(panel, row, cells, table_form):
    """A row's places from left to right. Each has its first position, its number of columns, whether it spans a group,
    its form, and its cells in the order of the form's parts."""
    places = []
    for key, positions in panel.headings.spans.items():
        here = [cell for cell in cells if cell["column"] == key]
        if not here:
            continue
        is_group = key in panel.headings.group_keys
        column_form = None if is_group else panel.headings.columns[positions[0]].form
        form = _settle_form(table_form, panel.form, column_form, row.form, (row.forms or {}).get(key))
        order = {part: k for k, part in enumerate(form.parts)}
        here.sort(key=lambda cell: order.get(cell["part"], len(order)))
        places.append(Layout(first=positions[0], count=len(positions), is_group=is_group, form=form, cells=here))
    return places


def _settle_form(*forms):
    """One form with every field, from the widest to the narrowest form, each of them a form or None. Every cell has at
    least one part: the part None, when the forms name none."""
    settled = dict(_FIRST_FORM)
    for form in forms:
        if form is not None:
            settled.update({name: value for name, value in vars(form).items() if value is not None})
    if settled["show"] != "value":
        settled.update(stars=False, beside="none", below="none")
    settled["parts"] = settled["parts"] or (None,)
    return Layout(**settled)


def _check_forms(places):
    """Refuses a form with parts that can't print, a cell whose part its form lacks or a part without a cell, and a
    cell whose numbers aren't those its form prints."""
    keys = [[place.cells[0][name] for name in ("panel", "row", "column")] for place in places]
    several = [(_name_place(*key), place.form) for key, place in zip(keys, places) if place.form.parts != (None,)]
    _refuse(
        "a form with parts has a beside or below other than none",
        [name for name, form in several if (form.beside, form.below) != ("none", "none")],
    )
    _refuse("a form with parts has no join", [name for name, form in several if form.join is None])
    cells = [(cell, place.form) for place in places for cell in place.cells]
    unknown = [cell for cell, form in cells if cell["part"] not in form.parts]
    _refuse(
        "a cell's part is not in its form (give the part, or parts=\"none\" in the row's form)",
        [_name_cell(cell) for cell in unknown if cell["part"] is None],
    )
    _refuse("a cell's part is not in its form", [_name_cell(cell) for cell in unknown])
    _refuse(
        "a place in the layout with no cell",
        [
            _name_place(*key, part)
            for key, place in zip(keys, places)
            for part in place.form.parts
            if part not in [cell["part"] for cell in place.cells]
        ],
    )
    _refuse_each([_find_misfit(cell, form) for cell, form in cells], [_name_cell(cell) for cell, _ in cells])


def _find_misfit(cell, form):
    """How a cell's numbers differ from those its form prints, in words, or None. A cell without numbers fits any."""
    given = _list_given(cell)
    if not given:
        return None
    if form.show == "value" and "value" not in given:
        return "a cell with no value has " + " and ".join(given)
    used = _PRINTS[form.show] + _PRINTS[form.beside] + _PRINTS[form.below] + (("p_value",) if form.stars else ())
    lacking = [name for name in _NUMBERS if name in used and name not in given]
    if lacking:
        lacked = " and ".join(lacking)
        return f"a cell has no {lacked}, which its form prints or uses (a row or column without says so in its form)"
    unused = [name for name in given if name not in used]
    return "a cell's form doesn't print or use its " + " and ".join(unused) if unused else None


# -- the style --------------------------------------------------------------------------------------------------------

# This file's settings that aren't text alone: their types, and what each has to be, in words.
_STYLE_TYPES = {"numbers_folder": ((str, Path), "text"), "interval_units": (bool, "true or false")}


def plain_table_style(param, param_path, **overrides):
    """The paper's table style for write_plain_table(), read through the driver's param() and param_path().

    Further arguments override a setting for one table by its name without table_: size="scriptsize", row_gap="2pt",
    interval_units=True, or numbers_folder, a path ("" writes no numbers). The settings of the legend and the notes
    can't be overridden, since both are one command for the whole paper."""
    shared = [name for name in overrides if name.startswith(("star_", "notes_")) or name == "p_leading_zero"]
    if shared:
        raise ValueError(
            f"plain_table_style: {', '.join(shared)} can't change for one table: \\starlegend and \\tabnotes are the "
            "same under every table of the paper; change the setting in analysis/params.yml"
        )
    own = {}
    for setting in PLAIN_TABLE_SETTINGS:
        field = setting.removeprefix("table_")
        if field in overrides:
            own[field] = overrides.pop(field)
        elif field == "numbers_folder" and param(setting) != "":  # "" is no folder; param_path() gives the project's
            own[field] = param_path(setting)
        else:
            own[field] = param(setting)
        fits, what = _STYLE_TYPES.get(field, (str, "text"))
        if not isinstance(own[field], fits):
            raise ValueError(f"plain_table_style: {setting} has to be {what}")
    if not re.fullmatch("[A-Za-z]*", own["below_size"]):
        raise ValueError("plain_table_style: table_below_size has to be a size name without the backslash")
    own["numbers_folder"] = Path(own["numbers_folder"]) if own["numbers_folder"] != "" else None
    return PlainTableStyle(writer=tex_tables.table_style(param, **overrides), **own)


# -- the files --------------------------------------------------------------------------------------------------------


def write_plain_table(table, path, style, made_by=None):
    """Write a table (LaTeX) at `path`, its numbers in the style's numbers folder under the same name (CSV), and
    table_commands.tex, with \\tabnotes and \\starlegend, beside the table; returns the path.

    table: what plain_table() returns. style: what plain_table_style() returns. made_by: the script the table's first
    line names, by default the one that is running. Another file under the name of the numbers or of the commands is
    never replaced: the error names it, and no file is written."""
    if not isinstance(table, PlainTable):
        raise TypeError("write_plain_table: table has to be what plain_table() returns")
    if not isinstance(style, PlainTableStyle):
        raise TypeError("write_plain_table: style has to be what plain_table_style() returns")
    path = Path(path)
    commands = path.with_name(COMMANDS_FILE)
    if path == commands:
        raise ValueError(
            f"write_plain_table: {COMMANDS_FILE} is the name of the file with \\tabnotes and \\starlegend; give the "
            "table another name"
        )
    numbers = None if style.numbers_folder is None else style.numbers_folder / (path.stem + ".csv")
    if numbers is not None:
        _refuse_other_file(numbers, ",".join(_COLUMNS), "a table's plain numbers")
    _refuse_other_file(commands, COMMANDS_FIRST_LINE, "the file with \\tabnotes and \\starlegend")
    tex_tables.write_tex(_format_table(table, style), path, made_by=made_by)
    if numbers is not None:
        _write_text(_format_numbers(table.cells), numbers)
    text = _format_commands(style.writer)
    # Unchanged, the file is left alone: other scripts and LaTeX may be reading it.
    if not commands.is_file() or commands.read_bytes() != text.encode("utf-8"):
        _write_text(text, commands)
    return path


def _refuse_other_file(path, first_line, what):
    """Raises an error when the file at `path` isn't `what`, a file of write_plain_table(), whose first line is
    `first_line`. An empty file may be replaced."""
    if not path.exists():
        return
    with open(path, encoding="utf-8", errors="replace") as file:
        found = file.readline()
    if found and found.rstrip("\n") != first_line:
        raise ValueError(
            f"write_plain_table: {path} is another file, not {what}; move or rename it, then run the script again"
        )


def _write_text(text, path):
    """Write a file whole (UTF-8, \\n line ends) under another name, then rename it, so no reader sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        partial.write_bytes(text.encode("utf-8"))
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _format_numbers(cells):
    """The plain table as CSV text: 15 significant digits, a missing value as an empty field."""

    def write_field(value):
        """One field, in quotes only when it has a comma, a quote or a line break."""
        text = "" if value is None else value if isinstance(value, str) else "%.15g" % value
        return '"' + text.replace('"', '""') + '"' if re.search('[",\r\n]', text) else text

    rows = [_COLUMNS, *([cell[name] for name in _COLUMNS] for cell in cells)]
    return "".join(",".join(write_field(value) for value in row) + "\n" for row in rows)


def _format_commands(writer):
    """The text of table_commands.tex, from the writer's style."""
    size = f"\\{writer.notes_size} " if writer.notes_size else ""
    lead = f"{writer.notes_lead} " if writer.notes_lead else ""
    return (
        f"{COMMANDS_FIRST_LINE}\n"
        f"\\newcommand{{\\tabnotes}}[1]{{\\par\\vspace{{{writer.notes_skip}}}"
        f"\\begin{{minipage}}{{{writer.notes_width}}}{size}{lead}#1\\end{{minipage}}}}\n"
        f"\\newcommand{{\\starlegend}}{{{tex_tables.star_legend(writer)}}}\n"
    )


# -- the table's LaTeX ------------------------------------------------------------------------------------------------


def _format_table(table, style):
    """The table's file after its first line: the star rule as a comment when a cell can have a star, then the tabular."""
    count = len(table.column_types) - 1
    rows = _format_headings(table.headings, table.stub, table.column_types) if table.headings else []
    for panel in table.panels:
        rows += _RULES[panel.above]
        if panel.title:
            title = _FONTS[panel.font or "italic"] % panel.title
            rows.append(tex_tables.table_row([f"\\multicolumn{{{count + 1}}}{{l}}{{{title}}}"]))
        rows += _format_headings(panel.headings, panel.stub or (), table.column_types) if panel.own else []
        for row in panel.rows:
            rows += _RULES[row.above or "none"] + _format_row(row, count, style)
    # The legend is in the manuscript's notes, so the writer gets a style without stars and adds none.
    without_stars = dataclasses.replace(style.writer, star_thresholds=(), star_markers=())
    text = tex_tables.tex_table("".join(table.column_types), [_shield_start(row) for row in rows], without_stars)
    places = [place for panel in table.panels for row in panel.rows for place in row.places]
    # Also when no p-value is low enough for a star today: under another rule, the table could have one.
    can_have_stars = any(place.form.stars and cell["p_value"] is not None for place in places for cell in place.cells)
    return (_describe_stars(style.writer) if can_have_stars else "") + text


def _describe_stars(writer):
    """The star rule as a comment line, from the legend: % Stars: * p<0.10, ** p<0.05, or % Stars: none."""
    legend = tex_tables.star_legend(writer).removesuffix(".")
    return "% Stars: " + (legend.replace("$^{", "").replace("}p", " p").replace("$", "") or "none") + "\n"


def _shield_start(line):
    """A line of a table or of a heading, with a [ or * at its start in braces: LaTeX would read either as an argument
    of the line end or the rule before it."""
    return re.sub(r"^(\s*)([\[*])", r"\1{\2}", line)


def _stack_lines(lines, align):
    """A heading's lines above each other, aligned at the bottom: a small tabular of one column."""
    if len(lines) < 2:
        return "".join(lines)
    stacked = "\\\\".join(_shield_start(line) for line in lines)
    return f"\\begin{{tabular}}[b]{{@{{}}{align}@{{}}}}{stacked}\\end{{tabular}}"


def _format_headings(headings, stub, column_types):
    """The table lines of one set of headings and the rule under them; a line without a heading is left out, and
    without any heading the rule is too."""
    count = len(column_types) - 1
    rows = []
    for line in range(max([band.line for band in headings.bands], default=0), 0, -1):
        groups = [(_stack_lines(b.label, "c"), b.first, b.last) for b in headings.bands if b.line == line]
        rows += tex_tables.header_band(groups, list(range(count))) if groups else []
    aligned = ["l" if name.startswith("p") else name for name in column_types]
    cells = [_stack_lines(stub, "l")]
    cells += [_stack_lines(column.label, align) for column, align in zip(headings.columns, aligned[1:])]
    if any(cells):
        rows.append(tex_tables.table_row(cells + [""] * (count + 1 - len(cells))))
    return rows + ["\\midrule"] if rows else []


def _format_row(row, count, style):
    """The table lines of a row: its numbers, the line under them, then the further lines of its label. A line after
    the first is left out when it is empty."""
    font = _FONTS[row.font or "none"]
    label = [("\\quad " if row.indent else "") + font % line if line else "" for line in row.label] or [""]
    size = f"{{\\{style.below_size} %s}}" if style.below_size else "%s"
    printed = [_format_place(place, style) for place in row.places]
    numbers_line = [font % text if text else "" for text, _ in printed]
    line_under = [size % (font % text) if text else "" for _, text in printed]
    rows = [_join_line(label[0], row.places, numbers_line, count)]
    if any(line_under) or any(label[1:2]):
        rows.append(_join_line("".join(label[1:2]), row.places, line_under, count))
    rows += [_join_line(line, [], [], count) for line in label[2:] if line]
    if len(rows) > 1 and style.row_gap:
        rows[-1] += f"[{style.row_gap}]"
    return rows


def _join_line(label, places, texts, count):
    """One table line: the label, then each place's text at its column, across a group's columns for a spanning cell;
    the other columns are empty."""
    cells = [""] * count
    dropped = set()
    for place, text in zip(places, texts):
        cells[place.first] = f"\\multicolumn{{{place.count}}}{{c}}{{{text}}}" if place.is_group and text else text
        dropped.update(range(place.first + 1, place.first + place.count) if text else ())
    return tex_tables.table_row([label, *(cell for k, cell in enumerate(cells) if k not in dropped)])


def _format_place(place, style):
    """What a place prints, as (in its cell, on the line under it), its parts joined."""
    printed = [_format_cell(cell, place.form, style) for cell in place.cells]
    return _JOINS.get(place.form.join, "").join(text for text, _ in printed), printed[0][1]


def _format_cell(cell, form, style):
    """What one cell prints, as (in the cell, on the line under it). A cell without a number or a text isn't available
    and prints the style's missing marker."""
    if cell["tex"] is not None:
        return cell["tex"], ""
    if cell["text"] is not None:
        return tex_tables.tex_text(cell["text"]), ""
    if not _list_given(cell):
        return tex_tables.tex_number(None, style.writer), ""
    printed = _format_number(cell, form.show, form, style)
    if form.stars:
        printed += tex_tables.star_marker(cell["p_value"], style.writer)
    beside, below = (_format_extra(cell, what, form, style) for what in (form.beside, form.below))
    return f"{printed} {beside}" if beside else printed, below


def _format_extra(cell, what, form, style):
    """What is beside or below a value: its SE, interval or p-value, the p-value in the SE's brackets."""
    text = _format_number(cell, what, form, style)
    opening, closing = style.writer.se_brackets
    return opening + text + closing if what == "p" else text


def _format_number(cell, what, form, style):
    """A cell's "value", "se", "interval" or "p" as LaTeX, the SE in its brackets; empty for "none"."""
    writer = style.writer
    if what == "none":
        return ""
    if what == "p":
        return tex_tables.p_cell(cell["p_value"], writer)
    prefix, suffix = tex_tables.tex_text(form.prefix), tex_tables.tex_text(form.suffix)
    if what == "interval":
        low, high = cell["interval_low"], cell["interval_high"]
        if not style.interval_units or prefix + suffix == "":
            return tex_tables.interval_cell(low, high, writer, decimals=form.decimals)
        _require_interval_units()
        return tex_tables.interval_cell(low, high, writer, decimals=form.decimals, prefix=prefix, suffix=suffix)
    if what == "value":
        return tex_tables.tex_number(cell["value"], writer, form.decimals, form.plus, prefix, suffix)
    size = tex_tables.tex_number(cell["std_error"], writer, form.decimals, prefix=prefix, suffix=suffix)
    return writer.se_brackets[0] + size + writer.se_brackets[1]


def _require_interval_units():
    """Raises an error when the project's table writer is from before interval_cell() took a prefix and a suffix."""
    if not {"prefix", "suffix"} <= set(inspect.signature(tex_tables.interval_cell).parameters):
        raise TypeError(
            "write_plain_table: interval_cell() in the project's table writer takes no prefix and suffix, which "
            "table_interval_units needs to print a unit on an interval's bounds; copy interval_cell() into it from "
            "research-kit's templates/tables/tex_tables.py"
        )
