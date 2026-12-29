"""The clean rerun (release spec §5): kit release.py check. Offline: KIT_RELEASE_CHECK_SKIP_RESTORE=1 skips the
package restore and runs Python steps with this interpreter; a stub `uv` stands in where a restore is tested."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

import release
import release_check
from build_fixture import write
from kitlib import PLUGIN_ROOT
from test_release_audit import COMMANDS_TEX, NUMBERS_CSV, PLAIN_TABLE
from test_release_build import build, plain_ready, ready

SCRIPTS = PLUGIN_ROOT / "scripts"
MAKE_TABLE = ('from pathlib import Path\n\nfrom params import param_path\n\n'
              'rows = open(param_path("summary")).read().split()\n'
              'Path(param_path("table_main")).write_text("\\\\begin{tabular}{l}\\n" + rows[0] + " \\\\\\\\\\n'
              '\\\\end{tabular}\\n")\n')
MAKE_FIG = 'from pathlib import Path\n\nPath("paper/figures/fig.pdf").write_text("%PDF\\n")\n'
MAKE_NUMBERS = ('import importlib.util\nimport sys\n\n'
                '_emit = "analysis/numbers/numbers_emit.py"  # the project\'s copy of the kit\'s emitter (research-kit)\n'
                '_spec = importlib.util.spec_from_file_location("numbers_emit", _emit)\n'
                'numbers_emit = importlib.util.module_from_spec(_spec)\n_spec.loader.exec_module(numbers_emit)\n'
                'sys.path.insert(0, "analysis")\nfrom params import param  # noqa: E402\n\n'
                'value = float(open(param("summary")).read().split()[1]) + 0.5\n'
                'numbers_emit.emit_numbers([dict(name="nA", value=value, format="%.1f", src=param("summary"))])\n')
CODE = {"analysis/make_table.py": MAKE_TABLE, "analysis/make_fig.py": MAKE_FIG,
        "analysis/numbers/make_numbers.py": MAKE_NUMBERS}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv(release_check.SKIP_RESTORE, "1")


def runnable(tmp_path, code=None):
    """A ready project whose run-all really runs here and remakes the paper's results exactly."""
    return ready(tmp_path, code={**CODE, **(code or {})})


def built(tmp_path, code=None):
    p = runnable(tmp_path, code)
    out = tmp_path / "pkg"
    assert build(p, out) == 0
    return p, out


def check(p, out, *extra):
    return release.main(["check", str(out), "--project", str(p), *extra])


def status(p):
    return subprocess.run(["git", "-C", str(p), "status", "--porcelain"], capture_output=True, text=True).stdout


def tamper(out, rel, old, new):
    path = out / rel
    text = path.read_text()
    assert old in text, (rel, old)
    path.write_text(text.replace(old, new))


def test_a_package_reruns_in_a_clean_copy_and_matches(tmp_path, capsys):
    p, out = built(tmp_path)
    before = status(p)
    assert check(p, out) == 0, capsys.readouterr().out
    text = capsys.readouterr().out
    work = tmp_path / "pkg-check"
    assert "The run succeeded, and numbers.tex and every table match the paper's." in text
    assert "numbers.tex (`paper/generated/numbers.tex`): same" in text
    assert "table `paper/tables/main.tex`: same" in text and "figure `paper/figures/fig.pdf`: made" in text
    assert (work / "release_check.md").read_text() in text and "===== exit 0" in (work / "release_check.log").read_text()
    assert (work / "package" / "paper" / "tables" / "main.tex").is_file()       # remade
    assert (out / "paper" / "tables" / "main.tex").is_file()                    # the package itself untouched
    assert status(p) == before
    assert "skipped (KIT_RELEASE_CHECK_SKIP_RESTORE=1)" in text


