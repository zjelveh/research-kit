"""The code rules for new code (code rules spec §3, §5), on invented R and Python text: each rule, its exceptions, the
escapes and the messages."""
import subprocess
import sys

import pytest

import code_rules
from build_fixture import CONFIG, minimal_project, write
from kitlib import KitError, PLUGIN_ROOT, load_config

DESCRIBED_PY = "# Reads the panel and writes the summary table.\n"
DESCRIBED_R = "# Reads the panel and writes the summary table.\n"


def found(rel, text, lines=None, before=(), gone=None, cfg=None, quick=False):
    """(line, kind) of each finding; quick: the file is a quick question's script."""
    src = code_rules.read(rel, text, quick=quick)
    assert src is not None
    return [(f.line, f.kind) for f in code_rules.findings(src, lines, before, gone or code_rules.Gone(),
                                                           code_rules.lists(cfg))]


def of(kind, rel, text, **more):
    """The lines of one rule's findings."""
    return [n for n, k in found(rel, text, **more) if k == kind]


def shown(rel, text, **more):
    src = code_rules.read(rel, text)
    return [f.show(rel) for f in code_rules.findings(src, more.get("lines"), (), code_rules.Gone(),
                                                     code_rules.lists())]


# -- the rule file and the lists (§5) ---------------------------------------------------------------------------------

def test_the_rule_file_holds_every_rule_and_the_default_lists():
    rules = code_rules.kit_rules()
    checked = [r["id"] for r in rules["rules"] if r["checked"] == "commit"]
    assert checked == ["history", "commented", "suffix", "settings", "description", "nesting"]
    assert {r["checked"] for r in rules["rules"]} == {"commit", "review"}
    assert all(r["text"] and r["source"] and r["name"] for r in rules["rules"])
    assert rules["short_forms"] == ["se", "sd", "ci", "id", "n", "ols", "iv", "fe", "pre", "post", "x", "y", "i",
                                    "j", "k"]
    assert rules["settings_words"] == ["day", "week", "month", "quarter", "year"]
    assert rules["frequency_codes"] == ["D", "W", "M", "MS", "ME", "Q", "QS", "QE", "Y", "YS", "YE", "A", "AS"]
    assert rules["version_suffixes"] == ["_v<number>", "_new", "_old", "_tmp", "_final", "_fixed", "_bak"]
    assert [code_rules.label(k) for k in code_rules.KINDS] == [
        "comment history", "commented-out code", "version suffix", "settings word", "missing description", "nesting"]


def test_a_broken_rule_file_is_an_error(tmp_path, monkeypatch):
    bad = write(tmp_path / "code_rules.yml", "rules: []\nshort_forms: []\n")
    monkeypatch.setattr(code_rules, "RULES_FILE", bad)
    code_rules.kit_rules.cache_clear()
    try:
        with pytest.raises(KitError, match="code_rules.yml"):
            code_rules.kit_rules()
    finally:
        code_rules.kit_rules.cache_clear()


def test_the_projects_additions_join_the_kits_lists(tmp_path):
    p = minimal_project(tmp_path, CONFIG + "code:\n  short_forms: [scm]\n  fixed_names: [score_final]\n"
                                           "  settings_words: [semester]\n")
    lst = code_rules.lists(load_config(p))
    assert lst.short_forms[-1] == "scm" and "se" in lst.short_forms
    assert "semester" in lst.units and "month" in lst.units and "score_final" in lst.fixed
    assert code_rules.lists().fixed == frozenset()


def test_the_module_loads_neither_the_parameter_files_nor_the_pipeline():
    code = ("import sys; sys.path.insert(0, %r); import code_rules; "
            "print(sorted(m for m in ('kit_params', 'pipeline', 'lint_code', 'inputs', 'frozen') if m in sys.modules))"
            % str(PLUGIN_ROOT / "scripts"))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


# -- how lines are read -----------------------------------------------------------------------------------------------

def test_a_hash_inside_a_multi_line_string_is_not_a_comment():
    py = DESCRIBED_PY + 'NOTE = """\n# Approved on 2026-11-30\n# x = compute(y)\n"""\n'
    assert found("a.py", py) == []
    r = DESCRIBED_R + 'note <- "first line\n# Approved on 2026-11-30\n# x <- mean(y)\n"\n'
    assert found("a.R", r) == []


def test_a_file_that_does_not_parse_gives_nothing():
    assert code_rules.read("a.py", "def f(:\n    # 2026-11-30\n") is None


@pytest.mark.parametrize("text,whole", [
    ('x <- d[["a"]]\ny <- r"(a"b)"\nf <- function(v) {\n  `odd name` <- v  # (\n}\n', True),
    ("f <- function(v) {\n", False), ('x <- "open\n', False), ("x <- c(1))\n", False), ("x <- c(1]\n", False),
    ("y <- `odd\n", False)])
def test_an_r_text_is_complete_when_its_strings_close_and_its_brackets_pair_up(text, whole):
    assert code_rules.r_complete(code_rules.read("a.R", text)) is whole


def test_the_quick_question_header_is_exempt_from_rules_1_and_2():
    head = "# Question: What share of cases closed in 2019, as on 2026-12-01?\n# Date: 2026-12-27\n# Commit: 1a2b3c4\n"
    for rel, body in (("q.py", "print(1)\n"), ("q.R", "print(1)\n")):
        assert found(rel, head + body, quick=True) == []
        assert found(rel, "#!/usr/bin/env tool\n" + head + body, quick=True) == []
        assert of("history", rel, head + body + "# Date: 2026-12-27\n", quick=True) == [5]   # after the code


