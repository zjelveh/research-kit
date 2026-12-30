"""The release audit (release spec §2): every reason a project can't be released yet, one line each. Fixtures use
obviously fake credentials of the right shape; no test prints or asserts a credential's value."""
import json
import shutil
import subprocess
import sys

import pytest

import release
from build_fixture import CONFIG, init_repo, minimal_project, write
from kitlib import PLUGIN_ROOT
from numbers_emit import HEADER as NUMBERS_HEADER

SCRIPTS = PLUGIN_ROOT / "scripts"
PY_CONFIG = CONFIG.replace("languages: [r]", "languages: [python]")
PARAMS = ("# The pipeline's parameters (research-kit).\n\n"
          "# The summary every number comes from\nsummary: 'analysis/s.csv'\n"
          "# The main table\ntable_main: 'paper/tables/main.tex'\n"
          "# The paper's numbers.tex, which the make_numbers scripts write (research-kit)\n"
          "numbers_tex: 'paper/generated/numbers.tex'\n")
RUN_ALL = ('"""The run-all."""\nimport subprocess\nimport sys\n\n'
           'for step in ["analysis/make_table.py", "analysis/make_fig.py", "analysis/numbers/make_numbers.py"]:\n'
           '    subprocess.run([sys.executable, step], check=True)\n')
MAKE_TABLE = ('from pathlib import Path\n\nfrom params import param_path\n\n'
              'rows = open(param_path("summary")).read()\n'
              'Path(param_path("table_main")).write_text(rows)\n')
MAKE_FIG = 'import matplotlib\n\nplt.savefig("paper/figures/fig.pdf")\n'
MAIN = ("\\documentclass{article}\n\\begin{document}\n\\input{generated/numbers}\n\\input{tables/main}\n"
        "\\includegraphics{figures/fig}\n\\end{document}\n")
TABLE = "\\begin{tabular}{l}\nx \\\\\n\\end{tabular}\n"     # a table, as the writer's would be
FAKE_KEY = "ABCDEFGHIJKLMNOPQRSTUVWX0123456789fake"          # fake, of a credential's shape
HOME = "/" + "home/someone"          # built from parts: this file is scanned by the leak check
UV_LOCK = ('version = 1\n\n[[package]]\nname = "demo-analysis"\nversion = "0.1.0"\nsource = { virtual = "." }\n\n'
           '[[package]]\nname = "matplotlib"\nversion = "3.9.0"\n')


def project(tmp_path, code=None, paper=None, config=PY_CONFIG, params=PARAMS, ignore="", commit=True):
    """A small Python project the audit finds ready, with these files added or replaced (None: removed)."""
    p = minimal_project(tmp_path, config)
    files = {"analysis/params.yml": params, "analysis/run_all.py": RUN_ALL, "analysis/make_table.py": MAKE_TABLE,
             "analysis/make_fig.py": MAKE_FIG, "analysis/s.csv": "x\n1\n",
             "analysis/params.py": (PLUGIN_ROOT / "templates" / "params" / "params.py").read_text(),
             "analysis/numbers/numbers_emit.py": (SCRIPTS / "numbers_emit.py").read_text(),
             "analysis/numbers/make_numbers.py":
                 (PLUGIN_ROOT / "templates" / "lang" / "python" / "analysis" / "numbers" / "make_numbers.py").read_text(),
             "uv.lock": UV_LOCK, ".gitignore": "paper/\n" + ignore}
    for rel, text in {**files, **(code or {})}.items():
        if text is not None:
            write(p / rel, text)
    pfiles = {"main.tex": MAIN, "generated/numbers.tex": NUMBERS_HEADER + "\n", "tables/main.tex": TABLE,
              "figures/fig.pdf": "%PDF\n", ".lint_baseline": "0\n"}
    for rel, text in {**pfiles, **(paper or {})}.items():
        if text is not None:
            write(p / "paper" / rel, text)
    if commit:
        init_repo(p)
        init_repo(p / "paper")
    return p


def audit(p):
    a = release.audit(p)
    return a, release.render(a)


def lines(a, heading):
    return a.lines.get(heading, [])


def test_a_small_project_is_ready(tmp_path):
    a, text = audit(project(tmp_path))
    assert text.startswith("release: ready"), text
    assert sorted(a.results) == ["paper/figures/fig.pdf", "paper/generated/numbers.tex", "paper/tables/main.tex"]
    assert release.main(["audit", "--project", str(tmp_path / "proj")]) == 0


# --- 1. the tree ----------------------------------------------------------------------------------------------------
def test_uncommitted_changes_count_only_in_files_the_package_holds(tmp_path):
    p = project(tmp_path)
    write(p / "state" / "CURRENT_STATE.md", "# Current state\nedited\n")       # left out of the package
    assert not lines(audit(p)[0], release.TREE)
    write(p / "analysis" / "s.csv", "x\n2\n")
    assert any("uncommitted changes to 1 file" in line and "analysis/s.csv" in line
               for line in lines(audit(p)[0], release.TREE))


def test_an_untracked_pipeline_file_and_an_uncommitted_result(tmp_path):
    p = project(tmp_path, paper={"main.tex": MAIN.replace("\\end{document}", "\\input{tables/new}\n\\end{document}")})
    write(p / "analysis" / "make_new.py", 'open("paper/tables/new.tex", "w").write("x")\n')
    write(p / "analysis" / "run_all.py", RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", '
                                                        '"analysis/make_new.py", '))
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "run it"], check=True)
    write(p / "paper" / "tables" / "new.tex", TABLE)
    tree = lines(audit(p)[0], release.TREE)
    assert any("the pipeline runs that HEAD doesn't have: analysis/make_new.py" in line for line in tree)
    assert any("not committed in the paper clone: paper/tables/new.tex" in line for line in tree)


# --- 2. the run-all -------------------------------------------------------------------------------------------------
def test_no_run_all_and_a_rule_broken(tmp_path):
    p = project(tmp_path, code={"analysis/run_all.py": None})
    assert lines(audit(p)[0], release.RUN_ALL)[0].startswith("no run-all script")
    p = project(tmp_path / "b", code={"analysis/run_all.py": RUN_ALL.replace(', "analysis/numbers/make_numbers.py"',
                                                                             "")})
    assert lines(audit(p)[0], release.RUN_ALL) == ["no run-all runs analysis/numbers/make_numbers.py"]


# --- 3. the results -------------------------------------------------------------------------------------------------
def test_results_outside_the_kit_folders_and_through_a_writer_header_or_parameter(tmp_path):
    main = ("\\graphicspath{{Figures/}}\n\\input{generated/numbers}\n\\input{Tables/wrap}\n\\input{tables/main}\n"
            "\\includegraphics[width=3in]{deep}\n\\includegraphics{figures/fig}\n")
    paper = {"main.tex": main, "Tables/wrap.tex": "\\begin{table}\\input{Tables/body}\\end{table}\n",
             "Tables/body.tex": "% Generated by make_body.py; edit the code that writes it, not this file.\n",
             "Figures/deep.png": "png\n"}
    code = {"analysis/make_body.py": "write_tex(t, out)\n", "analysis/make_deep.py": 'save("figs/deep.png")\n',
            "analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ',
                                                   '"analysis/make_fig.py", "analysis/make_body.py", '
                                                   '"analysis/make_deep.py", ')}
    a, text = audit(project(tmp_path, code=code, paper=paper))
    assert text.startswith("release: ready"), text
    assert "paper/Tables/body.tex" in a.results and "paper/Figures/deep.png" in a.results
    assert "paper/Tables/wrap.tex" not in a.results                    # a float around a body: manuscript


def test_a_leaf_table_or_figure_no_pipeline_file_writes_is_a_line_unless_cleared(tmp_path):
    main = MAIN.replace("\\end{document}", "\\input{tables/old}\n\\includegraphics{figures/old}\n"
                        "\\input{tables/again} % release-ok: kept from the 2024 run\n\\end{document}")
    paper = {"main.tex": main, "tables/old.tex": "\\begin{tabular}x\\end{tabular}\n", "figures/old.pdf": "%PDF\n",
             "tables/again.tex": TABLE, "sections/_archive/v1.tex": "\\includegraphics{figures/gone}\n"}
    code = {"analysis/run_all.py": RUN_ALL + '# names "analysis/old.py" only as a script\n'}
    deep = PY_CONFIG.replace('"sections/*.tex"', '"sections/**/*.tex"')
    p = project(tmp_path, code=code, paper=paper, config=deep)
    assert (p / "paper" / "sections" / "_archive" / "v1.tex").is_file()
    res = lines(audit(p)[0], release.RESULTS)
    assert len(res) == 2 and all("no pipeline file writes it" in line for line in res)
    assert any(line.startswith("paper/tables/old.tex (included at paper/main.tex:6)") for line in res)
    assert not any("again" in line or "gone" in line for line in res)
    write(p / ".claude" / "research.yml", deep + "release_ok:\n  paper/tables/old.tex: the 2024 table\n"
          "  paper/figures/old.pdf: drawn by hand\n")
    a, _ = audit(p)
    assert not lines(a, release.RESULTS) and set(a.kept) == {"paper/tables/old.tex", "paper/figures/old.pdf",
                                                              "paper/tables/again.tex"}


def test_a_figure_named_only_by_a_scripts_name_has_no_writer(tmp_path):
    main = MAIN.replace("\\end{document}", "\\includegraphics{figures/first_stage}\n\\end{document}")
    code = {"analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", '
                                                   '"figures/first_stage.py", '),
            "figures/first_stage.py": "pass\n"}
    res = lines(audit(project(tmp_path, code=code, paper={"main.tex": main, "figures/first_stage.pdf": "x"}))[0],
                release.RESULTS)
    assert len(res) == 1 and res[0].startswith("paper/figures/first_stage.pdf")


