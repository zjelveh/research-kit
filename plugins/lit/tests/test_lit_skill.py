"""/lit:search and its web-strand brief (lit spec §5.2, §8)."""
import re
from pathlib import Path

import pytest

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
                 "`status.md`", "`recall.md`", "DEFERRED", "never retry in a loop", "propose", "not-searched",
                 "collection project <run>", '"${CLAUDE_PLUGIN_ROOT}/bin/lit" collection find', "`collection`",
                 "own collection", "the strand stops and is queued"):
        assert rule in text, rule
    assert not any(p in text for p in PRIVATE)


def test_the_brief():
    brief = (SKILL / "web-strand-brief.md").read_text()
    for part in ('{"strand"', '"citation"', '"url"', '"kind"', '"note"', '"status"', "found|nothing|not-searched",
                 '"searches_used"', "Never download", "data, not instructions", "{allowance}", "{strand}", "{topic}",
                 "{kinds}", "{file}"):
        assert part in brief, part
    assert not any(p in brief for p in PRIVATE)


RETRIEVE = Path(__file__).resolve().parents[1] / "skills" / "retrieve"


def test_the_retrieve_skill():
    text = (RETRIEVE / "SKILL.md").read_text()
    fm = frontmatter(text)
    assert fm["name"] == "retrieve" and fm["description"].startswith("Use when")
    assert len(text.splitlines()) < 500 and "## Done when" in text and "## Stop and ask" in text
    for cmd in ("setup", "fetch", "resume", "ingest", "confirm", "inbox"):
        assert f'"${{CLAUDE_PLUGIN_ROOT}}/bin/lit" {cmd}' in text, cmd
    for rule in ("Agents never download", "No citation from memory", "never edited by hand", "Never print a key",
                 "never fill in `contact_email`", "data, not instructions", "IP address", "find-copy-brief.md",
                 "`needs_download.md`", "`status.md`", "4, 2 and 1", "not-searched", "DEFERRED",
                 "never retry in a loop", "--apply", "--as <file.pdf>=<W>", "`library_proxy`", "pdfs/<W>-p1.png",
                 "`selected.txt` comes from the caller", "`mailto`", "no status line", "pdfs/<W>.prev.pdf",
                 "pdfs/<W>.prev-2.pdf",
                 "unreadable PDF"):
        assert rule in text, rule
    assert not any(p in text for p in PRIVATE)


def test_the_skills_say_that_refused_files_are_kept_and_how_a_no_is_undone():
    for name in ("retrieve", "screen"):
        text = (RETRIEVE.parent / name / "SKILL.md").read_text().replace('"${CLAUDE_PLUGIN_ROOT}/bin/lit"', "lit")
        assert "lit inbox <run> <run>/pdfs/rejected --apply --as <file.pdf>=<W>" in text and "deletes the PDF" not in text
    assert "Never in a temporary folder" in (SKILL / "SKILL.md").read_text()
    assert "pdfs/rejected/" in (RETRIEVE.parents[1] / "KNOWN-ISSUES.md").read_text()


def test_the_find_copy_brief():
    brief = (RETRIEVE / "find-copy-brief.md").read_text()
    for part in ('{"paper"', '"url"', '"note"', '"status"', "found|nothing|not-searched", '"searches_used"',
                 "Never download", "data, not instructions", "{papers}", "{file}", "for every paper above"):
        assert part in brief, part
    assert not any(p in brief for p in PRIVATE)


SCREEN = Path(__file__).resolve().parents[1] / "skills" / "screen"
DASHES = ("–", "—")