@pytest.mark.parametrize("head", [
    "# Question: What share of cases closed in 2019?\n# Design: compare the two counties.\n# Date: 2026-12-20\n"
    "# Commit: 1a2b3c4\n",
    "# Question: What share of cases closed in 2019,\n#   as against 2018?\n# Date: 2026-12-20\n# Commit: 1a2b3c4\n",
    "# Commit: 1a2b3c4\n# Date: 2026-12-20\n# Question: Who closed cases on 2026-12-01?\n# Date: 2026-12-21\n"])
def test_the_header_lines_are_found_anywhere_in_the_opening_comments(head):
    for rel in ("q.py", "q.R"):
        assert found(rel, head + "print(1)\n", quick=True) == []


def test_a_wrapped_question_is_part_of_the_header():
    head = ("# Question: How many cases closed between the first filing and\n"
            "#   2026-06-30, as the agency previously reported?\n# Date: 2026-12-20\n# Commit: 1a2b3c4\n")
    for rel in ("q.py", "q.R"):
        assert found(rel, head + "print(1)\n", quick=True) == []
        assert of("history", rel, head.replace("#   2026", "# 2026") + "print(1)\n", quick=True) == [2]


def test_the_header_counts_only_in_a_quick_questions_script():
    for rel in ("lib.py", "lib.R"):
        assert of("history", rel, "# Date: 2026-11-30 (approved)\nprint(1)\n") == [1]
        assert of("history", rel, "# Question: Why?\n# Date: 2026-12-20\n# Commit: 1a2b3c4\nprint(1)\n") == [2]
        assert of("history", rel, "# Reads.\n\n# Date: 2026-12-20\nprint(1)\n", quick=True) == [3]


# -- rule 1: history in comments --------------------------------------------------------------------------------------

@pytest.mark.parametrize("comment", [
    "Changed on 2026-11-30.", "Reads 2026-12-17-fta.csv.", "Reads fta_2026-12-17.csv.", "Approved by the team.",
    "approval pending", "The referee asked for this.", "Reviewer 2's point.", "Added for the R&R.",
    "From the second review round.", "Step 3 of the plan.", "Step3 of the plan.", "Task 2: weights.", "Phase 1",
    "Step 12.", "Previously the mean.", "No longer used.", "Now uses the median.", "This was changed.",
    "Fixed the bug in the join."])
def test_rule1_history_in_a_comment_is_refused(comment):
    assert of("history", "a.py", f"{DESCRIBED_PY}x = 1  # {comment}\n") == [2]
    assert of("history", "a.R", f"{DESCRIBED_R}# {comment}\nx <- 1\n") == [2]


@pytest.mark.parametrize("comment", [
    "Hogan (2022) finds the same.", "Data accessed 2026-11-30.", "Accessed on November 30, 2026.", "See D-125.",
    "step 3 of the loop", "Years 2019-2020 only.", "The 2026-11 extract.", "Reviews of the panel.",
    "Cases filed after March 3, 2009.", "Records from Jun 4, 2009 on.", "The window Mar 3 – Jun 4, 2009.",
    "Set 30 Nov 2009.", "Set Nov. 30, 2009.", "Used to drop ties.", "Runs Step1_Prepare_Data.R first.",
    "Reads Step12_panel.R."])
def test_rule1_allowed_text_passes(comment):
    assert of("history", "a.py", f"{DESCRIBED_PY}x = 1  # {comment}\n") == []
    assert of("history", "a.R", f"{DESCRIBED_R}# {comment}\nx <- 1\n") == []


def test_rule1_reads_docstrings_and_roxygen():
    py = '"""Builds the panel (approved 2026-11-30)."""\n\n\ndef f():\n    """Was changed for the referee."""\n' \
         '    return 1\n'
    assert of("history", "a.py", py) == [1, 5]
    r = "#' Fit the model.\n#' Previously used weights.\nfit <- function(d) d\n"
    assert of("history", "a.R", r) == [2]


def test_rule1_escape_reasons_are_not_read():
    py = DESCRIBED_PY + "x = 3  # literal: the value approved on 2026-11-30\ny = 1  # allowed: dated 2026-11-30\n"
    assert of("history", "a.py", py) == []
    r = DESCRIBED_R + "f <- function(x) x  # distinct: since the review round\n"
    assert of("history", "a.R", r) == []


def test_rule1_an_allowed_comment_passes_and_only_added_lines_count():
    assert of("history", "a.py", DESCRIBED_PY + "# Extract of 2026-11-30  # allowed: names the file\n") == []
    assert of("history", "a.R", DESCRIBED_R + "# Previously the mean.\nx <- 1\n", lines={3}) == []


# -- rule 2: commented-out code ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("comment", ["x = compute(y)", "total += 1", "rate: float = 0.5", 'df["share"]', "df.head()",
                                     "print(x)", "import os", "from a import b", "return x", "del d", "raise E",
                                     "assert x", "with open(p) as f: pass"])
def test_rule2_python_code_in_a_comment_is_refused(comment):
    assert of("commented", "a.py", f"{DESCRIBED_PY}# {comment}\nx = 1\n") == [2]


@pytest.mark.parametrize("comment", ["TODO: fix the weights", "noqa: E731", "Source: census", "Hogan (2022) finds",
                                     "Hogan (2022)", "literal: the seed", "type: ignore", "x", "42", "fmt: off",
                                     "pylint: disable=W0611", "num-ok", "input-ok: the maker", "release-ok: kept",
                                     "pragma: no cover", "Date: 2026-12", "The mean, then the median."])
def test_rule2_python_prose_and_directives_pass(comment):
    assert of("commented", "a.py", f"{DESCRIBED_PY}# {comment}\nx = 1\n") == []


