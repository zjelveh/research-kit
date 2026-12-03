"""Structural checks for every kit skill (Phase 2 conventions)."""
import re
from pathlib import Path

import pytest
import yaml

KIT = Path(__file__).resolve().parents[2]
SKILLS = KIT / "plugins" / "kit" / "skills"
SCRIPTS = KIT / "plugins" / "kit" / "scripts"
EXPECTED = {"writing", "slides", "checkpoint", "learn", "notes", "lit", "numbers", "new-project", "review", "figures",
            "code", "tables", "release"}
PRIVATE = ("/" + "projects/", "/" + "home/", "(user" + ", 20")  # built from parts: this file is scanned by the leak check


def skill_files():
    return sorted(SKILLS.glob("*/SKILL.md"))


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, f"{path}: missing YAML frontmatter"
    return yaml.safe_load(m.group(1)), text


def test_expected_skills_exist():
    assert {p.parent.name for p in skill_files()} == EXPECTED


@pytest.mark.parametrize("path", skill_files(), ids=[p.parent.name for p in skill_files()])
def test_frontmatter_and_size(path):
    fm, text = frontmatter(path)
    assert fm["name"] == path.parent.name
    assert fm["description"].startswith("Use when")
    assert len(text.splitlines()) < 500
    assert fm.get("disable-model-invocation", False) is False
    assert "Done when" in text and "Stop and ask" in text


@pytest.mark.parametrize("path", skill_files(), ids=[p.parent.name for p in skill_files()])
def test_referenced_scripts_and_links_exist(path):
    _, text = frontmatter(path)
    for name in re.findall(r'bin/kit"? ([\w]+\.py)', text):
        assert (SCRIPTS / name).is_file(), f"{path}: references missing script {name}"
    for link in re.findall(r"\]\(([\w./-]+\.md)\)", text):
        assert (path.parent / link).is_file(), f"{path}: broken link {link}"
    assert not re.findall(r"(?<!\$\{CLAUDE_PLUGIN_ROOT\}/)bin/kit", text), f"{path}: call the launcher by ${{CLAUDE_PLUGIN_ROOT}}"
    for bad in (*PRIVATE, ".venv/bin/python"):
        assert bad not in text, f"{path}: contains {bad!r}"


def test_supporting_files_have_no_plugin_variables():
    """${CLAUDE_PLUGIN_ROOT} is substituted only in SKILL.md bodies; other files Claude reads keep it literal."""
    for f in SKILLS.rglob("*.md"):
        if f.name != "SKILL.md":
            assert "CLAUDE_PLUGIN_ROOT" not in f.read_text(), f


def test_defaults_exist_and_carry_no_personal_lines():
    d = KIT / "plugins" / "kit" / "defaults"
    for rel in ("rules.md", "writing-voice.md", "writing-patterns.md", "slides-style.md", "figure-style.md", "table-style.yml",
                "venues/undecided.md", "referee-checklist.md"):
        text = (d / rel).read_text()
        assert not any(b in text for b in PRIVATE), rel


def test_voice_checks_live_in_the_voice_file():
    voice = (KIT / "plugins" / "kit" / "defaults" / "writing-voice.md").read_text()
    assert "\n### Pre-send checks\n" in voice and "- [ ] No intensifiers" in voice
    assert "bail" not in voice and "An example voice" in voice
    writing = (SKILLS / "writing" / "SKILL.md").read_text()
    assert "Pre-send checks" in writing and "No intensifiers" not in writing


def test_writing_patterns_name_no_model_paper_and_carry_checks():
    patterns = (KIT / "plugins" / "kit" / "defaults" / "writing-patterns.md").read_text()
    assert "doi.org" not in patterns and "\n### Pre-send checks\n" in patterns
    assert "bail" not in patterns and "kit customize writing-patterns" in patterns


