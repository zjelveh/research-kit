import shutil

import pytest

import code_map
import code_scan
import lint_code
import release
from build_fixture import CONFIG, git, init_repo, minimal_project, write
from kitlib import PLUGIN_ROOT
from test_release_audit import (COMMANDS_TEX, LIB, MAIN, PLAIN_CONFIG, PLAIN_MAIN, PLAIN_TABLE, PY_CONFIG, RUN_ALL,
                                TABLE, commands_text, plain_project)
from test_release_audit import PARAMS as RELEASE_PARAMS
from test_release_audit import project as release_project

LIB_CONFIG = CONFIG + "library: [analysis/R, analysis/paths.py]\n"

DATA_R = '''#' Load the cleaned panel.
#' @param path where it is
load_panel <- function(path = param("analysis_data")) {
  read.csv(path)
}

# Restrict to the paper's window.
# Uses the window parameters.
in_window <- function(d) d[d$date >= param("window_start"), ]

add_one <- function(x) x + 1  # adds one

.hidden <- function() NULL
'''

PATHS_PY = '''from params import param


def load(path=None):
    """Load the analysis dataset.

    More text."""
    return path or param("analysis_data")


class Panel:
    pass


def _private():
    pass
'''

HEADER = "# Parameters (research-kit).\n\n"
PARAMS = HEADER + """# The cleaned panel.
analysis_data: 'data/clean/panel.csv'
# Start of the paper's window.
window_start: '2016-01-01'
# Smallest group the tables report.
min_group_size: 20
"""

EXPLORE_PARAMS = HEADER + """# Start of the window for one quick question.
q_start: '2016-07-01'
"""

BLOCK = '''x1 <- load_panel()
x2 <- subset(x1, year > param("first_year"))
x3 <- merge(x2, controls, by = "state")
x4 <- aggregate(y ~ state, x3, mean)
x5 <- x4[order(x4$y), ]
x6 <- head(x5, param("top_n"))
x7 <- summary(x6)
'''

RUN_A = '''main <- function() NULL
fmt <- function(x) format(x, nsmall = 2)
d <- load_panel()
raw <- read.csv(param("analysis_data"))
''' + BLOCK + '''write_table(d, "tables/t1.tex")
'''

RUN_B = '''main <- function() NULL
fmt <- function(x) format(x, nsmall = 2)
''' + BLOCK + '''save(d, "t1.tex")
pdf("figures/f1.pdf")
'''

EXPLORE_PY = '''# Question: how many cases before the window?
from paths import load
from params import param

def helper():
    return load()

start = param("q_start")
'''


def paper_main(*lines):
    """The fixture's manuscript: it includes tables/t1 and figures/f1, and these lines."""
    return ("\\documentclass{article}\n\\begin{document}\n\\input{tables/t1}\n\\includegraphics{figures/f1}\n"
            + "".join(f"{x}\n" for x in lines) + "\\end{document}\n")


@pytest.fixture
def project(tmp_path):
    p = minimal_project(tmp_path, LIB_CONFIG)
    write(p / "analysis" / "R" / "data.R", DATA_R)
    write(p / "analysis" / "paths.py", PATHS_PY)
    write(p / "analysis" / "params.yml", PARAMS)
    write(p / "analysis" / "explore" / "params.yml", EXPLORE_PARAMS)
    write(p / "analysis" / "run_a.R", RUN_A)
    write(p / "analysis" / "run_b.R", RUN_B)
    write(p / "analysis" / "explore" / "2026-11-24-cases.py", EXPLORE_PY)
    write(p / "analysis" / "archive" / "old.R", BLOCK)
    write(p / "analysis" / "tests" / "test_paths.py", "from paths import load\n\ndef test_load():\n    load()\n")
    write(p / "paper" / "main.tex", paper_main())
    write(p / "paper" / "tables" / "t1.tex", "x\n")
    write(p / "paper" / "figures" / "f1.pdf", "x\n")
    write(p / ".gitignore", "paper/\n")
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def out_of(capsys, project, *args):
    assert code_map.main(["--project", str(project), *args]) == 0
    return capsys.readouterr().out


def section(text, title):
    return text.split(f"## {title}")[1].split("\n## ")[0]


def test_map_mode_lists_the_library_and_the_parameters(project, capsys):
    out = out_of(capsys, project)
    first = out.splitlines()[0]
    assert first.startswith("code map: 5 library functions (3 with no callers), 4 parameters (1 unused)")
    assert first.endswith("library: analysis/R, analysis/paths.py")
    assert "## Library functions" in out and "## Parameters" in out
    assert "## Repeats" not in out and "## Code check" not in out and "--all" in out


def test_descriptions_and_skipped_names(project, capsys):
    funcs = section(out_of(capsys, project), "Library functions")
    assert 'load_panel(path = param("analysis_data"))  analysis/R/data.R:3  callers: 2  Load the cleaned panel.' \
        in funcs
    assert "in_window(d)  analysis/R/data.R:9  callers: 0  Restrict to the paper's window." in funcs
    assert "add_one(x)  analysis/R/data.R:11  callers: 0  adds one" in funcs
    assert "load(path=None)  analysis/paths.py:4  callers: 1  Load the analysis dataset." in funcs
    assert "Panel()  analysis/paths.py:11  callers: 0  (no description)" in funcs
    assert ".hidden" not in funcs and "_private" not in funcs


def test_parameters_show_value_place_users_and_purpose(project, capsys):
    params = section(out_of(capsys, project), "Parameters")
    assert ("analysis_data = 'data/clean/panel.csv'  pipeline:4  used in 3: analysis/R/data.R, "
            "analysis/paths.py, analysis/run_a.R  The cleaned panel.") in params
    assert "min_group_size = 20  pipeline:8  used in 0  Smallest group the tables report." in params
    assert "q_start = '2016-07-01'  explore:4  used in 1: analysis/explore/2026-11-24-cases.py" in params


def test_files_mode_checks_only_the_given_files(project, capsys):
    out = out_of(capsys, project, "--files", "analysis/run_a.R")
    assert "## Library functions" not in out and "## Parameters" not in out
    assert section(out, "Code check").strip().splitlines()[-1] == "none"
    repeats = section(out, "Repeats")
    assert "fmt defined in analysis/run_a.R, analysis/run_b.R" in repeats and "main" not in repeats
    assert "7 lines: analysis/run_a.R:5-11, analysis/run_b.R:3-9" in repeats
    assert "tables/t1.tex: analysis/run_a.R, analysis/run_b.R" in section(out, "Paper outputs with several writers")
    assert "analysis/run_a.R:4  reads analysis_data" in section(out, "Direct reads")
    explore = out_of(capsys, project, "--files", "analysis/explore/2026-11-24-cases.py", "analysis/gone.R")
    assert "fmt defined" not in explore and "reads analysis_data" not in explore