def test_rule2_python_lines_are_joined_into_blocks():
    py = DESCRIBED_PY + "# for i in range(3):\n#     total = total + i\nx = 1\n"
    assert of("commented", "a.py", py) == [2]
    py = DESCRIBED_PY + "# result = compute(\n#     x, y)\nx = 1\n"
    assert of("commented", "a.py", py) == [2]
    py = DESCRIBED_PY + "# The steps, in order:\n# x = 1\nx = 1\n"
    assert of("commented", "a.py", py) == [3]


@pytest.mark.parametrize("row", ["# the mean of the panel, and then the median,", "# the mean of the panel (and then",
                                 "# result = compute(a,"])
def test_rule2_a_long_run_of_comment_lines_is_read_fast(row):
    import time
    py = DESCRIBED_PY + "\n".join([row] * 3000) + "\nx = 1\n"
    for lines in ({1500}, set(range(1, 3003)), None):
        start = time.monotonic()
        found("a.py", py, lines=lines)
        assert time.monotonic() - start < 3, (row, lines and len(lines))


def test_rule2_prose_lines_ending_in_commas_leave_the_tries_for_code():
    prose = "# the sample, as before, and then the panel,\n" * 34
    code = "# result = compute(panel,\n#                  weights)\n"
    py = DESCRIBED_PY + prose + code + "x = 1\n"
    assert of("commented", "a.py", py) == [36]
    assert of("commented", "a.py", py, lines={36, 37}) == [36]


def test_rule2_docstrings_are_not_checked():
    assert of("commented", "a.py", '"""Example:\n\nx = compute(y)\n"""\n') == []


@pytest.mark.parametrize("comment", ["x <- mean(y)", "df$share <- NULL", "x[[1]] <<- 2", "print(x)",
                                     "dplyr::filter(d, a > 1)", "library(dplyr)", "source(\"lib.R\")",
                                     "if (x > 0) {", "for (i in 1:3) {", "while (TRUE) {", "function(x) x",
                                     "return(x)", "d %>%", "d |>", "}", "} else {"])
def test_rule2_r_code_in_a_comment_is_refused(comment):
    assert of("commented", "a.R", f"{DESCRIBED_R}# {comment}\nx <- 1\n") == [2]


@pytest.mark.parametrize("comment", ["x = treatment indicator", "x <- the treatment indicator", "Hogan (2022)",
                                     "lm() fits the model (OLS)", "nolint start", "styler: off", "Input is the panel.",
                                     "Sets {a, b}", "literal: the seed", "If (as in most years) no cases, skip."])
def test_rule2_r_prose_and_directives_pass(comment):
    assert of("commented", "a.R", f"{DESCRIBED_R}# {comment}\nx <- 1\n") == []


def test_rule2_a_long_r_comment_with_wide_spaces_is_read_fast():
    import time
    words = "  ".join(["the", "mean", "of"] * 13 + ["it"]) + "   ."
    start = time.monotonic()
    assert of("commented", "a.R", f"{DESCRIBED_R}# x <- {words}!\nx <- 1\n") == [2]
    assert time.monotonic() - start < 2


def test_rule2_reads_whole_line_comments_only():
    assert of("commented", "a.R", DESCRIBED_R + "source(reader)  # source(), so the reader finds its place\n") == []
    assert of("commented", "a.py", DESCRIBED_PY + "y = f(x)  # print(x) shows it\nz = g(x)  # print(z)\n") == []


def test_rule2_roxygen_examples_hold_real_code():
    assert of("commented", "a.R", "#' Fit the model.\n#' @examples\n#' fit(d)\nfit <- function(d) d\n") == []


def test_rule2_an_allowed_comment_passes():
    assert of("commented", "a.R", DESCRIBED_R + "# x <- mean(y)  # allowed: the formula, for the reader\n") == []
    assert of("commented", "a.py", DESCRIBED_PY + "# print(x)  # allowed: how to see it\n") == []


# -- rule 3: version suffixes -----------------------------------------------------------------------------------------

def test_rule3_python_names_first_defined_with_a_suffix_are_refused():
    py = (DESCRIBED_PY + "# Fit.\ndef fit_v2(x_old, *, tol_TMP=0):\n    return x_old\n\n\n"
          "data_final = load()\ndf['rate_new'] = 1\ndf = df.assign(rate_fixed=1)\nfor row_bak in rows:\n    pass\n"
          "model_original = 1\nmodified = 2\nfit_v2b = 3\n")
    assert of("suffix", "a.py", py) == [3, 3, 3, 7, 8, 9, 10]


def test_rule3_r_names_first_defined_with_a_suffix_are_refused():
    r = (DESCRIBED_R + "# Fit.\nfit.v2 <- function(x_old, tol.TMP = 0) x_old\ndata.final <- read()\n"
         "df$rate_new <- 1\ndt[, rate_tmp := 1]\nd <- mutate(d, share_fixed = a / b)\n"
         "d <- dplyr::transmute(d, x_bak = 1)\nsq <- \\(y_v3) y_v3^2\nmodel_original <- 1\n")
    assert of("suffix", "a.R", r) == [3, 3, 3, 4, 5, 6, 7, 8, 9]


def test_rule3_a_named_argument_or_an_equals_sign_is_no_definition():
    r = DESCRIBED_R + "fit <- estimate(\n  data_final = d\n)\nx_new = 3\nf(x_new <- 2)\n"
    assert of("suffix", "a.R", r) == []


def test_rule3_old_names_fixed_names_and_moved_functions_pass(tmp_path):
    before = DESCRIBED_PY + "data_final = load()\n"
    assert of("suffix", "a.py", DESCRIBED_PY + "data_final = load(2)\n", lines={2}, before=[before]) == []
    p = minimal_project(tmp_path, CONFIG + "code:\n  fixed_names: [score_final]\n")
    assert of("suffix", "a.R", DESCRIBED_R + "score_final <- 1\n", cfg=load_config(p)) == []
    fit = DESCRIBED_R + "# Fit.\nfit_v2 <- function(a_tmp) {\n  a_tmp\n}\n"
    moved = code_rules.gone([("old.R", fit, "")])
    assert of("suffix", "a.R", fit, gone=moved) == []


