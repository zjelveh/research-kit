import re

import pytest

import pipeline
from build_fixture import CONFIG, git, init_repo, minimal_project, write
from kitlib import PLUGIN_ROOT


def follow(files, starts, library=()):
    return pipeline.follow(files, list(starts), list(library))


# --- what the pipeline runs ------------------------------------------------------------------------------

def test_an_r_run_all_runs_the_scripts_it_names_in_strings():
    files = {"analysis/run_all.R": 'run("stage 1", rscript, "analysis/a.R")\n',
             "analysis/a.R": "x <- 1\n", "analysis/b.R": "y <- 2\n"}
    assert follow(files, ["analysis/run_all.R"]) == {"analysis/run_all.R", "analysis/a.R"}


def test_a_shell_run_all_names_scripts_by_path_or_bare_name():
    files = {"run.sh": 'cd "$PAPER"\npool_run py plots/ \\\n  make_fig \\\n  make_table\npython $DIR/est.py  # also x.py\n'
                       'echo "split core budget"\n',
             "a/plots/make_fig.py": "", "a/tables/make_table.py": "", "a/est.py": "", "a/core.py": "",
             "a/x.py": "", "a/_archive/make_table.py": ""}
    assert follow(files, ["run.sh"]) == {"run.sh", "a/plots/make_fig.py", "a/tables/make_table.py", "a/est.py"}


def test_a_comment_after_a_backtick_is_a_comment():
    files = {"run.sh": "pool_run py e/ \\\n  `# make_old RETIRED` \\\n  make_new\n", "e/make_old.py": "",
             "e/make_new.py": ""}
    assert follow(files, ["run.sh"]) == {"run.sh", "e/make_new.py"}


def test_a_path_matches_only_at_a_slash():
    files = {"analysis/run_all.R": 'source("analysis/attribution.R")\n', "analysis/attribution.R": "",
             "analysis/tests/test-attribution.R": ""}
    assert follow(files, ["analysis/run_all.R"]) == {"analysis/run_all.R", "analysis/attribution.R"}


def test_other_code_is_followed_only_through_invocations_and_imports():
    files = {"run_all.py": 'import subprocess\nsubprocess.run(["python", "fig.py"])\n',
             "fig.py": ('"""Reads out.csv (made by freeze.py)."""\n'
                        'import lib.helpers\nfrom tools.va import est\n'
                        'raise SystemExit("run r$run in check.py first")  # see old.py\n'
                        'built_by = "maker.py"\n'
                        'exec(open("step.py").read())\n'),
             "freeze.py": "", "check.py": "", "old.py": "", "maker.py": "", "step.py": "",
             "lib/helpers.py": "", "tools/va/est.py": "", "other/tools/va.py": "x = 1\n"}
    assert follow(files, ["run_all.py"]) == {"run_all.py", "fig.py", "step.py", "lib/helpers.py",
                                             "tools/va/est.py", "other/tools/va.py"}


def test_r_source_is_followed_and_the_library_and_numbers_count():
    files = {"analysis/run_all.R": 'source("analysis/01_prep.R")\n',
             "analysis/01_prep.R": 'source("analysis/helpers.R")\nx <- 1\n', "analysis/helpers.R": "",
             "analysis/R/lib.R": "f <- function() 1\n", "analysis/numbers/make_numbers.R": "",
             "analysis/unused.R": ""}
    run = pipeline.follow(files, ["analysis/run_all.R"], ["analysis/R"], ["analysis/numbers/make_numbers.R"])
    assert run == {"analysis/run_all.R", "analysis/01_prep.R", "analysis/helpers.R", "analysis/R/lib.R",
                   "analysis/numbers/make_numbers.R"}


def test_run_alls_from_the_key_or_by_name():
    files = ["analysis/run_all.R", "analysis/explore/run_all.R", "archive/run_all.py", "x/run_cascade.sh"]
    assert pipeline.run_alls({}, files, []) == ["analysis/run_all.R"]
    assert pipeline.run_alls({"run_all": ["x/run_cascade.sh"]}, files, []) == ["x/run_cascade.sh"]
    assert pipeline.run_alls({"run_all": []}, files, []) is None
    assert pipeline.run_alls({}, ["analysis/a.R"], []) is None


# --- reads and writes ------------------------------------------------------------------------------------

def uses(text, f="a.py", params=None, root=None):
    u = pipeline.uses(f, text, params or {}, root)
    return dict(u.reads), dict(u.writes), dict(u.loose)


def test_literals_and_held_names_on_read_and_write_calls():
    reads, writes, _ = uses('CSV = ROOT / "out/es.csv"\n'
                            'OUT = DIR / "es_rows.csv"\n'
                            'es = pd.read_csv(CSV)\n'
                            'es.assign(x=1).to_csv(OUT, index=False)\n')
    assert reads == {"out/es.csv": [3]} and writes == {"es_rows.csv": [4]}


def test_a_frame_read_from_a_file_does_not_hold_the_file():
    reads, writes, _ = uses('r = pd.read_feather("data/big.feather")\n'
                            'x = r[r.a > 0].copy()\n'
                            'fr = pd.read_feather(r"data/big.feather"); fr = fr.copy()\n')
    assert reads == {"data/big.feather": [1, 3]} and writes == {}


def test_a_read_inside_a_write_statement_stays_a_read():
    reads, writes, _ = uses('write_csv(f(df, pd.read_csv(param_path("tests_file"))), param_path("out_file"))\n',
                            params={"tests_file": "res/tests.csv", "out_file": "res/abc.csv"})
    assert reads == {"res/tests.csv": [1]} and writes == {"res/abc.csv": [1]}


def test_r_writers_over_several_lines_and_cat_needs_a_file():
    reads, writes, _ = uses('writeLines(c("\\\\begin{table}",\n  "x",\n  "\\\\end{table}"),\n'
                            '           file.path(paths$tables, "table1.tex"))\n'
                            'cat("x.csv")\n'
                            'cat("done", file = "log.txt")\n'
                            'd <- readRDS(file.path("data", "clean.rds"))\n', f="a.R")
    assert writes == {"table1.tex": [1], "log.txt": [6]} and reads == {"clean.rds": [7]}


def test_open_modes():
    reads, writes, _ = uses('with open("a.json") as f: pass\nwith open("b.json", "w") as f: pass\n')
    assert reads == {"a.json": [1]} and writes == {"b.json": [2]}


def test_names_passed_to_helpers_are_loose_writes_only():
    _, writes, loose = uses('save_fig("fig2.pdf", 6, 4, g)\n'
                            'write_result_csv(res, sprintf("%s_%s.csv", a, b))\n'
                            'out = "res/x.csv"\n', f="a.R")
    assert writes == {} and loose == {"fig2.pdf": [1]}


def test_templates_are_globs_and_only_loose():
    _, writes, loose = uses('res.to_csv(Path(__file__).with_name(f"its_{variant}.csv"))\n'
                            'df.to_csv(".csv")\n')
    assert writes == {} and loose == {"its_*.csv": [1]}


