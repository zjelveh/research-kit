from pathlib import Path

import pytest

import lint_code
from build_fixture import CONFIG, git, minimal_project, write

HEADER = "# Parameters (research-kit).\n\n"
PARAMS = HEADER + """# Smallest group the tables report.
min_group_size: 20
# The cleaned panel.
analysis_data: 'data/clean/panel.csv'
"""
EXPLORE_PARAMS = HEADER + """# Start of the window, for one question.
q_start: '2016-01-01'
"""
OLD_R = """x <- read.csv(param("analysis_data"))
y <- x[x$cases > 30, ]
"""
QUESTION = "# Question: How many cases?\n# Date: 2026-11-24\n# Commit: 1a2b3c4\n"


@pytest.fixture
def project(tmp_path):
    p = minimal_project(tmp_path, CONFIG + "library: [analysis/R]\n")
    write(p / "analysis" / "params.yml", PARAMS)
    write(p / "analysis" / "explore" / "params.yml", EXPLORE_PARAMS)
    write(p / "analysis" / "R" / "lib.R", "load <- function() 1\n")
    write(p / "analysis" / "run.R", OLD_R)
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def stage(p, rel, text):
    write(p / rel, text)
    git(p, "add", rel)


def gate(p, capsys):
    code = lint_code.main(["--project", str(p), "--precommit"])
    return code, capsys.readouterr().out


def test_added_lines_with_typed_values_block_the_commit(project, capsys):
    stage(project, "analysis/run.R", OLD_R + 'z <- subset(y, year >= 2019 & p < 0.05)\nw <- "2016-07-01"\n'
                                              'write.csv(w, "out/result.csv")\n')
    code, out = gate(project, capsys)
    assert code == 1
    assert "analysis/run.R:3: typed number 2019" in out and "analysis/run.R:3: typed number 0.05" in out
    assert "analysis/run.R:4: typed date '2016-07-01'" in out
    assert "analysis/run.R:5: typed path 'out/result.csv'" in out
    assert ":2:" not in out                                   # 30 is on an old line


def test_allowed_numbers_and_strings_pass(project, capsys):
    stage(project, "analysis/run.R", OLD_R + 'a <- 2 * x^2 / 100 - 1 + 0 - b[1]\nsource("analysis/R/lib.R")\n'
                                              'lab <- paste0(a, "/", b)\nmsg <- "a / b of 3 cases"\n')
    assert gate(project, capsys) == (0, "")


def test_typed_numbers_include_scientific_and_negative(project, capsys):
    stage(project, "analysis/run.py", "tol = 1e-9\nshift = -3\nhalf = x * 0.5\n")
    code, out = gate(project, capsys)
    assert code == 1 and "typed number 1e-09" in out
    assert "analysis/run.py:2: typed number -3" in out and "analysis/run.py:3: typed number 0.5" in out


def test_a_literal_comment_allows_the_line(project, capsys):
    stage(project, "analysis/run.R", OLD_R + "set.seed(20261124)  # literal: the seed of record for the draft\n"
                                              "k <- 7  # literal:\n")
    code, out = gate(project, capsys)
    assert code == 1 and ":3:" not in out and "analysis/run.R:4: typed number 7" in out


def test_a_literal_anywhere_in_the_comment_allows_a_typed_value(project, capsys):
    stage(project, "analysis/run.R", OLD_R + "k <- 7  # seven, literal: the count of record\n")
    assert gate(project, capsys) == (0, "")


def test_a_value_that_is_a_parameter_is_named(project, capsys):
    stage(project, "analysis/run.py", 'df = load("data/clean/panel.csv")\nok = n >= 20\n')
    _, out = gate(project, capsys)
    assert "typed path 'data/clean/panel.csv' (it is param('analysis_data'))" in out
    assert "typed number 20 (it is param('min_group_size'))" in out


def test_parameter_names_are_checked(project, capsys):
    stage(project, "analysis/run.R", OLD_R + 'n <- param("min_case")\ns <- param("q_start")\nd <- param_path("nope")\n')
    stage(project, "analysis/explore/2026-11-24-q.R", QUESTION + 's <- param("q_start")\nm <- param("min_group_size")\n')
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.R:3: param('min_case') is in neither parameter file" in out
    assert "analysis/run.R:4: param('q_start') is an explore parameter" in out
    assert "analysis/run.R:5: param('nope') is in neither parameter file" in out
    assert "explore/2026-11-24-q.R" not in out


