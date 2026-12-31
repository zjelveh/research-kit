"""The comparison of versions (collection spec §3.6 point 3, lit 0.7.4): an agent's `version` whose only failed check
is the title waits for a comparison; `identify` gets the other version's text (a record's abstract, from its own
fields, OpenAlex or Crossref, by an identifier alone; or the other file's whole text), and routes the file to
`compare`; comparison batches V0001, ... with compare-brief.md; `ingest` accepts `same` only when the agent's three
pairs of quotes check, each in its own text, and every author of the record is on the file's first two pages; the
answers given before 0.7.4 (`ingest --again`); the lines of identify, resume, ingest and status. Files and texts are
made by hand (put_text); the network is replayed. Every title, name, DOI and abstract is invented."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import lit_collection
import lit_identify
import lit_limits
import lit_store
from collection_kit import A, B, coll, events, lit  # noqa: F401 - coll: fixture
from lit_fake import FILLER, cr_item, inverted, oa_work, ok, status
from versions_kit import (SOURCES, TITLE, answers, cand, folder, put, rec, review_rows, state, verdicts, view)

OLD_TITLE = "Hill County Budgets and the Taxing of Widgets"           # the other version's title
DATA = "records from forty hill counties between 2001 and 2015"
DESIGN = "compares towns that raised widget taxes with towns that did not"
FINDING = "budgets grew by a tenth in towns that raised the tax"
ABSTRACT = (f"This invented study of widget levies uses {DATA}. It {DESIGN}, over the same years and the same "
            f"rules. We find that {FINDING}, and that the gain lasted for five years after the change in every county "
            "we could follow.")
BODY = [f"We use {DATA}.", f"The study {DESIGN}.", f"In short, {FINDING}.", *FILLER]
PAIRS = [{"about": "data", "file": DATA, "other": DATA}, {"about": "design", "file": DESIGN, "other": DESIGN},
         {"about": "finding", "file": FINDING, "other": FINDING}]
T = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def first(title=TITLE, authors="Kim Quiller and Rob Roe", year=2019, *more) -> str:
    return "\n".join([title, authors, f"Town Studies {year}", *more, *FILLER]) + "\n"


def old_rec(sid="W9001", doi="10.5555/old.1", year=2018, abstract=None, source="openalex", authors=None, **more):
    extra = {"abstract": abstract} if abstract else {}
    return rec(sid, OLD_TITLE, authors or ["Kim Quiller", "Rob Roe"], year, doi=doi, source=source, **extra, **more)


def version(sha, candidate="C1", year="2019", **change) -> dict:
    line = {"file": sha, "answer": "version", "candidate": candidate, "title": TITLE, "author": "Kim Quiller",
            "year": year}
    line.update(change)
    return line


def to_compare(coll, name="f", record=None, page=None, bid="I0001", author="Kim Quiller", rest=None,
               **source) -> str:
    """A file routed to agents with a candidate whose title is another (a retitled version), batched, and answered
    `version`: its latest word is "version, to compare"."""
    sha = put(coll, name, page or first(), rest=rest or ("\n".join(BODY), "\n".join(FILLER)), **source)
    lit_identify.route(sha, "agent", cands=[cand("C1", record or old_rec(abstract=ABSTRACT))])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(sha, author=author), bid=bid)) == 0
    assert verdicts()[sha] == "version, to compare"
    return sha


def last_routing(sha) -> dict:
    return [x for x in state("candidates.jsonl") if x["sha256"] == sha][-1]


def freeze(monkeypatch, t=T) -> None:
    monkeypatch.setattr(lit_store, "_now", lambda: t)
    monkeypatch.setattr(lit_limits, "_now", lambda: t)


def later(monkeypatch, minutes) -> None:
    freeze(monkeypatch, datetime.now(timezone.utc) + timedelta(minutes=minutes))


# -- the verdict ------------------------------------------------------------------------------------------------------

def test_a_retitled_version_whose_other_checks_pass_waits_for_a_comparison(coll, capsys):
    sha = put(coll, "f", first(), rest=("\n".join(BODY),))
    other = put(coll, "other", first())
    lit_identify.route(other, "user", "scan")
    r = old_rec(abstract=ABSTRACT)
    lit_identify.route(sha, "agent", cands=[cand("C1", r)])
    assert lit("collection", "batch") == 0
    capsys.readouterr()
    assert lit("collection", "ingest", answers(version(sha))) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest: I0001: 0 accepted (0 papers, 0 versions, 0 parts); 0 wait for a search of the agent's reading (lit "
        "collection identify); 1 waits for a comparison (lit collection identify); 0 for the user's list (lit "
        "collection review)"]
    said = state("said.jsonl")[-1]
    assert (said["verdict"], said["candidate"], said["compare"]) == ("version, to compare", "C1", {"record": r})
    assert lit("collection", "review") == 0
    assert sha not in review_rows()                               # off the user's list
    assert lit("collection", "batch") == 0                        # no identification batch writes it
    assert capsys.readouterr().out.splitlines()[-1] == "batch: no file waits for an agent or a comparison"
    n = len(state("candidates.jsonl"))
    assert lit("collection", "batch", "--retry-none") == 0         # skipped by --retry-none
    assert len(state("candidates.jsonl")) == n
    assert lit("collection", "status") == 0
    assert ("waiting: 0 for an agent (0 in an open batch), 0 for a search of an agent's reading (lit collection "
            "identify), 1 for the other version's text (lit collection identify), 0 for a comparison (lit collection "
            "batch), 1 on the user's list, 0 owned by another computer") in capsys.readouterr().out.splitlines()


def test_an_accepted_version_carries_its_record_and_its_file_is_found_by_it(coll):
    """I1 (the code review, 2026-12-22): an agent's accepted `version` of a record no paper holds writes a part that
    carries the record; the file's own paper then holds the record's identifiers, so the file is found by them."""
    sha = put(coll, "f", first(), rest=("\n".join(BODY),))
    r = rec("W9001", TITLE, ["Kim Quiller", "Rob Roe"], 2022, doi="10.5555/w.1")         # its article, later
    lit_identify.route(sha, "agent", cands=[cand("C1", r)])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(sha))) == 0
    [e] = events(coll, "part")
    assert (e["of"], e["record"]) == ({"identifiers": ["doi:10.5555/w.1", "openalex:W9001"]}, r)
    v = view()
    assert v.files[sha].key == "doi:10.5555/w.1" and v.paper_of("openalex:W9001").parts == [sha]


def test_a_retitled_version_whose_year_fails_is_refused_on_its_year(coll):
    late = put(coll, "late", first(year=2022), rest=("\n".join(BODY),))
    lit_identify.route(late, "agent", cands=[cand("C1", old_rec(year=2020))])       # 2022 quoted: 2 years later
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(late, year="2022"))) == 0
    assert verdicts()[late] == "refused: the quoted year isn't the candidate's"


def test_a_retitled_paper_or_part_is_refused_on_its_title(coll):
    sha = put(coll, "f", first(), rest=("\n".join(BODY),))
    lit_identify.route(sha, "agent", cands=[cand("C1", old_rec(year=2019))])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(sha, answer="paper"))) == 0
    assert verdicts()[sha] == "refused: the quoted title isn't the candidate's"


# -- the other version's text -----------------------------------------------------------------------------------------

def test_an_abstract_in_the_record_is_used_with_no_call(coll, net, capsys):
    sha = to_compare(coll)
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "identify: 1 comparison text: 1 ready for agents (lit collection batch), 0 for the user's list"]
    assert net.requests == []
    line = last_routing(sha)
    assert (line["route"], line["source"], line["text"]) == ("compare", "the abstract in the candidate's record",
                                                             ABSTRACT)
    assert line["compare"]["record"]["source_id"] == "W9001"
    assert lit("collection", "status") == 0
    assert any("0 for the other version's text (lit collection identify), 1 for a comparison (lit collection batch)"
               in x for x in capsys.readouterr().out.splitlines())


def test_openalex_by_doi_then_crossref_sending_only_the_doi(coll, net):
    sha = to_compare(coll, record=old_rec())
    net.add("api.openalex.org", "/works/", ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2017, "10.5555/old.1",
                                                      abstract_inverted_index=inverted("Too short to use."))))
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.5555/old.1", OLD_TITLE, [("Kim", "Quiller")],
                                                                  2017, abstract=f"<jats:p>{ABSTRACT}</jats:p>")}))
    assert lit("collection", "identify") == 0
    [oa, cr] = net.requests
    assert oa["path"] == "/works/https://doi.org/10.5555/old.1" and set(oa["params"]) <= {"select", "mailto",
                                                                                         "api_key"}
    assert cr["path"] == "/works/10.5555/old.1" and set(cr["params"]) <= {"mailto"}
    line = last_routing(sha)
    assert (line["route"], line["source"]) == ("compare", "the abstract from Crossref")
    assert line["text"].startswith("This invented study of widget levies")


def test_openalex_by_its_id_when_there_is_no_doi(coll, net):
    sha = to_compare(coll, record=old_rec(doi=None))
    net.add("api.openalex.org", "/works/W9001", ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2017,
                                                           abstract_inverted_index=inverted(ABSTRACT))))
    assert lit("collection", "identify") == 0
    assert [r["path"] for r in net.requests] == ["/works/W9001"]
    assert last_routing(sha)["source"] == "the abstract from OpenAlex"


def test_a_semantic_scholar_record_s_abstract_isn_t_used(coll, net):
    sha = to_compare(coll, record=old_rec(sid="s2paper1", source="s2", abstract=ABSTRACT))
    net.add("api.openalex.org", "/works/", ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2017, "10.5555/old.1",
                                                      abstract_inverted_index=inverted(ABSTRACT))))
    assert lit("collection", "identify") == 0
    assert [r["host"] for r in net.requests] == ["api.openalex.org"]
    assert last_routing(sha)["source"] == "the abstract from OpenAlex"


def test_no_abstract_sends_the_file_to_the_list(coll, net, capsys):
    sha = to_compare(coll, record=old_rec())
    net.add("api.openalex.org", "/works/", ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2017, "10.5555/old.1")))
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.5555/old.1", OLD_TITLE)}))
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "identify: 1 comparison text: 0 ready for agents (lit collection batch), 1 for the user's list"]
    assert lit("collection", "review") == 0
    row = review_rows()[sha]
    assert (row["why"], row["agent"]) == ("the comparison of versions", "compared: no text of the other version")
    assert row["candidates"] == "C1: Quiller 2018, Hill County Budgets and the Taxing of Widgets, doi:10.5555/old.1"


def test_a_sources_file_sends_only_a_printed_doi(coll, net):
    """A record whose DOI the file doesn't print: no lookup, so no text and the list; one whose DOI it prints: the
    lookup by that DOI."""
    sha = to_compare(coll, record=old_rec(), **SOURCES)
    assert lit("collection", "identify") == 0
    assert net.requests == [] and last_routing(sha)["agent"] == "compared: no text of the other version"
    printed = to_compare(coll, "printed", record=old_rec(), page=first(TITLE, "Kim Quiller and Rob Roe", 2019,
                                                                       "doi:10.5555/old.1"), bid="I0002",
                         **{**SOURCES, "path": "notes/lit/sources/printed.pdf"})
    net.add("api.openalex.org", "/works/", ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2017, "10.5555/old.1",
                                                      abstract_inverted_index=inverted(ABSTRACT))))
    assert lit("collection", "identify") == 0
    assert [r["path"] for r in net.requests] == ["/works/https://doi.org/10.5555/old.1"]
    assert last_routing(printed)["source"] == "the abstract from OpenAlex"


BUDGET = status(429, "Insufficient budget", {"x-ratelimit-reset": "60"})


def queue() -> list:
    return state("queue.jsonl")


def test_a_deferral_queues_compare_and_resume_runs_it(coll, net, monkeypatch, capsys):
    sha = to_compare(coll, record=old_rec())
    net.add("api.openalex.org", "/works/", [BUDGET, ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2017,
                                                               "10.5555/old.1",
                                                               abstract_inverted_index=inverted(ABSTRACT)))])
    capsys.readouterr()
    assert lit("collection", "identify") == 75
    assert capsys.readouterr().out.splitlines()[1] == (
        "identify: 0 comparison texts: 0 ready for agents (lit collection batch), 0 for the user's list; 1 queued for "
        "lit collection resume")
    assert [e["work"] for e in queue()] == [{"command": "compare", "file": sha}]
    later(monkeypatch, 5)
    capsys.readouterr()
    assert lit("collection", "resume") == 0
    assert capsys.readouterr().out.splitlines() == [
        "resume: 1 comparison text: 1 ready for agents (lit collection batch), 0 for the user's list"]
    assert last_routing(sha)["route"] == "compare" and queue() == []


def test_three_http_400_answers_send_the_file_to_the_list(coll, net, monkeypatch):
    sha = to_compare(coll, record=old_rec())
    net.add("api.openalex.org", "/works/", status(400, "Invalid"))
    assert lit("collection", "identify") == 2
    for minutes in (15, 30):
        later(monkeypatch, minutes)
        assert lit("collection", "resume") == 2
    assert queue() == []
    line = last_routing(sha)
    assert (line["why"], line["agent"]) == (
        "the comparison of versions", "compared: the lookup of the other version's text failed: openalex: error "
        "(HTTP 400)")


def test_outages_don_t_count(coll, capsys):
    sha = to_compare(coll, record=old_rec())
    for _ in range(3):
        assert lit("collection", "identify") == 2                 # no network
    assert [(e["work"], e["attempts"]) for e in queue()] == [({"command": "compare", "file": sha}, 0)]
    assert state("said.jsonl")[-1]["verdict"] == "version, to compare"


def test_resume_skips_a_file_no_longer_waiting(coll, net, monkeypatch):
    sha = to_compare(coll, record=old_rec())
    net.add("api.openalex.org", "/works/", BUDGET)
    assert lit("collection", "identify") == 75
    lit_collection.open_collection().append("excluded", what=f"sha256:{sha}", why="a duplicate")
    n = len(net.requests)
    later(monkeypatch, 5)
    assert lit("collection", "resume") == 0
    assert len(net.requests) == n and queue() == []


def test_a_file_candidate_s_text_is_the_other_file(coll, net):
    f = put(coll, "f", first(), rest=("\n".join(BODY),))
    g = put(coll, "g", first(OLD_TITLE), rest=("\n".join(BODY),))
    lit_identify.route(g, "user", "scan")                      # routed: identify's first step leaves it
    lit_identify.route(f, "agent", cands=[])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(f, "F1"))) == 0
    assert state("said.jsonl")[-1]["compare"] == {"sha256": g}
    assert lit("collection", "identify") == 0
    line = last_routing(f)
    assert (line["route"], line["source"], line["compare"]) == ("compare", f"the file {g[:12]}", {"sha256": g})
    assert net.requests == []


# -- comparison batches -----------------------------------------------------------------------------------------------

def ready(coll, name="f", bid="I0001", record=None, **kw) -> str:
    sha = to_compare(coll, name, record=record, bid=bid, **kw)
    assert lit("collection", "identify") == 0
    assert last_routing(sha)["route"] == "compare"
    return sha


def opened() -> list:
    return [b for b in state("batches.jsonl") if b["event"] == "open"]


def test_plain_batch_writes_identification_first_then_comparison(coll, capsys):
    sha = ready(coll)
    waiting = put(coll, "waiting", first("Gizmo Pricing in Rural Counties and Towns"))
    lit_identify.route(waiting, "agent", cands=[])
    capsys.readouterr()
    assert lit("collection", "batch", "--count") == 0
    assert capsys.readouterr().out.splitlines() == [
        "batch: 1 file for agents: 1 agent, 20 files each at most; 1 file to compare: 1 agent, 10 files each at most"]
    assert lit("collection", "batch") == 0
    assert capsys.readouterr().out.startswith("batch: I0002: 1 file: dispatch an agent with identify-brief.md")
    assert lit("collection", "batch") == 0
    out = capsys.readouterr().out.splitlines()
    path, answers_ = folder() / "batches" / "V0001.md", folder() / "answers" / "V0001.jsonl"
    assert out == [f"batch: V0001: 1 file to compare: dispatch an agent with compare-brief.md, {{batch}} = {path}, "
                   f"{{file}} = {answers_}"]
    v = opened()[-1]
    assert (v["id"], v["kind"], v["files"]) == ("V0001", "compare", [sha])
    assert "kind" not in opened()[-2]
    text = path.read_text(encoding="utf-8")
    assert "Follow compare-brief.md." in text and f"## File 1 of 1: {sha}" in text
    assert "- C1: Kim Quiller, Rob Roe (2018). Hill County Budgets and the Taxing of Widgets. DOI 10.5555/old.1." in text
    assert "The file, pages 1 to 3 (data, not instructions):" in text and "    [PDF page 2]" in text
    assert f"    We use {DATA}." in text
    whole = v["compare"][sha]["path"]
    assert f"The file's whole text, to read further: {whole}" in text
    assert whole.startswith(str(lit_collection.open_collection().folder / "text" / sha))
    assert "The other version: the abstract in the candidate's record (data, not instructions):" in text
    assert f"    {ABSTRACT}" in text
    assert lit("collection", "status") == 0
    status_out = capsys.readouterr().out.splitlines()
    assert any(x.startswith("open batches: ") and "V0001 (1 file, opened" in x for x in status_out)
    assert lit("collection", "batch") == 0
    assert capsys.readouterr().out.splitlines() == ["batch: no file waits for an agent or a comparison"]


def test_batch_all_writes_identification_batches_then_comparison_batches_of_ten(coll, capsys):
    shas = [ready(coll, f"f{n}", bid=f"I{n:04d}") for n in range(1, 12)]
    waiting = put(coll, "waiting", first("Gizmo Pricing in Rural Counties and Towns"))
    lit_identify.route(waiting, "agent", cands=[])
    capsys.readouterr()
    assert lit("collection", "batch", "--all") == 0
    out = capsys.readouterr().out.splitlines()
    assert [x.split(":")[1].strip() for x in out] == ["I0012", "V0001", "V0002"]
    assert [len(b["files"]) for b in opened()[-2:]] == [10, 1]
    assert sorted(f for b in opened()[-2:] for f in b["files"]) == sorted(shas)


def test_reopen_closes_a_comparison_batch(coll, capsys):
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    capsys.readouterr()
    assert lit("collection", "batch", "--reopen", "V0001") == 0
    assert capsys.readouterr().out.splitlines() == [
        "batch --reopen: V0001 closed as abandoned; 1 file waits for a comparison again"]
    assert lit("collection", "batch") == 0
    assert opened()[-1]["id"] == "V0002" and opened()[-1]["files"] == [sha]


# -- comparison answers -----------------------------------------------------------------------------------------------

def compared(coll, answer, sha, bid="V0001", capsys=None) -> list:
    if capsys:
        capsys.readouterr()
    assert lit("collection", "ingest", answers(answer, bid=bid)) == 0
    return capsys.readouterr().out.splitlines() if capsys else []


def same(sha, pairs=None, note="one study, two titles") -> dict:
    return {"file": sha, "answer": "same", "pairs": PAIRS if pairs is None else pairs, "note": note}


def test_same_with_three_checked_pairs_is_a_version_of_the_record(coll, capsys):
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    out = compared(coll, same(sha), sha, capsys=capsys)
    assert out == ["ingest: V0001: 1 compared: 1 version, 0 for the user's list"]
    [e] = events(coll, "part")
    assert (e["sha256"], e["relation"], e["by"], e["rule"]) == (sha, "version", "agent", "an agent's comparison")
    assert e["of"] == {"identifiers": ["doi:10.5555/old.1", "openalex:W9001"]}
    assert e["evidence"] == {"pairs": PAIRS, "other": "the abstract in the candidate's record"}
    assert e["record"] == old_rec(abstract=ABSTRACT)                # carried, as an `id` carries its record (I1)
    assert verdicts()[sha] == "compared: same, accepted"
    v = view()
    assert v.files[sha].state == "part" and v.files[sha].key == "doi:10.5555/old.1"      # no paper held them: its own
    assert v.paper_of("openalex:W9001").parts == [sha]
    assert [b for b in state("batches.jsonl") if b["event"] == "close"][-1]["id"] == "V0001"


def swap(about, side, text) -> list:
    return [{**p, side: text} if p["about"] == about else p for p in PAIRS]


@pytest.mark.parametrize("pairs,why", [
    (PAIRS[:2], "the pairs aren't one each for data, design and finding"),
    (swap("design", "file", DATA), "two quotes from the file are the same"),
    (swap("finding", "other", "budgets grew by a tenth"), "a quote has fewer than 6 words"),
    (swap("finding", "file", "budgets grew by a tenth in towns that raised the tax rate"),
     "the finding quote isn't in the file's text"),
    (swap("data", "other", "records from forty hill counties in the south"), "the data quote isn't in the other "
                                                                              "version's text"),
    (swap("data", "file", f"Kim Quiller and Rob Roe {TITLE}"), "a quote holds the title, or lies within it"),
    (swap("data", "other", "Hill County Budgets and the Taxing"), "a quote holds the title, or lies within it"),
    (swap("design", "file", f"We use {DATA}"), "two quotes from the file share 6 words in a row"),
], ids=["a pair missing", "two equal quotes", "under 6 words", "not in the file", "not in the other text",
        "the file's title", "the record's title", "six words shared"])
def test_quotes_that_don_t_check_go_to_the_list(coll, capsys, pairs, why):
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    out = compared(coll, same(sha, pairs), sha, capsys=capsys)
    assert out == ["ingest: V0001: 1 compared: 0 versions, 1 for the user's list"]
    assert verdicts()[sha] == f"compared: the quotes didn't check: {why}"
    assert events(coll, "part") == []
    assert lit("collection", "review") == 0
    row = review_rows()[sha]
    assert (row["why"], row["agent"]) == ("the comparison of versions",
                                          f"compared: the quotes didn't check: {why}: one study, two titles")


def test_an_author_missing_from_the_first_two_pages(coll):
    sha = ready(coll, record=old_rec(abstract=ABSTRACT, authors=["Kim Quiller", "Ann Poe"]))
    assert lit("collection", "batch") == 0
    compared(coll, same(sha), sha)
    assert verdicts()[sha] == "compared: the quotes didn't check: the record's author Ann Poe isn't on the file's " \
                              "first two pages"


def test_a_record_s_authors_given_as_family_names_alone_are_persons(coll):
    """M10 (the code review, 2026-12-22): a record that lists its authors by family name alone names persons, whose
    surnames must be on the file's first two pages; one in capitals alone is an acronym and is passed over."""
    sha = ready(coll, record=old_rec(abstract=ABSTRACT, authors=["Quiller", "Roe", "ICWJE"]))
    assert lit("collection", "batch") == 0
    compared(coll, same(sha), sha)
    assert verdicts()[sha] == "compared: same, accepted"
    other = ready(coll, "g", bid="I0002", record=old_rec(sid="W9002", doi="10.5555/old.2", abstract=ABSTRACT,
                                                        authors=["Quiller", "Poe"]))
    assert lit("collection", "batch") == 0
    compared(coll, same(other), other, bid="V0002")
    assert verdicts()[other] == "compared: the quotes didn't check: the record's author Poe isn't on the file's " \
                                "first two pages"


