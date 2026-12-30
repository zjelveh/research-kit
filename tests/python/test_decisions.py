"""The decisions file, read, and the command that searches it (decision_log.py, decisions.py, decisions_index.py)."""
import pytest

import check_pointers
import decision_log
import decisions
import decisions_index
from build_fixture import CONFIG, git, minimal_project, write
from decision_log import Log
from kitlib import PLUGIN_ROOT

HEAD = "# Decisions\n\n<!-- BEGIN INDEX -->\n<!-- END INDEX -->\n\n"
WINDOW = """### D-012 — Loans count for 21 days (2031-02-03)
**Decision:** A loan counts when it starts within 21 days of the visit.
**Rejected:** 60 days, which overlaps the next visit.
**Rationale:** The library sends its first notice after 21 days.

"""
BRANCHES = """### D-015 — Branches with a reading room (2031-02-10)
**Decision:** Only branches with a reading room, and the loan window of D-012.
**Rejected:** all branches.
**Rationale:** The others have no visit counts.

"""
LONGER = """### D-020 — Loans count for 35 days (2031-03-01)
**Replaces:** D-012
**What rested on it:** searched for window, 21 days
- setting loan_days: changes, 35 now
- D-015: stays, it takes the window from this decision
**Decision:** A loan counts when it starts within 35 days of the visit.
**Rejected:** 21 days.
**Rationale:** The notice moved to 35 days.

"""
PARAMS = """# Parameters (research-kit).

# Days after a visit in which a loan counts (D-012).
loan_days: 21
# Smallest branch, in visits a year (proposed).
min_visits: 500
# The loans, one row each.
loans_data: 'data/loans.csv'
"""
RULES = """# Loans

## The design now

Search first.

- **Window:** loans within 21 days of a visit (D-012).
- **Branches:** those with a reading room
  (D-015).

## Rules
- a rule that names D-012
"""


@pytest.fixture
def p(tmp_path):
    p = minimal_project(tmp_path, CONFIG + "library: [analysis/R]\n")
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES)
    write(p / "analysis" / "params.yml", PARAMS)
    write(p / "analysis" / "R" / "lib.R", "# Loans in the window (D-012).\nloans <- function(x) x\n")
    write(p / "CLAUDE.md", RULES)
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def run(p, *args, capsys):
    code = decisions.main(["--project", str(p), *args])
    return code, capsys.readouterr().out


# -- the file ---------------------------------------------------------------------------------------------------------

def test_an_entry_has_its_links_and_its_list():
    log = Log(HEAD + WINDOW + BRANCHES + LONGER)
    e = log.entries["D-020"]
    assert not log.problems and e.replaces == ["D-012"] and not e.changes
    assert [(i.what, i.word, i.why) for i in e.rested] == [
        ("setting loan_days", "changes", "35 now"), ("D-015", "stays", "it takes the window from this decision")]
    assert log.replaced("D-012") and [x.id for x in log.in_effect()] == ["D-015", "D-020"]
    assert log.status("D-012") == "replaced by D-020" and log.status("D-020") == ""


def test_changes_say_which_part_and_may_wrap():
    log = Log(WINDOW + BRANCHES + "### D-021 — Two changes (2031-03-02)\n**Changes:** D-012 (the window (in days)\nfor "
              "loans), D-015 (which branches count, see D-012)\n**What rested on it:**\n- none found\n**Decision:** x\n")
    assert not log.problems
    assert log.entries["D-021"].changes == {"D-012": "the window (in days) for loans",
                                            "D-015": "which branches count, see D-012"}
    assert log.entries["D-021"].rested == [] and not log.replaced("D-012")
    assert log.status("D-012", parts=True) == "changed by D-021 (the window (in days) for loans)"


@pytest.mark.parametrize("links,problem", [
    ("**Changes:** D-012", "Changes D-012 without saying what changed"),
    ("**Replaces:** the window", "Replaces names no decision"),
    ("**Replaces:** D-044", "links to D-044, which this file doesn't have"),
    ("**Replaces:** D-030", "replaces or changes itself"),
    ("**Replaces:** D-012\n**Changes:** D-012 (all)", "both replaces and changes D-012"),
    ("**What rested on it:**\n- the window, maybe", "isn't \"<what>: stays, changes or open, <why>\""),
])
def test_wrong_links_are_problems(links, problem):
    log = Log(WINDOW + f"### D-030 — New (2031-04-01)\n{links}\n**Decision:** x\n")
    assert len(log.problems) == 1 and problem in log.problems[0] and "DECISIONS.md:6: D-030" in log.problems[0]


