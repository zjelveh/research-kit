"""check_report.py (report mode spec §2.5, §4 item 2). Every fixture is invented."""
import pytest

from build_fixture import CONFIG, minimal_project, write
from check_report import main, normalize, numbers


def nums(text):
    return [t for _, t in numbers(text)]


def proj(tmp_path, files, reports="[docs/*.md]"):
    p = minimal_project(tmp_path, CONFIG + f"reports: {reports}\n")
    for rel, text in files.items():
        write(p / rel, text)
    return p


def run(p, capsys, *args):
    code = main(["--project", str(p), *args])
    out, err = capsys.readouterr()
    return code, out, err


def rows(*pairs):
    """A provenance table from (number, source) pairs."""
    return "| Number | Source |\n|---|---|\n" + "".join(f"| {n} | {s} |\n" for n, s in pairs)


# --- reading numbers ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, want", [
    ("Rates rose 12.5% from 1,234 to -3 and −0.25.", ["12.5%", "1,234", "-3", "−0.25"]),
    ("A share of 40 % held, and 7%.", ["40 %", "7%"]),
    ("Between 5–10 and 3-4 cases.", ["5", "10", "3", "4"]),                 # a range is two numbers
    ("Gaps of 0.50 and 1,234,567.8 and 12,34.", ["0.50", "1,234,567.8", "12", "34"]),
    ("A p-value under .05 held.", [".05"]),
    ("Model x2, the 21st wave, the 1990s, the 3rd and 97.5th.", []),       # names, ordinals and decades
    ("Terms $x_2$ and R^2 and **12** and *8*.", ["12", "8"]),
])
def test_number_forms(text, want):
    assert nums(text) == want


@pytest.mark.parametrize("text, want", [
    ("```\n12 in code\n```\n~~~r\n13\n~~~\nthen 5", ["5"]),                   # fenced code blocks
    ("`x = 12` and 7", ["7"]),                                               # code spans
    ("<!-- 12 -->7 and <!--\n14\n-->8", ["7", "8"]),                          # HTML comments
    ('<img src="a.png" width="300"> and <sup>4</sup>', ["4"]),                # tags, not their content
    ("[see 3 cases](https://example.org/a/9) and ![6 groups](fig/f2.png)", ["3", "6"]),
    ("at https://example.org/v2/12 and <https://example.org/31> now", []),   # URLs
    ("[ref 5][2]\n\n[2]: https://example.org/88 \"Title 4\"", ["5"]),        # link targets and definitions
    ("rose[^3] by 9.\n\n[^3]: From 14 sites.", ["9", "14"]),                 # footnote labels; their text counts
    ("# 1. Intro\n\n## 2.3 Results for 40 sites\n\n### A.1 Notes", ["40"]),  # a heading's leading number
    ("1. First 12\n2) Second 7\n   3. nested 5\n- bullet 8", ["12", "7", "5", "8"]),  # list markers
    ("The count rose to\n12. Then it fell.", ["12"]),                       # a wrapped line, not a list
    ("    an indented line with 15", ["15"]),                                # indented lines are prose
])
def test_what_is_ignored(text, want):
    assert nums(text) == want


def test_years_dates_and_cross_references_are_ignored():
    assert nums("In 2019 and 1850, but 2,019 and 2019.5 and 2019% and 2100 and 1799 and -2000.") == [
        "2,019", "2019.5", "2019%", "2100", "1799", "-2000"]
    assert nums("On 3 March 2024, Mar. 5, March 7, 2024-03-05, 2024-03, 05/03/2024 and the 12th of May.") == []
    assert nums("On 32 March and 4 weeks.") == ["32", "4"]
    assert nums("Section 2, § 3, Table 4, Tables 2 and 3, Figure 5, figures 1–3, Appendix 6, chapter 7, "
                "page 8, p. 9, pp. 10–11, Equation (12), equation 13 and §§ 14, 15.") == []
    assert nums("In Table 3, 45% of sites, and Section 2.3 with 6 sites.") == ["45%", "6"]
    assert nums("As shown in Table\n3, the rate held.") == []                # a reference across a line break


