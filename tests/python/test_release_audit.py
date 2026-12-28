"""The release audit (release spec §2): every reason a project can't be released yet, one line each. Fixtures use
obviously fake credentials of the right shape; no test prints or asserts a credential's value."""
import json
import shutil
import subprocess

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
    old = (PLUGIN_ROOT / "templates" / "params" / "params.py").read_text() + "# an older version\n"
    found = lines(audit(project(tmp_path, code={"analysis/params.py": old}))[0], release.READER)
    assert found and found[0].startswith("analysis/params.py is an older kit copy") and "add-params" in found[0]


SHIPPED = PLUGIN_ROOT.parent.parent / "tests" / "fixtures" / "shipped_readers"     # the readers kit 0.21 copied


def test_a_reader_the_kit_shipped_before_its_copies_took_the_projects_layout_is_current(tmp_path):
    code = {"analysis/params.py": (SHIPPED / "params.py").read_text(), "analysis/params.R": (SHIPPED / "params.R")
            .read_text().replace("\n", "\r\n")}
    assert lines(audit(project(tmp_path / "a", code=code))[0], release.READER) == []
    code = {"analysis/params.py": (SHIPPED / "params.py").read_text() + "# an older version\n"}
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