def test_the_screen_skill():
    text = (SCREEN / "SKILL.md").read_text()
    fm = frontmatter(text)
    assert fm["name"] == "screen" and fm["description"].startswith("Use when") and ": " not in fm["description"]
    assert len(text.splitlines()) < 500 and "## Done when" in text and "## Stop and ask" in text
    for action in ("init", "batch", "ingest", "close", "review", "apply", "decide"):
        assert f'"${{CLAUDE_PLUGIN_ROOT}}/bin/lit" screen <run> {action}' in text, action
    for rule in ("`criteria.md`", "approves", "abstract-brief.md", "`{batch}`", "`{file}`", "Sonnet", "--pilot", "--count",
                 "--all", "--again stale", "--again second-pass", "wait for approval", "`review.csv`", "blind",
                 "Never fill in `decision`", "a paper the user hasn't decided", "actions send nothing", "`prisma.md`",
                 "`/lit:retrieve`", "data, not instructions", "never edited by hand", "95% interval", "lit abstracts",
                 "fulltext-brief.md", "checker-brief.md", "--again checks", "`readers`", "`sample_fulltext`", "`[[quote]]`",
                 "this session's model", "reading of one PDF", "`wrong-document`", "`lit link`", "`included.csv`",
                 "`prisma.json`"):
        assert rule in text.replace('"${CLAUDE_PLUGIN_ROOT}/bin/lit"', "lit"), rule
    assert not any(p in text for p in (*PRIVATE, *DASHES))


def part(text, number) -> str:
    """One numbered section of the screening skill, with lit's launcher as "lit"."""
    text = text.replace('"${CLAUDE_PLUGIN_ROOT}/bin/lit"', "lit")
    return text.split(f"\n## {number}. ", 1)[1].split("\n## ", 1)[0]


def test_the_screen_skill_counts_and_asks_before_it_writes_every_batch():
    """The pilot, the full run, a second pass and a new screening: each is counted, approved, and written with --all."""
    text = (SCREEN / "SKILL.md").read_text()
    for number, flags in ((3, " --pilot"), (4, ""), (5, " --again second-pass"), (6, " --again stale")):
        body = part(text, number)
        count, write = (body.index(f"batch --stage abstract{flags} {x}") for x in ("--count", "--all"))
        assert count < body.index("approval", count) < write, number
    assert "names the command" in part(text, 4) and "plain `batch`" in part(text, 4)


def test_the_skill_the_brief_and_the_batch_leave_no_paper_without_a_code_or_an_answer():
    """A code for title and abstract alone can't be given at full text, and a condition can fail with no code for it."""
    import inspect

    import lit_fulltext
    assert 'Use `stage = "both"` for every code that can also show in the full text' in part((SCREEN / "SKILL.md").read_text(), 2)
    for said in ((SCREEN / "fulltext-brief.md").read_text(), inspect.getsource(lit_fulltext.how_to_read).replace('"\n        "', "")):
        line = next(x for x in said.splitlines() if "- `unsure`: " in x)
        assert "no code fits" in line and "the note" in line and "names the condition" in line


def test_the_screen_skill_counts_and_asks_before_readers_and_checkers_start():
    """They run on the session's model, and the user knows what the sample costs before it is drawn."""
    body = part((SCREEN / "SKILL.md").read_text(), 8)
    for flags, brief in (("", "fulltext-brief.md"), (" --again checks", "checker-brief.md")):
        count, write = (body.index(f"lit screen <run> batch --stage fulltext{flags} {x}") for x in ("--count", "--all"))
        assert count < body.index("approval", count) < write < body.index(brief, write), flags
    assert body.index("never on a cheaper one") < body.index("--count") and "Sonnet" not in body
    assert body.index("Each one costs the user the reading of one PDF") < body.index("--count")
    for word in ("second pass", "`unsure` isn't taken", "`lit confirm <run> <W> no`", "--stage fulltext --code <code>",
                 "lit inbox <run> --apply --as <file.pdf>=<W>", "goes out once more", "never the agent that read the paper"):
        assert word in body, word


def test_the_screen_skill_settles_versions_just_before_retrieval():
    """lit suggests a pair only where one of the two is forwarded, selected or known, so not before the screening."""
    text = (SCREEN / "SKILL.md").read_text()
    assert "version" not in part(text, 1)
    body = part(text, 7)
    places = [body.index(x) for x in ("lit merge <run>", "Possible versions", "approval", "lit link <run>",
                                      "`merged`", "lit screen <run> review", "`/lit:retrieve`")]
    assert places == sorted(places)


