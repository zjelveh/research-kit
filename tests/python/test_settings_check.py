"""The settings and the decisions behind them (settings_check.py), through the commit check and real commits."""
import re
import subprocess

import pytest

import lint_code
import scaffold
import session_start
import settings_check
from build_fixture import CONFIG, git, minimal_project, write
from kitlib import PLUGIN_ROOT
from scaffold import cmd_new
from settings_check import Removed, as_numbers, contains, settings, with_mark

HEADER = "# Parameters (research-kit).\n\n"
OLD = """# Days after a visit in which a loan counts (D-012).
loan_days: 21
# Smallest branch, in visits a year.
min_visits: 500
"""
DECISIONS = """# Decisions

<!-- BEGIN INDEX -->
<!-- END INDEX -->

### D-012 — Loans count for 21 days (2031-02-03)
**Decision:** A loan counts when it starts within 21 days of the visit.
**Rejected:** 60 days.
**Rationale:** The first notice goes out then.

### D-015 — Branches with a reading room (2031-02-10)
**Decision:** Only branches with a reading room, from January 5, 2031, with the window of D-012.
**Rejected:** all branches.
**Rationale:** The others have no visit counts.

"""
LONGER = """### D-020 — Loans count for 35 days (2031-03-01)
**Replaces:** D-012
{rested}**Decision:** A loan counts when it starts within 35 days of the visit.
**Rejected:** 21 days.
**Rationale:** The notice moved.

"""
RESTED = "**What rested on it:** searched for window\n- setting loan_days: changes, 35\n- D-015: stays, the window only\n"


@pytest.fixture
def p(tmp_path):
    p = minimal_project(tmp_path, CONFIG + "library: [analysis/R]\n")
    write(p / "analysis" / "params.yml", HEADER + OLD)
    write(p / "analysis" / "R" / "lib.R", "# Loans.\nloans <- function(x) x\n")
    write(p / "analysis" / "run.R", "# Runs the loans.\ny <- loans(7)\nz <- '2031-01-05'\n")
    write(p / "state" / "DECISIONS.md", DECISIONS)
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def found(p, params=None, decisions=None, **files):
    """What the commit check says of these staged files, for settings and decisions only."""
    if params is not None:
        write(p / "analysis" / "params.yml", HEADER + params)
    if decisions is not None:
        write(p / "state" / "DECISIONS.md", decisions)
    for rel, text in files.items():
        write(p / rel, text)
    git(p, "add", "-A")
    return settings_check.staged(p)


def one(text, name="x", folders=frozenset({"data", "state"})):
    return settings(HEADER + text, folders).get(name)


# -- which entries are settings, and their marks ----------------------------------------------------------------------

@pytest.mark.parametrize("line", [
    "x: 'data/loans.csv'", "x: 'data/my loans 2031.csv'", "x: '~/loans'", "x: '/srv/loans'", "x: './data/raw'",
    "x: 'loans.rds'", "x: ['data/a.csv', 'data/b.csv']", "label_loans: 'Loans'", "texlabel_loans: 'Loans'",
    "table_star_thresholds: [0.05]", "table_decimals: 2", "table_row_gap: '2pt'", "numbers_tex: 'n.tex'"])
def test_files_labels_and_the_kits_own_settings_are_exempt(line):
    assert settings(HEADER + f"# What it is.\n{line}\n", {"data"}) == {}


@pytest.mark.parametrize("value", ["'2.2.3'", "[]", "'state'", "'data'", "'a/b'", "'loans per visit.csv'", "true", "'x'", "3",
                                   "['data/a.csv', 'b']"])
def test_near_misses_are_settings(value):
    assert one(f"# What it is.\nx: {value}\n") is not None


@pytest.mark.parametrize("comment,decisions,words", [
    ("The window (D-012).", ("D-012",), ()), ("The window (D-012, D-015)", ("D-012", "D-015"), ()),
    ("The window (proposed).", (), ("proposed",)), ("The window (D-012) (proposed).", ("D-012",), ("proposed",)),
    ("The seed (technical)", (), ("technical",)), ("The window. (D-012)", (), ()), ("The window. (proposed)", (), ("proposed",)),
    ("The one all are compared with (proposed).", (), ("proposed",)), ("Keep it? (look)", (), ("look",)),
    ("The window (D-012; it was 60).", (), ()), ("D-012 sets the window.", (), ()), ("The proposed window.", (), ()),
    ("(proposed) The window.", (), ()), ("The window (proposed", (), ())])