def test_files_mode_reports_typed_values_in_changed_lines(project, capsys):
    write(project / "analysis" / "run_a.R", RUN_A + "late <- subset(d, year > 2019)\n")
    typed = section(out_of(capsys, project, "--files", "analysis/run_a.R"), "Code check")
    assert "analysis/run_a.R:13: typed number 2019" in typed


def test_all_mode_adds_functions_outside_and_the_backlog(project, capsys):
    out = out_of(capsys, project, "--all")
    assert "analysis/run_a.R: fmt" in section(out, "Functions outside the library")
    assert "analysis/explore/2026-11-24-cases.py: helper" in out
    assert "code gate backlog: " in section(out, "Code check")


def test_summary_counts(project, capsys):
    first = out_of(capsys, project, "--files", "analysis/run_a.R").splitlines()[0]
    assert "3 functions outside the library" in first
    assert "2 repeats in pipeline code (0 in explore)," in first
    assert "1 output with several writers" in first and "1 direct read of library data" in first


def test_test_files_are_not_callers_or_reported(project, capsys):
    out = out_of(capsys, project, "--all")
    assert "test_paths" not in out and "test_load" not in out
    assert "load(path=None)  analysis/paths.py:4  callers: 1" in out   # the explore script, not the test


def test_classes():
    lib = ["analysis/R", "analysis/paths.py"]
    assert code_scan.classify("analysis/R/x.R", lib) == "library"
    assert code_scan.classify("analysis/paths.py", lib) == "library"
    assert code_scan.classify("analysis/paths_old.py", lib) == "pipeline"
    assert code_scan.classify("analysis/R/tests/test_x.R", lib) == "test"
    assert code_scan.classify("pkg/python/tests/conftest.py", lib) == "test"
    assert code_scan.classify("analysis/explore/archive/x.R", lib) == "archive"
    assert code_scan.classify("notes/lit/searches/s.py", lib) == "archive"
    assert code_scan.classify("analysis/scratch_work/x.py", lib) == "explore"
    assert code_scan.classify("analysis/scratch.R", lib) == "pipeline"


def test_uncommitted_script_is_seen(project, capsys):
    write(project / "analysis" / "new.R", 'x <- read.csv("data/clean/panel.csv")\n')
    out = out_of(capsys, project, "--files", "analysis/new.R")
    assert "analysis/new.R:1: typed path 'data/clean/panel.csv' (it is param('analysis_data'))" in out
    assert "warning" not in out


def test_ignored_library_code_is_warned_about(project, capsys):
    write(project / ".gitignore", "paper/\nanalysis/R/secret.R\n")
    write(project / "analysis" / "R" / "secret.R", "s <- function() 1\n")
    out = out_of(capsys, project)
    assert "warning: git ignores 1 library code file: analysis/R/secret.R" in out
    assert "analysis/R/secret.R:" not in section(out, "Library functions")


def test_uncommitted_library_file_is_not_warned_about(project, capsys):
    write(project / "analysis" / "R" / "more.R", "#' More.\nmore <- function() 1\n")
    out = out_of(capsys, project)
    assert "warning" not in out and "more()  analysis/R/more.R:2  callers: 0  More." in out


def test_parameter_file_problems_are_warnings(project, capsys):
    write(project / "analysis" / "params.yml", PARAMS + "late: 2019-01-01\n")
    assert "warning: analysis/params.yml:9: late:" in out_of(capsys, project)


def test_paper_not_attached(project, capsys):
    shutil.rmtree(project / "paper")
    assert "paper not attached" in out_of(capsys, project, "--all").splitlines()[0]
    assert code_map.build(project)["writers"] is None


def test_empty_library_means_none(tmp_path, capsys):
    p = minimal_project(tmp_path, CONFIG + "library: []\n")
    write(p / "analysis" / "a.R", "f <- function() 1\n")
    git(p, "init", "-q", "-b", "main")
    out = out_of(capsys, p)
    assert out.splitlines()[0].endswith("library: none") and "no library" in out and "none yet" in out


def test_default_library_is_the_package(tmp_path, capsys):
    cfg = CONFIG.replace("languages: [r]", "languages: [python]").replace("packages: {}", 'packages: {python: "mypkg"}')
    p = minimal_project(tmp_path, cfg)
    write(p / "pkg" / "python" / "src" / "mypkg" / "core.py", 'def f():\n    """Does f."""\n')
    git(p, "init", "-q", "-b", "main")
    out = out_of(capsys, p)
    assert "library: pkg/python/src/mypkg" in out and "f()  pkg/python/src/mypkg/core.py:1  callers: 0  Does f." in out


def test_unparsable_python_is_noted(project, capsys):
    write(project / "analysis" / "py2.py", "print 'old'\n")
    assert "note: 1 Python file could not be parsed: analysis/py2.py" in out_of(capsys, project)


def test_copies_group_into_one_block_ranked_before_explore(project, capsys):
    for i in range(4):
        write(project / "analysis" / f"copy{i}.R", BLOCK)
    write(project / "analysis" / "twice.R", BLOCK + "y <- 1\n" + BLOCK)
    other = "".join(f"e{i} <- step{i}(e{i - 1})\n" for i in range(1, 8))
    write(project / "analysis" / "explore" / "a.R", other)
    write(project / "analysis" / "explore" / "b.R", other)
    repeats = section(out_of(capsys, project, "--all"), "Repeats").strip().splitlines()
    blocks = [line for line in repeats if " lines: " in line]
    assert len(blocks) == 2
    assert blocks[0].startswith("7 lines: ") and blocks[0].count("analysis/") == 8
    assert "analysis/twice.R:1-7" in blocks[0] and "analysis/twice.R:9-15" in blocks[0]
    assert blocks[1].startswith("7 lines: analysis/explore/a.R:1-7, analysis/explore/b.R:1-7")


@pytest.mark.parametrize("library, message", [("[analysis/nope]", "does not exist"),
                                              ("[../elsewhere]", "outside the project")])
def test_bad_library_entries_exit_2(tmp_path, capsys, library, message):
    p = minimal_project(tmp_path, CONFIG + f"library: {library}\n")
    git(p, "init", "-q", "-b", "main")
    assert code_map.main(["--project", str(p)]) == 2
    assert message in capsys.readouterr().err


def test_files_and_all_exclude_each_other(project):
    with pytest.raises(SystemExit) as e:
        code_map.main(["--project", str(project), "--all", "--files", "analysis/run_a.R"])
    assert e.value.code == 2


