"""The scaffold and formatting (code rules spec §4): new and add-language write the formatters' settings, add-format
turns the check on in an existing project, and the copying commands lay out their copies by the project's settings
where the check is on. The real pinned Air and ruff."""
import subprocess

import pytest

import code_format
import lint_code
import scaffold
from build_fixture import CONFIG, git, init_repo, minimal_project, write
from kitlib import PLUGIN_ROOT, KitError
from scaffold import cmd_add_format, cmd_add_language, cmd_add_loader, cmd_add_params, cmd_new

AIR, RUFF = code_format.TOOLS["r"].text, code_format.TOOLS["python"].text
OWN_AIR = "[format]\nindent-width = 4\n"           # a project's own layout, so a copy laid out by it differs
OWN_RUFF = "indent-width = 2\n"
TEMPLATES = PLUGIN_ROOT / "templates"


def tracked(p):
    return set(git(p, "ls-files").splitlines())


def code_files(p):
    return sorted(rel for rel in tracked(p) if rel.endswith((".R", ".py")) and not rel.startswith("renv/"))


def last_commit_files(p):
    return sorted(git(p, "show", "--name-only", "--format=", "HEAD").split())


def missing_formatters(monkeypatch, tmp_path):
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none")


# -- new and add-language ---------------------------------------------------------------------------------------------

def test_new_writes_the_settings_and_formats_its_copies(tmp_path):
    p = cmd_new("demo", tmp_path, ["r", "python"], {"r": None, "python": None})
    assert (p / "air.toml").read_text() == AIR and (p / "ruff.toml").read_text() == RUFF
    assert {"air.toml", "ruff.toml"} <= tracked(p)
    assert len(git(p, "log", "--oneline").splitlines()) == 1             # the first commit passed the check
    for rel in code_files(p):
        assert code_format.is_formatted(p, rel, (p / rel).read_text()) is True, rel


def test_new_writes_the_settings_of_its_languages_only(tmp_path):
    p = cmd_new("demo", tmp_path, ["python"])
    assert (p / "ruff.toml").is_file() and not (p / "air.toml").exists()


def test_new_refuses_before_creating_anything_without_a_formatter(tmp_path, monkeypatch):
    missing_formatters(monkeypatch, tmp_path)
    with pytest.raises(KitError, match=r"has no air \(air-formatter 0\.13\.0\); run kit setup"):
        cmd_new("demo", tmp_path, ["r"])
    assert list(tmp_path.iterdir()) == []


def test_the_check_runs_in_a_new_project_from_its_first_commit(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    write(p / "analysis" / "a.R", "# Reads the panel.\nx<-1\n")
    git(p, "add", "analysis/a.R")
    r = subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "a"], capture_output=True, text=True)
    assert r.returncode != 0 and "analysis/a.R:1: not formatted: run kit format analysis/a.R" in r.stdout + r.stderr


