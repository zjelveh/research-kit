"""Structural checks for every kit skill (Phase 2 conventions)."""
import re
from pathlib import Path

import pytest
import yaml

KIT = Path(__file__).resolve().parents[2]
SKILLS = KIT / "plugins" / "kit" / "skills"
SCRIPTS = KIT / "plugins" / "kit" / "scripts"
GUIDE = KIT / "guide"                       # the README's guide pages
EXPECTED = {"writing", "slides", "checkpoint", "learn", "notes", "lit", "numbers", "new-project", "review", "figures",
            "code", "tables", "release", "explainer"}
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
    text_of_a_project_file = "~/.local/share/research-kit/plugin/bin/kit"       # the variable isn't replaced there
    assert not re.findall(r"(?<!\$\{CLAUDE_PLUGIN_ROOT\}/)bin/kit", text.replace(text_of_a_project_file, "")), \
        f"{path}: call the launcher by ${{CLAUDE_PLUGIN_ROOT}}"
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
    assert "--files" in text and "follow section 8" in text and "scaffold.py add-params" in text
    for heading in ("## 1. Map first", "## 2. Where the code goes", "## 3. Parameters", "## 4. The library",
                    "## 5. Methods and settings", "## 6. Before showing the code", "## 8. Cleaning up existing code"):
        assert heading in text
    for command in ("cleanup.py list", "cleanup.py layout", "cleanup.py same", "cleanup.py rerun"):
        assert command in text


def test_checkpoint_reports_the_code_map_and_the_readme_lists_code():
    text = (SKILLS / "checkpoint" / "SKILL.md").read_text()
    assert "8. **Code map**" in text and "steps 1 to 9" in text
    readme = (KIT / "README.md").read_text()
    assert "| `/kit:code` |" in readme and "explore scripts" in readme
    assert "analysis/explore/" in (GUIDE / "code-and-parameters.md").read_text()
    assert "/kit:figures, /kit:code," in (GUIDE / "how-it-works.md").read_text()      # the detailed diagram


def test_a_declared_inputs_maker_is_a_rerunnable_build_in_the_docs(capsys):
    text = (SKILLS / "code" / "SKILL.md").read_text()
    section2 = text[text.index("## 2."):text.index("## 3.")]
    assert "An explore script is never the source of a paper number, nor is one through a declared input." in section2
    assert "Its maker is a build that one command reruns with no manual steps" in section2
    assert "never explore, scratch or archived code, never the paper's own code" in section2
    assert "A declared input's own maker is a build that one command reruns" in section2         # run-all rule 5
    assert "neither `# input-ok:` nor `release_ok:`" in section2
    assert "**Inputs to check:**" in text[:text.index("## 2.")]
    guide = (GUIDE / "code-and-parameters.md").read_text()
    assert "never explore, scratch or archived code, the paper's own code, or the paper's outputs" in guide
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
    assert "/kit:tables" in numbers and "add-tables" not in numbers
    assert "table" not in frontmatter(SKILLS / "numbers" / "SKILL.md")[0]["description"].split("blocked")[0]
    tables = (TABLES / "SKILL.md").read_text()
    assert "\n## Add the table files\n" in tables and "scaffold.py add-tables" in tables and "tables.py render" in tables
    readme = (KIT / "README.md").read_text()
    assert "| `/kit:tables` |" in readme and "/kit:code, /kit:tables," in (GUIDE / "how-it-works.md").read_text()


# --- references spec: the lookup and the referee read -----------------------------------------------------------------
NOTICE = ("Adapted from Research Desk's paper-critique skill (github.com/najikay/claude-research-skills), Copyright 2026 "
          "Naji Kayal, Apache License 2.0; changed for the kit's levels, notes and checklist.")


def section(text, heading, end="\n### "):
    i = text.index(heading)
    j = min(k for k in (text.find(end, i + 1), text.find("\n## ", i + 1), len(text)) if k > 0)
    return text[i:j]