def test_a_stale_table_and_a_changed_number_are_named(tmp_path, capsys):
    p, out = built(tmp_path)
    (out / "analysis" / "s.csv").write_text("y\n2\n")                           # the code now makes other results
    assert check(p, out) == 1
    text = capsys.readouterr().out
    assert "table `paper/tables/main.tex`: differs" in text and "stale in the paper" in text
    assert "numbers.tex (`paper/generated/numbers.tex`): differs" in text
    assert "\\nA: 1.5 in the paper, 2.5 from the run" in text
    assert "results differ from the paper's" in text


def test_results_the_run_no_longer_makes_are_not_made(tmp_path, capsys):
    p, out = built(tmp_path)
    tamper(out, "analysis/run_all.py", '"analysis/make_table.py", "analysis/make_fig.py", '
                                       '"analysis/numbers/make_numbers.py"', '"analysis/make_fig.py"')
    assert check(p, out) == 1
    text = capsys.readouterr().out
    assert "table `paper/tables/main.tex`: not made" in text
    assert "numbers.tex (`paper/generated/numbers.tex`): not made" in text    # deleted first, so no old block stays
    assert "figure `paper/figures/fig.pdf`: made" in text


def test_a_numbers_block_whose_script_did_not_run_is_named(tmp_path, capsys):
    p, out = built(tmp_path)
    old = (out / "paper" / "generated" / "numbers.tex").read_text()
    # The paper's numbers.tex also holds a block from an R script this package never runs.
    r_block = "% from analysis/numbers/make_numbers.R\n\\newcommand{\\rOnly}{7}% src=analysis/s.csv\n"
    header, rest = old.split("\n", 1)
    (out / "paper" / "generated" / "numbers.tex").write_text(header + "\n" + r_block + rest)
    assert check(p, out) == 1
    text = capsys.readouterr().out
    assert "\\rOnly: 7 in the paper, not made by the run" in text


def test_a_failing_run_all_fails_the_check(tmp_path, capsys):
    p, out = built(tmp_path)
    tamper(out, "analysis/run_all.py", "import sys\n", "import sys\nsys.exit(3)\n")
    assert check(p, out) == 1
    text = capsys.readouterr().out
    assert "`analysis/run_all.py`: exit 3" in text and "FAILED" in text and "the run didn't succeed" in text


def test_a_failed_restore_runs_nothing(tmp_path, capsys, monkeypatch):
    p, out = built(tmp_path)
    monkeypatch.delenv(release_check.SKIP_RESTORE)
    stub = tmp_path / "bin"
    write(stub / "uv", "#!/bin/sh\necho stub uv: no network here\nexit 1\n").chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub}{os.pathsep}{os.environ['PATH']}")
    assert check(p, out) == 1
    text = capsys.readouterr().out
    assert "Python packages (uv sync --locked): FAILED, exit 1" in text
    assert "nothing ran: the package restore failed" in text
    assert "- not compared: nothing ran" in text and "table `paper/tables/main.tex`" not in text


def test_the_restore_runs_without_the_authors_tokens(tmp_path, capsys, monkeypatch):
    p, out = built(tmp_path)
    monkeypatch.delenv(release_check.SKIP_RESTORE)
    stub = tmp_path / "bin"
    seen = tmp_path / "uv_env.txt"
    write(stub / "uv", f"#!/bin/sh\nenv > '{seen}'\nexit 1\n").chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GITHUB_PAT", "not-a-real-token")
    monkeypatch.setenv("UV_INDEX_URL", "http://127.0.0.1:9/simple")
    assert check(p, out) == 1
    text = capsys.readouterr().out
    env = seen.read_text()
    assert "GITHUB_PAT=" not in env and "UV_INDEX_URL=" not in env and "GIT_TERMINAL_PROMPT=0" in env
    assert "without GITHUB_PAT, GH_TOKEN and GITHUB_TOKEN" in text