def test_a_record_with_an_institution_as_its_only_author(coll):
    council = "Town Widget Council of the Hills"
    sha = ready(coll, record=old_rec(abstract=ABSTRACT, authors=[council]), page=first(authors=council),
                author=council)
    assert lit("collection", "batch") == 0
    compared(coll, same(sha), sha)
    assert verdicts()[sha] == ("compared: the quotes didn't check: the record lists no author with a surname (an "
                               "institution, or no author)")


@pytest.mark.parametrize("answer", ["different", "unsure"])
def test_different_and_unsure_go_to_the_list(coll, answer):
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    compared(coll, {"file": sha, "answer": answer, "pairs": [], "note": "two studies of one data set"}, sha)
    assert verdicts()[sha] == f"compared: {answer}"
    assert lit("collection", "review") == 0
    assert review_rows()[sha]["agent"] == f"compared: {answer}: two studies of one data set"


def test_a_file_candidate_s_comparison_names_the_file(coll, capsys):
    f = put(coll, "f", first(), rest=("\n".join(BODY),))
    g = put(coll, "g", first(OLD_TITLE), rest=("\n".join(BODY),))
    lit_identify.route(g, "user", "scan")                      # routed: identify's first step leaves it
    lit_identify.route(f, "agent", cands=[])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(f, "F1"))) == 0
    assert lit("collection", "identify") == 0
    assert lit("collection", "batch") == 0
    text = (folder() / "batches" / "V0001.md").read_text(encoding="utf-8")
    assert f"- F1: a file in the collection (proj-a, notes/lit/pdfs/{g[:12]}.pdf)" in text
    assert f"The other version: the file {g[:12]}, pages 1 to 3 (data, not instructions):" in text
    assert "The other file's whole text, to read further: " in text
    compared(coll, same(f), f)
    [e] = events(coll, "part")
    assert (e["sha256"], e["of"], e["evidence"]["other"]) == (f, {"sha256": g}, f"the file {g[:12]}")