def test_rule3_a_function_renamed_or_moved_under_a_suffixed_name_is_refused():
    r_before = "# Fits.\nfit <- function(d) {\n  lm(y ~ x, d)\n}\n"
    r_after = r_before.replace("fit <-", "fit_v2 <-")
    gone = code_rules.gone([("a.R", r_before, r_after)])
    assert of("suffix", "a.R", r_after, lines={2}, before=[r_before], gone=gone) == [2]
    gone = code_rules.gone([("a.R", r_before, "")])
    assert of("suffix", "b.R", r_before.replace("fit <-", "fit_final <-"), gone=gone) == [2]
    assert of("suffix", "b.R", r_before, gone=gone) == []                       # moved under its own name
    py_before = "# Fits.\n\n\ndef fit(d):\n    return d.mean()\n"
    py_after = py_before.replace("def fit(", "def fit_v2(")
    gone = code_rules.gone([("a.py", py_before, py_after)])
    assert of("suffix", "a.py", py_after, lines={4}, before=[py_before], gone=gone) == [4]
    kept = code_rules.gone([("a.py", py_before.replace("def fit(", "def fit_old("), "")])
    assert of("suffix", "b.py", py_before.replace("def fit(", "def fit_old("), gone=kept) == []


def test_rule3_a_moved_or_renamed_functions_new_names_are_read():
    before = "# Fits.\nfit <- function(d) {\n  lm(y ~ x, d)\n}\n"
    after = "# Fits.\nfit_model <- function(d_new) {\n  lm(y ~ x, d_new)\n}\n"
    gone = code_rules.gone([("a.R", before, after)])
    assert of("suffix", "a.R", after, lines={2, 3}, before=[before], gone=gone) == [2]
    gone = code_rules.gone([("a.R", before, "")])
    assert of("suffix", "b.R", after.replace("fit_model", "fit"), gone=gone) == [2]
    py_before = "# Fits.\n\n\ndef fit(d):\n    return d.mean()\n"
    py_after = "# Fits.\n\n\ndef fit(d_tmp):\n    return d_tmp.mean()\n"
    gone = code_rules.gone([("a.py", py_before, "")])
    assert of("suffix", "b.py", py_after, gone=gone) == [4]
    assert of("suffix", "b.py", py_before, gone=gone) == []


def test_rule3_a_question_that_ends_like_a_suffix_passes():
    py = DESCRIBED_PY + "is_new = 1\nis_final = 2\nhas_fixed = 3\nwas_old = 4\nARE_TMP = 5\nis_data_new = 6\nthis_new = 7\n"
    assert of("suffix", "a.py", py) == [7, 8]
    r = DESCRIBED_R + "is.new <- 1\nwere_bak <- 2\nis.data.final <- 3\n"
    assert of("suffix", "a.R", r) == [4]


def test_rule3_the_escape_goes_on_the_defining_line():
    assert of("suffix", "a.py", DESCRIBED_PY + "data_final = load()  # allowed: the name of the saved file\n") == []


# -- rule 4: settings words -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("line", ['m = df.resample("M").sum()', 'q = s.dt.to_period("Q")',
                                  'r = pd.period_range(a, b, freq="Q")', 'r = pd.date_range(a, periods=3, freq="2W")',
                                  'f = x.dt.floor("D")', 'g = pd.Grouper(key="date", freq="W-SUN")',
                                  'a = df.asfreq(freq="MS")', 'w = "60 days"', 'r = df.resample(rule="quarter")',
                                  'c = x.dt.ceil(freq="QS-DEC")', 'p = s.to_period("Y")', 'span = "1 year"'])
def test_rule4_python_units_that_set_a_calculation_are_refused(line):
    assert of("settings", "a.py", f"{DESCRIBED_PY}{line}\n") == [2]


@pytest.mark.parametrize("line", ['g = pd.Grouper(key="year")', 'd = pd.to_timedelta(x, unit="D")',
                                  'g = df.groupby("month")', 'y = df["year"]', 'label = "Rearrest within 3 years"',
                                  "r = x.round(2)", "r = round(x, 2)", 'c = pd.cut(x, b, labels=["1 year", "2 years"])',
                                  'm = a.merge(b, on="month")', 'u = df.resample(on="month", rule=step)',
                                  'ax.plot(x, y, label="60 days")'])
def test_rule4_python_columns_joins_and_the_datas_own_unit_pass(line):
    assert of("settings", "a.py", f"{DESCRIBED_PY}{line}\n") == []


@pytest.mark.parametrize("line", ['s <- seq(d0, d1, by = "month")', 'c <- cut(dates, "quarter")',
                                  'c <- cut(dates, breaks = "2 weeks")', 'f <- floor_date(d, "month")',
                                  'f <- lubridate::floor_date(d, unit = "week")', 'c <- ceiling_date(d, "year")',
                                  'r <- round_date(d, "day")', 'g <- difftime(a, b, units = "days")',
                                  'p <- period(3, units = "months")', 'u <- duration("2 weeks")', 'w <- "60 days"',
                                  'f <- dates %>% floor_date("month")', 'c <- d |> cut("quarter")',
                                  'f <- floor_date(x = d, "month")', 'p <- period(3, "months")',
                                  'u <- duration(2, "weeks")', 'f <- d %>% lubridate::floor_date("month")',
                                  'f <- d %>% floor_date(., "month")', 's <- seq(d0, d1, "month")',
                                  'c <- cut(d, br = "month")', 'g <- difftime(a, b, "UTC", "days")'])