def test_the_run_gets_a_clean_environment(tmp_path, capsys, monkeypatch):
    probe = ('import json, os\nkeys = ["GIT_CEILING_DIRECTORIES", "PYTHONNOUSERSITE", "PYTHONPATH", "MY_SWITCH", '
             '"R_LIBS_USER", "UV_CACHE_DIR", "R_ENVIRON_USER"]\n'
             'json.dump({k: os.environ.get(k) for k in keys}, open("env.json", "w"))\n'
             'os.environ.get("MY_SWITCH")\n')
    p, out = built(tmp_path, code={"analysis/run_all.py": probe +
                                   '"""The run-all."""\nimport subprocess\nimport sys\n\n'
                                   'for step in ["analysis/make_table.py", "analysis/make_fig.py", '
                                   '"analysis/numbers/make_numbers.py"]:\n'
                                   '    subprocess.run([sys.executable, step], check=True)\n'})
    assert "MY_SWITCH" in json.loads((out / "release.json").read_text())["run_switches"]
    monkeypatch.setenv("MY_SWITCH", "resume")
    monkeypatch.setenv("PYTHONPATH", "/nowhere")
    assert check(p, out) == 0, capsys.readouterr().out
    env = json.loads((tmp_path / "pkg-check" / "package" / "env.json").read_text())
    assert env["MY_SWITCH"] is None and env["PYTHONPATH"] is None and env["PYTHONNOUSERSITE"] == "1"
    assert env["GIT_CEILING_DIRECTORIES"] == str(tmp_path)
    assert env["UV_CACHE_DIR"].startswith(str(tmp_path / "pkg-check"))
    assert not os.path.isdir(env["R_LIBS_USER"])
    assert env["R_ENVIRON_USER"] and not os.path.exists(env["R_ENVIRON_USER"])


def test_run_switches_come_from_every_pipeline_file(tmp_path):
    p, out = built(tmp_path, code={"analysis/make_table.py": CODE["analysis/make_table.py"] +
                                   'import os\nos.environ.get("TABLE_SWITCH")\n'})
    assert "TABLE_SWITCH" in json.loads((out / "release.json").read_text())["run_switches"]


# --- inputs, and the project left as it was ---------------------------------------------------------------------------
def with_input(tmp_path, run_all_extra=""):
    import inputs
    run_all = ('"""The run-all."""\nimport subprocess\nimport sys\n\n' + run_all_extra +
               'for step in ["analysis/check_inputs.py", "analysis/make_table.py", "analysis/make_fig.py", '
               '"analysis/numbers/make_numbers.py"]:\n    subprocess.run([sys.executable, step], check=True)\n')
    p = runnable(tmp_path, code={"analysis/run_all.py": run_all, ".gitignore": "paper/\ndata/\n"})
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# Every case, made upstream (test)\nraw_cases: 'data/raw.csv'\n")
    write(p / "data" / "raw.csv", "id\n1\n")
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "an input"], check=True)
    inputs.add(p, "raw_cases", "upstream/build.py", "every case", "restricted: case-level records")
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "declare it"], check=True)
    out = tmp_path / "pkg"
    assert build(p, out) == 0
    assert not (out / "data" / "raw.csv").exists()                              # the package never holds it
    return p, out


def test_an_input_is_copied_by_default_so_the_run_cannot_touch_the_projects_file(tmp_path, capsys):
    p, out = with_input(tmp_path)
    tamper(out, "analysis/run_all.py", "    subprocess.run([sys.executable, step], check=True)\n",
           '    subprocess.run([sys.executable, step], check=True)\nopen("data/raw.csv", "a").write("2\\n")\n')
    before = status(p)
    assert check(p, out) == 0, capsys.readouterr().out
    text = capsys.readouterr().out
    copied = tmp_path / "pkg-check" / "package" / "data" / "raw.csv"
    assert copied.is_file() and not copied.is_symlink()
    assert (p / "data" / "raw.csv").read_text() == "id\n1\n"                    # the project's file untouched
    assert "input raw_cases copied from the project (data/raw.csv)" in text
    assert status(p) == before and "Changed in the project" not in text and "Declared inputs" not in text