def test_parameter_file_problems_block_the_commit(project, capsys):
    stage(project, "analysis/params.yml", PARAMS + "start: 2016-01-01\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/params.yml:7: start:" in out and "single quotes" in out


def test_tests_archive_and_tooling_are_exempt(project, capsys):
    stage(project, "analysis/tests/test_run.py", "assert f(3) == 0.25\n")
    stage(project, "analysis/archive/old.R", "x <- 2019\n")
    stage(project, "analysis/archive/.renvignore", "*\n")
    stage(project, "renv/activate.R", "version <- '1.0.7'\nn <- 78\n")
    stage(project, ".claude/hooks/x.py", "n = 30\n")
    assert gate(project, capsys) == (0, "")


def test_package_numbers_may_be_defaults_or_named_constants(project, capsys):
    stage(project, "pkg/r/R/est.R", "MAX_ITER <- 500\nLEVELS <- c(0.9, 0.95)\nSETTINGS <- list(\n  tol = 1e-7,\n"
                                    "  draws = 999\n)\nest <- function(x, tol = 1e-9,\n"
                                    "                level = 0.95) {\n"
                                    "  x * 0.5\n}\n")
    stage(project, "pkg/python/src/m/core.py", "TOL = 1e-6\nLEVELS = (0.9, 0.95)\n\n"
                                               "def est(x, tol=1e-9, *, level=0.95):\n"
                                               "    return x * 0.5\n")
    code, out = gate(project, capsys)
    assert code == 1 and out.count("typed number 0.5") == 2
    for allowed in ("500", "1e-09", "0.95", "1e-06", "1e-07", "999", "0.9 "):
        assert allowed not in out


def test_package_strings_and_param_are_flagged(project, capsys):
    stage(project, "pkg/python/src/m/io.py", "DATA = 'data/raw/x.csv'\n\ndef save(p='out/t.csv'):\n    return p\n")
    stage(project, "pkg/r/R/io.R", 'load <- function(path = "data/raw/x.csv") read.csv(path)\n'
                                   'n <- function() param("min_group_size")\n')
    code, out = gate(project, capsys)
    assert code == 1 and "pkg/python/src/m/io.py:1: typed path 'data/raw/x.csv'" in out
    assert "pkg/python/src/m/io.py:3: typed path 'out/t.csv'" in out and "pkg/r/R/io.R:1: typed path" in out
    assert "pkg/r/R/io.R:2: param('min_group_size') in a package" in out


def test_python_docstrings_are_not_checked(project, capsys):
    stage(project, "analysis/R/run.py", '"""Reads data/raw/x.csv from 2016-01."""\n\ndef f():\n'
                                      '    """Uses 0.05."""\n    return 0\n')
    assert gate(project, capsys) == (0, "")


def test_python_that_does_not_parse_is_reported(project, capsys):
    stage(project, "analysis/run.py", "print 'old'\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.py:1: Python that does not parse" in out


def test_files_mode_checks_changed_lines_and_new_files(project, capsys):
    write(project / "analysis" / "run.R", OLD_R + "z <- 2019\n")
    write(project / "analysis" / "new.py", "a = 0.05\n")
    assert lint_code.main(["--project", str(project), "--files", "analysis/run.R", "analysis/new.py",
                           "analysis/gone.R"]) == 1
    out = capsys.readouterr().out
    assert "analysis/run.R:3: typed number 2019" in out and "analysis/new.py:1: typed number 0.05" in out
    assert ":2:" not in out
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/lib.R"]) == 0
    assert "code gate: nothing found" in capsys.readouterr().out


def test_all_counts_the_backlog_and_lists_files(project, capsys):
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("code gate backlog: 4 findings in 2 files (missing description 3, number 1)")
    assert "     2  analysis/run.R" in out and "     2  analysis/R/lib.R" in out
    assert lint_code.main(["--project", str(project), "--all", "analysis/run.R"]) == 0
    assert "analysis/run.R:2: typed number 30" in capsys.readouterr().out


def test_outside_a_project_exits_2(tmp_path, capsys):
    assert lint_code.main(["--project", str(tmp_path), "--all"]) == 2
    assert "lint_code: ERROR" in capsys.readouterr().err


def test_git_settings_cannot_switch_the_gate_off(project, capsys):
    for key, value in (("diff.external", "echo"), ("color.diff", "always"), ("diff.noprefix", "true"),
                       ("diff.mnemonicPrefix", "true"), ("diff.interHunkContext", "5")):
        git(project, "config", key, value)
    write(project / ".gitattributes", "*.R -diff\n")
    stage(project, "analysis/run.R", "z <- 2019\n" + OLD_R)
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.R:1: typed number 2019" in out and "typed number 30" not in out


def test_a_moved_file_counts_only_its_changed_lines(project, capsys):
    git(project, "mv", "analysis/run.R", "analysis/R/run.R")
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/R/run.R", OLD_R + "z <- 2019\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/R/run.R:3: typed number 2019" in out and ":2:" not in out


def test_a_file_that_is_not_utf8_does_not_crash_the_gate(project, capsys):
    for rel in ("analysis/latin.R", "analysis/tests/test_latin.R"):
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_bytes("# caf\xe9\nx <- 2019\n".encode("latin-1"))
        git(project, "add", rel)
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/latin.R:2: typed number 2019" in out and "test_latin" not in out


def test_a_byte_order_mark_is_fine(project, capsys):
    stage(project, "analysis/bom.py", "\ufeff# A start value.\nx = 0\n")
    stage(project, "analysis/params.yml", "\ufeff" + PARAMS)
    assert gate(project, capsys) == (0, "")


def test_format_strings_are_not_paths_and_date_times_are_dates(project, capsys):
    stage(project, "analysis/run.R", OLD_R + 'd <- as.Date(x, format = "%m/%d/%Y")\nr <- sprintf("%d/%d", a, b)\n'
                                              't <- as.POSIXct("2016-01-01 00:00")\n')
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.R:5: typed date '2016-01-01 00:00'" in out
    assert ":3:" not in out and ":4:" not in out


def test_whole_numbers_show_as_integers(project, capsys):
    stage(project, "analysis/run.R", OLD_R + "set.seed(20261124)\n")
    assert "analysis/run.R:3: typed number 20261124" in gate(project, capsys)[1]


def test_a_merge_counts_only_lines_new_to_both_parents(project, capsys):
    git(project, "checkout", "-q", "-b", "old")
    write(project / "analysis" / "old_branch.R", "k <- 2019\n")
    git(project, "add", "analysis/old_branch.R")
    git(project, "commit", "-q", "-m", "old work, from before the gate")
    git(project, "checkout", "-q", "main")
    write(project / "analysis" / "R" / "lib.R", "load <- function() 0\n")
    git(project, "commit", "-q", "-am", "main moves on")
    git(project, "merge", "-q", "--no-ff", "--no-commit", "old")
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/old_branch.R", "k <- 2019\nj <- 2020\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/old_branch.R:2: typed number 2020" in out and ":1:" not in out


def test_any_file_name_works(project, capsys):
    stage(project, "analysis/01 clean data.R", "x <- 2019\n")
    stage(project, 'analysis/say"hi.R', "y <- 2020\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/01 clean data.R:1: typed number 2019" in out
    assert 'analysis/say"hi.R:1: typed number 2020' in out
    git(project, "commit", "-q", "--no-verify", "-m", "names")
    write(project / "analysis" / "01 clean data.R", "x <- 2019\nz <- 2021\n")
    assert lint_code.main(["--project", str(project), "--files", "analysis/01 clean data.R"]) == 1
    out = capsys.readouterr().out
    assert "analysis/01 clean data.R:2: typed number 2021" in out and ":1:" not in out


def test_format_strings_still_name_files(project, capsys):
    stage(project, "analysis/run.R", OLD_R + 'p <- sprintf("%s/panel.csv", root)\n'
                                              'u <- "https://example.org/my%20data.csv"\n')
    stage(project, "analysis/run.py", 'p = "%s/panel.csv" % root\n')
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.R:3: typed path '%s/panel.csv'" in out
    assert "analysis/run.R:4: typed path 'https://example.org/my%20data.csv'" in out
    assert "analysis/run.py:1: typed path '%s/panel.csv'" in out


def test_files_mode_follows_a_staged_move(project, capsys):
    git(project, "mv", "analysis/run.R", "analysis/R/run.R")
    write(project / "analysis" / "R" / "run.R", OLD_R + "z <- 2019\n")
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/run.R"]) == 1
    out = capsys.readouterr().out
    assert "analysis/R/run.R:3: typed number 2019" in out and "typed number 30" not in out


def test_a_package_method_is_not_a_constant(project, capsys):
    stage(project, "pkg/r/R/model.R",
          'Model <- R6::R6Class("Model", list(\n  fit = function(x) {\n    x * 0.5\n  }\n))\n')
    code, out = gate(project, capsys)
    assert code == 1 and "pkg/r/R/model.R:3: typed number 0.5" in out


def test_files_mode_compares_with_a_given_base(project, capsys):
    start = git(project, "rev-parse", "HEAD").strip()
    write(project / "analysis" / "run.R", OLD_R + "z <- 2019\n")
    git(project, "commit", "-q", "-am", "committed without the hook")
    assert lint_code.main(["--project", str(project), "--files", "analysis/run.R"]) == 0
    capsys.readouterr()
    assert lint_code.main(["--project", str(project), "--files", "analysis/run.R", "--base", start]) == 1
    out = capsys.readouterr().out
    assert "analysis/run.R:3: typed number 2019" in out and "typed number 30" not in out
    assert lint_code.main(["--project", str(project), "--files", "analysis/run.R", "--base", "none"]) == 1
    assert "analysis/run.R:2: typed number 30" in capsys.readouterr().out
    assert lint_code.main(["--project", str(project), "--files", "analysis/run.R", "--base", "nosuch"]) == 2


def test_an_extension_alone_is_not_a_path(project, capsys):
    stage(project, "analysis/run.R", OLD_R + 'f <- paste0(name, ".csv")\ng <- Sys.glob("*.csv")\n'
                                              'h <- sprintf("%s.pdf", name)\nk <- sprintf("%s_panel.csv", x)\n')
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.R:6: typed path '%s_panel.csv'" in out
    assert ":3:" not in out and ":4:" not in out and ":5:" not in out


def test_a_parameter_file_the_kit_did_not_write_is_left_out(project, capsys):
    stage(project, "analysis/params.yml", "model:\n  lags: 3\n")
    stage(project, "analysis/run.R", OLD_R + "n <- 0\n")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 0
    assert "analysis/params.yml is not the kit's parameter file" in capsys.readouterr().err


def test_files_mode_reports_parameter_problems_once(project, capsys):
    write(project / "analysis" / "params.yml", PARAMS + "late: 2019-01-01\n")
    write(project / "analysis" / "run.R", OLD_R + "z <- 2019\n")
    assert lint_code.main(["--project", str(project), "--files", "analysis/run.R"]) == 1
    captured = capsys.readouterr()
    assert captured.out.count("late: needs a comment line") == 1 and "typed number 2019" in captured.out


def test_a_pipeline_script_defines_no_functions(project, capsys):
    stage(project, "analysis/run.R", OLD_R + "# Two places.\nfmt <- function(x) format(x, nsmall = 2)\n# Itself.\n"
                                              ".helper <- \\(x) x\ny <- sapply(seq_len(n), function(i) i + 1)\n")
    stage(project, "analysis/fit.py", "# Fits the model.\n# The spec.\nclass Spec:\n    pass\n\n\n# Estimates.\n"
                                      "def estimate(d):\n    return d\n\n\n# Runs it.\ndef main():\n    estimate(0)\n")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 1
    out, err = capsys.readouterr()
    assert "analysis/run.R:4: defines fmt() in a pipeline script" in out
    assert "analysis/run.R:6: defines .helper() in a pipeline script" in out and "analysis/run.R:7:" not in out
    assert "analysis/fit.py:3: defines Spec()" in out and "analysis/fit.py:8: defines estimate()" in out
    assert "main()" not in out and "Move each function into the library" in err


def test_functions_are_fine_in_the_library_explore_tests_packages_and_the_readers(project, capsys):
    stage(project, "analysis/R/fit.R", "# Estimates.\nestimate <- function(d) d\n")
    stage(project, "analysis/explore/2026-11-25-q.R", QUESTION + "helper <- function(d) d\n")
    stage(project, "analysis/tests/test_fit.R", "check <- function() TRUE\n")
    stage(project, "pkg/r/R/core.R", "# Itself.\ncore <- function(x) x\n")
    reader = (Path(lint_code.__file__).parents[1] / "templates" / "params" / "params.py").read_text()
    stage(project, "analysis/params.py", reader)
    assert gate(project, capsys) == (0, "")


def test_editing_an_old_function_in_a_pipeline_script_passes(project, capsys):
    write(project / "analysis" / "old.R", "fmt <- function(x) {\n  format(x)\n}\n")
    git(project, "add", "analysis/old.R")
    git(project, "commit", "-q", "-m", "before the rule")
    stage(project, "analysis/old.R", "fmt <- function(x) {\n  format(x, big.mark = ',')\n}\n")
    assert gate(project, capsys) == (0, "")


def test_an_old_functions_def_line_may_change_and_its_file_may_move(project, capsys):
    body = "".join(f"    step{i} = x  # step {i}\n" for i in range(8)) + "    return x\n"
    write(project / "analysis" / "old.py", "def fmt(x):\n" + body)
    git(project, "add", "analysis/old.py")
    git(project, "commit", "-q", "-m", "before the rule")
    stage(project, "analysis/old.py", "def fmt(x, digits=None):\n" + body)
    assert gate(project, capsys) == (0, "")
    git(project, "commit", "-q", "--no-verify", "-m", "an argument")
    git(project, "mv", "analysis/old.py", "analysis/older.py")
    stage(project, "analysis/older.py", "def fmt(x, digits=None):\n" + body + "\n\ndef pct(x):\n    return x\n")
    code, out = gate(project, capsys)
    assert code == 1 and "defines pct()" in out and "fmt" not in out
    stage(project, "analysis/older.py", "def fmt(x, digits=0):\n" + body)
    assert lint_code.main(["--project", str(project), "--files", "analysis/older.py"]) == 0


def test_named_lambdas_count_and_the_run_all_script_may_keep_a_helper(project, capsys):
    stage(project, "analysis/run.py", "fmt = lambda x: x\n")
    stage(project, "analysis/run_all.R", '# Runs the pipeline.\n# Runs one step.\nrun_step <- function(f) source(f)\n'
                                         'run_step("analysis/sims/run.R")\n')
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run.py:1: defines fmt()" in out and "run_all" not in out


def test_without_a_library_the_remedy_says_to_name_one(tmp_path, capsys):
    p = minimal_project(tmp_path, CONFIG + "library: []\n")
    write(p / "analysis" / "params.yml", PARAMS)
    git(p, "init", "-q", "-b", "main")
    stage(p, "analysis/run.R", "fmt <- function(x) x\n")
    assert lint_code.main(["--project", str(p), "--precommit"]) == 1
    assert "The project has no library yet" in capsys.readouterr().err


POOL_R = """# Keeps the charges with at least min_cases cases.
pool <- function(d, min_cases) {
  keep <- table(d$charge)
  d[d$charge %in% names(keep[keep >= min_cases]), ]
}
"""
POOL_COPY_R = """# Keeps the charges with at least k cases.
pool_strict <- function(x, k) {
  n <- table(x$charge)
  x[x$charge %in% names(n[n >= k]), ]
}
"""


def test_a_new_library_function_that_copies_another_is_blocked(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R)
    git(project, "commit", "-q", "-m", "pool")
    stage(project, "analysis/R/pools.R", POOL_COPY_R + "# The share released.\n"
                                         "rate <- function(d) mean(d$released, na.rm = TRUE)\n")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 1
    out, err = capsys.readouterr()
    assert out.strip() == ("analysis/R/pools.R:2: pool_strict() is a near copy of pool() (analysis/R/lib.R:3), "
                           "100% alike")
    assert "with an argument for what differs" in err and "ask which definition is right" in err
    assert "# distinct: <reason>" in err


def test_functions_leaving_a_file_dropped_from_the_library_are_moves(project, capsys):
    """A commit that deletes a library file, drops it from research.yml and splits its functions into new library
    files: the old near copies inside it are moved, not new (0.4.1)."""
    big = "# Adds one to each column.\nbig <- function(d) {\n" + "".join(f"  d$v{i} <- d$v{i} + 1\n" for i in range(40)) + "  d\n}\n"
    cfg = project / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text().replace("library: [analysis/R]", "library: [analysis/R, analysis/helpers.R]"))
    stage(project, "analysis/helpers.R", big + POOL_R + POOL_COPY_R)
    git(project, "add", ".claude/research.yml")
    git(project, "commit", "-q", "-m", "helpers")
    git(project, "rm", "-q", "analysis/helpers.R")
    cfg.write_text(cfg.read_text().replace("library: [analysis/R, analysis/helpers.R]", "library: [analysis/R]"))
    git(project, "add", ".claude/research.yml")
    stage(project, "analysis/R/big.R", big)
    stage(project, "analysis/R/pools.R", POOL_R + POOL_COPY_R)
    assert gate(project, capsys) == (0, "")


def test_distinct_lets_a_real_difference_through(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R)
    git(project, "commit", "-q", "-m", "pool")
    stage(project, "analysis/R/pools.R", POOL_COPY_R.replace("{\n", "{  # distinct: counts charges per court\n", 1))
    assert gate(project, capsys) == (0, "")


def test_old_library_functions_may_be_edited_and_two_new_copies_report_once(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R + POOL_COPY_R)
    code, out = gate(project, capsys)
    assert code == 1 and out.strip() == ("analysis/R/lib.R:8: pool_strict() is a near copy of pool() "
                                         "(analysis/R/lib.R:3), 100% alike")
    git(project, "commit", "-q", "--no-verify", "-m", "both, before the rule")
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R + POOL_COPY_R.replace("x, k", "x, k, by"))
    assert gate(project, capsys) == (0, "")


def test_moving_a_copy_from_a_script_into_the_library_is_checked(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R)
    write(project / "analysis" / "tables.py", "")
    git(project, "commit", "-q", "-m", "pool")
    stage(project, "analysis/R/table_pool.R", POOL_COPY_R)
    stage(project, "analysis/run.R", OLD_R + POOL_COPY_R)
    code, out = gate(project, capsys)
    assert "analysis/R/table_pool.R:2: pool_strict() is a near copy of pool()" in out
    assert "analysis/run.R:4: defines pool_strict() in a pipeline script" in out
    assert "analysis/run.R:4: pool_strict() is a near copy" not in out   # the gate compares library code only


def test_python_library_copies_and_the_files_and_all_modes(project, capsys):
    fn = ("# Keeps the charges with k cases.\ndef {name}(d, k):\n    keep = d.groupby('charge').size()\n"
          "    d = d[d.charge.isin(keep[keep >= k].index)]\n    d['female'] = d.sex == 'F'\n    return d\n")
    stage(project, "analysis/R/pools.py", fn.format(name="load_pool"))
    git(project, "commit", "-q", "-m", "pool")
    write(project / "analysis" / "R" / "figure_pool.py", fn.format(name="load") + "\n\n" +
          fn.format(name="load_again").replace("== 'F'", ".str[0].str.upper() == 'F'"))
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/figure_pool.py"]) == 1
    out = capsys.readouterr().out
    assert "analysis/R/figure_pool.py:2: load() is a near copy of load_pool() (analysis/R/pools.py:2), 100% alike" in out
    assert "analysis/R/figure_pool.py:10: load_again() is a near copy of load() (analysis/R/figure_pool.py:2), 90% alike" \
        in out
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    out = capsys.readouterr().out
    assert "near copy 2, number 1)" in out.splitlines()[0] and "     1  analysis/R/pools.py" in out


def test_moving_or_renaming_a_library_function_is_not_new(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R + POOL_COPY_R)
    git(project, "commit", "-q", "--no-verify", "-m", "an old near-copy pair")
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R)
    stage(project, "analysis/R/strict.R", POOL_COPY_R)                      # moved to its own file
    assert gate(project, capsys) == (0, "")
    git(project, "commit", "-q", "-m", "split")
    stage(project, "analysis/R/strict.R", POOL_COPY_R.replace("pool_strict", "pool_with_cutoff"))   # renamed
    assert gate(project, capsys) == (0, "")