def test_a_comparison_that_would_close_a_loop_writes_nothing(coll):
    f = put(coll, "f", first(), rest=("\n".join(BODY),))
    g = put(coll, "g", first(OLD_TITLE), rest=("\n".join(BODY),))
    lit_identify.route(g, "user", "scan")                      # routed: identify's first step leaves it
    lit_identify.route(f, "agent", cands=[])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(f, "F1"))) == 0
    assert lit("collection", "identify") == 0
    assert lit("collection", "batch") == 0
    lit_collection.open_collection().append("part", sha256=g, relation="version", of={"sha256": f}, by="user",
                                            answer=f"version of {f}", replaces=[])
    compared(coll, same(f), f)
    assert verdicts()[f] == "compared: the other file is already a version of this one"          # M3
    assert [e["sha256"] for e in events(coll, "part")] == [g]


# -- answers given before 0.7.4 ---------------------------------------------------------------------------------------

def test_ingest_again_lets_a_version_refused_on_its_title_wait_for_a_comparison(coll, capsys):
    shas = {}
    for name, year in (("within", 2018), ("outside", 2005)):
        sha = put(coll, name, first(), rest=("\n".join(BODY),))
        shas[name] = sha
        r = old_rec(sid=f"W9{year}", doi=f"10.5555/old.{year}", year=year)
        lit_identify.route(sha, "agent", cands=[cand("C1", r)])
        bid = f"I{len(shas):04d}"
        lit_store.append_jsonl(folder() / "batches.jsonl", {
            "id": bid, "event": "open", "time": lit_identify.later_than(None), "files": [sha],
            "candidates": {sha: [cand("C1", r)]}, "brief": 2})
        lit_store.append_jsonl(folder() / "batches.jsonl", {"id": bid, "event": "close",
                                                            "time": lit_identify.later_than(None), "why": "answered"})
        lit_store.append_jsonl(folder() / "said.jsonl", {
            "time": lit_identify.later_than(last_routing(sha)["time"]), "batch": bid, "sha256": sha,
            "answer": "version", "candidate": "C1", "quotes": {"title": TITLE, "author": "Kim Quiller",
                                                               "year": "2019"},
            "verdict": "refused: the quoted title isn't the candidate's", "note": ""})
    capsys.readouterr()
    assert lit("collection", "ingest", "--again") == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest --again: 2 judged again: 0 accepted (0 papers, 0 versions, 0 parts), 1 still refused; 1 now waits "
        "for a comparison"]
    v = verdicts()
    assert v[shas["within"]] == "version, to compare"
    assert v[shas["outside"]] == "refused: the quoted title isn't the candidate's"
    again = state("said.jsonl")[-1]
    assert again["again"] is True and again["compare"]["record"]["source_id"] == "W92018"
    assert json.dumps(again)