def test_rule4_r_units_that_set_a_calculation_are_refused(line):
    assert of("settings", "a.R", f"{DESCRIBED_R}{line}\n") == [2]


def test_rule4_r_a_pipe_on_the_line_above_fills_the_first_argument():
    assert of("settings", "a.R", DESCRIBED_R + 'f <- dates %>%\n  floor_date("month")\n') == [3]
    assert of("settings", "a.R", DESCRIBED_R + 'f <- dates |>\n  # by month\n  round_date("month")\n') == [4]


@pytest.mark.parametrize("line", ['j <- left_join(a, b, by = "month")', "g <- group_by(d, year)",
                                  'c <- cut(x, breaks = c(0, 1), labels = c("1 year", "2 years"))',
                                  'n <- summarise(d, n = n(), .by = "year")', 'l <- "Rearrest within 3 years"',
                                  'm <- merge(a, b, by = "year")', 'y <- d[["year"]]', 'c <- cut(x, 3)',
                                  'p <- p + annotate("text", x = 1, y = 2, label = "60 days")',
                                  'j <- d %>% difftime(b, "UTC")', 'c <- d %>% cut(x = e, "month")',
                                  'f <- floor_date(d, unit = unit_name)', 'g <- d %>% paste("month")'])
def test_rule4_r_columns_joins_and_labels_pass(line):
    assert of("settings", "a.R", f"{DESCRIBED_R}{line}\n") == []


@pytest.mark.parametrize("line", ['span = "3M"', 'h = "10Y"', 'a = "2A"', 'r = s.rolling("30D").mean()',
                                  'q = "Q"', 'w = f("60D")'])
def test_rule4_python_frequency_codes_count_only_at_the_frequency_arguments(line):
    assert of("settings", "a.py", f"{DESCRIBED_PY}{line}\n") == []


@pytest.mark.parametrize("line", ['ax.plot(x, y, label="60 days")', 'c = pd.cut(x, b, labels=["1 year", "2 years"])',
                                  'f = pd.Categorical(x, levels=["1 year", "2 years"])', 'plt.xlabel("60 days")',
                                  'plt.ylabel("1 year")', 'plt.title("2 weeks")', 'ax.set_xlabel("60 days")',
                                  'ax.set_ylabel(ylabel="60 days")', 'ax.set_title("3 months")',
                                  'fig.suptitle("1 year")', 'ax.annotate("60 days", xy=(1, 2))',
                                  'ax.text(1, 2, "60 days")', 'plt.xticks(t, ["60 days"])',
                                  'plt.yticks(t, ["1 year"])', 'ax.set_xticks(t, ["60 days"])',
                                  'ax.set(xlabel="60 days", title="1 year")', 'ax.bar(x, y, tick_label=["60 days"])'])
def test_rule4_python_labels_may_hold_a_number_and_a_unit(line):
    assert of("settings", "a.py", f"{DESCRIBED_PY}{line}\n") == []


@pytest.mark.parametrize("line", ['p <- p + annotate("text", x = 1, y = 2, label = "60 days")',
                                  'f <- factor(x, levels = c("1 year", "2 years"))',
                                  'f <- factor(x, levels = c("1 year", "2 years"), labels = c("one", "two"))',
                                  'p <- p + labs(x = "60 days", y = "Share", title = "1 year", caption = "2 weeks")',
                                  'p <- p + xlab("60 days") + ylab("1 year") + ggtitle("2 weeks")',
                                  'g <- case_when(d < 365 ~ "1 year", TRUE ~ "2 years")',
                                  'g <- dplyr::case_when(\n  d < 365 ~\n    "1 year",\n  .default = "other"\n)',
                                  'g <- case_when(d < 365 ~ "a", .default = "2 years")',
                                  'g <- case_when(d < 365 ~ paste("1 year"), TRUE ~ "b")',
                                  'p <- p + scale_x_continuous(name = "60 days")'])
def test_rule4_r_labels_may_hold_a_number_and_a_unit(line):
    assert of("settings", "a.R", f"{DESCRIBED_R}{line}\n") == []


def test_rule4_a_number_and_a_unit_outside_labels_is_still_refused():
    assert of("settings", "a.py", DESCRIBED_PY + 'w = make_window("60 days", label="x")\n') == [2]
    assert of("settings", "a.R", DESCRIBED_R + 'w <- make_window("60 days", labels = "x")\n') == [2]
    assert of("settings", "a.R", DESCRIBED_R + 'g <- case_when(x == "60 days" ~ "a")\n') == [2]


def test_a_typed_values_escape_reason_is_not_read_as_history():
    assert of("history", "a.R", DESCRIBED_R + "k <- 7  # seven, literal: as the referee asked\n") == []
    assert of("history", "a.py", DESCRIBED_PY + "k = 7  # seven, literal: as the referee asked\n") == []
    assert of("settings", "a.R", DESCRIBED_R + 'c <- cut(d, "quarter")  # the literal: quarters\n') == [2]


def test_rule4_the_projects_settings_words_count(tmp_path):
    cfg = load_config(minimal_project(tmp_path, CONFIG + "code:\n  settings_words: [semester]\n"))
    assert of("settings", "a.R", DESCRIBED_R + 'c <- cut(d, "semester")\nw <- "2 semesters"\n', cfg=cfg) == [2, 3]
    assert of("settings", "a.R", DESCRIBED_R + 'c <- cut(d, "semester")\n') == []


def test_rule4_the_quarters_case_is_refused_at_its_lines():
    py = DESCRIBED_PY + 'd["quarter"] = d["date"].dt.to_period("Q")\nq = pd.period_range(a, b, freq="Q")\n' \
                        'n = d.groupby("quarter").size()\n'
    assert of("settings", "a.py", py) == [2, 3]


