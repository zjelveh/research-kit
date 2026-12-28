"""The formatting check (code rules spec §4, §3 "a formatting-only change adds no lines", §6), with the real pinned Air
and ruff: new files, files kept formatted, old unformatted files left alone, a file unparsable at HEAD, nested
settings, a missing formatter, a project's own settings, the switch, merges, moved files and the backlog."""
import shutil

import pytest

import code_format
import lint_code
from build_fixture import CONFIG, git, minimal_project, write

AIR = code_format.TOOLS["r"].text
RUFF = code_format.TOOLS["python"].text
R_OK = "# Reads the panel.\nx <- c(1, 2)\n"
R_BAD = "# Reads the panel.\nx<-c(1,2)\n"
PY_OK = '"""Reads the panel."""\n\nx = [1, 2]\n'
PY_BAD = '"""Reads the panel."""\n\nx=[1,2]\n'
FOUR = "# Reads the panel.\nif (x) {\n    y <- 1\n}\n"                    # formatted with an indent of 4
PARAMS = "# Parameters (research-kit).\n\n# Smallest group the tables report.\nmin_group_size: 20\n"


def make(tmp_path, settings=True):
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", "languages: [r, python]"))
    write(p / "analysis" / "params.yml", PARAMS)
    write(p / "analysis" / "explore" / "params.yml", "# Parameters (research-kit).\n")
    if settings:
        write(p / "air.toml", AIR)
        write(p / "ruff.toml", RUFF)
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


@pytest.fixture
def project(tmp_path):
    return make(tmp_path)


def stage(p, rel, text):
    write(p / rel, text)
    git(p, "add", "--", rel)


def commit(p, rel, text, message="edit"):
    stage(p, rel, text)
    git(p, "commit", "-q", "-m", message)


def gate(p, capsys):
    code = lint_code.main(["--project", str(p), "--precommit"])
    return code, capsys.readouterr().out


def refused(rel):
    return f"{rel}:1: not formatted: run kit format {rel}, then stage the file again"


# -- the module ------------------------------------------------------------------------------------------------------

def test_the_settings_files_are_the_switch(tmp_path):
    p = tmp_path / "p"
    p.mkdir()
    assert not code_format.has_settings(p, "r") and not code_format.has_settings(p, "python")
    write(p / ".air.toml", AIR)
    write(p / "pyproject.toml", "[project]\nname = 'x'\n")                # no [tool.ruff]: ruff ignores it
    assert code_format.has_settings(p, "r") and not code_format.has_settings(p, "python")
    write(p / "pyproject.toml", "[project]\nname = 'x'\n\n[tool.ruff]\nline-length = 100\n")
    assert code_format.has_settings(p, "python")
    write(p / "sub" / "ruff.toml", RUFF)                                   # only the top folder counts
    (p / "pyproject.toml").unlink()
    assert not code_format.has_settings(p, "python")


def test_a_text_is_checked_and_formatted_as_the_file_at_its_path(tmp_path):
    p = tmp_path / "p"
    write(p / "air.toml", AIR)
    write(p / "sub" / "air.toml", "[format]\nindent-width = 4\n")
    four = "# Adds one.\nf <- function(x) {\n    x + 1\n}\n"
    assert code_format.is_formatted(p, "sub/f.R", four) is True
    assert code_format.is_formatted(p, "f.R", four) is False
    assert code_format.formatted(p, "f.R", four) == four.replace("    x", "  x")
    assert code_format.is_formatted(p, "f.R", "x <- c(1,\n") is None
    assert code_format.formatted(p, "a.py", "x = (\n") is None
    assert code_format.is_formatted(p, "a.py", PY_BAD) is False and code_format.formatted(p, "a.py", PY_BAD) == PY_OK


def test_a_broken_settings_file_is_an_error_not_unparsable_code(tmp_path):
    p = tmp_path / "p"
    write(p / "ruff.toml", 'line-length = "wide"\n')
    with pytest.raises(code_format.KitError, match="ruff failed on a.py"):
        code_format.is_formatted(p, "a.py", PY_OK)


def test_a_missing_or_other_version_of_a_formatter_is_named(tmp_path, monkeypatch):
    assert code_format.problem("r") is None and code_format.problem("python") is None
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none")
    assert code_format.problem("r") == "the kit's environment has no air (air-formatter 0.13.0)"
    monkeypatch.undo()
    monkeypatch.setattr(code_format.importlib.metadata, "version", lambda name: "0.1.0")
    assert code_format.problem("python") == "the kit's environment has ruff 0.1.0, not the pinned 0.17.8"
    with pytest.raises(code_format.KitError, match="not the pinned 0.17.8; run kit setup"):
        code_format.need("python")