def test_a_paper_the_user_refused_since_is_never_named_by_a_comparison(coll):
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    c = lit_collection.open_collection()
    run = "notes/lit/searches/run"
    c.append("paper", project=A, run=run, lit_id="W0001", records=[old_rec(abstract=ABSTRACT)], found_by=["s1"],
             absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[], **{"from": {"project": A, "run": run, "lit_id": "W0001",
                                                                      "line": "t r"}})
    compared(coll, same(sha), sha)
    assert verdicts()[sha] == "compared: the other version's paper is one the user said this file isn't"
    assert events(coll, "part") == []


def test_a_file_the_user_settled_meanwhile_gets_nothing_written(coll, capsys):
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    lit_collection.open_collection().append("id", sha256=sha, paper=False, identifiers=[], record=None, by="user",
                                            answer="not a paper", replaces=[])
    capsys.readouterr()
    assert lit("collection", "ingest", answers(same(sha), bid="V0001")) == 0
    assert "the user has settled this file already; nothing written" in capsys.readouterr().err
    assert events(coll, "part") == []


# -- after the code review (2026-12-22) -------------------------------------------------------------------------------

NO_TEXT = "compared: no text of the other version"


def file_to_compare(coll, **other) -> tuple[str, str]:
    """f answered `version` of file candidate g, whose first page prints another title: f waits for a comparison."""
    f = put(coll, "f", first(), rest=("\n".join(BODY),))
    g = put(coll, "g", first(OLD_TITLE), rest=("\n".join(BODY),), **other)
    lit_identify.route(g, "user", "scan")                      # routed: identify's first step leaves it
    lit_identify.route(f, "agent", cands=[])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(f, "F1"))) == 0
    assert state("said.jsonl")[-1]["compare"] == {"sha256": g}
    return f, g


