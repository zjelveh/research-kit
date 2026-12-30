"""What a replicator can't follow in a package's files (release reader spec 3.4, 3.5), on invented files: the bytes a
package gets, and what stays."""
import time

import pytest

import code_rules
import release_comments as comments
from code_scan import lines_of
from kitlib import PLUGIN_ROOT, KitError
from references import Reader

READER = Reader()
R = """# Draws the monthly counts (D-012). Reads data/counts.csv.
# D-013 sets the window.
window <- 6 # months in the window (D-014, docs/specs/2031-03-02-window.md)
cat("The counts of D-015\\n")
x <- "docs/specs/2031-03-02-window.md"
#' Fit the model (D-016).
fit <- function(d) d # approved in June
"""
PY = """\"\"\"Draws the monthly counts (D-012).

D-013 sets the window.
\"\"\"
WINDOW = 6  # months in the window (D-014)


def fit(d):
    \"\"\"The model (docs/specs/window.md §3), on the counts (D-016).\"\"\"
    print(f"by {d} (D-015)")
    return d
"""
YML = """# Months in the window (D-014)
window: 6
# D-013
share: 0.5  # of the counts (D-012)
why: 'as D-015 has it'
memo: 'docs/window.md'
files: ['docs/a.csv', "state/b.csv"]
plain: docs/window.md
note: 'see docs/window.md for it'
"""


def read(rel, text, reader=READER):
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    return comments.read_file(rel, data, reader)


def test_an_r_file_loses_its_brackets_and_what_stays_is_listed():
    out = read("a.R", R)
    new = out.data.decode().split("\n")
    assert new[0] == "# Draws the monthly counts. Reads data/counts.csv."
    assert new[2] == "window <- 6 # months in the window"
    assert len(new) == len(R.split("\n")) and out.brackets == 2 and [n for n, *_ in out.changed] == [1, 3]
    assert out.comments == [(2, "D-013"), (6, "D-016")]             # a help comment's stays, in brackets too
    assert out.printed == [(4, "D-015")]                            # the path alone is a file the code reads
    assert out.history == [(7, "approved")]


def test_a_python_file_loses_its_brackets_in_docstrings_too():
    out = read("a.py", PY)
    new = out.data.decode().split("\n")
    assert new[0] == '"""Draws the monthly counts.' and new[4] == "WINDOW = 6  # months in the window"
    assert new[8] == '    """The model, on the counts."""'
    assert out.brackets == 4 and out.comments == [(3, "D-013")] and out.printed == [(10, "D-015")]
    assert comments.same_code({"a.py": (PY.encode(), out)}) == []


def test_a_docstring_the_code_uses_stays_and_one_shown_as_help_does_not():
    used = PY + "\n\nLABEL = __doc__.split()[0]\n"
    out = read("a.py", used)
    assert out.comments == [(1, "D-012"), (3, "D-013"), (9, "D-016"), (9, "docs/specs/window.md §3")]
    assert [n for n, *_ in out.changed] == [5]
    shown = PY + "\n\nparser = ArgumentParser(description=__doc__)\n"
    out = read("a.py", shown)
    assert out.comments == [(3, "D-013")] and comments.same_code({"a.py": (shown.encode(), out)}) == []


def test_a_settings_file_loses_brackets_in_whole_comment_lines_only():
    out = read("analysis/params.yml", YML)
    assert out.data.decode() == YML.replace("window (D-014)", "window")
    assert out.comments == [(3, "D-013"), (4, "D-012")] and out.printed == [(5, "D-015"), (9, "docs/window.md")]


def test_a_settings_files_reason_above_clears_a_value():
    text = "# The form's name (release-ok: a form, not a decision)\nform: 'D-101'\nother: 'D-102'\n"
    assert read("analysis/params.yml", text).printed == [(3, "D-102")]


@pytest.mark.parametrize("text, line, why", [
    ("notes: |\n  # kept by month (D-012)\n  more\n", 2, "a line in one of its values looks like a comment"),
    ("x: !expr 1 + 1\n# By month (D-012)\n", 2, "its values can't be loaded"),
    ("x: 2031-02-30\n# By month (D-012)\n", 2, "its values can't be loaded")])