def test_a_header_naming_a_script_the_pipeline_doesnt_run(tmp_path):
    paper = {"tables/main.tex": "% Generated by gone.py; edit the code that writes it, not this file.\n"}
    res = lines(audit(project(tmp_path, paper=paper))[0], release.RESULTS)
    assert len(res) == 1 and "its header names gone.py, which the pipeline doesn't run" in res[0]


def test_an_include_it_cant_follow_and_an_old_numbers_file(tmp_path):
    main = MAIN.replace("\\end{document}", "\\newcommand{\\fig}[1]{\\includegraphics{figures/#1}}\n\\end{document}")
    paper = {"main.tex": main, "generated/numbers.tex": "% Generated by numbers_build.py\n"}
    res = lines(audit(project(tmp_path, paper=paper))[0], release.RESULTS)
    assert any("figures/#1" in line and "an include the kit can't follow" in line for line in res)
    assert any("written before kit 0.9" in line and "scaffold.py add-numbers" in line for line in res)


def test_without_its_emitter_the_numbers_line_is_one_line(tmp_path):
    p = project(tmp_path, code={"analysis/numbers/numbers_emit.py": None},
                paper={"generated/numbers.tex": "% old\n"})
    a, _ = audit(p)
    assert not any("can't run on its own" in line for line in lines(a, release.RUN_ALL))
    assert any("written before kit 0.9" in line for line in lines(a, release.RESULTS))


# --- 4. the data ----------------------------------------------------------------------------------------------------
def test_data_the_package_wont_hold(tmp_path):
    params = PARAMS + "# Raw cases, made upstream\nraw_cases: 'data/raw.csv'\n# The zip member\nmember: 'x/12/a.csv'\n"
    code = {"analysis/make_table.py": MAKE_TABLE + 'raw = open(param_path("raw_cases")).read()\n'
                                                   'm = param("member")\nb = open("data/typed.csv").read()\n',
            "data/raw.csv": "x\n", "data/typed.csv": "x\n"}
    p = project(tmp_path, code=code, params=params, ignore="data/\n")
    found = lines(audit(p)[0], release.DATA)
    assert any(line.startswith("data/raw.csv: read by analysis/make_table.py") and "inputs.py add raw_cases" in line
               for line in found)
    assert any(line.startswith("data/typed.csv") and "move its path into analysis/params.yml" in line
               for line in found)
    assert not any("member" in line or "12/a.csv" in line for line in found)          # a zip member isn't a file
    assert not any("tables/main.tex" in line for line in found)                      # a table written through one


def test_a_declared_input_and_a_written_template_are_held(tmp_path):
    params = PARAMS + "# Raw cases, made upstream\nraw_cases: 'data/raw.csv'\n"
    code = {"analysis/make_table.py": MAKE_TABLE + 'raw = open(param_path("raw_cases")).read()\n'
                                                   'part = f"out/p_{i}.rds"\nsave(x, part)\nprior = read_rds(part)\n',
            "data/raw.csv": "x\n",
            "analysis/inputs.yml": ("- param: raw_cases\n  made_by: 'upstream'\n  why: 'cases'\n  access: 'public'\n"
                                    f"  sha256: {'0' * 64}\n  bytes: 2\n  accepted: '2026-11-30'\n")}
    p = project(tmp_path, code=code, params=params, ignore="data/\n")
    assert not lines(audit(p)[0], release.DATA)


def test_absolute_paths_in_code_and_parameters(tmp_path):
    params = PARAMS + "# Elsewhere\nother: '/srv/other/x.csv'\n"
    code = {"analysis/make_table.py": MAKE_TABLE + 'a = "/opt/elsewhere/data/x.csv"\nb = "/srv/y/z.csv"\n'
                                                   'n = x / "/" + 1\nf = "~"\nd = "/dev/null"  # comment "/a/b/"\n'
                                                   'ok = "/srv/q/r.csv"  # release-ok: the cluster path, documented\n',
            "analysis/run.sh": 'cd "$(dirname "$0")/../.."\n'}
    found = lines(audit(project(tmp_path, code=code, params=params))[0], release.DATA)
    assert any(line.startswith("analysis/make_table.py:7: /opt/elsewhere/data/x.csv is on this machine only "
                               "(and 1 more in this file)") for line in found), found
    assert any(line.startswith("analysis/params.yml:10: other = /srv/other/x.csv") for line in found)
    assert len(found) == 2


# --- 5. the package's contents --------------------------------------------------------------------------------------
def test_a_pipeline_file_the_package_would_leave_out(tmp_path):
    code = {"analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", '
                                                   '"analysis/scratch/try.py", "analysis/keep_me.py", '),
            "analysis/scratch/try.py": "pass\n", "analysis/keep_me.py": "pass\n"}
    p = project(tmp_path, code=code,
                config=PY_CONFIG + "release_exclude:\n  - analysis/keep_me.py\n  - 'REQUESTS*.md'\n")
    found = lines(audit(p)[0], release.CONTENTS)
    assert any(line.startswith("analysis/scratch/try.py: run by the pipeline") and "an explore folder" in line
               for line in found)
    assert any(line.startswith("analysis/keep_me.py") and "release_exclude:" in line for line in found)


def test_release_ok_clears_a_contents_line_by_path_or_name_and_release_ok_lines_clear_readers(tmp_path):
    steps = '"analysis/scratch/a.py", "scratch/b.py", "analysis/scratch/c.py", '
    reads = ('x = open("scratch/a.csv").read()\ny = open("scratch/b.csv").read()\n'
             'z = open("scratch/c.csv").read()  # release-ok: the 2024 sample\n')
    code = {"analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", ' + steps),
            "analysis/make_table.py": MAKE_TABLE + reads,
            "analysis/make_fig.py": MAKE_FIG + 'w = open("scratch/c.csv").read()\n',
            **{f"analysis/scratch/{x}.py": "pass\n" for x in "abc"},
            **{f"analysis/scratch/{x}.csv": "x\n" for x in "abc"}}
    ok = ("release_ok:\n  analysis/scratch/a.py: run once\n  scratch/b.py: run once\n"
          "  analysis/scratch/a.csv: the 2024 sample\n  scratch/b.csv: the 2024 sample\n")
    found = lines(audit(project(tmp_path, code=code, config=PY_CONFIG + ok))[0], release.CONTENTS)
    assert found == [
        "analysis/scratch/c.py: run by the pipeline, but the package leaves it out (scratch/, an explore folder): "
        "move it out of there, or change release_exclude:",
        "analysis/scratch/c.csv: read by analysis/make_fig.py:4, but the package leaves it out (scratch/, an explore "
        "folder): move it, or change release_exclude:"]


def test_release_ok_clears_a_read_by_the_name_the_code_writes(tmp_path):
    code = {"analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", '
                                                   '"analysis/sub/r.py", '),
            "analysis/sub/r.py": 'x = open("../scratch/d.csv").read()\n', "analysis/scratch/d.csv": "x\n"}
    found = lines(audit(project(tmp_path / "a", code=code))[0], release.CONTENTS)
    assert found == ["analysis/scratch/d.csv: read by analysis/sub/r.py:1, but the package leaves it out (scratch/, "
                     "an explore folder): move it, or change release_exclude:"]
    p = project(tmp_path / "b", code=code, config=PY_CONFIG + "release_ok:\n  ../scratch/d.csv: the 2024 sample\n")
    assert lines(audit(p)[0], release.CONTENTS) == []      # not a path that ends the file's: the name itself


# --- 6. the environment ---------------------------------------------------------------------------------------------
def test_python_imports_with_nothing_locked(tmp_path):
    p = project(tmp_path, code={"uv.lock": UV_LOCK.split("\n\n[[package]]\nname = \"matplotlib\"")[0] + "\n"})
    env = lines(audit(p)[0], release.ENV)
    assert len(env) == 1 and "matplotlib" in env[0] and "locks no package other than the project's own" in env[0]


def test_python_imports_with_as_semicolons_and_continuations_are_all_seen(tmp_path):
    code = {"uv.lock": UV_LOCK.split("\n\n[[package]]\nname = \"matplotlib\"")[0] + "\n",
            "analysis/make_fig.py": ("import numpy as np, pandas as pd\nimport os; import scipy.stats as st\n"
                                     "import json, \\\n    polars\nfrom . import helpers\nfrom .x import y\n"
                                     'plt.savefig("paper/figures/fig.pdf")\n')}
    [env] = lines(audit(project(tmp_path, code=code))[0], release.ENV)
    assert "(numpy, pandas, polars, scipy; first at analysis/make_fig.py:1)" in env


def test_r_packages_outside_renv_lock_and_unfetchable_sources(tmp_path):
    config = CONFIG.replace("packages: {}", 'packages: {r: "demo"}')
    lock = {"R": {"Version": "4.4.1"}, "Packages": {
        "data.table": {"Package": "data.table", "Source": "Repository"},
        "demo": {"Package": "demo", "Source": "Local"},
        "oddpkg": {"Package": "oddpkg", "Source": "Local"},
        "HonestDiD": {"Package": "HonestDiD", "Source": "GitHub", "RemoteType": "github"}}}
    run_all = ('source("analysis/params.R")\nlibrary(data.table)\nlibrary(demo)\nlibrary(stats)\n'
               'x <- fixest::feols(y ~ x)\nmsg <- "not::a call"\n'
               'system2("Rscript", "analysis/numbers/make_numbers.R")\n'
               'for (p in c("stats")) library(p, character.only = TRUE)\n')
    code = {"analysis/run_all.py": None, "analysis/params.py": None, "analysis/numbers/numbers_emit.py": None,
            "analysis/numbers/make_numbers.py": None, "uv.lock": None, "analysis/run_all.R": run_all,
            "analysis/params.R": (PLUGIN_ROOT / "templates" / "params" / "params.R").read_text(),
            "analysis/numbers/numbers_emit.R": (SCRIPTS / "numbers_emit.R").read_text(),
            "analysis/numbers/make_numbers.R": 'source("analysis/numbers/numbers_emit.R")\nemit_numbers(list())\n',
            "renv.lock": json.dumps(lock), "pkg/r/R/demo.R": "f <- function() 1\n",
            "pkg/r/DESCRIPTION": "Package: demo\n"}
    a, _ = audit(project(tmp_path, code=code, config=config))
    env = lines(a, release.ENV)
    assert any(line.startswith("analysis/run_all.R:5: R package fixest isn't in renv.lock") for line in env)
    assert any(line.startswith("renv.lock: oddpkg comes from Local") for line in env)
    assert len(env) == 2                                    # demo is the project's own; stats is base R
    assert any("from GitHub or r-universe (HonestDiD)" in n for n in a.notes)


