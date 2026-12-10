"""README and KNOWN-ISSUES name lit (lit spec §7; lit usage spec §9)."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def test_the_readme_lists_lit():
    readme = (REPO / "README.md").read_text()
    for part in ("claude plugin install lit@research-kit", "poppler", "Python 3.11", "`/lit:search`", "`/lit:retrieve`",
                 "`library_proxy`", "`library_search`",
                 "plugins/lit/licenses/research-desk", "plugins/kit/licenses/research-desk",
                 "plugins/lit/KNOWN-ISSUES.md", "~/.local/share/lit", "claude plugin uninstall lit@research-kit",
                 "`lit usage`", "`lit usage --run <run>`", "`cleanupPeriodDays`",
                 "waiting on rate limits, retries and pacing", "changes the cache's format"):
        assert part in readme, part
    assert readme.index("## Time and tokens") < readme.index("## Changing the defaults")


def test_known_issues_for_both_plugins():
    lit = (REPO / "plugins" / "lit" / "KNOWN-ISSUES.md").read_text()
    for head in ("## Limits and the queue", "## Search", "## Records and papers", "## Verify", "## Web strands",
                 "## Retrieval", "## The identity check", "## Find-copy agents", "## The library list and the inbox",
                 "## The reference lookup", "## Time and tokens"):
        assert head in lit, head
    assert "**A SIGTERM while the views are rebuilt**" in lit.split("## Time and tokens", 1)[1]
    kit = (REPO / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    assert "## Reference lookup (`check_bib.py --lookup`)" in kit and "runs in the lit plugin" in kit
