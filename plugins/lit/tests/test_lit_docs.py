"""The READMEs, the guide and KNOWN-ISSUES name lit (lit spec §7; lit usage spec §9; README overhaul spec)."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
LIT = REPO / "plugins" / "lit"


def test_the_readme_lists_lit():
    readme = (REPO / "README.md").read_text()
    for part in ("claude plugin install lit@research-kit", "Python 3.11", "`/lit:search`", "`/lit:screen`", "`/lit:retrieve`",
                 "plugins/lit/licenses/research-desk", "plugins/kit/licenses/research-desk",
                 "plugins/lit/KNOWN-ISSUES.md", "(plugins/lit/README.md)", "`/lit:collection`"):
        assert part in readme, part
    install = (REPO / "guide" / "install.md").read_text()
    for part in ("poppler", "`library_proxy`", "`library_search`", "~/.local/share/lit",
                 "claude plugin uninstall lit@research-kit", "`collection`"):
        assert part in install, part


def test_lits_own_readme():
    """lit's README ships with the plugin: what lit is, its skills, the lookup, time and tokens, settings, folders."""
    readme = (LIT / "README.md").read_text()
    for part in ("claude plugin install lit@research-kit", "poppler", "Python 3.11", "`/lit:search`", "`/lit:screen`",
                 "`/lit:retrieve`", "`criteria.md`", "`review.csv`", "`prisma.md`", "`prisma.tex`", "`prisma.json`", "`included.csv`",
                 "`library_proxy`", "`library_search`", "~/.local/share/lit", "`check_bib.py --lookup`",
                 "licenses/research-desk", "(KNOWN-ISSUES.md)",
                 "`lit usage`", "`lit usage --run <run>`", "`cleanupPeriodDays`",
                 "waiting on rate limits, retries and pacing", "changes the cache's format", "`/lit:collection`",
                 "`lit.toml`", "`lit collection find`", "words, not meaning"):
        assert part in readme, part
    assert "\n## Time and tokens\n" in readme and "Nothing from the draft is sent" in readme
    assert "Crossref" in next(x for x in readme.splitlines() if x.startswith("- It checks each cited entry"))
    assert "\n## Changing the defaults\n" in (REPO / "guide" / "customizing.md").read_text()


def test_known_issues_for_both_plugins():
    lit = (REPO / "plugins" / "lit" / "KNOWN-ISSUES.md").read_text()
    for head in ("## Limits and the queue", "## Search", "## Records and papers", "## Verify", "## Web strands",
                 "## Retrieval", "## Screening", "## The identity check", "## Find-copy agents",
                 "## The library list and the inbox", "## The collection",
                 "## The reference lookup", "## Time and tokens"):
        assert head in lit, head
    assert "**A SIGTERM while the views are rebuilt**" in lit.split("## Time and tokens", 1)[1]
    kit = (REPO / "plugins" / "kit" / "KNOWN-ISSUES.md").read_text()
    assert "## Reference lookup (`check_bib.py --lookup`)" in kit and "runs in the lit plugin" in kit


def test_the_screening_s_known_issues_and_its_readme_section():
    lit = (LIT / "KNOWN-ISSUES.md").read_text()
    issues = lit.split("\n## Screening\n", 1)[1].split("\n## ", 1)[0]
    for part in ("**Counts are of papers.**", "**The interval**", "**`review.csv`**", "**A merged paper**",
                 "**The quote check reads poppler's text.**", "**Numbers are compared as they are written.**",
                 "**A scan's quotes**", "**A decision at full text is on one PDF.**", "**The sample at full text is small,**",
                 "`inbox`, `screen`"):
        assert part in (issues if part.startswith("**") else lit), part
    readme = (LIT / "README.md").read_text()
    section = readme.split("\n## `/lit:screen`\n", 1)[1].split("\n## ", 1)[0]
    for part in ("actions send nothing", "two agents", "random sample", "95% interval", "in full", "checks each exclusion",
                 "`readers = 2`", "looks every quote up", "means reading a PDF", "the model of your session", "`included.csv`"):
        assert part in section, part
    for text in (issues, section, (REPO / "README.md").read_text()):
        assert not any(dash in text for dash in ("\u2013", "\u2014"))


def test_the_lookup_and_a_doi_answered_with_another_doi():
    """lit spec §7.1: the lookup asks Crossref for such a DOI; KNOWN-ISSUES drops the entry and names DataCite DOIs."""
    lit = (REPO / "plugins" / "lit" / "KNOWN-ISSUES.md").read_text()
    lookup = lit.split("## The reference lookup", 1)[1].split("\n## ", 1)[0]
    assert "isn't caught by the lookup" not in lookup
    assert "**DataCite DOIs**" in lookup and "Zenodo" in lookup and "`partial`" in lookup
    assert "to OpenAlex and Crossref as `mailto`" in lookup
    head = (REPO / "plugins" / "lit" / "scripts" / "lit_lookup.py").read_text().split('"""')[1]
    assert "Crossref" in head
    assert "Crossref sees only the DOI of an entry that OpenAlex answered with another DOI's record, and " \
        "contact_email as mailto when set." in " ".join(head.split())


def test_the_collection_section_and_its_known_issues():
    """Collection spec §6, §8: the README's section says what leaves the machine and what Dropbox receives."""
    readme = (LIT / "README.md").read_text()
    head = "\n## `/lit:collection`\n"
    assert readme.index("\n## `/lit:retrieve`\n") < readme.index(head) < readme.index("\n## The reference lookup\n")
    section = readme.split(head, 1)[1].split("\n## ", 1)[0]
    for part in ("### What leaves the machine", "### What Dropbox receives", 'collection = "in"', "~/Dropbox/lit-collection",
                 "never in the collection folder", "can't remove"):
        assert part in section, part
    settings = readme.split("\n## Settings\n", 1)[1].split("\n## ", 1)[0]
    assert "| `collection` |" in settings
    issues = (LIT / "KNOWN-ISSUES.md").read_text().split("\n## The collection\n", 1)[1].split("\n## ", 1)[0]
    for part in ("**Words, not meaning.**", "**PDF pages.**", "**Scans**", "**A renamed or copied computer.**",
                 "**A project that goes out**"):
        assert part in issues, part
    for text in (section, settings, issues):
        assert not any(dash in text for dash in ("\u2013", "\u2014"))


def test_versions_of_one_paper_in_the_readme_and_known_issues():
    """Collection spec §3.6 (lit 0.7.4): the README's row on what leaves the machine for a comparison, and the known
    limits; the identity check's stricter rule for no first author or an institution."""
    readme = (LIT / "README.md").read_text()
    section = readme.split("\n## `/lit:collection`\n", 1)[1].split("\n## ", 1)[0]
    assert "the candidate's DOI, or its OpenAlex ID, PMID or arXiv ID when it has no DOI, to get its abstract" in section
    assert "lit sends no request when it joins two files of the same paper" in section
    issues = (LIT / "KNOWN-ISSUES.md").read_text()
    collection = issues.split("\n## The collection\n", 1)[1].split("\n## ", 1)[0]
    for part in ("**Two files of one paper that lit doesn't join.**", "**Two editions joined as one paper.**",
                 "**Comparisons of versions.**", "**An answer that comes late.**", "Companion papers"):
        assert part in collection, part
    identity = issues.split("\n## The identity check\n", 1)[1].split("\n## ", 1)[0]
    assert "the file passes only with every title word" in identity and "An unknown author counts as found" not in identity
    for text in (section, collection, identity):
        assert not any(dash in text for dash in ("\u2013", "\u2014"))