def test_a_parameter_named_in_a_string_is_a_loose_write():
    _, writes, loose = uses('for key in ("est_file", "checks_file"):\n    write_csv(frame, param_path(key))\n',
                            params={"est_file": "res/est.csv", "checks_file": "res/checks.csv"})
    assert writes == {} and set(loose) == {"res/est.csv", "res/checks.csv"}


def test_data_names():
    assert pipeline.data_name("/proj/out/x.csv", "/proj") == "out/x.csv"
    assert pipeline.data_name("/elsewhere/x.csv", "/proj") is None
    assert pipeline.data_name("%s.csv") is None
    assert pipeline.data_name("res/%s_main.csv") == "res/*_main.csv"
    assert pipeline.data_name("x.R") is None


def test_comments_and_docstrings_are_not_read():
    reads, writes, _ = uses('"""Writes out.csv."""\n# df.to_csv("old.csv")\nx = 1\n')
    assert reads == {} and writes == {}


@pytest.mark.parametrize("a, b, same", [
    ("out/tables/es.csv", "es.csv", True), ("./es.csv", "es.csv", True), ("es.csv", "tables/es.csv", True),
    ("mes.csv", "es.csv", False), ("out/its_level.csv", "its_*.csv", True), ("a/es.csv", "b/es.csv", False),
])
def test_same_file(a, b, same):
    assert pipeline.same(a, b) is same


# --- files the pipeline reads but doesn't make -----------------------------------------------------------

FILES = {
    "run_all.py": 'import subprocess\nsubprocess.run(["python", "analysis/make_fig.py"])\n',
    "analysis/make_fig.py": 'CSV = "out/es.csv"\nes = pd.read_csv(CSV)\nraw = pd.read_csv("data/raw.csv")\n',
    "analysis/freeze_es.py": 'es.to_csv("out/es.csv")\n',
    "analysis/explore/look.py": 'pd.read_csv("out/other.csv")\n',
    "analysis/make_other.py": 'pd.DataFrame().to_csv("out/other.csv")\n',
}


def graph(files=FILES):
    return pipeline.graph(files, ["run_all.py"], [], {})


def test_the_frozen_case_is_listed_with_its_reader_and_writer():
    [x] = pipeline.unmade(graph(), [])
    assert (x.name, x.readers, x.writers) == ("out/es.csv", [("analysis/make_fig.py", 2)],
                                               [("analysis/freeze_es.py", 1)])
    assert pipeline.unmade(graph(), ["out/es.csv"]) == []


def test_a_pipeline_writer_or_no_writer_at_all_is_not_listed():
    files = dict(FILES)
    files["run_all.py"] += 'subprocess.run(["python", "analysis/freeze_es.py"])\n'
    assert pipeline.unmade(graph(files), []) == []


def test_resolve_tries_the_readers_folder_and_up(tmp_path):
    write(tmp_path / "a" / "out" / "es.csv", "x\n")
    write(tmp_path / "top.csv", "x\n")
    assert pipeline.resolve(tmp_path, "a/plots/fig.py", "out/es.csv") == "a/out/es.csv"
    assert pipeline.resolve(tmp_path, "a/plots/fig.py", "top.csv") == "top.csv"
    assert pipeline.resolve(tmp_path, "a/plots/fig.py", "none.csv") == "none.csv"


def test_paper_files_count_only_when_the_manuscript_includes_them(tmp_path):
    p = minimal_project(tmp_path, CONFIG)
    write(p / "paper" / "main.tex", "\\includegraphics{figures/fig_used}\n\\input{tables/t_used}\n"
                                    "% fig_old was the first draft\n")
    for name in ("figures/fig_used.pdf", "figures/fig_old.pdf", "figures/fig_made.pdf"):
        write(p / "paper" / name, "x\n")
    write(p / "paper" / "tables" / "t_used.tex", TABULAR)
    write(p / "paper" / "sections" / "s.tex", "\\includegraphics{figures/fig_made}\n")
    init_repo(p / "paper")
    files = {"run_all.py": 'import subprocess\nsubprocess.run(["python", "make.py"])\n',
             "make.py": 'save_fig("fig_made", 6, 4)\n', "old.py": 'plt.savefig("paper/figures/fig_used.pdf")\n'}
    g = pipeline.graph(files, ["run_all.py"], [], {})
    found = {x.name: x.writers for x in pipeline.paper_unmade(p, pipeline_cfg(), files, g, {}, {})}
    assert found == {"paper/figures/fig_used.pdf": [("old.py", 1)], "paper/tables/t_used.tex": []}


def pipeline_cfg():
    import yaml
    return yaml.safe_load(CONFIG)


TABULAR = "\\begin{tabular}{l}\nx \\\\\n\\end{tabular}\n"     # a table's body, as the writer's would be


def test_a_reader_that_builds_checks_or_shows_its_path_does_not_make_it():
    _, _, loose = uses('CSV = Path("out/es.csv")\n'
                       'path = param_path("es_file")\n'
                       'assert os.path.exists(CSV)\n'
                       'print(f"read {CSV}")\n'
                       'es = pd.read_csv(path)\n'
                       'cmp = pd.read_csv(CSV)\n'
                       'check(CSV)\n', params={"es_file": "out/es2.csv"})
    assert loose == {}                       # check(CSV) would count, but the file reads out/es.csv itself


def test_the_source_of_a_copy_is_read_and_annotated_assignments_hold_names():
    reads, writes, _ = uses('SRC: Path = ROOT / "raw/in.csv"\nshutil.copy(SRC, "out/copy.csv")\n')
    assert reads == {"raw/in.csv": [2]} and writes == {"out/copy.csv": [2]}


def test_a_make_variable_folder_is_any_folder():
    files = {"Makefile": "all:\n\tpython $(SRC)/make_fig.py\n", "code/make_fig.py": ""}
    assert follow(files, ["Makefile"]) == {"Makefile", "code/make_fig.py"}


def test_many_held_variables_stay_fast():
    import time
    text = "".join(f'V{i} = "out/f{i}.csv"\n' for i in range(1500)) + "pd.read_csv(V7)\n"
    start = time.time()
    reads, _, _ = uses(text)
    assert reads == {"out/f7.csv": [1501]} and time.time() - start < 5


def test_a_paper_table_written_through_a_path_parameter_is_made_by_the_pipeline(tmp_path):
    p = minimal_project(tmp_path, CONFIG)
    write(p / "paper" / "main.tex", "\\input{tables/balance}\n\\input{tables/other}\n")
    for name in ("tables/balance.tex", "tables/other.tex"):
        write(p / "paper" / name, TABULAR)
    init_repo(p / "paper")
    files = {"run_all.py": 'import subprocess\nsubprocess.run(["python", "make_tab.py"])\n',
             "make_tab.py": 'write_tex(tex_table("lc", rows, style), param_path("balance_tex"))\n'}
    params = {"balance_tex": "paper/tables/balance.tex"}
    g = pipeline.graph(files, ["run_all.py"], [], params)
    found = {x.name for x in pipeline.paper_unmade(p, pipeline_cfg(), files, g, params, params)}
    assert found == {"paper/tables/other.tex"}


