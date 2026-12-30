"""References a replicator can't follow (release reader spec 3.2): what counts as one, which brackets the build may
leave out, and the line that is left. Every number, path and sentence is invented."""
import time

import pytest

from references import Reader

READER = Reader()


@pytest.mark.parametrize("line, left", [
    (" The later start dates (D-012)", " The later start dates"),
    (" The later start dates (D-012).", " The later start dates."),
    (" The later start dates (D-012), one per county", " The later start dates, one per county"),
    (" descriptive (D-012): which months count", " descriptive: which months count"),
    (" Counts by month (D-012, D-015; D-020) and county", " Counts by month and county"),
    (" Counts by month (D-012 and D-015)", " Counts by month"),
    (" Counts by month (D-012 to D-015)", " Counts by month"),
    (" Counts by month (D-012–015)", " Counts by month"),
    (" Counts by month (see D-012)", " Counts by month"),
    (" Counts by month (D-901(4))", " Counts by month"),
    (" Counts by month (D-902 (1))", " Counts by month"),
    (" Counts by month (D-903 B)", " Counts by month"),
    (" Counts by month (the first of each (D-012))", " Counts by month (the first of each)"),
    (" Drops late reports (docs/specs/2031-02-03-late-reports.md)", " Drops late reports"),
    (" Drops late reports (docs/specs/late-reports.md, section 3; D-012)", " Drops late reports"),
    (" Drops late reports (notes/plans/late.md §3.2)", " Drops late reports"),
    (" Drops late reports (state/DECISIONS.md)", " Drops late reports"),
    (" Drops late reports (DECISIONS.md D-012)", " Drops late reports"),
    (" Drops late reports (spec §5)", " Drops late reports"),
    (" Drops late reports (the weather spec §3)", " Drops late reports"),
    (" Drops late reports (plan Task 47; memo §8)", " Drops late reports"),
    (" Drops late reports (analysis/explore/late.R)", " Drops late reports"),
    (" Counts by month (decisions D-012 and D-015)", " Counts by month"),
    ('    """Counts by month (D-012)."""', '    """Counts by month."""'),
    (" Two rules (D-012) for two counties (D-013)", " Two rules for two counties"),
    (" Counts by month (D-012-D-015)", " Counts by month"),
    (" Counts by month (D-904-F2)", " Counts by month"),
    (" Counts by month (CLM-012)", " Counts by month"),
    (" Drops late reports (Spec §5; see the weather spec §3)", " Drops late reports"),
    (" The file the paper uses (D-012)", " The file the paper uses"),
    ('    """The counts called "late" (D-012)."""', '    """The counts called "late"."""'),
])
def test_a_bracket_of_references_is_left_out(line, left):
    assert READER.problems(line) == []
    assert READER.without(line) == left


@pytest.mark.parametrize("line, refs", [
    (" D-012: the later start dates", ["D-012"]),
    (" The dates of D-012", ["D-012"]),
    (" The start dates (D-012: the later ones)", ["D-012"]),
    (" The start dates [D-012]", ["D-012"]),
    (" The start dates (D-012,", ["D-012"]),
    (" The start dates, as in (D-012)", ["D-012"]),
    (" Rules in docs/specs/late-reports.md", ["docs/specs/late-reports.md"]),
    (" See docs/specs/late-reports.md.", ["docs/specs/late-reports.md"]),
    (" See state/DECISIONS.md", ["state/DECISIONS.md"]),
    (" The check in state/checks/2031-02-03-late/ passed", ["state/checks/2031-02-03-late/"]),
    (" An empty list fails, as spec §9 says", ["spec §9"]),
    (" The start dates (D-012), as D-013 says", ["D-013"]),
    (" The D-125-based sample", ["D-125"]),
    (" As CLM-012 says", ["CLM-012"]),
    (" The first year (D-012 - 1994)", ["D-012"]),
    (" The dates are in docs/window.md. Section 3 of the paper has the rates.", ["docs/window.md"]),
    (" See docs/a.md, docs/b.md. Task 3 is next", ["docs/a.md", "docs/b.md"]),
    (" The list in **docs/a.md** §3", ["docs/a.md** §3"]),
    (" See analysis/explore/late.R. Section 3 has the rates", ["analysis/explore/late.R"]),
    (" Drops the columns D-012 lists", ["D-012"]),
    (" The table D-012 asks for", ["D-012"]),
    (" Drops late reports (violating spec §3)", ["spec §3"]),
    (" Drops late reports (ignores spec §3)", ["spec §3"]),
    (" Supersedes (D-012)", ["D-012"]),
    (" The same dates, not (D-012)", ["D-012"]),
    (" Spec §3: the later dates", ["Spec §3"]),
    (" Plan §4 has it, and Memo §2", ["Plan §4", "Memo §2"]),
    (" See **docs/a.md**, <docs/b.md>, {docs/c.md} and _docs/d.md_.",
     ["docs/a.md", "docs/b.md", "docs/c.md", "docs/d.md"]),
    (" Moved from analysis/archive/late.R", ["analysis/archive/late.R"]),
    (" The list in data/notes/late.md", ["data/notes/late.md"]),
    (" The runs in docs/specs/late", ["docs/specs/late"]),
    (" See https://example.org/a and docs/b.md", ["docs/b.md"]),
])
def test_a_reference_the_sentence_needs_is_a_problem(line, refs):
    assert READER.problems(line) == refs