def test_a_copy_takes_the_projects_layout_only_where_the_switch_is_on(tmp_path):
    p = tmp_path / "p"
    p.mkdir()
    assert code_format.as_copied(p, "a.R", R_BAD) == R_BAD
    write(p / "air.toml", "[format]\nindent-width = 4\n")
    assert code_format.as_copied(p, "f.R", "f <- function(x) {\n  x\n}\n") == "f <- function(x) {\n    x\n}\n"
    assert code_format.as_copied(p, "a.py", PY_BAD) == PY_BAD


# -- the check at commit ---------------------------------------------------------------------------------------------

def test_a_new_file_must_be_formatted(project, capsys):
    stage(project, "analysis/a.R", R_BAD)
    stage(project, "analysis/b.py", PY_BAD)
    code, out = gate(project, capsys)
    assert code == 1
    assert out.splitlines() == [refused("analysis/a.R"), refused("analysis/b.py")]
    stage(project, "analysis/a.R", R_OK)
    stage(project, "analysis/b.py", PY_OK)
    assert gate(project, capsys) == (0, "")


def test_the_refusal_says_to_run_kit_format_and_stage_again(project, capsys):
    stage(project, "analysis/my run.R", R_BAD)
    _, out = gate(project, capsys)
    assert "analysis/my run.R:1: not formatted: run kit format 'analysis/my run.R', then stage the file again" in out


def test_a_formatted_file_stays_formatted(project, capsys):
    commit(project, "analysis/a.R", R_OK)
    stage(project, "analysis/a.R", R_OK + "y<-x\n")
    assert gate(project, capsys) == (1, refused("analysis/a.R") + "\n")
    stage(project, "analysis/a.R", R_OK + "y <- x\n")
    assert gate(project, capsys) == (0, "")


def test_an_old_unformatted_file_is_left_alone(project, capsys):
    commit(project, "analysis/a.R", R_BAD)
    commit(project, "analysis/b.py", PY_BAD)
    stage(project, "analysis/a.R", R_BAD + "y<-x\n")
    stage(project, "analysis/b.py", PY_BAD + "y=x\n")
    assert gate(project, capsys) == (0, "")


def test_a_file_unparsable_at_head_counts_as_not_formatted_before(project, capsys):
    commit(project, "analysis/a.R", "# Reads the panel.\nx <- c(1,\n")
    commit(project, "analysis/b.py", '"""Reads the panel."""\n\nx = (\n')
    stage(project, "analysis/a.R", R_BAD)
    stage(project, "analysis/b.py", PY_BAD)
    assert gate(project, capsys) == (0, "")


def test_a_new_r_file_that_air_cannot_parse_is_refused(project, capsys):
    stage(project, "analysis/a.R", "# Reads the panel.\nx <- c(1,\n")
    code, out = gate(project, capsys)
    assert code == 1
    assert "analysis/a.R:1: not formatted: Air can't parse it; fix the R, then run kit format analysis/a.R" in out


@pytest.mark.parametrize("head", [R_BAD, "# Reads the panel.\nx <- c(1,\n"])
def test_a_changed_r_file_that_air_cannot_parse_is_refused_whatever_it_was(project, capsys, head):
    commit(project, "analysis/a.R", head)
    stage(project, "analysis/a.R", "# Reads the panel.\nx <- c(1, 2,\n")
    code, out = gate(project, capsys)
    assert code == 1
    assert "analysis/a.R:1: not formatted: Air can't parse it; fix the R, then run kit format analysis/a.R" in out


def test_a_formatting_commit_counts_only_lines_it_changes(tmp_path, monkeypatch):
    """A line kept from the parent counts as kept, even where the formatter's version of the parent differs there."""
    p = tmp_path / "p"
    p.mkdir()
    head, now = "# Reads.\nb\nc\n", "# Reads.\nb\nc\nd\n"
    monkeypatch.setattr(code_format, "problem", lambda lang: None)
    monkeypatch.setattr(code_format, "is_formatted", lambda project, rel, text: text == now)
    monkeypatch.setattr(code_format, "formatted", lambda project, rel, text: "# Reads.\nB\nc\n")
    fmt = lint_code.Formatting(p, staged=True)
    assert fmt.check("analysis/a.R", now, [("analysis/a.R", head, {4})]) == ([], [{4}])


