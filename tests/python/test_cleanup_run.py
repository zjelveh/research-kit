"""kit cleanup.py rerun (cleanup spec §3.4), on invented projects: the two copies, the sandbox, the comparison of the
results, and the changed statements that didn't run. R scripts and Python scripts write small files."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import cleanup
import cleanup_compare as compared
import cleanup_copies
import cleanup_run
from build_fixture import CONFIG, git, init_repo, minimal_project, write

BWRAP = shutil.which("bwrap") is not None and sys.platform == "linux"
pytestmark = pytest.mark.skipif(not BWRAP, reason="bubblewrap is not installed")
R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
PARAMS = "# Parameters (research-kit).\n\n# Smallest group the tables report.\nmin_group_size: 2\n"
DATA = "name,events,n\na,1,4\nb,2,5\nc,1,1\n"
LIB = '''"""Rates per group."""


def rates(rows, smallest=2):
    kept = [r for r in rows if int(r["n"]) >= smallest]
    if not kept:
        raise ValueError("no group is large enough")
    return [(r["name"], round(int(r["events"]) / int(r["n"]), 2)) for r in kept]
'''
TABLE = '''import csv
from lib.rates import rates
found = rates(csv.DictReader(open("data/groups.csv")))
lines = [f"{name} & {rate} \\\\\\\\" for name, rate in found]
open("output/rates.tex", "w").write("\\n".join(["\\\\begin{tabular}{lc}", *lines, "\\\\end{tabular}", ""]))
'''
OTHER = '''from lib.rates import rates
print(len(rates([{"name": "z", "events": 1, "n": 9}])))
'''


def commit(p, message="edit"):
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", message)


def make(tmp_path, files, languages="python", extra=""):
    config = CONFIG.replace("languages: [r]", f"languages: [{languages}]") + "library: [code/lib]\n" + extra
    p = minimal_project(tmp_path, config)
    for rel, text in {".gitignore": "/data/\n/output/\n/.venv\n/state/checks/\n", "analysis/params.yml": PARAMS,
                      "data/groups.csv": DATA, **files}.items():
        write(p / rel, text)
    (p / "output").mkdir()
    (p / ".venv/bin").mkdir(parents=True)
    (p / ".venv/bin/python").symlink_to(sys.executable)
    git(p, "init", "-q", "-b", "main")
    commit(p, "init")
    return p


@pytest.fixture
def project(tmp_path):
    p = make(tmp_path, {"code/lib/rates.py": LIB, "code/lib/__init__.py": "", "code/table.py": TABLE,
                        "code/other.py": OTHER,
                        "code/run_all.py": 'for s in ("code/table.py", "code/other.py"): run(s)\n'})
    subprocess.run([sys.executable, "code/table.py"], cwd=p, check=True)
    return p


@pytest.fixture(autouse=True)
def temporary(tmp_path, monkeypatch):
    """The copies go into a folder of the test's own, which must be empty at its end."""
    folder = tmp_path / "copies"
    folder.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(folder))
    yield folder
    assert list(folder.iterdir()) == []


def rerun(capsys, project, *args):
    code = cleanup.main(["rerun", "--project", str(project), *args])
    said = capsys.readouterr()
    return code, said.out + said.err


def state(project):
    return {f: (project / f).read_bytes() for f in cleanup_copies.snapshot(project) if (project / f).is_file()
            and not f.startswith("state/checks")}


# -- the results -------------------------------------------------------------------------------------------------------------

