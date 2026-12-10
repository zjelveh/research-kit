"""README and KNOWN-ISSUES name lit (lit spec §7)."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def test_the_readme_lists_lit():
    readme = (REPO / "README.md").read_text()
    for part in ("claude plugin install lit@research-kit", "poppler", "Python 3.11", "`/lit:search`", "`/lit:retrieve`",
                 "`library_proxy`", "`library_search`",
                 "plugins/lit/licenses/research-desk", "plugins/kit/licenses/research-desk",
                 "plugins/lit/KNOWN-ISSUES.md", "~/.local/share/lit", "claude plugin uninstall lit@research-kit"):
        assert part in readme, part


def test_known_issues_for_both_plugins():
    lit = (REPO / "plugins" / "lit" / "KNOWN-ISSUES.md").read_text()
    for head in ("## Limits and the queue", "## Search", "## Records and papers", "## Verify", "## Web strands",
                 "## Retrieval", "## The identity check", "## Find-copy agents", "## The library list and the inbox",
                 "## The reference lookup"):
        assert head in lit, head
    kit = (REPO / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    assert "## Reference lookup (`check_bib.py --lookup`)" in kit and "runs in the lit plugin" in kit