def test_matching_normalizes_only_commas_the_minus_and_a_space_before_percent():
    assert normalize("1,234") == normalize("1234") == "1234"
    assert normalize("−3") == normalize("-3") and normalize("12 %") == normalize("12%")
    assert normalize("12.0%") != normalize("12%") and normalize("0.50") != normalize("0.5")


# --- coverage -------------------------------------------------------------------------------------------------------
REPORT = """# Library visits

The survey reached 1,204 households.

## 1. Who visits

Weekday visits averaged 3.5 per household.

### 1.1 Children

Children made 41% of visits, and 3.5 again.

## 2. Hours

| Branch | Visits | Share |
|---|---|---|
| North | 812 | 0.62 |
| South | 495 | 0.38 |

North had 812 visits, about 0.62 of the total.

## 3. Staff

North had 812 staff hours.
"""

PROV = ("Rows before the first heading cover the whole report.\n\n" + rows(("1,204", "count.py, out/n.csv row 1"))
        + "\n# Library visits\n\nNotes here are not read: 99 of them.\n\n"
        + "## Who visits\n\n" + rows(("3.5", "visits.py, out/visits.csv row 2"))
        + "\n### 1.1 Children\n\n" + rows(("41%", "visits.py, out/children.csv row 1"))
        + "\n## 2. Hours\n\n" + rows(("table 1", "hours.py, out/hours.csv")))


def test_covered_numbers_pass_through_a_parent_heading_and_rows_before_the_first(tmp_path, capsys):
    p = proj(tmp_path, {"docs/visits.md": REPORT.replace("North had 812 staff hours.", "Staff held."),
                        "docs/visits_provenance.md": PROV})
    code, out, err = run(p, capsys)
    assert (code, err) == (0, "")
    assert out.splitlines() == ["docs/visits.md: numbers read 10, without a provenance row 0, stale rows 0, "
                                "bad table rows 0, missing images 0"]


def test_a_number_without_a_row_is_listed_with_its_line(tmp_path, capsys):
    p = proj(tmp_path, {"docs/visits.md": REPORT.replace("3.5 again", "3.6 again"),
                        "docs/visits_provenance.md": PROV})
    code, out, _ = run(p, capsys, "docs/visits.md")
    assert code == 1
    assert "docs/visits.md:11: no provenance row: 3.6\n" in out
    assert "docs/visits.md:24: no provenance row: 812\n" in out                # a table row covers only its heading
    assert out.count("no provenance row:") == 2 and "without a provenance row 2," in out


def test_a_table_row_covers_its_table_and_equal_prose_numbers_under_its_heading(tmp_path, capsys):
    report = REPORT.replace("about 0.62 of the total", "about 0.63 of the total")
    p = proj(tmp_path, {"docs/visits.md": report, "docs/visits_provenance.md": PROV})
    code, out, _ = run(p, capsys)
    assert code == 1
    assert "docs/visits.md:20: no provenance row: 0.63\n" in out              # not in the table
    assert ":20: no provenance row: 812" not in out and ":17:" not in out and ":18:" not in out
    assert "docs/visits.md:24: no provenance row: 812\n" in out              # under another heading


def test_each_kind_of_stale_row_is_listed(tmp_path, capsys):
    prov = PROV + "\n## 3. Staff\n\n" + rows(("812", "staff.py, out/staff.csv row 1"), ("7", "staff.py"),
                                             ("table 1", "staff.py"), ("812", " "))
    prov += "\n## Retired heading\n\n" + rows(("5", "old.py"))
    p = proj(tmp_path, {"docs/visits.md": REPORT, "docs/visits_provenance.md": prov})
    code, out, _ = run(p, capsys)
    assert code == 1
    lines = [x for x in out.splitlines() if ": stale row: " in x]
    n = prov.splitlines().index("| 7 | staff.py |") + 1
    assert lines == [f"docs/visits_provenance.md:{n}: stale row: 7 (not written under \"3. Staff\")",
                     f"docs/visits_provenance.md:{n + 1}: stale row: table 1 (no table 1 under \"3. Staff\")",
                     f"docs/visits_provenance.md:{n + 2}: stale row: 812 (empty Source)",
                     f"docs/visits_provenance.md:{n + 8}: stale row: 5 (heading \"Retired heading\" matches no "
                     "report heading)"]
    assert "stale rows 4," in out