@pytest.mark.parametrize("line", [
    " (D-012)", " (D-012).", " (D-012, docs/specs/late.md)", '    """(D-012)"""', " (D-012) sets the window.",
    " (D-012) The later start dates", " The dates are late. (D-012) They end in June", " See (D-012).",
    " The cutoff is 47 days because of (D-012).", " The cutoff follows (D-012).",
    " The same months are used for (D-012) and for the later cohorts.", " Ages 18 to 64, unlike (D-012), are dropped.",
    " The rates[the design](docs/specs/rates.md) use", " The start dates(D-012)", " The start dates (D-012)and",
    " The start dates, (D-012)", " The start dates (D-012, amended by D-020)",
    " As the spec (docs/specs/a.md) section 5 says", " The plan (docs/plans/a.md) §3", " The memo (D-012) §2",
    '"""The counts called "late" (D-012)"""', "'''The county's 'late' (D-012)'''",
    'r"""Reads C:\\data\\ (D-012)"""',
    " Kept in the sample (contradicts the spec §3)", " Kept in the sample (not in spec §3)",
    " Kept (without the spec §3)",
    " Kept (unlike spec §3)", " Kept (excluding rural plan §3)", " Kept (rural counties plan §3)",
    " Uses (D-012) for the window", " Uses (D-012)", " The rule drops (D-012) late reports",
    " It depends on what (D-012) sets",
    " Same months - (D-012)", " Same months – (D-012)",
])
def test_brackets_a_sentence_needs_or_that_give_no_reason_stay(line):
    assert READER.problems(line)
    assert READER.without(line) == line


@pytest.mark.parametrize("line", [
    " Counts by county/state/year", " state/year effects", " COVID-19 months", " Form MD-123", " grade D-", " D-12",
    " Table 3 of the paper", " Section 4.2", " Column (3)", " The plan covers 3 counties", " specification (3)",
    " reads data/counts.csv", " see https://example.org/docs/guide.html", " analysis/tables/rates.R draws it",
    " the state of the file", " a memo to the court", " README.md", " Standard errors are clustered (state/year).",
    " The window opens a month early (D-30).", " Schedule D-1040A", " district D-12", " (COVID-1999)",
    " The outcome is the registered one (pre-analysis plan, section 3.2).", " registered (pre-analysis plan §3.2)",
    " Vouchers only (housing plan, Section 8).", " Shown with fewer controls (the preferred spec, Section 4).",
    " Reads data/state/population.csv", " Reads data/archive/counts.csv", " the notes/comments column",
    " a docs/week rate",
    " offices in state/D.C.", " the state/U.S. gap", " Section D-101 of the form", " Schedule D-1040", " part D-123-45",
    " see www.example.gov/programs/docs/guide.html", " see https://example.org/a?file=docs/guide.html",
    " see https://example.org/a%20b/docs/guide.pdf", " see https://example.org/a,b/docs/c.html",
    " (https://example.org/#docs/b.html)", " see data.example.gov/docs/guide.html",
    " see www.example.gov/docs/guide.md",
    " see data.example.gov/a/docs/guide.md", " The first year (D-015-012)", " Table D-012",
])
def test_what_a_replicator_can_follow_is_no_reference(line):
    assert READER.problems(line) == []
    assert READER.without(line) == line


def test_the_words_before_a_spec_that_say_more_stay():
    line = " Income is top-coded (weights from the 1931 census spec §3)."
    assert READER.problems(line) == ["spec §3"] and READER.without(line) == line


def test_the_rest_of_a_line_keeps_its_length():
    line = " The window ends in June (docs/specs/2031-03-02-window.md, section 3), as approved"
    assert len(READER.rest(line)) == len(line)
    assert "2031" not in READER.rest(line) and READER.rest(line).endswith("), as approved")


def test_a_long_line_is_read_at_once():
    """Lines of a file that a program wrote can be long."""
    start = time.monotonic()
    for line in ("*" * 50_000, "<td>1</td>" * 10_000, "a." * 50_000, "a" * 100_000, "a/" * 50_000,
                 " by month (D-012)" * 1_000):
        READER.problems(line), READER.without(line)
    assert time.monotonic() - start < 10


def test_a_projects_own_marks_count_only_there():
    line = " Counts by month (R-005)"
    assert READER.without(line) == line and READER.problems(" As R-005 asks") == []
    own = Reader(["R-"])
    assert own.without(line) == " Counts by month"
    assert own.problems(" As R-005 asks") == ["R-005"] and own.problems(" As R-5 asks") == ["R-5"]
    assert own.without(" Counts by month (R-5; D-012)") == " Counts by month"


def test_a_path_only_in_files_the_package_leaves_out_counts():
    known = Reader(absent=lambda p: p in ("analysis/late.R", "ideas.md"))
    assert known.problems(" First tried in analysis/late.R") == ["analysis/late.R"]
    assert known.without(" Counts by month (ideas.md)") == " Counts by month"
    assert known.problems(" Drawn by analysis/tables/rates.R") == []