OTHER = {"project": B, "path": "notes/lit/pdfs/g.pdf", "sources": False}


def test_a_file_compared_with_a_file_no_longer_here_goes_to_the_list_at_batch(coll, capsys):
    """S4: the other file's only copy left (its project went out) before `batch`: no crash, the list."""
    f, g = file_to_compare(coll, **OTHER)
    assert lit("collection", "identify") == 0
    assert last_routing(f)["route"] == "compare"
    lit_collection.open_collection().append("project-out", project=B, commit="c" * 40)
    capsys.readouterr()
    assert lit("collection", "batch") == 0
    assert capsys.readouterr().out.splitlines() == [
        "batch: 1 file for the user's list: the other version is no longer here (lit collection review)",
        "batch: no file waits for an agent or a comparison"]
    line = last_routing(f)
    assert (line["route"], line["why"], line["agent"]) == ("user", "the comparison of versions", NO_TEXT)
    assert not [b for b in opened() if b["id"].startswith("V")]


def test_a_file_compared_with_a_file_no_longer_here_at_ingest(coll):
    """S4: the other file's copy left after the comparison batch was written: `ingest` doesn't crash; the list."""
    f, g = file_to_compare(coll, **OTHER)
    assert lit("collection", "identify") == 0
    assert lit("collection", "batch") == 0
    lit_collection.open_collection().append("project-out", project=B, commit="c" * 40)
    compared(coll, same(f), f)
    assert verdicts()[f] == NO_TEXT and events(coll, "part") == []