def test_a_cycle_is_one_problem_and_reading_ends():
    log = Log("### D-001 — A (2031-01-01)\n**Replaces:** D-002\n\n### D-002 — B (2031-01-02)\n**Replaces:** D-003\n\n"
              "### D-003 — C (2031-01-03)\n**Replaces:** D-001\n\n### D-004 — D (2031-01-04)\n**Replaces:** D-003\n")
    assert [x for x in log.problems if "lead back" in x] == [
        "state/DECISIONS.md: the links of D-001, D-002, D-003 lead back to where they start"]
    assert log.successors("D-001") == ["D-004"] and log.in_effect()[0].id == "D-004"


@pytest.mark.parametrize("line", [
    "**Changes to the code:** the filter of D-012 moves.", "**Changes in Table 2.** See D-012.", "**Changes since D-012:** x",
    "**Replaces the plan of 2030** and D-012.", "Replaces D-012's window with another one.", "**Changes** nothing in D-012"])
def test_ordinary_text_isnt_a_link(line):
    log = Log(WINDOW + f"### D-030 — New (2031-04-01)\n{line}\n**Decision:** x\n")
    assert not log.problems and not log.entries["D-030"].links


@pytest.mark.parametrize("line", ["### D-12 — A (2031-01-01)", "### D-NNN — A (2031-01-01)", "### **D-040** — A (2031-01-01)",
                                  "## D-040 — A (2031-01-01)"])
def test_a_heading_the_kit_cant_read_is_a_problem(line):
    assert len(Log(WINDOW + line + "\n**Replaces:** D-012\n").problems) == 1


def test_a_replaced_replacer_leaves_the_first_decision_replaced():
    last = "### D-030 — Loans count for 60 days (2031-05-01)\n**Replaces:** D-020\n**What rested on it:**\n- none found\n"
    log = Log(WINDOW + BRANCHES + LONGER + last)
    assert log.replaced("D-012") and log.replaced("D-020") and log.successors("D-012") == ["D-030"]
    assert log.status("D-012") == "replaced by D-020 (itself replaced by D-030)"


def test_headings_the_file_cant_have_are_problems_and_the_rest_is_read():
    log = Log("### D-001 - A (2031-01-01)\n\n### D-002 — B (2031-01-02)\ntext\n### D-002 — B again (2031-01-03)\n"
              "#### D-009 — inside (2031-01-01)\n## Section\n")
    assert list(log.entries) == ["D-002"] and len(log.problems) == 3
    assert "Title (YYYY-MM-DD)': ### D-001 - A" in log.problems[0]


@pytest.mark.parametrize("line", ["**Replaces**: D-012", "**Replaces** D-012", "**Replaces** (agreed): D-012",
                                  "**Replaces D-012:**", "- **Replaces:** D-012", " **Changes:** D-012 (the days)",
                                  "1. **Replaces:** D-012", "Replaces: D-012", "**Replaces**:\nD-012"])
def test_a_link_in_another_form_is_a_problem(line):
    log = Log(WINDOW + f"### D-030 — New (2031-04-01)\n{line}\n**Decision:** x\n")
    assert len(log.problems) == 1 and "at the start of its line" in log.problems[0] and not log.replaced("D-012")


def test_numbers_reads_ranges_and_lists():
    assert decision_log.numbers("from D-012 to 120 days, D-012 – 120 days") == ["D-012"]
    assert decision_log.numbers("D-012-014") == ["D-012", "D-013", "D-014"]
    assert decision_log.numbers("D-012 to D-014, D-013, D-020-B, D-1234, ID-012, D-15") == [
        "D-012", "D-013", "D-014", "D-020", "D-1234"]


# -- the index --------------------------------------------------------------------------------------------------------

def test_the_index_marks_the_status_once_however_often_it_runs(p):
    path = p / "state" / "DECISIONS.md"
    write(path, HEAD + WINDOW + BRANCHES + LONGER)
    for _ in range(2):
        assert decisions_index.main(["--project", str(p)]) == 0
        text = path.read_text()
        assert "- D-012 (2031-02-03): Loans count for 21 days [replaced by D-020]\n- D-015 (2031-02-10): Bran" in text
        assert text.count("*Replaced by D-020.*") == 1
        assert "(2031-02-03)\n*Replaced by D-020.*\n**Decision:** A loan" in text
    assert decisions_index.main(["--project", str(p), "--check"]) == 0
    write(path, text.replace("**Replaces:** D-012", "**Changes:** D-012 (the days)"))
    assert decisions_index.main(["--project", str(p)]) == 0
    assert "*Changed by D-020 (the days).*" in path.read_text() and "Replaced by" not in path.read_text()