def test_not_a_git_repo_exits_2(tmp_path, capsys):
    p = minimal_project(tmp_path, LIB_CONFIG)
    write(p / "analysis" / "R" / "data.R", DATA_R)
    write(p / "analysis" / "paths.py", PATHS_PY)
    assert code_map.main(["--project", str(p)]) == 2


def test_review_section(project, tmp_path):
    text = code_map.review_section(project, ["analysis/run_a.R"])
    assert text.startswith("code map: ") and "\n### Code check" in text and "Library functions" not in text
    assert code_map.review_section(tmp_path / "elsewhere", ["a.R"]) == "not a kit project"
    p = minimal_project(tmp_path / "bad", CONFIG + "library: [analysis/nope]\n")
    assert code_map.review_section(p, ["a.R"]).startswith("code map unavailable: ")


def test_review_section_survives_any_error(project, monkeypatch):
    def broken(*_):
        raise OSError("unreadable file")
    monkeypatch.setattr(code_map, "build", broken)
    assert code_map.review_section(project, ["a.R"]) == "code map unavailable: unreadable file"


def test_writers_are_found_through_parameters(project, capsys):
    write(project / "analysis" / "params.yml", PARAMS + "# The headline table.\ntable_t2: 'paper/tables/t2.tex'\n")
    write(project / "paper" / "main.tex", paper_main("\\input{tables/t2}"))
    write(project / "paper" / "tables" / "t2.tex", "x\n")
    write(project / "analysis" / "t2_a.R", 'write(tab, param("table_t2"))\n')
    write(project / "analysis" / "t2_b.R", 'write(tab, param("table_t2"))\n')
    writers = section(out_of(capsys, project, "--all"), "Paper outputs with several writers")
    assert "tables/t2.tex: analysis/t2_a.R, analysis/t2_b.R" in writers


def test_review_section_counts_values_committed_since_the_start(project):
    start = git(project, "rev-parse", "HEAD").strip()
    write(project / "analysis" / "run_a.R", RUN_A + "late <- subset(d, year > 2019)\n")
    git(project, "commit", "-q", "-am", "committed without the hook")
    assert "typed number 2019" in code_map.review_section(project, ["analysis/run_a.R"], start)
    assert "typed number 2019" not in code_map.review_section(project, ["analysis/run_a.R"])


def test_a_result_file_read_through_a_parameter_is_not_a_direct_read(project, capsys):
    write(project / "analysis" / "params.yml", PARAMS + "# The simulation summary.\nsims_summary: 'out/summary.csv'\n")
    write(project / "analysis" / "numbers" / "make_numbers.R", 'x <- read.csv(param("sims_summary"))\n')
    reads = section(out_of(capsys, project, "--all"), "Direct reads")
    assert "make_numbers.R" not in reads and "analysis/run_a.R:4  reads analysis_data" in reads


def test_the_kits_reader_is_not_code_outside_the_library(project, capsys):
    write(project / "analysis" / "params.py", '"""The parameters, written by research-kit."""\n\n'
                                              "def param(name):\n    return name\n")
    write(project / "analysis" / "params.R", "settings <- function() list()\n")      # the project's own
    outside = section(out_of(capsys, project, "--all"), "Functions outside the library")
    assert "analysis/params.py" not in outside and "analysis/params.R: settings" in outside


def test_a_parameter_file_the_kit_did_not_write_is_a_warning(project, capsys):
    write(project / "analysis" / "params.yml", "model:\n  lags: 3\n")
    out = out_of(capsys, project)
    assert "warning: analysis/params.yml is not the kit's parameter file" in out and "lags" not in out


def test_review_section_from_the_empty_tree(project):
    empty = git(project, "hash-object", "-t", "tree", "/dev/null").strip()
    write(project / "analysis" / "run_a.R", RUN_A + "late <- subset(d, year > 2019)\n")
    git(project, "commit", "-q", "-am", "committed without the hook")
    text = code_map.review_section(project, ["analysis/run_a.R"], empty)
    assert "unavailable" not in text and "typed number 2019" in text and "typed path 'tables/t1.tex'" in text


def test_direct_reads_in_a_project_whose_library_is_a_package(tmp_path, capsys):
    cfg = CONFIG.replace("languages: [r]", "languages: [python]").replace("packages: {}", 'packages: {python: "mypkg"}')
    p = minimal_project(tmp_path, cfg)
    write(p / "pkg" / "python" / "src" / "mypkg" / "io.py",
          'import pandas as pd\n\n\ndef load_panel(path):\n    """Load the panel."""\n    return pd.read_parquet(path)\n')
    write(p / "analysis" / "params.yml", HEADER + "# The cleaned panel.\npanel: 'data/panel.parquet'\n")
    write(p / "analysis" / "good.py", 'from mypkg.io import load_panel\nd = load_panel(param("panel"))\n')
    write(p / "analysis" / "bypass.py", 'import pandas as pd\nd = pd.read_parquet(param("panel"))\n')
    git(p, "init", "-q", "-b", "main")
    reads = section(out_of(capsys, p, "--all"), "Direct reads")
    assert "analysis/bypass.py:2  reads panel" in reads and "good.py" not in reads


def test_passing_a_result_to_a_library_writer_is_not_library_data(project, capsys):
    write(project / "analysis" / "R" / "save.R", "save_table <- function(x, path) write.csv(x, path)\n")
    write(project / "analysis" / "params.yml", PARAMS + "# The simulation summary.\nsims_summary: 'out/summary.csv'\n")
    write(project / "analysis" / "sims.R", 'save_table(res, param("sims_summary"))\n')
    write(project / "analysis" / "numbers" / "make_numbers.R", 'x <- read.csv(param("sims_summary"))\n')
    reads = section(out_of(capsys, project, "--all"), "Direct reads")
    assert "make_numbers.R" not in reads and "analysis/run_a.R:4  reads analysis_data" in reads


POOL = """{name} <- function(d, min_cases) {{
  keep <- table(d$charge)
  d[d$charge %in% names(keep[keep >= min_cases]), ]
}}
"""