# --- 7. the parameter reader ----------------------------------------------------------------------------------------
def test_an_older_reader_is_named(tmp_path):
    old = (PLUGIN_ROOT / "templates" / "params" / "params.py").read_text() + "OLDER = 1\n"
    found = lines(audit(project(tmp_path, code={"analysis/params.py": old}))[0], release.READER)
    assert found and found[0].startswith("analysis/params.py is an older kit copy") and "add-params" in found[0]


SHIPPED = PLUGIN_ROOT.parent.parent / "tests" / "fixtures" / "shipped_readers"     # the readers kit 0.21 copied


def test_a_reader_the_kit_shipped_before_its_copies_took_the_projects_layout_is_current(tmp_path):
    code = {"analysis/params.py": (SHIPPED / "params.py").read_text(), "analysis/params.R": (SHIPPED / "params.R")
            .read_text().replace("\n", "\r\n")}
    assert lines(audit(project(tmp_path / "a", code=code))[0], release.READER) == []
    code = {"analysis/params.py": (SHIPPED / "params.py").read_text() + "OLDER = 1\n"}
    found = lines(audit(project(tmp_path / "b", code=code))[0], release.READER)
    assert found and found[0].startswith("analysis/params.py is an older kit copy")


def test_a_reader_laid_out_by_the_projects_own_settings_is_current(tmp_path):
    import code_format
    if code_format.problem("python") or code_format.problem("r"):
        pytest.skip("the kit's environment lacks a formatter")
    p = project(tmp_path, code={".air.toml": "[format]\nindent-width = 4\n", "ruff.toml": "indent-width = 2\n"},
                commit=False)
    for rel in ("analysis/params.py", "analysis/params.R"):
        kit = (PLUGIN_ROOT / "templates" / "params" / rel.split("/")[1]).read_text()
        write(p / rel, code_format.as_copied(p, rel, kit))
        assert (p / rel).read_text() != kit
    init_repo(p)
    init_repo(p / "paper")
    assert lines(audit(p)[0], release.READER) == []


def test_a_reader_that_differs_only_in_its_comments_is_current(tmp_path):
    kit = {rel: (PLUGIN_ROOT / "templates" / "params" / rel).read_text() for rel in ("params.py", "params.R")}
    code = {f"analysis/{f}": t.replace("written by research-kit.", "written by research-kit (spec).")
            for f, t in kit.items()}
    assert "(spec)" in code["analysis/params.py"] and "(spec)" in code["analysis/params.R"]
    assert lines(audit(project(tmp_path, code=code))[0], release.READER) == []


def test_a_missing_formatter_is_named_instead_of_an_older_reader(tmp_path, monkeypatch):
    import code_format
    p = project(tmp_path, code={"ruff.toml": "indent-width = 2\n", "analysis/params.py":
                                (PLUGIN_ROOT / "templates" / "params" / "params.py").read_text().replace("    ", "  ")})
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none")
    found = lines(audit(p)[0], release.READER)
    assert len(found) == 1 and "older kit copy" not in found[0]
    assert found[0].startswith("analysis/params.py: not compared with the kit's copy") and "run kit setup" in found[0]


# --- 8. leaks -------------------------------------------------------------------------------------------------------
def test_credentials_are_named_by_place_never_by_value_and_cant_be_cleared(tmp_path, capsys):
    notebook = json.dumps({"cells": [{"source": ["import bls\n", f'bls.set_api_key("{FAKE_KEY}")\n']}]}, indent=1)
    code = {"analysis/fetch.ipynb": notebook, "analysis/conf.py": f'TOKEN = "{FAKE_KEY}"  # release-ok: no\n',
            "analysis/deploy.txt": "-----BEGIN RSA PRIVATE KEY-----\nabc\n", "analysis/key.pem": "x\n"}
    p = project(tmp_path, code=code)
    a, text = audit(p)
    found = lines(a, release.LEAKS)
    assert len(found) == 3 and all("a credential" in line for line in found)
    assert sorted(f for f, _ in a.credentials) == ["analysis/conf.py", "analysis/deploy.txt", "analysis/fetch.ipynb"]
    assert "analysis/key.pem" not in text                    # a credential file by name: left out, not scanned
    assert any(line.startswith("analysis/fetch.ipynb:") for line in found)
    assert FAKE_KEY not in text
    assert release.main(["audit", "--project", str(p)]) == 1
    assert FAKE_KEY not in capsys.readouterr().out


def test_home_paths_and_emails_grouped_by_file_and_clearable(tmp_path):
    code = {"notes_kept.md": f"see {HOME}/data/x.csv\nand {HOME}/data/y.csv\n",
            "analysis/contact.txt": "write to jane.doe@example.org\nremote git@github.com:x/y.git\n",
            "pkg/r/DESCRIPTION": "Authors@R: person(email = \"jane.doe@example.org\")\n",
            "analysis/ok.txt": f"{HOME}/z  # release-ok: an example in the docs\n"}
    found = lines(audit(project(tmp_path, code=code))[0], release.LEAKS)
    assert "notes_kept.md:1: a home folder path (and 1 more lines)" in " ".join(found)
    assert any(line.startswith("analysis/contact.txt:1: an email address:") for line in found)
    assert len(found) == 2
    p = project(tmp_path / "b", code=code, config=PY_CONFIG + "release_exclude:\n  - notes_kept.md\n"
                "release_ok:\n  analysis/contact.txt: a public contact address\n")
    assert len(lines(audit(p)[0], release.LEAKS)) == 1           # release_ok: clears no leak line (review S4)
    code["analysis/contact.txt"] = "write to jane.doe@example.org  # release-ok: a public contact address\n"
    p = project(tmp_path / "c", code=code, config=PY_CONFIG + "release_exclude:\n  - notes_kept.md\n")
    assert not lines(audit(p)[0], release.LEAKS)


def test_working_material_isnt_scanned_or_packaged(tmp_path):
    code = {"docs/referee/report.md": f"{HOME}/x\n", "CLAUDE.md": f"{HOME}/y\n",
            "analysis/old.bak": f"{HOME}/z\n", "sub/notes/n.md": f"{HOME}/w\n",
            "apps/x/AGENTS.md": f"{HOME}/v\n", "apps/x/env_vars.env": f'TOKEN="{FAKE_KEY}"\n'}
    assert not lines(audit(project(tmp_path, code=code))[0], release.LEAKS)


# --- notes, the CLI, config -----------------------------------------------------------------------------------------
def test_notes_git_calls_unused_files_and_tracked_outputs(tmp_path):
    code = {"analysis/make_table.py": MAKE_TABLE + 'sha = subprocess.run(["git", "rev-parse", "HEAD"])\n'
                                                   'print("then git status")\n',
            "REQUESTS.md": "x\n", "apps/a/b/c.txt": "x\n", "analysis/made.csv": "x\n",
            "analysis/make_fig.py": MAKE_FIG + 'df.to_csv("analysis/made.csv")\n'}
    a, _ = audit(project(tmp_path, code=code))
    notes = "\n".join(a.notes)
    assert "analysis/make_table.py:7 calls git" in notes and notes.count("calls git") == 1
    assert "REQUESTS.md" in notes and "apps/a/ (1 files)" in notes
    assert "1 tracked file the pipeline makes, which the rerun will delete first: analysis/made.csv" in notes


def test_paths_with_spaces_and_odd_characters(tmp_path):
    paper = {"main.tex": MAIN.replace("figures/fig", "figures/my fig & co's: v1"),
             "figures/my fig & co's: v1.pdf": "%PDF\n"}
    code = {"analysis/make_fig.py": "plt.savefig(\"paper/figures/my fig & co's: v1.pdf\")\n"}
    a, text = audit(project(tmp_path, code=code, paper=paper))
    assert "paper/figures/my fig & co's: v1.pdf" in a.results and text.startswith("release: ready"), text


def test_no_paper_and_a_bad_config(tmp_path, capsys):
    p = project(tmp_path, commit=False)
    shutil.rmtree(p / "paper")
    init_repo(p)
    assert lines(audit(p)[0], release.RESULTS)[0].startswith("no paper clone")
    write(p / ".claude" / "research.yml", PY_CONFIG + "release_ok: [a, b]\n")
    assert release.main(["audit", "--project", str(p)]) == 2
    assert "'release_ok' must map" in capsys.readouterr().err


def test_release_exclude_must_be_a_list(tmp_path):
    from kitlib import KitError, load_config
    p = minimal_project(tmp_path, PY_CONFIG + "release_exclude: notes.md\n")
    with pytest.raises(KitError, match="'release_exclude' must be a list"):
        load_config(p)


# --- after the code review ------------------------------------------------------------------------------------------
SLASH_KEY = "/FAKEfakeFAKEfake/FAKE1234"              # fake: a credential's shape that also starts like a path