def test_nested_settings_govern_the_files_under_them(project, capsys):
    write(project / "analysis" / "sub" / "air.toml", "[format]\nindent-width = 4\n")
    four = FOUR
    stage(project, "analysis/sub/f.R", four)
    stage(project, "analysis/g.R", four)
    assert gate(project, capsys) == (1, refused("analysis/g.R") + "\n")


def test_a_projects_own_settings_are_used(tmp_path, capsys):
    p = make(tmp_path, settings=False)
    write(p / ".air.toml", "[format]\nindent-width = 4\n")
    write(p / "pyproject.toml", "[project]\nname = 'x'\n\n[tool.ruff]\nindent-width = 2\n")
    commit(p, ".air.toml", (p / ".air.toml").read_text())
    commit(p, "pyproject.toml", (p / "pyproject.toml").read_text())
    stage(p, "analysis/f.R", FOUR)
    stage(p, "analysis/g.py", '"""Reads the panel."""\n\nif x:\n  y = 1\n')
    assert gate(p, capsys) == (0, "")
    stage(p, "analysis/g.py", '"""Reads the panel."""\n\nif x:\n    y = 1\n')
    assert gate(p, capsys) == (1, refused("analysis/g.py") + "\n")


def test_without_the_settings_files_there_is_no_check(tmp_path, capsys):
    p = make(tmp_path, settings=False)
    stage(p, "analysis/a.R", R_BAD)
    stage(p, "analysis/b.py", PY_BAD)
    assert gate(p, capsys) == (0, "")


def test_tests_and_archived_code_are_not_checked(project, capsys):
    stage(project, "analysis/tests/test_a.py", "x=1\n")
    stage(project, "analysis/archive/old.py", "x=1\n")
    assert gate(project, capsys) == (0, "")


def test_a_missing_formatter_refuses_and_names_kit_setup(project, capsys, monkeypatch, tmp_path):
    real = code_format.executable
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none" if lang == "r" else real(lang))
    stage(project, "analysis/a.R", R_OK)
    stage(project, "analysis/b.R", R_OK)
    stage(project, "analysis/c.py", PY_BAD)
    code, out = gate(project, capsys)
    assert code == 1
    assert out.splitlines() == [
        "analysis/a.R:1: formatting not checked: the kit's environment has no air (air-formatter 0.13.0); run kit "
        "setup", refused("analysis/c.py")]