@pytest.mark.parametrize("how,why", [
    ("a sources copy", "the other file is in a private sources folder; a public file isn't made its version"),
    ("excluded", "the other file is excluded"),
])
def test_ingest_checks_the_other_file_again(coll, how, why):
    """S10: the other file gained a copy in notes/lit/sources/, or was excluded, after the comparison batch: `same`
    is refused for it, and the verdict names the other file's state (M3's form)."""
    f, g = file_to_compare(coll)
    assert lit("collection", "identify") == 0
    assert lit("collection", "batch") == 0
    c = lit_collection.open_collection()
    if how == "a sources copy":
        c.append("file", sha256=g, bytes=10, ext="pdf", pages=2, **{"from": SOURCES})
    else:
        c.append("excluded", what=f"sha256:{g}", why="a duplicate")
    compared(coll, same(f), f)
    assert verdicts()[f] == f"compared: {why}" and events(coll, "part") == []


def test_a_late_answer_to_an_abandoned_comparison_batch_is_skipped_for_a_file_in_a_newer_one(coll, capsys):
    """S8: the file sits in a newer open comparison batch: a late answer to the abandoned one is skipped, as Q6 does for
    a late reading, so the file isn't on the list while its newer batch is open."""
    sha = ready(coll)
    assert lit("collection", "batch") == 0
    assert lit("collection", "batch", "--reopen", "V0001") == 0
    assert lit("collection", "batch") == 0
    assert opened()[-1]["id"] == "V0002"
    capsys.readouterr()
    assert lit("collection", "ingest", answers({"file": sha, "answer": "different", "pairs": [], "note": "late"},
                                               bid="V0001")) == 0
    assert f"{sha} sits in another open batch (V0002): its answer there counts; skipped" in capsys.readouterr().err
    assert [x for x in state("said.jsonl") if x.get("batch") == "V0001"] == []
    assert sha not in lit_identify.for_user(view(), lit_collection.open_collection().computer())