def test_link_inputs_links_file_by_file_and_a_write_through_a_link_fails_the_check(tmp_path, capsys):
    p, out = with_input(tmp_path)
    tamper(out, "analysis/run_all.py", "    subprocess.run([sys.executable, step], check=True)\n",
           '    subprocess.run([sys.executable, step], check=True)\nopen("data/raw.csv", "a").write("2\\n")\n')
    assert check(p, out, "--link-inputs") == 1
    text = capsys.readouterr().out
    link = tmp_path / "pkg-check" / "package" / "data" / "raw.csv"
    assert link.is_symlink() and link.resolve() == (p / "data" / "raw.csv").resolve()
    assert "## Declared inputs the run changed" in text and "its checksum changed" in text
    assert "the run changed a declared input" in text


def test_a_copied_input_that_isnt_the_declared_version_is_noted(tmp_path, capsys):
    p, out = with_input(tmp_path)
    write(p / "data" / "raw.csv", "id\n1\n2\n")                                  # a new version, not accepted
    check(p, out)
    assert "data/raw.csv isn't the version the package declares" in capsys.readouterr().out


def with_folder(tmp_path, run_all_extra=""):
    """A folder input (data/raw, pattern victim_*.csv) beside an undeclared file and a tracked README."""
    import inputs
    run_all = ('"""The run-all."""\nimport subprocess\nimport sys\n\n'
               'for step in ["analysis/make_table.py", "analysis/make_fig.py", "analysis/numbers/make_numbers.py"]:\n'
               '    subprocess.run([sys.executable, step], check=True)\n' + run_all_extra)
    p = runnable(tmp_path, code={"analysis/run_all.py": run_all, ".gitignore": "paper/\ndata/raw/*.csv\n",
                                 "data/raw/README.md": "the codebook\n"})
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# The raw folder (test)\nraw_dir: 'data/raw'\n")
    write(p / "data" / "raw" / "victim_1991.csv", "v\n1\n")
    write(p / "data" / "raw" / "arrestee_1991.csv", "not declared, but in the folder\n")
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "a folder"], check=True)
    inputs.add(p, "raw_dir", "the agency", "the case files", "on request", "victim_*.csv")
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "declare it"], check=True)
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 0
    return p, out


@pytest.mark.parametrize("link", [False, True])
def test_a_folder_input_holds_only_its_listed_files_and_the_projects_survive_a_clearing_run(tmp_path, capsys, link):
    clear = ('import glob, os\nseen = sorted(os.listdir("data/raw"))\nopen("seen.txt", "w").write(" ".join(seen))\n'
             'for f in glob.glob("data/raw/*.csv"):\n    os.remove(f)\n')
    p, out = with_folder(tmp_path, clear)
    assert (out / "data" / "raw" / "README.md").is_file()                     # tracked: shipped, and no refusal
    assert check(p, out, *(["--link-inputs"] if link else [])) == 0, capsys.readouterr()
    copy = tmp_path / "pkg-check" / "package"
    assert (copy / "seen.txt").read_text() == "README.md victim_1991.csv"     # never the undeclared file
    assert not (copy / "data" / "raw").is_symlink()                             # a real folder
    assert sorted(os.listdir(p / "data" / "raw")) == ["README.md", "arrestee_1991.csv", "victim_1991.csv"]
    assert "1 listed files" in capsys.readouterr().out


def test_a_listed_file_inside_the_package_is_refused(tmp_path, capsys):
    p, out = with_input(tmp_path)
    write(out / "data" / "raw.csv", "id\n1\n")
    assert check(p, out) == 2
    assert "data/raw.csv is in the package; a declared input must not ship" in capsys.readouterr().err
    assert not (tmp_path / "pkg-check").exists()


def test_a_missing_input_stops_before_anything_is_made(tmp_path, capsys):
    p, out = with_input(tmp_path)
    (p / "data" / "raw.csv").unlink()
    assert check(p, out) == 2
    assert "input raw_cases: data/raw.csv isn't in the project" in capsys.readouterr().err
    assert not (tmp_path / "pkg-check").exists()                                # a retry isn't refused