def test_a_wrong_link_leaves_the_file_alone(p, capsys):
    path = p / "state" / "DECISIONS.md"
    write(path, HEAD + LONGER)
    assert decisions_index.main(["--project", str(p)]) == 2
    assert "links to D-012, which this file doesn't have" in capsys.readouterr().err
    assert path.read_text() == HEAD + LONGER


def test_the_status_line_isnt_a_mention(p):
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + LONGER.replace("- D-015: stays, it takes the window from this "
                                                                       "decision\n", ""))
    decisions_index.main(["--project", str(p)])
    log = decision_log.read(p)
    assert "D-020" not in log.entries["D-012"].text


# -- the design now ---------------------------------------------------------------------------------------------------

def test_design_lines_and_their_problems(p, capsys):
    lines = decision_log.design(RULES)
    assert [(d.name, d.ids) for d in lines] == [("Window", ("D-012",)), ("Branches", ("D-015",))]
    assert decision_log.design("# Loans\n") is None and decision_log.design_problems(None, Log("")) == []
    assert decision_log.design_problems(lines, Log(WINDOW + BRANCHES)) == []
    found = decision_log.design_problems(lines, Log(WINDOW + LONGER))
    assert len(found) == 2 and 'the design line "Window" names D-012, replaced by D-020' in found[0]
    many = decision_log.design("## The design now\n" + "- **A:** b\n" * 11)
    assert "has 11 lines; keep at most 10" in decision_log.design_problems(many, Log(""))[0]
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + LONGER)
    write(p / "state" / "CURRENT_STATE.md", "# Current state\n")
    assert check_pointers.main(["--project", str(p)]) == 1
    assert "CLAUDE.md:7: the design line \"Window\" names D-012" in capsys.readouterr().out


# -- find, rests, open, check -----------------------------------------------------------------------------------------

def test_find_leaves_replaced_decisions_out_and_says_so(p, capsys):
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + LONGER)
    code, out = run(p, "find", "loan", "days", capsys=capsys)
    assert code == 0 and "D-020 (2031-03-01): Loans count for 35 days\n    A loan counts when it starts within 35" in out
    assert "D-012 (2031" not in out and "Replaced and left out (--all shows them): D-012" in out
    assert "    loan_days: 21  # Days after a visit in which a loan counts (D-012). (line 4)" in out
    assert "Nobody has checked this project's older decisions" in out
    code, out = run(p, "find", "--all", "loan", capsys=capsys)
    assert "D-012 (2031-02-03): Loans count for 21 days [replaced by D-020]" in out
    assert run(p, "find", "census", capsys=capsys)[0] == 1


def test_find_reads_a_settings_name_by_its_parts_and_shows_its_decision(p, capsys):
    text = PARAMS.replace("Days after a visit in which a loan counts", "How long")
    write(p / "analysis" / "params.yml", text)
    write(p / "state" / "DECISIONS.md", HEAD.replace("<!-- END INDEX -->", "<!-- END INDEX -->\n"
                                                     "<!-- LINKS CHECKED THROUGH D-000 -->") + WINDOW)
    code, out = run(p, "find", "loan_days", capsys=capsys)
    assert code == 0 and "D-012 (2031-02-03)" in out and "settings that name it: loan_days" in out
    assert "Nobody has checked" not in out


def test_rests_lists_what_names_a_decision_on_disk_and_in_the_last_commit(p, capsys):
    write(p / "analysis" / "params.yml", PARAMS.replace("(D-012)", "(D-020)"))
    write(p / "state" / "CLAIMS_LEDGER.md", "# Claims\n- loans rise (D-012)\n")
    code, out = run(p, "rests", "D-012", capsys=capsys)
    assert code == 0
    needed, rest = out.split("Lines of code")
    assert "- setting loan_days: 21" in needed and "- D-015 (2031-02-10)" in needed and "- design line Window:" in needed
    assert "min_visits" not in needed and "- analysis/R/lib.R: line 1" in rest and "CLAIMS_LEDGER.md that name it: line 2" in rest
    assert "for example for: loans, count, days" in rest
    assert run(p, "rests", "D-099", capsys=capsys)[0] == 2