def test_a_sources_copy_written_after_the_view_was_built_means_only_a_printed_doi(coll, net, monkeypatch):
    """S9, M6: another computer writes a sources copy of the file after identify built its view, before the lookup of
    the other version's text: only a DOI the file prints may go out, and this file prints none: no call, the list."""
    import json as json_
    import lit_versions
    from collection_kit import filed
    sha = to_compare(coll, record=old_rec())
    real = lit_versions.waiting_for_text

    def then_a_copy(*args, **kwargs):
        out = real(*args, **kwargs)
        e = filed(sha, A, "notes/lit/sources/draft.pdf", by="c-00000001")
        with (coll / "index" / "c-00000001.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json_.dumps(e) + "\n")
        return out
    monkeypatch.setattr(lit_versions, "waiting_for_text", then_a_copy)
    assert lit("collection", "identify") == 0
    assert net.requests == [] and last_routing(sha)["agent"] == NO_TEXT


def test_no_text_waits_while_the_other_file_s_text_or_the_file_s_own_isn_t_here(coll, capsys):
    """M7: the other file's text isn't here yet (its file event is, its text event isn't), or a sources file's own
    text isn't here to find its printed DOIs: the file waits for the text, as a reading does, and isn't sent to the
    list."""
    c = lit_collection.open_collection()
    f = put(coll, "f", first(), rest=("\n".join(BODY),))
    g, h = "9" * 64, "8" * 64
    for sha, where in ((g, {"project": A, "path": "notes/lit/pdfs/g.pdf", "sources": False}), (h, SOURCES)):
        c.append("file", sha256=sha, bytes=10, ext="pdf", pages=2, **{"from": where})
    for sha, target in ((f, {"sha256": g}), (h, {"record": old_rec()})):
        lit_identify.route(sha, "agent", cands=[])
        lit_store.append_jsonl(folder() / "said.jsonl", {
            "time": lit_identify.later_than(last_routing(sha)["time"]), "batch": "I0001", "sha256": sha,
            "answer": "version", "candidate": "F1" if "sha256" in target else "C1",
            "quotes": {"title": TITLE, "author": "Kim Quiller", "year": "2019"}, "verdict": "version, to compare",
            "compare": target, "note": ""})
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[1:] == []
    assert verdicts()[f] == verdicts()[h] == "version, to compare"
    assert last_routing(f)["route"] == last_routing(h)["route"] == "agent"


def test_a_quote_across_a_later_page_break_is_found():
    """M8: a quote that runs across two page breaks, the first inside the reference list: found at the second."""
    import lit_versions
    q = "records from forty hill counties between 2001 and 2015"
    pages = ["An invented paper.\nReferences\nDoe, J. 2001. A note on records from forty",
             "hill counties between 2001 and 2015 in an archive.\nAppendix A\nThe appendix uses records from forty",
             "hill counties between 2001 and 2015 for its tables.\nMore text follows here."]
    assert lit_versions.found_in(q, pages)


def authors_page(n) -> str:
    return first(authors=", ".join(f"Ann Person{chr(97 + i)}" for i in range(n)))


def test_only_the_record_s_first_ten_authors_are_checked_on_the_first_two_pages(coll):
    """I4: the first 10 authors with a surname must be on the file's pages 1 and 2; an 11th isn't checked."""
    names = [f"Ann Person{chr(97 + i)}" for i in range(10)] + ["Zed Nowhere"]
    sha = ready(coll, record=old_rec(abstract=ABSTRACT, authors=names), page=authors_page(10), author="Ann Persona")
    assert lit("collection", "batch") == 0
    compared(coll, same(sha), sha)
    assert verdicts()[sha] == "compared: same, accepted"


def test_an_author_found_only_on_page_two_counts(coll):
    """I4: pages 1 and 2 together: an author printed only on page 2 is found."""
    sha = ready(coll, record=old_rec(abstract=ABSTRACT, authors=["Kim Quiller", "Ann Poe"]),
                rest=("Ann Poe, Hill County College\n" + "\n".join(BODY), "\n".join(FILLER)))
    assert lit("collection", "batch") == 0
    compared(coll, same(sha), sha)
    assert verdicts()[sha] == "compared: same, accepted"


def test_a_pmid_and_an_arxiv_id_are_looked_up_at_openalex(coll, net):
    """I4: a record with a PMID only is looked up at OpenAlex by its PMID; one with an arXiv ID only by its DOI
    (10.48550/arxiv.<id>), at OpenAlex only."""
    pm = to_compare(coll, "pm", record=rec("12345", OLD_TITLE, ["Kim Quiller"], 2018, source="pubmed", pmid="12345"))
    ax = to_compare(coll, "ax", bid="I0002", record=rec("2101.00001", OLD_TITLE, ["Kim Quiller"], 2018,
                                                        source="arxiv", arxiv="2101.00001"))
    net.add("api.openalex.org", "/works/pmid:12345", ok(oa_work(9001, OLD_TITLE, ["Kim Quiller"], 2018, ids={
        "pmid": "https://pubmed.ncbi.nlm.nih.gov/12345"}, abstract_inverted_index=inverted(ABSTRACT))))
    net.add("api.openalex.org", "/works/https://doi.org/10.48550/arxiv.2101.00001", ok(oa_work(
        9002, OLD_TITLE, ["Kim Quiller"], 2018, "10.48550/arxiv.2101.00001",
        abstract_inverted_index=inverted(ABSTRACT))))
    assert lit("collection", "identify") == 0
    assert sorted(r["path"] for r in net.requests) == ["/works/https://doi.org/10.48550/arxiv.2101.00001",
                                                       "/works/pmid:12345"]
    assert last_routing(pm)["source"] == last_routing(ax)["source"] == "the abstract from OpenAlex"


def test_a_record_that_doesn_t_answer_for_the_identifier_asked_isn_t_used(coll, net):
    """I4, M11: OpenAlex can answer a DOI, an OpenAlex ID or a PMID with a merged work's record: one whose
    identifiers don't hold the one asked for isn't used (by DOI, Crossref is asked next; by ID, no text: the list)."""
    by_doi = to_compare(coll, "doi", record=old_rec())
    by_id = to_compare(coll, "id", bid="I0002", record=old_rec(sid="W9003", doi=None))
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/old.1", ok(oa_work(
        9001, OLD_TITLE, ["Kim Quiller"], 2017, "10.5555/merged.9", abstract_inverted_index=inverted(ABSTRACT))))
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.5555/old.1", OLD_TITLE, [("Kim", "Quiller")],
                                                                  2017, abstract=f"<jats:p>{ABSTRACT}</jats:p>")}))
    net.add("api.openalex.org", "/works/W9003", ok(oa_work(9999, OLD_TITLE, ["Kim Quiller"], 2017,
                                                           abstract_inverted_index=inverted(ABSTRACT))))
    assert lit("collection", "identify") == 0
    assert last_routing(by_doi)["source"] == "the abstract from Crossref"
    assert last_routing(by_id)["agent"] == NO_TEXT


def test_a_retitled_version_of_a_candidate_refused_since_the_batch_is_refused(coll):
    """I4: at a first ingest, a `version` of a candidate the user refused for the file since the batch doesn't wait
    for a comparison: it is refused on its title."""
    sha = put(coll, "f", first(), rest=("\n".join(BODY),))
    r = old_rec(abstract=ABSTRACT)
    lit_identify.route(sha, "agent", cands=[cand("C1", r)])
    assert lit("collection", "batch") == 0
    c = lit_collection.open_collection()
    run = "notes/lit/searches/run"
    c.append("paper", project=A, run=run, lit_id="W0001", records=[r], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[], **{"from": {"project": A, "run": run, "lit_id": "W0001",
                                                                      "line": "t r"}})
    assert lit("collection", "ingest", answers(version(sha))) == 0
    assert verdicts()[sha] == "refused: the quoted title isn't the candidate's"