def test_the_remedy_for_a_missing_formatter_names_kit_setup(project, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none")
    stage(project, "analysis/a.R", R_OK)
    lint_code.main(["--project", str(project), "--precommit"])
    assert "Where formatting is not checked, run kit setup: it installs the formatters the kit pins." in \
        capsys.readouterr().err


def test_the_remedy_explains_formatting(project, capsys):
    stage(project, "analysis/a.R", R_BAD)
    lint_code.main(["--project", str(project), "--precommit"])
    err = capsys.readouterr().err
    assert "run kit format <file>, which lays it out by the project's settings, then stage the file again" in err


# -- a formatting-only change adds no lines (§3) ----------------------------------------------------------------------

OLD_R = "# Reads the panel.\n# Previously the mean.\ny<-x[x>30]\n"
OLD_PY = '"""Reads the panel."""\n\n# Previously the mean.\ny=x[x>30]\n'


def test_a_formatting_only_commit_adds_no_lines(project, capsys):
    commit(project, "analysis/a.R", OLD_R)
    commit(project, "analysis/b.py", OLD_PY)
    stage(project, "analysis/a.R", OLD_R.replace("y<-x[x>30]", "y <- x[x > 30]"))
    stage(project, "analysis/b.py", OLD_PY.replace("y=x[x>30]", "y = x[x > 30]"))
    assert gate(project, capsys) == (0, "")


def test_a_first_formatting_commit_with_an_edit_is_checked_on_the_edit(project, capsys):
    commit(project, "analysis/a.R", OLD_R)
    stage(project, "analysis/a.R", OLD_R.replace("y<-x[x>30]", "y <- x[x > 30]") + "z <- y[y > 40]\n")
    code, out = gate(project, capsys)
    assert code == 1 and out.splitlines() == ["analysis/a.R:4: typed number 40"]


def test_a_partly_formatted_file_counts_its_lines_as_before(project, capsys):
    commit(project, "analysis/a.R", OLD_R + "w<-1\n")
    stage(project, "analysis/a.R", OLD_R.replace("y<-x[x>30]", "y <- x[x > 30]") + "w<-1\n")
    code, out = gate(project, capsys)
    assert code == 1 and out.splitlines() == ["analysis/a.R:3: typed number 30"]


# -- merges and moved files -------------------------------------------------------------------------------------------

def merge_ours(p, branch):
    """A merge in progress whose tree is HEAD's, so the test stages the result it wants."""
    git(p, "merge", "-q", "--no-commit", "--no-ff", "-s", "ours", branch)


def test_a_merge_checks_files_that_differ_from_both_parents(project, capsys):
    commit(project, "analysis/q.R", R_BAD)
    git(project, "checkout", "-q", "-b", "side")
    commit(project, "analysis/q.R", R_OK)                              # formatted on one side only
    commit(project, "analysis/n.R", R_BAD, "new on the side, unformatted")
    git(project, "checkout", "-q", "main")
    commit(project, "analysis/q.R", R_BAD + "y<-x\n")
    merge_ours(project, "side")
    git(project, "checkout", "side", "--", "analysis/n.R")              # as the side has it: not checked
    stage(project, "analysis/q.R", R_BAD + "z<-x\n")                    # differs from both, formatted in one
    assert gate(project, capsys) == (1, refused("analysis/q.R") + "\n")
    stage(project, "analysis/q.R", R_OK + "z <- x\n")
    assert gate(project, capsys) == (0, "")


def test_a_merge_leaves_a_file_unformatted_in_both_parents_alone(project, capsys):
    commit(project, "analysis/q.R", R_BAD)
    git(project, "checkout", "-q", "-b", "side")
    commit(project, "analysis/q.R", R_BAD + "a<-1\n")
    git(project, "checkout", "-q", "main")
    merge_ours(project, "side")
    stage(project, "analysis/q.R", R_BAD + "a<-1\nb<-1\n")
    assert gate(project, capsys) == (0, "")


def test_a_moved_file_is_read_at_its_old_path(project, capsys):
    write(project / "analysis" / "sub" / "air.toml", "[format]\nindent-width = 4\n")
    four = FOUR
    commit(project, "analysis/sub/f.R", four)                           # formatted where it was
    git(project, "mv", "analysis/sub/f.R", "analysis/f.R")
    assert gate(project, capsys) == (1, refused("analysis/f.R") + "\n")  # not formatted where it is now
    commit(project, "analysis/f.R", four.replace("    y", "  y"))
    git(project, "mv", "analysis/f.R", "analysis/g.R")
    assert gate(project, capsys) == (0, "")


# -- the --files check and the backlog --------------------------------------------------------------------------------

def test_the_files_check_reports_formatting_without_staging(project, capsys):
    write(project / "analysis" / "a.R", R_BAD)
    assert lint_code.main(["--project", str(project), "--files", "analysis/a.R"]) == 1
    assert "analysis/a.R:1: not formatted: run kit format analysis/a.R\n" in capsys.readouterr().out
    commit(project, "analysis/b.R", R_BAD)
    write(project / "analysis" / "b.R", R_BAD + "y<-1\n")
    assert lint_code.main(["--project", str(project), "--files", "analysis/b.R"]) == 0
    capsys.readouterr()
    lint_code.main(["--project", str(project), "--all", "analysis/b.R"])
    assert "analysis/b.R:1: not formatted: run kit format analysis/b.R" in capsys.readouterr().out


def test_the_backlog_counts_files_not_formatted(project):
    commit(project, "analysis/a.R", R_BAD)
    commit(project, "analysis/b.R", R_OK)
    commit(project, "analysis/c.py", PY_BAD)
    head = lint_code.backlog(project).splitlines()[0]
    assert "not formatted 2" in head and "formatting not counted" not in head


def test_the_backlog_says_when_formatting_is_not_counted(tmp_path, monkeypatch):
    p = make(tmp_path)
    commit(p, "analysis/a.R", R_BAD)
    real = code_format.executable
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none" if lang == "r" else real(lang))
    head = lint_code.backlog(p).splitlines()[0]
    assert head.endswith("; formatting not counted for R: run kit setup") and "not formatted" not in head
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none")
    assert lint_code.backlog(p).splitlines()[0].endswith("; formatting not counted: run kit setup")
    monkeypatch.undo()
    (p / "ruff.toml").unlink()
    assert lint_code.backlog(p).splitlines()[0].endswith(
        "; formatting not counted for Python: scaffold.py add-format turns the check on, when the user says so")


def test_the_real_tools_are_the_pinned_ones():
    assert shutil.which(str(code_format.executable("r"))) and shutil.which(str(code_format.executable("python")))
    assert code_format.pins()["air-formatter"] == "0.13.0" and code_format.pins()["ruff"] == "0.17.8"