def test_python_methods_old_and_new(project, capsys):
    fn = ("    # Keeps the charges with k cases.\n    def {name}(self, d, k):\n        keep = d.groupby('charge').size()\n"
          "        d = d[d.charge.isin(keep[keep >= k].index)]\n        return d\n")
    stage(project, "analysis/R/pools.py", "# The pools.\nclass Pools:\n" + fn.format(name="load"))
    git(project, "commit", "-q", "-m", "a class")
    stage(project, "analysis/R/pools.py", "# The pools.\nclass Pools:\n" + fn.format(name="load").replace("charge", "court"))
    assert gate(project, capsys) == (0, "")                                # editing an old method
    stage(project, "analysis/R/pools.py", "# The pools.\nclass Pools:\n" + fn.format(name="load") + "\n" +
          fn.format(name="again"))
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/R/pools.py:10: Pools.again() is a near copy of Pools.load()" in out
    stage(project, "analysis/R/pools.py", "# The pools.\nclass Pools:\n" + fn.format(name="load") + "\n" +
          fn.format(name="again").replace("k):", "k):  # distinct: counts by court in the appendix"))
    assert gate(project, capsys) == (0, "")


def test_the_later_of_two_new_copies_carries_the_mark(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R +
          POOL_COPY_R.replace("{\n", "{  # distinct: the appendix's stricter pool\n", 1))
    assert gate(project, capsys) == (0, "")