def test_a_cleanup_that_leaves_the_results_as_they_were_passes(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    before = state(project)
    code, out = rerun(capsys, project, "code/table.py", "code/other.py")
    assert code == 0, out
    assert "the old code gives today's results: 1 compared\n" in out
    assert "  output/rates.tex: the same\n  what code/other.py printed: the same\n" in out
    assert out.splitlines()[-1] == ("PASSED: code/table.py, code/other.py: 1 results the same, and every changed "
                                    "statement ran (3 old, 3 new)")
    assert state(project) == before


def test_a_changed_result_is_shown_and_both_versions_are_kept(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace(", 2)) for r", ", 1)) for r"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "  output/rates.tex: DIFFERENT\n    number 1: 0.25, now 0.2\n" in out
    assert "these use the change too, and weren't run: code/other.py\n" in out
    assert out.endswith("NOT PASSED: code/table.py; not run: code/other.py\n")
    kept = next((project / "state/checks").iterdir())
    assert "0.25" in (kept / "before/output/rates.tex").read_text()
    assert "0.2 " in (kept / "after/output/rates.tex").read_text()


def test_the_old_code_must_give_todays_results(project, capsys):
    write(project / "output/rates.tex", (project / "output/rates.tex").read_text().replace("0.25", "0.26"))
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "The old code does not give today's results" in out and "number 1: 0.26, now 0.25" in out
    assert "the new code's results" not in out


def test_a_tracked_result_is_compared_with_its_committed_version(project, capsys):
    git(project, "add", "-f", "output/rates.tex")
    git(project, "commit", "-q", "-m", "the table")
    write(project / "output/rates.tex", "changed by hand\n")
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out
    assert (project / "output/rates.tex").read_text() == "changed by hand\n"


def test_a_result_in_the_papers_own_repository_is_compared_with_its_last_commit(project, capsys):
    write(project / "code/table.py", TABLE.replace("output/", "paper/tables/"))
    (project / "paper/tables").mkdir(parents=True)
    subprocess.run([sys.executable, "code/table.py"], cwd=project, check=True)
    init_repo(project / "paper")
    write(project / ".gitignore", "/data/\n/output/\n/.venv\n/paper/\n")
    commit(project)
    write(project / "paper/tables/rates.tex", "changed by hand\n")
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out
    assert "  paper/tables/rates.tex: the same\n" in out


def test_a_table_in_another_layout_is_for_the_user_to_see(project, capsys):
    write(project / "code/table.py", TABLE.replace("{name} &", "\\\\textbf{{{name}}} &") + 'open("output/new.csv", "w").write("1")\n')
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "  output/new.csv: NEW\n  output/rates.tex: the same numbers in another layout\n" in out
    assert out.endswith("FOR THE USER TO SEE: code/table.py: no number in the files changed, but 1 table has another "
                        "layout, 1 file is new; every changed statement ran (1 old, 2 new)\n")


def test_a_result_the_new_code_no_longer_writes_is_found(project, capsys):
    write(project / "code/table.py", TABLE.replace('open("output/rates.tex", "w").write(', "str("))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "  output/rates.tex: NO LONGER WRITTEN\n" in out


def test_what_a_script_prints_counts_when_it_writes_files_too(project, capsys):
    write(project / "code/table.py", TABLE + 'print(sum(rate for _, rate in found), len(lines))\n')
    commit(project)
    write(project / "code/table.py", TABLE + "print(sum(rate for _, rate in found), 9)\n")
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "  what code/table.py printed: DIFFERENT\n    line 1: 0.65 2\n      now: 0.65 9\n" in out
    assert "FOR THE USER TO SEE: code/table.py: no number in the files changed, but what code/table.py printed" in out
    code, out = rerun(capsys, project, "code/table.py", "--ignore-printed")
    assert code == 0 and "left out: what the scripts printed\n" in out


def test_other_printed_output_of_a_script_without_files_does_not_pass(project, capsys):
    write(project / "code/other.py", OTHER.replace("print(len(", "print(1 + len("))
    code, out = rerun(capsys, project, "code/other.py")
    assert code == 1 and "  what code/other.py printed: DIFFERENT\n" in out and "\nNOT PASSED: code/other.py\n" in out


def test_a_result_that_only_the_new_code_writes_is_compared_with_the_one_there(project, capsys):
    write(project / "output/totals.csv", "12\n")
    write(project / "code/table.py", TABLE + 'open("output/totals.csv", "w").write("99\\n")\n')
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert ("  output/totals.csv: DIFFERENT\n    only the new code writes it; compared with the version that was there\n"
            "    line 1: 12\n      now: 99\n") in out
    assert "\nNOT PASSED: " in out
    write(project / "output/totals.csv", "99\n")
    assert rerun(capsys, project, "code/table.py")[0] == 0


def test_a_file_the_old_code_removes_and_the_new_code_writes_is_another_result(project, capsys):
    write(project / "output/extra.txt", "left\n")
    write(project / "code/table.py", "import os\n" + TABLE + 'os.remove("output/extra.txt")\n')
    commit(project)
    write(project / "code/table.py", "import os\n" + TABLE + 'open("output/extra.txt", "w").write("left\\n")\n')
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "  output/extra.txt: DIFFERENT\n    the old code removes it, and the new code writes it\n" in out


def test_a_script_split_in_two(project, capsys):
    """A new script of the paper's runs with the new code only, and its results are compared with the old script's."""
    names = 'open("output/names.txt", "w").write(" ".join(f"{name} {rate:.2f}" for name, rate in found))\n'
    head = "\n".join(TABLE.split("\n")[:3]) + "\n"
    write(project / "code/table.py", TABLE + names)
    commit(project)
    write(project / "code/table.py", TABLE)
    write(project / "code/table_names.py", head + names.replace(".2f", ".1f"))
    code, out = rerun(capsys, project, "code/table.py", "code/table_names.py")
    assert code == 1 and "  output/names.txt: DIFFERENT\n" in out and "code/table_names.py\n" in out
    write(project / "code/lib/names.py", "def line(found):\n    return \" \".join(f\"{n} {r:.2f}\" for n, r in found)\n")
    write(project / "code/table_names.py", f'{head}from lib.names import line\nopen("output/names.txt", "w").write(line(found))\n')
    code, out = rerun(capsys, project, "code/table.py", "code/table_names.py")
    assert code == 0, out
    assert "new, so only the new code has them (a test of both goes in state/checks/): code/table_names.py\n" in out


def test_a_docstring_the_code_reads_counts_beside_another_change(project, capsys):
    text = '"""Rates [default: 100]."""\nLIMIT = int(__doc__.split("[default: ")[1].split("]")[0])\n'
    write(project / "code/table.py", text + TABLE)
    commit(project)
    write(project / "code/table.py", (text + TABLE).replace(": 100]", ": 10]").replace("lines", "rows"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "(the code reads a docstring (__doc__), and one changed)\n" in out
    assert "\nNOT PASSED: code/table.py" in out


def test_equal_functions_become_one(project, capsys):
    helper = HELPER.replace("math.nan", '"none"')
    both = TABLE.replace("found =", f"{helper}found =").replace("{rate} ", "{shown(rate)} ")
    write(project / "code/lib/rates.py", f"{LIB}\n\n{helper}")
    write(project / "code/table.py", both)
    commit(project)
    write(project / "code/table.py", TABLE.replace("import rates", "import rates, shown").replace("{rate} ", "{shown(rate)} "))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out
    write(project / "code/lib/rates.py", f"{LIB}\n\n{helper}".replace('"none"', '"missing"'))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and 'return "missing"' in out


def test_the_copies_of_a_function_whose_names_differ_are_not_one(project, capsys):
    """Each old copy counts: the one in the script that ran had the library's label, the other had its own."""
    helper = "def shown(rate):\n    return label(rate)\n"
    write(project / "code/lib/rates.py", LIB + "\n\ndef label(rate):\n    return rate\n")
    write(project / "code/table.py", TABLE.replace("import rates", "import rates, label").replace(
        "found =", f"{helper}found =").replace("{rate} ", "{shown(rate)} "))
    write(project / "code/other.py", f"{OTHER}def label(rate):\n    return round(rate)\n{helper}print(shown(0.4))\n")
    commit(project)
    write(project / "code/lib/rates.py", LIB + f"\n\ndef label(rate):\n    return rate\n\n\n{helper}")
    write(project / "code/table.py", TABLE.replace("import rates", "import rates, shown").replace("{rate} ", "{shown(rate)} "))
    write(project / "code/other.py", f"{OTHER}from lib.rates import shown\nprint(shown(0.4))\n")
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "(label: label in code/other.py in the old code, label in code/lib/rates.py in the new)\n" in out


def test_the_same_script_twice_compares_both_outputs(project, capsys):
    text = 'import os\nprint("a" if not os.path.exists("output/seen") else "b")\nopen("output/seen", "w").write("")\n'
    write(project / "code/other.py", text)
    commit(project)
    write(project / "code/other.py", text.replace('"a"', '"A"'))
    code, out = rerun(capsys, project, "code/other.py", "code/other.py")
    assert code == 1 and "  what code/other.py printed: DIFFERENT\n    line 1: a\n      now: A\n" in out


def test_the_new_code_failing_is_shown_when_the_results_are_old_too(project, capsys):
    write(project / "output/rates.tex", "old\n")
    write(project / "code/lib/rates.py", LIB.replace("round(", "rounded("))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "The old code does not give today's results" in out and "'rounded' is not defined" in out


def test_a_write_that_failed_does_not_pass_though_the_script_went_on(project, capsys, monkeypatch):
    monkeypatch.setattr(cleanup_copies, "LARGE", 1000)
    write(project / "output/long.csv", "1\n" * 900)
    text = TABLE + 'name = "long"\ntry:\n    open(f"output/{name}.csv", "w").write("2")\nexcept OSError as e:\n    print(e)\n'
    write(project / "code/table.py", text)
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "over 5 MB, so read-only for the scripts: output/long.csv\n" in out
    assert "a write failed, and the script went on without it:\n  [Errno 30] Read-only file system" in out


@pytest.mark.parametrize("line, inside", [
    ("sh: 1: cannot create {p}/output/x: Read-only file system", True),
    ("sh: 1: cannot create output/x: Read-only file system", True),
    ("sh: 1: cannot create /srv/a/.cache/x: Read-only file system", False),
    ("can't write the cache: '/srv/a/x': Read-only file system", False),
    ("OSError: [Errno 30] Read-only file system: '{p}/output/x'", True),
    ("OSError: [Errno 30] Read-only file system: '/srv/a/x'", False)])
def test_which_failed_writes_are_in_the_project(tmp_path, line, inside):
    runner = SimpleNamespace(project=tmp_path / "p")
    done = SimpleNamespace(stdout=line.format(p=tmp_path / "p").encode(), stderr=b"")
    assert bool(cleanup_run.Runner.refused(runner, done)) == inside


def test_a_change_that_altered_a_result_already_written_is_named(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace(", 2)) for r", ", 1)) for r"))
    shutil.rmtree(project / "code/lib/__pycache__")
    subprocess.run([sys.executable, "code/table.py"], cwd=project, check=True)
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "The change alters output/rates.tex: today's version is what the new code gives" in out
    assert "With the change set aside" not in out


def test_a_script_that_gives_nothing_to_compare_does_not_pass(project, capsys):
    write(project / "code/table.py", "x = 1\n")
    commit(project)
    write(project / "code/table.py", "x = 2\n")
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "  code/table.py: it wrote no file and printed no output, so there was nothing to compare\n" in out


def test_files_that_contain_times_are_left_out_by_name(project, capsys):
    write(project / "code/table.py", TABLE + 'import time\nopen("output/log.txt", "w").write(str(time.time_ns()))\n')
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py", "--ignore", "log.txt")
    assert code == 0, out
    assert "left out: output/log.txt\n" in out
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "  output/log.txt: DIFFERENT" in out, out


def test_without_a_change_there_is_nothing_to_check(project, capsys):
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 2 and "none of the paper's code and parameters differs from" in out
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    commit(project)
    assert rerun(capsys, project, "code/table.py")[0] == 2
    assert rerun(capsys, project, "code/table.py", "--base", "HEAD~1")[0] == 0


def test_without_a_script_it_names_those_that_use_the_change(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project)
    assert (code, out) == (2, "cleanup: ERROR: Give the scripts to run. These use the change:\n"
                              "  code/other.py\n  code/table.py\n")
    code, out = rerun(capsys, project, "code/run_all.py")
    assert code == 2 and "code/run_all.py runs every script" in out and "  code/table.py\n" in out


def test_a_script_that_fails_is_reported_with_the_end_of_its_output(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("return [", "return missing + ["))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "code/table.py stopped with exit code 1 on the new code. The end of its output:\n" in out
    assert "NameError: name 'missing' is not defined" in out


# -- the changed statements -----------------------------------------------------------------------------------------------------

def test_a_changed_statement_that_did_not_run_is_listed(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("no group is large enough", "every group is too small"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert ("changed statements: 1 in the old code, 1 in the new\n"
            "1 of the old code's didn't run, so this check says nothing about them:\n"
            '  code/lib/rates.py:7, in rates(): raise ValueError("no group is large enough")\n'
            "1 of the new code's didn't run, so this check says nothing about them:\n"
            '  code/lib/rates.py:7, in rates(): raise ValueError("every group is too small")\n') in out


def test_a_test_on_invented_data_runs_the_old_and_the_new_code(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("no group is large enough", "every group is too small"))
    write(project / "code/explore/empty.py", 'import sys\nsys.path.insert(0, "code")\nfrom lib.rates import rates\ntry:\n'
          '    rates([])\nexcept ValueError:\n    print("stopped")\n')
    code, out = rerun(capsys, project, "code/table.py", "code/explore/empty.py")
    assert code == 0, out
    assert "lacks them: code/explore/empty.py\n" in out
    assert "  what code/explore/empty.py printed: the same\n" in out


def test_a_test_script_in_the_checks_folder_runs_in_both_copies(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("no group is large enough", "every group is too small"))
    write(project / "state/checks/empty.py", 'import sys\nsys.path.insert(0, "code")\nfrom lib.rates import rates\ntry:\n'
          '    rates([])\nexcept ValueError:\n    print("stopped")\n')
    code, out = rerun(capsys, project, "code/table.py", "state/checks/empty.py")
    assert code == 0, out
    assert "lacks them: state/checks/empty.py\n" in out


def test_a_renamed_script_runs_under_each_name_and_its_changes_count(project, capsys):
    git(project, "mv", "code/table.py", "code/step_table.py")
    code, out = rerun(capsys, project, "code/step_table.py")
    assert code == 1 and 'run(s) (code/table.py is gone)\n' in out     # the run-all still has the old name
    write(project / "code/run_all.py", 'for s in ("code/step_table.py", "code/other.py"): run(s)\n')
    code, out = rerun(capsys, project, "code/step_table.py")
    assert code == 0, out
    assert "code/table.py is now code/step_table.py: the old code runs the first and the new code the second\n" in out
    write(project / "code/step_table.py", TABLE + "if not found:\n    print(no_such_name)\n")
    code, out = rerun(capsys, project, "code/step_table.py")
    assert code == 1 and "  code/step_table.py:7: print(no_such_name)\n" in out
    write(project / "code/step_table.py", TABLE.replace("{rate}", "{rate:.1f}"))
    code, out = rerun(capsys, project, "code/step_table.py")
    assert code == 1 and "  output/rates.tex: DIFFERENT\n" in out


def test_a_file_renamed_without_git_is_still_one_that_was_renamed(project, capsys):
    (project / "code/table.py").rename(project / "code/step_table.py")
    write(project / "code/run_all.py", 'for s in ("code/step_table.py", "code/other.py"): run(s)\n')
    code, out = rerun(capsys, project, "code/step_table.py")
    assert code == 0 and "code/table.py is now code/step_table.py" in out
    assert git(project, "status", "--porcelain").splitlines()[-1] == "?? code/step_table.py"


def test_an_edit_of_the_same_length_in_the_same_second_is_seen(project):
    time.sleep(1.05 - time.time() % 1)                                  # the start of a second
    write(project / "code/lib/rates.py", LIB)
    git(project, "add", "-A")
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    time.sleep(1.1)
    assert ("code/lib/rates.py",) * 2 in cleanup_copies.changes(project, "HEAD")


READS = ('import re\nmin_size = int(re.search("min_group_size: (.*)", open("analysis/params.yml").read())[1])\n'
         "if len(open('data/groups.csv').read()) > 999:\n    print(min_size)\n")


def test_a_parameters_other_value_is_for_the_user_to_see_and_must_have_been_used(project, capsys):
    write(project / "code/table.py", READS + TABLE)
    commit(project)
    write(project / "analysis/params.yml", PARAMS.replace("2", "20"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "changed parameters:\n  min_group_size: 2, now 20\n" in out
    assert "FOR THE USER TO SEE: code/table.py: no number in the files changed, but min_group_size is now 20" in out
    # Nor does a line that ran and only contains the word.
    text = 'PARAMS = {}\nlabel = "min_group_size"\nif len(lines) > 999:\n    print(PARAMS["min_group_size"])\n'
    write(project / "code/table.py", TABLE + text)
    write(project / "analysis/params.yml", PARAMS)
    commit(project)
    write(project / "analysis/params.yml", PARAMS.replace("2", "20"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "  min_group_size: no statement that reads it is known to have run in the new code\n" in out
    assert "\nNOT PASSED: code/table.py" in out


def test_a_parameter_that_is_gone_and_still_used_is_found(project, capsys):
    write(project / "code/other.py", OTHER + 'PARAMS = {}\nif PARAMS:\n    print(PARAMS["min_group_size"])\n')
    commit(project)
    write(project / "analysis/params.yml", PARAMS.replace("min_group_size", "smallest_group"))
    code, out = rerun(capsys, project, "code/other.py")
    assert code == 1 and '  code/other.py:5: print(PARAMS["min_group_size"]) (min_group_size is no longer a parameter)\n' in out
    assert "\nNOT PASSED: code/other.py" in out


def test_a_statement_that_stops_running_under_an_edited_line_is_listed(project, capsys):
    text = LIB.replace("    kept =", '    if len(rows) > 1:\n        rows = list(rows)\n    kept =').replace(
        "def rates(rows, smallest=2):\n", "def rates(rows, smallest=2):\n    rows = list(rows)\n")
    write(project / "code/lib/rates.py", text)
    commit(project)
    write(project / "code/lib/rates.py", text.replace("> 1:", "> 100:"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "rows = list(rows) (it ran in the old code; a line above it changed)\n" in out


def test_a_changed_default_counts_only_when_it_is_used(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("smallest=2", "smallest=1 + 1"))
    assert rerun(capsys, project, "code/table.py")[0] == 0
    write(project / "code/table.py", TABLE.replace('csv")))', 'csv")), 2)'))
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest=2", "smallest=3"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "code/lib/rates.py:4, in rates(): smallest=3, a default: def rates(rows, smallest=3):\n" in out


def test_a_name_left_behind_in_a_statement_that_did_not_run_is_found(project, capsys):
    text = LIB.replace('raise ValueError("no group is large enough")', "raise ValueError(kept)")
    write(project / "code/lib/rates.py", text)
    commit(project)
    write(project / "code/lib/rates.py", text.replace("kept", "large").replace("ValueError(large)", "ValueError(kept)"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "raise ValueError(kept) (kept: the new code no longer defines it)\n" in out


def test_a_missed_caller_of_a_renamed_function_is_found(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("def rates(", "def group_rates("))
    write(project / "code/table.py", TABLE.replace("import rates", "import group_rates").replace("= rates(", "= group_rates("))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert ("didn't run, and what they use changed:\n"
            "  code/other.py:1: from lib.rates import rates (rates: code/lib/rates.py no longer has it)\n") in out


def test_a_function_moved_to_the_library_unchanged_is_one_change(project, capsys):
    helper = 'def shown(rate):\n    if rate is None:\n        return "none"\n    return f"{rate}"\n'
    write(project / "code/table.py", TABLE.replace("found =", f"{helper}found =").replace("{rate} ", "{shown(rate)} "))
    commit(project)
    write(project / "code/lib/show.py", helper)
    write(project / "code/table.py", TABLE.replace("found =", "from lib.show import shown\nfound =")
          .replace("{rate} ", "{shown(rate)} "))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out
    assert "changed statements: 0 in the old code, 2 in the new\n" in out


HELPER = 'def shown(rate):\n    if rate is None:\n        return math.nan\n    return f"{rate}"\n'


def test_a_function_moved_into_a_library_file_that_is_there_passes(project, capsys):
    helper = HELPER.replace("math.nan", '"none"')
    write(project / "code/table.py", TABLE.replace("found =", f"{helper}found =").replace("{rate} ", "{shown(rate)} "))
    commit(project)
    write(project / "code/lib/rates.py", f"{LIB}\n\n{helper}")
    write(project / "code/table.py", TABLE.replace("import rates", "import rates, shown").replace("{rate} ", "{shown(rate)} "))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out


def test_a_moved_function_needs_the_names_it_uses(project, capsys):
    top = "import math\nLIMIT = 1\n"
    helper = HELPER.replace("math.nan", "math.nan + LIMIT")
    old = TABLE.replace("found =", f"{helper}found =").replace("{rate} ", "{shown(rate)} ")
    write(project / "code/table.py", top + old)
    commit(project)
    write(project / "code/table.py", TABLE.replace("import rates", "import rates, shown").replace("{rate} ", "{shown(rate)} "))
    write(project / "code/lib/rates.py", f"{LIB}\n\nLIMIT = 1\n{helper}")
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "  code/lib/rates.py:14: math, which the file doesn't define or import\n" in out
    write(project / "code/lib/rates.py", f"import math\n{LIB}\n\nLIMIT = 5\n{helper}")
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "(LIMIT: its value is given in another way, and no line that uses it ran)\n" in out


def test_a_name_passed_on_or_taken_from_its_old_file_is_still_used(project, capsys):
    write(project / "code/other.py", "from lib import rates as r\nprint(list(map(r.rates, [[]] * 0)))\n")
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("def rates(", "def group_rates("))
    write(project / "code/table.py", TABLE.replace("import rates", "import group_rates").replace("= rates(", "= group_rates("))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "(r.rates: code/lib/rates.py no longer has it)\n" in out
    write(project / "code/lib/rates.py", "")
    write(project / "code/lib/shares.py", LIB)
    write(project / "code/table.py", TABLE.replace("lib.rates", "lib.shares"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "(r.rates: code/lib/rates.py no longer has it)\n" in out


def test_other_changed_code_is_named_in_the_last_line(project, capsys):
    write(project / "code/step.sh", "echo a\n")
    write(project / "vendor/tool/run.py", "x = 1\n")
    init_repo(project / "vendor/tool")
    write(project / ".gitignore", "/data/\n/output/\n/.venv\n/state/checks/\n/vendor/\n")
    write(project / "refs.bib", "a\n")
    commit(project)
    write(project / "code/step.sh", "echo b\n")
    write(project / "vendor/tool/run.py", "x = 2\n")
    write(project / "refs.bib", "b\n")
    write(project / "code/run_all.py", 'for s in ("code/table.py", "code/other.py"):\n    run(s)\n')
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py", "code/other.py")
    assert code == 0, out
    assert "also changed, so the two copies have different versions: refs.bib\n" in out
    assert out.endswith("; not counted: code/run_all.py, code/step.sh, vendor/tool/run.py\n")


@pytest.mark.parametrize("method", ["fork", "spawn"])
def test_statements_run_in_workers_count(project, capsys, method):
    pool = ("import multiprocessing as mp\nfrom lib.rates import rates\ndef one(row):\n    return rates([row])\n"
            'if __name__ == "__main__":\n    rows = [{"name": c, "events": 1, "n": 3} for c in "abc"]\n'
            f'    with mp.get_context("{method}").Pool(2) as pool:\n        print(pool.map(one, rows))\n')
    write(project / "code/other.py", pool)
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/other.py")
    assert code == 0, out


def test_changed_code_the_paper_does_not_run_is_only_named(project, capsys):
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    write(project / "code/archive/draft.py", "x = 1\n")
    code, out = rerun(capsys, project, "code/table.py", "code/other.py")
    assert code == 0, out
    assert "also changed, and not the paper's code, so not checked: code/archive/draft.py\n" in out


def test_compiled_python_of_the_old_code_never_runs_as_the_new(project, capsys):
    assert (project / "code/lib/__pycache__").is_dir()
    commit(project)                                                     # git tracks it here
    source = project / "code/lib/rates.py"
    was = source.stat()
    write(source, LIB.replace(", 2)) for r", ", 1)) for r"))
    os.utime(source, ns=(was.st_atime_ns, was.st_mtime_ns))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "number 1: 0.25, now 0.2\n" in out


# -- the project's files ------------------------------------------------------------------------------------------------------------

def large(project, monkeypatch):
    """A data file that is a link in the copies."""
    monkeypatch.setattr(cleanup_copies, "LARGE", 1000)
    return write(project / "data/large.csv", "a large file\n" * 200)


def test_a_write_through_a_link_fails_and_leaves_the_file(project, capsys, monkeypatch):
    path = large(project, monkeypatch)
    write(project / "code/table.py", TABLE + 'name = "large"\nopen(f"data/{name}.csv", "w").write("gone")\n')
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1
    assert "Read-only file system" in out and "unless --copy names it: give the file" in out
    assert path.read_text() == "a large file\n" * 200
    code, out = rerun(capsys, project, "code/table.py", "--copy", "data")
    assert "The old code does not give today's results" in out and "data/large.csv" in out
    assert path.read_text() == "a large file\n" * 200


def test_a_large_file_is_read_through_its_link(project, capsys, monkeypatch):
    large(project, monkeypatch)
    write(project / "code/table.py", TABLE + 'print(len(open("data/large.csv").read()))\n')
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out


def test_the_projects_own_full_path_reaches_the_copy(project, capsys):
    path = project / "output/full.txt"
    write(project / "code/table.py", TABLE + f'open("{path}", "w").write(str(found))\n')
    commit(project)
    path.write_text("[('a', 0.25), ('b', 0.4)]")
    before = path.stat().st_mtime_ns, path.stat().st_ino
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 0, out
    assert "  output/full.txt: the same\n" in out
    assert (path.stat().st_mtime_ns, path.stat().st_ino) == before


@pytest.fixture
def elsewhere():
    """A folder outside the project and outside /tmp, which is each script's own."""
    with tempfile.TemporaryDirectory(dir="/var/tmp") as folder:
        yield Path(folder)


def test_a_folder_that_is_a_link_is_copied_when_it_is_named(project, capsys, elsewhere):
    shutil.move(project / "output/rates.tex", elsewhere / "rates.tex")
    (project / "output").rmdir()
    (project / "output").symlink_to(elsewhere)
    before = (elsewhere / "rates.tex").read_bytes()
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "unless --copy names it: give the file or the folder" in out
    code, out = rerun(capsys, project, "code/table.py", "--copy", "output")
    assert code == 0, out
    assert (elsewhere / "rates.tex").read_bytes() == before


def test_a_script_reaches_no_socket_or_shared_memory_of_the_machine(project, capsys, tmp_path):
    name = f"kit-test-{os.getpid()}"
    shared = Path("/dev/shm", name)
    shared.write_text("theirs")
    try:
        write(project / "code/other.py", f"import os\nprint(os.path.exists({str(shared)!r}), os.listdir('/run'))\n"
              f"open({str(shared)!r}, 'a').write('mine')\n")
        commit(project)
        write(project / "code/other.py", f"import os\nprint(os.path.exists({str(shared)!r}), os.listdir('/run/'))\n"
              f"open({str(shared)!r}, 'a').write('mine')\n")
        code, out = rerun(capsys, project, "code/other.py", "--keep")
        kept = Path(out.split("the two copies are kept: ")[1].split("\n")[0])
        shutil.rmtree(kept)
        assert code == 0, out
        assert shared.read_text() == "theirs"
    finally:
        shared.unlink()


def test_the_users_cache_can_be_read_and_added_to(project, capsys, elsewhere, monkeypatch):
    cache = write(elsewhere / "shares/table.csv", "1\n").parent
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache.parent))
    text = ('import os\nfolder = os.path.join(os.environ["XDG_CACHE_HOME"], "shares")\n'
            'print(open(folder + "/table.csv").read())\nopen(folder + "/more.csv", "w").write("2")\n')
    write(project / "code/other.py", text)
    commit(project)
    write(project / "code/other.py", text.replace("folder", "place"))
    code, out = rerun(capsys, project, "code/other.py")
    assert code == 0, out
    assert os.listdir(cache) == ["table.csv"]


def test_a_folder_a_script_locks_is_still_removed(project, capsys):
    text = TABLE + 'import os\nos.makedirs("output/locked/in")\nos.chmod("output/locked", 0)\n'
    write(project / "code/table.py", text)
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    assert rerun(capsys, project, "code/table.py")[0] in (0, 1)


def test_the_copies_have_a_commit_and_the_project_its_own_repository(project, capsys):
    text = 'import subprocess\nprint(subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True).stdout)\n'
    write(project / "code/other.py", text)
    commit(project)
    write(project / "code/other.py", text.replace("print(", "print(*[").replace(".stdout)", ".stdout])"))
    code, out = rerun(capsys, project, "code/other.py")
    assert code == 0, out
    shutil.rmtree(project / ".git")
    init_repo(project.parent)
    code, out = rerun(capsys, project, "code/other.py")
    assert code == 2 and "is not the top of its own git repository" in out


def test_a_write_outside_the_project_fails(project, capsys):
    outside = Path(__file__).with_name("written_by_a_test.txt")
    write(project / "code/table.py", TABLE + f'open("{outside}", "w").write("x")\n')
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, project, "code/table.py")
    assert code == 1 and "A script can write only inside the project" in out
    assert not outside.exists()


def test_there_is_no_network_unless_it_is_asked_for(project, capsys, monkeypatch):
    seen = []
    real = cleanup_copies.subprocess.Popen
    monkeypatch.setattr(cleanup_copies.subprocess, "Popen", lambda cmd, **k: seen.append(cmd) or real(cmd, **k))
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    rerun(capsys, project, "code/table.py")
    assert seen and all("--unshare-net" in cmd for cmd in seen if cmd[0] == "bwrap")
    seen.clear()
    rerun(capsys, project, "code/table.py", "--network")
    assert seen and not any("--unshare-net" in cmd for cmd in seen)


def test_a_python_package_runs_from_the_copy(tmp_path, capsys):
    p = make(tmp_path, {"pkg/python/src/shares/__init__.py": "def share(a, b):\n    return round(a / b, 2)\n",
                        "code/table.py": 'from shares import share\nopen("output/share.txt", "w").write(str(share(1, 3)))\n',
                        "code/run_all.py": 'run("code/table.py")\n'})
    text = (p / ".claude/research.yml").read_text()
    write(p / ".claude/research.yml", text.replace("packages: {}", 'packages: {python: "shares"}')
          .replace("[code/lib]", "[pkg/python/src/shares]"))
    commit(p)
    write(p / "output/share.txt", "0.33")
    write(p / "pkg/python/src/shares/__init__.py", "def share(a, b):\n    return round(a / b, 1)\n")
    code, out = rerun(capsys, p, "code/table.py")
    assert code == 1
    assert "the old code gives today's results: 1 compared\n" in out
    assert "  output/share.txt: DIFFERENT\n    line 1: 0.33\n      now: 0.3\n" in out


def test_an_interrupted_run_leaves_no_copy(project, temporary):
    write(project / "code/table.py", TABLE + "import time\ntime.sleep(600)\n")
    commit(project)
    write(project / "code/lib/rates.py", LIB.replace("smallest", "min_size"))
    env = {**os.environ, "TMPDIR": str(temporary)}
    proc = subprocess.Popen([sys.executable, cleanup.__file__, "rerun", "--project", str(project), "code/table.py"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    waited = time.monotonic() + 60
    while not list(temporary.glob("*/before/output/rates.tex")) and time.monotonic() < waited:
        time.sleep(0.1)
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 2 and "interrupted (SIGTERM)" in out


# -- R --------------------------------------------------------------------------------------------------------------------------------

R_LIB = '''make_rates <- function(d, smallest = 2) {
  d <- d[d$n >= smallest, ]
  if (nrow(d) == 0) stop("no group is large enough")
  d$rate <- round(d$events / d$n, 2)
  d
}
'''
R_TABLE = '''source("code/lib/rates.R")
d <- make_rates(read.csv("data/groups.csv"))
writeLines(paste(d$name, d$rate), "output/rates.txt")
saveRDS(lm(rate ~ n, d), "output/model.rds")
'''


@pytest.fixture
def r_project(tmp_path):
    p = make(tmp_path, {"code/lib/rates.R": R_LIB, "code/table.R": R_TABLE,
                        "code/run_all.R": 'for (f in "code/table.R") run(f)\n'}, languages="r")
    subprocess.run(["Rscript", "code/table.R"], cwd=p, check=True)
    return p


@R
def test_an_r_cleanup_is_compared_and_counted(r_project, capsys):
    write(r_project / "code/lib/rates.R", R_LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, r_project, "code/table.R")
    assert code == 0, out
    assert "  output/model.rds: the same\n  output/rates.txt: the same\n" in out
    write(r_project / "code/lib/rates.R", R_LIB.replace("no group", "not one group"))
    code, out = rerun(capsys, r_project, "code/table.R")
    assert code == 1
    assert '  code/lib/rates.R:3, in make_rates(): if (nrow(d) == 0) stop("not one group is large enough")\n' in out


@R
def test_an_r_default_that_no_call_uses_is_listed(r_project, capsys):
    write(r_project / "code/table.R", R_TABLE.replace('csv"))', 'csv"), 2)'))
    commit(r_project)
    write(r_project / "code/lib/rates.R", R_LIB.replace("smallest = 2", 'smallest = param("no_such_name")'))
    code, out = rerun(capsys, r_project, "code/table.R")
    assert code == 1
    assert 'in make_rates(): smallest = param ( "no_such_name" ), a default: ' in out


@R
def test_an_r_process_without_the_site_profile_counts(r_project, capsys):
    write(r_project / "code/other.R", 'source("code/lib/rates.R")\nprint(make_rates(read.csv("data/groups.csv")))\n')
    write(r_project / "code/table.R", 'cat(system2("Rscript", c("--no-site-file", "code/other.R"), stdout = TRUE), sep = "\\n")\n')
    commit(r_project)
    write(r_project / "code/lib/rates.R", R_LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, r_project, "code/table.R")
    assert code == 0, out


@pytest.mark.parametrize("before, after, line", [
    ("CUT = 5", "CUT = 6", "lib.rates.CUT"), ("CFG = {'cut': 5}", "CFG = {'cut': 6}", "lib.rates.CFG['cut']"),
    ("class Limits:\n    cut = 5", "class Limits:\n    cut = 6", "lib.rates.Limits.cut")])
def test_another_value_that_only_a_line_of_another_file_uses(project, capsys, before, after, line):
    """The file isn't changed, and the line that uses the value didn't run."""
    write(project / "code/lib/rates.py", LIB + f"\n\n{before}\n")
    write(project / "code/table.py", TABLE + f"import lib.rates\nif len(found) > 99:\n    print({line})\n")
    commit(project)
    write(project / "code/lib/rates.py", LIB + f"\n\n{after}\n")
    code, out = rerun(capsys, project, "code/table.py")
    assert "its value is given in another way, and no line that uses it ran" in out and f"print({line})" in out
    assert out.splitlines()[-1].startswith(("NOT PASSED", "FOR THE USER TO SEE"))
    test = f"import sys\nsys.path.insert(0, 'code')\nimport lib.rates\nprint({line} > 1)\n"
    write(project / "state/checks/cut.py", test)
    code, out = rerun(capsys, project, "code/table.py", "state/checks/cut.py")
    assert code == 0 and out.splitlines()[-1].startswith("PASSED"), out


@R
def test_another_value_that_only_a_line_of_another_r_file_uses(r_project, capsys):
    """The unchanged file is read once, and its marks count in both copies."""
    library = R_LIB + "floor_n <- 5\nprint(floor_n)\n"
    write(r_project / "code/lib/rates.R", library)
    write(r_project / "code/table.R", R_TABLE + "if (nrow(d) > 99) {\n  print(floor_n)\n}\n")
    commit(r_project)
    write(r_project / "code/lib/rates.R", library.replace("5", "6").replace("print(floor_n)", "print(floor_n > 1)"))
    code, out = rerun(capsys, r_project, "code/table.R", "--ignore-printed")
    assert "print(floor_n)" not in out                          # the library's own line uses it, and ran
    write(r_project / "code/lib/rates.R", library.replace("5", "6").replace("print(floor_n)\n", ""))
    code, out = rerun(capsys, r_project, "code/table.R", "--ignore-printed")
    assert code == 1 and "print(floor_n) (floor_n: its value is given in another way" in out


@R
def test_a_name_in_r_code_that_was_not_run_is_still_used(r_project, capsys):
    write(r_project / "code/other.R", 'source("code/lib/rates.R")\nx <- lapply(list(), make_rates)\n')
    write(r_project / "code/own.R", "make_rates <- 2\nprint(make_rates)\n")
    write(r_project / "code/run_all.R", 'for (f in c("code/table.R", "code/other.R", "code/own.R")) source(f)\n')
    commit(r_project)
    write(r_project / "code/lib/rates.R", R_LIB.replace("make_rates", "group_rates"))
    write(r_project / "code/table.R", R_TABLE.replace("make_rates", "group_rates"))
    code, out = rerun(capsys, r_project, "code/table.R")
    assert code == 1
    assert "lapply(list(), make_rates) (make_rates: the new code no longer defines it)\n" in out and "code/own.R:" not in out


@R
def test_r_workers_count(r_project, capsys):
    write(r_project / "code/table.R", 'library(parallel)\ncl <- makeCluster(2)\nx <- clusterEvalQ(cl, '
          'source("code/lib/rates.R"))\nd <- data.frame(name = "a", events = 1, n = 3)\n'
          "print(parLapply(cl, list(d, d), function(p) make_rates(p)$rate))\nstopCluster(cl)\n")
    commit(r_project)
    write(r_project / "code/lib/rates.R", R_LIB.replace("smallest", "min_size"))
    code, out = rerun(capsys, r_project, "code/table.R")
    assert code == 0, out


@R
def test_an_r_package_is_installed_from_each_copy(tmp_path, capsys):
    files = {"pkg/r/DESCRIPTION": "Package: shares\nVersion: 0.0.1\nTitle: Shares\nDescription: Shares.\nLicense: MIT\n",
             "pkg/r/NAMESPACE": "export(share)\n", "pkg/r/R/share.R": "share <- function(a, b) {\n  round(a / b, 2)\n}\n",
             "code/table.R": 'writeLines(format(shares::share(1, 3)), "output/share.txt")\n',
             "code/run_all.R": 'run("code/table.R")\n'}
    p = make(tmp_path, files, languages="r")
    text = (p / ".claude/research.yml").read_text()
    write(p / ".claude/research.yml", text.replace("packages: {}", 'packages: {r: "shares"}')
          .replace("[code/lib]", "[pkg/r/R]"))
    commit(p)
    write(p / "output/share.txt", "0.33\n")
    write(p / "pkg/r/R/share.R", "share <- function(part, whole) {\n  round(part / whole, 2)\n}\n")
    code, out = rerun(capsys, p, "code/table.R")
    assert code == 0, out
    write(p / "pkg/r/R/share.R", "share <- function(part, whole) {\n  round(part / whole, 1)\n}\n")
    code, out = rerun(capsys, p, "code/table.R")
    assert code == 1 and "line 1: 0.33\n      now: 0.3\n" in out
    write(p / "pkg/r/R/share.R", files["pkg/r/R/share.R"].replace("a / b, 2", "(a / b), 2"))
    write(p / "pkg/r/data-raw/make.R", 'writeLines(no_such_name, "x")\n')
    code, out = rerun(capsys, p, "code/table.R")
    assert "also changed, and not the paper's code, so not checked: pkg/r/data-raw/make.R\n" in out


# -- the comparison of two versions of a result ----------------------------------------------------------------------------------------

T = ("\\begin{table}\\caption{Rates, 1870--1880}\\label{tab:x1}\\begin{tabular}{lcc}\\toprule & (1) & (2)\\\\[2pt] "
     "North & 0.12\\sym{***} & 0.3\\\\ South & $-$0.5 & 1{,}200\\\\ \\end{tabular} \\footnotesize Notes: 250 groups."
     "\\end{table}\n")


def verdict(a, b):
    v = compared.tex(a.encode(), b.encode())
    return v.kind, v.detail


def test_a_table_in_another_layout_has_the_same_numbers():
    new = T.replace("\\sym{***}", "$^{***}$").replace("$-$0.5", "\\textbf{-0.5}").replace("\\toprule", "\\hline")
    assert verdict(T, new) == (compared.LAYOUT, [])
    swapped = T.replace("North", "X").replace("South", "North").replace("X", "South")
    assert verdict(T, swapped) == (compared.LAYOUT, ["label 1: North, now South", "label 2: South, now North"])
    assert verdict(T, T.replace("Notes: 250 groups.", "")) == (
        compared.LAYOUT, ["numbers in the old caption and notes that the new file lacks: 250"])
    assert verdict(T, T.replace("0.12\\sym{***}", "0.12\\sym{**}")) == (
        compared.DIFFERENT, ["number 3: 0.12***, now 0.12**"])
    assert verdict(T, T.replace("0.3", "$3^{2}$"))[0] == compared.DIFFERENT


def test_only_whole_line_comments_are_set_aside_in_tex():
    assert verdict("% by a.R\n0.12\n", "% by b.R\n0.12\n") == (compared.COMMENTS, [])
    assert verdict("0.12% note\n(0.03)\n", "0.12\n(0.03)\n")[0] == compared.DIFFERENT
    macro = "\\newcommand{\\rate}{0.12}% src=code/a.R:3\n"
    assert verdict(macro, macro.replace(":3", ":9")) == (compared.COMMENTS, [])
    assert verdict(macro, macro.replace("0.12", "0.13")) == (compared.DIFFERENT, ["\\rate: 0.12, now 0.13"])


def test_a_pdf_is_compared_without_its_dates(tmp_path):
    a, b, c = (tmp_path / f"{n}.pdf" for n in "abc")
    a.write_bytes(b"%PDF-1.4\n/CreationDate (D:20250101120000)\nx\n")
    b.write_bytes(b"%PDF-1.4\n/CreationDate (D:20250102120000)\nx\n")
    c.write_bytes(b"%PDF-1.4\n/CreationDate (D:20250102120000)\ny\n")
    assert compared.judge("a.pdf", a, b).kind == compared.SAME
    assert compared.judge("a.pdf", a, c).kind == compared.DIFFERENT


def test_a_byte_that_is_not_utf8_counts():
    a, b = (f"Caf{c} & 0.5\\\\\n".encode("latin-1") for c in "éè")
    assert compared.tex(a, b).kind == compared.DIFFERENT
    inside = [b"\\begin{tabular}{lc}" + x + b"\\end{tabular}" for x in (a, b)]
    assert compared.tex(*inside).detail[0].startswith("label 1: ")


def test_a_command_or_a_siunitx_setting_that_changes_a_printed_number_counts():
    table = "\\newcommand{\\x}{5}\n\\begin{tabular}{lS[table-format=1.2,round-precision=2]}a & 0.55\\\\ b & \\x\\\\\\end{tabular}\n"
    assert verdict(table, table.replace("{5}", "{6}")) == (compared.DIFFERENT, ["\\x: 5, now 6"])
    kind, detail = verdict(table, table.replace("round-precision=2", "round-precision=1"))
    assert kind == compared.DIFFERENT
    assert detail[1:] == ["number 1, 0.55: round-precision=2, now round-precision=1",
                          "number 2, \\x: round-precision=2, now round-precision=1"][:len(detail) - 1]
    assert verdict(table, table.replace("table-format=1.2", "table-format=2.2"))[0] == compared.LAYOUT
    one = "\\begin{tabular}{lc}a & \\num[round-precision=1]{0.55}\\\\\\end{tabular}\n"
    assert verdict(one, one.replace("=1]", "=2]"))[0] == compared.DIFFERENT
    assert verdict(one, one.replace("round-precision=1", "round-precision = 1, color=blue")) == (compared.LAYOUT, [])
    # Two columns: one loses its setting, or the two trade theirs; a number in braces isn't rounded.
    two = "\\begin{tabular}{S[round-precision=1]S[round-precision=1]}0.55 & 0.66\\\\\\end{tabular}\n"
    assert verdict(two, two.replace("]S[round-precision=1]", "]S"))[0] == compared.DIFFERENT
    assert verdict(two, two.replace("S[round-precision=1]S[round-precision=1]", "*{2}{S[round-precision=1]}"))[0] \
        == compared.LAYOUT
    trade = two.replace("=1]S", "=2]S")
    assert verdict(trade, two.replace("=1]}", "=2]}"))[0] == compared.DIFFERENT
    assert verdict(two, two.replace("0.66", "{0.66}"))[0] == compared.DIFFERENT
    setup = "\\sisetup{round-mode=places}\n" + one
    assert verdict(setup, one)[0] == compared.DIFFERENT