def test_near_copies_are_listed_for_changed_files_and_grouped_in_all(project, capsys):
    write(project / "analysis" / "R" / "pool.R", POOL.format(name="pool"))
    write(project / "analysis" / "tables.R", POOL.format(name="pool_for_table") + "x <- pool_for_table(d, 3)\n")
    write(project / "analysis" / "figure.R", POOL.format(name="fig_pool"))
    write(project / "analysis" / "explore" / "2026-11-25-q.R", POOL.format(name="q_pool"))
    out = out_of(capsys, project, "--files", "analysis/explore/2026-11-25-q.R")
    near = section(out, "Near copies").strip().splitlines()[1:]
    assert near == ["q_pool() analysis/explore/2026-11-25-q.R:1 is 100% alike pool() analysis/R/pool.R:1",
                    "q_pool() analysis/explore/2026-11-25-q.R:1 is 100% alike fig_pool() analysis/figure.R:1",
                    "q_pool() analysis/explore/2026-11-25-q.R:1 is 100% alike pool_for_table() analysis/tables.R:1"]
    assert "of near copies" not in out.splitlines()[0]          # grouping compares every pair: --all only
    out = out_of(capsys, project, "--all")
    assert "2 groups of near copies" in out.splitlines()[0]     # with the fixture's two fmt()
    assert section(out, "Near copies").strip().splitlines()[1:] == [
        "pool() analysis/R/pool.R:1, fig_pool() analysis/figure.R:1, pool_for_table() analysis/tables.R:1",
        "fmt() analysis/run_a.R:2, fmt() analysis/run_b.R:2"]
    assert "Near copies" not in out_of(capsys, project)                  # the plain map stays short


# The pipeline section (frozen results spec).

def pipeline_project(tmp_path, extra=""):
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", "languages: [python]") + extra)
    write(p / "run_all.py", 'import subprocess\nsubprocess.run(["python", "analysis/make_fig.py"])\n')
    write(p / "analysis" / "make_fig.py", 'CSV = "out/es.csv"\nes = pd.read_csv(CSV)\n')
    write(p / "analysis" / "freeze_es.py", 'es.to_csv("out/es.csv")\n')
    write(p / "out" / "es.csv", "a\n1\n")
    write(p / ".gitignore", "out/\n")
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def test_the_map_lists_files_the_pipeline_reads_but_doesnt_make(tmp_path, capsys):
    import frozen
    p = pipeline_project(tmp_path)
    assert code_map.main(["--project", str(p)]) == 0
    out = capsys.readouterr().out
    assert "pipeline: 2 files run, 1 file read but not made" in out.splitlines()[0]
    assert "out/es.csv  read by analysis/make_fig.py:2; written only by analysis/freeze_es.py:1" in out
    frozen.main(["add", "out/es.csv", "--made-by", "analysis/freeze_es.py", "--why", "kept", "--project", str(p)])
    capsys.readouterr()
    code_map.main(["--project", str(p)])
    out = capsys.readouterr().out
    assert "0 files read but not made, frozen: 1 declared, 1 to check" in out.splitlines()[0]
    assert "to check: out/es.csv: frozen, but git doesn't track it" in out
    write(p / "out" / "es.csv", "a\n2\n")
    code_map.main(["--project", str(p)])
    assert "to check: out/es.csv: frozen, but the file has changed" in capsys.readouterr().out


def test_the_map_says_when_there_is_no_run_all_and_warns_about_missing_entries(tmp_path, capsys):
    p = pipeline_project(tmp_path, "run_all: [cascade.sh, run_all.py]\n")
    (p / "run_all.py").rename(p / "elsewhere.py")
    code_map.main(["--project", str(p)])
    out = capsys.readouterr().out
    assert "warning: run_all entry run_all.py does not exist" in out
    q = pipeline_project(tmp_path / "q", "run_all: []\n")
    code_map.main(["--project", str(q)])
    out = capsys.readouterr().out
    assert "pipeline: no run-all script (run_all.R, run_all.py, or run_all: in research.yml)" in out
    assert "no run-all script: name the scripts that run the pipeline" in out


# Parameters a file reads by name (table writer spec).

def test_a_file_that_reads_parameters_by_name_uses_the_names_it_quotes(project, capsys):
    write(project / "analysis" / "R" / "style.R",
          'SETTINGS <- c("min_group_size")\nstyle <- function(param) lapply(SETTINGS, function(n) param(n))\n')
    write(project / "analysis" / "R" / "cols.R", 'seed_col <- function(d) d[["analysis_data"]]\n'
          'x <- function() param("q_start")\n')
    params = section(out_of(capsys, project), "Parameters")
    assert "min_group_size = 20  pipeline:8  used in 1: analysis/R/style.R" in params
    assert "analysis/R/cols.R" not in params.split("analysis_data")[1].split("\n")[0]


def test_the_by_name_rule_in_python_and_r():
    assert lint_code.reads_params_by_name("a.py", "for n in NAMES:\n    param(n)\n")
    assert not lint_code.reads_params_by_name("a.py", 'param("x")\n# param(n)\n"param(n)"\n')
    assert lint_code.reads_params_by_name("a.R", "v <- lapply(names, function(n) param(n))\n")
    assert not lint_code.reads_params_by_name("a.R", 'param("x")  # param(n)\nparam_path( "y")\n')


# Labels (tables spec sections 4.2 and 8).
LABEL_PARAMS = """
# Labels: plain text shared by tables and figures; texlabel_<key> overrides one for tables

# Rearrested on any charge within 180 days of release
label_rearrest_180: 'Rearrested within 6 months'
# Age in years at release
label_age_at_release: 'Age at release'
# The R-squared row
texlabel_r2: '$R^2$'
# Failed to appear at a court date
label_fta: 'Failed to appear'
# A label no code uses
label_unused: 'Unused'
# The outcomes of the main table
outcomes: ['rearrest_180', 'fta']
"""
RUN_T = ('d[["age.at.release"]] <- 1\nr2 <- table_label("R2", param)\n'
         'labs <- vapply(param("outcomes"), table_label, "", param = param)\n')


def test_labels_are_used_where_a_name_is_quoted_or_listed_and_counted_on_one_line(project, capsys):
    write(project / "analysis" / "params.yml", PARAMS + LABEL_PARAMS)
    write(project / "analysis" / "run_t.R", RUN_T)
    out = out_of(capsys, project)
    assert "5 parameters (1 unused), 5 labels (1 not found in code)," in out.splitlines()[0]
    params = section(out, "Parameters")
    assert "5 labels (label_* and texlabel_*), 1 not found in code: --all lists them" in params
    assert "label_fta" not in params and "outcomes = ['rearrest_180', 'fta']" in params
    assert "## Labels" not in out


def test_all_lists_each_label_with_its_users(project, capsys):
    write(project / "analysis" / "params.yml", PARAMS + LABEL_PARAMS)
    write(project / "analysis" / "run_t.R", RUN_T)
    write(project / "analysis" / "run_f.py", 'from params import param\nlabel = param("label_fta")\n')
    labels = section(out_of(capsys, project, "--all"), "Labels")
    assert "label_rearrest_180 = 'Rearrested within 6 months'  pipeline:13  used in 1: analysis/run_t.R" in labels
    assert "label_age_at_release = 'Age at release'  pipeline:15  used in 1: analysis/run_t.R" in labels
    assert "texlabel_r2 = '$R^2$'  pipeline:17  used in 1: analysis/run_t.R" in labels
    assert "label_fta = 'Failed to appear'  pipeline:19  used in 2: analysis/run_f.py, analysis/run_t.R" in labels
    assert "label_unused = 'Unused'  pipeline:21  used in 0" in labels