def test_a_mark_counts_where_the_package_can_leave_it_out(comment, decisions, words):
    s = one(f"# {comment}\nx: 3\n")
    assert (s.decisions, s.words) == (decisions, words)


def test_a_mark_may_be_on_any_line_of_the_comment():
    assert one("# The window, which is\n# long (D-012), in\n# days.\nx: 3\n").decisions == ("D-012",)


def test_values_in_text():
    assert as_numbers("1,000 or 1_000 or 1e3, 5%, 2.50 and -3") >= {1000.0, 0.05, 5.0, 2.5, -3.0}
    assert contains("from January 5, 2031", "2031-01-05") and contains("on 5 Jan. 2031", "2031-01-05")
    assert not contains("from January 15, 2031", "2031-01-05") and contains("reading room only", "reading_room")
    assert contains("21 or 35 days", [21, 35]) and not contains("21 days", [21, 35]) and not contains("true", True)
    assert not contains("within 121 days", 21) and not contains("version 21.5", 21) and contains("5 percent", 0.05)
    assert not contains("the list is empty", [])


def typed(value, *lines):
    return Removed(lambda: list(lines)).line(value)


def test_a_typed_value_is_found_in_the_removed_lines():
    assert typed(21, "x <- 21L") and typed(-3, "x <- -3") and typed(1000, "n = 1_000") and typed(0.05, "f(a=.05)")
    assert typed([100, 250], "n=c(100,250)") == "n=c(100,250)" and typed("a b", "x <- 'a b'")
    assert typed([1.5, 2], "c(1.5,", "  2)") == "c(1.5," and typed(False, "f(x, FALSE)")
    assert typed([1, 2], "i <- 1", "w <- c(1, 2)") == "w <- c(1, 2)"
    assert not typed(21, "x <- 210") and not typed("a", "a <- 1") and not typed([], "x") and not typed([1, 9], "c(1, 2)")


@pytest.mark.parametrize("text,value", [
    ("the window of D-012", 12), ("until 2018-12-31", 12), ("Decision D-1012", 1012), ("claim CLM-007", 7)])
def test_a_notes_number_and_a_dates_parts_arent_values(text, value):
    assert not contains(text, value)


def test_short_decimals_are_values():
    assert contains("from 2031-01-05", 2031) and contains("when p < .05.", 0.05) and contains("a share of .5", 0.5) and contains("within 21.", 21)


@pytest.mark.parametrize("about", ["Days in which it counts", "The one the others are compared with.", "Keep it?", "Which",
                                   "The window (in days).", "Long " * 40 + "with."])
def test_the_comment_a_refusal_suggests_is_accepted(about):
    assert one(with_mark(about, "proposed") + "\nx: 3\n").words == ("proposed",)


# -- a setting in a commit --------------------------------------------------------------------------------------------

def test_a_new_setting_without_a_mark_is_refused_with_its_own_comment(p):
    out = found(p, OLD + "# Rows of the first table.\nrows: 'size'\n")
    assert len(out) == 1 and out[0].startswith("analysis/params.yml:8: setting rows is new and has no mark: ")
    assert out[0].endswith('as in "# Rows of the first table (proposed)."')


@pytest.mark.parametrize("mark", ["proposed", "look", "technical", "D-015", "D-012, D-015"])
def test_a_marked_setting_passes(p, mark):
    assert found(p, OLD + f"# Rows of the first table ({mark}).\nrows: 'size'\n") == []


@pytest.mark.parametrize("line,why", [
    ("# Rows (D-099).", "names D-099, which state/DECISIONS.md doesn't have"),
    ("# Rows (fact).", "doesn't say where the value comes from"),
    ("# Rows (moved).", "no line that this change takes out of the code has 'size'")])
def test_marks_that_dont_fit(p, line, why):
    out = found(p, OLD + f"{line}\nrows: 'size'\n")
    assert len(out) == 1 and why in out[0]