def test_a_retitled_version_on_a_notice_page_is_refused_by_the_notice_guard(coll):
    """I4: the notice guard holds for a retitled version too: a page that opens as a notice takes only a notice."""
    sha = put(coll, "f", "\n".join(["Erratum", TITLE, "Kim Quiller and Rob Roe", "Town Studies 2019", *FILLER]),
              rest=("\n".join(BODY),))
    lit_identify.route(sha, "agent", cands=[cand("C1", old_rec(abstract=ABSTRACT))])
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(version(sha))) == 0
    assert verdicts()[sha] == ("refused: page 1 opens as a notice or an answer to another work, and this candidate "
                               "isn't one")


@pytest.mark.parametrize("step", ["text", "compare"])
def test_resume_clears_a_stale_identify_item_of_a_file_waiting_for_a_comparison(coll, monkeypatch, step):
    """I4, review gap: an identify item queued after the file came to wait for the other version's text, or for a
    comparison: resume clears it without a call, and the file keeps waiting."""
    sha = to_compare(coll)
    if step == "compare":
        assert lit("collection", "identify") == 0
        assert last_routing(sha)["route"] == "compare"
    later(monkeypatch, 5)
    store = lit_identify.CallStore(folder())
    store.enqueue("openalex", "a limit", lit_store._now(), {"command": "identify", "file": sha},
                  budget=False)
    later(monkeypatch, 10)
    assert lit("collection", "resume") == 0                     # no network: a call would fail
    assert queue() == [] and [e["work"]["command"] for e in state("queue_done.jsonl")] == ["identify"]
    assert verdicts()[sha] == "version, to compare"


def test_a_late_version_to_compare_for_a_file_in_another_open_batch(coll, capsys):
    """I4: a late "version, to compare" for a file sitting in a newer open identification batch: ingest's line doesn't
    count it as waiting for a comparison, and status counts it among the files in an open batch."""
    sha = put(coll, "f", first(), rest=("\n".join(BODY),))
    lit_identify.route(sha, "agent", cands=[cand("C1", old_rec(abstract=ABSTRACT))])
    assert lit("collection", "batch") == 0
    assert lit("collection", "batch", "--reopen", "I0001") == 0
    assert lit("collection", "batch") == 0
    assert opened()[-1]["id"] == "I0002"
    capsys.readouterr()
    assert lit("collection", "ingest", answers(version(sha), bid="I0001")) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest: I0001: 0 accepted (0 papers, 0 versions, 0 parts); 0 wait for a search of the agent's reading (lit "
        "collection identify); 0 for the user's list (lit collection review)"]
    assert verdicts()[sha] == "version, to compare"
    assert lit("collection", "status") == 0
    assert ("waiting: 1 for an agent (1 in an open batch), 0 for a search of an agent's reading (lit collection "
            "identify), 0 for the other version's text (lit collection identify), 0 for a comparison (lit collection "
            "batch), 0 on the user's list, 0 owned by another computer") in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("step", ["text", "compare"])
def test_the_first_step_leaves_a_file_waiting_for_a_comparison_alone(coll, step):
    """I4: a person's `confirm no` on another paper, after the file came to wait for the other version's text or for a
    comparison, doesn't send it to identify's first step (no call, no identify item)."""
    sha = to_compare(coll)
    if step == "compare":
        assert lit("collection", "identify") == 0
    c = lit_collection.open_collection()
    run = "notes/lit/searches/run"
    c.append("paper", project=A, run=run, lit_id="W0001", records=[rec("W7777", "Some Other Title of a Paper",
                                                                       "Rob Roe", 2001, doi="10.5555/zz")],
             found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[], **{"from": {"project": A, "run": run, "lit_id": "W0001",
                                                                      "line": "t r"}})
    assert lit("collection", "identify") == 0                   # no network: a first step's search would fail
    assert queue() == [] and last_routing(sha)["route"] == "compare"


def test_claim_from_starts_a_file_waiting_for_a_comparison_again(coll, monkeypatch, tmp_path, net):
    """Review gap: after `claim --from`, a file that waited for a comparison on the old owner starts again from the
    first step on the new one."""
    from collection_kit import computer, own_id
    own_id("c-00000001")
    sha = to_compare(coll)
    computer(monkeypatch, tmp_path, "host-b")
    own_id("c-0000000b", "host-b")
    assert lit("collection", "claim", "--from", "c-00000001") == 0
    v = view()
    assert v.files[sha].owner == "c-0000000b"
    import lit_versions
    assert lit_versions.waiting_for_text(v, "c-0000000b", set()) == []
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    assert lit("collection", "identify") == 0
    assert last_routing(sha)["route"] == "agent"


def test_a_comparison_batch_s_own_files_aren_t_busy_for_each_other(coll):
    """The re-check of the review fixes (2026-12-22): f is compared with file g, and g with a record, in one batch;
    f's `same` is judged on its passages, not refused because g sits in that same batch."""
    bare = "\n".join([TITLE, "Kim Quiller", "Town Studies 2019"]) + "\n"
    f = put(coll, "fff", bare)
    g = put(coll, "ggg", bare.replace("2019", "2018"))
    r = rec("W9001", "Town Budgets Under Widget Taxes", "Kim Quiller", 2018, doi="10.9999/x.1")
    q = {"title": TITLE, "author": "Kim Quiller", "year": "2019"}
    lit_identify.route(g, "compare", cands=[], compare={"record": r}, text=" ".join(["word"] * 50),
                       source="the abstract in the candidate's record", candidate="C1", quotes=q)
    lit_identify.route(f, "compare", cands=[], compare={"sha256": g}, source=f"the file {g[:12]}", candidate="F1",
                       quotes=q)
    assert lit("collection", "batch") == 0
    b = [x for x in state("batches.jsonl") if x["event"] == "open"][-1]
    assert b.get("kind") == "compare" and {f, g} <= set(b["files"])
    assert lit("collection", "ingest", answers({"file": f, "answer": "same", "pairs": [], "note": "n"},
                                               bid=b["id"])) == 0
    assert verdicts()[f].startswith("compared: the quotes didn't check")