def test_add_language_writes_its_settings_and_commits_them(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_add_language("python", p)
    assert "ruff.toml" in last_commit_files(p) and (p / "ruff.toml").read_text() == RUFF
    assert not git(p, "status", "--porcelain", "--untracked-files=no").strip()
    for rel in code_files(p):
        assert code_format.is_formatted(p, rel, (p / rel).read_text()) is True, rel


def test_add_language_keeps_a_projects_own_settings_and_lays_out_its_copies_by_them(tmp_path):
    p = cmd_new("demo", tmp_path, ["python"])
    write(p / ".air.toml", OWN_AIR)
    git(p, "add", ".air.toml")
    git(p, "commit", "-q", "-m", "own layout")
    cmd_add_language("r", p)
    assert not (p / "air.toml").exists() and "air.toml" not in last_commit_files(p)
    reader = (p / "analysis" / "params.R").read_text()
    assert "\n    parse_value <- function(v) {" in reader                   # four spaces, the project's indent
    assert code_format.is_formatted(p, "analysis/params.R", reader) is True


def test_add_language_refuses_before_changing_anything_without_its_formatter(tmp_path, monkeypatch):
    p = cmd_new("demo", tmp_path, ["r"])
    head = git(p, "rev-parse", "HEAD")
    missing_formatters(monkeypatch, tmp_path)
    with pytest.raises(KitError, match=r"has no ruff \(ruff 0\.17\.8\); run kit setup"):
        cmd_add_language("python", p)
    assert git(p, "rev-parse", "HEAD") == head and not (p / "ruff.toml").exists()
    assert not git(p, "status", "--porcelain").strip()


# -- add-format -------------------------------------------------------------------------------------------------------

def old_project(tmp_path, extra=()):
    """A project made before the formatting check: no settings, and an old file that isn't formatted."""
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", "languages: [r, python]"))
    write(p / "analysis" / "params.yml", "# Parameters (research-kit).\n")
    write(p / "analysis" / "old.R", "# Reads the panel.\nx<-1\n")
    for rel, text in extra:
        write(p / rel, text)
    init_repo(p)
    return p


def test_add_format_turns_the_check_on_in_an_existing_project(tmp_path, capsys):
    p = old_project(tmp_path)
    assert cmd_add_format(p) == ["air.toml", "ruff.toml"]
    assert last_commit_files(p) == ["air.toml", "ruff.toml"]
    assert (p / "air.toml").read_text() == AIR and (p / "ruff.toml").read_text() == RUFF
    assert (p / "analysis" / "old.R").read_text() == "# Reads the panel.\nx<-1\n"     # formats nothing
    assert "add-format: committed air.toml, ruff.toml" in capsys.readouterr().out
    write(p / "analysis" / "new.R", "# Reads the panel.\ny<-1\n")
    git(p, "add", "analysis/new.R")
    assert lint_code.main(["--project", str(p), "--precommit"]) == 1
    assert "analysis/new.R:1: not formatted" in capsys.readouterr().out
    git(p, "reset", "-q")
    assert cmd_add_format(p) == []
    assert "add-format: the formatting check is already on" in capsys.readouterr().out


def test_add_format_keeps_a_projects_own_settings(tmp_path):
    p = old_project(tmp_path, [("pyproject.toml", "[project]\nname = 'x'\n\n[tool.ruff]\nline-length = 99\n")])
    assert cmd_add_format(p) == ["air.toml"]
    assert not (p / "ruff.toml").exists()


def test_add_format_commits_only_its_files(tmp_path):
    p = old_project(tmp_path)
    write(p / "analysis" / "old.R", "# Reads the panel.\nx <- 1\n")
    git(p, "add", "analysis/old.R")
    cmd_add_format(p)
    assert last_commit_files(p) == ["air.toml", "ruff.toml"]
    assert git(p, "diff", "--cached", "--name-only").split() == ["analysis/old.R"]


def test_add_format_refuses_without_the_formatters(tmp_path, monkeypatch):
    p = old_project(tmp_path)
    missing_formatters(monkeypatch, tmp_path)
    with pytest.raises(KitError, match="run kit setup"):
        cmd_add_format(p)
    assert not (p / "air.toml").exists() and not (p / "ruff.toml").exists()


def test_add_format_from_the_command_line(tmp_path, capsys):
    p = old_project(tmp_path)
    assert scaffold.main(["add-format", "--project", str(p)]) == 0
    assert (p / "air.toml").is_file()


# -- the copying commands ---------------------------------------------------------------------------------------------

def own_layout_project(tmp_path):
    """A project with its own layout for both languages, a library folder for each, and the parameter files."""
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", "languages: [r, python]")
                        + "library: [analysis/R, analysis/py]\n")
    write(p / "air.toml", OWN_AIR)
    write(p / "ruff.toml", OWN_RUFF)
    write(p / "analysis" / "R" / "lib.R", "# Loads.\nload <- function() 1\n")
    write(p / "analysis" / "py" / "lib.py", '"""Loads."""\n')
    init_repo(p)
    return p