@pytest.mark.parametrize("value, message", [
    ("../outside/raw.csv", "leaves the project"),
    ("ABS", "isn't on this machine"),
])
def test_an_input_leaving_the_project_or_missing_from_the_machine_is_refused_first(tmp_path, capsys, value, message):
    p, out = with_input(tmp_path)
    value = str(tmp_path / "gone" / "raw.csv") if value == "ABS" else value
    tamper(out, "analysis/params.yml", "raw_cases: 'data/raw.csv'", f"raw_cases: '{value}'")
    assert check(p, out) == 2
    assert message in capsys.readouterr().err and not (tmp_path / "pkg-check").exists()


# --- the project while the check runs ---------------------------------------------------------------------------------
def test_changes_in_the_project_while_it_runs_are_notes_not_failures(tmp_path, capsys):
    p = runnable(tmp_path, code={"notes.txt": "a\n"})
    out = tmp_path / "pkg"
    assert build(p, out) == 0
    target = p / "notes.txt"
    write(target, "a\nthe user's edit\n")                                         # dirty before the check
    tamper(out, "analysis/run_all.py", "import sys\n", f"import sys\nopen({str(target)!r}, 'a').write('again\\n')\n")
    assert check(p, out) == 0, capsys.readouterr().out
    text = capsys.readouterr().out
    assert "## Changed in the project while the check ran" in text and "code repo: notes.txt changed again" in text
    assert "By the run, or by your own work meanwhile" in text


# --- comparing ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("change", ["comment", "crlf"])
def test_a_table_differing_only_in_comments_or_line_endings_matches(tmp_path, capsys, change):
    p, out = built(tmp_path)
    table = out / "paper" / "tables" / "main.tex"
    text = table.read_text()
    table.write_bytes(("% made by analysis/make_table.py\n" + text if change == "comment" else
                       text.replace("\n", "\r\n")).encode())
    assert check(p, out) == 0, capsys.readouterr().out
    assert "table `paper/tables/main.tex`: same but for comments or line endings" in capsys.readouterr().out


def test_an_empty_figure_is_not_made(tmp_path, capsys):
    p, out = built(tmp_path)
    tamper(out, "analysis/make_fig.py", 'write_text("%PDF\\n")', 'write_text("")')
    assert check(p, out) == 0
    assert "figure `paper/figures/fig.pdf`: not made" in capsys.readouterr().out


def test_a_draft_package_and_a_skipped_restore_are_not_a_clean_rerun(tmp_path, capsys):
    p = runnable(tmp_path)
    write(p / "analysis" / "make_table.py", CODE["analysis/make_table.py"] + "# uncommitted\n")
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 0
    assert json.loads((out / "release.json").read_text())["draft"] is True
    capsys.readouterr()
    check(p, out)
    assert "Not a clean rerun (restore skipped; draft package)." in capsys.readouterr().out


def test_the_end_says_how_big_work_is(tmp_path, capsys):
    p, out = built(tmp_path)
    assert check(p, out) == 0
    assert "package/ and .cache/ in it can be deleted" in capsys.readouterr().out


