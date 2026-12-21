"""The filled brief's "Requirements to check" and "Project context" (Codex requirements spec §2, §4)."""
import os
import re
from pathlib import Path

from build_fixture import git, write
from codex_review import fill_brief
from kitlib import PLUGIN_ROOT
from review_fixture import code_project, head

SKILLS = ("code", "numbers", "tables", "figures")
TOUCHES = "where the change touches it"


def brief(p):
    p = p.resolve()                           # as review() passes it
    return fill_brief(p, git(p, "rev-parse", "HEAD~1").strip(), "given with --base", head(p), head(p), False,
                      ["analysis/a.R"], None, None)


def section(text, title):
    """The body of the brief's `## title` section, up to the next `## `."""
    return text.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def listed(text):
    """The paths of the "Requirements to check" list, in order."""
    return [Path(m) for m in re.findall(r"`(/[^`]+)`", section(text, "Requirements to check"))]


def personal():
    return Path(os.environ["KIT_PERSONAL_DIR"])


def user_file():
    return Path(os.environ["CLAUDE_CONFIG_DIR"]) / "CLAUDE.md"


def test_the_requirements_come_before_what_to_look_for(tmp_path):
    text = brief(code_project(tmp_path))
    assert text.index("## Requirements to check\n") < text.index("## What to look for\n")


def test_the_default_rules_are_listed_without_a_personal_file(tmp_path):
    paths = listed(brief(code_project(tmp_path)))
    assert paths[0] == PLUGIN_ROOT / "defaults" / "rules.md"
    assert not any(personal() in p.parents for p in paths)


def test_the_personal_rules_file_replaces_the_default(tmp_path):
    rules = write(personal() / "rules.md", "- my rule\n")
    paths = listed(brief(code_project(tmp_path)))
    assert paths[0] == rules and PLUGIN_ROOT / "defaults" / "rules.md" not in paths


def test_the_users_every_project_file_is_listed_only_when_it_exists(tmp_path):
    p = code_project(tmp_path)
    assert user_file() not in listed(brief(p))
    write(user_file(), "- fail hard\n")
    assert user_file() in listed(brief(p))


def test_the_users_file_defaults_to_the_claude_folder_in_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    f = write(home / ".claude" / "CLAUDE.md", "- fail hard\n")
    assert f in listed(brief(code_project(tmp_path)))


def test_the_projects_claude_file_is_listed_only_when_it_exists(tmp_path):
    p = code_project(tmp_path)
    assert p.resolve() / "CLAUDE.md" not in listed(brief(p))
    write(p / "CLAUDE.md", "# Hard rules\n")
    assert p.resolve() / "CLAUDE.md" in listed(brief(p))


def test_the_four_skills_are_listed_and_exist(tmp_path):
    text = brief(code_project(tmp_path))
    paths = listed(text)
    for name in SKILLS:
        skill = PLUGIN_ROOT / "skills" / name / "SKILL.md"
        assert skill in paths and skill.is_file(), skill
    lines = section(text, "Requirements to check").splitlines()
    for name in SKILLS:
        line = next(line for line in lines if f"/skills/{name}/SKILL.md`" in line)
        assert (TOUCHES in line) == (name != "code"), line


def test_the_figure_style_in_effect_is_listed_beside_its_skill_and_the_table_style_is_not(tmp_path):
    """The figures skill reads the figure style in full; the table style only seeds a new paper's params.yml, whose
    table_* entries the tables skill names as the paper's style."""
    p = code_project(tmp_path)
    lines = section(brief(p), "Requirements to check").splitlines()
    assert f"`{PLUGIN_ROOT / 'defaults' / 'figure-style.md'}`" in next(l for l in lines if "/skills/figures/" in l)
    figure = write(personal() / "figure-style.md", "# my figure style\n")
    table = write(personal() / "table-style.yml", "table_digits: 3\n")
    paths = listed(brief(p))
    assert figure in paths and PLUGIN_ROOT / "defaults" / "figure-style.md" not in paths
    assert table not in paths and PLUGIN_ROOT / "defaults" / "table-style.yml" not in paths


def test_a_relative_claude_config_dir_is_listed_as_an_absolute_path(tmp_path, monkeypatch):
    p = code_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "rel")
    write(tmp_path / "rel" / "CLAUDE.md", "- fail hard\n")
    assert tmp_path.resolve() / "rel" / "CLAUDE.md" in [q.resolve() for q in listed(brief(p))]


def test_every_listed_path_is_absolute_and_exists(tmp_path):
    p = code_project(tmp_path)
    write(p / "CLAUDE.md", "# Hard rules\n")
    write(user_file(), "- fail hard\n")
    write(personal() / "rules.md", "- my rule\n")
    paths = listed(brief(p))
    assert len(paths) == 8                    # rules, two CLAUDE.md, four skills, the figure style
    for path in paths:
        assert path.is_absolute() and path.is_file(), path


def test_outside_a_kit_project_there_are_no_requirements(tmp_path):
    p = code_project(tmp_path)
    (p / ".claude" / "research.yml").unlink()
    write(p / "CLAUDE.md", "# Hard rules\n")
    write(user_file(), "- fail hard\n")
    body = section(brief(p), "Requirements to check")
    assert "- none" in body and "this section's instructions don't apply" in body and not listed(brief(p))


def test_no_placeholder_is_left(tmp_path):
    p = code_project(tmp_path)
    write(p / "CLAUDE.md", "# Hard rules\n")
    assert "{{" not in brief(p) and "}}" not in brief(p)
    (p / ".claude" / "research.yml").unlink()
    assert "{{" not in brief(p)


def test_project_context_lists_the_decisions_log_alone(tmp_path):
    p = code_project(tmp_path)
    write(p / "CLAUDE.md", "# Hard rules\n")
    write(p / "state" / "DECISIONS.md", "# Decisions\n")
    text = brief(p)
    context = text.split("Project context, to read where it bears on the change:\n", 1)[1].split("\n\n", 1)[0]
    assert context == f"- `{p.resolve() / 'state' / 'DECISIONS.md'}`"
    (p / "state" / "DECISIONS.md").unlink()
    assert "Project context, to read where it bears on the change:\n- none\n" in brief(p)


def test_outside_a_kit_project_the_project_claude_file_stays_in_the_context(tmp_path):
    """Only a kit project's brief lists the project's CLAUDE.md among the requirements, so elsewhere it stays where
    it was, beside the decisions log."""
    p = code_project(tmp_path)
    write(p / "CLAUDE.md", "# Hard rules\n")
    (p / ".claude" / "research.yml").unlink()
    text = brief(p)
    context = text.split("Project context, to read where it bears on the change:\n", 1)[1].split("\n\n", 1)[0]
    assert context == f"- `{p.resolve() / 'CLAUDE.md'}`"