def test_a_bad_table_row_and_a_missing_image_are_listed(tmp_path, capsys):
    report = REPORT.replace("| South | 495 | 0.38 |", "| South | 495 |") + "\n![Visits](fig/visits.png)\n" \
        + "![Here](fig/here.png) ![Web](https://example.org/x.png)\n"
    p = proj(tmp_path, {"docs/visits.md": report, "docs/fig/here.png": "", "docs/visits_provenance.md": PROV})
    code, out, _ = run(p, capsys, "docs/visits.md")
    assert code == 1
    assert "docs/visits.md:18: table row: 2 cells, header has 3\n" in out
    assert "docs/visits.md:26: missing image: fig/visits.png\n" in out
    assert "fig/here.png" not in out and "example.org" not in out
    assert "bad table rows 1, missing images 1" in out


def test_matching_through_the_check(tmp_path, capsys):
    report = "# A\n\nCounts of 1234 and 12% and -3.\n"
    prov = "# A\n\n" + rows(("1,234", "a.py"), ("12.0%", "a.py"), ("−3", "a.py"))
    p = proj(tmp_path, {"docs/r.md": report, "docs/r_provenance.md": prov})
    code, out, _ = run(p, capsys)
    assert code == 1
    assert "docs/r.md:3: no provenance row: 12%" in out and "stale row: 12.0%" in out
    assert "no provenance row: 1234" not in out and "no provenance row: -3" not in out


def test_several_reports_are_checked_with_no_report_argument(tmp_path, capsys):
    p = proj(tmp_path, {"docs/a.md": "# A\n\n5 sites.\n", "docs/a_provenance.md": "# A\n\n" + rows(("5", "a.py")),
                        "notes/b.md": "# B\n\n6 sites.\n", "notes/b_provenance.md": "# B\n\n" + rows(("7", "b.py"))},
             reports="[docs/*.md, notes/*.md]")
    code, out, _ = run(p, capsys)
    assert code == 1
    assert out.splitlines()[0] == ("docs/a.md: numbers read 1, without a provenance row 0, stale rows 0, "
                                   "bad table rows 0, missing images 0")
    assert "notes/b.md:3: no provenance row: 6" in out and "notes/b_provenance.md:5: stale row: 7" in out


# --- exit 2 -----------------------------------------------------------------------------------------------------------
GOOD = {"docs/a.md": "# A\n\n5 sites.\n", "docs/a_provenance.md": "# A\n\n" + rows(("5", "a.py"))}


def test_a_config_error_and_no_reports_key_exit_2(tmp_path, capsys):
    p = minimal_project(tmp_path / "a", CONFIG + "reports: [docs/x.txt]\n")
    code, _, err = run(p, capsys)
    assert code == 2 and "check_report: ERROR:" in err and "'reports'" in err
    code, _, err = run(minimal_project(tmp_path / "b"), capsys)
    assert code == 2 and "check_report: ERROR: no 'reports:' key" in err


def test_report_arguments_must_exist_and_match(tmp_path, capsys):
    p = proj(tmp_path, {**GOOD, "other/c.md": "x\n"})
    for arg, msg in (("docs/missing.md", "docs/missing.md: not found"),
                     ("other/c.md", "other/c.md: not matched by 'reports:'"),
                     ("docs/a_provenance.md", "docs/a_provenance.md: a provenance file, not a report")):
        code, out, err = run(p, capsys, "docs/a.md", arg)
        assert code == 2 and out.startswith("docs/a.md: numbers read 1,")   # the good one is still checked
        assert f"check_report: ERROR: {msg}" in err
    assert run(p, capsys, "./docs/a.md")[0] == 0 and run(p, capsys, str(p / "docs" / "a.md"))[0] == 0


def test_nothing_matching_exits_2(tmp_path, capsys):
    code, _, err = run(proj(tmp_path, {"docs/x.txt": "x\n"}), capsys)
    assert code == 2 and "no file matches 'reports:'" in err