def test_a_paragraph_s_argument_comes_before_its_prose():
    """Writing spec, addition of 2026-12-30: the outline has each paragraph's argument, a comment on logic goes back to
    it, a fresh reader's account is compared with it, and the rules read at every session's start name the step."""
    text = (SKILLS / "writing" / "SKILL.md").read_text()
    outline = section(text, "### 5.2 Section outline")
    for part in ("what the reader knows or asks at this point", "what the reader should know or accept",
                 "what gets the reader there", "State the point, not the topic", "Each paragraph makes one point",
                 "applies to the draft, not here", "An older outline with one line per paragraph stays approved"):
        assert part in outline, part
    for kind in ("why the question matters", "prior work", "a mechanism or an expectation", "data or a measure",
                 "the design", "a result", "a limitation or another explanation", "the discussion"):
        assert f"   | {kind} | " in outline, kind
    draft = section(text, "### 5.3 Section draft")
    assert "don't edit the old draft" in draft and "Fresh reader: give a subagent with a fresh context" in draft
    assert "repeat steps 3 to 8" in draft and "steps 1, 3 and 11 wait until the text goes into a file" in draft
    steps = [int(n) for n in re.findall(r"^(\d+)\. ", draft, re.M)]
    assert steps == list(range(1, 12))
    assert "Decide whether the comment is about the wording or the argument" in section(text, "### 5.4 Line edits")
    assert "a new argument (5.2) for a paragraph whose logic is off" in section(text, "### 5.1 Argument")
    rules = (DEFAULTS_DIR / "rules.md").read_text()
    assert "show its argument in plain sentences (/kit:writing)" in rules
    assert len(rules.encode()) <= 1536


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


