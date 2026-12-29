"""scaffold.py add-tables (table writer spec; plain tables spec, section 6): where the two table files go, the settings
it appends, its refusals, a project's older or edited writer, the commit under the project's own commit check, and both
files passing the code gate where they are added."""
import ast
import re
import shutil
import subprocess
import sys

import pytest

import code_format
import code_map
import kit_params
import lint_code
import near_copy
import tables_add
from build_fixture import CONFIG, git, init_repo, minimal_project, write
from kitlib import PLUGIN_ROOT, KitError, personal_dir
from scaffold import install_hook, main
from tables_add import PLAIN_TABLE_SETTINGS, TABLE_SETTINGS, WRITER_FUNCTIONS, cmd_add_tables

TEMPLATES = PLUGIN_ROOT / "templates" / "tables"
WRITER = {lang: (TEMPLATES / name).read_text(encoding="utf-8")
          for lang, name in (("r", "tex_tables.R"), ("python", "tex_tables.py"))}
PLAIN = {lang: (TEMPLATES / name).read_text(encoding="utf-8")
         for lang, name in (("r", "plain_tables.R"), ("python", "plain_tables.py"))}
HEADER = "# The pipeline's parameters (research-kit).\n\n"
PARAMS = HEADER + "# The cleaned panel.\nanalysis_data: 'data/clean/panel.csv'\n"
ECON = "*:0.1,**:0.05,***:0.01"


def project(tmp_path, config=CONFIG + "library: [analysis/R]\n", files=None):
    p = minimal_project(tmp_path, config)
    write(p / "analysis" / "params.yml", PARAMS)
    for rel, text in (files if files is not None else {"analysis/R/lib.R": "load <- function() 1\n"}).items():
        write(p / rel, text)
    init_repo(p)
    return p


def entries(p):
    found, problems = kit_params.read_file(p / "analysis" / "params.yml")
    assert not problems, problems
    return {n: v for n, (v, _, _) in found.items()}


def refuse_commits(p):
    """A pre-commit hook that refuses every commit."""
    hook = p / ".git" / "hooks" / "pre-commit"
    write(hook, "#!/bin/sh\necho 'code gate: 1 finding' >&2\nexit 1\n")
    hook.chmod(0o755)


def python_config(extra="library: [analysis/lib]\n"):
    return CONFIG.replace("languages: [r]", "languages: [python]") + extra


def project_with_writer(tmp_path, lang, writer):
    """A project from before the plain tables file: this table writer and the 20 older settings, committed.
    Returns it with the paths of the writer and of the plain_tables file it lacks."""
    folder, suffix = {"r": ("analysis/R", ".R"), "python": ("analysis/lib", ".py")}[lang]
    files = {f"{folder}/lib{suffix}": "# The paper's library.\n", f"{folder}/tex_tables{suffix}": writer}
    p = project(tmp_path, python_config() if lang == "python" else CONFIG + "library: [analysis/R]\n", files)
    effect = tables_add.style_in_effect() | tables_add.parse_stars(ECON)
    write(p / "analysis" / "params.yml",
          PARAMS + "".join(f"\n# {n}.\n{n}: {effect[n][0]}\n" for n in TABLE_SETTINGS))
    git(p, "commit", "-q", "-am", "the older table settings")
    return p, f"{folder}/tex_tables{suffix}", f"{folder}/plain_tables{suffix}"


def committed(p):
    return sorted(git(p, "show", "--name-only", "--format=", "HEAD").split())


def clean(p):
    return git(p, "status", "--porcelain").strip() == ""


# --- what it writes ---------------------------------------------------------------------------------------------------
def test_an_r_folder_gets_the_writer_and_every_setting_in_one_commit(tmp_path, capsys):
    p = project(tmp_path)
    both = ["analysis/R/tex_tables.R", "analysis/R/plain_tables.R"]
    assert cmd_add_tables("r", p, stars=ECON) == [*both, "analysis/params.yml"]
    for rel in both:
        assert (p / rel).read_bytes() == (TEMPLATES / rel.rsplit("/", 1)[1]).read_bytes()
    assert committed(p) == sorted([*both, "analysis/params.yml"]) and clean(p)
    assert git(p, "log", "-1", "--format=%s").strip() == \
        "Add the kit's table files and their settings: tex_tables.R, plain_tables.R (research-kit)"
    e = entries(p)
    assert set(TABLE_SETTINGS + PLAIN_TABLE_SETTINGS) <= set(e) and e["analysis_data"] == "data/clean/panel.csv"
    assert e["table_numbers_folder"] == "analysis/table_numbers" and e["table_row_gap"] == ""
    assert e["table_star_thresholds"] == [0.1, 0.05, 0.01] and e["table_star_markers"] == ["*", "**", "***"]
    assert e["table_notes_lead"] == "\\textit{Notes:}" and e["table_se_brackets"] == ["(", ")"]
    text = (p / "analysis" / "params.yml").read_text()
    assert "\n\n# The paper's table style, read with plain_table_style(param, param_path)" in text
    assert "# p-value thresholds for the table stars, any order; [] for no stars\ntable_star_thresholds: " in text
    out = capsys.readouterr().out
    assert "analysis/R has no load.R: run scaffold.py add-loader analysis/R" in out
    assert "added 24 table settings" in out
    assert "plain_table_style(param, param_path)" in out and "write_plain_table(table, path, style)" in out
    assert "the manuscript needs \\input{tables/table_commands} once in its preamble" in out
    assert "the commit check now refuses new table LaTeX in the project's R code" in out


def test_no_stars_and_markers_with_a_dagger(tmp_path):
    p = project(tmp_path)
    cmd_add_tables("r", p, no_stars=True)
    assert entries(p)["table_star_thresholds"] == [] and entries(p)["table_star_markers"] == []
    q = project(tmp_path / "q")
    cmd_add_tables("r", q, stars="\\dagger:0.1,*:0.05,**:0.01,***:0.001")
    assert entries(q)["table_star_markers"] == ["\\dagger", "*", "**", "***"]


def test_a_star_rule_must_be_chosen_and_nothing_changes_until_then(tmp_path, capsys):
    p = project(tmp_path)
    assert main(["add-tables", "r", "--project", str(p)]) == 2
    assert "choose a star rule: --stars" in capsys.readouterr().err
    assert clean(p) and not (p / "analysis/R/tex_tables.R").exists()
    for bad, msg in [("*:0.1,**:1.5", "between 0 and 1"), ("*:x", "is not a number"), ("0.1", "marker:threshold"),
                     ("+:0.1", "is not one of"), ("*:0.1,*:0.05", "given twice")]:
        with pytest.raises(KitError, match=msg):
            cmd_add_tables("r", p, stars=bad)
    assert clean(p)