def test_an_import_matching_several_modules_prefers_the_one_beside_the_importer_then_the_librarys():
    files = {"analysis/numbers/make_numbers.py": "from bootstrap import ci\n", "analysis/numbers/bootstrap.py": "",
             "vendored/repo/bootstrap.py": "", "analysis/lib/helpers.py": "", "other/helpers.py": "",
             "analysis/run.py": "import helpers\n"}
    assert follow(files, ["analysis/numbers/make_numbers.py"]) == {"analysis/numbers/make_numbers.py",
                                                                  "analysis/numbers/bootstrap.py"}
    assert follow(files, ["analysis/run.py"], library=["analysis/lib"]) >= {"analysis/run.py", "analysis/lib/helpers.py"}
    assert "other/helpers.py" not in follow(files, ["analysis/run.py"], library=["analysis/lib"])
    assert follow({"a/x.py": "import m\n", "b/m.py": "", "c/m.py": ""}, ["a/x.py"]) == {"a/x.py", "b/m.py", "c/m.py"}


# --- shell paths, bare names and modules -----------------------------------------------------------------------

def test_a_shell_path_gives_no_bare_names_from_its_folders():
    files = {"a/run.sh": "run_one py data_prep/check_inputs.py\n", "a/data_prep/check_inputs.py": "",
             "x/data_prep.py": "", "y/check_inputs.py": ""}
    assert follow(files, ["a/run.sh"]) == {"a/run.sh", "a/data_prep/check_inputs.py"}


def test_a_shell_path_is_resolved_from_its_folder_and_up():
    files = {"a/b/run.sh": "for m in \\\n  ../../m/x.py \\\n  sub/y.py ; do run_one py \"$m\"; done\n",
             "m/x.py": "", "a/sub/y.py": "", "other/sub/y.py": ""}
    assert follow(files, ["a/b/run.sh"]) == {"a/b/run.sh", "m/x.py", "a/sub/y.py"}


def test_a_shell_line_reaches_bare_names_a_variables_path_and_a_module():
    files = {"run.sh": ('pool_run py est/ \\\n  run_a \\\n  run_b\nrun_py "$SRC"/clean_data\n'
                        'python "$(dirname "$0")/beside.py"\npython -m pkg.module\ncat results.csv\n'),
             "est/run_a.py": "", "est/run_b.py": "", "s/clean_data.py": "", "beside.py": "", "s/beside.py": "",
             "pkg/module.py": "", "other/module.py": "", "q/results.py": ""}
    assert follow(files, ["run.sh"]) == {"run.sh", "est/run_a.py", "est/run_b.py", "s/clean_data.py",
                                         "beside.py", "pkg/module.py"}


def test_a_variables_path_is_resolved_like_a_step_and_never_reaches_an_archived_copy():
    files = {"run.sh": 'python "$SRC"/main.py\n', "main.py": "", "other/main.py": "",
             "a/run.sh": 'python "$SRC"/step.py\n', "src/step.py": "", "analysis/archive/step.py": "import helper\n",
             "analysis/archive/helper.py": ""}
    assert follow(files, ["run.sh"]) == {"run.sh", "main.py"}
    assert follow(files, ["a/run.sh"]) == {"a/run.sh", "src/step.py"}


def test_a_module_needs_python_and_cd_or_a_folders_path_reach_nothing():
    files = {"run.sh": ('git commit -m update\n"$PY" -u -m pkg.mod\nuv run --frozen python3 -m tools.check\n'
                        'cd modeling/prediction\npython run.py --outdir analysis/tables\n'),
             "update.py": "", "pkg/mod.py": "", "tools/check.py": "", "modeling/prediction/run.py": "",
             "prediction.py": "", "tables.py": "", "analysis/tables/make.py": ""}
    assert follow(files, ["run.sh"]) == {"run.sh", "pkg/mod.py", "tools/check.py", "modeling/prediction/run.py"}


@pytest.mark.parametrize("line", ['"$VENV/bin/python" -m pkg.module', "$ROOT/.venv/bin/python -m pkg.module",
                                  "python -X dev -m pkg.module", "python -W ignore -m pkg.module",
                                  "$(which python) -m pkg.module", "${VENV}/bin/python3.11 -B -m pkg.module"])
def test_a_module_after_any_python_and_its_options(line):
    files = {"run.sh": line + "\npython -u script.py -m model\n", "pkg/module.py": "", "script.py": "",
             "model.py": ""}
    assert follow(files, ["run.sh"]) == {"run.sh", "pkg/module.py", "script.py"}


def test_a_folders_name_is_skipped_only_where_the_path_is_that_folder():
    files = {"analysis/run.sh": 'run_py "$SRC"/prediction\nrun_py "$SRC"/modeling\n', "analysis/prediction.py": "",
             "modeling/prediction/__init__.py": "", "modeling/fit.py": "", "modeling.py": ""}
    assert follow(files, ["analysis/run.sh"]) == {"analysis/run.sh", "analysis/prediction.py"}


# --- Python imports (§2) ----------------------------------------------------------------------------------------

def test_imports_with_as_star_semicolons_and_continuations():
    files = {"run_all.py": ("import va06 as v6, va09 as v9\nfrom lib import helpers as h\nfrom p import *\n"
                            "sys.path.insert(0, 'x;y'); import semi as s\nimport cont, \\\n    cont2\n"),
             "va06.py": "", "va09.py": "", "lib/helpers.py": "", "p/__init__.py": "", "semi.py": "", "cont.py": "",
             "cont2.py": "", "lib/other.py": ""}
    assert follow(files, ["run_all.py"]) == {"run_all.py", "va06.py", "va09.py", "lib/helpers.py", "p/__init__.py",
                                             "semi.py", "cont.py", "cont2.py"}


def test_relative_imports_resolve_from_the_importers_folder():
    files = {"a/b/run.py": ("from . import m\nfrom . import (n1, n2)\nfrom .mm import f\nfrom ..up import g\n"
                            "from ....gone import z\n"),
             "a/b/__init__.py": "", "a/b/m.py": "", "a/b/n1.py": "", "a/b/n2/__init__.py": "", "a/b/mm.py": "",
             "a/b/mm/f.py": "", "a/up.py": "", "gone.py": "", "x/m.py": "", "a/b.py": ""}
    assert follow(files, ["a/b/run.py"]) == {"a/b/run.py", "a/b/__init__.py", "a/b/m.py", "a/b/n1.py",
                                             "a/b/n2/__init__.py", "a/b/mm.py", "a/b/mm/f.py", "a/up.py"}