def test_the_voice_has_no_sentence_shape_rules():
    voice = (KIT / "plugins" / "kit" / "defaults" / "writing-voice.md").read_text()
    assert "### Sentences" not in voice and "One idea per sentence" not in voice
    assert "in the claim's home" in voice


def test_default_rules_fit_the_cap_and_allow_section_approval():
    from kitlib import load_limits
    rules = (KIT / "plugins" / "kit" / "defaults" / "rules.md").read_text()
    assert len(rules.encode()) <= load_limits()["rules_cap_bytes"]
    assert "a whole section read in context" in rules
    assert "/kit:code" in rules and "params.yml" in rules


def test_code_skill_reads_the_map_first_and_states_the_hard_rule():
    text = (SKILLS / "code" / "SKILL.md").read_text()
    assert text.index("**(hard rule)**") < text.index("## 1. Map first")
    assert text.index("code_map.py --project") < text.index("## 2.")
    assert "analysis/explore/YYYY-MM-DD-<topic>" in text and "check-ignore" in text and "# literal: <reason>" in text
    assert "--files" in text and "--all" in text and "scaffold.py add-params" in text
    for heading in ("## 1. Map first", "## 2. Where the code goes", "## 3. Parameters", "## 4. The library",
                    "## 5. Methods and settings", "## 6. Before showing the code"):
        assert heading in text


def test_checkpoint_reports_the_code_map_and_the_readme_lists_code():
    text = (SKILLS / "checkpoint" / "SKILL.md").read_text()
    assert "8. **Code map**" in text and "steps 1–8" in text
    readme = (KIT / "README.md").read_text()
    assert "| `/kit:code` |" in readme and "explore/" in readme and "/kit:figures, /kit:code," in readme


def test_a_declared_inputs_maker_is_a_rerunnable_build_in_the_docs(capsys):
    text = (SKILLS / "code" / "SKILL.md").read_text()
    section2 = text[text.index("## 2."):text.index("## 3.")]
    assert "An explore script is never the source of a paper number, nor is one through a declared input." in section2
    assert "Its maker is a build that one command reruns with no manual steps" in section2
    assert "never explore, scratch or archived code, never the paper's own code" in section2
    assert "A declared input's own maker is a build that one command reruns" in section2         # run-all rule 5
    assert "neither `# input-ok:` nor `release_ok:`" in section2
    assert "**Inputs to check:**" in text[:text.index("## 2.")]
    readme = (KIT / "README.md").read_text()
    assert "never explore, scratch or archived code, the paper's own code, or the paper's outputs" in readme
    assert "is never cleared: the maker moves" in (SKILLS / "release" / "SKILL.md").read_text()
    assert "**A declared input's maker is checked in this repo only**" in (
        KIT / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    import inputs
    with pytest.raises(SystemExit):
        inputs.main(["add", "--help"])
    assert "a build that one command reruns, another repo, or an outside source; never explore, scratch or archived " \
           "code" in " ".join(capsys.readouterr().out.split())


def test_code_skill_makes_the_library_the_released_code():
    text = (SKILLS / "code" / "SKILL.md").read_text()
    assert "the paper's code as it will be released" in text and "thin drivers" in text
    assert "**(hard rule)** A pipeline script defines no function" in text and "run-all script" in text
    assert "state/checks/<YYYY-MM-DD>-<topic>/" in text and "never in a new folder beside the project" in text
    assert "**Changing a definition**" in text and "including ones you mean to leave alone" in text
    assert "A changed definition has a user that needs the old one." in text


@pytest.mark.parametrize("path", skill_files(), ids=[p.parent.name for p in skill_files()])
def test_plugin_paths_a_skill_names_exist(path):
    _, text = frontmatter(path)
    for rel in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)", text):
        assert (KIT / "plugins" / "kit" / rel).exists(), f"{path}: no {rel} in the plugin"


# --- /kit:tables: the idiom catalogue (tables spec section 5) ---------------------------------------------------------
TABLES = SKILLS / "tables"
IDIOM_SECTIONS = ["What the reader compares", "Layout", "Cells", "Summary rows", "Variants", "Common faults",
                  "When a figure does better", "Exemplars", "Sources"]