def test_the_personal_file_is_read_entry_by_entry(tmp_path):
    write(personal_dir() / "table-style.yml", "# Mine (research-kit table style).\n\n# Two decimals.\n"
          "table_decimals: 2\n# My stars.\ntable_star_thresholds: [0.05, 0.01]\n# Their markers.\n"
          "table_star_markers: ['*', '**']\n")
    p = project(tmp_path)
    cmd_add_tables("r", p)
    e = entries(p)
    assert e["table_decimals"] == 2 and e["table_star_thresholds"] == [0.05, 0.01] and e["table_missing"] == "---"
    assert "# Two decimals.\ntable_decimals: 2" in (p / "analysis" / "params.yml").read_text()
    q = project(tmp_path / "q")
    cmd_add_tables("r", q, stars="*:0.1")                          # the flag replaces the file's rule
    assert entries(q)["table_star_thresholds"] == [0.1]


def test_a_typo_or_a_lone_star_entry_in_the_personal_file_is_refused(tmp_path):
    write(personal_dir() / "table-style.yml", "# Typo.\ntable_decimal: 2\n")
    p = project(tmp_path)
    with pytest.raises(KitError, match="table_decimal is not a table setting"):
        cmd_add_tables("r", p, stars=ECON)
    write(personal_dir() / "table-style.yml", "# Only one.\ntable_star_thresholds: [0.05]\n")
    with pytest.raises(KitError, match="sets only one of"):
        cmd_add_tables("r", p)
    assert clean(p)


def test_a_rerun_with_both_files_unchanged_says_so_and_changes_nothing(tmp_path, capsys):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    before = git(p, "rev-parse", "HEAD")
    capsys.readouterr()
    assert cmd_add_tables("r", p) == []
    out = capsys.readouterr().out
    assert "add-tables: analysis/R/tex_tables.R is current" in out
    assert "add-tables: analysis/R/plain_tables.R is current" in out
    assert "add-tables: both files and their settings are all there; nothing was changed" in out
    assert git(p, "rev-parse", "HEAD") == before and clean(p)


def test_settings_already_there_and_edited_files_are_kept(tmp_path, capsys):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    text = (p / "analysis" / "params.yml").read_text()
    write(p / "analysis" / "params.yml", text.replace("# Row spacing", "# gone").replace("table_arraystretch: ''\n", "")
          .replace("table_decimals: 3", "table_decimals: 4"))
    write(p / "analysis/R/tex_tables.R", WRITER["r"] + "# our edit\n")
    write(p / "analysis/R/plain_tables.R", PLAIN["r"] + "# our other edit\n")
    git(p, "commit", "-q", "-am", "edit")
    capsys.readouterr()
    assert cmd_add_tables("r", p) == ["analysis/params.yml"]          # the edited files are kept
    out = capsys.readouterr().out
    assert "kept analysis/R/tex_tables.R: it differs" in out and "kept analysis/R/plain_tables.R: it differs" in out
    assert entries(p)["table_decimals"] == 4 and entries(p)["table_arraystretch"] == ""
    assert (p / "analysis/R/tex_tables.R").read_text().endswith("# our edit\n")
    assert (p / "analysis/R/plain_tables.R").read_text().endswith("# our other edit\n")


# --- refusals ---------------------------------------------------------------------------------------------------------
def test_star_flags_and_existing_star_settings(tmp_path):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    with pytest.raises(KitError, match="already sets the star rule"):
        cmd_add_tables("r", p, no_stars=True)
    text = (p / "analysis" / "params.yml").read_text()
    write(p / "analysis" / "params.yml", text.replace("table_star_markers: ['*', '**', '***']\n", ""))
    git(p, "commit", "-q", "-am", "one star entry")
    with pytest.raises(KitError, match="has table_star_thresholds but not table_star_markers"):
        cmd_add_tables("r", p)


@pytest.mark.parametrize("setup,msg", [
    (lambda p: write(p / "analysis/R/tex_tables.R", "# mine\n"), "tex_tables.R already exists and is not the kit's"),
    (lambda p: write(p / "analysis/R/plain_tables.R", "# mine\n"),
     "analysis/R/plain_tables.R already exists and is not the kit's file; rename or move it"),
    (lambda p: write(p / "analysis" / "explore" / "params.yml", HEADER + "# A try.\ntable_decimals: 2\n"),
     "table_decimals is in analysis/explore/params.yml"),
    (lambda p: write(p / "analysis" / "params.yml", "# mine\nx: 1\n"), "is not the kit's parameter file"),
    (lambda p: write(p / "analysis" / "params.yml", PARAMS + "bad line\n"), "fix the parameter files first"),
    (lambda p: (p / "analysis" / "params.yml").unlink(), "run scaffold.py add-params first"),
    (lambda p: write(p / "analysis/R/old.R", "tex_number <- function(x) x\n.tex_tables_fixed <- 1\n"),
     "analysis/R/old.R: .tex_tables_fixed; analysis/R/old.R: tex_number"),
    (lambda p: write(p / "analysis/R/old.R", "layout_row = function(cells) paste(cells)\n`plain_table` <- 1\n"),
     "analysis/R/old.R: layout_row; analysis/R/old.R: plain_table"),
])
def test_refusals_change_nothing(tmp_path, setup, msg):
    p = project(tmp_path)
    setup(p)
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "setup")
    with pytest.raises(KitError, match=msg):
        cmd_add_tables("r", p, stars=ECON)
    assert clean(p) and git(p, "log", "-1", "--format=%s").strip() == "setup"


def test_uncommitted_params_and_a_language_not_in_the_project_are_refused(tmp_path):
    p = project(tmp_path)
    write(p / "analysis" / "params.yml", PARAMS + "# More.\ny: 2\n")
    with pytest.raises(KitError, match="analysis/params.yml has uncommitted changes"):
        cmd_add_tables("r", p, stars=ECON)
    with pytest.raises(KitError, match="languages in .claude/research.yml has no python"):
        cmd_add_tables("python", p, stars=ECON)


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
@pytest.mark.parametrize("refused", [False, True])
def test_an_edit_that_git_does_not_see_is_neither_committed_nor_lost(tmp_path, flag, refused):
    """git status hides an edit of a file with either flag: a commit would take it, and a rollback would undo it."""
    p = project(tmp_path)
    git(p, "update-index", flag, "analysis/params.yml")
    write(p / "analysis" / "params.yml", PARAMS + "\n# Mine.\nmy_edit: 7\n")
    if refused:
        refuse_commits(p)
    head = git(p, "rev-parse", "HEAD")
    with pytest.raises(KitError, match="assume-unchanged or skip-worktree files, .*: analysis/params.yml; clear them"):
        cmd_add_tables("r", p, stars=ECON)
    assert (p / "analysis" / "params.yml").read_text() == PARAMS + "\n# Mine.\nmy_edit: 7\n"
    assert git(p, "rev-parse", "HEAD") == head and not (p / "analysis/R/tex_tables.R").exists()