def test_open_lists_what_waits(p, capsys):
    code, out = run(p, "open", capsys=capsys)
    assert code == 0 and out == ("Proposed settings, which the user hasn't approved:\n"
                                 "- min_visits: 500  # Smallest branch, in visits a year (proposed). (line 6)\n")
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + LONGER.replace("D-015: stays", "D-015: open"))
    out = run(p, "open", capsys=capsys)[1]
    assert "- setting loan_days: names D-012, replaced by D-020" in out
    assert "- design line Window: names D-012, replaced by D-020" in out
    assert "- D-020: D-015: it takes the window" in out


def test_a_change_waits_until_a_mark_or_a_link_shows_it(p, capsys):
    changed = LONGER.replace("**Replaces:** D-012", "**Changes:** D-012 (the days)").replace("D-015: stays", "D-015: changes")
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + changed)
    out = run(p, "open", capsys=capsys)[1]
    assert "- setting loan_days: D-020 says it changes, and it doesn't show D-020 yet" in out and "- decision D-015: D-020 says it changes, and it doesn't show D-020 yet" in out
    later = "### D-022 — Branches again (2031-04-01)\n**Changes:** D-015 (the window)\n**What rested on it:**\n- none found\n"
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + changed + later)
    write(p / "analysis" / "params.yml", PARAMS.replace("(D-012)", "(D-020)").replace(": 21", ": 35"))
    out = run(p, "open", capsys=capsys)[1]
    assert "says it changes" not in out


def test_a_change_waits_for_a_design_line_and_a_marked_setting_too(p, capsys):
    changed = ("### D-020 — Loans count for 35 days (2031-03-01)\n**Changes:** D-012 (the days)\n**What rested on it:**\n"
               "- design line Window: changes, 35 days\n- setting seed: changes, a new one\n- setting loan_days: changes\n"
               "- the text on branches (D-015): changes, one sentence\n**Decision:** 35 days.\n")
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + changed)
    write(p / "analysis" / "params.yml", PARAMS + "# Seed (technical).\nseed: 4\n")
    out = run(p, "open", capsys=capsys)[1]
    assert [line for line in out.splitlines() if "says it changes, and" in line] == [
        "- design line Window: D-020 says it changes, and it doesn't show D-020 yet", "- setting seed: D-020 says it changes, and it doesn't show D-020 yet",
        "- setting loan_days: D-020 says it changes, and it doesn't show D-020 yet"]
    write(p / "CLAUDE.md", RULES.replace("(D-012)", "(D-012, D-020)"))
    assert "design line" not in run(p, "open", capsys=capsys)[1]


def test_a_design_line_whose_name_is_in_anothers_isnt_waited_for(p, capsys):
    rules = "## The design now\n- **Sample:** all loans (D-015).\n- **Sample dates:** 2031 (D-012).\n-  \n"
    decided = ("### D-020 — 2032 (2031-03-01)\n**Changes:** D-012 (the year)\n**What rested on it:**\n"
               "- design line Sample dates: changes\n- setting rows, the loan_days of old: changes\n**Decision:** 2032.\n")
    write(p / "CLAUDE.md", rules)
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + decided)
    out = run(p, "open", capsys=capsys)[1]
    assert out.count("design line") == 1 and "- design line Sample dates: D-020 says" in out and "loan_days: D-020" not in out
    write(p / "CLAUDE.md", rules.replace("(D-012)", "(D-020)"))
    assert "design line" not in run(p, "open", capsys=capsys)[1]


def test_check_names_a_decision_the_file_lacks(p, capsys):
    write(p / "analysis" / "params.yml", PARAMS.replace("D-012", "D-088"))
    code, out = run(p, "check", capsys=capsys)
    assert code == 1 and "setting loan_days names D-088, which state/DECISIONS.md doesn't have" in out


def test_check_exits_1_for_what_names_a_replaced_decision(p, capsys):
    assert run(p, "check", capsys=capsys)[0] == 0
    write(p / "state" / "DECISIONS.md", HEAD + WINDOW + BRANCHES + LONGER)
    code, out = run(p, "check", capsys=capsys)
    assert code == 1 and "analysis/params.yml:4: setting loan_days names D-012, replaced by D-020" in out
    assert "analysis/R/lib.R:1: names D-012" in out and "CLAUDE.md:7" in out


def test_without_a_decisions_file_it_says_so(tmp_path, capsys):
    assert decisions.main(["--project", str(minimal_project(tmp_path)), "open"]) == 2


def test_a_new_projects_files_have_no_problem_and_an_old_marker():
    folder = PLUGIN_ROOT / "templates" / "project"
    log = Log((folder / "state" / "DECISIONS.md").read_text())
    lines = decision_log.design((folder / "CLAUDE.md").read_text())
    assert (log.problems, log.entries, log.checked, lines) == ([], {}, "D-000", [])