def test_a_credential_that_looks_like_a_path_is_never_printed(tmp_path, capsys):
    params = PARAMS + f"# The service's token\napi_token: '{SLASH_KEY}9'\n"
    code = {"analysis/make_table.py": MAKE_TABLE + f'api_token = "{SLASH_KEY}"\n'}
    p = project(tmp_path, code=code, params=params)
    a, text = audit(p)
    assert SLASH_KEY not in text and not any(SLASH_KEY in n for n in a.notes)
    assert {line.split(":")[0] for line in lines(a, release.LEAKS) if "a credential" in line} == \
        {"analysis/make_table.py", "analysis/params.yml"}
    release.main(["audit", "--project", str(p)])
    assert SLASH_KEY not in capsys.readouterr().out


def test_paths_and_authors_are_not_credentials(tmp_path):
    code = {"analysis/make_table.py": MAKE_TABLE + 'token_file = "data/raw/cases_2020.csv"\n',
            "analysis/authors.R": 'authors_path <- "ABCDEFGHIJKLMNOPQRSTUVWXYZ"\nauthor = "ABCDEFGHIJKLMNOPQRSTUV"\n'}
    assert not lines(audit(project(tmp_path, code=code))[0], release.LEAKS)


def test_an_archived_includer_isnt_followed(tmp_path):
    main = MAIN.replace("\\end{document}", "\\input{sections/archive/old}\n\\end{document}")
    paper = {"main.tex": main, "sections/archive/old.tex": "\\includegraphics{figures/gone}\n",
             "figures/gone.pdf": "%PDF\n"}
    a, text = audit(project(tmp_path, paper=paper))
    assert not any("gone" in line for line in lines(a, release.RESULTS)), text


def test_the_projects_emitter_and_reader_are_used_when_their_scripts_run(tmp_path):
    a, _ = audit(project(tmp_path))
    notes = "\n".join(a.notes)
    assert "numbers_emit" not in notes and "params.py" not in notes and "kept, but" not in notes, notes


def test_a_symlinked_paper_and_an_include_outside_the_project(tmp_path):
    p = project(tmp_path, commit=False)
    real = tmp_path / "elsewhere" / "paper"
    real.parent.mkdir()
    shutil.move(str(p / "paper"), str(real))
    (p / "paper").symlink_to(real)
    write(tmp_path / "elsewhere" / "shared" / "boiler.tex", "\\begin{tabular}x\\end{tabular}\n")
    write(real / "main.tex", MAIN.replace("\\end{document}", "\\input{../shared/boiler}\n\\end{document}"))
    init_repo(p)
    init_repo(real)
    a, text = audit(p)
    assert "paper/tables/main.tex" in a.results and "paper/generated/numbers.tex" in a.results
    res = lines(a, release.RESULTS)
    assert len(res) == 1 and "outside the project and the paper clone" in res[0] and "boiler.tex" in res[0], text


def test_an_include_it_cant_follow_is_cleared_on_its_line_or_by_its_text(tmp_path):
    main = MAIN.replace("\\end{document}", "\\input{\\builtdir/a} % release-ok: made at compile time\n"
                        "\\input{\\otherdir/b}\n\\end{document}")
    p = project(tmp_path, paper={"main.tex": main})
    res = lines(audit(p)[0], release.RESULTS)
    assert len(res) == 1 and res[0].startswith("paper/main.tex:7: \\otherdir/b: an include the kit can't follow")
    write(p / ".claude" / "research.yml", PY_CONFIG + "release_ok:\n  \\otherdir/b: made by the build\n")
    assert not lines(audit(p)[0], release.RESULTS)


def test_parameters_are_cleared_in_their_comment_and_fixed_by_kind(tmp_path):
    params = (PARAMS + "# The shared cluster copy; release-ok: replicators get it from the archive\n"
              "shared: '/srv/other/x.csv'\n# A folder elsewhere\nside_dir: '/srv/side/'\n"
              "# The interpreter\npython_bin: '/opt/conda/envs/x/bin/python'\n# Elsewhere\nraw: '/srv/raw/y.csv'\n")
    found = lines(audit(project(tmp_path, params=params))[0], release.DATA)
    assert not any("shared" in line for line in found)
    side = next(line for line in found if "side_dir" in line)
    assert "a folder: declare the files in it the paper reads: inputs.py add side_dir --files '<pattern>'" in side
    interp = next(line for line in found if "python_bin" in line)
    assert "a program or file on this machine only" in interp and "in its comment line" in interp
    raw = next(line for line in found if " raw = " in line)
    assert "declare it (inputs.py add raw)" in raw


def test_tmp_reads_count_and_system_programs_dont(tmp_path):
    code = {"analysis/make_table.py": MAKE_TABLE + 'c = open("/tmp/cache/x.csv").read()\n'
                                                   'subprocess.run(["/usr/bin/python3", "x.py"])\n'}
    found = lines(audit(project(tmp_path, code=code))[0], release.DATA)
    assert len(found) == 1 and found[0].startswith("analysis/make_table.py:7: /tmp/cache/x.csv")


def test_a_kept_paper_file_must_be_committed(tmp_path):
    main = MAIN.replace("\\end{document}", "\\input{tables/old}\n\\end{document}")
    p = project(tmp_path, paper={"main.tex": main}, commit=False,
                config=PY_CONFIG + "release_ok:\n  paper/tables/old.tex: the 2024 table\n")
    init_repo(p)
    init_repo(p / "paper")
    write(p / "paper" / "tables" / "old.tex", "\\begin{tabular}x\\end{tabular}\n")
    a, _ = audit(p)
    assert "paper/tables/old.tex" in a.kept
    assert any("not committed in the paper clone: paper/tables/old.tex" in line for line in lines(a, release.TREE))


def test_a_paper_clone_without_commits_is_a_line(tmp_path):
    p = project(tmp_path, commit=False)
    init_repo(p)
    subprocess.run(["git", "init", "-q", str(p / "paper")], check=True)
    a, _ = audit(p)
    assert "the paper clone has no commits: commit its results there" in lines(a, release.TREE)


def test_a_prose_leaf_is_told_about_the_globs(tmp_path):
    main = MAIN.replace("\\end{document}", "\\input{appendix}\n\\input{tables/hand}\n\\end{document}")
    paper = {"main.tex": main, "appendix.tex": "Some text.\n", "tables/hand.tex": "\\begin{tabular}x\\end{tabular}\n"}
    res = lines(audit(project(tmp_path, paper=paper))[0], release.RESULTS)
    prose = next(line for line in res if line.startswith("paper/appendix.tex"))
    table = next(line for line in res if line.startswith("paper/tables/hand.tex"))
    assert "lint.paper.globs" in prose and "lint.paper.globs" not in table


def test_big_text_files_are_streamed_and_big_binary_ones_named_in_a_note(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "MAX_SCAN", 64)
    a, _ = audit(project(tmp_path, code={"analysis/big.txt": "x\n" * 100 + f"{HOME}/data/x.csv\n",
                                         "analysis/big.bin": "\0" * 100}))
    assert any(line.startswith("analysis/big.txt:101: a home folder path") for line in lines(a, release.LEAKS))
    assert any(n.startswith("not scanned for leaks") and "analysis/big.bin" in n for n in a.notes)


def test_a_renv_lock_of_the_wrong_shape_exits_2_with_a_message(tmp_path, capsys):
    code = {"analysis/run_all.R": 'system2("Rscript", "analysis/numbers/make_numbers.R")\n', "renv.lock": "[1, 2]\n",
            "analysis/numbers/make_numbers.R": "emit_numbers(list())\n"}
    p = project(tmp_path, code=code, config=PY_CONFIG.replace("languages: [python]", "languages: [python, r]"))
    assert release.main(["audit", "--project", str(p)]) == 2
    assert "renv.lock isn't what renv writes" in capsys.readouterr().err


def test_a_parameter_holding_prose_longer_than_a_path_doesnt_stop_the_audit(tmp_path):
    note = "Sample consists of cases " + "with a long table note " * 20     # over 255 characters, no folder
    p = project(tmp_path, params=PARAMS + f"# The main table's note\ntable_note: '{note}'\n",
                code={"analysis/make_table.py": MAKE_TABLE + 'print(param("table_note"))\n'})
    a, text = audit(p)
    assert text.startswith("release: ready"), text


def test_a_text_file_a_script_only_names_is_a_line_not_a_result(tmp_path):
    main = MAIN.replace("\\end{document}", "\\input{text/discussion}\n\\end{document}")
    p = project(tmp_path, paper={"main.tex": main, "text/discussion.tex": "Our reading of the second report.\n"},
                code={"analysis/make_fig.py": MAKE_FIG + 'section = "discussion"\n'})
    a, _ = audit(p)
    assert "paper/text/discussion.tex" not in a.results
    assert any(line.startswith("paper/text/discussion.tex (included at paper/main.tex:") and
               "probably part of the text" in line for line in lines(a, release.RESULTS))


def test_a_release_exclude_glob_that_matches_nothing_is_a_line(tmp_path):
    import unicodedata
    nfc = unicodedata.normalize("NFC", "Mémo.md")
    p = project(tmp_path, code={"private/" + unicodedata.normalize("NFD", "Mémo.md"): "x\n"},
                config=PY_CONFIG + f"release_exclude: ['private/{nfc}', 'nothing_here/']\n")
    found = lines(audit(p)[0], release.CONTENTS)
    assert any("'nothing_here/' matches no file in the last commit" in line for line in found)
    assert any(f"'private/{nfc}' matches no file" in line for line in found)       # an NFD name, an NFC glob