def test_a_failed_commit_is_rolled_back(tmp_path):
    p = project(tmp_path)
    refuse_commits(p)
    with pytest.raises(KitError, match="(?s)1 finding.*rolled back; nothing was changed. Fix what the message above"):
        cmd_add_tables("r", p, stars=ECON)
    assert clean(p) and not (p / "analysis/R/tex_tables.R").exists() and not (p / "analysis/R/plain_tables.R").exists()
    assert (p / "analysis" / "params.yml").read_text() == PARAMS


@pytest.mark.parametrize("lang", ["r", "python"])
def test_a_failed_commit_leaves_the_file_that_was_there_before(tmp_path, lang):
    p, writer, plain = project_with_writer(tmp_path, lang, WRITER[lang] + "# our edit\n")
    params = (p / "analysis" / "params.yml").read_bytes()
    refuse_commits(p)
    with pytest.raises(KitError, match="rolled back; nothing was changed"):
        cmd_add_tables(lang, p)
    assert clean(p) and (p / writer).read_text() == WRITER[lang] + "# our edit\n" and not (p / plain).exists()
    assert (p / "analysis" / "params.yml").read_bytes() == params
    write(p / plain, PLAIN[lang] + "# our edit\n")                     # and plain_tables there, the writer deleted
    git(p, "add", "--", plain)
    git(p, "commit", "-q", "--no-verify", "-m", "plain tables")
    (p / writer).unlink()
    with pytest.raises(KitError, match="rolled back; nothing was changed"):
        cmd_add_tables(lang, p)
    assert git(p, "status", "--porcelain").split() == ["D", writer]
    assert (p / plain).read_text() == PLAIN[lang] + "# our edit\n"


def test_a_file_that_cannot_be_written_rolls_back_both(tmp_path, monkeypatch):
    p = project(tmp_path)

    def full(path, text):
        raise OSError("no space left on the disk")
    monkeypatch.setattr(tables_add, "write_exact", full)              # the settings, after both files, before git add
    with pytest.raises(KitError, match="(?s)no space left.*rolled back; nothing was changed"):
        cmd_add_tables("r", p, stars=ECON)
    assert clean(p) and not (p / "analysis/R/tex_tables.R").exists() and not (p / "analysis/R/plain_tables.R").exists()


# --- where it goes ----------------------------------------------------------------------------------------------------
def test_several_folders_need_into_and_into_must_be_one_of_them(tmp_path):
    config = CONFIG + "library: [analysis/R, analysis/lib2, analysis/py, analysis/one.R]\n"
    files = {"analysis/R/a.R": "a <- function() 1\n", "analysis/lib2/README": "notes\n",
             "analysis/py/x.py": "def x():\n    return 1\n", "analysis/one.R": "b <- function() 2\n"}
    p = project(tmp_path, config, files)
    with pytest.raises(KitError, match=r"several library folders could have the table files \(analysis/R, analys"):
        cmd_add_tables("r", p, stars=ECON)
    with pytest.raises(KitError, match="analysis/py is not a library folder for R code"):
        cmd_add_tables("r", p, into="analysis/py", stars=ECON)
    assert cmd_add_tables("r", p, into="analysis/lib2/", stars=ECON)[0] == "analysis/lib2/tex_tables.R"


def test_a_library_of_files_only_is_refused(tmp_path):
    p = project(tmp_path, CONFIG + "library: [analysis/one.R]\n", {"analysis/one.R": "b <- 2\n"})
    with pytest.raises(KitError, match="no library folder for R code: add a folder to library:"):
        cmd_add_tables("r", p, stars=ECON)


NS = "# Generated by roxygen2: do not edit by hand\n\nexport(load_panel)\nexport(tex_number)\nimportFrom(stats,sd)\n"


def r_package(tmp_path, namespace=NS):
    config = CONFIG.replace("packages: {}", 'packages: {r: "mypkg"}')
    return project(tmp_path, config, {"pkg/r/R/data.R": "load_panel <- function() 1\n", "pkg/r/NAMESPACE": namespace,
                                      "pkg/r/DESCRIPTION": "Package: mypkg\n"})


def test_an_r_package_gets_exports_in_roxygens_layout(tmp_path, capsys):
    p = r_package(tmp_path)
    assert cmd_add_tables("r", p, stars=ECON) == ["pkg/r/R/tex_tables.R", "pkg/r/R/plain_tables.R",
                                                  "analysis/params.yml", "pkg/r/NAMESPACE"]
    ns = (p / "pkg/r/NAMESPACE").read_text()
    assert ns == ("# Generated by roxygen2: do not edit by hand\n\nexport(header_band)\nexport(interval_cell)\n"
                  "export(label_key)\nexport(layout_column)\nexport(layout_form)\nexport(layout_group)\n"
                  "export(layout_panel)\nexport(layout_row)\nexport(load_panel)\nexport(p_cell)\n"
                  "export(plain_table)\nexport(plain_table_style)\nexport(se_cell)\nexport(star_legend)\n"
                  "export(star_marker)\nexport(table_label)\nexport(table_row)\nexport(table_style)\n"
                  "export(tex_number)\nexport(tex_table)\nexport(tex_text)\nexport(write_plain_table)\n"
                  "export(write_tex)\nimportFrom(stats,sd)\n")
    assert 'renv::install("./pkg/r")' in capsys.readouterr().out
    q = r_package(tmp_path / "q", "# Generated by roxygen2: do not edit by hand\n\nexportPattern(\"^[^.]\")\n")
    assert "pkg/r/NAMESPACE" not in cmd_add_tables("r", q, stars=ECON)