@pytest.mark.parametrize("prov, msg", [
    (None, "docs/a_provenance.md: not found; a report's provenance file sits beside it"),
    ("# A\n\nSource notes only: a.py made 5.\n", "docs/a_provenance.md: no table with the columns Number and Source"),
    ("# A\n\n" + rows(("5 or 6", "a.py")), "docs/a_provenance.md:5: a Number cell holds one number or 'table N', "
                                          "got '5 or 6'"),
    ("# A\n\n" + rows(("", "a.py")), "docs/a_provenance.md:5: a Number cell holds one number or 'table N', got ''"),
])
def test_provenance_errors_exit_2_after_other_reports(tmp_path, capsys, prov, msg):
    files = {"docs/b.md": "# B\n\n5 sites.\n", "docs/a.md": "# A\n\n5 sites.\n",
             "docs/b_provenance.md": "# B\n\n" + rows(("5", "b.py"))}
    if prov is not None:
        files["docs/a_provenance.md"] = prov
    code, out, err = run(proj(tmp_path, files), capsys)
    assert code == 2 and out.startswith("docs/b.md: numbers read 1,")
    assert err.strip() == f"check_report: ERROR: {msg}"


def test_a_provenance_heading_matching_two_report_headings_exits_2(tmp_path, capsys):
    report = "# A\n\n## 1. Notes\n\n5 sites.\n\n# B\n\n## 2. Notes\n\n6 sites.\n"
    prov = "## Notes\n\n" + rows(("5", "a.py"))
    code, _, err = run(proj(tmp_path, {"docs/a.md": report, "docs/a_provenance.md": prov}), capsys)
    assert code == 2 and "docs/a_provenance.md:1: heading \"Notes\" matches 2 report headings" in err
    prov = "## Notes\n\nNotes only.\n\n# A\n\n" + rows(("5", "a.py")) + "\n# B\n\n" + rows(("6", "a.py"))
    assert run(proj(tmp_path / "x", {"docs/a.md": report, "docs/a_provenance.md": prov}), capsys)[0] == 0
    prov = "## 1. Notes\n\n" + rows(("5", "a.py")) + "\n## 2. Notes\n\n" + rows(("6", "a.py"))   # the full text
    assert run(proj(tmp_path / "y", {"docs/a.md": report, "docs/a_provenance.md": prov}), capsys)[0] == 0


def test_a_month_name_needs_its_capital():
    assert nums("The other 5 may be late; 6 May was not.") == ["5"]


def test_table_rows_before_the_first_heading_and_through_subheadings(tmp_path, capsys):
    report = ("| Site | Count |\n|---|---|\n| A | 14 |\n\nA total of 14.\n\n# B\n\n| Site | Count |\n|---|---|\n"
              "| B | 9 |\n\n## B.1 Detail\n\nAgain 9, and 14.\n")
    prov = rows(("table 1", "a.py, out/a.csv")) + "\n# B\n\n" + rows(("table 1", "b.py, out/b.csv"))
    code, out, _ = run(proj(tmp_path, {"docs/r.md": report, "docs/r_provenance.md": prov}), capsys)
    assert (code, out.splitlines()[-1]) == (0, "docs/r.md: numbers read 5, without a provenance row 0, stale rows 0, "
                                                "bad table rows 0, missing images 0")


# --- after the code review (0.18.0) -----------------------------------------------------------------------------------
@pytest.mark.parametrize("text, want", [
    ("```x``` is code.\n\nLater 5 sites.", ["5"]),             # an inline code span, not a fence
    ("````12```` and 3\nnext 4", ["3", "4"]),
    ("```r`x\n12\n```\n5", ["12"]),          # not a fence (a backtick after it); the bare ``` opens one to the end
    ("~~~ 12 ~~~\n13\n~~~\n5", ["5"]),        # a tilde fence's info string may hold anything
])
def test_a_backtick_fence_has_no_backtick_after_it(text, want):
    assert nums(text) == want