def test_a_settings_file_whose_values_would_change_or_cannot_be_read_goes_in_as_it_is(text, line, why):
    out = read("a.yml", text)
    assert out.data == text.encode() and out.changed == [] and out.brackets == 0
    assert out.comments == [(line, "D-012")] and out.unread == why


def test_the_comments_and_the_values_of_a_settings_file_are_told_apart():
    text = ("\ufeff# By month, D-012\na: 'Report #3 of D-013'\nb: \"a \\\" #4 of D-014\"\nc: it's late # as D-015\n"
            "d: [docs/a.csv, docs/b.csv]\ne: x # release-ok: see D-016\n# release-ok: see D-017\nf: D-018\n"
            "g: 'it''s # of D-019'\nh: !!str 'a # D-020'\ni: \"C:\\\\\" # D-021\nj: &x 'a # D-022'\nk: C:\\a # D-023\n")
    out = read("a.yml", text)
    assert out.comments == [(1, "D-012"), (4, "D-015"), (6, "D-016"), (7, "D-017"), (11, "D-021"), (13, "D-023")]
    assert out.printed == [(2, "D-013"), (3, "D-014"), (9, "D-019"), (10, "D-020"), (12, "D-022")]
    start = time.monotonic()
    read("a.yml", "a: '" + "#" * 100_000 + "'\n")
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("older", [False, True])
def test_dates_and_approvals_in_the_comments_of_a_settings_file_are_history(older):
    header = (PLUGIN_ROOT / "templates/project/analysis/params.yml").read_text()
    if older:                                      # the header that projects made before kit 0.26 have
        header = header[:header.index("# relative to")] + "".join(f"{x}\n" for x in comments.OLDER_HEADER_LINES) + "\n"
    text = (f"{header}\n# The first month (approved 2031-02-03)\nfirst: '2030-01-01'\n"
            "# The last, D-012 (docs/2031-02-03-a.md)\nlast: 6 # since 2031-02-05\n"
            "# A form, 2031-02-06 (release-ok: its date)\nform: 1\n"
            "# Rates by county, accessed 2031-02-07\nrates: 'data/2031-02-08.csv'\n")
    first = len(header.split("\n")) + 1
    assert ("needs approval" in header) is older
    assert read("analysis/params.yml", text).history == [(first, "approved"), (first + 3, "2031-02-05")]


def test_a_settings_file_of_several_documents_is_read():
    assert read("a.yml", "# By month (D-012)\na: 1\n---\nb: 2\n").data == b"# By month\na: 1\n---\nb: 2\n"


def test_other_files_keep_every_reference():
    out = read("run.sh", "# By month (D-012)\nRscript a.R\n# D-013 # release-ok: a form's name\n")
    assert out.comments == [(1, "D-012")] and out.changed == []
    assert read("notes.md", "By month (D-012)\nand D-013 <!-- release-ok: a form -->\n").comments == [(1, "D-012")]
    assert read("run.sh", "x=1 # D-012 # release-ok: as D-014 says\n").comments == [(1, "D-014")]


@pytest.mark.parametrize("rel, text, found", [
    ("run.sh", 'OUT="$PWD/state/checks/"\nrm -rf logs/archive/ # as docs/a.md says\necho "as D-012"\n',
     [(2, "docs/a.md"), (3, "D-012")]),
    ("Makefile", "clean:\n\trm -rf docs/_build/\n", []),
    ("pyproject.toml", 'exclude = ["docs/"]  # see docs/a.md\n', [(1, "docs/a.md")]),
    ("fit.do", "/*\n  as docs/b.md says\n*/\n*See docs/c.md\n", [(2, "docs/b.md"), (4, "docs/c.md")]),
    ("a.sql", "/* as docs/b.md says */\n", [(1, "docs/b.md")]),
    ("a.py", b'"""See docs/b.md, \xe9"""\n', [(1, "docs/b.md")])])
def test_a_path_in_the_code_of_another_file_is_no_reference(rel, text, found):
    assert read(rel, text).comments == found