def test_a_hand_written_namespace_gets_the_lines_at_its_end(tmp_path):
    ns = "export(load_panel,\n       tex_number)\nif (getRversion() >= \"4.0\") {\n  S3method(print, x)\n}\n"
    p = r_package(tmp_path, ns)
    cmd_add_tables("r", p, stars=ECON)
    text = (p / "pkg/r/NAMESPACE").read_text()
    assert text.startswith(ns) and "export(tex_number)" not in text and text.endswith("export(write_tex)\n")
    assert text[len(ns):].splitlines()[0] == "export(header_band)"


def test_windows_line_endings_are_kept(tmp_path):
    p = project(tmp_path)
    write(p / "analysis" / "params.yml", "")
    (p / "analysis" / "params.yml").write_bytes(PARAMS.rstrip("\n").replace("\n", "\r\n").encode())
    git(p, "commit", "-q", "-am", "crlf")
    cmd_add_tables("r", p, stars=ECON)
    data = (p / "analysis" / "params.yml").read_bytes()
    assert data.startswith(PARAMS.rstrip("\n").replace("\n", "\r\n").encode() + b"\r\n\r\n# The paper's")
    assert b"\n" not in data.replace(b"\r\n", b"") and data.endswith(b"\r\n")
    assert git(p, "diff", "--numstat", "HEAD~1", "--", "analysis/params.yml").split()[1] == "1"


def test_an_export_the_projects_edited_writer_lacks_is_not_added(tmp_path):
    p = r_package(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    write(p / "pkg/r/R/tex_tables.R", WRITER["r"].replace("\nse_cell <- function", "\n.se_cell <- function"))
    write(p / "pkg/r/NAMESPACE", NS)
    git(p, "commit", "-q", "-am", "no se_cell")
    assert cmd_add_tables("r", p) == ["pkg/r/NAMESPACE"]
    ns = (p / "pkg/r/NAMESPACE").read_text()
    assert "se_cell" not in ns and "export(plain_table)\n" in ns


FOLDERS = {"r": ("analysis/R", "analysis/lib2", ".R"), "python": ("analysis/lib", "analysis/more", ".py")}


def two_folders(tmp_path, lang):
    """A project with two library folders for the language, and the kit's writer in the first."""
    first, second, suffix = FOLDERS[lang]
    config = CONFIG.replace("languages: [r]", f"languages: [{lang}]") + f"library: [{first}, {second}]\n"
    p = project(tmp_path, config, {f"{first}/a{suffix}": "# One.\n", f"{second}/b{suffix}": "# Two.\n",
                                   f"{first}/tex_tables{suffix}": WRITER[lang]})
    return p, first, second, suffix


@pytest.mark.parametrize("lang", ["r", "python"])
def test_the_folder_that_has_the_writer_is_used_and_another_is_refused(tmp_path, lang):
    p, first, second, suffix = two_folders(tmp_path, lang)
    with pytest.raises(KitError, match=f"two table files go in one folder, and the library already has "
                                       f"{first}/tex_tables{suffix}: rerun add-tables with --into {first}$"):
        cmd_add_tables(lang, p, into=second, stars=ECON)
    assert clean(p)
    assert cmd_add_tables(lang, p, stars=ECON) == [f"{first}/plain_tables{suffix}", "analysis/params.yml"]
    (p / first / f"tex_tables{suffix}").unlink()                       # deleted to take this kit's copy
    git(p, "commit", "-q", "-am", "no writer")
    assert cmd_add_tables(lang, p, into=first + "/") == [f"{first}/tex_tables{suffix}"]


def test_two_copies_of_the_writer(tmp_path):
    p, first, second, suffix = two_folders(tmp_path, "r")
    write(p / second / "tex_tables.R", WRITER["r"])
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "a second copy")
    with pytest.raises(KitError, match="an R library has one copy of each of the kit's table files, in one folder.*"
                                       "analysis/R/tex_tables.R, analysis/lib2/tex_tables.R"):
        cmd_add_tables("r", p, into=first, stars=ECON)
    q, first, second, suffix = two_folders(tmp_path / "q", "python")
    write(q / second / "tex_tables.py", WRITER["python"])
    git(q, "add", "-A")
    git(q, "commit", "-q", "-m", "a second copy")
    with pytest.raises(KitError, match=r"several library folders have the kit's table files \(analysis/lib, "
                                       r"analysis/more\); choose one with --into"):
        cmd_add_tables("python", q, stars=ECON)
    assert cmd_add_tables("python", q, into=second, stars=ECON)[0] == "analysis/more/plain_tables.py"


def test_a_writer_below_a_library_folder_gets_plain_tables_beside_it(tmp_path):
    p = project(tmp_path, python_config(), {"analysis/lib/a.py": "# One.\n",
                                            "analysis/lib/output/tex_tables.py": WRITER["python"],
                                            "analysis/lib/tests/tex_tables.py": WRITER["python"]})   # a test's copy
    assert cmd_add_tables("python", p, stars=ECON)[0] == "analysis/lib/output/plain_tables.py"


def test_a_python_package_and_a_python_folder(tmp_path):
    config = CONFIG.replace("[r]", "[python]").replace("packages: {}", 'packages: {python: "mypkg"}')
    p = project(tmp_path, config, {"pkg/python/src/mypkg/__init__.py": "", "pkg/python/src/mypkg/out.py":
                                   "def tex_table(rows):\n    return rows\n"})
    assert cmd_add_tables("python", p, stars=ECON)[:2] == ["pkg/python/src/mypkg/tex_tables.py",   # no clash check
                                                           "pkg/python/src/mypkg/plain_tables.py"]
    q = project(tmp_path / "q", CONFIG.replace("[r]", "[python]") + "library: [analysis/lib]\n",
                {"analysis/lib/__init__.py": ""})
    assert cmd_add_tables("python", q, stars=ECON)[0] == "analysis/lib/tex_tables.py"


# --- the project's own writer -----------------------------------------------------------------------------------------
def test_the_list_of_writer_functions_is_what_plain_tables_calls():
    """WRITER_FUNCTIONS names what the plain_tables templates call in the writer, and the two label functions a driver
    calls: a template that starts to call another fails here until the list has it."""
    python = {n.attr for n in ast.walk(ast.parse(PLAIN["python"])) if isinstance(n, ast.Attribute)
              and isinstance(n.value, ast.Name) and n.value.id == "tex_tables"}
    r = {t for kind, t, _ in near_copy._r_tokens(PLAIN["r"]) if kind == "id"} & tables_add.r_names(WRITER["r"])
    labels = {"label_key", "table_label"}
    assert python | labels == set(WRITER_FUNCTIONS) and r | labels == set(WRITER_FUNCTIONS)
    assert set(WRITER_FUNCTIONS) <= set(tables_add.definitions("tex_tables.py", WRITER["python"]))