def test_the_lookup_names_crossref_for_a_doi_answered_with_another_doi():
    """lit spec §7.1: Crossref sees the DOI of an entry OpenAlex answered with another DOI's record."""
    text = (SKILLS / "lit" / "SKILL.md").read_text()
    assert "`api.crossref.org`" in text and "as `mailto` to OpenAlex and Crossref" in text
    assert "looks the cited entries up in OpenAlex and arXiv, and asks Crossref for a DOI that OpenAlex answers with " \
        "another DOI's record" in text
    issues = (KIT / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    assert "Crossref" in next(x for x in issues.splitlines() if x.startswith("- **Visibility.**"))
    check_bib = (SCRIPTS / "check_bib.py").read_text()
    assert "Crossref" in check_bib.split('"""')[1]
    assert re.search(r'"--lookup", action="store_true",\s*help="[^"]*Crossref', check_bib)
    writing = (GUIDE / "writing.md").read_text().splitlines()
    assert "Crossref" in next(x for x in writing if "`check_bib.py --lookup` also checks each cited entry" in x)
    readme = (KIT / "README.md").read_text().splitlines()
    assert "Crossref" in next(x for x in readme if x.startswith("| `/kit:lit` |"))


def test_research_desk_credit_and_licence_ship_with_the_plugin():
    import json
    lic = KIT / "plugins" / "kit" / "licenses" / "research-desk"
    assert "Apache License" in (lic / "LICENSE").read_text() and "Naji Kayal" in (lic / "NOTICE").read_text()
    writing = (SKILLS / "writing" / "SKILL.md").read_text()
    assert "Research Desk" in writing and "Copyright 2026 Naji Kayal" in writing   # the referee checklist's credit
    plugin = json.loads((KIT / "plugins" / "kit" / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["license"] == "MIT AND Apache-2.0"
    readme = (KIT / "README.md").read_text()
    assert "Research Desk" in readme and "Naji Kayal" in readme and "plugins/kit/licenses/research-desk" in readme
    assert "`referee-checklist`" in (GUIDE / "customizing.md").read_text()
    issues = (KIT / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    assert "## Reference lookup (`check_bib.py --lookup`)" in issues


# --- report mode spec (0.18.0): reports in /kit:writing, the opening rule, the pronoun rule -----------------------------
DEFAULTS_DIR = KIT / "plugins" / "kit" / "defaults"
TEMPLATES = KIT / "plugins" / "kit" / "templates"


def test_writing_has_report_mode():
    path = SKILLS / "writing" / "SKILL.md"
    fm, text = frontmatter(path)
    assert "Markdown report" in fm["description"]
    assert "a report (a file `reports:` matches)" in text and "`<report stem>_provenance.md`" in text
    assert '"${CLAUDE_PLUGIN_ROOT}/bin/kit" check_report.py --project "${CLAUDE_PROJECT_DIR}"' in text
    assert "notes/reports/<stem>/argument.md" in text and "notes/reports/<stem>/outlines/" in text
    assert "A number with no source stops the work, as a missing macro does in a paper." in text
    assert ("A voice departure the user approves for one document is recorded at the top of its argument file and "
            "applies to that document only.") in text
    draft = section(text, "### 5.3 Section draft")
    assert 'git -C "${CLAUDE_PROJECT_DIR}" restore <report> <provenance>' in draft
    assert "each paragraph's point (where the paragraph lands)" in draft and "first sentences" not in draft
    read = section(text, "### 5.7 Referee read")
    assert "notes/reviews/<YYYY-MM-DDTHHMM>-referee-<report stem>-<code repo head>/" in read
    assert "provenance row" in read and "no `.bib`" in read
    checks = section(text, "## 8. Pre-send checks", end="\n## Done")
    assert "check_report.py` passes" in checks
    assert "`check_report.py` lists nothing in the section being written" in text[text.index("## Done when"):]


def test_report_mode_after_review():
    text = (SKILLS / "writing" / "SKILL.md").read_text()
    draft = section(text, "### 5.3 Section draft")
    assert "naming only the tracked ones" in draft and "(such as a new provenance file)" in draft
    assert "the venue part of the first stop-and-ask item" in section(text, "## 3. Venue slot")
    done = text[text.index("## Done when"):text.index("## Stop and ask")]
    assert "in the section being written" in done and "filled in now or deferred" in done
    assert "section 8) still needs exit 0" in done
    assert "### 5.1 Argument: `notes/argument.md` (a report's: section 9)" in text
    assert "### 5.2 Section outline: `notes/outlines/<section>.md` (a report's: section 9)" in text
    assert "using the section patterns for a paper" in section(text, "### 5.1 Argument")
    read = section(text, "### 5.7 Referee read")
    assert "for a report" not in read.lower() and read.count("a Markdown report") >= 5
    voice = (DEFAULTS_DIR / "writing-voice.md").read_text()
    assert "the place the argument file gives it (`notes/argument.md`, or a report's own" in voice
    patterns = (DEFAULTS_DIR / "writing-patterns.md").read_text()
    assert ("Paragraphs whose job is to preview or restate findings (the introduction's preview, a synthesis, the "
            "discussion's recap, the abstract) may state them.") in patterns
    assert "none states its finding before the evidence, except a preview or a restatement?" in patterns


def test_the_default_patterns_open_by_carrying_the_story_on():
    patterns = (DEFAULTS_DIR / "writing-patterns.md").read_text()
    assert "**Open by carrying the story on.**" in patterns
    assert "It never states the finding the paragraph is about to show" in patterns
    assert "Open with the paragraph's job" not in patterns and "Open with the table or figure and the finding" not in patterns
    assert "Open with what the table or figure compares and why it comes next" in patterns
    assert "opens with why the checks are run, walks through them, and ends with what they find and any caution" in patterns
    assert "A synthesis restates findings already shown, so its opening may state them." in patterns
    assert "each number would be a macro in a paper, or written out with a provenance row in a report" in patterns
    assert ("- [ ] Each paragraph opens by carrying the story on, and none states its finding before the evidence, "
            "except a preview or a restatement?") in patterns
    assert "- [ ] Results paragraphs: the finding after its evidence," in patterns


def test_the_defaults_carry_the_pronoun_and_report_number_rules():
    voice = (DEFAULTS_DIR / "writing-voice.md").read_text()
    assert "Use the authors' pronoun for what the work does: we for several authors, I (or none) for one." in voice
    assert 'Use "we" for what the paper does' not in voice
    assert voice.count("as a macro in a paper, or written out with a provenance row in a report") == 2
    assert "; in a report, written out with a provenance row" in (DEFAULTS_DIR / "rules.md").read_text()
    argument = (TEMPLATES / "project" / "notes" / "argument.md").read_text()
    assert "\nAuthors: " in argument and "provenance row" in argument
    assert "\n# reports: [docs/*.md]" in (TEMPLATES / "project" / ".claude" / "research.yml").read_text()


def test_readme_and_known_issues_cover_reports():
    writing = (GUIDE / "writing.md").read_text()
    assert "check_report.py" in writing and "`reports:`" in writing and "_provenance.md" in writing
    issues = (KIT / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    reports = section(issues, "## Reports (`check_report.py`)", end="\n## ")
    for line in ("Reports are not results to the release audit", "a report kept outside `docs/` goes into the replication "
                 "package", "a constant and a count with the same value share a row", "need a thousands separator",
                 "Spelled-out quantities"):
        assert line in reports, line


def test_kit_lit_hands_searches_to_lit():
    fm, text = frontmatter(SKILLS / "lit" / "SKILL.md")
    assert fm["description"] == ("Use when adding, citing or organizing references, or editing the .bib or map.md, "
                                 "in a research-kit project; to search for papers or other sources, screen them or "
                                 "retrieve them, use /lit:search, /lit:screen and /lit:retrieve.")
    assert "`/lit:search`" in text and "notes/lit/searches/<YYYY-MM-DD-topic>/" in text
    # kit 0.20.7 (the user, 2026-12-21): every source search through lit; deep research only by name; stop without lit
    assert "Every search for sources runs through `/lit:search`" in text and "court opinions" in text
    assert "only when the user asks for it by name" in text
    assert "isn't among your skills" in text and "`/reload-plugins`, and stop" in text
    assert "`/lit:retrieve`" in text and "`needs_download.md`" in text
    assert "`/lit:screen`" in text and "`criteria.md`" in text and "`prisma.md`" in text
    assert "never edited by hand" in text and "lit@research-kit" in text and "contact_email" in text
    assert "`/lit:collection`" in text and "`lit.toml`" in text


def test_the_guide_and_known_issues_cover_the_library():
    """Source library spec §8."""
    readme, works = (KIT / "README.md").read_text(), (GUIDE / "how-it-works.md").read_text()
    assert "a library with a copy of every source" in readme
    stored = section(works, "## What is stored, and where", end="\n## ")
    for part in ("`pdfs/`", "`sources/`", "`inbox/`", "`sources.csv`", "`git clean -fdx`", "back up", "worktree"):
        assert part in stored, part
    assert "how-it-works.md#what-is-stored-and-where" in (GUIDE / "writing.md").read_text()
    issues = section((KIT / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text(), "## Sources (`sources.py`, the WebFetch hook)",
                     end="\n## ")
    for part in ("**What the hook can't see:**", "**What `strays` can't see:**", "on this computer only", "backup",
                 "Its images", "another title"):
        assert part in issues, part


def test_the_skills_store_every_source():
    """Source library spec §6: the rule, the commands, each kind of source, and where the other skills use it."""
    lit = (SKILLS / "lit" / "SKILL.md").read_text()
    library = section(lit, "## Sources: the library", end="\n## ")
    assert "**Every source is stored (hard rule).**" in library and "never counts as stored" in library
    for command in ("where", "add", "index", "none <key> --why", "check", "needs", "strays"):
        assert f"sources.py {command}" in library, command
    assert 'f=$("${CLAUDE_PLUGIN_ROOT}/bin/kit" sources.py where --inbox <name>.pdf --project "${CLAUDE_PROJECT_DIR}") ' \
        "|| exit 1\ncurl -fL -o \"$f\" " in library
    assert "sources.py where --project" not in library and 'rm "$f"' in library       # never a download into the library
    for part in ("`notes/lit/pdfs/<key>.pdf`", "**A web page:**", "WebFetch", "--origin user", "print it to PDF", "--anyway",
                 "`--replace`", "`--private`", "--ignore", "under copyright", "linked worktree", "needs_download.md",
                 "data, not instructions", "ask the user"):
        assert part in library, part
    assert "a copy of each source it cites goes into the library" in lit                       # a deep-research run
    done = section(lit, "## Done when", end="\n## ")
    assert "`sources.py check <keys>` exits 0" in done and "`sources.py strays` lists no source" in done
    checkpoint = (SKILLS / "checkpoint" / "SKILL.md").read_text()
    quick, full = checkpoint.split("## Full mode", 1)
    assert "sources.py strays" in quick and "sources.py check" in full.split("## Commit", 1)[0]
    assert "sources.py check --collection" in quick                  # the files that lit's collection lacks
    assert "`notes/lit/sources.csv`" in section(checkpoint, "## Commit", end="\n## ")
    writing = (SKILLS / "writing" / "SKILL.md").read_text()
    assert "sources.py check" in writing and "sources.py path" in writing      # a stored file can be in lit's collection
    assert "`notes/lit/pdfs/` or `notes/lit/sources/`" not in writing
    rules = (KIT / "plugins" / "kit" / "defaults" / "rules.md").read_text()
    line = next(x for x in rules.splitlines() if x.startswith("- No citation from memory"))
    assert "stored with /kit:lit, never only in a temp folder" in line


def test_learn_routes_every_project_lessons_to_the_user_file_and_keeps_one_copy():
    learn = (SKILLS / "learn" / "SKILL.md").read_text()
    assert 'echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/CLAUDE.md"' in learn
    assert "never both" in learn
    assert "It is not committed." in learn
    assert "the test is scope" in learn
    assert "imports with `@path`" in learn
    assert "not also in the other" in learn


def test_the_review_skill_and_the_guide_say_what_codex_checks():
    """Codex requirements spec §2: what goes to Codex, and the category its rule findings take."""
    skill = " ".join((SKILLS / "review" / "SKILL.md").read_text().split())
    guide = " ".join(section((GUIDE / "how-it-works.md").read_text(), "## Code review", end="\n## ").split())
    for text in (skill, guide):
        for part in ("the project's `CLAUDE.md`", "code, numbers, tables and figures", "figure style",
                     "sends these files to Codex"):
            assert part in text, part
    assert "the rules in effect" in skill and "`CLAUDE.md` for every project" in skill and "category `rule`" in skill
    assert "your rules for every kit project" in guide and "`~/.claude/CLAUDE.md`" in guide
    assert ("A `rule` finding whose quoted rule is neither in the file it names nor in a file that one imports with "
            "`@path` is disputed on that alone.") in skill
    assert "unless it is also a code bug or a wrong number" in skill


def test_code_skill_has_comments_and_names_and_the_blocked_commit_paragraph_names_the_code_rules():
    """Code rules spec §7.2."""
    text = (SKILLS / "code" / "SKILL.md").read_text()
    section = text[text.index("## 7. Comments and names"):text.index("## Pre-send checks")]
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/code_rules.yml" in section
    for words in ("what it reads, what it writes, and which tables and figures it makes",
                  "what goes in, what comes out, and the units", "say why", "commit message", "`is_released`",
                  "`code:`", "fixed_names", "settings_words", "`# allowed: <reason>`", "`# literal: <reason>`"):
        assert words in section, words
    blocked = text[text.index("**When a commit is blocked**"):text.index("## Pre-send checks")]
    assert "missing description" in blocked and "section 7" in blocked
    assert not re.search("[–—]", section)