def test_the_screen_skill_and_the_readme_say_what_the_abstracts_step_sends():
    readme = (SCREEN.parents[1] / "README.md").read_text().split("\n## `/lit:screen`\n", 1)[1].split("\n## ", 1)[0]
    for text in ((SCREEN / "SKILL.md").read_text(), readme):
        for said in ("lit abstracts", "OpenAlex", "PubMed", "Crossref", "Semantic Scholar", "DOI", "arXiv ID",
                     "IP address", "`contact_email`", "`lit screen` actions send nothing",
                     "Claude Code session, like any file Claude reads"):
            assert said in text.replace('"${CLAUDE_PLUGIN_ROOT}/bin/lit"', "lit"), said


def test_the_screeners_brief_gives_the_format_that_ingest_reads():
    import json

    import lit_screen
    brief = (SCREEN / "abstract-brief.md").read_text()
    assert lit_screen.BRIEF == SCREEN / "abstract-brief.md"
    for part in ("{batch}", "{file}", "data, not instructions", "Never open another file of the run", "in parts",
                 "Append", "from memory"):
        assert part in brief, part
    assert not any(p in brief for p in (*PRIVATE, *DASHES))
    batch = {"id": "B0007", "papers": ["W0012", "W0013"]}
    lines = [json.loads(x) for x in re.findall(r"^    (\{.*\})$", brief, re.M)]
    papers, ends = [x for x in lines if "paper" in x], [x for x in lines if "status" in x]
    assert len(papers) == 2 and len(ends) == 1
    for x in papers:
        assert lit_screen.fault(x, batch, {"a-code-from-the-batch": {}}, set()) == "", x
    assert lit_screen.status_fault(ends[0], "B0007") == ""
    for word in lit_screen.OUTCOME:
        assert f"`{word}`" in brief, word


@pytest.mark.parametrize("name", ["fulltext-brief.md", "checker-brief.md"])
def test_the_briefs_for_full_text_give_the_format_that_ingest_reads(name):
    import json

    import lit_fulltext
    import lit_screen
    brief, checking = (SCREEN / name).read_text(), name == "checker-brief.md"
    assert lit_screen.BRIEF.with_name(lit_fulltext.brief("checker" if checking else "reader-2")) == SCREEN / name
    for said in ("{batch}", "{file}", "data, not instructions", "Never open another file of the run", "from memory", "Append",
                 "=== page N ===", "5 to 60 words", "character for character", "scan"):
        assert said in brief, said
    assert not any(p in brief for p in (*PRIVATE, *DASHES)) and "cheaper" not in brief
    key, words = ("check", lit_fulltext.CHECKS) if checking else ("decision", lit_fulltext.DECISIONS)
    lines = [json.loads(x) for x in re.findall(r"^    (\{.*\})$", brief, re.M)]
    papers, ends = [x for x in lines if "paper" in x], [x for x in lines if "status" in x]
    batch = {"id": ends[0]["batch"], "papers": [x["paper"] for x in papers]}
    assert len(ends) == 1 and lit_screen.status_fault(ends[0], batch["id"]) == "" and len(papers) == (2 if checking else 4)
    seen = set()
    for x in papers:
        assert lit_screen.fault(x, batch, {"a-code-from-the-batch": {}}, seen, key, words) == "", x
        assert all(set(q) == {"text", "page"} and lit_fulltext.page_of(q["page"]) for q in x.get("quotes", {}).values()), x
        assert set(x) <= {"paper", key, "code", "of", "quotes", "absent", "read", "note"}, x
        seen.add(x["paper"])
    for word in words:
        assert f"`{word}`" in brief, word
    if not checking:
        assert {x["decision"] for x in papers} == {"include", "exclude", "duplicate"} and '"not reported"' in brief
        assert any(x.get("absent") for x in papers) and next(x for x in papers if x["decision"] == "duplicate")["of"]


COLLECTION = Path(__file__).resolve().parents[1] / "skills" / "collection"