def test_files_mode_on_new_unchanged_ignored_and_oddly_named_library_files(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R)
    git(project, "commit", "-q", "-m", "pool")
    write(project / "analysis" / "R" / "untracked.R", POOL_COPY_R)
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/untracked.R"]) == 1
    assert "untracked.R:2: pool_strict() is a near copy of pool()" in capsys.readouterr().out
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/lib.R"]) == 0    # unchanged
    capsys.readouterr()
    write(project / ".gitignore", "analysis/R/ignored.R\n")
    write(project / "analysis" / "R" / "ignored.R", POOL_COPY_R.replace("pool_strict", "pool_ignored"))
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/ignored.R"]) == 1
    assert "ignored.R:2: pool_ignored() is a near copy" in capsys.readouterr().out
    import os
    odd = os.fsdecode(b"analysis/R/r\xe9g.R")
    write(project / odd, "rate <- function(d) mean(d$released, na.rm = TRUE)\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "--no-verify", "-m", "a name that isn't UTF-8")
    stage(project, "analysis/R/more.R", "share <- function(d) sum(d$held) / nrow(d)\n")
    assert gate(project, capsys)[0] in (0, 1)                                  # no crash
    assert lint_code.main(["--project", str(project), "--files", "analysis/R/more.R"]) in (0, 1)


def test_the_backlog_counts_each_function_with_an_earlier_copy(project, capsys):
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R + POOL_COPY_R +
          POOL_COPY_R.replace("pool_strict", "pool_third"))
    git(project, "commit", "-q", "--no-verify", "-m", "three alike")
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    assert "near copy 2," in capsys.readouterr().out.splitlines()[0]              # 3 alike: 2 findings


KIT_R = "# The paper's tables as plain data, written by research-kit.\n"


@pytest.mark.parametrize("name", ["plain_tables.R", "tex_tables.R"])
def test_the_kits_table_files_may_copy_a_library_function(project, capsys, name):
    """Adding the kit's file beside a project's own writer isn't refused; a new project function that copies one of
    the kit's is."""
    stage(project, "analysis/R/lib.R", "load <- function() 1\n" + POOL_R)
    git(project, "commit", "-q", "-m", "pool")
    stage(project, f"analysis/R/{name}", KIT_R + POOL_COPY_R)
    assert gate(project, capsys) == (0, "")
    assert lint_code.main(["--project", str(project), "--files", f"analysis/R/{name}"]) == 0
    capsys.readouterr()
    stage(project, f"analysis/R/{name}", POOL_COPY_R)                      # the project's own file of that name
    code, out = gate(project, capsys)
    assert code == 1 and f"analysis/R/{name}:2: pool_strict() is a near copy of pool()" in out