FIGURE_IDIOMS = {p.stem for p in (KIT / "plugins" / "kit" / "defaults" / "idioms").glob("*.md")}


def idiom_files():
    return sorted((TABLES / "idioms").glob("*.md"))


def test_the_catalogue_has_idioms():
    assert len(idiom_files()) >= 10


@pytest.mark.parametrize("path", idiom_files(), ids=[p.stem for p in idiom_files()])
def test_an_idiom_file_has_its_frontmatter_sections_and_exemplars(path):
    fm, text = frontmatter(path)
    assert set(fm) == {"id", "name", "figure_alternative"} and fm["id"] == path.stem
    assert fm["figure_alternative"] == "none" or fm["figure_alternative"] in FIGURE_IDIOMS
    assert re.findall(r"(?m)^## (.+)$", text) == IDIOM_SECTIONS
    exemplars = text.split("## Exemplars\n")[1].split("\n## ")[0]
    items = re.findall(r"(?m)^- (.+)$", exemplars)
    assert 2 <= len(items) <= 4, f"{path.name}: {len(items)} exemplars"
    for item in items:
        assert re.search(r"\b(?:Table|Exhibit) [A-Z]*[\dIVXL]+(?:\.\d+)?[a-z]?\b", item), f"{path.name}: no table number: {item}"
        assert re.search(r"https://\S+$", item), f"{path.name}: no link at the end: {item}"
    assert "(Gelman et al. 2002" in text or "(Wainer 1995" in text


def test_the_index_lists_every_idiom_file_once():
    index = (TABLES / "idioms.md").read_text()
    listed = re.findall(r"(?m)^\| `([a-z0-9-]+)` \|", index)
    assert listed == sorted(set(listed), key=listed.index)
    assert set(listed) == {p.stem for p in idiom_files()}
    assert "## Kinds without an idiom" in index


def test_every_convention_by_field_names_its_source():
    text = (TABLES / "conventions-by-field.md").read_text()
    rules = [line for line in text.splitlines() if line.startswith("- ")]
    assert len(rules) > 50
    for line in rules:
        assert re.search(r"\((?:[^()]*https://[^()\s]+|seen in \d+ of \d+[^()]*)\)$", line), line


def test_numbers_points_to_tables_for_the_writer():
    numbers = (SKILLS / "numbers" / "SKILL.md").read_text()
    assert "/kit:tables" in numbers and "**Adding it:**" not in numbers
    assert "table" not in frontmatter(SKILLS / "numbers" / "SKILL.md")[0]["description"].split("blocked")[0]
    tables = (TABLES / "SKILL.md").read_text()
    assert "**Adding it:**" in tables and "scaffold.py add-tables" in tables and "tables.py render" in tables
    readme = (KIT / "README.md").read_text()
    assert "| `/kit:tables` |" in readme and "/kit:code, /kit:tables," in readme


# --- references spec: the lookup and the referee read -----------------------------------------------------------------
NOTICE = ("Adapted from Research Desk's paper-critique skill (github.com/najikay/claude-research-skills), Copyright 2026 "
          "Naji Kayal, Apache License 2.0; changed for the kit's levels, notes and checklist.")


def section(text, heading, end="\n### "):
    i = text.index(heading)
    j = min(k for k in (text.find(end, i + 1), text.find("\n## ", i + 1), len(text)) if k > 0)
    return text[i:j]