def test_label_keys_come_from_the_writer_template():
    key = code_map.label_key()
    assert (key("Age.at.Release"), key("x-1 y")) == ("age_at_release", "x_1_y")
    users = {"outcomes": {"a.R"}}
    params = {"label_x_1": ("X", 1, "", "pipeline"), "outcomes": (["x.1", "café", ""], 2, "", "pipeline")}
    code_map.label_uses(users, {"b.py": [(1, "x-1"), (2, "café")]}, params)
    assert users["label_x_1"] == {"a.R", "b.py"}


# The paper list agrees with the release audit (map paper list spec, 0.17.2): the map lists the audit's results that
# no pipeline file writes, and the includes it can't follow. Each project's paper folder is a clone.

def runs(*steps):
    """The release fixture's run-all, also running these steps."""
    return RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", ' + "".join(f'"{s}", ' for s in steps))


def including(*lines):
    """The release fixture's main.tex with these lines added at its end."""
    return MAIN.replace("\\end{document}", "".join(f"{x}\n" for x in lines) + "\\end{document}")


def paper_list(p):
    """The map's paper list: each name, with the line the map shows for it."""
    pl = code_map.build(p)["pipeline"]
    shown = code_map.pipeline_section(pl)
    return {x.name: next(line for line in shown if line.startswith(x.name)) for x in pl["paper"]}


def unmade_lines(p):
    """The audit's lines about results no pipeline file writes and includes it can't follow."""
    return [x for x in release.audit(p).lines.get(release.RESULTS, [])
            if "no pipeline file writes it" in x or "an include the kit can't follow" in x]


def audit_name(line):
    """What the map calls the thing an audit line is about."""
    if "an include the kit can't follow" in line:
        return line.split(": an include the kit can't follow")[0]
    return line.split(": in the paper, but")[0].split(" (included at ")[0]


@pytest.mark.parametrize("include, name, param", [
    ("\\input{tables/table_x}", "tables/table_x.tex", "x_table_file"),
    ("\\includegraphics{figures/fig_x.pdf}", "figures/fig_x.pdf", "fig_x_file")], ids=["table", "figure"])
def test_a_result_written_through_a_parameter_holding_a_bare_file_name_is_made(tmp_path, include, name, param):
    params = RELEASE_PARAMS + f"# The x result\n{param}: '{name.split('/')[1]}'\n"
    code = {"analysis/make_x.py": 'from params import param, param_path\n\n'
                                  f'write_out(x_result(pd.read_csv(param_path("summary"))), param("{param}"))\n',
            "analysis/run_all.py": runs("analysis/make_x.py")}
    paper = {"main.tex": including(include), name: TABLE if name.endswith(".tex") else "%PDF\n"}
    p = release_project(tmp_path, code=code, paper=paper, params=params)
    assert f"paper/{name}" in release.audit(p).results
    assert paper_list(p) == {}


def test_a_figure_only_an_archived_draft_includes_is_on_neither_list(tmp_path):
    deep = PY_CONFIG.replace('"sections/*.tex"', '"sections/**/*.tex"')
    paper = {"sections/_archive/v1.tex": "\\includegraphics{figures/fig_gone}\n", "figures/fig_gone.pdf": "%PDF\n"}
    p = release_project(tmp_path, paper=paper, config=deep)
    assert not any("fig_gone" in x for x in release.audit(p).lines.get(release.RESULTS, []))
    assert paper_list(p) == {}


def test_a_backup_beside_a_made_figure_is_on_neither_list(tmp_path):
    params = RELEASE_PARAMS + "# The x figure\nfig_x_file: 'fig_x.pdf'\n"
    code = {"analysis/make_x.py": 'save_figure(x_fig(pd.read_csv(param_path("summary"))), param("fig_x_file"))\n',
            "analysis/run_all.py": runs("analysis/make_x.py")}
    paper = {"main.tex": including("\\includegraphics{figures/fig_x.pdf}  % the old one: figures/fig_x.pdf.bak"),
             "figures/fig_x.pdf": "%PDF\n", "figures/fig_x.pdf.bak": "%PDF\n"}
    p = release_project(tmp_path, code=code, paper=paper, params=params)
    a = release.audit(p)
    assert "paper/figures/fig_x.pdf" in a.results and not any(".bak" in x for x in a.lines.get(release.RESULTS, []))
    assert paper_list(p) == {}


def test_a_table_no_pipeline_file_writes_is_on_both_lists_unless_cleared(tmp_path):
    p = release_project(tmp_path, paper={"main.tex": including("\\input{tables/old}"), "tables/old.tex": TABLE})
    assert list(paper_list(p)) == ["paper/tables/old.tex"]
    heading = code_map.pipeline_section(code_map.build(p)["pipeline"])[1]
    assert "frozen.py add" in heading and "for the paper's files, release_ok:" in heading
    assert [audit_name(x) for x in unmade_lines(p)] == ["paper/tables/old.tex"]
    write(p / ".claude" / "research.yml", PY_CONFIG + "release_ok:\n  paper/tables/old.tex: the 2024 table\n")
    assert paper_list(p) == {} and unmade_lines(p) == []
    write(p / ".claude" / "research.yml", PY_CONFIG)
    write(p / "paper" / "main.tex", including("\\input{tables/old} % release-ok: kept from the 2024 run"))
    assert paper_list(p) == {} and unmade_lines(p) == []


def test_a_table_whose_header_names_a_script_the_pipeline_runs_is_made(tmp_path):
    code = {"analysis/make_body.py": "write_tex(t, out)\n", "analysis/run_all.py": runs("analysis/make_body.py")}
    paper = {"main.tex": including("\\input{tables/body}"),
             "tables/body.tex": "% Generated by make_body.py; edit the code that writes it, not this file.\n" + TABLE}
    p = release_project(tmp_path, code=code, paper=paper)
    assert "paper/tables/body.tex" in release.audit(p).results
    assert paper_list(p) == {}


def test_a_table_whose_header_names_a_script_the_pipeline_doesnt_run_is_listed_with_the_note(tmp_path):
    paper = {"tables/main.tex": "% Generated by gone.py; edit the code that writes it, not this file.\n" + TABLE}
    p = release_project(tmp_path, paper=paper)
    assert paper_list(p) == {"paper/tables/main.tex": "paper/tables/main.tex  used by the paper; its header names "
                                                      "gone.py, which the pipeline doesn't run"}
    assert [audit_name(x) for x in unmade_lines(p)] == ["paper/tables/main.tex"]