# --- interruptions --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_an_interrupted_check_stops_the_runs_processes_and_leaves_a_partial_report(tmp_path, sig):
    grand = "import os, time\nopen('pids.txt', 'a').write('%d\\n' % os.getpid())\ntime.sleep(60)\n"
    run_all = ('"""The run-all."""\nimport subprocess\nimport sys\n\n'
               f'subprocess.run([sys.executable, "-c", {grand!r}])\n'
               'for step in ["analysis/make_table.py", "analysis/make_fig.py", "analysis/numbers/make_numbers.py"]:\n'
               '    subprocess.run([sys.executable, step], check=True)\n')
    p, out = built(tmp_path, code={"analysis/run_all.py": run_all})
    pids = tmp_path / "pkg-check" / "package" / "pids.txt"
    env = {**os.environ, release_check.SKIP_RESTORE: "1"}
    proc = subprocess.Popen([sys.executable, str(SCRIPTS / "release.py"), "check", str(out), "--project", str(p)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for _ in range(200):
        if pids.is_file() and pids.read_text().strip():
            break
        time.sleep(0.05)
    grandchild = int(pids.read_text().split()[0])
    proc.send_signal(sig)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 2, err
    report = (tmp_path / "pkg-check" / "release_check.md").read_text()
    assert f"Interrupted ({signal.Signals(sig).name})" in report and "not compared: interrupted" in report
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(grandchild, 0)


# --- refusals -----------------------------------------------------------------------------------------------------
def test_work_must_be_new_and_outside_any_git_repo(tmp_path, capsys):
    p, out = built(tmp_path)
    assert check(p, out, "--work", str(p / "rerun")) == 2
    assert "inside the git repo" in capsys.readouterr().err
    (tmp_path / "taken").mkdir()
    assert check(p, out, "--work", str(tmp_path / "taken")) == 2
    assert "exists; give --work a new folder" in capsys.readouterr().err
    assert check(p, out, "--work", str(out / "inside")) == 2
    assert "inside the package" in capsys.readouterr().err
    assert check(p, out, "--work", str(tmp_path / "re:run")) == 2
    assert "has a ':' in it" in capsys.readouterr().err


def test_a_package_missing_a_result_it_lists_is_refused_first(tmp_path, capsys):
    p, out = built(tmp_path)
    (out / "paper" / "tables" / "main.tex").unlink()
    assert check(p, out) == 2
    assert "the package lacks paper/tables/main.tex" in capsys.readouterr().err
    assert not (tmp_path / "pkg-check").exists()


def test_a_folder_without_release_json_is_not_a_package(tmp_path, capsys):
    p = runnable(tmp_path)
    (tmp_path / "notpkg").mkdir()
    assert check(p, tmp_path / "notpkg") == 2
    assert "has no release.json" in capsys.readouterr().err
    (tmp_path / "notpkg" / "release.json").write_text(json.dumps({"format": 9}))
    assert check(p, tmp_path / "notpkg") == 2
    assert "not in the format this kit reads" in capsys.readouterr().err


def test_kept_results_are_neither_deleted_nor_compared(tmp_path, capsys):
    p, out = built(tmp_path)
    rec = json.loads((out / "release.json").read_text())
    rec["kept"] = ["paper/figures/fig.pdf"]
    (out / "release.json").write_text(json.dumps(rec))
    tamper(out, "analysis/run_all.py", '"analysis/make_fig.py", ', "")
    assert check(p, out) == 0, capsys.readouterr().out
    text = capsys.readouterr().out
    assert "`paper/figures/fig.pdf`: kept from an earlier run, not remade or compared" in text
    assert (tmp_path / "pkg-check" / "package" / "paper" / "figures" / "fig.pdf").is_file()


# --- tables written by write_plain_table() (plain tables spec section 4) ----------------------------------------------
def built_plain(tmp_path):
    p = plain_ready(tmp_path, code={**CODE, "analysis/make_table.py": PLAIN_TABLE})
    out = tmp_path / "pkg"
    assert build(p, out) == 0
    return p, out


def test_the_rerun_compares_the_commands_file_and_not_the_plain_numbers(tmp_path, capsys):
    p, out = built_plain(tmp_path)
    capsys.readouterr()
    assert not (out / NUMBERS_CSV).parent.exists()
    code = check(p, out)
    text = capsys.readouterr().out
    assert code == 0, text
    assert "table `paper/tables/main.tex`: same" in text and f"table `{COMMANDS_TEX}`: same" in text
    copy = tmp_path / "pkg-check" / "package"
    assert (copy / NUMBERS_CSV).read_bytes() == (p / NUMBERS_CSV).read_bytes()       # the run writes it again
    assert "table_numbers" not in text


def test_a_commands_file_the_run_writes_otherwise_differs(tmp_path, capsys):
    p, out = built_plain(tmp_path)
    tamper(out, COMMANDS_TEX, "\\newcommand{\\starlegend}", "\\newcommand{\\starlegend}{}\n\\newcommand{\\otherlegend}")
    assert check(p, out) == 1
    assert f"table `{COMMANDS_TEX}`: differs" in capsys.readouterr().out