def test_rule4_takes_literal_not_allowed():
    assert of("settings", "a.py", DESCRIBED_PY + 'q = s.dt.to_period("Q")  # literal: the paper reports quarters\n') \
        == []
    assert of("settings", "a.py", DESCRIBED_PY + 'q = s.dt.to_period("Q")  # allowed: quarters\n') == [2]


# -- rule 5: a script or function without a description ---------------------------------------------------------------

@pytest.mark.parametrize("text, line", [
    ("import os\n", 1), ("\n\nimport os\n", 3), ("#!/usr/bin/env python3\nimport os\n", 2),
    ("# -*- coding: utf-8 -*-\nimport os\n", 2), ("import os  # the system\n# Reads the panel.\n", 1)])
def test_rule5_a_new_python_script_without_a_description_is_refused(text, line):
    assert of("description", "a.py", text) == [line]


@pytest.mark.parametrize("text", [
    DESCRIBED_PY + "import os\n", '"""Reads the panel."""\nimport os\n', "#!/usr/bin/env python3\n# Reads.\nimport os\n",
    "# Question: What share closed?\n# Date: 2026-12-27\n# Commit: 1a2b3c4\nprint(1)\n", "", "# only a comment\n",
    "\n"])
def test_rule5_a_described_or_empty_python_script_passes(text):
    assert of("description", "a.py", text) == []


def test_rule5_an_old_script_is_not_checked():
    assert of("description", "a.py", "import os\nimport re\n", lines={2}, before=["import os\n"]) == []


def test_rule5_r_scripts():
    assert of("description", "a.R", "# Recoding: maps old county codes to new ones.\nlibrary(dplyr)\n") == []
    assert of("description", "a.R", "#!/usr/bin/env Rscript\n# Geocoding: finds each court.\nlibrary(dplyr)\n") == []
    assert of("description", "a.R", "library(dplyr)\n") == [1]
    assert of("description", "a.R", "#!/usr/bin/env Rscript\nlibrary(dplyr)\n") == [2]
    assert of("description", "a.R", "#' The package's helpers.\nlibrary(dplyr)\n") == []
    assert of("description", "a.R", "library(dplyr)  # allowed: a loader only\n") == []


def lines(*rows):
    return "".join(r + "\n" for r in rows)


def test_rule5_python_functions():
    py = lines(
        "# Reads the panel and writes the summary table.",  # 1
        "",
        "def load(path):",                                   # 3: refused
        "    return path",
        "",
        "# Reads the panel; returns a frame.",
        "def read(p):",                                      # 7
        "    return p",
        "",
        "# Wraps it.",
        "@cache",
        "@trace",
        "def wrap(p):",                                      # 13: decorators may sit between
        "    return p",
        "",
        "def doc(p):",                                       # 16: a docstring
        '    """Returns p."""',
        "    return p",
        "",
        "# Not directly above.",
        "",
        "def gap(p):",                                       # 22: refused
        "    def inner(q):",                                 # nested: exempt
        "        return q",
        "    return inner(p)",
        "",
        "square = lambda v: v * v",
        "",
        "# A panel.",
        "class Panel:",
        "    def __init__(self):",                           # 31: exempt
        "        self.rows = []",
        "",
        "    def size(self):",                               # 34: refused
        "        return len(self.rows)",
        "",
        "    # Adds a row.",
        "    def add(self, r):",
        "        self.rows.append(r)")
    assert of("description", "a.py", py) == [3, 22, 34]


def test_rule5_a_function_named_main_needs_no_description():
    py = DESCRIBED_PY + "\n\ndef main():\n    return 1\n\n\ndef run():\n    return 2\n"
    assert of("description", "a.py", py) == [8]
    r = DESCRIBED_R + "main <- function() {\n  1\n}\nrun <- function() 2\n"
    assert of("description", "a.R", r) == [5]


def test_rule5_a_comment_between_the_decorators_and_the_def_counts():
    py = lines("# Reads the panel.", "", "@cache", "# The panel's size.", "def size():", "    return 1", "", "",
               "@cache  # a note on the cache", "def rows():", "    return 2", "", "", "# Above.", "@cache", "@trace",
               "# Between.", "@more", "def cols():", "    return 3")
    assert of("description", "a.py", py) == [10]


def test_rule5_r_functions():
    r = lines(
        "# Reads the panel and writes the summary table.",  # 1
        "",
        "load <- function(path) read(path)",                 # 3: refused
        "# Reads the panel.",
        "read_panel <- function(p) {",
        "  inner <- function(q) q",                          # nested: exempt
        "  inner(p)",
        "}",
        "#' Roxygen counts.",
        "fit <- function(d) d",
        "# Gap below.",
        "",
        "gap <- function(d) d",                              # 13: refused
        "sq <- \\(v) v^2")                                   # 14: refused
    assert of("description", "a.R", r) == [3, 13, 14]


def test_rule5_old_moved_and_renamed_functions_are_not_new():
    before = lines("import os", "", "", "def load(path):", "    return path")
    assert of("description", "a.py", before + "x = 1\n", lines={4, 5, 6}, before=[before]) == []
    new = lines("# Loads.", "", "def load(path):", "    return path")
    assert of("description", "a.py", new) == [3]
    assert of("description", "a.py", new, gone=code_rules.Gone(names=frozenset({"load"}))) == []
    tokens = code_rules.Gone(tokens=frozenset(tuple(b.tokens) for b in code_rules.near_copy.bodies(
        "b.py", "def old_name(path):\n    return path\n")))
    assert of("description", "a.py", new, gone=tokens) == []