def test_a_figure_outside_the_kits_folders_is_listed(tmp_path):
    paper = {"main.tex": including("\\includegraphics{results/fig_y.pdf}"), "results/fig_y.pdf": "%PDF\n"}
    p = release_project(tmp_path, paper=paper)
    assert paper_list(p) == {"paper/results/fig_y.pdf": "paper/results/fig_y.pdf  used by the paper; no script "
                                                        "names it"}
    assert [audit_name(x) for x in unmade_lines(p)] == ["paper/results/fig_y.pdf"]


def test_an_include_the_kit_cant_follow_is_listed_as_the_audit_says_it(tmp_path):
    p = release_project(tmp_path, paper={"main.tex": including("\\newcommand{\\sect}[1]{\\input{sections/#1}}")})
    [line] = unmade_lines(p)
    assert line.startswith("paper/main.tex:6: sections/#1: an include the kit can't follow")
    assert list(paper_list(p).values()) == [line]


def test_a_text_file_no_pipeline_file_writes_is_listed_with_the_globs_hint(tmp_path):
    paper = {"sections/results.tex": "\\input{text/discussion}\n",
             "text/discussion.tex": "Our reading of the second report.\n"}
    p = release_project(tmp_path, paper=paper)
    assert paper_list(p) == {"paper/text/discussion.tex": "paper/text/discussion.tex  used by the paper; no script "
                                                          "names it; if it is part of the text, add it to "
                                                          "lint.paper.globs in .claude/research.yml"}
    [line] = unmade_lines(p)
    assert line.startswith("paper/text/discussion.tex (included at paper/sections/results.tex:1)")
    assert "lint.paper.globs" in line


def test_a_result_outside_the_paper_folder_and_a_symlinked_paper_folder(tmp_path):
    p = release_project(tmp_path, paper={"main.tex": including("\\includegraphics{../output/fig_z.pdf}")},
                        code={"output/fig_z.pdf": "%PDF\n"})
    assert list(paper_list(p)) == ["output/fig_z.pdf"]
    assert [audit_name(x) for x in unmade_lines(p)] == ["output/fig_z.pdf"]
    q = release_project(tmp_path / "s", commit=False, paper={
        "main.tex": including("\\input{tables/old}", "\\input{../shared/boiler}"), "tables/old.tex": TABLE})
    real = tmp_path / "s" / "elsewhere" / "paper"
    real.parent.mkdir()
    shutil.move(str(q / "paper"), str(real))
    (q / "paper").symlink_to(real)
    write(real.parent / "shared" / "boiler.tex", TABLE)
    init_repo(q)
    init_repo(real)
    assert list(paper_list(q)) == ["paper/tables/old.tex"]
    assert [audit_name(x) for x in unmade_lines(q)] == ["paper/tables/old.tex"]
    assert any("boiler.tex" in x and "outside the project" in x for x in release.audit(q).lines[release.RESULTS])


def test_a_results_writers_outside_the_pipeline_are_named_but_never_archived_ones(tmp_path):
    params = RELEASE_PARAMS + "# The explore figure\nfig_e_file: 'fig_e.pdf'\n"
    code = {"analysis/explore/2026-12-03-e.py": 'save_figure(e_fig(d), param("fig_e_file"))\n',
            "analysis/archive/make_a.py": 'plt.savefig("paper/figures/fig_a.pdf")\n'}
    paper = {"main.tex": including("\\includegraphics{figures/fig_e}", "\\includegraphics{figures/fig_a}"),
             "figures/fig_e.pdf": "%PDF\n", "figures/fig_a.pdf": "%PDF\n"}
    p = release_project(tmp_path, code=code, paper=paper, params=params)
    assert paper_list(p) == {
        "paper/figures/fig_e.pdf": "paper/figures/fig_e.pdf  used by the paper; named only outside the pipeline, by "
                                   "analysis/explore/2026-12-03-e.py:1",
        "paper/figures/fig_a.pdf": "paper/figures/fig_a.pdf  used by the paper; no script names it"}


def test_a_result_written_through_an_explore_parameter_names_the_explore_script(tmp_path):
    code = {"analysis/explore/x.py": 'save_figure(e_fig(d), param("fig_e_file"))\n',
            "analysis/explore/params.yml": HEADER + "# The explore figure\nfig_e_file: 'fig_e.pdf'\n"}
    paper = {"main.tex": including("\\includegraphics{figures/fig_e}"), "figures/fig_e.pdf": "%PDF\n"}
    p = release_project(tmp_path, code=code, paper=paper)
    assert paper_list(p) == {"paper/figures/fig_e.pdf": "paper/figures/fig_e.pdf  used by the paper; named only "
                                                        "outside the pipeline, by analysis/explore/x.py:1"}
    assert [audit_name(x) for x in unmade_lines(p)] == ["paper/figures/fig_e.pdf"]