def test_escapes_clear_a_line_but_not_their_own_reason():
    text = ("x <- 1 # D-012 # release-ok: a form's name\ny <- 2 # literal: the window (D-013)\n"
            "z <- 3 # literal: D-014's\n")
    out = read("a.R", text)
    assert out.comments == [(3, "D-014")]
    assert out.data.decode().split("\n")[1] == "y <- 2 # literal: the window"
    long = 'x <- "first\nD-012\n" # release-ok: a form\'s name\ncat("D-013") # release-ok: as D-014 says\n'
    out = read("a.R", long)
    assert out.printed == [] and out.comments == [(4, "D-014")]


@pytest.mark.parametrize("rel, text, printed", [
    ("a.R", 'cat("Note:\\nD-125 sets it")\n', [(1, "D-125")]), ("a.R", 'cat("a\\tD-126")\n', [(1, "D-126")]),
    ("a.R", 'x <- r"(docs/a.csv)"\n', []), ("a.R", 'x <- sprintf("docs/%s.csv", y)\n', []),
    ("a.R", 'cat("one\nas D-125\n")\n', [(2, "D-125")]), ("a.R", 'cat("as docs/a.md has it")\n', [(1, "docs/a.md")]),
    ("a.py", 'x = 1\nprint("a\\nas D-125 has it")\n', [(2, "D-125")]),
    ("a.py", 'print("a\\nas D-125 has it")  # release-ok: a form\n', [])])
def test_the_text_of_a_string_and_its_line(rel, text, printed):
    assert read(rel, text).printed == printed


def test_two_parts_of_one_line_both_lose_their_brackets():
    out = read("a.R", "x <- 1 # one (D-011) literal: x (D-012)\n")
    assert out.data == b"x <- 1 # one literal: x\n" and out.brackets == 2


@pytest.mark.parametrize("text, line", [
    ('# /// script\n# requires-python = ">=3.11"  # the tested one (D-012)\n# ///\nx = 1\n', 2),
    ("#!/usr/bin/env python3 (D-012)\nx = 1\n", 1),
    ("# Encoding: utf-8 (D-012). Reads the counts.\nx = 1\n", 1),
    ('def f(x):\n    """By month (D-012).\n\n    >>> f(1)\n    1\n    """\n    return x\n', 2),
    ('"""By month (D-012)."""\nx = getattr(f, "__doc__")\n', 1),
    ('"""The counts called "late" (D-012)"""\n', 1)])
def test_text_that_a_program_reads_stays_and_the_commit_check_says_so(text, line):
    out = read("a.py", text)
    assert out.comments == [(line, "D-012")] and out.data == text.encode()
    found = [f for f in code_rules.findings(code_rules.read("a.py", text)) if f.kind == "reference"]
    assert [f.line for f in found] == [line]


def test_a_comment_after_a_package_list_that_never_ends_can_lose_its_brackets():
    assert read("a.py", "# /// script\nx = 1\n# By month (D-012)\n# ///\n").brackets == 1


@pytest.mark.parametrize("rel, mark", [("a.R", ""), ("a.py", ""), ("a.py", "\ufeff")])
def test_windows_line_ends_and_a_byte_order_mark_stay(rel, mark):
    """R itself can't read a file with a byte-order mark."""
    text = mark + "# Montréal by month (D-012)\r\nx = 1  # counts (D-013)\r\n"
    out = read(rel, text)
    assert out.data.decode() == mark + "# Montréal by month\r\nx = 1  # counts\r\n"
    assert comments.same_code({rel: (text.encode(), out)}) == []


def test_a_docstring_after_a_byte_order_mark_and_accents():
    text = "\ufeff\"\"\"é (D-012)\"\"\"; x = 'é (D-013)'\n"
    out = read("a.py", text)
    assert out.data.decode() == "\ufeff\"\"\"é\"\"\"; x = 'é (D-013)'\n" and out.printed == [(1, "D-013")]


@pytest.mark.parametrize("rel, data, why", [
    ("a.R", "# Montréal (D-012)\nx <- 'é'\n".encode("latin-1"), "it isn't UTF-8"),
    ("a.py", b"# By month (D-012)\nx = (\n", "it can't be parsed")])