def test_py_imports():
    assert pipeline.py_imports("import numpy as np, pandas as pd") == [("numpy", []), ("pandas", [])]
    assert pipeline.py_imports("x(); from p.q import m as r, s") == [("p.q", ["m", "s"])]
    assert pipeline.py_imports("from .. import (a,  b)") == [("..", ["a", "b"])]
    assert pipeline.py_imports('print("import x; import y")') == []


# --- reads through a helper's parameter (§4) -----------------------------------------------------------------------

def helper_uses(text, f="a.py", params=None, more=None):
    """uses() of one file, with the helpers the files (it and more) define."""
    files = {f: text, **(more or {})}
    clean = {g: pipeline.without_docstrings(t) if g.endswith(".py") else t for g, t in files.items()}
    stmts = {g: pipeline.statements(g, clean[g]) for g in files}
    helpers = pipeline.reading_helpers(files, stmts, set(files))
    u = pipeline.uses(f, text, params or {}, None, False, stmts[f], helpers)
    return dict(u.reads), dict(u.writes), dict(u.loose)


def test_a_helper_reading_its_parameter_makes_its_callers_name_a_read():
    text = ('class Stale(Exception):\n    """A docstring alone: blanked, the file wouldn\'t parse."""\n\n'
            'def frozen_row_order(df, path, label):\n    """Rows in the frozen order."""\n'
            '    order = pd.read_feather(path)\n    return df.loc[order.i]\n\n'
            'def predictions(df):\n    return frozen_row_order(df, param_path("trainer_row_order_file"), "trainer")\n')
    reads, writes, loose = helper_uses(text, params={"trainer_row_order_file": "out/rows.feather"})
    assert reads == {"out/rows.feather": [10]} and writes == {} and loose == {}


def test_helper_calls_by_keyword_on_a_method_and_with_a_one_line_def():
    text = ('def get_frame(n, path):\n    return pd.read_csv(path)\n\n'
            'class Store:\n    def get(self, path):\n        return pd.read_parquet(path)\n\n'
            'def raw(p): return Path(p).read_text()\n\n'
            'get_frame(3, path="k.csv")\nstore.get("m.parquet")\nraw("r.json")\n')
    assert helper_uses(text)[0] == {"k.csv": [10], "m.parquet": [11], "r.json": [12]}


def test_r_helpers_braced_or_not_and_a_positional_after_a_named_argument():
    text = ('load_it <- function(n, path) {\n  x <- readRDS(path)\n  x\n}\n'
            'get2 = function(file) read.csv(file = file)\n'
            'load_it(n = 3, "x.rds")\nlib::get2("y.csv")\nobj$get2("z.csv")\n'
            'lapply(xs, FUN = function(p) read.csv(p))\nFUN("w.csv")\n')
    reads, _, loose = helper_uses(text, f="a.R")
    assert reads == {"x.rds": [6], "y.csv": [7], "z.csv": [8]} and loose == {"w.csv": [10]}


def test_a_helper_through_a_helper_and_option_arguments():
    text = ('def a(p, columns):\n    return pd.read_csv(p, columns=columns)\n'
            'def b(q, cols):\n    return a(q, columns=cols)\n'
            'b("x.csv", "y.csv")\na("z.csv", columns="c.csv")\n')
    reads, _, loose = helper_uses(text)
    assert reads == {"x.csv": [5], "z.csv": [6]} and set(loose) == {"y.csv", "c.csv"}


def test_a_helper_that_writes_or_replaces_its_parameter_doesnt_read_it():
    text = ('def write_out(df, path):\n    df.to_csv(path)\n    return sha(open(path, "rb").read())\n'
            'def kept(path):\n    path = Path(path)\n    return pd.read_csv(path)\n'
            'write_out(df, "out.csv")\nkept("k.csv")\nfixed("f.csv")\n')
    reads, _, loose = helper_uses(text, more={"lib.py": 'def fixed(path):\n    path = "z.csv"\n'
                                                        '    return pd.read_csv(path)\n'})
    assert reads == {"k.csv": [8]} and set(loose) == {"out.csv", "f.csv"}


def test_a_statements_other_names_keep_the_loose_write():          # write_tex(csv_table(...), ...)
    reads, writes, loose = helper_uses('write_tex(csv_table(param_path("x_csv"), 3), param_path("x_tex"))\n',
                                       params={"x_csv": "t/x.csv", "x_tex": "t/x.tex"},
                                       more={"lib.py": "def csv_table(path, digits):\n    return pd.read_csv(path)\n"})
    assert reads == {"t/x.csv": [1]} and writes == {} and loose == {"t/x.tex": [1]}


def test_the_calling_files_own_definition_comes_first():
    lib = {"lib.py": "def get_frame(path):\n    return pd.read_csv(path)\n"}
    assert helper_uses('def get_frame(p):\n    return p\nget_frame("x.csv")\n', more=lib)[0] == {}
    assert helper_uses('get_frame("x.csv")\n', more=lib)[0] == {"x.csv": [1]}
    assert helper_uses('get_frame("x.csv")\n', more={"lib.R": "get_frame <- function(p) read.csv(p)\n"})[0] == {}


def test_a_read_positions_default_is_read_at_the_definition_and_a_frame_holds_nothing():
    text = ('def get_frame(path=param_path("x")):\n    return pd.read_csv(path)\n'
            'df = get_frame(param_path("y"))\ndf.to_csv(param_path("z"))\n')
    reads, writes, _ = helper_uses(text, params={"x": "d/x.csv", "y": "d/y.csv", "z": "d/z.csv"})
    assert reads == {"d/x.csv": [1], "d/y.csv": [3]} and writes == {"d/z.csv": [4]}


def test_a_held_name_counts_only_outside_strings_and_inside_braces():
    reads, writes, _ = uses('s <- "keep.csv"\nwrite.csv(d, sprintf("flow_%s.csv", mode))\n'
                            'x <- read.csv(glue("{s}"))\n', f="a.R")
    assert writes == {} and reads == {"keep.csv": [3]}


def test_uses_without_helpers_reads_no_call_as_a_read():
    reads, _, loose = uses('def get_frame(p):\n    return pd.read_csv(p)\nget_frame("x.csv")\n')
    assert reads == {} and loose == {"x.csv": [3]}


def test_a_file_that_makes_a_file_and_then_reads_it_still_makes_it():
    lib = {"lib.py": 'def sha_file(p):\n    return hashlib.sha256(open(p, "rb").read()).hexdigest()\n'}
    reads, _, loose = helper_uses('emit_table(df, "out/t.csv")\nmanifest = {"t": sha_file("out/t.csv")}\n', more=lib)
    assert reads == {"out/t.csv": [2]} and loose == {"out/t.csv": [1]}
    reads, _, loose = helper_uses('x = sha_file("out/t.csv")\nemit_table(df, "out/t.csv")\n', more=lib)
    assert reads == {"out/t.csv": [1]} and loose == {}      # read first: taken as the file's input