def test_a_fact_with_its_source_passes(p):
    assert found(p, OLD + "# Code for a lost card, source: the loans codebook (fact).\nlost: 9\n") == []


def test_a_moved_value_needs_the_line_it_came_from(p):
    moved = OLD + "# Visits in a week (moved).\nweek: 7\n"
    assert len(found(p, moved)) == 1
    assert found(p, moved, **{"analysis/run.R": "# Runs the loans.\ny <- loans(param('week'))\nz <- '2031-01-05'\n"}) == []


def test_a_renamed_setting_can_be_moved(p):
    renamed = OLD.replace("min_visits: 500", "smallest_branch: 500").replace("visits a year.", "visits a year (moved).")
    assert found(p, renamed) == []
    assert len(found(p, renamed.replace("500", "600"))) == 1


def test_a_value_from_the_explore_file_is_new(p):
    write(p / "analysis" / "explore" / "params.yml", HEADER + "# Visits.\nq: 9\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "explore")
    (p / "analysis" / "explore" / "params.yml").unlink()
    assert "has 9" in found(p, OLD + "# Visits (moved).\nq: 9\n")[0]


def test_a_changed_value_needs_a_decision_that_says_it(p):
    assert "changed from 500 to 600 and has no mark" in found(p, OLD.replace("500", "600"))[0]
    out = found(p, OLD.replace("loan_days: 21", "loan_days: 35"))
    assert "changed from 21 to 35, and D-012, which it named before, doesn't say 35" in out[0]
    assert "D-012, which it named before, doesn't say 60" in found(p, OLD.replace("loan_days: 21", "loan_days: 60"))[0]
    assert found(p, OLD.replace("21", "35").replace("(D-012)", "(proposed)")) == []
    assert found(p, OLD.replace("21", "35").replace("(D-012)", "(D-015)")) == []


def test_an_amended_decision_covers_its_setting_in_a_later_commit(p):
    amended = DECISIONS.replace("within 21 days", "within 35 days")
    assert found(p, decisions=amended) == []
    git(p, "commit", "-q", "-m", "amend")
    assert found(p, OLD.replace("loan_days: 21", "loan_days: 35")) == []


def test_comments_and_old_settings_are_left_alone(p):
    reworded = OLD.replace("Smallest branch", "The smallest branch").replace("Days after", "The days after")
    assert found(p, reworded) == []


def test_a_mark_cant_just_be_dropped(p):
    assert "setting loan_days lost its mark (D-012)" in found(p, OLD.replace(" (D-012)", ""))[0]
    proposed = OLD.replace("visits a year.", "visits a year (proposed).")
    assert found(p, proposed) == []
    git(p, "commit", "-q", "-m", "propose")
    assert "setting min_visits lost its mark (proposed)" in found(p, OLD)[0]
    assert found(p, proposed.replace("(proposed)", "(D-015)")) == []


def test_a_decision_named_outside_its_brackets_is_explained(p):
    out = found(p, OLD + "# Rows of the first table. (D-015)\nrows: 'size'\n")
    assert "(D-015) counts only in brackets of its own, before the full stop and on the same line" in out[0]
    out = found(p, OLD + "# Rows of the first table,\n# one per branch size\n# (proposed).\nrows: 'size'\n")
    assert '"# Rows of the first table, one per branch size (proposed)."' in out[0] and "(proposed) counts only" in out[0]
    assert "(D-012) counts only" in found(p, OLD.replace(" (D-012).", "\n# (D-012)."))[0]


def test_proposed_beside_a_replaced_decision_passes(p):
    text = OLD.replace("loan_days: 21", "loan_days: 35").replace("(D-012)", "(D-012) (proposed)")
    assert found(p, text, DECISIONS + LONGER.format(rested=RESTED)) == []


def test_true_or_false_under_its_own_decision_says_how(p):
    git(p, "commit", "-q", "--allow-empty", "-m", "x")
    found(p, OLD + "# Weekdays only (D-015).\nweekdays: true\n")
    git(p, "commit", "-q", "-m", "weekdays")
    assert "mark it (proposed) in this commit" in found(p, OLD + "# Weekdays only (D-015).\nweekdays: false\n")[0]


def test_the_final_check_accepts_the_two_commits_of_a_true_or_false_setting(p):
    text = OLD + "# Weekdays only (D-015).\nweekdays: true\n"
    found(p, text)
    git(p, "commit", "-q", "-m", "weekdays")
    base = subprocess.run(["git", "-C", str(p), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    every_day = text.replace("weekdays: true", "weekdays: false")
    assert found(p, every_day.replace("(D-015)", "(proposed)")) == []
    git(p, "commit", "-q", "-m", "propose")
    assert found(p, every_day) == [] and settings_check.changed(p, base) == []
    git(p, "reset", "-q", "--hard", base)
    write(p / "analysis" / "params.yml", HEADER + every_day)
    assert "changed from True to False" in settings_check.changed(p, base)[0]


def test_a_folder_git_ignores_is_a_file_setting_everywhere(p):
    write(p / ".gitignore", "raw/\n")
    write(p / "raw" / "x.csv", "a\n")
    assert found(p, OLD + "# The raw loans.\nraw_folder: 'raw/loans'\n") == []
    assert settings_check.changed(p, "HEAD") == []


def test_the_first_commit_and_a_project_without_decisions(tmp_path, p):
    git(p, "checkout", "-q", "--orphan", "fresh")
    assert [x.split(" ")[2] for x in found(p)] == ["min_visits"]
    (p / "state" / "DECISIONS.md").unlink()
    git(p, "add", "-A")
    assert settings_check.staged(p) == []


# -- a decision in a commit -------------------------------------------------------------------------------------------

def test_a_decision_that_replaces_another_needs_the_whole_list(p):
    out = found(p, decisions=DECISIONS + LONGER.format(rested=""))
    assert len(out) == 1 and "D-020 replaces D-012 without a list" in out[0]
    assert out[0].endswith("these name it: setting loan_days, D-015")
    out = found(p, decisions=DECISIONS + LONGER.format(rested=RESTED.replace("- D-015: stays, the window only\n", "")))
    assert len(out) == 1 and '"What rested on it" lacks D-015: show each to the user' in out[0]
    assert found(p, decisions=DECISIONS + LONGER.format(rested=RESTED)) == []


def test_the_decision_may_come_before_its_settings_but_a_later_edit_names_the_new_one(p):
    assert found(p, decisions=DECISIONS + LONGER.format(rested=RESTED)) == []
    git(p, "commit", "-q", "-m", "decide")
    out = found(p, OLD.replace("loan_days: 21", "loan_days: 35"))
    assert "names D-012, replaced by D-020: name D-020 that sets it now, or mark it (proposed)" in out[0]
    assert found(p, OLD.replace("loan_days: 21", "loan_days: 35").replace("D-012", "D-020")) == []


def test_a_design_line_goes_in_the_list(p):
    write(p / "CLAUDE.md", "# Loans\n\n## The design now\n- **Window:** 21 days (D-012).\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "design")
    assert "lacks design line Window" in found(p, decisions=DECISIONS + LONGER.format(rested=RESTED))[0]
    more = RESTED + "- design line Window: changes, 35 days\n"
    assert found(p, decisions=DECISIONS + LONGER.format(rested=more)) == []


def test_none_found_is_a_list_when_the_kit_finds_nothing(p):
    late = "### D-021 — No late loans (2031-03-05)\n**Replaces:** D-015\n**What rested on it:** searched for branches\n" \
           "- none found\n**Decision:** x\n"
    assert found(p, decisions=DECISIONS + late) == []


def test_a_link_added_to_an_old_entry_needs_a_list_unless_the_pass_reaches_it(p):
    linked = DECISIONS.replace("(2031-02-10)\n", "(2031-02-10)\n**Changes:** D-012 (which branches)\n")
    assert "D-015 changes D-012 without a list" in found(p, decisions=linked)[0]
    marked = linked.replace("<!-- END INDEX -->\n", "<!-- END INDEX -->\n<!-- LINKS CHECKED THROUGH D-015 -->\n")
    assert found(p, decisions=marked) == []
    git(p, "commit", "-q", "-m", "pass")
    assert "D-020 replaces D-012 without a list" in found(p, decisions=marked + LONGER.format(rested=""))[0]
    assert "D-020" in found(p, decisions=marked.replace("H D-015", "H D-020") + LONGER.format(rested=""))[0]


def test_a_wrong_link_is_refused_once(p):
    wrong = DECISIONS.replace("(2031-02-10)\n", "(2031-02-10)\n**Replaces:** D-077\n")
    assert "links to D-077" in found(p, decisions=wrong)[0]
    git(p, "commit", "-q", "-m", "wrong")
    assert found(p, decisions=wrong.replace("no visit counts", "no counts")) == []


@pytest.mark.parametrize("bullet", ["* ", "+ ", "  - ", "1. ", "2) "])
def test_a_list_with_other_bullets_is_read(p, bullet):
    rested = "".join(bullet + line[2:] + "\n" if line.startswith("- ") else line + "\n" for line in RESTED.splitlines())
    assert found(p, decisions=DECISIONS + LONGER.format(rested=rested)) == []
    out = found(p, decisions=DECISIONS + LONGER.format(rested=rested.replace("D-015: stays", "the branches: stays")))
    assert "lacks D-015" in out[0]


@pytest.mark.parametrize("what,ok", [("Setting loan_days", True), ("`loan_days`", True), ("the loan_days", False),
                                     ("**setting loan_days**", True), ("the settings loan_days, b", True),
                                     ("[x] setting loan_days", True)])
def test_how_an_item_may_name_a_setting(p, what, ok):
    rested = RESTED.replace("setting loan_days: changes", f"{what}: **Changes**")
    assert (found(p, decisions=DECISIONS + LONGER.format(rested=rested)) == []) is ok


@pytest.mark.parametrize("rested", [
    "- **setting loan_days:** changes\n- **D-015:** stays\n", "- D-015 and setting loan_days: stays\n",
    "- the code\n  - setting loan_days: changes, from\n2018. A year ends the line above.\n  - D-015: stays\n",
    "- setting loan_days: changes\n  - a remark on it\n- D-015: stays\n"])
def test_other_layouts_of_a_whole_list_pass(p, rested):
    assert found(p, decisions=DECISIONS + LONGER.format(rested="**What rested on it:** x\n" + rested)) == []


OPEN = "**What rested on it:** x\n- settings loan_days, min_visits: open\n- D-015: open\n- the text: open\n"


@pytest.mark.parametrize("answer,ok", [
    ("- setting loan_days: changes\n- setting min_visits: stays\n- D-015: stays\n- the words: stays\n", True),
    ("- D-015 and settings loan_days, min_visits: stays\n- the text: stays\n", True),
    ("- settings loan_days, min_visits: stays\n- D-015: stays\n", False),
    ("- setting loan_days: stays\n- D-015: stays\n", False)])
def test_an_open_item_may_be_answered_in_other_words(p, answer, ok):
    assert found(p, decisions=DECISIONS + LONGER.format(rested=OPEN)) == []
    git(p, "commit", "-q", "-m", "decide")
    assert (found(p, decisions=DECISIONS + LONGER.format(rested="**What rested on it:** x\n" + answer)) == []) is ok


def test_another_decision_that_took_the_number_owes_no_answers(p):
    found(p, decisions=DECISIONS + LONGER.format(rested=OPEN))
    git(p, "commit", "-q", "-m", "decide")
    other = "### D-020 — Weekdays (2031-03-02)\n**Decision:** Weekdays only.\n\n"
    listed = OPEN.replace("- D-015: open", "- D-015, D-020: open")
    assert found(p, decisions=DECISIONS + other + LONGER.format(rested=listed).replace("### D-020", "### D-021")) == []


def test_an_open_item_cant_leave_its_list_unanswered(p):
    rested = RESTED + "- small branches: open, whether they count\n"
    assert found(p, decisions=DECISIONS + LONGER.format(rested=rested)) == []
    git(p, "commit", "-q", "-m", "decide")
    assert '"small branches" was open and left the list' in found(p, decisions=DECISIONS + LONGER.format(rested=RESTED))[0]
    assert found(p, decisions=DECISIONS + LONGER.format(rested=rested.replace("open", "stays"))) == []


# -- merges, and real commits with the hook ---------------------------------------------------------------------------

def test_a_merge_of_two_branches_that_add_both_passes(p):
    git(p, "checkout", "-q", "-b", "side")
    found(p, OLD + "# Seed (technical).\nseed: 4\n", DECISIONS + LONGER.format(rested=RESTED))
    git(p, "commit", "-q", "-m", "side")
    git(p, "checkout", "-q", "main")
    more = "### D-018 — Weekday loans (2031-02-20)\n**Decision:** Weekdays, in the window of D-012.\n\n"
    found(p, "# Weekdays only (D-018).\nweekdays: true\n" + OLD, DECISIONS + more)
    git(p, "commit", "-q", "-m", "main")
    subprocess.run(["git", "-C", str(p), "merge", "-q", "--no-commit", "side"], capture_output=True)
    both = "# Weekdays only (D-018).\nweekdays: true\n" + OLD + "# Seed (technical).\nseed: 4\n"
    assert found(p, both, DECISIONS + more + LONGER.format(rested=RESTED)) == []
    assert "setting seed is new and has no mark" in found(p, both.replace("seed: 4", "seed: 5").replace(
        " (technical)", ""))[0]
    assert "rows is new" in found(p, both + "# Rows.\nrows: 'day'\n")[0]


def test_the_commit_check_prints_it_with_what_to_do(p, capsys):
    found(p, OLD + "# Rows of the first table.\nrows: 'size'\n", DECISIONS + LONGER.format(rested=""))
    assert lint_code.main(["--project", str(p), "--precommit"]) == 1
    out = capsys.readouterr()
    assert "setting rows is new" in out.out and "D-020 replaces D-012" in out.out
    assert "mark it (proposed)" in out.err and "decisions.py rests D-NNN" in out.err
    kinds = [lint_code.kind_of_finding(line) for line in out.out.splitlines()]
    assert kinds == ["setting", "decision"]


def test_the_final_check_of_a_task_sees_a_setting_on_disk(p, capsys):
    write(p / "analysis" / "params.yml", HEADER + OLD.replace("(D-012)", "(D-099)") + "# Rows.\nrows: 'size'\n")
    args = ["--project", str(p), "--files", "analysis/params.yml"]
    assert lint_code.main(args) == 1
    out = capsys.readouterr().out
    assert "setting rows is new" in out and "loan_days names D-099" in out
    assert lint_code.main([*args, "--base", "none"]) == 1
    out = capsys.readouterr().out
    assert "rows" not in out and "loan_days names D-099" in out


@pytest.fixture
def hooked(tmp_path):
    """A project made by the kit, with its hooks on."""
    p = cmd_new("demo", tmp_path, ["r"])
    write(p / "state" / "DECISIONS.md", DECISIONS)
    params = p / "analysis" / "params.yml"
    write(params, params.read_text() + "\n# Days after a visit in which a loan counts (D-012).\nloan_days: 21\n")
    assert commit(p, "start").returncode == 0
    return p


def commit(p, message, *more):
    git(p, "add", "-A")
    return subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", message, *more], capture_output=True, text=True)


def test_a_real_commit_is_refused_and_then_passes_with_proposed(hooked):
    params = hooked / "analysis" / "params.yml"
    before = params.read_text()
    write(params, before + "\n# The first table's rows.\nrows_by: 'size'\n")
    done = commit(hooked, "a table by size")
    assert done.returncode != 0 and "setting rows_by is new and has no mark" in done.stdout + done.stderr
    write(params, before + "\n# The first table's rows (proposed).\nrows_by: 'size'\n")
    assert commit(hooked, "a table by size").returncode == 0
    lines = session_start.decision_lines(hooked, "startup")
    assert lines == ["DECISIONS: 1 proposed setting (rows_by). Show them to the user in your first answer "
                     "(kit decisions.py open)"]


def test_an_automatic_merge_of_two_branches_with_decisions_passes(hooked):
    params, log = hooked / "analysis" / "params.yml", hooked / "state" / "DECISIONS.md"
    git(hooked, "checkout", "-q", "-b", "side")
    write(log, DECISIONS + LONGER.format(rested=RESTED))
    write(params, params.read_text().replace("loan_days: 21", "loan_days: 35").replace("D-012", "D-020"))
    assert commit(hooked, "35 days").returncode == 0
    git(hooked, "checkout", "-q", "main")
    write(log, DECISIONS.replace("<!-- END INDEX -->\n", "<!-- END INDEX -->\n\n### D-019 — Weekdays (2031-02-20)\n"
                                 "**Decision:** Weekdays only, in the window of D-012.\n"))
    assert commit(hooked, "weekdays").returncode == 0
    merge = subprocess.run(["git", "-C", str(hooked), "merge", "--no-edit", "side"], capture_output=True, text=True)
    assert merge.returncode == 0, merge.stdout + merge.stderr


def test_the_kits_own_commands_can_commit_their_settings(hooked):
    write(hooked / "analysis" / "R" / "lib.R", "# Loans.\nloans <- function(x) x\n")
    config = hooked / ".claude" / "research.yml"
    write(config, config.read_text() + "library: [analysis/R]\n")
    assert commit(hooked, "a library").returncode == 0
    assert scaffold.main(["add-tables", "r", "--project", str(hooked), "--no-stars"]) == 0
    assert "table_star_thresholds" in git(hooked, "show", "HEAD:analysis/params.yml")


def test_other_ways_to_commit(hooked):
    params, log = hooked / "analysis" / "params.yml", hooked / "state" / "DECISIONS.md"
    before, bare, marked = params.read_text(), "\n# Rows.\nrows: 'size'\n", "\n# Rows (proposed).\nrows: 'size'\n"

    def run(*args, at=hooked):
        return subprocess.run(["git", "-C", str(at), *args], capture_output=True, text=True).returncode
    write(params, before + marked)
    git(hooked, "add", "analysis/params.yml")
    write(params, before + bare)                                    # the index has the mark, the file on disk doesn't
    assert run("commit", "-q", "-m", "staged") == 0
    write(params, before + bare.replace("rows", "cols"))
    write(log, log.read_text() + "\n")
    assert run("commit", "-q", "-m", "other file", "--", "state/DECISIONS.md") == 0
    assert run("commit", "-q", "-m", "this file", "--", "analysis/params.yml") == 1
    assert run("commit", "-q", "-a", "-m", "all") == 1
    write(params, before + marked + marked.replace("rows", "cols"))
    assert run("commit", "-q", "-a", "--amend", "-m", "amended") == 0
    tree = hooked.parent / "tree"
    git(hooked, "worktree", "add", "-q", str(tree))
    write(tree / "analysis" / "params.yml", params.read_text() + bare.replace("rows", "more"))
    assert run("commit", "-q", "-a", "-m", "in a worktree", at=tree) == 1


def test_crlf_and_a_byte_order_mark_are_read(p):
    text = (HEADER + OLD + "# Rows (proposed).\nrows: 'size'\n").replace("\n", "\r\n")
    (p / "analysis" / "params.yml").write_bytes(b"\xef\xbb\xbf" + text.encode())
    (p / "state" / "DECISIONS.md").write_bytes((DECISIONS + LONGER.format(rested=RESTED)).replace("\n", "\r\n").encode())
    git(p, "add", "-A")
    assert settings_check.staged(p) == []


@pytest.mark.parametrize("page", ["guide/decisions.md", "guide/code-and-parameters.md",
                                  "plugins/kit/skills/code/SKILL.md"])
def test_every_mark_in_the_examples_counts_also_once_a_decision_takes_its_place(page):
    text = (PLUGIN_ROOT.parents[1] / page).read_text(encoding="utf-8")
    examples = [m[2] for m in re.finditer(r"(?ms)^([ \t]*)```yaml\n(.*?)^\1```", text)]
    lines = "\n".join(line.strip() for example in examples for line in example.splitlines())
    marked = [s for s in settings(HEADER + lines + "\n", {"data"}).values() if "(" in s.about]
    assert len(marked) >= 2 and all(s.marked for s in marked)
    decided = settings(HEADER + lines.replace("(proposed)", "(D-030)") + "\n", {"data"})
    assert all(decided[s.name].decisions or s.words == ("fact",) for s in marked)