def test_rule5_the_escape_survives_the_formatters():
    r = lines("# Loads.", "", "load_panel <- function(", "  path,", "  cols", ") {", "  # allowed: a thin wrapper",
              "  read(path)", "}")
    assert of("description", "a.R", r) == []
    assert of("description", "a.R", r.replace("  # allowed: a thin wrapper\n", "")) == [3]
    py = lines("# Loads.", "", "def load_panel(", "    path,", "    cols,", "):  # allowed: a thin wrapper",
               "    return path")
    assert of("description", "a.py", py) == []
    py = lines("# Loads.", "", "def load_panel(  # allowed: a thin wrapper", "    path,", "    cols,", "):",
               "    return path")
    assert of("description", "a.py", py) == []


# -- rule 6: nesting --------------------------------------------------------------------------------------------------

DEEP_PY = """# Walks the tree.
def walk(t):
    for a in t:
        while a:
            with open(a) as f:
                if f:
                    try:
                        x = 1
                    except E:
                        x = 2
                    return x
"""


def test_rule6_a_sixth_python_level_is_refused_at_its_opener():
    assert of("nesting", "a.py", DESCRIBED_PY + DEEP_PY) == [8]
    five = DEEP_PY.replace("                    try:\n                        x = 1\n                    except E:\n"
                           "                        x = 2\n", "                    x = 1\n")
    assert of("nesting", "a.py", DESCRIBED_PY + five) == []


def test_rule6_elif_is_not_else_if():
    chain = ("# Grades.\ndef grade(s):\n    for a in s:\n        while a:\n            with a:\n"
             "                if a > 3:\n                    x = 1\n                elif a > 2:\n                    x = 2\n"
             "                else:\n                    x = 3\n")
    assert of("nesting", "a.py", DESCRIBED_PY + chain) == []
    nested = chain.replace("                elif a > 2:\n                    x = 2\n                else:\n"
                           "                    x = 3\n",
                           "                else:\n                    if a > 2:\n                        x = 2\n")
    assert of("nesting", "a.py", DESCRIBED_PY + nested) == [10]


def test_rule6_r_counts_braces_only():
    r = (DESCRIBED_R + "# Walks.\nwalk <- function(t) {\n  for (a in t) {\n    while (a) {\n      if (a) {\n"
         "        if (b) {\n          if (c) {\n            x <- \"{ not a brace }\"\n          }\n        }\n      }\n"
         "    }\n  }\n}\n")
    assert of("nesting", "a.R", r) == [8]
    five = r.replace("          if (c) {\n            x <- \"{ not a brace }\"\n          }\n", "          x <- 1\n")
    assert of("nesting", "a.R", five) == []
    assert of("nesting", "a.R", r, lines={9}) == [8]                   # an added line inside an old sixth level


def test_rule6_tidy_evaluations_double_braces_are_one_level():
    r = (DESCRIBED_R + "# Walks.\nwalk <- function(t, col) {\n  for (a in t) {\n    while (a) {\n      if (a) {\n"
         "        x <- dplyr::summarise(a, m = mean({{ col }}))\n      }\n    }\n  }\n}\n")
    assert of("nesting", "a.R", r) == []
    assert of("nesting", "a.R", r.replace("{{ col }}", "{ { col }; col }")) == [7]       # two blocks
    r = r.replace("        x <- dplyr::summarise(a, m = mean({{ col }}))\n",
                  "        if (b) {\n          x <- dplyr::summarise(a, m = mean({{ col }}))\n        }\n")
    assert of("nesting", "a.R", r) == [8]                                               # one level


def test_rule6_the_branches_of_one_statement_give_one_finding():
    r = lines("# Reads.", "", "# Walks.", "walk <- function(a) {", " if (a) {", "  if (b) {", "   if (c) {",
              "    if (d) {", "     x", "    } else if (e) {", "     if (g) {", "      y", "     } else {", "      z",
              "     }", "    }", "   }", "  }", " }", "}")
    assert of("nesting", "a.R", r) == [11]


def test_rule6_the_escape_goes_on_the_opener():
    r = (DESCRIBED_R + "# Walks.\nwalk <- function(t) {\n  for (a in t) {\n    while (a) {\n      if (a) {\n"
         "        if (b) {\n          if (c) {  # allowed: the cases read best together\n            x <- 1\n"
         "          }\n        }\n      }\n    }\n  }\n}\n")
    assert of("nesting", "a.R", r) == []


# -- escapes: the whole statement, and the messages -------------------------------------------------------------------

def test_an_escape_covers_the_statement_it_ends():
    py = DESCRIBED_PY + 'q = s.dt.to_period(\n    "Q",\n)  # literal: the paper reports quarters\n'
    assert of("settings", "a.py", py) == []
    r = DESCRIBED_R + 'q <- floor_date(\n  d,\n  "quarter"\n) # literal: the paper reports quarters\n'
    assert of("settings", "a.R", r) == []
    r = DESCRIBED_R + 'q <- floor_date(\n  d,\n  "quarter" # literal: here\n,\n  x)\n'
    assert of("settings", "a.R", r) == []
    r = DESCRIBED_R + 'q <- floor_date(  # literal: not the end\n  d,\n  "quarter"\n)\n'
    assert of("settings", "a.R", r) == [4]


def test_an_r_escape_covers_a_pipe_with_comment_lines_inside():
    pipe = ("panel_final <- cases %>%\n  # keep the treated\n  filter(treated) %>%\n\n"
            "  summarise(n = n())  # allowed: the name of the saved panel\n")
    assert of("suffix", "a.R", DESCRIBED_R + pipe) == []
    assert of("suffix", "a.R", DESCRIBED_R + pipe.replace("  # allowed: the name of the saved panel", "")) == [2]