def test_writing_has_the_referee_read():
    text = (SKILLS / "writing" / "SKILL.md").read_text()
    assert len(text.splitlines()) < 500
    assert "| A referee's read of a draft | 5.7 |" in text
    read = section(text, "### 5.7 Referee read")
    assert read.splitlines()[1] == NOTICE
    for step in ("uncommitted changes, stop and ask", "Build every main file (5.6)",
                 'check_bib.py --project "${CLAUDE_PROJECT_DIR}" --lookup', "names the entries not checked",
                 "The read starts once the user approves it",
                 "notes/reviews/<YYYY-MM-DDTHHMM>-referee-<paper head>/", "`brief.md`", "fresh context",
                 '"${CLAUDE_PLUGIN_ROOT}/bin/kit" which referee-checklist', "`Decisions` section", "writes nothing there",
                 "not independent", "`report.md`", "`verdicts.md`", "no `meta.json`", "One approval covers the batch",
                 "accept", "reject", "defer", "Commit the report folder in the code repo"):
        assert step in read, step
    for part in ("How it reads", "Claims against evidence", "Major issues", "Minor issues", "Questions a referee will ask",
                 "What is strong", "Three changes", "References", "What this read could not check", "Decisions"):
        assert f"**{part}" in read, part
    for verdict in ("`supported`", "`partly`", "`unsupported`", "`overstated`", "`unverified`"):
        assert verdict in read
    for rule in ("No paper the draft doesn't already cite is named", "No praise as padding", "tied to a line"):
        assert rule in read
    assert "Done when" in read and "Stop and ask" in read and "prose committed" in read
    assert "a referee's read of a draft before a submission" in frontmatter(SKILLS / "writing" / "SKILL.md")[0]["description"]


def test_the_referee_checklist_has_its_groups_and_one_question_per_line():
    text = (KIT / "plugins" / "kit" / "defaults" / "referee-checklist.md").read_text()
    assert re.findall(r"^## (.+)$", text, re.M) == ["The claim", "Design", "Inference", "Specification",
                                                     "Data and measurement", "Scope", "Presentation"]
    assert "kit customize referee-checklist" in text
    rules = [x for x in text[text.index("\n## "):].splitlines() if x and not x.startswith("## ")]
    assert len(rules) >= 25 and all(x.startswith("- ") and x.endswith("?") for x in rules)


def test_lit_runs_the_lookup_with_its_timeout():
    text = (SKILLS / "lit" / "SKILL.md").read_text()
    assert '"${CLAUDE_PLUGIN_ROOT}/bin/kit" check_bib.py --project "${CLAUDE_PROJECT_DIR}" --lookup' in text
    assert "600-second timeout" in text and "more than 300 cited entries" in text
    for verdict in ("`mismatch`", "`partial`", "`not found`", "`not confirmed`", "`unchecked`", "`not looked up`",
                    "`duplicate`", "`not cited`", "`year differs`"):
        assert verdict in text, verdict
    assert "without `--lookup`" in text and "IP address" in text and "the cache keeps the finished entries" in text
    for marker in ("pubstate", "addendum", "annotation", "in progress", "revise and resubmit", "R&R", "preliminary",
                   "do not cite", "do not circulate"):
        assert marker in text, marker
    learn = (SKILLS / "learn" / "SKILL.md").read_text()
    assert '"${CLAUDE_PLUGIN_ROOT}/bin/kit" which referee-checklist' in learn


def test_research_desk_credit_and_licence_ship_with_the_plugin():
    import json
    lic = KIT / "plugins" / "kit" / "licenses" / "research-desk"
    assert "Apache License" in (lic / "LICENSE").read_text() and "Naji Kayal" in (lic / "NOTICE").read_text()
    head = (SCRIPTS / "bib_lookup.py").read_text()[:3000]
    assert "Research Desk" in head and "Copyright 2026 Naji Kayal" in head and "licenses/research-desk/LICENSE" in head
    plugin = json.loads((KIT / "plugins" / "kit" / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["license"] == "MIT AND Apache-2.0"
    readme = (KIT / "README.md").read_text()
    assert "Research Desk" in readme and "Naji Kayal" in readme and "plugins/kit/licenses/research-desk" in readme
    assert "`referee-checklist`" in readme
    issues = (KIT / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    assert "## Reference lookup (`check_bib.py --lookup`)" in issues