def test_an_open_that_writes_or_may_write_doesnt_make_a_reader():
    text = ('def write_rows(path, rows):\n    with open(path, "wt") as fh:\n        fh.writelines(rows)\n'
            'def dump(path, mode):\n    with open(path, mode) as fh:\n        fh.write("x")\n'
            'def peek(path):\n    with open(path, mode="r") as fh:\n        return fh.read()\n'
            'write_rows("out/a.csv", rows)\ndump("out/b.csv", "w")\npeek("in/c.csv")\n')
    reads, _, loose = helper_uses(text)
    assert reads == {"in/c.csv": [12]} and set(loose) == {"out/a.csv", "out/b.csv"}


def test_a_copys_source_is_read_and_its_destination_isnt():
    reads, _, loose = helper_uses('stage("in/a.csv", "out/a.csv")\n',
                                  more={"lib.py": "def stage(src, dst):\n    shutil.copy(src, dst)\n"})
    assert reads == {"in/a.csv": [1]} and loose == {"out/a.csv": [1]}
    reads, _, loose = helper_uses('stage("in/a.csv", "out/a.csv")\n', f="a.R",
                                  more={"lib.R": "stage <- function(from, to) file.copy(from, to)\n"})
    assert reads == {"in/a.csv": [1]} and loose == {"out/a.csv": [1]}


def test_only_a_writes_target_is_written():
    text = ('plot_it <- function(path, out) {\n  d <- read.csv(path)\n  cat("reading", path, file = stderr())\n'
            '  ggsave(out, ggplot(d) + ggtitle(path))\n}\n'
            'save_hash <- function(df, path) {\n  fwrite(df, path)\n  digest(fread(path))\n}\n'
            'plot_it("x.csv", "fig.pdf")\nsave_hash(d, "out.csv")\n')
    reads, _, loose = helper_uses(text, f="a.R")
    assert reads == {"x.csv": [10]} and set(loose) == {"fig.pdf", "out.csv"}


def test_a_reassignment_inside_an_if_keeps_the_read_position():
    text = ('def get_data(path=None):\n    if path is None:\n        path = "d.csv"\n    return pd.read_csv(path)\n'
            'get_data("x.csv")\n')
    assert helper_uses(text)[:3:2] == ({"d.csv": [4], "x.csv": [5]}, {})     # the def line makes nothing
    text = ('load_it <- function(path = NULL) {\n  if (is.null(path)) {\n    path <- param_path("d")\n  }\n'
            '  read.csv(path)\n}\nload_it("x.csv")\n')
    assert helper_uses(text, f="a.R", params={"d": "d.csv"})[0]["x.csv"] == [7]


def test_an_unbraced_r_if_keeps_the_read_position():
    text = ('load_it <- function(path = NULL) {\n  if (is.null(path))\n    path <- "d.csv"\n  read.csv(path)\n}\n'
            'load_it("x.csv")\n')
    assert helper_uses(text, f="a.R")[0]["x.csv"] == [6]


def test_a_statement_carried_past_a_functions_end_is_cut_there():
    pad = "\n" * 30                              # the joiner stops after 30 lines
    text = ('def a(path):\n    sql = """\n    SELECT (x\n    """\n    return path\n'
            'def b(path):\n    return pd.read_csv(path)\n' + pad + 'a("x.csv")\nb("y.csv")\n')
    reads, _, loose = helper_uses(text)
    assert reads == {"y.csv": [39]} and loose == {"x.csv": [38]}
    text = ('a <- function(path) {\n  msg <- "open (\n  "\n  path\n}\n'
            'b <- function(path) read.csv(path)\n' + pad + 'a("x.csv")\n')
    reads, _, loose = helper_uses(text, f="a.R")
    assert reads == {} and loose == {"x.csv": [37]}


def test_an_r_definition_holds_no_names():
    text = ('get_frame <- function(path = param_path("x")) {\n  read.csv(path)\n}\n'
            'write.csv(get_frame(), "out.csv")\n')
    reads, writes, _ = helper_uses(text, f="a.R", params={"x": "d/x.csv"})
    assert reads == {"d/x.csv": [1]} and writes == {"out.csv": [4]}


@pytest.mark.parametrize("text", ["x = " + "-" * 100000 + "1\n", "x = " + "+".join(["1"] * 100000) + "\n",
                                  'def f(p):\r    """Lone carriage returns."""\r    return pd.read_csv(p)\r'])
def test_a_file_python_cant_parse_or_count_like_git_has_no_helpers(text):
    assert pipeline.without_docstrings(text) == text
    assert pipeline.reading_helpers({"a.py": text}, {}, ["a.py"]).by_name == {}


# --- the files write_plain_table() writes (plain tables spec section 3.5) ---------------------------------------------

TABLE_PARAMS = {"towns_file": "paper/tables/towns.tex", "fares_file": "paper/tables/fares.tex",
                "stops_csv": "data/stops.csv", "table_numbers_folder": "analysis/table_numbers", "own": "out/own"}
COMMANDS = "paper/tables/table_commands.tex"
KIT_TABLES = PLUGIN_ROOT / "templates" / "tables"


def tables_of(text, f="a.py", params=TABLE_PARAMS, library=None, root=None):
    """One file's use of write_plain_table(), in a pipeline whose library has the kit's two files and these."""
    files = {f: text, "run_all.sh": f"run {f}\n", **{f"lib/{n}": (KIT_TABLES / n).read_text() for n in (
        "plain_tables.py", "plain_tables.R", "tex_tables.py", "tex_tables.R")}, **(library or {})}
    return pipeline.graph(files, ["run_all.sh"], ["lib"], params, (), root)


@pytest.mark.parametrize("f, text", [
    ("a.py", 'write_plain_table(towns_table(stops, param), param_path("towns_file"), style)\n'),
    ("a.py", 'from lib import plain_tables\nplain_tables.write_plain_table(\n    towns,\n    '
             'param_path("towns_file"),\n    style,\n)\n'),
    ("a.py", 'load("lib/plain_tables.py").write_plain_table(towns, param_path("towns_file"), style)\n'),
    ("a.py", 'path = param_path("towns_file")\nout = write_plain_table(towns, path=path, style=style)\n'),
    ("a.py", 'write_plain_table(towns, "paper/tables/towns.tex", style)\n'),
    ("a.R", 'write_plain_table(towns_table(stops, param), param_path("towns_file"), style)\n'),
    ("a.R", 'out <- townslib::write_plain_table(towns, param_path("towns_file"), style)\n'),
    ("a.R", 'towns_table(stops, param) |>\n  write_plain_table(param_path("towns_file"), style)\n'),
    ("a.R", 'path <- param_path("towns_file")\nif (redo) write_plain_table(towns, path, style)\n')])
def test_write_plain_table_writes_the_table_its_numbers_and_the_commands_file(f, text):
    u = tables_of(text, f).uses[f]
    assert set(u.writes) == {"paper/tables/towns.tex", COMMANDS, "analysis/table_numbers/towns.csv"}
    assert set(u.tables) == {"paper/tables/towns.tex"} and u.numbers == {"analysis/table_numbers/towns.csv"}
    assert set(u.writes) <= set(u.loose) and all(len(at) == 1 for at in [*u.writes.values(), *u.loose.values()])