def test_a_new_function_that_copies_one_of_the_kits_table_files_is_blocked(project, capsys):
    stage(project, "analysis/R/tables/plain_tables.R", KIT_R + POOL_COPY_R)
    stage(project, "analysis/R/a_pool.R", POOL_R)                           # in the same commit
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/R/a_pool.R:2: pool() is a near copy of pool_strict() " \
        "(analysis/R/tables/plain_tables.R:3), 100% alike" in out
    git(project, "commit", "-q", "--no-verify", "-m", "both")
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    assert "near copy 1)" in capsys.readouterr().out.splitlines()[0]        # once, at the project's function


def test_a_finding_that_names_a_file_that_is_not_utf8_is_shown(project, capsys):
    import os
    odd = os.fsdecode(b"analysis/R/r\xe9g.R")
    write(project / odd, POOL_R)
    git(project, "add", "-A")
    git(project, "commit", "-q", "--no-verify", "-m", "a name that isn't UTF-8")
    stage(project, "analysis/R/new.R", POOL_COPY_R)
    code, out = gate(project, capsys)
    assert code == 1 and "pool_strict() is a near copy of pool()" in out


def test_a_form_feed_does_not_hide_a_new_pipeline_function(project, capsys):
    write(project / "analysis" / "run2.R", "x <- 1\n\x0c\n")
    git(project, "add", "analysis/run2.R")
    git(project, "commit", "-q", "-m", "a form feed")
    stage(project, "analysis/run2.R", "x <- 1\n\x0c\nhelper <- function(d) d\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/run2.R:3: defines helper() in a pipeline script" in out


# Archived R code carries a .renvignore, so renv.lock leaves its packages out (spec 2026-11-27-renv-archive).

def renv_findings(out):
    return [line for line in out.splitlines() if ".renvignore:1: " in line]


def test_archived_r_code_without_a_renvignore_blocks(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    code, out = gate(project, capsys)
    assert code == 1
    assert renv_findings(out) == [
        "archive/.renvignore:1: missing, and archive/ holds R code; renv would record its packages in renv.lock. "
        "Add it with the one line *: printf '*\\n' > archive/.renvignore && git add -- archive/.renvignore"]


def test_a_renvignore_staged_or_committed_passes(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "archive/.renvignore", "# renv leaves archived code out\n*  \n")
    assert gate(project, capsys) == (0, "")
    git(project, "commit", "-q", "-m", "archive")
    stage(project, "archive/y.R", "library(xts)\n")
    assert gate(project, capsys) == (0, "")


def test_a_renvignore_without_a_star_line_blocks(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "archive/.renvignore", "old.R\n")
    code, out = gate(project, capsys)
    assert code == 1
    assert renv_findings(out) == ["archive/.renvignore:1: has no line *, and archive/ holds R code; renv would "
                                  "record its packages in renv.lock. Add the line *"]
    stage(project, "archive/.renvignore", "/*\n")
    assert gate(project, capsys) == (0, "")


def test_one_finding_per_outermost_archive_folder(project, capsys):
    stage(project, "archive/a.R", "library(zoo)\n")
    stage(project, "archive/b.Rmd", "```{r}\nlibrary(xts)\n```\n")
    stage(project, "archive/old/legacy/c.R", "library(sf)\n")
    stage(project, "analysis/Legacy/d.qmd", "```{r}\nlibrary(sp)\n```\n")
    stage(project, "analysis/retired/e.Rnw", "<<>>=\nlibrary(sp)\n@\n")
    _, out = gate(project, capsys)
    assert [line.split(":1: ")[0] for line in renv_findings(out)] == [
        "analysis/Legacy/.renvignore", "analysis/retired/.renvignore", "archive/.renvignore"]


def test_a_move_into_an_archive_folder_counts_and_a_deletion_does_not(project, capsys):
    (project / "analysis" / "_archive").mkdir()
    git(project, "mv", "analysis/run.R", "analysis/_archive/run.R")
    _, out = gate(project, capsys)
    assert [line.split(":1: ")[0] for line in renv_findings(out)] == ["analysis/_archive/.renvignore"]
    git(project, "reset", "-q", "--hard")
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "archive/.renvignore", "*\n")
    git(project, "commit", "-q", "-m", "archive")
    git(project, "rm", "-q", "archive/.renvignore", "archive/x.R")
    assert gate(project, capsys) == (0, "")


def test_python_projects_tooling_and_other_files_are_not_checked(project, capsys):
    stage(project, "renv/archive/x.R", "library(zoo)\n")
    stage(project, ".hidden/archive/x.R", "library(zoo)\n")
    stage(project, "archive/notes.md", "old notes\n")
    stage(project, "archive/x.py", "import zoo\n")
    assert gate(project, capsys) == (0, "")
    cfg = project / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text().replace("languages: [r]", "languages: [python]"))
    git(project, "add", ".claude/research.yml")
    stage(project, "archive/x.R", "library(zoo)\n")
    assert gate(project, capsys) == (0, "")


def test_all_lists_archive_folders_without_a_renvignore(project, capsys):
    write(project / "archive" / "x.R", "library(zoo)\n")
    write(project / "archive" / "y.R", "library(xts)\n")
    write(project / "analysis" / "legacy" / "z.Rmd", "```{r}\nlibrary(sf)\n```\n")
    write(project / "analysis" / "legacy" / ".renvignore", "*\n")
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("code gate backlog: 5 findings in 3 files (missing description 3, number 1, renvignore 1)")
    assert "     1  archive/.renvignore" in out
    assert lint_code.main(["--project", str(project), "--all", "archive/x.R"]) == 0
    assert "code gate: nothing found" in capsys.readouterr().out