def test_a_negation_in_release_exclude_is_judged_by_what_it_brings_back(tmp_path):
    # Reported by a project: every '!' line was called "matches no file" although it brought files back.
    code = {"vendor/a.py": "x = 1\n", "vendor/keep.py": "y = 2\n", "notes_dir/keep.md": "z\n",
            "notes_dir/other.md": "w\n"}
    good = "release_exclude: ['vendor/*', '!vendor/keep.py', '/notes_dir/**', '!/notes_dir/**/', '!notes_dir/keep.md']\n"
    p = project(tmp_path, code=code, config=PY_CONFIG + good)
    assert not any("release_exclude:" in line for line in lines(audit(p)[0], release.CONTENTS))
    bad = "release_exclude: ['vendor/*', '!vendor/nope.py', 'notes_dir/', '!notes_dir/keep.md']\n"
    p = project(tmp_path / "b", code=code, config=PY_CONFIG + bad)
    found = [line for line in lines(audit(p)[0], release.CONTENTS) if "release_exclude:" in line]
    assert any("'!vendor/nope.py' brings back nothing" in line for line in found)
    assert any("'!notes_dir/keep.md' brings back nothing" in line and "folder/**" in line for line in found)
    assert not any("matches no file" in line for line in found)

def test_a_run_all_args_key_that_is_no_run_all_is_named_without_its_arguments(tmp_path):
    p = project(tmp_path, config=PY_CONFIG + "run_all_args:\n  analysis/old_run.py: '--db-password Hunter2x'\n")
    found = lines(audit(p)[0], release.RUN_ALL)
    assert any("analysis/old_run.py is no run-all" in line for line in found)
    assert not any("Hunter2x" in line for line in found)


# An R step run with --vanilla skips .Rprofile, so in an renv project it never activates renv (release check).
def test_vanilla_in_an_renv_project_is_a_run_all_line_and_release_ok_clears_it(tmp_path):
    lock = '{"R": {"Version": "4.4.1"}, "Packages": {}}\n'
    run_all = RUN_ALL.replace("for step in", 'subprocess.run(["Rscript", "--vanilla", "analysis/fit.R"], check=True)\n'
                                             "for step in")
    a, _ = audit(project(tmp_path, code={"renv.lock": lock, "analysis/run_all.py": run_all, "analysis/fit.R": "1\n"}))
    hits = [line for line in lines(a, release.RUN_ALL) if "--vanilla" in line]
    assert len(hits) == 1 and hits[0].startswith("analysis/run_all.py:5: Rscript --vanilla skips renv's activation")
    assert "would fail in a clean environment" in hits[0]
    cleared = run_all.replace('check=True)\nfor', 'check=True)  # release-ok: renv is activated in fit.R\nfor')
    a, _ = audit(project(tmp_path / "b", code={"renv.lock": lock, "analysis/run_all.py": cleared,
                                               "analysis/fit.R": "1\n"}))
    assert not [line for line in lines(a, release.RUN_ALL) if "--vanilla" in line]



# --- tables written by write_plain_table() (plain tables spec section 4) ----------------------------------------------

PLAIN_CONFIG = PY_CONFIG + "library: [lib]\n"
NUMBERS_SETTING = "table_numbers_folder: 'analysis/table_numbers'\n"
PLAIN_PARAMS = (PARAMS + "# The p-values below which an estimate gets a star\ntable_star_thresholds: [0.1, 0.05]\n"
                "# The stars\ntable_star_markers: ['*', '**']\n\n"
                + (PLUGIN_ROOT / "defaults" / "table-style.yml").read_text().split("\n\n", 1)[1])
PLAIN_TABLE = '''import sys

sys.path.insert(0, "lib")
from params import param, param_path  # noqa: E402
from plain_tables import (  # noqa: E402
    layout_column, layout_form, layout_row, plain_table, plain_table_style, write_plain_table)

rows = [float(x) for x in open(param_path("summary")).read().split()[1:]]
cells = [{"row": "towns", "column": "mean", "value": sum(rows) / 3, "p_value": 0.04}]
table = plain_table(cells, columns=[layout_column("mean", "Mean")], rows=[layout_row("towns", "Towns")],
                    form=layout_form(decimals=2, stars=True))
write_plain_table(table, param_path("table_main"), plain_table_style(param, param_path))
'''
PLAIN_MAIN = (MAIN.replace("\\begin{document}", "\\input{tables/table_commands}\n\\begin{document}")
              .replace("\\input{tables/main}\n", "\\begin{table}\n\\caption{Towns.}\n\\label{tab:main}\n"
                       "\\input{tables/main}\n\\tabnotes{Invented. \\starlegend}\n\\end{table}\n"))
NUMBERS_CSV = "analysis/table_numbers/main.csv"
COMMANDS_TEX = "paper/tables/table_commands.tex"
LIB = {f"lib/{n}.py": (PLUGIN_ROOT / "templates" / "tables" / f"{n}.py").read_text()
       for n in ("plain_tables", "tex_tables")}


def plain_project(tmp_path, code=None, paper=None, params=PLAIN_PARAMS, config=PLAIN_CONFIG, made=True):
    """The small project with its table written by write_plain_table(), in a manuscript that loads the commands file.
    made: the table's script has run, so its three files are there (and committed)."""
    files = {**LIB, "analysis/make_table.py": PLAIN_TABLE, **(code or {})}
    p = project(tmp_path, code=files, paper={"main.tex": PLAIN_MAIN, **(paper or {})}, params=params, config=config,
                ignore="__pycache__/\n", commit=False)
    if made:
        subprocess.run([sys.executable, "analysis/make_table.py"], cwd=p, check=True)
        for rel, text in {**(code or {}), **{f"paper/{r}": t for r, t in (paper or {}).items()}}.items():
            write(p / rel, text)                       # what the test puts there, also over a file the script wrote
    init_repo(p)
    init_repo(p / "paper")
    return p


def test_the_commands_file_is_a_result_the_pipelines_callers_write(tmp_path):
    a, text = audit(plain_project(tmp_path))
    assert text.startswith("release: ready"), text
    assert a.writers[COMMANDS_TEX] == a.writers["paper/tables/main.tex"] == ["analysis/make_table.py"]
    assert COMMANDS_TEX in a.results


def test_the_commands_file_has_no_writer_when_no_pipeline_file_calls_write_plain_table(tmp_path):
    outside = {"analysis/make_table.py": MAKE_TABLE, "analysis/table_later.py": PLAIN_TABLE}   # not in the run-all
    paper = {"tables/table_commands.tex": commands_text(tmp_path)}
    p = plain_project(tmp_path / "a", code=outside, made=False, paper=paper)
    [line] = lines(audit(p)[0], release.RESULTS)
    assert line == (f"{COMMANDS_TEX} (included at paper/main.tex:2): in the paper, but no pipeline file writes it (no "
                    "pipeline file calls write_plain_table(), which writes it): make it in the pipeline, or clear it "
                    "with release_ok: as a result kept from an earlier run")
    write(p / ".claude" / "research.yml", PLAIN_CONFIG + f"release_ok:\n  {COMMANDS_TEX}: from the 2024 run\n")
    a, _ = audit(p)
    assert not lines(a, release.RESULTS) and a.kept == [COMMANDS_TEX]


def test_the_commands_file_is_written_by_the_callers_that_write_a_table_in_its_folder(tmp_path):
    appendix = "paper/appendix/table_commands.tex"
    second = PLAIN_TABLE.replace('param_path("table_main")', '"paper/appendix/balance.tex"')
    code = {"analysis/make_balance.py": second,
            "analysis/run_all.py": RUN_ALL.replace("for step in [", 'for step in ["analysis/make_balance.py", ')}
    more = "\\input{appendix/balance}\n\\input{appendix/table_commands}\n"
    main = PLAIN_MAIN.replace("\\end{document}", more + "\\end{document}")
    text = commands_text(tmp_path)
    paper = {"main.tex": main, "appendix/table_commands.tex": text, "appendix/balance.tex": TABLE}
    a, said = audit(plain_project(tmp_path / "a", code=code, paper=paper))
    assert said.startswith("release: ready"), said
    assert a.writers[COMMANDS_TEX] == ["analysis/make_table.py"]
    assert a.writers[appendix] == ["analysis/make_balance.py"]
    # the tables moved to paper/appendix, and the manuscript still loads the old folder's file
    params = PLAIN_PARAMS.replace("paper/tables/main.tex", "paper/appendix/main.tex")
    moved = PLAIN_MAIN.replace("\\input{tables/main}", "\\input{appendix/main}")
    p = plain_project(tmp_path / "b", params=params, paper={"main.tex": moved, "tables/table_commands.tex": text})
    [line] = lines(audit(p)[0], release.RESULTS)
    assert line == (f"{COMMANDS_TEX} (included at paper/main.tex:2): in the paper, but no pipeline file writes it (no "
                    "pipeline file writes a table in its folder with write_plain_table(), which writes it): make it in "
                    "the pipeline, or clear it with release_ok: as a result kept from an earlier run")


@pytest.mark.parametrize("path", ['Path("paper/tables") / f"{name}.tex"', 'Path(param_path("tables")) / "main.tex"'])
def test_a_table_whose_folder_the_text_doesnt_give_may_be_beside_any_commands_file(tmp_path, path):
    loop = PLAIN_TABLE.replace('write_plain_table(table, param_path("table_main"), ', 'from pathlib import Path\n\n'
                               f'for name in ("main",):\n    write_plain_table(table, {path}, ')
    params = PLAIN_PARAMS + "# The tables' folder\ntables: 'paper/tables'\n"
    a, said = audit(plain_project(tmp_path, code={"analysis/make_table.py": loop}, params=params))
    assert said.startswith("release: ready"), said
    assert a.writers[COMMANDS_TEX] == ["analysis/make_table.py"]


