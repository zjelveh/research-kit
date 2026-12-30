"""scaffold.py add-numbers (numbers without the kit spec §7): the project's own emitter, the numbers_tex parameter
and the make_numbers scripts' loading lines, in one commit."""
import subprocess
import sys

import pytest

import numbers_add
import scaffold
from build_fixture import CONFIG, init_repo, minimal_project, write
from kitlib import KitError, PLUGIN_ROOT

SCRIPTS = PLUGIN_ROOT / "scripts"
PARAMS = "# Parameters (research-kit).\n\n# The summary\nsummary: 'analysis/s.csv'\n"
PY_ENV = '''"""Computes the paper's numbers that come from Python.

numbers_build.py runs this script and writes the macros and the ledger (research-kit languages
spec §5). Running it directly stops with an error.
"""
import importlib.util
import os
import sys

_emit = os.environ.get("KIT_NUMBERS_EMIT")
if not _emit:
    raise SystemExit("run this script through numbers_build.py, which sets KIT_NUMBERS_EMIT")
_spec = importlib.util.spec_from_file_location("numbers_emit", _emit)
numbers_emit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(numbers_emit)
sys.path.insert(0, "analysis")
from params import param  # noqa: E402

numbers_emit.emit_numbers([dict(name="pyValue", value=0.5, format="%.1f", src=param("summary"))])
'''
R_ENV = '''# Computes the paper's numbers that come from R. numbers_build.py runs this script and writes the
# macros and the ledger (research-kit languages spec §5). Running it directly stops with an error.
emit <- Sys.getenv("KIT_NUMBERS_EMIT")
if (!nzchar(emit)) stop("run this script through numbers_build.py, which sets KIT_NUMBERS_EMIT", call. = FALSE)
source(emit)
source("analysis/params.R")
emit_numbers(list(list(name = "rValue", value = 0.5, format = "%.1f", src = param("summary"))))
'''
KIT_PATH_PY = f'''import importlib.util

_spec = importlib.util.spec_from_file_location(
    "numbers_emit", "{SCRIPTS}/numbers_emit.py")
numbers_emit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(numbers_emit)
numbers_emit.emit_numbers([])
'''
KIT_PATH_R = f'source("{SCRIPTS}/numbers_emit.R")\nemit_numbers(list())\n'


def project(tmp_path, languages="[python]", py=PY_ENV, r=None, params=PARAMS):
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", f"languages: {languages}"))
    if params is not None:
        write(p / "analysis" / "params.yml", params)
    write(p / "analysis" / "s.csv", "x\n1\n")
    for name in ("params.R", "params.py"):
        write(p / "analysis" / name, (PLUGIN_ROOT / "templates" / "params" / name).read_text())
    if py is not None:
        write(p / "analysis" / "numbers" / "make_numbers.py", py)
    if r is not None:
        write(p / "analysis" / "numbers" / "make_numbers.R", r)
    init_repo(p)
    return p


def sh(p, *args):
    return subprocess.run(["git", "-C", str(p), *args], capture_output=True, text=True, check=True).stdout