def test_an_r_escape_after_a_definitions_closing_brace_covers_only_that_line():
    """An escape after a function's closing } doesn't exempt its body, or its header."""
    body = ["# Loads.", "load <- function(path) {", "  # Previously the panel.", "  data_final <- read(path)",
            '  floor_date(data_final, "month")', "  data_final"]
    r = DESCRIBED_R + "\n".join(body) + "\n} # allowed: a wrapper\n"
    assert found("a.R", r) == [(4, "history"), (5, "suffix"), (6, "settings")]
    r = DESCRIBED_R + "\n".join(body) + "\n} # literal: a wrapper\n"
    assert of("settings", "a.R", r) == [6]
    bare = DESCRIBED_R + "\n" + "\n".join(body[1:]) + "\n} # allowed: a wrapper\n"
    assert of("description", "a.R", bare) == [3]                    # the header isn't covered either
    r = DESCRIBED_R + 'x <- lapply(xs, function(v) {\n  floor_date(v, "month")\n}) # literal: here\n'
    assert of("settings", "a.R", r) == [3]


def test_an_r_escape_covers_its_statement_but_not_the_lines_inside_its_braces():
    r = DESCRIBED_R + ('x <- tryCatch(\n  floor_date(d, "month"),\n  error = function(e) {\n    NA\n  }\n)  # literal: '
                       'monthly\n')
    assert of("settings", "a.R", r) == []
    r = DESCRIBED_R + ('x <- tryCatch(\n  floor_date(d, "month"),\n  error = function(e) {\n    floor_date(e, "week")\n'
                       '  }\n)  # literal: monthly\n')
    assert of("settings", "a.R", r) == [5]
    r = DESCRIBED_R + ('y <- if (floor_date(d, "month") > x) {\n  1\n} else {\n  floor_date(d, "week")\n}  # literal: '
                       'months\n')
    assert of("settings", "a.R", r) == [5]
    py = DESCRIBED_PY + 'x = attempt(\n    s.dt.floor("D"),\n    on_error=lambda e: (\n        None\n    ),\n)  # literal: daily\n'
    assert of("settings", "a.py", py) == []                          # Python's statement is its logical line


def test_an_r_escape_on_a_blocks_header_covers_the_header_only():
    r = DESCRIBED_R + ("load_final <- function(path,\n                       cols) { # allowed: a wrapper\n"
                       "  data_final <- read(path)\n}\n")
    assert found("a.R", r) == [(4, "suffix")]
    r = DESCRIBED_R + ("if (is_new(x) &&  # allowed: the cases read best together\n    ok) {\n"
                       "  # Previously the panel.\n  y <- 1\n}\n")
    assert of("history", "a.R", r) == [4]
    r = DESCRIBED_R + ('if (floor_date(d, "month") > x &&\n    ok) { # literal: the paper reports months\n'
                       '  y <- floor_date(d, "week")\n}\n')
    assert of("settings", "a.R", r) == [4]
    r = DESCRIBED_R + 'q <- floor_date(\n  d,\n  "quarter"\n) # literal: the paper reports quarters\n'
    assert of("settings", "a.R", r) == []                         # a statement with no block: all of it


def test_an_escape_counts_only_where_it_starts_a_comment():
    assert of("history", "a.py", DESCRIBED_PY + "x = 1  # Values allowed: 1 to 5. Approved 2026-11-30.\n") == [2]
    assert of("history", "a.R", DESCRIBED_R + "# Values allowed: 1 to 5. Approved 2026-11-30.\nx <- 1\n") == [2]
    assert of("suffix", "a.py", DESCRIBED_PY + "data_final = load()  # codes allowed: A, B\n") == [2]
    assert of("suffix", "a.R", DESCRIBED_R + "data_final <- load()  # codes allowed: A, B\n") == [2]
    assert of("settings", "a.py", DESCRIBED_PY + 'q = s.dt.to_period("Q")  # the literal: quarters\n') == [2]
    assert of("suffix", "a.py", DESCRIBED_PY + "data_final = load()  # noqa: E501  # allowed: the saved name\n") == []
    assert of("description", "a.R", "library(dplyr)  # loads, as allowed: here\n") == [1]


def test_the_typed_values_take_literal_anywhere_in_the_comment():
    src = code_rules.read("a.R", DESCRIBED_R + "k <- 7  # seven, literal: the count of record\n")
    assert 2 in src.escaped("typed") and 2 not in src.escaped("literal")
    reasons = code_rules.escape_reasons(src)
    assert reasons == [(2, "literal", "the count of record")]
    src = code_rules.read("a.py", DESCRIBED_PY + "x = 1  # Values allowed: 1 to 5\ny = 2  # allowed: why\n")
    assert code_rules.escape_reasons(src) == [(3, "allowed", "why")]


def test_each_message_names_the_rule_and_what_to_do():
    py = ("import os\n# Previously 2026-11-30.\n# print(x)\ndata_final = 1\nq = s.dt.to_period('Q')\n\n\n"
          "def load(p):\n    return p\n")
    assert shown("a.py", py) == [
        "a.py:1: missing description: say in comment lines at the top what the script reads, what it writes and "
        "which tables and figures it makes",
        "a.py:2: comment history: \"Previously\" belongs in the commit message, not in a comment",
        "a.py:3: commented-out code: delete it, since git keeps the old version, or write it as a sentence",
        "a.py:4: version suffix: data_final: name it for what it is, and make a variant an argument or a parameter",
        "a.py:5: settings word: 'Q' sets a unit of time: put it in the parameter file and read it with param()",
        "a.py:8: missing description: load(): add a comment directly above it, or a docstring, giving what goes "
        "in, what comes out and the units"]
    assert shown("a.py", DESCRIBED_PY + DEEP_PY)[-1] == (
        "a.py:8: nesting: a sixth level opens here: move the inner part into a function of its own")
