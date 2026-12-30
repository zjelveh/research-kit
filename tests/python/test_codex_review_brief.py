"""The filled brief's "Requirements to check" and "Project context" (Codex requirements spec §2, §4)."""
import os
import re
from pathlib import Path

from build_fixture import git, write
from codex_review import fill_brief, settings_changed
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


# -- code rules spec §7.3: names and comments, and the exceptions a change adds ---------------------------------------

def test_the_brief_asks_for_names_and_comments_against_the_review_only_rules(tmp_path):
    import code_rules
    p = code_project(tmp_path)
    body = section(brief(p), "Names and comments")
    assert f"`{PLUGIN_ROOT / 'scripts' / 'code_rules.yml'}`" in body and "category `rule`" in body
    for text in code_rules.review_rules():
        assert f"- {text}\n" in body
    assert "Short forms a name may use: `se`, `sd`, `ci`," in body and "`k` (the kit's). The project adds none." in body
    cfg = p / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text() + "code:\n  short_forms: [scm, loo]\n")
    assert "`k` (the kit's), and `scm`, `loo` (the project's)." in section(brief(p), "Names and comments")


def test_outside_a_kit_project_the_names_and_comments_rules_dont_apply(tmp_path):
    p = code_project(tmp_path)
    (p / ".claude" / "research.yml").unlink()
    body = section(brief(p), "Names and comments")
    assert "- none: this repo isn't a research-kit project" in body and "`se`" not in body


def test_a_python_file_that_does_not_parse_is_named_in_the_exceptions(tmp_path):
    p = code_project(tmp_path)
    write(p / "analysis" / "b.py", "y = (0  # allowed: kept\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "half made")
    body = section(brief(p), "Names and comments")
    assert "- `analysis/b.py`: Python that doesn't parse, so its exceptions aren't listed" in body
    assert "kept" not in body


def test_the_brief_lists_each_exception_the_change_adds(tmp_path):
    p = code_project(tmp_path)
    assert "The change adds these exceptions" in brief(p) and section(brief(p), "Names and comments").rstrip().endswith(
        "- none")
    write(p / "analysis" / "a.R", 'x <- 4  # literal: the seed of record\ns <- "# allowed: in a string"\n')
    write(p / "analysis" / "b.py", "# print(y)  # allowed: shows the call\ny = 0\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "escapes")
    body = section(brief(p), "Names and comments")
    assert "- `analysis/a.R:1`: `# literal: the seed of record`" in body
    assert "- `analysis/b.py:1`: `# allowed: shows the call`" in body and "in a string" not in body


def test_the_changed_settings_are_listed_with_their_comments(tmp_path):
    p = code_project(tmp_path)
    write(p / "state" / "DECISIONS.md", "# Decisions\n")
    write(p / "analysis" / "params.yml", "# Parameters (research-kit).\n\n# Window (D-012).\ndays: 21\n# Gone.\nold: 1\n")
    write(p / "analysis" / "b.R", "# Loans.\nx <- loans(7)\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "one")
    write(p / "analysis" / "params.yml", "# Parameters (research-kit).\n\n# Window (D-020).\ndays: 35\n"
          "# Visits (moved).\nweek: 7\n# Far (moved).\nfar: 8\n")
    write(p / "analysis" / "b.R", "# Loans.\nx <- loans(param('week'))\n")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "two")
    assert settings_changed(p, "HEAD~1", "HEAD").split("\n") == [
        "- `days`: was `21`, now `35`. Comment: Window (D-020). Comment before: Window (D-012).",
        "- `week`: new, `7`. Comment: Visits (moved). The removed line with this value: `x <- loans(7)`",
        "- `far`: new, `8`. Comment: Far (moved). No removed line of code has this value.",
        "- `old`: removed, was `1`. Comment: Gone."]
    assert settings_changed(p, "HEAD", "HEAD") == "- none"


def test_a_changed_mark_is_listed_with_the_comment_before(tmp_path):
    p = code_project(tmp_path)
    write(p / "state" / "DECISIONS.md", "# Decisions\n")
    for mark in ("proposed", "look"):
        write(p / "analysis" / "params.yml", f"# Parameters (research-kit).\n\n# Window ({mark}).\ndays: 21\n")
        git(p, "add", "-A")
        git(p, "commit", "-q", "-m", mark)
    body = section(brief(p), "Settings and decisions")
    assert "- `days`: `21`. Comment: Window (look). Comment before: Window (proposed).\n" in body
    assert "`(moved)`" in body and "category `rule`" in body


def test_a_change_without_settings_says_none(tmp_path):
    assert "removes:\n- none\n" in section(brief(code_project(tmp_path)), "Settings and decisions")