def commands_text(tmp_path):
    """table_commands.tex as write_plain_table() writes it."""
    path = plain_project(tmp_path / "commands") / COMMANDS_TEX
    return path.read_text()


def test_a_persons_table_commands_file_is_an_ordinary_file(tmp_path):
    own = {"tables/table_commands.tex": "\\newcommand{\\tabnotes}[1]{#1}\n\\newcommand{\\starlegend}{}\n"}
    p = plain_project(tmp_path / "a", code={"analysis/make_table.py": MAKE_TABLE}, made=False, paper=own)
    [line] = lines(audit(p)[0], release.RESULTS)
    assert "no pipeline file writes it: make it" in line and "if it is part of the text" in line
    p = plain_project(tmp_path / "b")
    write(p / COMMANDS_TEX, own["tables/table_commands.tex"])    # after the script has run, since it stops at this file
    subprocess.run(["git", "-C", str(p / "paper"), "commit", "-qam", "our own commands"], check=True)
    [line] = lines(audit(p)[0], release.RESULTS)
    assert line == (f"{COMMANDS_TEX} (included at paper/main.tex:2): not the kit's file, so write_plain_table() "
                    "(analysis/make_table.py:12), which writes its own file of that name there, stops: rename this "
                    "file, take \\tabnotes and \\starlegend out of it, and load both in the manuscript")


def test_a_word_in_the_kits_plain_tables_file_makes_no_figure(tmp_path):
    main = PLAIN_MAIN.replace("\\end{document}", "\\includegraphics{figures/line}\n\\end{document}")
    p = plain_project(tmp_path, paper={"main.tex": main, "figures/line.pdf": "%PDF\n"})
    assert '"line"' in LIB["lib/plain_tables.py"]
    [line] = lines(audit(p)[0], release.RESULTS)
    assert line.startswith("paper/figures/line.pdf") and "no pipeline file writes it" in line


def numbers_csv(*rows):
    """A file of plain numbers as write_plain_table() writes it."""
    head = "panel,row,column,part,value,std_error,p_value,interval_low,interval_high,text,tex"
    return "".join(f"{x}\n" for x in (head, *(rows or [",towns,mean,,1.23456789012345,,,,,,"])))


UNMADE = ("plain numbers no pipeline file writes with write_plain_table(), left out of the package: {}: delete the file, "
          "or have the run-all run the script that writes the table")


def test_the_plain_numbers_are_made_by_the_pipeline_and_no_note_names_them(tmp_path):
    p = plain_project(tmp_path)
    ctx, a = release.run_audit(p)
    assert (p / NUMBERS_CSV).read_text() == numbers_csv(",towns,mean,,0.333333333333333,,0.04,,,,")
    assert ctx.numbers == {NUMBERS_CSV: True} and a.notes == []
    assert release.left_out(NUMBERS_CSV, ctx) == "analysis/table_numbers/, the tables' plain numbers"
    write(p / NUMBERS_CSV, "changed\n")                              # what the package leaves out may have changed
    assert not lines(audit(p)[0], release.TREE)


@pytest.mark.parametrize("setting", ["", "table_numbers_folder: ''\n"], ids=["absent", "empty"])
def test_plain_numbers_without_a_folder_for_them(tmp_path, setting):
    """Without the setting the project doesn't have the kit's plain_tables file; with '' it writes no numbers now."""
    about = "# The folder in the code repo for each table's plain numbers, tracked in git; '' writes none\n"
    params = PLAIN_PARAMS.replace(about + NUMBERS_SETTING, about * bool(setting) + setting)
    assert params != PLAIN_PARAMS
    p = plain_project(tmp_path, code={NUMBERS_CSV: numbers_csv(), "analysis/make_table.py": MAKE_TABLE}, params=params,
                      made=False, paper={"main.tex": MAIN})
    ctx, a = release.run_audit(p)
    if setting:
        assert ctx.numbers == {NUMBERS_CSV: False} and a.notes == [UNMADE.format(NUMBERS_CSV)]
        assert release.left_out(NUMBERS_CSV, ctx) == "plain numbers no pipeline file writes"
    else:
        assert ctx.numbers == {} and release.left_out(NUMBERS_CSV, ctx) is None
        assert a.notes == ["kept, but no pipeline file runs or reads them (add working material to "
                           "release_exclude:): analysis/table_numbers/ (1 files)"]


def test_plain_numbers_in_another_folder_than_the_settings_are_left_out_too(tmp_path):
    override = PLAIN_TABLE.replace("plain_table_style(param, param_path)",
                                   'plain_table_style(param, param_path, numbers_folder="analysis/checks")')
    code = {"analysis/make_table.py": override, "analysis/question/first_look.csv": numbers_csv()}
    p = plain_project(tmp_path, code=code)
    assert (p / "analysis/checks/main.csv").is_file() and not (p / NUMBERS_CSV).exists()
    ctx, a = release.run_audit(p)
    assert ctx.numbers == {"analysis/checks/main.csv": True, "analysis/question/first_look.csv": False}
    assert a.notes == [UNMADE.format("analysis/question/first_look.csv")] and not a.count(), a.lines


def test_in_a_shared_numbers_folder_only_the_numbers_a_pipeline_file_writes_are_made(tmp_path):
    folder = PLAIN_PARAMS.replace(NUMBERS_SETTING, "table_numbers_folder: 'analysis/output/'\n")
    code = {"analysis/output/old.csv": numbers_csv(), "analysis/output/later.csv": numbers_csv(),
            "analysis/table_later.py": 'write_plain_table(t, "paper/tables/later.tex", style)\n',   # not in the run-all
            "lib/spare.py": 'def write_spare(t, style):\n    write_plain_table(t, "paper/tables/spare.tex", style)\n',
            "analysis/output/spare.csv": numbers_csv(),                        # a library function no script calls
            "analysis/output/typed.csv": "town,riders\n1,2\n", "analysis/output/deep/x.csv": numbers_csv(),
            "analysis/output/riders.csv": "x\n",
            "analysis/make_fig.py": MAKE_FIG + 'df.to_csv("analysis/output/riders.csv")\n'}
    ctx, a = release.run_audit(plain_project(tmp_path, code=code, params=folder))
    assert ctx.numbers == {"analysis/output/main.csv": True, "analysis/output/old.csv": False,
                           "analysis/output/later.csv": False, "analysis/output/spare.csv": False,
                           "analysis/output/deep/x.csv": False}
    assert a.notes == [
        "kept, but no pipeline file runs or reads them (add working material to release_exclude:): analysis/ (1 "
        "files), analysis/output/ (2 files)",            # table_later.py; typed.csv and riders.csv
        UNMADE.format("analysis/output/deep/x.csv, analysis/output/later.csv, analysis/output/old.csv, "
                      "analysis/output/spare.csv"),
        "1 tracked file the pipeline makes, which the rerun will delete first: analysis/output/riders.csv"]
    assert not a.count(), a.lines


def test_a_file_of_plain_numbers_counts_as_the_last_commit_has_it(tmp_path):
    p = plain_project(tmp_path, code={"analysis/table_numbers/old.csv": numbers_csv()})
    (p / "analysis/table_numbers/old.csv").unlink()
    (p / NUMBERS_CSV).unlink()
    ctx, a = release.run_audit(p)
    assert ctx.numbers == {NUMBERS_CSV: True, "analysis/table_numbers/old.csv": False}
    assert not lines(a, release.TREE)


def test_a_table_whose_path_the_text_doesnt_give_is_found_by_the_table_files_first_line(tmp_path):
    loop = PLAIN_TABLE.replace('write_plain_table(table, param_path("table_main"), ', 'from pathlib import Path\n\n'
                               'for name in ("main", "fares"):\n    write_plain_table(table, '
                               'Path("paper/tables") / f"{name}.tex", ')
    fares = PLAIN_MAIN.replace("\\input{tables/main}\n", "\\input{tables/main}\n\\input{tables/fares}\n")
    code = {"analysis/make_table.py": loop, "analysis/table_numbers/old.csv": numbers_csv()}
    old = "% Generated by make_table.py; edit the code that writes it, not this file.\n" + TABLE
    paper = {"main.tex": fares, "tables/_archive/old.tex": old}
    ctx, a = release.run_audit(plain_project(tmp_path, code=code, paper=paper))
    assert ctx.numbers == {NUMBERS_CSV: True, "analysis/table_numbers/fares.csv": True,
                           "analysis/table_numbers/old.csv": False}
    assert not a.count(), a.lines


def test_reading_plain_numbers_back_is_a_line_only_when_no_pipeline_file_makes_them(tmp_path):
    reads = "".join(f'x = open("analysis/table_numbers/{name}.csv").read()\n' for name in ("main", "old"))
    code = {"analysis/make_fig.py": MAKE_FIG + reads, "analysis/table_numbers/old.csv": numbers_csv()}
    a, _ = audit(plain_project(tmp_path / "a", code=code))
    old = ("analysis/table_numbers/old.csv: read by analysis/make_fig.py:5, but the package leaves it out (plain "
           "numbers no pipeline file writes): read the table's results instead, or the plain numbers where a "
           "pipeline file writes them")
    assert [x for ls in a.lines.values() for x in ls] == [old]
    frozen = {"analysis/frozen.yml": "- path: analysis/table_numbers/old.csv\n  made_by: analysis/old.py\n"
                                     f"  why: the 2024 sample\n  sha256: {'a' * 64}\n"}
    ctx, a = release.run_audit(plain_project(tmp_path / "b", code={**code, **frozen}))
    assert not a.count() and "analysis/table_numbers/old.csv" not in ctx.numbers       # kept on purpose