def test_the_templates_loading_lines_become_the_projects_emitter(tmp_path, capsys):
    p = project(tmp_path, languages="[r, python]", r=R_ENV)
    before = len(sh(p, "log", "--oneline").splitlines())
    committed = numbers_add.cmd_add_numbers(p)
    assert sorted(committed) == ["analysis/numbers/make_numbers.R", "analysis/numbers/make_numbers.py",
                                 "analysis/numbers/numbers_emit.R", "analysis/numbers/numbers_emit.py",
                                 "analysis/params.yml"]
    assert len(sh(p, "log", "--oneline").splitlines()) == before + 1 and sh(p, "status", "--porcelain") == ""
    py = (p / "analysis/numbers/make_numbers.py").read_text()
    mark = "# emit_numbers() writes numbers.tex (a file from research-kit)"
    assert f'_emit = "analysis/numbers/numbers_emit.py"  {mark}' in py
    assert "KIT_NUMBERS_EMIT" not in py and "It also runs on its own from the project root" in py
    r = (p / "analysis/numbers/make_numbers.R").read_text()
    assert r.startswith("# Computes") and f'source("analysis/numbers/numbers_emit.R") {mark}' in r
    assert "KIT_NUMBERS_EMIT" not in r and "It also runs on its own" in r
    assert (p / "analysis/numbers/numbers_emit.py").read_bytes() == (SCRIPTS / "numbers_emit.py").read_bytes()
    assert (p / "analysis/params.yml").read_text().endswith(
        "\n# The paper's numbers.tex, which the make_numbers scripts write (research-kit)\n"
        "numbers_tex: 'paper/generated/numbers.tex'\n")
    assert "now run numbers_build.py once" in capsys.readouterr().out
    out = subprocess.run([sys.executable, "analysis/numbers/make_numbers.py"], cwd=p, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr                      # it now runs on its own
    assert "\\newcommand{\\pyValue}{0.5}" in (p / "paper/generated/numbers.tex").read_text()


def test_formatted_scripts_are_moved_onto_the_emitter_and_stay_formatted(tmp_path, capsys):
    import code_format
    if code_format.problem("python") or code_format.problem("r"):
        pytest.skip("the kit's environment lacks a formatter")
    p = project(tmp_path, languages="[r, python]", r=R_ENV)
    write(p / "air.toml", code_format.TOOLS["r"].text)
    write(p / "ruff.toml", code_format.TOOLS["python"].text)
    for rel in ("analysis/numbers/make_numbers.R", "analysis/numbers/make_numbers.py"):
        write(p / rel, code_format.formatted(p, rel, (p / rel).read_text()))
    assert "if (!nzchar(emit)) {\n" in (p / "analysis/numbers/make_numbers.R").read_text()     # Air's braces
    sh(p, "add", "-A")
    sh(p, "commit", "-qm", "formatted")
    committed = numbers_add.cmd_add_numbers(p)
    assert "analysis/numbers/make_numbers.R" in committed and "analysis/numbers/make_numbers.py" in committed
    assert "change it by hand" not in capsys.readouterr().out
    for rel in ("analysis/numbers/make_numbers.R", "analysis/numbers/make_numbers.py"):
        text = (p / rel).read_text()
        assert "KIT_NUMBERS_EMIT" not in text and code_format.is_formatted(p, rel, text) is True


def test_a_typed_path_to_the_kits_emitter_is_rewritten(tmp_path):
    p = project(tmp_path, languages="[r, python]", py=KIT_PATH_PY, r=KIT_PATH_R)
    numbers_add.cmd_add_numbers(p)
    assert '"numbers_emit", "analysis/numbers/numbers_emit.py")' in (p / "analysis/numbers/make_numbers.py").read_text()
    assert (p / "analysis/numbers/make_numbers.R").read_text().startswith('source("analysis/numbers/numbers_emit.R")')


def test_a_rerun_does_nothing_and_other_users_of_the_variable_are_named(tmp_path, capsys):
    p = project(tmp_path)
    write(p / "analysis/numbers/test_make_numbers.py", "import os\nos.environ['KIT_NUMBERS_EMIT'] = 'x'\n")
    sh(p, "add", "-A")
    sh(p, "commit", "-qm", "a test of the numbers script")
    numbers_add.cmd_add_numbers(p)
    assert "these files also use KIT_NUMBERS_EMIT" in capsys.readouterr().out
    head = sh(p, "rev-parse", "HEAD")
    assert numbers_add.cmd_add_numbers(p) == [] and sh(p, "rev-parse", "HEAD") == head
    assert "are all there" in capsys.readouterr().out


def test_a_script_in_another_form_is_left_with_instructions(tmp_path, capsys):
    p = project(tmp_path, py="import my_loader\nmy_loader.emit([])\n")
    committed = numbers_add.cmd_add_numbers(p)
    assert "analysis/numbers/make_numbers.py" not in committed
    assert (p / "analysis/numbers/make_numbers.py").read_text() == "import my_loader\nmy_loader.emit([])\n"
    assert "doesn't recognise: change it by hand" in capsys.readouterr().out


def test_refusals(tmp_path):
    with pytest.raises(KitError, match="analysis/params.yml is missing; run scaffold.py add-params first"):
        numbers_add.cmd_add_numbers(project(tmp_path / "a", params=None))
    p = project(tmp_path / "b", params=PARAMS + "# Elsewhere\nnumbers_tex: 'paper/other.tex'\n")
    with pytest.raises(KitError, match="has numbers_tex: 'paper/other.tex' but research.yml has"):
        numbers_add.cmd_add_numbers(p)
    q = project(tmp_path / "c")
    write(q / "analysis/numbers/numbers_emit.py", "# our own emitter\n")
    sh(q, "add", "-A")
    sh(q, "commit", "-qm", "own")
    with pytest.raises(KitError, match="exists and is not the kit's emitter"):
        numbers_add.cmd_add_numbers(q)
    s = project(tmp_path / "d", languages="[r, python]")
    with pytest.raises(KitError, match="make_numbers.R is missing"):
        numbers_add.cmd_add_numbers(s)


def test_an_edited_emitter_is_kept(tmp_path, capsys):
    p = project(tmp_path)
    write(p / "analysis/numbers/numbers_emit.py", (SCRIPTS / "numbers_emit.py").read_text() + "# our edit\n")
    sh(p, "add", "-A")
    sh(p, "commit", "-qm", "edit")
    numbers_add.cmd_add_numbers(p)
    assert (p / "analysis/numbers/numbers_emit.py").read_text().endswith("# our edit\n")
    assert "kept analysis/numbers/numbers_emit.py: it differs from this kit's copy" in capsys.readouterr().out


def test_a_failure_rolls_everything_back(tmp_path, monkeypatch):
    p = project(tmp_path)
    head = sh(p, "rev-parse", "HEAD")
    real = numbers_add.write_exact

    def write_then_fail(path, text):
        real(path, text)
        if path.name == "make_numbers.py":
            raise OSError("disk full")
    monkeypatch.setattr(numbers_add, "write_exact", write_then_fail)
    with pytest.raises(KitError, match="disk full\nadd-numbers: rolled back"):
        numbers_add.cmd_add_numbers(p)
    assert sh(p, "rev-parse", "HEAD") == head and sh(p, "status", "--porcelain") == ""
    assert not (p / "analysis/numbers/numbers_emit.py").exists()


def test_the_cli(tmp_path, capsys):
    p = project(tmp_path)
    assert scaffold.main(["add-numbers", "--project", str(p)]) == 0
    assert "add-numbers: committed" in capsys.readouterr().out