@pytest.mark.parametrize("folder, numbers", [
    (None, None), ("", None), ("/elsewhere/numbers", None), (".", "towns.csv"),
    ("./out/numbers/", "out/numbers/towns.csv"), ("/proj/out/numbers", "out/numbers/towns.csv"),
    ("paper/tables", "paper/tables/towns.csv")])
def test_the_plain_numbers_go_in_the_settings_folder_when_the_project_has_one(folder, numbers):
    params = {k: v for k, v in TABLE_PARAMS.items() if k != "table_numbers_folder"}
    params |= {} if folder is None else {"table_numbers_folder": folder}
    text = 'write_plain_table(towns, param_path("towns_file"), style)\n'
    u = tables_of(text, params=params, root="/proj").uses["a.py"]
    assert set(u.writes) == {"paper/tables/towns.tex", COMMANDS, *([numbers] if numbers else [])}


@pytest.mark.parametrize("style, folders, written", [
    ('style = plain_table_style(param, param_path, numbers_folder="out/checks")', ["out/checks"], True),
    ("style <- plain_table_style(param, param_path, numbers_folder = 'out/checks/')", ["out/checks"], True),
    ('style = plain_table_style(param, param_path, numbers_folder="")', [], True),
    ('style = plain_table_style(param, param_path)  # numbers_folder="out/checks"', ["analysis/table_numbers"], True),
    ('style = plain_table_style(param, param_path, numbers_folder=folder)', ["analysis/table_numbers"], False),
    ('style = plain_table_style(param, param_path, numbers_folder=param_path("own"))', ["out/own"], True),
    ('style <- plain_table_style(param, param_path, numbers_folder = param("own"))', ["out/own"], True),
    ('one = plain_table_style(param, param_path)\ntwo = plain_table_style(param, param_path, numbers_folder="out")',
     ["analysis/table_numbers", "out"], False),
    ('one = plain_table_style(p, q, numbers_folder="a")\ntwo = plain_table_style(p, q, numbers_folder="b")',
     ["a", "b"], False)])
def test_the_plain_numbers_go_in_the_folder_a_script_names_itself(style, folders, written):
    """In one of the two when the script has two styles; then neither is a file the rerun deletes."""
    f = "a.R" if "<-" in style else "a.py"
    u = tables_of(f'{style}\nwrite_plain_table(towns, param_path("towns_file"), style)\n', f).uses[f]
    numbers = {f"{folder}/towns.csv" for folder in folders}
    assert u.numbers == numbers and numbers <= set(u.loose)
    assert set(u.writes) == {"paper/tables/towns.tex", COMMANDS, *(numbers if written else [])}
    assert u.sure == (numbers if written else set())


@pytest.mark.parametrize("f, text", [
    ("a.py", '"""write_plain_table(towns, param_path("towns_file"), style)"""\n# write_plain_table(x, "a.tex")\n'
             'from lib.plain_tables import plain_table, write_plain_table\nprint("write_plain_table() is next")\n'),
    ("a.py", "def write_plain_table(table, path, style):\n    return path\n"),
    ("a.R", '# write_plain_table(towns, "a.tex")\nmessage("write_plain_table(towns)")\nwrite_plain_table_style <- 1\n'),
    ("a.R", "write_plain_table <- function(table, path, style) path\n")])
def test_a_name_in_a_comment_a_string_an_import_or_a_definition_writes_no_table(f, text):
    g = tables_of(text, f)
    assert not g.uses[f].tables and not g.uses[f].writes and pipeline.table_callers(g, g.run) == []


def test_the_kits_own_files_read_and_write_nothing():
    g = tables_of("x = 1\n")
    kit = [u for f, u in g.uses.items() if f.startswith("lib/")]
    assert len(kit) == 4 and not any(u.reads or u.loose or u.tables for u in kit)


LABELS = {**TABLE_PARAMS, "labels_file": "analysis/labels.tex"}         # labels typed by hand, which a table reads
TOWNS_WRITTEN = {"paper/tables/towns.tex", COMMANDS, "analysis/table_numbers/towns.csv"}


@pytest.mark.parametrize("f, text", [
    ("a.py", 'write_plain_table(towns_table(d, param_path("labels_file")), param_path("towns_file"), style)\n'),
    ("a.py", 'write_plain_table(towns_table(open(param_path("labels_file")).read()), param_path("towns_file"), s)\n'),
    ("a.py", 'write_plain_table(towns_table(d, "analysis/labels.tex"), style=style, path=param_path("towns_file"))\n'),
    ("a.py", 'write_plain_table(table=towns_table("analysis/labels.tex"), path="paper/tables/towns.tex", style=s)\n'),
    ("a.R", 'write_plain_table(towns_table(d, param_path("labels_file")), param_path("towns_file"), style)\n'),
    ("a.R", 'write_plain_table(path = param_path("towns_file"), towns_table(param_path("labels_file")), style)\n'),
    ("a.R", 'write_plain_table(param_path("towns_file"), table = towns_table(param_path("labels_file")), style)\n'),
    ("a.R", 'towns_table(param_path("labels_file")) |> write_plain_table(param_path("towns_file"), style)\n'),
    ("a.R", 'towns_table(param_path("labels_file")) %>% townslib::write_plain_table(param_path("towns_file"), s)\n'),
    ("a.R", 'towns_table("analysis/labels.tex") %>% write_plain_table(., param_path("towns_file"), style)\n'),
    ("a.R", 'towns_table("analysis/labels.tex") |> write_plain_table(table = _, param_path("towns_file"), style)\n')])
def test_only_the_path_is_a_strict_write_of_write_plain_table(f, text):
    """The rerun deletes what is strictly written."""
    u = tables_of(text, f, params=LABELS).uses[f]
    assert set(u.tables) == {"paper/tables/towns.tex"} and set(u.writes) == TOWNS_WRITTEN
    assert "analysis/labels.tex" not in u.loose


def test_the_path_in_an_r_pipe_over_several_lines():
    text = ('towns_table(param_path("labels_file")) |>\n  # the total\n\n  add_total() |>\n'
            '  townslib::write_plain_table(param_path("towns_file"), style)\n')
    u = tables_of(text, "a.R", params=LABELS).uses["a.R"]
    assert u.tables == {"paper/tables/towns.tex": [5]} and set(u.writes) == TOWNS_WRITTEN
    text = ("refresh <- function(path) {\n  towns(readLines(path)) |>\n    write_plain_table(path, style)\n}\n"
            'refresh("paper/tables/towns.tex")\n')
    assert tables_of(text, "a.R").uses["a.R"].reads == {}