def test_the_maps_paper_list_is_the_audits(tmp_path):
    params = RELEASE_PARAMS + ("# The x table\nx_table_file: 'table_x.tex'\n# The x figure\nfig_x_file: 'fig_x.pdf'\n"
                               "# The explore figure\nfig_e_file: 'fig_e.pdf'\n")
    code = {"analysis/make_x.py": 'write_out(x_table(pd.read_csv(param_path("summary"))), param("x_table_file"))\n'
                                  'save_figure(x_fig(pd.read_csv(param_path("summary"))), param("fig_x_file"))\n',
            "analysis/make_body.py": "write_tex(t, out)\n",
            "analysis/run_all.py": runs("analysis/make_x.py", "analysis/make_body.py"),
            "analysis/explore/2026-12-03-e.py": 'save_figure(e_fig(d), param("fig_e_file"))\n',
            "analysis/archive/make_a.py": 'plt.savefig("paper/figures/fig_a.pdf")\n',
            "output/fig_z.pdf": "%PDF\n"}
    main = including("\\input{tables/table_x}", "\\includegraphics{figures/fig_x.pdf}  % old: figures/fig_x.pdf.bak",
                     "\\input{tables/old}", "\\input{tables/kept}", "\\input{tables/again} % release-ok: from 2024",
                     "\\input{tables/body}", "\\input{tables/gone}", "\\includegraphics{results/fig_y.pdf}",
                     "\\newcommand{\\sect}[1]{\\input{sections/#1}}", "\\includegraphics{../output/fig_z.pdf}",
                     "\\input{../../shared/boiler}", "\\includegraphics{figures/fig_e}",
                     "\\includegraphics{figures/fig_a}")
    paper = {"main.tex": main, "tables/table_x.tex": TABLE, "figures/fig_x.pdf": "%PDF\n",
             "figures/fig_x.pdf.bak": "%PDF\n", "sections/_archive/v1.tex": "\\includegraphics{figures/fig_gone}\n",
             "figures/fig_gone.pdf": "%PDF\n", "tables/old.tex": TABLE, "tables/kept.tex": TABLE,
             "tables/again.tex": TABLE,
             "tables/body.tex": "% Generated by make_body.py; edit the code that writes it, not this file.\n" + TABLE,
             "tables/gone.tex": "% Generated by gone.py; edit the code that writes it, not this file.\n" + TABLE,
             "results/fig_y.pdf": "%PDF\n", "sections/results.tex": "\\input{text/discussion}\n",
             "text/discussion.tex": "Our reading of the second report.\n", "figures/fig_e.pdf": "%PDF\n",
             "figures/fig_a.pdf": "%PDF\n"}
    config = (PY_CONFIG.replace('"sections/*.tex"', '"sections/**/*.tex"')
              + "release_ok:\n  paper/tables/kept.tex: kept from the 2024 run\n")
    write(tmp_path / "shared" / "boiler.tex", TABLE)
    p = release_project(tmp_path, code=code, paper=paper, params=params, config=config)
    listed = set(paper_list(p))
    assert listed == {audit_name(x) for x in unmade_lines(p)}
    assert listed == {"paper/tables/old.tex", "paper/tables/gone.tex", "paper/results/fig_y.pdf",
                      "paper/main.tex:14: sections/#1", "output/fig_z.pdf", "paper/text/discussion.tex",
                      "paper/figures/fig_e.pdf", "paper/figures/fig_a.pdf"}
    assert any("boiler.tex" in x and "outside the project" in x for x in release.audit(p).lines[release.RESULTS])


def test_the_summary_no_longer_counts_archive_copies(project, capsys):
    first = out_of(capsys, project).splitlines()[0]
    assert (project / "analysis" / "archive" / "old.R").is_file() and "archive" not in first
    assert "2 repeats in pipeline code (0 in explore)," in first


# The several-writers section reads the manuscript's results (several writers spec, 0.17.4): the files the
# manuscript includes, as the paper list reads them; archived files and tests are never writers.

def test_a_result_outside_the_kits_folders_named_by_two_scripts_has_several_writers(project):
    write(project / "paper" / "main.tex", paper_main("\\includegraphics{results/fig_y.pdf}",
                                                     "\\includegraphics{../output/fig_z}"))
    write(project / "paper" / "results" / "fig_y.pdf", "%PDF\n")
    write(project / "output" / "fig_z.pdf", "%PDF\n")
    write(project / "analysis" / "fig_a.R", 'ggsave("paper/results/fig_y.pdf")\nggsave("output/fig_z.pdf")\n')
    write(project / "analysis" / "fig_b.R", 'pdf("fig_y.pdf")\npdf(file.path(out, "fig_z"))\n')
    writers = code_map.build(project)["writers"]
    assert writers["results/fig_y.pdf"] == ["analysis/fig_a.R", "analysis/fig_b.R"]
    assert writers["output/fig_z.pdf"] == ["analysis/fig_a.R", "analysis/fig_b.R"]   # from the project root


def test_a_file_the_manuscript_doesnt_include_has_no_writers_listed(project):
    write(project / "paper" / "figures" / "f2.pdf", "%PDF\n")
    write(project / "paper" / "tables" / "t1.tex.bak", "x\n")       # its stem, t1.tex, is named by two scripts
    write(project / "analysis" / "fig_a.R", 'pdf("figures/f2.pdf")\n')
    write(project / "analysis" / "fig_b.R", 'pdf("f2.pdf")\n')
    assert code_map.build(project)["writers"] == {"tables/t1.tex": ["analysis/run_a.R", "analysis/run_b.R"]}


def test_archived_scripts_and_tests_are_never_writers(project):
    write(project / "analysis" / "archive" / "old_fig.R", 'pdf("figures/f1.pdf")\n')
    write(project / "analysis" / "tests" / "test_fig.py", 'def test_f():\n    assert open("paper/figures/f1.pdf")\n')
    assert "figures/f1.pdf" not in code_map.build(project)["writers"]      # run_b.R is its one writer


def test_the_manuscript_is_walked_once_per_map(tmp_path, monkeypatch):
    import check_bib
    calls, walk = [], check_bib.manuscript
    monkeypatch.setattr(check_bib, "manuscript", lambda *a, **k: calls.append(a) or walk(*a, **k))
    code = {"analysis/make_old.py": 'write_out(t, "paper/tables/old.tex")\n',
            "analysis/run_all.py": runs("analysis/make_old.py"),
            "analysis/explore/old.py": 'write_out(t, "old.tex")\n'}
    paper = {"main.tex": including("\\input{tables/old}", "\\input{tables/new}"), "tables/old.tex": TABLE,
             "tables/new.tex": TABLE}
    m = code_map.build(release_project(tmp_path, code=code, paper=paper))
    assert len(calls) == 1
    assert m["writers"] == {"tables/old.tex": ["analysis/explore/old.py", "analysis/make_old.py"]}
    assert [x.name for x in m["pipeline"]["paper"]] == ["paper/tables/new.tex"]


# With a run-all, a result's writers are the files the pipeline runs and explore files (review of 0.17.4): a check
# the pipeline doesn't run that quotes the tables' names isn't one.

def test_with_a_run_all_a_check_the_pipeline_doesnt_run_isnt_a_writer(tmp_path):
    code = {"bin/artifact_audit.py": 'DECLARED = {"fig.pdf": "analyst_fig.pdf"}\n'
                                     'for name in DECLARED:\n    print(open("paper/figures/" + name, "rb").read())\n',
            "analysis/check_fig.py": 'assert os.path.exists("paper/figures/fig.pdf")\n'}
    m = code_map.build(release_project(tmp_path, code=code))
    assert m["pipeline"]["run"] and "bin/artifact_audit.py" not in m["pipeline"]["graph"].run
    assert m["writers"] == {}                    # make_fig.py, which the pipeline runs, is its one writer


def test_with_a_run_all_a_pipeline_and_an_explore_script_quoting_a_figure_are_its_writers(tmp_path):
    code = {"analysis/make_x.py": 'plt.savefig("paper/figures/fig_x.pdf")\n',
            "analysis/run_all.py": runs("analysis/make_x.py"),
            "analysis/explore/x.py": 'save_figure(f, "fig_x.pdf")\n'}
    paper = {"main.tex": including("\\includegraphics{figures/fig_x}"), "figures/fig_x.pdf": "%PDF\n"}
    writers = code_map.build(release_project(tmp_path, code=code, paper=paper))["writers"]
    assert writers == {"figures/fig_x.pdf": ["analysis/explore/x.py", "analysis/make_x.py"]}