def test_add_params_lays_out_the_readers_by_the_projects_settings(tmp_path, capsys):
    p = own_layout_project(tmp_path)
    cmd_add_params(p)
    for rel in ("analysis/params.R", "analysis/params.py"):
        text = (p / rel).read_text()
        assert code_format.is_formatted(p, rel, text) is True
        assert text != (TEMPLATES / "params" / rel.split("/")[-1]).read_text()
    capsys.readouterr()
    assert cmd_add_params(p) == []                                     # the laid-out copy is current
    assert "updated the kit's reader" not in capsys.readouterr().out


def test_add_loader_lays_out_its_copy_and_a_rerun_finds_it_current(tmp_path, capsys):
    p = own_layout_project(tmp_path)
    assert cmd_add_loader("analysis/R", p) == "analysis/R/load.R"
    text = (p / "analysis" / "R" / "load.R").read_text()
    assert "\n    here <- NULL" in text and code_format.is_formatted(p, "analysis/R/load.R", text) is True
    assert cmd_add_loader("analysis/R", p) is None
    assert "add-loader: analysis/R/load.R is current" in capsys.readouterr().out


def test_add_tables_lays_out_its_copy_and_a_rerun_finds_it_current(tmp_path, capsys):
    from tables_add import cmd_add_tables
    p = own_layout_project(tmp_path)
    write(p / "analysis" / "params.yml", "# Parameters (research-kit).\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "params")
    for lang, rel in (("r", "analysis/R/tex_tables.R"), ("python", "analysis/py/tex_tables.py")):
        cmd_add_tables(lang, p, no_stars=lang == "r")
        text = (p / rel).read_text()
        assert code_format.is_formatted(p, rel, text) is True
        assert text != (TEMPLATES / "tables" / rel.split("/")[-1]).read_text()
        capsys.readouterr()
        assert cmd_add_tables(lang, p) == []
        assert f"add-tables: {rel} is current" in capsys.readouterr().out


def test_add_numbers_lays_out_the_emitters(tmp_path, capsys):
    from numbers_add import cmd_add_numbers
    p = own_layout_project(tmp_path)
    write(p / "analysis" / "params.yml", "# Parameters (research-kit).\n")
    for lang in ("r", "python"):
        rel = scaffold.SCRIPTS_OF[lang]
        write(p / rel, (TEMPLATES / "lang" / lang / rel).read_text())
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "numbers scripts")
    cmd_add_numbers(p)
    for rel in scaffold.EMITTERS.values():
        assert code_format.is_formatted(p, rel, (p / rel).read_text()) is True
    capsys.readouterr()
    assert cmd_add_numbers(p) == []
    assert "kept" not in capsys.readouterr().out


def test_add_package_lays_out_its_copies(tmp_path, monkeypatch):
    p = cmd_new("demo", tmp_path, ["r", "python"])
    seen = []
    real = code_format.as_copied
    monkeypatch.setattr(code_format, "as_copied", lambda project, rel, text: seen.append(rel) or real(project, rel,
                                                                                                         text))
    scaffold.cmd_add_package("python", p)
    scaffold.cmd_add_package("r", p)
    assert {"pkg/python/src/demo/__init__.py", "pkg/r/tests/testthat.R"} <= set(seen)


def test_without_the_switch_a_copy_is_the_kits_file(tmp_path):
    p = minimal_project(tmp_path, CONFIG + "library: [analysis/R]\n")
    write(p / "analysis" / "R" / "lib.R", "# Loads.\nload <- function() 1\n")
    init_repo(p)
    cmd_add_loader("analysis/R", p)
    assert (p / "analysis" / "R" / "load.R").read_bytes() == (TEMPLATES / "lib" / "load.R").read_bytes()