@pytest.mark.parametrize("f, text", [
    ("a.py", "write_plain_table(towns_table(param_path('labels_file')), *rest)\n"),
    ("a.py", "write_plain_table(*made(param_path('labels_file')), style)\n"),
    ("a.R", "towns_table(param_path('labels_file')) |> write_plain_table(folder, style)\n")])
def test_a_table_whose_path_isnt_among_the_arguments_makes_no_other_file(f, text):
    u = tables_of(text, f, params=LABELS).uses[f]
    assert set(u.tables) == {""} and not u.writes


def test_a_table_whose_path_the_text_doesnt_give():
    keys = '("towns_file", "fares_file")\n'
    for f, text in (("a.py", f"for key in {keys[:-1]}:\n    write_plain_table(t[key], param_path(key), s)\n"),
                    ("a.R", f"keys <- c{keys}Map(write_plain_table, t, lapply(keys, param_path), s)\n")):
        u = tables_of(text, f).uses[f]
        assert set(u.tables) == {""} and not u.writes
        assert u.numbers == {"analysis/table_numbers/towns.csv", "analysis/table_numbers/fares.csv"} and not u.sure
        assert {COMMANDS, *u.numbers} <= set(u.loose)
    u = tables_of('for name in names:\n    write_plain_table(t[name], folder / f"{name}.tex", s)\n').uses["a.py"]
    assert set(u.tables) == {""} and not u.loose and not u.numbers


def test_a_library_function_that_calls_write_plain_table_writes_for_the_files_that_call_it():
    library = {"lib/save.py": "from .plain_tables import write_plain_table\n\n\n"
                              "def save_table(table, path, style):\n"
                              "    return write_plain_table(table, path, style)\n\n\ndef save_all(tables, style):\n"
                              "    for path, table in tables.items():\n        save_table(table, path, style)\n\n\n"
                              "class Store:\n    def save(self, path):\n        save_table(self.t, path, self.s)\n",
               "lib/save.R": "save_table <- function(table, path, style) {\n"
                             "  write_plain_table(table, path, style)\n}\n"}
    for f, text in (("a.py", 'save_table(towns, param_path("towns_file"), style)\n'),
                    ("a.R", 'save_table(towns, param_path("towns_file"), style)\n')):
        g = tables_of(text, f, library=library)
        assert "analysis/table_numbers/towns.csv" in g.uses[f].writes
        assert pipeline.table_callers(g, g.run) == [(f, 1)]            # not the library's files
    assert pipeline.table_callers(tables_of("save_all(found, style)\n", library=library), ["a.py"]) == [("a.py", 1)]
    for text in ("def save_table(x):\n    return x\n\n\nsave_table(towns)\n", "x = 1\n"):
        g = tables_of(text, library=library)                           # the file's own function
        assert pipeline.table_callers(g, g.run) == []


SAVE_PY = {"lib/tables.py": "from .plain_tables import write_plain_table\n\n\ndef save(table, path, style):\n"
                            "    return write_plain_table(table, path, style)\n",
           "lib/figures.py": "def save(fig, path):\n    fig.savefig(path)\n",
           "lib/__init__.py": "from .tables import save\n"}


@pytest.mark.parametrize("text", [
    "from lib.tables import save\nsave({})\n", "from lib.tables import *\nsave({})\n",
    "from lib import save\nsave({})\n",
    "from lib.tables import save as save_tex\nsave_tex({})\n", "from lib.tables import (\n    save as save_tex,\n)\n"
    "save_tex({})\n", "from lib import tables\ntables.save({})\n", "from lib import tables as tb\ntb.save({})\n",
    "import lib.tables\nlib.tables.save({})\n", "import lib.tables as tb\ntb.save({})\n",
    "import tables\ntables.save({})\n",
    "import lib\nlib.save({})\n", "def draw():\n    from .lib import tables\n    tables.save({})\n"])
def test_a_python_library_function_is_called_by_the_names_the_files_imports_give_it(text):
    g = tables_of(text.format('towns, param_path("towns_file"), style'), library=SAVE_PY)
    assert pipeline.table_callers(g, g.run) == [("a.py", text.count("\n", 0, text.index("{}")) + 1)]
    assert "analysis/table_numbers/towns.csv" in g.uses["a.py"].writes


@pytest.mark.parametrize("f, library", [
    ("a.py", {"lib/tables.py": "from .plain_tables import write_plain_table\n\n\ndef save(make, labels, path, style):\n"
                               "    return write_plain_table(make(labels), path, style)\n"}),
    ("a.R", {"lib/tables.R": "save <- function(make, labels, path, style) {\n"
                             "  write_plain_table(make(labels), path, style)\n}\n"})])
def test_two_tex_files_given_to_a_library_function_are_both_only_possible_tables(f, library):
    """One is the table and the other may be typed by hand, so the rerun deletes neither."""
    call = 'save(make, "analysis/labels.tex", param_path("towns_file"), style)\n'
    text = ("from lib.tables import save\n" if f == "a.py" else "") + call
    u = tables_of(text, f, library=library).uses[f]
    assert set(u.tables) == {"analysis/labels.tex", "paper/tables/towns.tex"}
    assert not u.writes and not u.sure and "paper/tables/towns.tex" in u.loose
    u = tables_of(text + 'write_plain_table(towns, param_path("towns_file"), style)\n', f, library=library).uses[f]
    assert set(u.writes) == TOWNS_WRITTEN and u.sure == {"analysis/table_numbers/towns.csv"}


@pytest.mark.parametrize("text", [
    'fig.save("paper/figures/fig.pdf")\n', 'self.fig.save("fig.pdf")\n', 'import numpy as np\nnp.save("x.npy", x)\n',
    'from numpy import save\nsave("x.npy", x)\n', 'from lib import figures\nfigures.save(fig, "fig.pdf")\n',
    'from lib.figures import save\nsave(fig, "fig.pdf")\n', 'from lib import tables\nfig.save("fig.pdf")\n'])
def test_a_python_function_of_the_same_name_from_elsewhere_writes_no_table(text):
    g = tables_of(text, library=SAVE_PY)
    assert pipeline.table_callers(g, g.run) == [] and not g.uses["a.py"].tables


def test_a_library_function_counts_through_the_imports_of_the_library_file_that_calls_it():
    more = {"lib/draw.py": "from . import tables\n\n\ndef draw(style):\n    tables.save(1, 'a.tex', style)\n",
            "lib/plot.py": "import numpy as np\n\n\ndef plot(x):\n    np.save('x.npy', x)\n"}
    for name, at in (("draw", [("a.py", 2)]), ("plot", [])):
        g = tables_of(f"from lib.{name} import {name}\n{name}(1)\n", library={**SAVE_PY, **more})
        assert pipeline.table_callers(g, g.run) == at


