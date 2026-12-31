"""The files the kit copies into projects meet the code rules and are formatted (code rules spec §8): each is checked
as a new file at the place the kit copies it to, in a project with the scaffold's settings, after its placeholders are
filled with a sample name."""
import pytest

import code_format
import lint_code
import references
import scaffold
from build_fixture import CONFIG, git, minimal_project, write
from kitlib import PLUGIN_ROOT

NUMBERS = 'run("analysis/numbers/make_numbers.R")\nrun("analysis/numbers/make_numbers.py")'
VALUES = {"PYPKG": "demo", "RPKG": "demo", "PROJECT": "Sample Study", "NUMBERS": NUMBERS}
COPIES = [                                                   # (the kit's file, where a project gets it)
    ("templates/params/params.R", "analysis/params.R"),
    ("templates/params/params.py", "analysis/params.py"),
    ("templates/run_all/run_all.R", "analysis/run_all.R"),
    ("templates/run_all/run_all.py", "analysis/run_all.py"),
    ("templates/lang/r/analysis/numbers/make_numbers.R", "analysis/numbers/make_numbers.R"),
    ("templates/lang/python/analysis/numbers/make_numbers.py", "analysis/numbers/make_numbers.py"),
    ("templates/lib/load.R", "analysis/R/load.R"),
    ("templates/tables/tex_tables.R", "analysis/R/tex_tables.R"),
    ("templates/tables/tex_tables.R", "pkg/r/R/tex_tables.R"),
    ("templates/tables/tex_tables.py", "analysis/py/tex_tables.py"),
    ("templates/tables/tex_tables.py", "pkg/python/src/demo/tex_tables.py"),
    ("templates/tables/plain_tables.R", "analysis/R/plain_tables.R"),
    ("templates/tables/plain_tables.R", "pkg/r/R/plain_tables.R"),
    ("templates/tables/plain_tables.py", "analysis/py/plain_tables.py"),
    ("templates/tables/plain_tables.py", "pkg/python/src/demo/plain_tables.py"),
    ("templates/pkg/r/tests/testthat.R", "pkg/r/tests/testthat.R"),
    ("templates/pkg/python/src/{{PYPKG}}/__init__.py", "pkg/python/src/demo/__init__.py"),
    ("templates/explainer/page_check.R", "notes/explainers/idea_check.R"),
    ("templates/explainer/page_check.py", "notes/explainers/idea_check.py"),
    ("templates/explainer/example_check.py", "notes/explainers/pupils_check.py"),
    ("scripts/numbers_emit.R", "analysis/numbers/numbers_emit.R"),
    ("scripts/numbers_emit.py", "analysis/numbers/numbers_emit.py"),
    ("scripts/check_inputs.R", "analysis/check_inputs.R"),
    ("scripts/check_inputs.py", "analysis/check_inputs.py"),
]


def project_with(root, kit, rel):
    """A project holding only this copy, with the scaffold's settings and every library folder."""
    folders = ["analysis/R", "analysis/py", "pkg/r/R", "pkg/python/src/demo"]
    config = CONFIG.replace("languages: [r]", "languages: [r, python]").replace(
        "packages: {}", 'packages: {r: "demo", python: "demo"}') + f"library: [{', '.join(folders)}]\n"
    p = minimal_project(root, config)
    for folder in folders:
        (p / folder).mkdir(parents=True, exist_ok=True)
    write(p / "analysis" / "params.yml", "# Parameters (research-kit).\n")
    write(p / "analysis" / "explore" / "params.yml", "# Parameters (research-kit).\n")
    write(p / "air.toml", code_format.TOOLS["r"].text)
    write(p / "ruff.toml", code_format.TOOLS["python"].text)
    write(p / rel, scaffold.render((PLUGIN_ROOT / kit).read_text(encoding="utf-8"), VALUES))
    git(p, "init", "-q", "-b", "main")
    return p


def test_every_copied_code_file_is_listed():
    templates = {f.relative_to(PLUGIN_ROOT).as_posix() for f in (PLUGIN_ROOT / "templates").rglob("*")
                 if f.suffix in (".R", ".py") and "__pycache__" not in f.parts}
    assert templates <= {kit for kit, _ in COPIES}


@pytest.mark.parametrize("kit,rel", COPIES, ids=[rel for _, rel in COPIES])
def test_a_copy_is_formatted_with_the_scaffolds_settings(tmp_path, kit, rel):
    p = project_with(tmp_path, kit, rel)
    assert code_format.is_formatted(p, rel, (p / rel).read_text(encoding="utf-8")) is True


@pytest.mark.parametrize("kit,rel", COPIES, ids=[rel for _, rel in COPIES])
def test_a_copy_passes_the_commit_check_as_a_new_file(tmp_path, kit, rel):
    p = project_with(tmp_path, kit, rel)
    assert lint_code.changed(p, [rel], base=None) == []


@pytest.mark.parametrize("kit", sorted({kit for kit, _ in COPIES} | {"templates/project/analysis/params.yml"}))
def test_a_copy_cites_no_decision_plan_or_spec(kit):
    """A project can't edit the kit's copies, and the package's build doesn't change them."""
    lines = (PLUGIN_ROOT / kit).read_text(encoding="utf-8").split("\n")
    assert [r.text for line in lines for r in references.Reader().references(line)] == []


@pytest.mark.parametrize("kit", sorted({kit for kit, _ in COPIES}))
def test_the_comments_have_no_dashes(kit):
    text = (PLUGIN_ROOT / kit).read_text(encoding="utf-8")
    assert "—" not in text and "–" not in text