def test_a_path_with_a_gap_counts_only_for_files_with_the_line_of_a_plain_tables_columns(tmp_path):
    loop = PLAIN_TABLE.replace('write_plain_table(table, param_path("table_main"), ', 'for name in ("main", "fares"):\n'
                               '    write_plain_table(table, f"paper/tables/table_{name}.tex", ')
    both = PLAIN_MAIN.replace("\\input{tables/main}\n", "\\input{tables/table_main}\n\\input{tables/table_fares}\n")
    weights = "analysis/output/table_weights.csv"
    code = {"analysis/make_table.py": loop, weights: "town,weight\nA,1\n",
            "analysis/make_fig.py": MAKE_FIG + f'w = open("{weights}").read()\n'}
    folder = PLAIN_PARAMS.replace(NUMBERS_SETTING, "table_numbers_folder: 'analysis/output'\n")
    ctx, a = release.run_audit(plain_project(tmp_path, code=code, params=folder, paper={"main.tex": both}))
    assert ctx.numbers == {"analysis/output/table_main.csv": True, "analysis/output/table_fares.csv": True}
    assert release.left_out(weights, ctx) is None and not a.count(), a.lines


def test_reading_plain_numbers_in_another_folder_than_the_one_a_pipeline_file_writes_is_a_line(tmp_path):
    draft = "analysis/first_draft/main.csv"                      # the numbers of a table that is now written elsewhere
    code = {"analysis/make_fig.py": MAKE_FIG + f'x = open("{draft}").read()\n', draft: numbers_csv()}
    ctx, a = release.run_audit(plain_project(tmp_path, code=code))
    assert ctx.numbers == {NUMBERS_CSV: True, draft: True}
    assert [x for ls in a.lines.values() for x in ls] == [
        f"{draft}: read by analysis/make_fig.py:4, but the package leaves it out (analysis/first_draft/, the tables' "
        "plain numbers): read the table's results instead, or the plain numbers where a pipeline file writes them"]


@pytest.mark.parametrize("before, call", [
    ("", 'plain_table_style(param, param_path, numbers_folder="analysis/checks")'),
    ("style = plain_table_style(param, param_path, numbers_folder='analysis/checks/')\n", "style")])
def test_reading_back_the_plain_numbers_in_the_folder_a_script_names_itself(tmp_path, before, call):
    text = PLAIN_TABLE.replace("write_plain_table(table", before + "write_plain_table(table")
    text = text.replace('"), plain_table_style(param, param_path)', f'"), {call}')
    reads = MAKE_FIG + 'x = open("analysis/checks/main.csv").read()\n'
    p = plain_project(tmp_path, code={"analysis/make_table.py": text, "analysis/make_fig.py": reads})
    ctx, a = release.run_audit(p)
    assert ctx.numbers == {"analysis/checks/main.csv": True} and not a.count(), a.lines
    write(p / NUMBERS_CSV, numbers_csv())                        # from before the script named its own folder
    write(p / "analysis/make_fig.py", reads + f'y = open("{NUMBERS_CSV}").read()\n')
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "reads the old file"], check=True)
    [line] = [x for ls in audit(p)[0].lines.values() for x in ls]
    assert line.startswith(f"{NUMBERS_CSV}: read by analysis/make_fig.py:5, but the package leaves it out")


TOWNS_CSV = "town,weight\nA,1\n"
INSTEAD = "read the table's results instead, or the plain numbers where a pipeline file writes them"


def two_styles(second):
    """The table's script with a second style, for a folder of its own."""
    return PLAIN_TABLE.replace("write_plain_table(table", f"checks = plain_table_style(param, param_path, "
                               f"numbers_folder={second})\nwrite_plain_table(table")


@pytest.mark.parametrize("code, params, data", [
    ({"analysis/make_table.py": two_styles('"analysis/checks"')}, PLAIN_PARAMS, "analysis/checks/main.csv"),
    ({}, PLAIN_PARAMS.replace(NUMBERS_SETTING, "table_numbers_folder: 'output'\n"), "analysis/census/output/main.csv")])
def test_a_csv_that_only_has_the_name_of_a_tables_numbers_stays_in_the_package(tmp_path, code, params, data):
    reads = {"analysis/make_fig.py": MAKE_FIG + f'w = open("{data}").read()\n', data: TOWNS_CSV}
    ctx, a = release.run_audit(plain_project(tmp_path, code={**code, **reads}, params=params))
    assert data not in ctx.numbers and release.left_out(data, ctx) is None and not a.count(), a.lines
    assert data not in release.made_tracked(ctx)                  # the rerun doesn't delete it


@pytest.mark.parametrize("second", ['"analysis/checks"', 'param_path("own_folder")', "folder"])
def test_reading_plain_numbers_that_a_script_with_two_folders_may_not_write_is_a_line(tmp_path, second):
    code = {"analysis/make_table.py": f"folder = 'analysis/checks'\n{two_styles(second)}",
            "analysis/make_fig.py": MAKE_FIG + f'x = open("{NUMBERS_CSV}").read()\n'}
    params = PLAIN_PARAMS + "# The folder for the checks' numbers\nown_folder: 'analysis/checks'\n"
    p = plain_project(tmp_path, code=code, params=params)
    [line] = [x for ls in audit(p)[0].lines.values() for x in ls]
    assert line == (f"{NUMBERS_CSV}: read by analysis/make_fig.py:4, but the package leaves it out "
                    f"(analysis/table_numbers/, the tables' plain numbers): {INSTEAD}")


def test_another_file_where_a_tables_numbers_go_is_a_line(tmp_path):
    p = plain_project(tmp_path, code={"analysis/make_fig.py": MAKE_FIG + f'w = open("{NUMBERS_CSV}").read()\n'})
    write(p / NUMBERS_CSV, TOWNS_CSV)                             # after the script has run, since it stops at this file
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "our own file"], check=True)
    ctx, a = release.run_audit(p)
    assert lines(a, release.CONTENTS) == [
        f"{NUMBERS_CSV}: not a table's plain numbers, so write_plain_table(), which writes them there, stops: rename "
        "this file, or change table_numbers_folder in analysis/params.yml"] and a.count() == 1


@pytest.mark.parametrize("read", ['for n in ("main", "fares"):\n    x = open(f"analysis/first_draft/{n}.csv").read()\n',
                                  'for n in ("a", "b"):\n    x = open(f"analysis/first_draft/ma{n}.csv").read()\n',
                                  'import linecache\nx = linecache.getlines(str(param_path("draft_numbers")))\n'])
def test_reading_plain_numbers_by_a_path_with_a_gap_or_through_a_parameter_is_a_line(tmp_path, read):
    draft = "analysis/first_draft/main.csv"
    params = PLAIN_PARAMS + f"# The first draft's numbers\ndraft_numbers: '{draft}'\n"
    a, text = audit(plain_project(tmp_path, code={"analysis/make_fig.py": MAKE_FIG + read, draft: numbers_csv()},
                                  params=params))
    [line] = [x for ls in a.lines.values() for x in ls]
    may, delete = ("may be ", "delete it if the script doesn't read it; otherwise ") if "{n}" in read else ("", "")
    assert line == (f"{draft}: {may}read by analysis/make_fig.py:5, but the package leaves it out "
                    f"(analysis/first_draft/, the tables' plain numbers): {delete}{INSTEAD}"), text


def test_a_hand_written_tex_file_given_to_a_library_function_is_used_and_not_deleted_by_the_rerun(tmp_path):
    save = ("from plain_tables import write_plain_table\n\n\ndef save_labelled(make, labels, path, style):\n"
            '    """Write a table whose labels are in a file."""\n    write_plain_table(make(labels), path, style)\n')
    call = PLAIN_TABLE.replace("write_plain_table(table, ", 'from save_labelled import save_labelled  # noqa: E402\n'
                               'save_labelled(lambda labels: table, "analysis/labels.tex", ')
    code = {"lib/save_labelled.py": save, "analysis/make_table.py": call, "analysis/labels.tex": "Towns\n",
            "analysis/left_over.tex": "Towns\n"}
    ctx, a = release.run_audit(plain_project(tmp_path, code=code))
    assert not a.count() and release.made_tracked(ctx) == [], a.lines
    assert release.unused_files(ctx) == ["analysis/left_over.tex"]


def test_a_numbers_folder_on_this_machine_only_and_one_in_the_paper(tmp_path):
    params = PLAIN_PARAMS.replace(NUMBERS_SETTING, "table_numbers_folder: '/srv/numbers'\n")
    ctx, a = release.run_audit(plain_project(tmp_path / "a", params=params, made=False,
                                             paper={"tables/table_commands.tex": commands_text(tmp_path)}))
    [line] = lines(a, release.DATA)
    assert ctx.numbers == {} and line.startswith("analysis/params.yml:") and line.endswith(
        ": table_numbers_folder = /srv/numbers is on this machine only: name a folder inside the project, or '' to "
        "write no plain numbers")
    params = PLAIN_PARAMS.replace(NUMBERS_SETTING, "table_numbers_folder: 'paper/tables/numbers'\n")
    p = plain_project(tmp_path / "b", params=params, paper={"tables/numbers/old.csv": numbers_csv()})
    a, text = audit(p)
    assert (p / "paper/tables/numbers/main.csv").is_file() and text == "release: ready\n"


R_TABLE = '''source("analysis/params.R")
source("lib/tex_tables.R")
source("lib/plain_tables.R")

cells <- data.frame(row = "towns", column = "mean", value = mean(scan(param_path("summary"), skip = 1)), p_value = 0.04)
table <- plain_table(cells,
  columns = list(layout_column("mean", "Mean")), rows = list(layout_row("towns", "Towns")),
  form = layout_form(decimals = 2, stars = TRUE)
)
write_plain_table(table, param_path("table_main"), plain_table_style(param, param_path))
'''