def test_write_plain_table_imported_under_another_name():
    call = 'wpt(towns, param_path("towns_file"), style)\n'
    u = tables_of("from lib.plain_tables import write_plain_table as wpt\n" + call).uses["a.py"]
    assert u.tables == {"paper/tables/towns.tex": [2]}
    assert not tables_of("from lib.plain_tables import plain_table as wpt\n" + call).uses["a.py"].tables
    library = {"lib/save.py": "from .plain_tables import write_plain_table as wpt\n\n\n"
                              "def save_table(table, path, style):\n    wpt(table, path, style)\n"}
    g = tables_of("from lib.save import save_table\nsave_table(1)\n", library=library)
    assert pipeline.table_callers(g, g.run) == [("a.py", 2)]
    text = ("from lib.plain_tables import write_plain_table as wpt\n\n\n"
            "def refresh(path):\n    old = open(path).read()\n"
            '    wpt(towns(old), path, style)\n\n\nrefresh("paper/tables/towns.tex")\n')
    assert tables_of(text).uses["a.py"].reads == {}


@pytest.mark.parametrize("definition", [
    "save_table <- \\(table, path, style) write_plain_table(table, path, style)\n",
    "save_table = \\(table, path, style) {\n  write_plain_table(table, path, style)\n}\n",
    "save_table <-\n  function(table, path, style) write_plain_table(table, path, style)\n",
    "save_table <-   # one table\n\n  # and its numbers\n  \\(table, path, style) {\n"
    "    write_plain_table(table, path, style)\n  }\n"])
def test_an_r_library_function_written_with_a_backslash_or_on_the_line_after_its_name(definition):
    call = 'save_table(towns, param_path("towns_file"), style)\n'
    g = tables_of(call, "a.R", library={"lib/save.R": "gap <- 1\n" + definition})
    assert pipeline.table_callers(g, g.run) == [("a.R", 1)]
    g = tables_of(definition.replace("write_plain_table(", "added(") + call, "a.R", library={"lib/save.R": definition})
    assert pipeline.table_callers(g, g.run) == []                      # the file's own function of that name
    inner = "make <- function() {\n" + definition + "}\n"
    assert pipeline.table_callers(tables_of(call, "a.R", library={"lib/save.R": inner}), ["a.R"]) == []


def test_an_r_helper_written_with_a_backslash_or_on_the_line_after_its_name_reads_its_parameter():
    for start in ("get_frame <- \\(path)", "get_frame <-\n  function(path)"):
        text = start + ' {\n  read.csv(path)\n}\nd <- get_frame("x.csv")\n'
        reads, _, loose = helper_uses(text, f="a.R")
        assert reads == {"x.csv": [text.count("\n")]} and not loose


WRAPPERS = {"lib/save.py": "from .plain_tables import write_plain_table\n\n\n"
                           "def save_table(make, path, labels, style):\n"
                           "    write_plain_table(make(open(labels).read()), path, style)\n\n\n"
                           "def save_made(table, path, style):\n    write_plain_table(table, path, style)\n",
            "lib/save.R": "save_table <- function(make, path, labels, style) {\n"
                          "  write_plain_table(make(readLines(labels)), path, style)\n}\n"
                          "save_made <- function(table, path, style) {\n  write_plain_table(table, path, style)\n}\n"}


@pytest.mark.parametrize("f, text", [
    ("a.py", 'save_table(make, param_path("towns_file"), param_path("labels_file"), style)\n'),
    ("a.py", 'save_table(make, labels=param_path("labels_file"), path=param_path("towns_file"), style=style)\n'),
    ("a.py", 'save_made(towns_table(param_path("labels_file")), param_path("towns_file"), style)\n'),
    ("a.py", 'towns = towns_table(param_path("labels_file"))\nsave_made(towns, param_path("towns_file"), style)\n'),
    ("a.py", 'save_made(towns, str(Path(param_path("towns_file"))), style)\n'),
    ("a.py", 'path = Path("paper/tables/towns.tex")\nsave_made(towns, path, style)\n'),
    ("a.R", 'save_table(make, param_path("towns_file"), param_path("labels_file"), style)\n'),
    ("a.R", 'save_made(towns_table(param_path("labels_file")), param_path("towns_file"), style)\n'),
    ("a.R", 'towns <- towns_table(param_path("labels_file"))\nsave_made(towns, param_path("towns_file"), style)\n'),
    ("a.R", 'save_made(towns, normalizePath(file.path("paper/tables/towns.tex")), style)\n')])
def test_a_library_function_writes_no_file_that_its_call_reads_or_gives_to_another_function(f, text):
    u = tables_of(text, f, params=LABELS, library=WRAPPERS).uses[f]
    assert set(u.tables) == {"paper/tables/towns.tex"} and set(u.writes) == TOWNS_WRITTEN
    assert "analysis/labels.tex" not in u.loose


def test_a_library_functions_path_that_another_function_gives():
    """It may be any table the call names, so none is strictly written."""
    u = tables_of('save_made(towns, checked(param_path("towns_file")), style)\n', library=WRAPPERS).uses["a.py"]
    assert set(u.tables) == {""} and not u.writes and TOWNS_WRITTEN <= set(u.loose)


def test_a_helper_that_writes_its_parameter_with_write_plain_table_doesnt_read_it():
    text = ("def refresh(path):\n    old = open(path).read()\n    write_plain_table(towns(old), {}, style)\n\n\n"
            'refresh("paper/tables/towns.tex")\n')
    for path in ("path", "path=path"):
        assert tables_of(text.format(path)).uses["a.py"].reads == {}
    assert tables_of(text.format('"x.tex"')).uses["a.py"].reads == {"paper/tables/towns.tex": [6]}


def test_the_commands_file_is_known_by_its_name_and_first_line(tmp_path):
    for name in ("plain_tables.py", "plain_tables.R"):              # the first line, from each file's own code
        text = re.search(r'"(% write_plain_table\(\) [^"\\]+)', (KIT_TABLES / name).read_text()).group(1) + "\n"
        write(tmp_path / "tables" / "table_commands.tex", text)
        write(tmp_path / "tables" / "other.tex", text)
        assert pipeline.is_commands_file(tmp_path / "tables" / "table_commands.tex")
        assert not pipeline.is_commands_file(tmp_path / "tables" / "other.tex")
    write(tmp_path / "tables" / "table_commands.tex", "% Our own commands\n" + text)
    assert not pipeline.is_commands_file(tmp_path / "tables" / "table_commands.tex")
    assert not pipeline.is_commands_file(tmp_path / "gone" / "table_commands.tex")


@pytest.mark.parametrize("name", ["plain_tables.py", "plain_tables.R"])
def test_the_kits_plain_tables_file_reads_and_writes_no_file_of_its_own(name):
    text = (PLUGIN_ROOT / "templates" / "tables" / name).read_text()
    own = {"plain_tables.py": 'raise ValueError("table_commands.tex")\n',
           "plain_tables.R": 'writeLines(lines, "table_commands.tex")\n'}[name]
    u = pipeline.uses(f"lib/{name}", text + own, {})
    assert not u.reads and not u.writes and not u.loose
    assert pipeline.uses(f"lib/{name}", own, {}).loose             # a project's own file of that name is project code