def old_r_writer():
    """An R writer from before the labels: no tex_text(), label_key() or table_label()."""
    start, end = WRITER["r"].index("# Plain text's characters"), WRITER["r"].index("#' Cells joined into one table row")
    return WRITER["r"][:start] + WRITER["r"][end:], WRITER["r"][start:end]


WRITE_ONE_R = """
source("analysis/params.R")
source("analysis/R/load.R")
label <- function(name) if (name == "label_more") "50% more" else stop("no parameter ", name)
table <- plain_table(data.frame(row = "a", column = "x", value = 1.5), columns = list(layout_column("x", "X")),
                     rows = list(layout_row("a", table_label("more", label))))
write_plain_table(table, "out/t.tex", plain_table_style(param, param_path))
"""


def test_an_r_writer_that_lacks_functions_stops_the_command_until_it_has_them(tmp_path):
    old, lacking = old_r_writer()
    p, writer, plain = project_with_writer(tmp_path, "r", old)
    with pytest.raises(KitError) as e:
        cmd_add_tables("r", p)
    assert str(e.value) == (
        "analysis/R/tex_tables.R has no tex_text(), label_key() or table_label(), which plain_tables.R and the paper's "
        f"drivers call: copy them into it from {TEMPLATES / 'tex_tables.R'}, with .tex_tables_text, which they use; "
        "commit it, then rerun add-tables")
    assert clean(p) and not (p / plain).exists()
    write(p / writer, old + "\n" + lacking)
    with pytest.raises(KitError, match="tex_tables.R has uncommitted changes, and plain_tables.R calls its functions: "
                                       "commit or discard them, then rerun add-tables"):
        cmd_add_tables("r", p)
    git(p, "commit", "-q", "-am", "the three functions")
    assert cmd_add_tables("r", p) == [plain, "analysis/params.yml"] and clean(p)
    if shutil.which("Rscript") is None:
        pytest.skip("R is not installed")
    write(p / "analysis" / "params.R", (PLUGIN_ROOT / "templates" / "params" / "params.R").read_text())
    write(p / "analysis/R/load.R", (PLUGIN_ROOT / "templates" / "lib" / "load.R").read_text())
    write(p / "make.R", WRITE_ONE_R)
    out = subprocess.run(["Rscript", "--vanilla", "make.R"], cwd=p, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "50\\% more & 1.500 \\\\" in (p / "out" / "t.tex").read_text()


@pytest.mark.parametrize("define,found", [
    ("tex_text <- function(s) s\n", True), ("tex_text = function(s) s\n", True), ("`tex_text` <- \\(s) s\n", True),
    ("x <- 1; tex_text <- function(s) s\n", True), ("# tex_text <- function(s) s\n", False),
    ("note <- '\ntex_text <- function(s) s\n'\n", False), ("table_text <- tex_text(1)\n", False),
    ("cells <- list(\ntex_text = 1\n)\n", False), ("local({\ntex_text <- function(s) s\n})\n", False)])
def test_an_r_function_is_found_by_parsing(define, found):
    assert ("tex_text" in tables_add.r_names(define)) is found


@pytest.mark.parametrize("define,found", [
    ("def tex_text(s):\n    return s\n", True), ("from cells import escape as tex_text\n", True),
    ("tex_text = str\n", True), ("# def tex_text(s): ...\n", False), ("NOTE = '''\ndef tex_text(s): ...\n'''\n", False),
    ("class Cells:\n    def tex_text(s):\n        return s\n", False), ("print(tex_text)\n", False)])
def test_a_python_function_is_found_by_parsing(define, found):
    assert ("tex_text" in tables_add.definitions("tex_tables.py", define)) is found


def test_a_python_writer_that_lacks_functions_or_does_not_parse(tmp_path):
    start, end = WRITER["python"].index("# Plain text's characters"), WRITER["python"].index("def table_row(cells):")
    old = (WRITER["python"][:start] + WRITER["python"][end:]).replace("import string\n", "")
    p, writer, plain = project_with_writer(tmp_path, "python", old)
    with pytest.raises(KitError, match=r"has no tex_text\(\), label_key\(\) or table_label\(\), .*tex_tables.py, with "
                                       "_KEY_CHARS, _TEX_TEXT and string, which they use;"):
        cmd_add_tables("python", p)
    write(p / writer, WRITER["python"] + "def broken(:\n")
    git(p, "commit", "-q", "-am", "broken")
    with pytest.raises(KitError, match="analysis/lib/tex_tables.py is Python that does not parse; fix it"):
        cmd_add_tables("python", p)
    assert clean(p) and not (p / plain).exists()


WRITE_ONE = """
import sys
sys.path[:0] = ["analysis", "analysis/lib"]
from plain_tables import layout_column, layout_form, layout_row, plain_table, plain_table_style, write_plain_table
from params import param, param_path
cell = {"row": "a", "column": "x", "value": 1.5, "interval_low": 1.2, "interval_high": 1.8}
table = plain_table([cell], columns=[layout_column("x", "X")], rows=[layout_row("a", "A")],
                    form=layout_form(decimals=1, below="interval"))
write_plain_table(table, "out/t.tex", plain_table_style(param, param_path))
"""


def test_a_python_writer_whose_interval_function_takes_other_arguments_is_kept_and_used(tmp_path, capsys):
    """Two arguments of the project's own, and no prefix and suffix, which only table_interval_units needs."""
    edited = WRITER["python"]
    for old, new in (('def interval_cell(lo, hi, style, decimals=None, prefix="", suffix=""):',
                      "def interval_cell(lo, hi, style, decimals=None, brackets=None, level=95):"),
                     ("_signed(x, w, style, prefix=prefix, suffix=suffix)", "_signed(x, w, style)")):
        assert edited.count(old) == 1
        edited = edited.replace(old, new)
    edited += '\nPath("the_writer_ran").write_text("")\n'                    # the command reads it and never runs it
    p, writer, plain = project_with_writer(tmp_path, "python", edited)
    assert cmd_add_tables("python", p) == [plain, "analysis/params.yml"]
    assert "add-tables: kept analysis/lib/tex_tables.py: it differs" in capsys.readouterr().out
    assert (p / writer).read_text() == edited and not list(tmp_path.rglob("the_writer_ran"))
    write(p / "analysis" / "params.py", (PLUGIN_ROOT / "templates" / "params" / "params.py").read_text())
    out = subprocess.run([sys.executable, "-B", "-c", WRITE_ONE], cwd=p, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert "[1.2, 1.8]" in (p / "out" / "t.tex").read_text()
    assert (p / "analysis" / "table_numbers" / "t.csv").is_file()


@pytest.mark.parametrize("lang", ["r", "python"])
def test_a_writer_from_before_interval_cell_took_a_unit_is_kept(tmp_path, lang):
    pairs = {"r": [('interval_cell <- function(lo, hi, style, decimals = NULL, prefix = "", suffix = "") {',
                    "interval_cell <- function(lo, hi, style, decimals = NULL) {"),
                   (".tex_tables_signed(x, w, style, prefix = prefix, suffix = suffix)", ".tex_tables_signed(x, w, style)")],
             "python": [('def interval_cell(lo, hi, style, decimals=None, prefix="", suffix=""):',
                         "def interval_cell(lo, hi, style, decimals=None):"),
                        ("_signed(x, w, style, prefix=prefix, suffix=suffix)", "_signed(x, w, style)")]}[lang]
    older = WRITER[lang]
    for new, old in pairs:
        assert older.count(new) == 1
        older = older.replace(new, old)
    p, writer, plain = project_with_writer(tmp_path, lang, older)
    assert cmd_add_tables(lang, p) == [plain, "analysis/params.yml"]
    assert (p / writer).read_text() == older and clean(p)


@pytest.mark.parametrize("lang", ["r", "python"])
def test_a_writer_the_repository_does_not_have_as_it_is_is_refused(tmp_path, lang):
    p, writer, plain = project_with_writer(tmp_path, lang, WRITER[lang])
    write(p / writer, WRITER[lang] + "# an edit\n")
    with pytest.raises(KitError, match="has uncommitted changes, and plain_tables"):
        cmd_add_tables(lang, p)
    git(p, "rm", "-q", "--cached", writer)
    git(p, "commit", "-q", "-m", "the writer is untracked")
    for ignored in ("", writer + "\n"):                                    # git status doesn't list an ignored file
        write(p / ".gitignore", ignored)
        with pytest.raises(KitError, match="is not in the last commit, and plain_tables.* calls its functions: commit"):
            cmd_add_tables(lang, p)
    assert not (p / plain).exists()


@pytest.mark.parametrize("name", ["tex_tables.R", "plain_tables.R"])
def test_with_both_files_there_an_edit_that_is_not_committed_stops_the_command(tmp_path, name):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    path = p / "analysis" / "R" / name
    write(path, path.read_text() + "# an edit\n")
    edited = states(p)
    with pytest.raises(KitError, match=f"analysis/R/{name} has uncommitted changes.*: commit or discard them, then rerun "
                                       "add-tables; to take this kit's copy instead, delete the file first"):
        cmd_add_tables("r", p)
    git(p, "rm", "-q", "--cached", f"analysis/R/{name}")
    git(p, "commit", "-q", "-m", "untracked")
    untracked = states(p)
    with pytest.raises(KitError, match=f"analysis/R/{name} is not in the last commit.*: commit it, then rerun"):
        cmd_add_tables("r", p)
    assert states(p) == untracked and path.read_text().endswith("# an edit\n") and edited != untracked


# --- after a run that was interrupted ---------------------------------------------------------------------------------
BOTH = ["analysis/R/tex_tables.R", "analysis/R/plain_tables.R"]


def states(p):
    """Git's state of every file, and the bytes of each file git doesn't have as they are."""
    listed = git(p, "status", "--porcelain", "-uall")
    return listed, git(p, "ls-files", "-s"), {line[3:]: (p / line[3:]).read_bytes() for line in listed.splitlines()
                                              if (p / line[3:]).is_file()}


def interrupted(p, staged=True):
    """What a run leaves that is killed at its commit (`staged`), or before it stages its files."""
    cmd_add_tables("r", p, stars=ECON)
    git(p, "reset", "-q", "--soft" if staged else "--mixed", "HEAD~1")
    return states(p)


@pytest.mark.parametrize("staged", [True, False])
def test_a_rerun_after_an_interrupted_run_stops_at_the_settings_and_then_commits_the_files(tmp_path, capsys, staged):
    p = project(tmp_path)
    left = interrupted(p, staged)
    for stars in (ECON, None):                                            # the same command again, and without the stars
        with pytest.raises(KitError, match="analysis/params.yml has uncommitted changes: commit or discard them, then "
                                           "rerun add-tables; an interrupted run of this command leaves its changes there"):
            cmd_add_tables("r", p, stars=stars)
        assert states(p) == left
    git(p, "checkout", "HEAD", "--", "analysis/params.yml")               # discarded: the whole run again
    capsys.readouterr()
    assert cmd_add_tables("r", p, stars=ECON) == [*BOTH, "analysis/params.yml"]
    assert committed(p) == sorted([*BOTH, "analysis/params.yml"]) and clean(p)
    out = capsys.readouterr().out
    assert "add-tables: analysis/R/plain_tables.R is this kit's copy, and the last commit doesn't have it: it goes into " \
        "this one" in out and "plain_tables.R is current" not in out
    git(p, "reset", "-q", "--soft" if staged else "--mixed", "HEAD~1")
    git(p, "commit", "-q", "-m", "the settings", "--", "analysis/params.yml")
    assert cmd_add_tables("r", p) == BOTH and committed(p) == sorted(BOTH) and clean(p)
    assert git(p, "log", "-1", "--format=%s").strip() == \
        "Add the kit's table files: tex_tables.R, plain_tables.R (research-kit)"


def test_a_rerun_after_a_run_that_was_interrupted_between_its_two_files(tmp_path):
    p = project(tmp_path)
    write(p / BOTH[0], WRITER["r"])
    assert cmd_add_tables("r", p, stars=ECON) == [*BOTH, "analysis/params.yml"] and clean(p)


@pytest.mark.parametrize("state", ["untracked", "staged", "another text in the last commit", "another text staged",
                                   "deleted from the index"])
def test_a_failed_commit_leaves_a_file_that_was_not_committed_as_it_was(tmp_path, state):
    """The kit's copy is there before the run. The commit fails: the file, git's index and the project's other staged
    file are as before. In the last two states the last commit has the copy, so the command changes nothing."""
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    plain = BOTH[1]
    if "text" in state or "deleted" in state:
        older = PLAIN["r"] + ("# our edit\n" if state.startswith("another text in") else "")
        write(p / plain, older)
        git(p, "commit", "-q", "--allow-empty", "-am", "the project's copy")
        if state == "another text staged":
            write(p / plain, PLAIN["r"] + "# a try\n")
            git(p, "add", "--", plain)
    else:
        git(p, "rm", "-q", "--cached", plain)
        git(p, "commit", "-q", "-m", "not there")
    if state.startswith("deleted"):
        git(p, "rm", "-q", "--cached", plain)
    write(p / plain, PLAIN["r"])
    if state == "staged":
        git(p, "add", "--", plain)
    write(p / "analysis/R/lib.R", "load <- function() 2\n")
    git(p, "add", "--", "analysis/R/lib.R")
    before = states(p)
    if state in ("another text staged", "deleted from the index"):
        assert cmd_add_tables("r", p) == [] and states(p) == before
        return
    refuse_commits(p)
    with pytest.raises(KitError, match="(?s)1 finding.*rolled back; nothing was changed"):
        cmd_add_tables("r", p)
    assert states(p) == before
    (p / ".git" / "hooks" / "pre-commit").unlink()
    assert cmd_add_tables("r", p) == [plain] and committed(p) == [plain]
    assert git(p, "status", "--porcelain").split() == ["M", "analysis/R/lib.R"]


def test_a_copy_that_git_ignores_is_no_success(tmp_path):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    git(p, "rm", "-q", "--cached", BOTH[1])
    write(p / ".gitignore", "plain_tables.R\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "ignored")
    with pytest.raises(KitError, match="analysis/R/plain_tables.R would be ignored by git"):
        cmd_add_tables("r", p)


def test_settings_that_are_not_committed_are_no_success(tmp_path):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    params = p / "analysis" / "params.yml"
    full = params.read_text()
    write(params, full.replace("table_row_gap: ''\n", "").replace("# The space after", "# gone: the space after"))
    git(p, "commit", "-q", "-am", "without the gap")
    write(params, full)
    with pytest.raises(KitError, match="analysis/params.yml has uncommitted changes"):
        cmd_add_tables("r", p)
    assert params.read_text() == full


def test_an_r_package_after_an_interrupted_run_stops_at_its_exports_too(tmp_path):
    p = r_package(tmp_path)
    left = interrupted(p)
    git(p, "commit", "-q", "-m", "the settings", "--", "analysis/params.yml")
    with pytest.raises(KitError, match="pkg/r/NAMESPACE has uncommitted changes: commit or discard them, then rerun"):
        cmd_add_tables("r", p)
    assert (p / "pkg/r/NAMESPACE").read_bytes() == left[2]["pkg/r/NAMESPACE"]
    git(p, "checkout", "HEAD", "--", "pkg/r/NAMESPACE")
    assert cmd_add_tables("r", p) == ["pkg/r/R/tex_tables.R", "pkg/r/R/plain_tables.R", "pkg/r/NAMESPACE"] and clean(p)


def test_a_deleted_file_is_put_back_when_the_last_commit_has_the_same_text(tmp_path, capsys):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    before = git(p, "rev-parse", "HEAD")
    (p / "analysis/R/plain_tables.R").unlink()
    assert cmd_add_tables("r", p) == []
    assert "add-tables: put back analysis/R/plain_tables.R, as it is in the last commit" in capsys.readouterr().out
    assert clean(p) and git(p, "rev-parse", "HEAD") == before


# --- the settings of the plain tables file ----------------------------------------------------------------------------
@pytest.mark.parametrize("lang", ["r", "python"])
def test_a_project_with_the_older_settings_gets_the_four_it_lacks(tmp_path, capsys, lang):
    p, _, plain = project_with_writer(tmp_path, lang, WRITER[lang])
    before = (p / "analysis" / "params.yml").read_text()
    assert cmd_add_tables(lang, p) == [plain, "analysis/params.yml"]
    after = (p / "analysis" / "params.yml").read_text()
    assert after.startswith(before)
    assert re.findall(r"(?m)^\w+(?=:)", after[len(before):]) == list(PLAIN_TABLE_SETTINGS)
    assert "added 4 table settings to analysis/params.yml: table_numbers_folder, table_below_size, table_row_gap, " \
        "table_interval_units" in capsys.readouterr().out


def test_the_personal_style_may_set_them_and_the_projects_own_value_stays(tmp_path):
    personal = personal_dir() / "table-style.yml"
    write(personal, "# No numbers files.\ntable_numbers_folder: ''\n# Small.\ntable_below_size: 'scriptsize'\n"
          "# Some space.\ntable_row_gap: '2pt'\n")
    p, _, _ = project_with_writer(tmp_path, "r", WRITER["r"])
    params = p / "analysis" / "params.yml"
    write(params, params.read_text() + "\n# Ours.\ntable_row_gap: '4pt'\n")
    git(p, "commit", "-q", "-am", "our gap")
    cmd_add_tables("r", p)
    e = entries(p)
    assert (e["table_numbers_folder"], e["table_below_size"], e["table_row_gap"]) == ("", "scriptsize", "4pt")
    assert "# Small.\ntable_below_size: 'scriptsize'\n" in params.read_text()


@pytest.mark.parametrize("entry,message", [
    ("table_below_size: '\\scriptsize'", "table_below_size has to be a size name without the backslash"),
    ("table_interval_units: 'yes'", "table_interval_units has to be true or false"),
    ("table_row_gap: 2", "table_row_gap has to be text"), ("table_numbers_folder: false", "has to be text")])
def test_a_personal_value_the_plain_tables_file_refuses_is_refused(tmp_path, entry, message):
    write(personal_dir() / "table-style.yml", f"# Mine.\n{entry}\n")
    p = project(tmp_path)
    with pytest.raises(KitError, match=message):
        cmd_add_tables("r", p, stars=ECON)
    assert clean(p) and not (p / "analysis/R/plain_tables.R").exists()


def test_a_numbers_folder_that_git_ignores_is_named(tmp_path, capsys):
    p = project(tmp_path)
    write(p / ".gitignore", "table_numbers/\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "ignore the numbers")
    cmd_add_tables("r", p, stars=ECON)
    assert "git ignores analysis/table_numbers (table_numbers_folder in analysis/params.yml), so the tables' " \
        "plain numbers would not be committed" in capsys.readouterr().out
    q = project(tmp_path / "q")
    cmd_add_tables("r", q, stars=ECON)
    assert "git ignores" not in capsys.readouterr().out


# --- the two files where they are added -------------------------------------------------------------------------------
KINDS = ["r folder", "r package", "python package", "python folder"]


def project_of(tmp_path, kind):
    """(project, language, the library folder the files go to) for a folder or a package of either language."""
    lang, place = kind.split()
    if kind == "r folder":
        return project(tmp_path), lang, "analysis/R"
    if kind == "r package":
        return r_package(tmp_path), lang, "pkg/r/R"
    if kind == "python package":
        config = python_config("").replace("packages: {}", 'packages: {python: "mypkg"}')
        return project(tmp_path, config, {"pkg/python/src/mypkg/__init__.py": ""}), lang, "pkg/python/src/mypkg"
    return project(tmp_path, python_config(), {"analysis/lib/__init__.py": ""}), lang, "analysis/lib"


@pytest.mark.parametrize("kind", KINDS)
def test_the_code_gate_finds_nothing_in_the_two_files(tmp_path, capsys, kind):
    p, lang, folder = project_of(tmp_path, kind)
    files = cmd_add_tables(lang, p, stars=ECON)[:2]
    assert [f.rsplit("/", 1)[0] for f in files] == [folder, folder]
    capsys.readouterr()
    assert lint_code.main(["--project", str(p), "--all", *files]) == 0
    out = capsys.readouterr().out
    assert not any(f"{f}:" in out for f in files), out


@pytest.mark.parametrize("lang", ["r", "python"])
def test_a_project_with_its_own_layout_gets_both_files_laid_out_and_the_commit_passes(tmp_path, capsys, lang):
    p, writer, plain = project_with_writer(tmp_path, lang, WRITER[lang])
    (p / writer).unlink()
    write(p / "air.toml", "[format]\nline-width = 80\nindent-width = 4\n")
    write(p / "ruff.toml", "line-length = 88\nindent-width = 2\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "our layout, and no writer")
    install_hook(p, p, "slides")
    assert cmd_add_tables(lang, p) == [writer, plain, "analysis/params.yml"]
    for rel in (writer, plain):
        text = (p / rel).read_text()
        assert code_format.is_formatted(p, rel, text) and text not in (WRITER[lang], PLAIN[lang])
    capsys.readouterr()
    assert cmd_add_tables(lang, p) == []
    assert f"{writer} is current" in (out := capsys.readouterr().out) and f"{plain} is current" in out


def own_writer(lang):
    """A project's own table writer whose functions are copies of the kit's: other names in R, where a library is one
    environment, and no mark of the kit."""
    text = "\n".join(WRITER[lang].split("\n")[12 if lang == "r" else 17:])
    if lang == "r":
        names = "|".join(n.lstrip(".") for n in tables_add.r_names(WRITER["r"]))
        text = re.sub(rf"(?<![\w.$\"])\.?({names})\b(?!\s*=)", r"own_\1", text)
    return text


OLD_TABLE = {
    "r": '# Writes the old table.\nold_table <- function(x) {\n  c("\\\\toprule", paste(x, "\\\\\\\\"))\n}\n',
    "python": '"""The old table."""\n\n\n'
              'def old_table(x):\n    """Writes it."""\n    return ["\\\\toprule", f"{x} \\\\\\\\"]\n'}


@pytest.mark.parametrize("kind", KINDS)
def test_the_commit_passes_the_projects_commit_check_beside_old_table_code(tmp_path, capsys, kind):
    """The project has its own writer, close to the kit's, and old table code in every state git has: committed, edited,
    staged and untracked. The commit has the command's files alone, and the table LaTeX rule starts with it."""
    p, lang, folder = project_of(tmp_path, kind)
    suffix = {"r": ".R", "python": ".py"}[lang]
    write(p / folder / f"own_tables{suffix}", own_writer(lang))
    write(p / "analysis" / f"old{suffix}", OLD_TABLE[lang])
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "the project's own tables")
    install_hook(p, p, "slides")
    staged = OLD_TABLE[lang].replace("old_table", "early_table").replace("x", "rows")
    write(p / folder / f"early{suffix}", staged)                              # no plain_tables yet: the rule is off
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "a table before the rule")
    write(p / folder / f"own_tables{suffix}", own_writer(lang) + "# an edit\n")
    write(p / folder / f"untracked{suffix}", staged.replace("early", "untracked"))
    write(p / folder / f"staged{suffix}", staged.replace("early", "staged"))
    git(p, "add", "--", f"{folder}/staged{suffix}")
    states = git(p, "status", "--porcelain")

    own = cmd_add_tables(lang, p, stars=ECON)
    assert committed(p) == sorted(own) and own[:2] == [f"{folder}/tex_tables{suffix}", f"{folder}/plain_tables{suffix}"]
    assert git(p, "status", "--porcelain") == states
    with pytest.raises(RuntimeError, match="table LaTeX"):
        git(p, "commit", "-q", "-m", "a new table with its own LaTeX")
    git(p, "rm", "-q", "-f", "--", f"{folder}/staged{suffix}")
    git(p, "commit", "-q", "-am", "an edit of the project's own writer")    # its old table code is no finding


@pytest.mark.parametrize("lang", ["r", "python"])
def test_a_new_function_that_copies_one_of_the_added_files_is_refused(tmp_path, lang):
    p, writer, _ = project_with_writer(tmp_path, lang, WRITER[lang])
    install_hook(p, p, "slides")
    cmd_add_tables(lang, p)
    old, end = {"r": ("header_band <- function(", "\n}\n"), "python": ("def header_band(", "\n\n\n")}[lang]
    body = WRITER[lang][WRITER[lang].index(old):]
    copy = body[:body.index(end) + 2].replace("header_band", "own_band")
    write(p / writer.replace("tex_tables", "bands"),
          "# A band.\n" + "\n".join(line + "  # allowed: a test" * ("\\\\" in line) for line in copy.split("\n")))
    git(p, "add", "-A")
    with pytest.raises(RuntimeError, match=r"own_band\(\) is a near copy of header_band\(\)"):
        git(p, "commit", "-q", "-m", "a copy")


def test_the_code_map_counts_the_table_settings_as_used(tmp_path, capsys):
    p = project(tmp_path)
    cmd_add_tables("r", p, stars=ECON)
    capsys.readouterr()
    assert code_map.main(["--project", str(p)]) == 0
    out = capsys.readouterr().out
    assert "25 parameters (1 unused)" in out.splitlines()[0]
    assert "table_decimals = 3  pipeline:" in out and "used in 1: analysis/R/tex_tables.R" in out
    assert "used in 1: analysis/R/plain_tables.R" in out