def test_a_file_that_cannot_be_read_goes_in_as_it_is(rel, data, why):
    out = read(rel, data)
    assert out.data == data and out.comments == [(1, "D-012")] and out.unread == why


def test_r_that_r_cannot_read_is_named():
    text = "# By month (D-012)\nx <- <- 1\n"
    out = read("a.R", text)
    assert comments.same_code({"a.R": (text.encode(), out)}) == ["a.R"]
    assert comments.as_it_is("a.R", text.encode(), READER).comments == [(1, "D-012")]


@pytest.mark.parametrize("rel", ["a.R", "a.py"])
@pytest.mark.parametrize("new", [b"x = 2\n", b"x = (\n"])
def test_code_that_would_differ_or_not_be_code_stops(rel, new):
    broken = comments.FileRead(new, 1, [(1, "x = 1", "x = 2")])
    with pytest.raises(KitError, match="an error in the kit"):
        comments.same_code({rel: (b"x = 1\n", broken)})


def test_which_files_are_read_and_which_are_the_kits():
    assert all(comments.reads(f, 10) for f in ("a.R", "b/c.py", "Makefile", "man/fit.Rd", "a.yaml", "x.md"))
    assert not any(comments.reads(f, 10) for f in ("data/a.csv", "renv.lock", "a.png", "a.json"))
    assert not comments.reads("a.R", comments.LONGEST + 1)
    assert comments.kits_own("analysis/params.R", b"# Written by research-kit.\n")
    assert not comments.kits_own("analysis/params.R", b"# Ours.\n")
    assert not comments.kits_own("a.R", b"# research-kit\n")


def test_a_name_that_fits_only_files_left_out():
    names = {"docs/window.md", "analysis/late.R", "old/late.R", "ideas/counts.md", "README.md"}
    absent = comments.only_left_out(names, lambda f: not f.startswith("analysis/"))
    assert absent("window.md") and absent("ideas/counts.md") and absent("old/late.R")
    assert not absent("late.R") and not absent("analysis/late.R") and not absent("README.md") and not absent("gone.md")


COMMENTS = ["By month (D-012)", "D-012", "By month, as D-012 has it", "By month (docs/specs/2031-03-02-a.md §2; D-013)",
            "The cutoff follows (D-012).", "By month (weather spec §3) and county", "By month (D-012: late)",
            "By month (D-012).  # allowed: a form", "literal: (D-012)", "literal: the window (D-012)",
            "(D-012) By month",
            "By county/state/year", "See state/DECISIONS.md", "By month (see state/DECISIONS.md D-012)"]


@pytest.mark.parametrize("comment", COMMENTS)
@pytest.mark.parametrize("rel", ["a.R", "a.py"])
def test_what_passes_the_commit_check_leaves_no_reference_in_the_package(rel, comment):
    """The commit check and the package agree on each line."""
    text = f"# Reads the counts.\n# {comment}\nx = 1  # {comment}\n"
    passes = "reference" not in {f.kind for f in code_rules.findings(code_rules.read(rel, text))}
    out = read(rel, text)
    assert passes == (out.comments == [])
    if passes and "allowed" not in comment:
        assert not any(READER.references(line) for line in lines_of(out.data.decode()))


def test_the_marks_of_the_projects_settings_are_left_out(tmp_path):
    text = ("# Parameters (research-kit).\n\n# Loan window, in days (D-012).\na: 21\n# Seed (technical).\nb: 4\n"
            "# Line width (look)\nc: 2\n# A lost card, source: the codebook (fact).\nd: 9\n# Visits (D-012) (moved).\ne: 7\n"
            "# Unit (proposed).\nf: 'week'\n# What it may look like (look and feel).\ng: 1\n")
    out = read("analysis/params.yml", text)
    assert out.data.decode() == text.replace(" (D-012)", "").replace(" (technical)", "").replace(" (look)", "") \
        .replace(" (fact)", "").replace(" (moved)", "")
    assert "(proposed)" in out.data.decode() and not out.comments
    assert read("other/params.yml", "# Seed (technical).\nb: 4\n").data == b"# Seed (technical).\nb: 4\n"