def test_with_a_run_all_two_pipeline_scripts_through_one_parameter_are_its_writers(tmp_path):
    params = RELEASE_PARAMS + "# The x table\nx_table_file: 'table_x.tex'\n"
    write_x = 'write_tex(x_table(pd.read_csv(param_path("summary"))), param("x_table_file"))\n'
    code = {"analysis/make_x.py": write_x, "analysis/make_x2.py": write_x, "analysis/unrun.py": write_x,
            "analysis/run_all.py": runs("analysis/make_x.py", "analysis/make_x2.py")}
    paper = {"main.tex": including("\\input{tables/table_x}"), "tables/table_x.tex": TABLE}
    writers = code_map.build(release_project(tmp_path, code=code, paper=paper, params=params))["writers"]
    assert writers == {"tables/table_x.tex": ["analysis/make_x.py", "analysis/make_x2.py"]}


def test_without_a_run_all_every_file_quoting_a_result_counts(project):
    write(project / "bin" / "artifact_audit.py", 'DECLARED = {"f1.pdf": "analyst_f1.pdf"}\n')
    assert code_map.build(project)["pipeline"]["run"] is None
    assert code_map.build(project)["writers"]["figures/f1.pdf"] == ["analysis/run_b.R", "bin/artifact_audit.py"]


def test_the_code_check_has_the_code_rules(project, capsys):
    """Code rules spec §6: the --files check and the --all count learn the code rules' kinds."""
    write(project / "analysis" / "run_a.R", RUN_A + "# Previously the mean.\n")
    out = out_of(capsys, project, "--files", "analysis/run_a.R")
    assert "## Code check (lint_code.py: typed numbers, dates and paths; functions in pipeline scripts; the code " \
           "rules)" in out
    assert "analysis/run_a.R:13: comment history: \"Previously\"" in section(out, "Code check")
    backlog = section(out_of(capsys, project, "--all"), "Code check")
    assert "comment history 1" in backlog and "missing description " in backlog


def test_the_code_maps_count_has_the_formatting_kind(project, capsys):
    """Code rules spec §6: with the formatter's settings, the --all count says how many files aren't formatted."""
    write(project / "air.toml", "[format]\nline-width = 120\n")
    write(project / "analysis" / "late.R", "# Reads the panel.\nx<-c(1,2)\n")
    backlog = section(out_of(capsys, project, "--all"), "Code check")
    assert "not formatted " in backlog and "formatting not counted" not in backlog
    (project / "air.toml").unlink()
    backlog = section(out_of(capsys, project, "--all"), "Code check")
    assert "not formatted " not in backlog and "formatting not counted: scaffold.py add-format turns the check on, when the user says so" in backlog


# --- tables written by write_plain_table() (plain tables spec section 4) ----------------------------------------------

TABLE_ONLY = 'open("paper/tables/main.tex", "w").write(rows)\n'
BOTH_LIBS = {**LIB, "lib/plain_tables.R": (PLUGIN_ROOT / "templates" / "tables" / "plain_tables.R").read_text()}


def test_the_commands_file_is_on_neither_of_the_maps_lists(tmp_path):
    second = PLAIN_TABLE.replace('param_path("table_main")', '"paper/tables/fares.tex"')
    code = {**BOTH_LIBS, "analysis/make_fares.py": second, "analysis/run_all.py": runs("analysis/make_fares.py")}
    m = code_map.build(plain_project(tmp_path, code=code))
    assert m["pipeline"]["paper"] == [] and m["pipeline"]["unmade"] == []
    assert m["writers"] == {}                    # both scripts write it, and both languages' plain_tables files name it


def test_the_map_says_when_no_pipeline_file_calls_write_plain_table(tmp_path):
    code = {"analysis/make_table.py": TABLE_ONLY, "analysis/explore/later.py": PLAIN_TABLE}
    paper = {"tables/table_commands.tex": commands_text(tmp_path)}
    p = plain_project(tmp_path / "a", code=code, paper=paper, made=False)
    assert paper_list(p) == {COMMANDS_TEX: f"{COMMANDS_TEX}  used by the paper; no pipeline file calls "
                                           "write_plain_table(), which writes it; called only outside the pipeline, by "
                                           "analysis/explore/later.py:12"}
    assert [audit_name(x) for x in unmade_lines(p)] == [COMMANDS_TEX]
    (p / "analysis/explore/later.py").unlink()
    assert paper_list(p) == {COMMANDS_TEX: f"{COMMANDS_TEX}  used by the paper; no pipeline file calls "
                                           "write_plain_table(), which writes it"}
    other = PLAIN_TABLE.replace('param_path("table_main")', '"paper/appendix/main.tex"')
    write(p / "analysis/explore/later.py", other)
    assert "called" not in paper_list(p)[COMMANDS_TEX].split("which writes it")[1]          # another folder's file
    write(p / "analysis/make_table.py", TABLE_ONLY + other)
    assert paper_list(p) == {COMMANDS_TEX: f"{COMMANDS_TEX}  used by the paper; no pipeline file writes a table in its "
                                           "folder with write_plain_table(), which writes it"}


def test_a_persons_table_commands_file_is_in_the_several_writers_list(tmp_path):
    code = {"analysis/make_table.py": TABLE_ONLY + 'open("paper/tables/table_commands.tex", "w").write(x)\n',
            "analysis/make_fig.py": 'open("paper/tables/table_commands.tex", "w").write(y)\n'}
    p = plain_project(tmp_path, code=code, paper={"tables/table_commands.tex": "% ours\n"}, made=False)
    assert code_map.build(p)["writers"] == {
        "tables/table_commands.tex": ["analysis/make_fig.py", "analysis/make_table.py"]}


def test_a_word_in_the_kits_plain_tables_file_makes_no_second_writer(tmp_path):
    main = PLAIN_MAIN.replace("\\end{document}", "\\includegraphics{figures/line}\n\\end{document}")
    code = {**BOTH_LIBS, "analysis/make_fig.py": 'plt.savefig("paper/figures/line.pdf")\nplt.savefig("fig.pdf")\n'}
    m = code_map.build(plain_project(tmp_path, code=code, paper={"main.tex": main, "figures/line.pdf": "%PDF\n"}))
    assert m["writers"] == {} and m["pipeline"]["paper"] == []


def test_the_plain_tables_settings_are_used_parameters(tmp_path):
    m = code_map.build(plain_project(tmp_path))
    assert m["users"]["table_numbers_folder"] == {"lib/plain_tables.py"}