def test_renv_reads_the_star_line_as_renv_does(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    for text, blocks in [(" *\n", True), ("* # all\n", True), ("*  \r\n", False), ("\ufeff*", False),
                         ("# renv\n/*\n", False)]:
        stage(project, "archive/.renvignore", text)
        assert (gate(project, capsys)[0] == 1) is blocks, text


def test_all_the_file_types_renv_reads(project, capsys):
    for name in ("a.RMD", "b.Rmarkdown", "c.QMD", "d.rnw", ".Rprofile"):
        stage(project, f"archive/{name}", "library(zoo)\n")
        _, out = gate(project, capsys)
        assert [line.split(":1: ")[0] for line in renv_findings(out)] == ["archive/.renvignore"], name
        git(project, "rm", "-q", "--cached", f"archive/{name}")
    stage(project, "legacy/x.py", "import zoo\n")
    stage(project, "docs/x.R", "library(zoo)\n")
    assert gate(project, capsys) == (0, "")


def test_a_renvignore_on_disk_but_not_staged_is_named(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    write(project / "archive" / ".renvignore", "*\n")
    _, out = gate(project, capsys)
    assert renv_findings(out) == ["archive/.renvignore:1: not in the commit, and archive/ holds R code; renv would "
                                  "record its packages in renv.lock. Stage it: git add -- archive/.renvignore"]


def test_a_folder_name_with_a_space_is_quoted(project, capsys):
    stage(project, "old code/archive/x.R", "library(zoo)\n")
    _, out = gate(project, capsys)
    assert "printf '*\\n' > 'old code/archive/.renvignore' && git add -- 'old code/archive/.renvignore'" in out


def test_the_remedy_says_to_snapshot_and_the_count_includes_the_finding(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "analysis/run2.R", "# The cutoff.\nn <- 30\n")
    code = lint_code.main(["--project", str(project), "--precommit"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.startswith("code gate: 2 findings.")
    assert "renv::snapshot()" in captured.err


def test_deleting_or_breaking_the_renvignore_while_r_code_stays_blocks(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "archive/.renvignore", "*\n")
    git(project, "commit", "-q", "-m", "archive")
    git(project, "rm", "-q", "archive/.renvignore")
    assert renv_findings(gate(project, capsys)[1])[0].startswith("archive/.renvignore:1: missing")
    git(project, "reset", "-q", "--hard")
    stage(project, "archive/.renvignore", "old.R\n")
    assert renv_findings(gate(project, capsys)[1])[0].startswith("archive/.renvignore:1: has no line *")


def test_a_merge_that_brings_archived_r_code_blocks(project, capsys):
    git(project, "checkout", "-q", "-b", "side")
    stage(project, "archive/x.R", "library(zoo)\n")
    git(project, "commit", "-q", "--no-verify", "-m", "side")
    git(project, "checkout", "-q", "main")
    stage(project, "notes.txt", "x\n")
    git(project, "commit", "-q", "-m", "main")
    git(project, "merge", "-q", "--no-commit", "--no-ff", "side")
    assert [line.split(":1: ")[0] for line in renv_findings(gate(project, capsys)[1])] == ["archive/.renvignore"]


def test_all_reads_untracked_files_and_skips_ignored_ones(project, capsys):
    write(project / ".gitignore", "scratch/\n")
    write(project / "scratch" / "archive" / "x.R", "library(zoo)\n")
    write(project / "legacy" / "y.R", "library(zoo)\n")
    write(project / "retired" / "z.R", "library(zoo)\n")
    write(project / "retired" / ".renvignore", "old.R\n")
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    out = capsys.readouterr().out
    assert "renvignore 2" in out and "legacy/.renvignore" in out and "retired/.renvignore" in out
    assert "scratch" not in out


def test_whitespace_renv_does_not_strip_still_blocks(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    for text, blocks in [("* \n", True), ("#\x0c*\n", True), ("#\r*", False)]:
        stage(project, "archive/.renvignore", text)
        assert (gate(project, capsys)[0] == 1) is blocks, repr(text)


def test_moving_the_renvignore_away_blocks(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "archive/.renvignore", "*\n")
    git(project, "commit", "-q", "-m", "archive")
    git(project, "mv", "archive/.renvignore", "archive/renvignore.bak")
    assert renv_findings(gate(project, capsys)[1])[0].startswith("archive/.renvignore:1: missing")


def test_a_renvignore_that_is_a_folder_or_a_link_is_named(project, capsys):
    stage(project, "archive/x.R", "library(zoo)\n")
    stage(project, "archive/.renvignore/inner.txt", "*\n")
    assert renv_findings(gate(project, capsys)[1])[0].startswith("archive/.renvignore:1: is not a plain file")
    git(project, "rm", "-q", "-r", "--cached", "archive/.renvignore")
    write(project / "keep.txt", "*\n")
    (project / "legacy").mkdir()
    (project / "legacy" / ".renvignore").symlink_to("../keep.txt")
    stage(project, "legacy/y.R", "library(zoo)\n")
    git(project, "add", "legacy/.renvignore")
    assert any(line.startswith("legacy/.renvignore:1: is not a plain file")
               for line in renv_findings(gate(project, capsys)[1]))


def test_a_folder_that_looks_like_an_index_stage_is_read(project, capsys):
    stage(project, "0:old/archive/x.R", "library(zoo)\n")
    stage(project, "0:old/archive/.renvignore", "*\n")
    assert gate(project, capsys) == (0, "")


def test_table_settings_give_no_hints(project, capsys):
    stage(project, "analysis/params.yml", PARAMS + "# Decimals in tables.\ntable_decimals: 3\n")
    stage(project, "analysis/run.py", "k = 3\nok = n >= 20\n")
    _, out = gate(project, capsys)
    assert "analysis/run.py:1: typed number 3\n" in out + "\n" and "param('table_decimals')" not in out
    assert "typed number 20 (it is param('min_group_size'))" in out


# -- the code rules (code rules spec §3) -------------------------------------------------------------------------------

def test_the_code_rules_print_beside_the_typed_values(project, capsys):
    stage(project, "analysis/run.R", OLD_R + "# Changed on 2026-11-30.\nz <- 2019\n# z <- mean(y)\n")
    stage(project, "analysis/R/clean.py", "import os\n\n\ndef load_v2(path):\n    return path\n")
    code = lint_code.main(["--project", str(project), "--precommit"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.splitlines() == [
        "analysis/R/clean.py:1: missing description: say in comment lines at the top what the script reads, what "
        "it writes and which tables and figures it makes",
        "analysis/R/clean.py:4: version suffix: load_v2: name it for what it is, and make a variant an argument or a "
        "parameter",
        "analysis/R/clean.py:4: missing description: load_v2(): add a comment directly above it, or a docstring, "
        "giving what goes in, what comes out and the units",
        "analysis/run.R:4: typed number 2019",
        "analysis/run.R:3: comment history: \"2026-11-30\" belongs in the commit message, not in a comment",
        "analysis/run.R:5: commented-out code: delete it, since git keeps the old version, or write it as a sentence"]
    assert "code gate: 6 findings." in captured.err and "`# allowed: <reason>`" in captured.err
    assert "/kit:code" in captured.err


def test_a_quick_questions_header_passes_with_other_lines_between_and_only_there(project, capsys):
    head = ("# Question: What share of cases closed by the end\n#   of the year?\n# Design: compare the counties.\n"
            "# Date: 2026-12-20\n# Commit: 1a2b3c4\n")
    stage(project, "analysis/explore/closed.R", head + "x <- 1\n")
    stage(project, "analysis/explore/closed.py", head + "x = 1\n")
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/R/dates.R", "# Date: 2026-11-30 (approved)\nx <- 1\n")
    code, out = gate(project, capsys)
    assert code == 1 and out.splitlines() == [
        'analysis/R/dates.R:1: comment history: "2026-11-30" belongs in the commit message, not in a comment']


def test_the_code_rules_read_only_added_lines(project, capsys):
    write(project / "analysis" / "old.R", "# Set 2026-11-30.\nfit_v2 <- function(x) x\n# print(x)\n")
    git(project, "add", "analysis/old.R")
    git(project, "commit", "-q", "-m", "old code, committed without the hook")
    stage(project, "analysis/old.R", "# Set 2026-11-30.\nfit_v2 <- function(x) x + 1\n# print(x)\n")
    assert gate(project, capsys) == (0, "")


def test_review_cases_noqa_todo_and_citations_pass(project, capsys):
    stage(project, "analysis/run.py", "# Reads the panel, after Hogan (2022).\nimport os  # noqa: F401\n\n"
                                      "# TODO: weights\nimport re  # noqa: E402\n# Source: census\n")
    assert gate(project, capsys) == (0, "")


def test_review_cases_joins_grouper_and_timedelta_pass_and_settings_words_block(project, capsys):
    stage(project, "analysis/join.R", OLD_R.replace("x <-", "# Joins the panel.\nx <-", 1)
          + 'j <- dplyr::left_join(x, y, by = "month")\nq <- floor_date(d, "quarter")\n')
    stage(project, "analysis/join.py", '# Joins the panel.\ng = d.groupby(pd.Grouper(key="year"))\n'
                                       'td = pd.to_timedelta(d["days"], unit="D")\nq = d["date"].dt.to_period("Q")\n')
    code, out = gate(project, capsys)
    assert code == 1 and out.count("settings word") == 2
    assert "analysis/join.R:5: settings word: 'quarter'" in out and "analysis/join.py:4: settings word: 'Q'" in out


def test_an_escape_the_formatter_moved_still_counts(project, capsys):
    stage(project, "analysis/run.R", OLD_R + "z <- f(\n  a,\n  2019\n) # literal: the first year of the extract\n")
    stage(project, "analysis/R/fit.R", "# Fits the models.\n\nfit_v2 <- function(\n  data,\n  formula\n) {\n"
                                       "  # allowed: the saved model's name\n  lm(formula, data)\n}\n")
    stage(project, "analysis/R/fit.py", "# Fits.\n\n\ndef fit_v2(\n    data,\n    formula,\n):  # allowed: the "
                                        "saved model's name\n    return data\n")
    assert gate(project, capsys) == (0, "")


def test_the_code_rules_in_a_merge_count_only_lines_new_to_both_parents(project, capsys):
    git(project, "checkout", "-q", "-b", "old")
    write(project / "analysis" / "old_branch.R", "# Set 2026-11-30.\nk <- 1\n")
    git(project, "add", "analysis/old_branch.R")
    git(project, "commit", "-q", "-m", "old work, from before the rules")
    git(project, "checkout", "-q", "main")
    write(project / "analysis" / "R" / "lib.R", "load <- function() 0\n")
    git(project, "commit", "-q", "-am", "main moves on")
    git(project, "merge", "-q", "--no-ff", "--no-commit", "old")
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/old_branch.R", "# Set 2026-11-30.\nk <- 1\n# Previously 0.\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/old_branch.R:3: comment history" in out and ":1:" not in out


def test_a_moved_file_or_function_is_not_new(project, capsys):
    write(project / "analysis" / "R" / "helpers.R", "load <- function() 1\nfit_v2 <- function(a_tmp) {\n  a_tmp\n}\n")
    write(project / "analysis" / "old.R", "z <- 1\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "old code")
    git(project, "mv", "analysis/old.R", "analysis/R/old.R")
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/R/helpers.R", "load <- function() 1\n")
    stage(project, "analysis/R/models.R", "# The models.\nfit_v2 <- function(a_tmp) {\n  a_tmp\n}\n")
    assert gate(project, capsys) == (0, "")


@pytest.mark.parametrize("rel,text,old,new", [
    ("analysis/R/fit.R", "# Fits.\nfit <- function(d) {\n  lm(y ~ x, d)\n}\n", "fit <-", "fit_v2 <-"),
    ("analysis/R/fit.py", "# Fits.\n\n\ndef fit(d):\n    return d.mean()\n", "def fit(", "def fit_v2(")])
def test_a_function_renamed_with_a_suffix_is_refused(project, capsys, rel, text, old, new):
    write(project / rel, text)
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "fit")
    stage(project, rel, text.replace(old, new))
    code, out = gate(project, capsys)
    assert code == 1 and "version suffix: fit_v2:" in out


def test_a_function_moved_to_a_new_file_under_a_suffixed_name_is_refused(project, capsys):
    write(project / "analysis" / "R" / "fit.R", "# Fits.\nfit <- function(d) {\n  lm(y ~ x, d)\n}\n")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "fit")
    git(project, "rm", "-q", "analysis/R/fit.R")
    stage(project, "analysis/R/models.R", "# The models.\nfit_final <- function(d) {\n  lm(y ~ x, d)\n}\n")
    code, out = gate(project, capsys)
    assert code == 1 and "analysis/R/models.R:2: version suffix: fit_final:" in out


def test_files_mode_and_the_backlog_learn_the_new_kinds(project, capsys):
    write(project / "analysis" / "new.py", "# Previously the mean.\nx = 1\n")
    assert lint_code.main(["--project", str(project), "--files", "analysis/new.py"]) == 1
    assert "analysis/new.py:1: comment history" in capsys.readouterr().out
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "committed without the hook")
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == ("code gate backlog: 5 findings in 3 files (missing description 3, comment "
                                   "history 1, number 1); formatting not counted: scaffold.py add-format turns "
                                   "the check on, when the user says so")


def test_a_python_file_that_does_not_parse_gets_only_the_parse_finding(project, capsys):
    stage(project, "analysis/run.py", "# Previously 2026-11-30.\nprint 'old'\n")
    code, out = gate(project, capsys)
    assert code == 1 and out.splitlines() == ["analysis/run.py:1: Python that does not parse; fix it before committing"]


def test_the_projects_settings_words_count(tmp_path, capsys):
    p = minimal_project(tmp_path, CONFIG + "library: [analysis/R]\ncode:\n  settings_words: [semester]\n"
                                           "  fixed_names: [score_final]\n")
    write(p / "analysis" / "R" / "lib.R", "load <- function() 1\n")
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    stage(p, "analysis/run.R", '# Splits the year.\nc <- cut(d, "semester")\nscore_final <- 1\n')
    code, out = gate(p, capsys)
    assert code == 1 and out.splitlines() == [
        "analysis/run.R:2: settings word: 'semester' sets a unit of time: put it in the parameter file and read it "
        "with param()"]


# -- rule 7, table LaTeX, and its switch: the kit's plain_tables file in the library -----------------------------------

KIT_PY = "# The paper's tables as plain data, written by research-kit.\n"
TOP_R = '# Draws the towns.\ntop <- "\\\\toprule"\n'
TOP_PY = '# Draws the towns.\ntop = "\\\\toprule"\n'
MARKUP = ("table LaTeX: \\toprule in a string: build a plain table and its layout, and let write_plain_table() write the "
          "LaTeX (/kit:tables)")


def files_mode(p, capsys, *files):
    code = lint_code.main(["--project", str(p), "--files", *files])
    return code, capsys.readouterr().out


@pytest.mark.parametrize("on,rel,text,off,other", [
    ("plain_tables.R", "analysis/draw.R", TOP_R, "analysis/draw.py", TOP_PY),
    ("plain_tables.py", "analysis/draw.py", TOP_PY, "analysis/draw.R", TOP_R)])
def test_table_latex_is_refused_in_the_languages_with_the_kits_file(project, capsys, on, rel, text, off, other):
    stage(project, rel, text)
    stage(project, off, other)
    assert gate(project, capsys) == (0, "")
    assert files_mode(project, capsys, rel, off) == (0, "code gate: nothing found\n")
    write(project / "analysis" / "R" / "tables" / on, KIT_PY)                 # on disk, below a library folder
    code, out = gate(project, capsys)
    assert code == 1 and out == f"{rel}:2: {MARKUP}\n"
    assert files_mode(project, capsys, rel, off) == (1, f"{rel}:2: {MARKUP}\n")


@pytest.mark.parametrize("rel,text", [
    ("analysis/plain_tables.R", KIT_R), ("analysis/R/tests/plain_tables.R", KIT_R),
    ("analysis/R/_archive/plain_tables.R", KIT_R), ("analysis/R/tex_tables.R", KIT_R),
    ("analysis/R/plain_tables.R", "# The project's own tables.\n")])
def test_a_plain_tables_file_outside_the_library_or_not_the_kits_leaves_the_rule_off(project, capsys, rel, text):
    write(project / rel, text)
    stage(project, "analysis/draw.R", TOP_R)
    assert gate(project, capsys) == (0, "")


def test_the_library_may_name_the_file_itself(project, capsys):
    write(project / "analysis" / "plain_tables.R", KIT_R)
    cfg = project / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text().replace("library: [analysis/R]", "library: [analysis/R, analysis/plain_tables.R]"))
    stage(project, "analysis/draw.R", TOP_R)
    assert gate(project, capsys)[0] == 1


def test_the_remedy_names_the_rule_and_the_kits_own_files_pass(project, capsys):
    stage(project, "analysis/R/plain_tables.R", KIT_R + 'RULE <- "\\\\toprule"\n')
    stage(project, "analysis/R/tex_tables.R", KIT_R + 'RULE <- "\\\\midrule"\n')
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/draw.R", TOP_R)
    assert lint_code.main(["--project", str(project), "--precommit"]) == 1
    out, err = capsys.readouterr()
    assert out == f"analysis/draw.R:2: {MARKUP}\n"
    assert "missing description, nesting, table LaTeX)" in err and "`# allowed: <reason>`" in err
    assert lint_code.main(["--project", str(project), "--files", "analysis/draw.R"]) == 1
    assert "`# allowed: <reason>`" in capsys.readouterr().err


def test_the_backlog_counts_table_latex_in_every_project(project, capsys):
    stage(project, "analysis/draw.R", TOP_R)
    stage(project, "analysis/draw.py", TOP_PY)
    git(project, "commit", "-q", "-m", "tables, before the rule")
    assert lint_code.main(["--project", str(project), "--all"]) == 0
    assert "table LaTeX 2" in capsys.readouterr().out.splitlines()[0]
    assert lint_code.main(["--project", str(project), "--all", "analysis/draw.R", "analysis/draw.py"]) == 0
    assert capsys.readouterr().out == f"analysis/draw.R:2: {MARKUP}\nanalysis/draw.py:2: {MARKUP}\n"
    assert lint_code.main(["--project", str(project), "--files", "analysis/draw.R", "--base", "none"]) == 0


def test_tests_and_archived_files_may_have_table_latex(project, capsys):
    stage(project, "analysis/R/plain_tables.R", KIT_R)
    stage(project, "tests/test_draw.R", TOP_R)
    stage(project, "analysis/draw_archive/_archive/draw.R", TOP_R)
    write(project / "analysis" / "draw_archive" / "_archive" / ".renvignore", "*\n")
    git(project, "add", "-A")
    assert gate(project, capsys) == (0, "")


DRAW_R = '# Draws the towns.\ndraw <- function(rows) {\n  top <- "\\\\toprule"\n  c(top, rows)\n}\n'
DRAW_PY = '# Draws the towns.\n\n\ndef draw(rows):\n    top = "\\\\toprule"\n    return [top, *rows]\n'
MORE = {".R": ("  c(top, rows)", '  end <- "\\\\bottomrule"\n  c(top, rows, end)'),
        ".py": ("    return [top, *rows]", '    end = "\\\\bottomrule"\n    return [top, *rows, end]')}


@pytest.fixture(params=[("draw", ".R", DRAW_R, "draw <-", "draw_towns <-"),
                        ("draw", ".py", DRAW_PY, "def draw(", "def draw_towns(")], ids=["r", "python"])
def drawn(request, project):
    """A project with the kit's file and an old library function with table LaTeX: (suffix, its text, the text with
    more table LaTeX in it, a renaming)."""
    _, suffix, text, old, new = request.param
    write(project / "analysis" / "R" / f"plain_tables{suffix}", KIT_R)
    write(project / "analysis" / "R" / f"draw{suffix}", text)
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "the towns")
    return suffix, text, text.replace(*MORE[suffix]), (old, new)


def test_an_old_table_function_may_be_edited_moved_and_renamed(project, capsys, drawn):
    suffix, text, more, renaming = drawn
    rel = f"analysis/R/draw{suffix}"
    stage(project, rel, more)
    assert gate(project, capsys) == (0, "")
    assert files_mode(project, capsys, rel)[0] == 0
    stage(project, rel, text.replace(*renaming))                              # renamed in its file
    assert gate(project, capsys) == (0, "")
    git(project, "rm", "-q", "-f", rel)
    lead = "".join(f"# Line {i} of a long description, so that git sees a new file.\n" for i in range(9))
    stage(project, f"analysis/R/towns{suffix}", lead + more)                    # moved to a new file, with more in it
    assert gate(project, capsys) == (0, "")
    assert files_mode(project, capsys, f"analysis/R/towns{suffix}")[0] == 0
    stage(project, f"analysis/R/towns{suffix}", lead + text.replace(*renaming))  # moved and renamed
    assert gate(project, capsys) == (0, "")


def test_a_new_function_and_one_that_starts_writing_table_latex_are_refused(project, capsys, drawn):
    suffix, text, more, renaming = drawn
    rel = f"analysis/R/draw{suffix}"
    count = {".R": ("# Counts the towns.\ncount <- function(rows) {\n  length(rows)\n}\n", "  length(rows)",
                    '  c("\\\\hline", length(rows))'),
             ".py": ("\n\n# Counts the towns.\ndef count(rows):\n    return len(rows)\n", "    return len(rows)",
                     '    return ["\\\\hline", len(rows)]')}[suffix]
    stage(project, rel, text + count[0].replace(*count[1:]))                    # a new function
    code, out = gate(project, capsys)
    assert code == 1 and out.count("table LaTeX") == 1 and "\\hline in a string" in out
    stage(project, rel, text + count[0])
    git(project, "commit", "-q", "-m", "count")
    stage(project, rel, more + count[0].replace(*count[1:]))                    # an old one that had none
    code, out = gate(project, capsys)
    assert code == 1 and out.count("table LaTeX") == 1 and "\\hline in a string" in out
    assert files_mode(project, capsys, rel) == (1, out)


@pytest.mark.parametrize("ours", [True, False])
def test_in_a_merge_the_function_may_have_had_table_latex_in_either_parent(project, capsys, ours):
    plain = DRAW_R.replace('"\\\\toprule"', '"the top"')
    write(project / "analysis" / "R" / "plain_tables.R", KIT_R)
    write(project / "analysis" / "R" / "draw.R", plain)
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "no table LaTeX yet")
    git(project, "checkout", "-q", "-b", "other")
    first, second = (DRAW_R, plain + "# The end of theirs.\n") if ours else (plain + "# The end of ours.\n", DRAW_R)
    write(project / "analysis" / "R" / "draw.R", second)
    git(project, "commit", "-q", "--no-verify", "-am", "theirs")
    git(project, "checkout", "-q", "main")
    write(project / "analysis" / "R" / "draw.R", first)
    git(project, "commit", "-q", "--no-verify", "-am", "ours")
    git(project, "merge", "-q", "--no-ff", "--no-commit", "-X", "ours", "other")
    stage(project, "analysis/R/draw.R", DRAW_R.replace(*MORE[".R"]))            # a line new to both parents
    assert gate(project, capsys) == (0, "")
    stage(project, "analysis/R/draw.R", DRAW_R.replace("draw <-", "sketch <-").replace(*MORE[".R"]) + plain)
    code, out = gate(project, capsys)
    assert code == 1 and "\\bottomrule in a string" in out                      # another function, in neither parent