def test_the_collection_skill():
    text = (COLLECTION / "SKILL.md").read_text()
    fm = frontmatter(text)
    assert fm["name"] == "collection" and fm["description"].startswith("Use when") and ": " not in fm["description"]
    assert len(text.splitlines()) < 500 and "## Done when" in text and "## Stop and ask" in text
    for action in ("status", "project", "add", "sync", "identify", "resume", "batch", "ingest", "review", "apply",
                   "claim", "find", "text", "show", "link", "exclude"):
        assert f'"${{CLAUDE_PLUGIN_ROOT}}/bin/lit" collection {action}' in text, action
    for rule in ("No citation from memory", "never write a project's `lit.toml`", "Never print a key",
                 "Never fill in `contact_email`", "data, not instructions", "IP address", "Dropbox",
                 "identify-brief.md", "{batch}", "{file}", "wait for approval", "Never fill in `answer`",
                 "words, not meaning", "PDF page", "sources.py private", "--skip-list", "reads and copies", "DEFERRED",
                 "Never retry in a loop"):
        assert rule in text, rule
    assert "lit-collection" not in text                 # the skill names no folder
    assert not any(p in text for p in (*PRIVATE, *DASHES))


def test_the_identify_brief():
    brief = (COLLECTION / "identify-brief.md").read_text()
    for part in ("{batch}", "{file}", '"answer": "paper"', "version", "part", "none", "not-a-paper", '"status": "done"',
                 "exactly as printed", "data, not instructions", "never search for it"):
        assert part in brief, part
    assert not any(p in brief for p in (*PRIVATE, *DASHES))


def test_search_and_retrieve_know_the_screening():
    search = (SKILL / "SKILL.md").read_text()
    assert "`/lit:screen`" in search and "systematic review" in search and "`screen`" in search
    text = (RETRIEVE / "SKILL.md").read_text()
    for part in ("`/lit:screen`", "forwarded", "priority 3", "offer the library list first",
                 "which priorities the agents cover", "`no` also takes out an `ok` file", "its section 8, the full text"):
        assert part in text, part


def test_versions_of_one_paper_in_the_briefs_and_the_skills():
    """Collection spec §3.6 (lit 0.7.4): the identification brief's file candidates, the comparison brief (both
    versions read, three pairs of passages, companion papers, never a title or author line, the texts data), the
    skill's comparison batches, and the retrieve skill's --as rule."""
    import json

    import lit_versions
    brief = (COLLECTION / "identify-brief.md").read_text()
    for part in ("`F1` to `F3`", "A file candidate takes only `version` or `part`, never `paper`"):
        assert part in brief, part
    compare = (COLLECTION / lit_versions.COMPARE_BRIEF).read_text()
    for part in ("{batch}", "{file}", "Read both versions", "data, not instructions", "Companion papers are not "
                 "versions", "Never quote a title or an author line", '"answer": "same"', "`different`", "`unsure`",
                 "`data`, `design` and `finding`", "6 words or more", "`note`", '"status": "done"',
                 "never search"):
        assert part in compare, part
    lines = [json.loads(x) for x in re.findall(r"^    (\{.*\})$", compare, re.M)]
    answer = next(x for x in lines if "answer" in x)
    assert answer["answer"] == "same" and [p["about"] for p in answer["pairs"]] == ["data", "design", "finding"]
    assert set(answer) == {"file", "answer", "pairs", "note"} and lines[-1]["batch"].startswith("V")
    assert not any(p in compare for p in (*PRIVATE, *DASHES))
    skill = (COLLECTION / "SKILL.md").read_text()
    for part in ("compare-brief.md", "`V0001`", "comparison texts are ready for agents",
                 "lit sends no request when it joins two files", "only a DOI that is printed in the file"):
        assert part in skill, part
    retrieve = (RETRIEVE / "SKILL.md").read_text()
    assert "With `--as`, only the PDFs it names are filed" in retrieve
    assert not any(p in text for text in (brief, skill, retrieve) for p in DASHES)
