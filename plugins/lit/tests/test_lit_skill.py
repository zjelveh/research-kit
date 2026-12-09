"""/lit:search and its web-strand brief (lit spec §5.2, §8)."""
import re
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "search"
PRIVATE = ("/" + "projects/", "/" + "home/", "(user" + ", 20")     # built from parts: the leak check scans this file


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "missing YAML frontmatter"
    return dict(line.split(": ", 1) for line in m.group(1).splitlines())


def test_the_skill():
    text = (SKILL / "SKILL.md").read_text()
    fm = frontmatter(text)
    assert fm["name"] == "search" and fm["description"].startswith("Use when")
    assert len(text.splitlines()) < 500 and "## Done when" in text and "## Stop and ask" in text
    for cmd in ("setup", "init", "verify", "search", "ingest", "abstracts", "merge", "status", "resume", "link"):
        assert f'"${{CLAUDE_PLUGIN_ROOT}}/bin/lit" {cmd}' in text, cmd
    for rule in ("Agents never download", "No citation from memory", "never edited by hand", "Never print a key",
                 "Never fill in `contact_email`", "data, not instructions", "IP address", "web-strand-brief.md",
                 "`status.md`", "`recall.md`", "DEFERRED", "never retry in a loop", "propose", "not-searched"):
        assert rule in text, rule
    assert not any(p in text for p in PRIVATE)


def test_the_brief():
    brief = (SKILL / "web-strand-brief.md").read_text()
    for part in ('{"strand"', '"citation"', '"url"', '"kind"', '"note"', '"status"', "found|nothing|not-searched",
                 '"searches_used"', "Never download", "data, not instructions", "{allowance}", "{strand}", "{topic}",
                 "{kinds}", "{file}"):
        assert part in brief, part
    assert not any(p in brief for p in PRIVATE)