def test_a_table_written_from_r_has_the_same_writers_and_plain_numbers(tmp_path):
    kit = PLUGIN_ROOT / "templates"
    code = {**{f"lib/{n}.R": (kit / "tables" / f"{n}.R").read_text() for n in ("plain_tables", "tex_tables")},
            "analysis/params.R": (kit / "params" / "params.R").read_text(), "analysis/make_table.py": None,
            "analysis/make_table.R": R_TABLE, "renv.lock": '{"R": {"Version": "4.4.1"}, "Packages": {}}\n',
            "analysis/run_all.py": RUN_ALL.replace('for step in ["analysis/make_table.py", ', 'subprocess.run('
                                                   '["Rscript", "analysis/make_table.R"], check=True)\nfor step in ['),
            NUMBERS_CSV: numbers_csv(), "analysis/table_numbers/old.csv": numbers_csv()}
    header = "% Generated by make_table.R; edit the code that writes it, not this file.\n"
    p = plain_project(tmp_path, code=code, made=False,
                      paper={"tables/main.tex": header + TABLE, "tables/table_commands.tex": commands_text(tmp_path)})
    ctx, a = release.run_audit(p)
    assert "analysis/make_table.R" in ctx.run and "analysis/make_table.py" not in ctx.head
    assert a.writers[COMMANDS_TEX] == a.writers["paper/tables/main.tex"] == ["analysis/make_table.R"]
    assert ctx.numbers == {NUMBERS_CSV: True, "analysis/table_numbers/old.csv": False}
    assert not a.count(), a.lines


# --- the comments (release reader spec 3.4) ---------------------------------------------------------------------------

def comments_of(tmp_path, code, config=PY_CONFIG, params=PARAMS):
    return lines(audit(project(tmp_path, code=code, config=config, params=params))[0], release.COMMENTS)


def test_each_kind_of_text_a_replicator_cannot_follow_is_one_line(tmp_path):
    fig = MAKE_FIG + ('# D-012 sets the window\nx = 1  # as D-013 has it\nprint("the counts of D-014")\n'
                      "# approved on 2031-03-02\ny = 2  # by month (D-015)\n")
    a, b, c = comments_of(tmp_path, {"analysis/make_fig.py": fig})
    assert a.startswith('analysis/make_fig.py:4, 5: "D-012", "D-013": a replicator can\'t look them up: write the ')
    assert b == 'analysis/make_fig.py:6: "D-014" in text the code prints or saves: take it out of the text'
    assert c.startswith('analysis/make_fig.py:7: "approved" in a comment') and "commit message" in c


def test_brackets_the_build_leaves_out_are_no_line(tmp_path):
    assert comments_of(tmp_path, {"analysis/make_fig.py": MAKE_FIG + "x = 1  # by month (D-012; docs/a.md)\n"}) == []


def test_many_lines_are_cut_short(tmp_path):
    fig = MAKE_FIG + "".join(f"# D-{n:03} sets it\n" for n in range(1, 31))
    [line] = comments_of(tmp_path, {"analysis/make_fig.py": fig})
    assert " 23 and 10 more lines: " in line and '"D-008" and 22 more: ' in line


def test_settings_and_other_files_have_their_own_advice(tmp_path):
    params = PARAMS + "# The share (D-012)\nshare: 0.5  # as D-013 has it\nlabel: 'the D-014 share'\n"
    found = comments_of(tmp_path, {"analysis/notes.sh": "# By month (D-015)\necho a\n"}, params=params)
    assert [x.split(": ")[0] for x in found] == ["analysis/params.yml:10", "analysis/params.yml:11",
                                                 "analysis/notes.sh"]
    assert "in a setting's value" in found[1] and "leave it out (release_exclude:)" in found[2]


def test_a_shell_script_the_paper_runs_is_to_be_changed_by_hand(tmp_path):
    code = {"analysis/run_all.sh": "# By month (D-015)\npython analysis/make_table.py\npython analysis/make_fig.py\n"
                                   "python analysis/numbers/make_numbers.py\n", "analysis/run_all.py": None}
    [line] = comments_of(tmp_path, code, config=PY_CONFIG + "run_all: [analysis/run_all.sh]\n")
    assert line.startswith('analysis/run_all.sh:1: "D-015"') and "the build changes nothing in this file" in line


def test_a_test_or_an_unused_file_is_better_left_out(tmp_path):
    code = {"analysis/once.py": "# D-012 sets it\nprint('D-013 here')\n# approved\n",
            "analysis/tests/test_a.py": "# D-014 sets it\n"}
    a, b = comments_of(tmp_path, code)
    assert a.startswith('analysis/once.py: "D-012", "D-013": ') and "leave it out (release_exclude:)" in a
    assert b.startswith('analysis/tests/test_a.py: "D-014": ')


def test_unused_files_of_one_folder_are_one_line(tmp_path):
    code = {f"analysis/power/{n}.py": f"# D-01{k} sets it\n" for k, n in enumerate("abcd")}
    [line] = comments_of(tmp_path, code)
    assert line.startswith("analysis/power/: 4 files that the paper's pipeline doesn't run or read (a.py, b.py, c.py, "
                           '...): "D-010", "D-011", "D-012", "D-013": a replicator can\'t look them up: leave them out')


def test_release_ok_clears_a_file_but_not_a_reference_in_its_reason(tmp_path):
    code = {"analysis/make_fig.py": MAKE_FIG + "# D-012 sets it\n"}
    config = PY_CONFIG + "release_ok:\n  analysis/make_fig.py: REASON\n"
    assert comments_of(tmp_path / "a", code, config=config.replace("REASON", "the form's own names")) == []
    [line] = comments_of(tmp_path / "b", code, config=config.replace("REASON", "see D-013"))
    assert '"D-013"' in line and "release_ok" in line and "README prints it" in line


def test_a_file_named_in_a_comment_counts_when_the_package_leaves_it_out(tmp_path):
    code = {"analysis/make_fig.py": MAKE_FIG + "# The window is in window_plan.md\n# The rows are in make_table.py\n",
            "ideas/window_plan.md": "x\n"}
    [line] = comments_of(tmp_path / "a", code, config=PY_CONFIG + "release_exclude: [ideas]\n")
    assert '"window_plan.md"' in line and "make_table.py" not in line


def test_the_kits_copies_and_a_projects_own_marks(tmp_path):
    code = {"analysis/make_fig.py": MAKE_FIG + "# R-005 sets it\n"}
    assert comments_of(tmp_path / "a", code) == []
    copy = (PLUGIN_ROOT / "templates/params/params.py").read_text() + "# D-012 sets it\n"
    assert comments_of(tmp_path / "c", {"analysis/params.py": copy}) == []
    [line] = comments_of(tmp_path / "b", code, config=PY_CONFIG + "code:\n  reference_marks: ['R-']\n")
    assert '"R-005"' in line


def test_folders_that_are_not_the_projects_and_links_are_not_read(tmp_path):
    p = project(tmp_path, code={"renv/activate.R": "# D-012 sets it\n", ".github/run.sh": "# D-013 sets it\n",
                                "docs/plan.md": "D-014\n"})
    (p / "analysis" / "plan.md").symlink_to("../docs/plan.md")
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "a link"], check=True)
    assert lines(audit(p)[0], release.COMMENTS) == []


def test_r_code_that_r_cannot_read_is_to_be_changed_by_hand(tmp_path):
    code = {"analysis/a/x.R": "\ufeff# By month (D-012)\nx <- 1\n", "analysis/b/y.R": "# By month (D-013)\nx <- <- 1\n",
            "analysis/b/z.R": "# By month (D-014)\nx <- 1\n"}
    a, b = comments_of(tmp_path, code)
    assert a.startswith('analysis/a/x.R: "D-012"') and a.endswith("(x.R: R can't read it)")
    assert b.startswith('analysis/b/y.R: "D-013"') and b.endswith("(y.R: R can't read it)")


def test_a_file_name_shaped_like_an_address_is_not_printed(tmp_path):
    code = {"analysis/jane.doe@example.com.py": "# D-012 sets it\n", "analysis/b.py": "# D-013 sets it\n"}
    [line] = comments_of(tmp_path, code)
    assert "jane.doe" not in line and "looks like" in line


def test_dates_in_the_parameter_files_comments_are_a_line(tmp_path):
    [line] = comments_of(tmp_path, {}, params=PARAMS + "# The share (approved 2031-02-03)\nshare: 0.5\n")
    assert line.startswith('analysis/params.yml:9: "approved"') and "goes in the commit message" in line


# --- the settings and the decisions behind them (decisions spec 3.4) --------------------------------------------------
def test_what_waits_for_the_user_stops_a_release(tmp_path):
    decisions = ("# Decisions\n\n### D-012 — 21 days (2031-02-03)\n**Decision:** 21 days.\n\n### D-020 — 35 days "
                 "(2031-03-01)\n**Replaces:** D-012\n**What rested on it:**\n- branches: open, small ones\n"
                 "**Decision:** 35 days.\n")
    extra = ("# Loan window (D-012).\nloan_days: 21\n# Rows (proposed).\nrows_by: 'week'\n# Old.\nold: 3\n"
             "# Seed (D-099).\nseed: 4\n# Line width (look).\nwidth: 2\n")
    p = project(tmp_path, {"state/DECISIONS.md": decisions}, params=PARAMS + extra)
    a, text = audit(p)
    found = "\n".join(lines(a, release.SETTINGS))
    assert "analysis/params.yml:12: rows_by = 'week' is proposed" in found
    assert "setting loan_days names D-012, replaced by D-020: apply the change" in found
    assert "D-020 leaves branches open" in found and "seed names D-099, which state/DECISIONS.md doesn't have" in found
    assert len(lines(a, release.SETTINGS)) == 4 and "## The settings" in text
    assert any(n.startswith("1 of 5 analysis settings name no decision") for n in a.notes)