def test_headings_starting_with_a_year_or_only_a_number_stay_apart(tmp_path, capsys):
    from check_report import heading_key
    assert heading_key("2020 survey") == "2020 survey" and heading_key("2.3 Results") == "Results"
    assert heading_key("1850. Origins") == "1850. Origins" and heading_key("1.") == ""
    for name, report, prov in (
            ("years", "# 2020 survey\n\n5 sites.\n\n# 2021 survey\n\n6 sites.\n",
             "# 2020 survey\n\n" + rows(("5", "a.py")) + "\n# 2021 survey\n\n" + rows(("6", "b.py"))),
            ("bare", "# 1.\n\n5 sites.\n\n# 2.\n\n6 sites.\n",
             "# 1.\n\n" + rows(("5", "a.py")) + "\n# 2.\n\n" + rows(("6", "a.py")))):
        code, out, err = run(proj(tmp_path / name, {"docs/r.md": report, "docs/r_provenance.md": prov}), capsys)
        assert (code, err) == (0, ""), out
    code, out, _ = run(proj(tmp_path / "none", {"docs/r.md": "# 1.\n\n5 sites.\n",
                                                "docs/r_provenance.md": "# 3.\n\n" + rows(("5", "a.py"))}), capsys)
    assert code == 1 and 'heading "3." matches no report heading' in out     # an empty key needs the full text


def test_cell_counts_are_checked_only_in_provenance_tables(tmp_path, capsys):
    prov = "# A\n\n" + rows(("5", "a.py | b.py")) + "\nNotes:\n\n| a | b |\n|---|---|\n| only one |\n"
    code, out, _ = run(proj(tmp_path, {"docs/r.md": "# A\n\n5 sites.\n", "docs/r_provenance.md": prov}), capsys)
    assert code == 1 and "docs/r_provenance.md:5: table row: 3 cells, header has 2\n" in out
    assert out.count("table row:") == 1 and "bad table rows 1," in out


def test_a_link_reference_definition_is_a_target_and_an_optional_title():
    assert nums("[Update]: 12 sites closed in March.") == ["12"]
    defs = "[r1]: https://example.org/88 \"Title 4\"\n[r2]: <a b/9.html> (Title 5)\n[r3]: /x/7.png 'T 6'\n\n8"
    assert nums(defs) == ["8"]


def test_a_reference_list_ends_at_its_and():
    assert nums("Tables 2 and 3, 45 sites closed.") == ["45"]
    assert nums("Sections 2, 3 and 4 show 5.") == ["5"]
    assert nums("Tables 2, 3, and 4; figures 5 or 6; equations (7) and (8); §§ 9, 10.") == []


def test_a_byte_order_mark_does_not_hide_the_first_heading(tmp_path, capsys):
    report, prov = "# A\n\n| x | n |\n|---|---|\n| a | 5 |\n", "# A\n\n" + rows(("table 1", "a.py"))
    for name, bom_in in (("report", "docs/r.md"), ("provenance", "docs/r_provenance.md")):
        p = proj(tmp_path / name, {"docs/r.md": report, "docs/r_provenance.md": prov})
        (p / bom_in).write_text("﻿" + (p / bom_in).read_text(encoding="utf-8"), encoding="utf-8")
        code, out, _ = run(p, capsys)
        assert code == 0, out
    from check_report import read
    assert [h.text for h in read("﻿# A\n\n5").headings] == ["A"]


def test_code_spans_blockquotes_and_numeric_entities():
    assert nums("Use `<!--` to start, 12 sites, end with `-->`.") == ["12"]
    assert nums("> 1. first 5\n> 2. second\n>\n> 3. third 6") == ["5", "6"]
    assert nums("A dash &#8212; then 12, and &#x2014; then 7.") == ["12", "7"]


def test_a_heading_inside_a_blockquote_does_not_close_the_section(tmp_path, capsys):
    from check_report import read
    assert [h.text for h in read("## A\n\n> ## 3. Aside\n> no number\n\nthen 5").headings] == ["A"]
    assert nums("> ## 3. Aside with 4 sites") == ["4"]
    report = "## Results\n\n> ## Note\n> A caveat.\n\nThen 5 sites.\n\n| Site | Count |\n|---|---|\n| North | 7 |\n"
    prov = "## Results\n\n" + rows(("5", "scripts/count.py -> out/count.csv"), ("table 1", "out/sites.csv"))
    p = proj(tmp_path, {"docs/r.md": report, "docs/r_provenance.md": prov})
    code, out, _ = run(p, capsys)
    assert code == 0, out


def test_a_comment_ends_at_its_first_closer_even_with_a_backtick_inside():
    assert nums("<!-- a ` b --> 12 ` c\n13 sites\n-->") == ["12", "13"]
    assert nums("<!-- only an opener, 9") == ["9"]
