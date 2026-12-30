import json
import re
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
REVIEW = KIT / "plugins" / "kit" / "templates" / "review"
PLACEHOLDERS = {"PROJECT", "START", "START_HOW", "HEAD", "REVIEWED", "STATE", "FILES", "CONTEXT", "PLAN", "AUTHOR",
                "CODE_MAP", "REQUIREMENTS", "CODE_RULES_FILE", "REVIEW_RULES", "SHORT_FORMS", "EXCEPTIONS", "SETTINGS"}


def objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object":
            yield node
        for v in node.values():
            yield from objects(v)
    elif isinstance(node, list):
        for v in node:
            yield from objects(v)


def test_schema_is_strict():
    """Structured output needs every property required and no extra properties, at every level."""
    schema = json.loads((REVIEW / "findings.schema.json").read_text())
    found = list(objects(schema))
    assert len(found) == 2                                  # the answer and one finding
    for obj in found:
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])


def test_brief_placeholders_are_exactly_the_known_ones():
    text = (REVIEW / "brief.md").read_text()
    assert set(re.findall(r"\{\{([A-Z_]+)\}\}", text)) == PLACEHOLDERS


def test_the_categories_are_the_schemas():
    import codex_review
    schema = json.loads((REVIEW / "findings.schema.json").read_text())
    enum = schema["properties"]["findings"]["items"]["properties"]["category"]["enum"]
    assert "rule" in enum and set(enum) == codex_review.CATEGORIES


def test_the_brief_asks_for_the_requirements_with_category_rule():
    text = (REVIEW / "brief.md").read_text()
    req = text.split("## Requirements to check\n", 1)[1].split("\n## ", 1)[0]
    assert "{{REQUIREMENTS}}" in req
    flat = " ".join(req.split())
    for part in ("rules these files set for code, parameters, tests, the pipeline and paper outputs",
                 "asking, approvals, chat, and when Claude commits", "(`frozen.yml`, `renv.lock`) is in scope",
                 '`"${CLAUDE_PLUGIN_ROOT}/bin/kit" …` commands are Claude\'s steps',
                 "category is `rule`, unless it is also a `code bug` or a `wrong number`",
                 "quotes the rule and names its file (for a rule from an imported file, that file)",
                 "An `@path` in a `CLAUDE.md` imports that file, relative to that `CLAUDE.md`'s folder",
                 "records, with its reason, is not a violation", "A rule the change doesn't touch is not a finding."):
        assert part in flat, part
    assert "Skip code style and formatting that no listed requirement sets." in text
    assert "Skip style and formatting." not in text
