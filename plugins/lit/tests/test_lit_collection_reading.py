"""The agent's reading (collection spec §3.5, lit 0.7.3): an agent's `none` with the file's own title, first author and
year, as page 1 prints them, makes the file wait for a search by those quotes; `identify` searches OpenAlex and
Crossref for it, and settles the file when exactly one paper stands that the agent wasn't shown; the queue's `read`
items; `ingest --again` and `batch --retry-none` for the answers given before. Files and texts are made by hand
(put_text): no poppler, and the network is replayed."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import lit_collection
import lit_collection_db
import lit_identify
import lit_limits
import lit_paths
import lit_store
from collection_kit import A, coll, events, lit, put_text  # noqa: F401 - coll: fixture
from lit_fake import FILLER, cr_item, oa_work, ok, status
from lit_http import Raw

T = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
TITLE = "Widget Taxes and Town Budgets in Hill Counties"        # each file's own paper, unless a test says otherwise
WRONG_TITLE = "Gizmo Pricing in Rural Counties and Towns"         # what the page 1 search found instead
C = {"name": "proj-c", "roots": ["c" * 40]}
SOURCES = {"project": A, "path": "notes/lit/sources/draft.pdf", "sources": True}


def first_page(title=TITLE, author="Kim Quiller", year=2019, *more) -> str:
    return "\n".join([title, author, f"Town Studies {year}", *more, *FILLER]) + "\n"


def rec(sid, title=TITLE, author="Kim Quiller", year=2019, doi=None, **more) -> dict:
    fields = {"title": title, "authors": [author], "year": year, "openalex": sid, **more}
    if doi:
        fields["doi"] = doi
    return {"source": "openalex", "source_id": sid, "fields": fields}


WRONG = {"cid": "C1", "records": [rec("W9002", WRONG_TITLE, "Rob Roe", 2018, doi="10.5555/w.2")],
         "from": ["a title search"]}


def folder():
    return lit_paths.state_dir() / "collection"


def state(name) -> list:
    return lit_store.read_jsonl(folder() / name)


def freeze(monkeypatch, t=T) -> None:
    monkeypatch.setattr(lit_store, "_now", lambda: t)
    monkeypatch.setattr(lit_limits, "_now", lambda: t)


def routed(coll, n, page=None, cands=None, **source) -> str:
    """A file with its text, routed to agents (with the wrong candidate unless `cands`), as identify would."""
    sha = put_text(coll, f"invented file {n}".encode(), [page or first_page(), "\n".join(FILLER)], **source)
    lit_identify.route(sha, "agent", cands=[WRONG] if cands is None else cands)
    return sha


def reading(sha, **change) -> dict:
    """An agent's `none`, with the file's own title, first author and year (a key set to None is left out)."""
    line = {"file": sha, "answer": "none", "title": TITLE, "author": "Kim Quiller", "year": "2019",
            "note": "a study of widget taxes", **change}
    return {k: v for k, v in line.items() if v is not None}


def answers(*objs, bid="I0001"):
    path = folder() / "answers" / f"{bid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for obj in objs:
            fh.write(json.dumps(obj) + "\n")
    return path


def through(coll, *lines, bid="I0001") -> None:
    """The files that wait for an agent, in one batch, answered with these lines and ingested."""
    assert lit("collection", "batch", "--all") == 0
    assert lit("collection", "ingest", answers(*lines, bid=bid)) == 0


def verdicts() -> dict:
    return {x["sha256"]: x["verdict"] for x in state("said.jsonl")}


def view():
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        return db.view


def me() -> str:
    return lit_collection.open_collection().computer()


def review_rows() -> dict:
    import csv
    import io
    path = lit_collection.open_collection().review / f"{me()}.csv"
    return {r["sha256"]: r for r in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))}


# -- ingest reads a none (§3.5 point 3) -------------------------------------------------------------------------------

def test_ingest_reads_a_none_with_the_file_s_own_quotes(coll, capsys):
    s = {n: routed(coll, n) for n in (1, 2, 3, 4)}
    s[5] = routed(coll, 5, **SOURCES)
    s[6] = routed(coll, 6, first_page(author="Kim Quillera, Rob Roeb"))
    assert lit("collection", "batch", "--all") == 0
    assert state("batches.jsonl")[0]["brief"] == 3                     # lit 0.7.4: file candidates (M5)
    lines_before = len(state("candidates.jsonl"))
    capsys.readouterr()
    assert lit("collection", "ingest", answers(
        reading(s[1]), reading(s[2], title="Widget Taxes in Valley Towns Today"),
        {"file": s[3], "answer": "none", "note": "a study of widget taxes"}, reading(s[4], year=None),
        reading(s[5]), reading(s[6]))) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest: I0001: 0 accepted (0 papers, 0 versions, 0 parts); 2 wait for a search of the agent's reading "
        "(lit collection identify); 4 for the user's list (lit collection review)"]
    v = verdicts()
    assert v[s[1]] == v[s[6]] == "none, read"
    assert v[s[2]] == "none; the reading's quotes didn't check: the title quote isn't on page 1"
    assert v[s[3]] == v[s[4]] == v[s[5]] == "none"
    assert len(state("candidates.jsonl")) == lines_before

    assert lit("collection", "review") == 0
    rows = review_rows()
    assert set(rows) == {s[2], s[3], s[4], s[5]}
    assert {r["why"] for r in rows.values()} == {"none of the candidates"}
    assert rows[s[2]]["agent"] == ("none (the reading's quotes didn't check: the title quote isn't on page 1): a study "
                                   "of widget taxes")
    assert rows[s[3]]["agent"] == "none: a study of widget taxes"


def test_one_file_waiting_for_a_search_is_said_in_the_singular(coll, capsys):
    sha = routed(coll, 1)
    assert lit("collection", "batch") == 0
    capsys.readouterr()
    assert lit("collection", "ingest", answers(reading(sha))) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest: I0001: 0 accepted (0 papers, 0 versions, 0 parts); 1 waits for a search of the agent's reading "
        "(lit collection identify); 0 for the user's list (lit collection review)"]


# -- the waiting state ----------------------------------------------------------------------------------------------

def test_a_file_that_waits_for_a_search_in_frozen_time(coll, net, monkeypatch, capsys):
    """An answer ingested in the millisecond of the routing it answers, by a frozen clock, takes the routing's time plus
    1 ms (review fix Q4): it is the file's latest word, so the file waits for a search: off the user's list, out of
    batch, untouched by identify's first step, and counted by status."""
    freeze(monkeypatch)
    sha = routed(coll, 1)
    through(coll, reading(sha))
    assert lit_store.moment(state("candidates.jsonl")[-1]["time"]) == T
    assert lit_store.moment(state("said.jsonl")[-1]["time"]) == T + timedelta(milliseconds=1)
    capsys.readouterr()
    assert lit("collection", "review") == 0
    assert capsys.readouterr().out.startswith("review: nothing waits for the user")
    assert lit("collection", "batch") == 0
    assert capsys.readouterr().out.splitlines() == ["batch: no file waits for an agent or a comparison"]
    assert lit("collection", "status") == 0
    assert ("waiting: 0 for an agent (0 in an open batch), 1 for a search of an agent's reading (lit collection "
            "identify), 0 for the other version's text (lit collection identify), 0 for a comparison (lit "
            "collection batch), 0 on the user's list, 0 owned by another computer") in \
        capsys.readouterr().out.splitlines()
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "identify: 0 files: 0 settled by the automatic test, 0 for agents (lit collection batch --count), 0 for the "
        "user's list (lit collection review)")
    assert not [r for r in net.requests if "Town Studies" in json.dumps(r["params"])]     # no page 1 search


def test_step_1_makes_no_title_search_for_a_file_with_a_sources_copy_in_a_project_out(coll, net):
    """A file counts as in notes/lit/sources/ when any `file` event written for it says so, whether that copy's
    project is in or out now."""
    sha = put_text(coll, b"an invented draft", [first_page()])
    c = lit_collection.open_collection()
    c.append("file", sha256=sha, bytes=10, ext="pdf", pages=1,
             **{"from": {"project": C, "path": "notes/lit/sources/draft.pdf", "sources": True}})
    c.append("project-out", project=C)
    assert view().files[sha].sources == [{"project": A, "path": f"notes/lit/pdfs/{sha[:12]}.pdf", "sources": False}]
    assert lit("collection", "identify") == 0
    assert net.requests == []
    assert state("candidates.jsonl")[-1]["sha256"] == sha and state("candidates.jsonl")[-1]["route"] == "agent"


# -- the reading search (§3.5 point 4) --------------------------------------------------------------------------------

READ_WHY = "the agent's reading found no single paper"
RULE = "an agent's reading, searched"
MINE = oa_work(9001, TITLE, ["Kim Quiller"], 2019, "10.5555/w.1")
MINE_CR = cr_item("10.5555/w.1", TITLE, [("Kim", "Quiller")], 2019)


def search(net, oa=(), cr=()) -> None:
    """OpenAlex's title search and Crossref's bibliographic search answer with these works."""
    net.add("api.openalex.org", "/works", lambda req: ok({"results": list(oa)}),
            when=lambda r: "search" in r["params"])
    net.add("api.crossref.org", "/works", lambda req: ok({"message": {"items": list(cr)}}),
            when=lambda r: "query.bibliographic" in r["params"])


def waiting(coll, n=1, page=None, cands=None, quotes=None, **source) -> str:
    """One file that waits for a search of its agent's reading, in its own batch."""
    sha = routed(coll, n, page, cands, **source)
    bid = f"I{len(lit_identify.every_batch()) + 1:04d}"
    through(coll, reading(sha, **(quotes or {})), bid=bid)
    assert verdicts()[sha] == "none, read"
    return sha


def searches(net) -> list:
    return [r["params"]["search"] for r in net.requests if r["host"] == "api.openalex.org" and "search" in r["params"]]


def last_routing(sha) -> dict:
    return [x for x in state("candidates.jsonl") if x["sha256"] == sha][-1]


def ids(coll) -> list:
    return events(coll, "id")


def test_one_standing_paper_settles_the_file(coll, net, capsys):
    sha = waiting(coll)
    search(net, [MINE])
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines() == [
        "identify: 0 files: 0 settled by the automatic test, 0 for agents (lit collection batch --count), 0 for the "
        "user's list (lit collection review)",
        "identify: 1 agent's reading searched: 1 settled, 0 for the user's list"]
    [oa] = [r for r in net.requests if r["host"] == "api.openalex.org"]
    assert oa["params"]["search"] == TITLE and oa["params"]["per-page"] == "5"
    [cr] = [r for r in net.requests if r["host"] == "api.crossref.org"]
    assert cr["params"]["query.bibliographic"] == f"{TITLE} quiller" and cr["params"]["rows"] == "5"
    [i] = ids(coll)
    assert i["sha256"] == sha and i["by"] == "agent" and i["rule"] == RULE and i["paper"] is True
    assert i["evidence"] == {"title": TITLE, "author": "Kim Quiller", "year": "2019"}
    assert i["record"]["source_id"] == "W9001" and i["identifiers"] == ["doi:10.5555/w.1", "openalex:W9001"]
    assert view().files[sha].state == "identified"
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[1:] == []          # nothing waits now: no reading line


def test_a_search_that_finds_none_or_two_sends_the_file_to_the_list(coll, net, capsys):
    """None stands, or two do (two records of the printed title, 2019 and 2021, which the title rule doesn't join, both
    within a year of the page's 2020); a record without the subtitle doesn't stand, as its title lacks words of the
    quote: the list, with the candidates found."""
    none = waiting(coll, 1)
    two_title = "Widget Taxes and Town Budgets: Evidence from Hill Counties"
    two = waiting(coll, 2, "\n".join(["Widget Taxes and Town Budgets:", "Evidence from Hill Counties", "Kim Quiller",
                                     "Town Studies 2020", *FILLER]) + "\n", quotes={"title": two_title, "year": "2020"})
    harbour = oa_work(9003, "Harbour Gizmos of the Northern Coast", ["Kim Zoe"], 2015, "10.5555/w.3")
    article = oa_work(9004, two_title, ["Kim Quiller"], 2019, "10.5555/w.4")
    later_one = cr_item("10.5555/w.4b", two_title, [("Kim", "Quiller")], 2021)
    preprint = cr_item("10.5555/pre.4", "Widget Taxes and Town Budgets", [("Kim", "Quiller")], 2020,
                       kind="posted-content")
    net.add("api.openalex.org", "/works", lambda req: ok({"results": [article] if "Evidence" in req["params"]["search"]
                                                          else [harbour]}), when=lambda r: "search" in r["params"])
    net.add("api.crossref.org", "/works", lambda req: ok({"message": {"items": [preprint, later_one] if "Evidence" in
                                                          req["params"]["query.bibliographic"] else []}}),
            when=lambda r: "query.bibliographic" in r["params"])
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[1] == (
        "identify: 2 agents' readings searched: 0 settled, 2 for the user's list")
    assert ids(coll) == []
    one, both = last_routing(none), last_routing(two)
    assert (one["route"], one["why"], one["agent"]) == (
        "user", READ_WHY, "the search of the agent's reading found no paper that matches it")
    assert [r["source_id"] for c in one["candidates"] for r in c["records"]] == ["W9003"]
    assert (both["route"], both["why"], both["agent"]) == (
        "user", READ_WHY, "the search of the agent's reading found 2 papers that match it")
    assert sorted(r["source_id"] for c in both["candidates"] for r in c["records"]) == [
        "10.5555/pre.4", "10.5555/w.4b", "W9004"]
    assert lit("collection", "review") == 0
    rows = review_rows()
    assert rows[none]["why"] == rows[two]["why"] == READ_WHY
    assert rows[none]["agent"] == "the search of the agent's reading found no paper that matches it"
    assert rows[none]["candidates"] == "C1: Zoe 2015, Harbour Gizmos of the Northern Coast, doi:10.5555/w.3"


@pytest.mark.parametrize("found", [
    oa_work(9005, f"{TITLE}: A Reply", ["Kim Quiller"], 2019, "10.5555/w.5"),       # a same-author reply
    oa_work(9006, "Widget Taxes and Town Budgets", ["Kim Quiller"], 2019, "10.5555/w.6"),   # not standing on page 1
])
def test_a_record_whose_own_title_doesn_t_stand_on_page_1_is_refused(coll, net, found):
    """The quotes agree with these records (a title that extends the file's, or one the file's extends), but their
    own titles don't stand on page 1, as the automatic test needs."""
    sha = waiting(coll)
    assert lit_identify.titles_agree(TITLE, found["title"])
    search(net, [found])
    assert lit("collection", "identify") == 0
    assert ids(coll) == [] and last_routing(sha)["agent"] == (
        "the search of the agent's reading found no paper that matches it")


NOTICE_PAGE = "\n".join(["Correction", TITLE, "Kim Quiller", "Town Studies 2019", *FILLER]) + "\n"


def test_a_notice_page_s_reading_needs_a_notice(coll, net):
    """Page 1 opens as a correction: the original paper, which its quotes match, can't be the file."""
    sha = waiting(coll, page=NOTICE_PAGE)
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert ids(coll) == [] and last_routing(sha)["why"] == READ_WHY


def test_a_notice_page_s_reading_settles_on_the_notice(coll, net):
    sha = waiting(coll, page=NOTICE_PAGE)
    search(net, [MINE], [cr_item("10.5555/w.1.c", f"Correction: {TITLE}", [("Kim", "Quiller")], 2019)])
    assert lit("collection", "identify") == 0
    [i] = ids(coll)
    assert i["sha256"] == sha and i["record"]["source_id"] == "10.5555/w.1.c"
    assert i["identifiers"] == ["doi:10.5555/w.1.c"]


@pytest.mark.parametrize("shown", [
    {"cid": "C2", "records": [{"source": "crossref", "source_id": "10.5555/w.1", "fields": {
        "title": TITLE, "authors": ["Kim Quiller"], "year": 2019, "doi": "10.5555/w.1"}}], "from": ["a title search"]},
    {"cid": "C2", "records": [rec("W9001", "A Record Under Another Title Entirely", "Rob Roe", 2017)],
     "from": ["a title search"]}])
def test_a_paper_the_agent_was_shown_goes_to_the_list(coll, net, shown):
    """The one paper that stands shares an identifier, or the same source and record ID, with a candidate the agent
    answered none to."""
    sha = waiting(coll, cands=[WRONG, shown])
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    line = last_routing(sha)
    assert (line["why"], line["agent"]) == (READ_WHY, "the agent's reading matches a candidate it said isn't the file")
    assert [r["source_id"] for c in line["candidates"] for r in c["records"]] == ["W9001"]


def test_openalex_and_crossref_returning_one_paper_count_as_one(coll, net):
    sha = waiting(coll)
    search(net, [MINE], [MINE_CR])
    assert lit("collection", "identify") == 0
    [i] = ids(coll)
    assert i["sha256"] == sha and i["record"]["source"] == "openalex"
    assert i["identifiers"] == ["doi:10.5555/w.1", "openalex:W9001"]


def test_a_hit_from_crossref_only(coll, net):
    sha = waiting(coll)
    search(net, [], [MINE_CR])
    assert lit("collection", "identify") == 0
    [i] = ids(coll)
    assert i["sha256"] == sha and i["record"]["source"] == "crossref" and i["identifiers"] == ["doi:10.5555/w.1"]


def test_a_refused_identifier_is_never_a_candidate(coll, net):
    """A person said, in a run, that this file isn't the paper with this DOI: the search's record of it is left
    out."""
    sha = waiting(coll)
    c = lit_collection.open_collection()
    run = "notes/lit/searches/run"
    c.append("paper", project=A, run=run, lit_id="W0001", records=[rec("W9001", doi="10.5555/w.1")],
             found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[],
             **{"from": {"project": A, "run": run, "lit_id": "W0001", "line": "t r"}})
    search(net, [MINE], [MINE_CR])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    line = last_routing(sha)
    assert line["why"] == READ_WHY and line["candidates"] == []


# -- the review of 0.7.3 (2026-12-21): what can stand ----------------------------------------------------------------

@pytest.mark.parametrize("lines", [
    ["Widget Taxes and Town Budgets:", "Evidence from Hill Counties"],      # a subtitle on the next line
    [TITLE, "Revisited"],                                                   # a continuation line
    [f"{TITLE}:", "A Comment"],
    [f"{TITLE}:", "Response"],
    [f"{TITLE}:", "Second Part"],
    [f"{TITLE}:", "A Replication"],
])
def test_an_earlier_paper_whose_title_lacks_words_of_the_quote_doesn_t_stand(coll, net, lines):
    """S1: the same author's earlier paper, whose title is the file's without its subtitle or its continuation line,
    stands on page 1 by the automatic test's conditions; in the reading search a record also needs every title word of
    the agent's title quote in its own title, so the file goes to the list."""
    page = "\n".join([*lines, "Kim Quiller", "Town Studies 2020", *FILLER]) + "\n"
    quoted = " ".join(lines)
    sha = waiting(coll, page=page, quotes={"title": quoted, "year": "2020"})
    earlier = oa_work(9101, lines[0].rstrip(":"), ["Kim Quiller"], 2019, "10.5555/earlier")
    search(net, [earlier])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    assert last_routing(sha)["agent"] == "the search of the agent's reading found no paper that matches it"


def test_a_refused_paper_doesn_t_come_back_through_another_of_its_records(coll, net):
    """S2: a person refused the paper a run knew by its OpenAlex ID only; the search finds its OpenAlex record (with a
    DOI) and Crossref's record of that DOI. The two are one candidate, which goes whole."""
    sha = waiting(coll)
    c = lit_collection.open_collection()
    c.append("paper", project=A, run=RUN, lit_id="W0001", records=[rec("W9001")], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[],
             **{"from": {"project": A, "run": RUN, "lit_id": "W0001", "line": "t r"}})
    search(net, [MINE], [MINE_CR])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    line = last_routing(sha)
    assert line["why"] == READ_WHY and line["candidates"] == []


def test_step_1_drops_a_refused_paper_with_all_its_records(coll, net):
    """S2, in step 1: the page 1 search's OpenAlex record carries the refused OpenAlex ID, Crossref's record of the same
    DOI doesn't; joined, the candidate goes whole, so the automatic test never sees it."""
    sha = put_text(coll, b"an invented refused file", [first_page(), "\n".join(FILLER)])
    c = lit_collection.open_collection()
    c.append("paper", project=A, run=RUN, lit_id="W0001", records=[rec("W9001")], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[],
             **{"from": {"project": A, "run": RUN, "lit_id": "W0001", "line": "t r"}})
    search(net, [MINE], [MINE_CR])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    line = last_routing(sha)
    assert (line["route"], line["candidates"]) == ("agent", [])


@pytest.mark.parametrize("field, value", [
    ("author", "Kim Quiller, kim.quiller@hill-univ.example.edu"),
    ("author", "Kim Quiller Downloaded by Jane Reader at Some University Library 10.1.2.3"),
    ("title", f"{TITLE} https://example.org/widgets"),
])
def test_a_reading_whose_quote_holds_an_email_a_link_or_a_stamp_is_refused(coll, net, field, value):
    """S3 (a): what step 1 removes before its search (an email, an IP address, a link, a download stamp) never goes
    out in a quote: ingest refuses the reading, and the file goes to the list as a none."""
    page = "\n".join([TITLE, "Kim Quiller, kim.quiller@hill-univ.example.edu", "Town Studies 2019",
                      "Downloaded by Jane Reader at Some University Library 10.1.2.3", *FILLER]) + "\n"
    sha = routed(coll, 1, page)
    through(coll, reading(sha, **{field: value}))
    assert verdicts()[sha] == (f"none; the reading's quotes didn't check: the {field} quote holds an email, an IP "
                               "address, a link or a download stamp")
    assert lit("collection", "identify") == 0
    assert net.requests == []
    assert lit_identify.for_user(view(), me())[sha] == "none of the candidates"


@pytest.mark.parametrize("author", ["Kim Quiller", "Quiller, Kim", "Kim A. Quiller"])
def test_crossref_gets_the_quoted_title_and_the_surname_only(coll, net, author):
    """S3 (b): Crossref's search sends the title quote and the author quote's surname, never the rest."""
    page = first_page(author="Kim A. Quiller" if author == "Kim A. Quiller" else "Kim Quiller")
    waiting(coll, page=page, quotes={"author": author})
    search(net)
    assert lit("collection", "identify") == 0
    assert [r["params"]["query.bibliographic"] for r in net.requests if r["host"] == "api.crossref.org"] == [
        f"{TITLE} quiller"]


def test_the_reading_search_still_finds_a_surname_with_a_letter_mark(coll, net):
    """S4: the letter mark applies to agents' quotes, the reading search included, where the quoted surname must be
    the record's first author: "Quillera," on page 1 still settles the file on Quiller's paper."""
    sha = waiting(coll, page=first_page(author="Kim Quillera, Rob Roeb"))
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    [i] = ids(coll)
    assert i["sha256"] == sha and i["record"]["source_id"] == "W9001"


def test_a_shown_paper_found_again_without_a_shared_identifier_goes_to_the_list(coll, net):
    """S5: the agent saw the paper as Crossref's record; the search finds it as an OpenAlex record without a DOI. They
    join by the title rule, so it is the paper the agent said isn't the file."""
    shown = {"cid": "C2", "records": [{"source": "crossref", "source_id": "10.5555/w.1", "fields": {
        "title": TITLE, "authors": ["Kim Quiller"], "year": 2019, "doi": "10.5555/w.1"}}], "from": ["a title search"]}
    sha = waiting(coll, cands=[WRONG, shown])
    search(net, [oa_work(9107, TITLE, ["Kim Quiller"], 2019, None)])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    line = last_routing(sha)
    assert (line["why"], line["agent"]) == (READ_WHY, "the agent's reading matches a candidate it said isn't the file")


def test_a_shown_candidate_that_stands_on_page_1_competes(coll, net):
    """S7: a candidate the agent was shown has its title (on its own lines), first author and year on page 1 too, as
    the automatic test needs: it counts among the standing candidates, so the file goes to the list."""
    other = "Gizmo Pricing Among Rural Retailers Today"
    page = "\n".join([TITLE, "Kim Quiller", "Town Studies 2019", other, "Ann Poe 2019", *FILLER]) + "\n"
    shown = {"cid": "C2", "records": [rec("W9108", other, "Ann Poe", 2019)], "from": ["a title search"]}
    sha = waiting(coll, page=page, cands=[WRONG, shown])
    search(net, [oa_work(9109, TITLE, ["Kim Quiller"], 2019, "10.5555/w.9")])
    assert lit("collection", "identify") == 0
    assert ids(coll) == []
    line = last_routing(sha)
    assert (line["why"], line["agent"]) == (READ_WHY, "the agent's reading matches one paper, but a candidate it said "
                                                      "isn't the file also has its title, first author and year on "
                                                      "page 1")


def test_a_sources_copy_written_after_the_view_was_built_means_no_call(coll, net, monkeypatch):
    """S8: another computer writes a sources copy of the file after identify built its view, before the reading's
    calls; identify reads the file's `file` events from the index files again right before them, and makes none."""
    from collection_kit import filed
    sha = waiting(coll)
    real = lit_identify.waiting_for_search

    def then_a_copy(*args, **kwargs):
        out = real(*args, **kwargs)
        e = filed(sha, C, "notes/lit/sources/draft.pdf", by="c-00000001")
        with (coll / "index" / "c-00000001.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(e) + "\n")
        return out
    monkeypatch.setattr(lit_identify, "waiting_for_search", then_a_copy)
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert net.requests == [] and ids(coll) == []
    line = last_routing(sha)
    assert (line["route"], line["why"]) == ("user", "none of the candidates")


# -- a sources copy (§3.5 point 3) ------------------------------------------------------------------------------------

def test_a_sources_file_s_reading_is_never_searched(coll, net):
    sha = routed(coll, 1, **SOURCES)
    through(coll, reading(sha))
    assert verdicts()[sha] == "none"
    assert lit("collection", "identify") == 0
    assert net.requests == []
    assert lit("collection", "review") == 0
    assert review_rows()[sha]["why"] == "none of the candidates"


@pytest.mark.parametrize("project, out", [(A, False), (C, True)])
def test_a_file_that_gains_a_sources_copy_after_ingest_gets_no_call(coll, net, capsys, project, out):
    """A sources copy that arrived after ingest, in a project in or in one that went out since: no call, and the
    list, as a none."""
    sha = waiting(coll)
    c = lit_collection.open_collection()
    c.append("file", sha256=sha, bytes=10, ext="pdf", pages=2,
             **{"from": {"project": project, "path": "notes/lit/sources/draft.pdf", "sources": True}})
    if out:
        c.append("project-out", project=project)
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert capsys.readouterr().out.splitlines()[1] == (
        "identify: 1 agent's reading searched: 0 settled, 1 for the user's list")
    assert net.requests == []
    line = last_routing(sha)
    assert (line["route"], line["why"]) == ("user", "none of the candidates")
    assert [c["cid"] for c in line["candidates"]] == ["C1"]                 # the batch's candidates
    assert lit("collection", "review") == 0
    assert review_rows()[sha]["agent"] == "none: a study of widget taxes"


# -- frozen time ------------------------------------------------------------------------------------------------------

def test_frozen_time_a_search_that_finds_nothing_puts_the_file_on_the_list(coll, net, monkeypatch, capsys):
    """The answer, its routing and the reading's routing in one millisecond by the clock: the answer takes the routing's
    time plus one millisecond, and the reading's routing the answer's plus one, so it is the latest word, and the
    file is on the list right after the plain nones."""
    freeze(monkeypatch)
    plain = routed(coll, 1, first_page("Gizmo Effects in Rural Counties Today", "Ann Poe", 2021))
    sha = routed(coll, 2)
    through(coll, {"file": plain, "answer": "none", "note": "a draft on gizmos"}, reading(sha))
    search(net)
    assert lit("collection", "identify") == 0
    line = last_routing(sha)
    assert line["why"] == READ_WHY and lit_store.moment(line["time"]) == T + timedelta(milliseconds=2)
    capsys.readouterr()
    assert lit("collection", "review") == 0
    assert "(1 none of the candidates, 1 the agent's reading found no single paper)" in capsys.readouterr().out
    assert list(review_rows()) == [plain, sha]


# -- the queue --------------------------------------------------------------------------------------------------------

BUDGET = status(429, "Insufficient budget", {"x-ratelimit-reset": "60"})


def queue() -> list:
    return state("queue.jsonl")


def later(monkeypatch, minutes) -> None:
    t = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    freeze(monkeypatch, t)


def test_a_deferred_reading_is_queued_as_read_and_resumed(coll, net, monkeypatch, capsys):
    sha = waiting(coll)
    net.add("api.openalex.org", "/works", [BUDGET, ok({"results": [MINE]})], when=lambda r: "search" in r["params"])
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}),
            when=lambda r: "query.bibliographic" in r["params"])
    capsys.readouterr()
    assert lit("collection", "identify") == 75
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "identify: 0 agents' readings searched: 0 settled, 0 for the user's list; 1 queued for lit " \
                     "collection resume"
    assert [e["work"] for e in queue()] == [{"command": "read", "file": sha}]
    assert lit_identify.waiting_for_search(view(), me()) == [sha] and ids(coll) == []

    later(monkeypatch, 5)
    capsys.readouterr()
    assert lit("collection", "resume") == 0
    assert capsys.readouterr().out.splitlines() == [          # no identify item ran: no first line (review fix)
        "resume: 1 agent's reading searched: 1 settled, 0 for the user's list"]
    assert searches(net) == [TITLE, TITLE]                     # the reading's search both times, never page 1's
    [i] = ids(coll)
    assert i["sha256"] == sha and i["rule"] == RULE and queue() == []


def test_identify_retries_a_queued_reading_and_clears_its_item(coll, net, monkeypatch):
    sha = waiting(coll)
    net.add("api.openalex.org", "/works", [BUDGET, ok({"results": [MINE]})], when=lambda r: "search" in r["params"])
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}),
            when=lambda r: "query.bibliographic" in r["params"])
    assert lit("collection", "identify") == 75
    assert [e["work"]["command"] for e in queue()] == ["read"]
    later(monkeypatch, 5)
    assert lit("collection", "identify") == 0
    assert [i["sha256"] for i in ids(coll)] == [sha] and queue() == []
    assert [e["work"] for e in state("queue_done.jsonl")] == [{"command": "read", "file": sha}]


def test_three_failed_requests_send_a_reading_to_the_list(coll, net, monkeypatch, capsys):
    """A failure about the file's own request (an HTTP 4xx answer other than 401, 403 and 429) counts as an attempt:
    the third sends the file to the list, saying why (review fix Q2/Q3)."""
    sha = waiting(coll)
    net.add("api.openalex.org", "/works", status(400, "Invalid query"), when=lambda r: "search" in r["params"])
    assert lit("collection", "identify") == 2
    assert [(e["work"]["command"], e["attempts"]) for e in queue()] == [("read", 1)]
    for minutes, n in ((15, 2), (30, 3)):
        later(monkeypatch, minutes)
        capsys.readouterr()
        assert lit("collection", "resume") == 2
    assert capsys.readouterr().out.splitlines() == ["resume: 1 agent's reading searched: 0 settled, 1 for the user's "
                                                    "list"]
    assert queue() == [] and [e["work"]["command"] for e in state("queue_failed.jsonl")] == ["read"]
    line = last_routing(sha)
    assert (line["why"], line["agent"]) == (
        READ_WHY, "the search of the agent's reading failed: openalex: error (HTTP 400)")
    assert lit("collection", "review") == 0
    assert review_rows()[sha]["agent"] == "the search of the agent's reading failed: openalex: error (HTTP 400)"


def test_three_identify_runs_without_a_network_leave_every_reading_waiting(coll, capsys):
    """No network (LIT_NO_NETWORK, as in every test without the replayed one) isn't about the file's request: it never
    counts as an attempt, and the files keep waiting; each run reports the outage (review fix Q2/Q3)."""
    shas = [waiting(coll, n) for n in (1, 2, 3)]
    for _ in range(3):
        capsys.readouterr()
        assert lit("collection", "identify") == 2
        assert capsys.readouterr().out.splitlines()[1] == (
            "identify: 0 agents' readings searched: 0 settled, 0 for the user's list; 3 queued for lit collection "
            "resume")
    assert sorted(lit_identify.waiting_for_search(view(), me())) == sorted(shas)
    assert sorted((e["work"]["file"], e["attempts"]) for e in queue()) == sorted((s, 0) for s in shas)
    assert state("queue_failed.jsonl") == []


@pytest.mark.parametrize("answer", [
    Raw(0, b"", {}, "refused"),                 # a host that can't be reached
    status(401, "Unauthorized"), status(403, "Forbidden"),      # a bad key
    status(503, "Unavailable"),                 # a server error that outlasts the client's retries
], ids=["refused", "401", "403", "503"])
def test_failures_outside_the_file_s_request_never_count(coll, net, monkeypatch, answer):
    """Q2/Q3: a host that can't be reached, a refused key and a 5xx that outlasted the retries leave the item queued
    without counting, through identify and three resumes, and the file keeps waiting."""
    sha = waiting(coll)
    net.add("api.openalex.org", "/works", answer, when=lambda r: "search" in r["params"])
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}),
            when=lambda r: "query.bibliographic" in r["params"])
    assert lit("collection", "identify") in (2, 75)
    for minutes in (15, 30, 45):
        later(monkeypatch, minutes)
        assert lit("collection", "resume") in (2, 75)
    assert [(e["work"], e["attempts"]) for e in queue()] == [({"command": "read", "file": sha}, 0)]
    assert state("queue_failed.jsonl") == [] and ids(coll) == []
    assert lit_identify.waiting_for_search(view(), me()) == [sha]


def test_three_rate_limit_deferrals_don_t(coll, net, monkeypatch):
    sha = waiting(coll)
    search(net)
    net.routes.insert(0, ("api.crossref.org", "/works", lambda r: "query.bibliographic" in r["params"],
                          [status(429, "Too many requests", {"retry-after": "3600"})]))
    assert lit("collection", "identify") == 76
    for minutes in (120, 240):
        later(monkeypatch, minutes)
        assert lit("collection", "resume") == 76
    assert [(e["work"]["command"], e["attempts"]) for e in queue()] == [("read", 0)]
    assert state("queue_failed.jsonl") == []
    assert lit_identify.waiting_for_search(view(), me()) == [sha]


def test_resume_clears_the_identify_item_of_a_file_that_waits_for_a_search(coll, net, monkeypatch):
    """One resume with a file's identify item and its reading item: the file waits for a search, so the identify item
    is cleared without a call, and the reading item runs the reading's search (review fix Q5; frozen time)."""
    freeze(monkeypatch)
    sha = waiting(coll)
    store = lit_identify.CallStore(folder())
    for work in ({"command": "identify", "file": sha}, {"command": "read", "file": sha}):
        store.enqueue("openalex", "a limit", T, work, budget=False)
    search(net)
    assert lit("collection", "resume") == 0
    assert searches(net) == [TITLE]                                         # the reading's search only
    line = last_routing(sha)
    assert (line["route"], line["why"]) == ("user", READ_WHY)
    assert lit_store.moment(line["time"]) == T + timedelta(milliseconds=2)
    assert queue() == [] and sorted(e["work"]["command"] for e in state("queue_done.jsonl")) == ["identify", "read"]


def test_resume_clears_an_identify_item_older_than_the_file_s_latest_word(coll, net, monkeypatch):
    """Q5: an identify item queued after a refusal, then the file's agent's reading searched and sent to the list:
    the item is older than the file's latest word, so resume clears it without a call, and the file stays on the
    list."""
    sha = routed(coll, 1)
    c = lit_collection.open_collection()
    c.append("paper", project=A, run=RUN, lit_id="W0001", records=[rec("W7777", "Some Other Title of a Paper",
             "Rob Roe", 2001, doi="10.5555/zz")], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=sha, withdraws=[],
             **{"from": {"project": A, "run": RUN, "lit_id": "W0001", "line": "t r"}})
    net.add("api.openalex.org", "/works", [BUDGET, ok({"results": []})])
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    assert lit("collection", "identify") == 75                  # the refusal sends it to step 1 again: deferred
    assert [e["work"]["command"] for e in queue()] == ["identify"]
    through(coll, reading(sha))
    assert verdicts()[sha] == "none, read"
    later(monkeypatch, 5)
    assert lit("collection", "identify") == 0                   # the reading's search finds nothing: the list
    assert sha in lit_identify.for_user(view(), me())
    later(monkeypatch, 20)
    n = len(net.requests)
    assert lit("collection", "resume") == 0
    assert net.requests[n:] == []
    assert sha in lit_identify.for_user(view(), me()) and sha not in lit_identify.for_agents(view(), me())
    assert queue() == [] and [e["work"]["command"] for e in state("queue_done.jsonl")] == ["identify"]


def test_an_answer_after_a_routing_pushed_ahead_still_comes_after_it(coll, monkeypatch):
    """Q4, frozen time: --retry-none's routing takes the old answer's time plus 1 ms; the next answer, ingested in the
    same millisecond by the clock, takes that routing's time plus 1 ms, so the reading waits for a search."""
    freeze(monkeypatch)
    sha = put(coll, 1)
    lit_identify.route(sha, "agent", cands=[own(1)])
    old_batch("I0001", {sha: [own(1)]}, 0, closed="done")
    old_said("I0001", sha, 0, "none", answer="none", candidate=None)
    assert lit("collection", "batch", "--retry-none") == 0
    assert lit("collection", "batch") == 0
    assert lit("collection", "ingest", answers(reading(sha), bid="I0002")) == 0
    assert verdicts()[sha] == "none, read"
    assert lit_store.moment(state("said.jsonl")[-1]["time"]) == T + timedelta(milliseconds=2)
    assert lit_identify.waiting_for_search(view(), me()) == [sha]
    assert lit_identify.for_agents(view(), me()) == []


def test_a_late_reading_for_a_file_in_an_open_batch_doesn_t_wait_for_a_search(coll, net, capsys):
    """Q6: an agent's reading answers an abandoned batch while the file sits in an open one: the file doesn't wait
    for a search, so identify makes no call for it, and the open batch's answer is still recorded."""
    sha = routed(coll, 1)
    assert lit("collection", "batch") == 0
    assert lit("collection", "batch", "--reopen", "I0001") == 0
    assert lit("collection", "batch") == 0
    assert sha in lit_identify.open_batches()["I0002"]["files"]
    assert lit("collection", "ingest", answers(reading(sha), bid="I0001")) == 0
    assert lit_identify.waiting_for_search(view(), me()) == []
    capsys.readouterr()
    assert lit("collection", "status") == 0
    assert not [x for x in capsys.readouterr().out.splitlines() if "1 for a search" in x]
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert net.requests == [] and ids(coll) == []
    assert lit("collection", "ingest", answers({"file": sha, "answer": "none", "note": "x"}, bid="I0002")) == 0
    assert [(x["batch"], x["verdict"]) for x in state("said.jsonl")] == [("I0001", "none, read"), ("I0002", "none")]


def test_identify_checks_a_reading_s_latest_word_right_before_it(coll, net, monkeypatch):
    """Q7: an answer for a waiting file arrives while identify works on another file (a concurrent ingest): its
    reading isn't searched."""
    x = waiting(coll, 1)
    put(coll, 9, first_page("Gizmo Effects in Rural Counties Today", "Ann Poe", 2021))     # step 1's work
    real = lit_identify.identify_one

    def with_an_answer(*args, **kwargs):
        lit_store.append_jsonl(folder() / "said.jsonl", {
            "time": lit_store.iso_ms(lit_store._now()), "batch": "I0001", "sha256": x, "answer": "not-a-paper",
            "candidate": None, "quotes": {}, "verdict": "not a paper", "note": "late"})
        return real(*args, **kwargs)
    monkeypatch.setattr(lit_identify, "identify_one", with_an_answer)
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert TITLE not in searches(net)
    assert [i for i in ids(coll) if i["sha256"] == x] == []
    assert lit_identify.latest("said.jsonl")[x]["verdict"] == "not a paper"


def test_the_reading_search_reads_the_batch_log_once_per_command(coll, net, monkeypatch):
    """identify and resume read batches.jsonl once each, however many readings they search (review fix)."""
    shas = [waiting(coll, n) for n in (1, 2)]
    reads = []
    real = lit_identify.lines

    def counted(name):
        reads.append(name)
        return real(name)
    monkeypatch.setattr(lit_identify, "lines", counted)
    net.add("api.openalex.org", "/works", BUDGET, when=lambda r: "search" in r["params"])
    assert lit("collection", "identify") == 75
    assert reads.count("batches.jsonl") == 1
    net.routes.clear()
    search(net)
    later(monkeypatch, 5)
    reads.clear()
    assert lit("collection", "resume") == 0
    assert reads.count("batches.jsonl") == 1
    assert all(last_routing(s)["why"] == READ_WHY for s in shas)


# -- answers given before 0.7.3 (§3.5 point 5) ------------------------------------------------------------------------

RUN = "notes/lit/searches/run"


def at(seconds) -> str:
    return lit_store.iso_ms(T + timedelta(seconds=seconds))


def own(n, title=TITLE, author="Kim Quiller", year=2019) -> dict:
    return {"cid": "C1", "records": [rec(f"W92{n:02d}", title, author, year, doi=f"10.5555/old.{n}")],
            "from": ["a title search"]}


def old_batch(bid, cands: dict, seconds, closed=None) -> None:
    """A batch line as lit wrote it before 0.7.3 (no "brief"), and its close line when `closed` says why."""
    lit_store.append_jsonl(folder() / "batches.jsonl", {
        "id": bid, "event": "open", "time": at(seconds), "files": list(cands), "candidates": cands,
        "file": str(folder() / "batches" / f"{bid}.md"), "answers": str(folder() / "answers" / f"{bid}.jsonl")})
    if closed:
        lit_store.append_jsonl(folder() / "batches.jsonl", {"id": bid, "event": "close", "time": at(seconds + 1),
                                                            "why": closed})


def old_said(bid, sha, seconds, verdict, answer="paper", candidate="C1", **quotes) -> None:
    q = {"title": TITLE, "author": "Kim Quiller", "year": "2019", **quotes}
    lit_store.append_jsonl(folder() / "said.jsonl", {
        "time": at(seconds), "batch": bid, "sha256": sha, "answer": answer, "candidate": candidate,
        "quotes": q if answer != "none" else {"title": None, "author": None, "year": None}, "verdict": verdict,
        "note": "a study of widget taxes" if answer == "none" else ""})


def put(coll, n, page=None, **source) -> str:
    sha = put_text(coll, f"invented old file {n}".encode(), [page or first_page(), "\n".join(FILLER)], **source)
    return sha


def as_other_computer(monkeypatch, tmp_path, work) -> None:
    import os

    from collection_kit import computer, host, own_id
    here = os.environ["LIT_STATE_DIR"], os.environ["LIT_CACHE_DIR"]
    computer(monkeypatch, tmp_path, "host-c")
    own_id("c-00000001", "host-c")
    work()
    monkeypatch.setenv("LIT_STATE_DIR", here[0])
    monkeypatch.setenv("LIT_CACHE_DIR", here[1])
    host(monkeypatch, "host-a")


def test_ingest_again_judges_only_refused_latest_words_under_the_current_rules(coll, monkeypatch, tmp_path, capsys):
    from collection_kit import own_id
    freeze(monkeypatch)
    own_id("c-0000000b")
    pages = {"A": first_page(author="Kim Quillera, Rob Roeb"), "B": first_page(year=2014),
             "I": first_page(author="Kim Quillera, Rob Roeb")}
    s = {k: put(coll, k, pages.get(k)) for k in "ABCDEFGHI"}
    for k in "ABCDEFGHI":
        lit_identify.route(s[k], "agent", cands=[own(ord(k))])
    old_batch("I0001", {s[k]: [own(ord(k))] for k in "ABCDEFGHI"}, 30, closed="abandoned")
    old_said("I0001", s["A"], 60, "refused: the author quote isn't on page 1")
    old_said("I0001", s["B"], 60, "refused: the quoted year isn't the candidate's", answer="version", year="2014")
    old_said("I0001", s["C"], 60, "refused: the title quote isn't on page 1", title="Widget Fees in Valley Towns Today")
    for k in "DEGH":
        old_said("I0001", s[k], 60, "refused: the author quote isn't on page 1")
    lit_identify.route(s["E"], "agent", cands=[own(ord("E"))], after=at(60))      # re-routed since
    old_said("I0001", s["I"], 61, "refused: the author quote isn't on page 1")    # would stand now; not the latest
    old_batch("I0002", {s["I"]: [own(ord("I"))]}, 100, closed="answered")
    old_said("I0002", s["I"], 120, "refused: the title quote isn't on page 1", title="Widget Fees in Valley Towns Today")
    old_batch("I0003", {s["F"]: [own(ord("F"))]}, 150)                             # still open
    old_said("I0001", s["F"], 180, "refused: the author quote isn't on page 1")    # an answer to the abandoned batch
    c = lit_collection.open_collection()
    c.append("paper", project=A, run=RUN, lit_id="W0001", records=own(ord("D"))["records"], found_by=["s1"],
             absorbed=[])
    c.append("not-this-paper", sha256=s["D"], withdraws=[],
             **{"from": {"project": A, "run": RUN, "lit_id": "W0001", "line": "t r"}})
    c.append("excluded", what=f"sha256:{s['G']}", why="a duplicate")
    as_other_computer(monkeypatch, tmp_path,
                      lambda: lit_collection.open_collection().append("claim", sha256s=[s["H"]]))
    said_before = len(state("said.jsonl"))
    capsys.readouterr()
    assert lit("collection", "ingest", "--again") == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest --again: 5 judged again: 2 accepted (1 paper, 1 version, 0 parts), 3 still refused"]
    [i] = [e for e in events(coll, "id") if e["by"] == "agent"]
    assert i["sha256"] == s["A"] and i["record"]["source_id"] == f"W92{ord('A'):02d}"
    assert i["evidence"] == {"title": TITLE, "author": "Kim Quiller", "year": "2019"}
    [p] = events(coll, "part")
    assert p["sha256"] == s["B"] and p["relation"] == "version" and p["by"] == "agent"
    new = state("said.jsonl")[said_before:]
    assert sorted((x["sha256"], x["batch"], x["verdict"], x["again"]) for x in new) == sorted(
        [(s["A"], "I0001", "accepted", True), (s["B"], "I0001", "accepted", True)])

    before = (events(coll), state("said.jsonl"), state("candidates.jsonl"))
    assert lit("collection", "ingest", "--again") == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest --again: 3 judged again: 0 accepted (0 papers, 0 versions, 0 parts), 3 still refused"]
    assert (events(coll), state("said.jsonl"), state("candidates.jsonl")) == before


def test_ingest_again_takes_no_files_and_ingest_needs_them(coll, capsys):
    path = answers({"batch": "I0001", "status": "done", "files": 0})
    assert lit("collection", "ingest", "--again", path) == 2
    assert "ingest --again takes no file" in capsys.readouterr().err
    assert lit("collection", "ingest") == 2
    assert "ingest: name the answers file of a batch, or give --again" in capsys.readouterr().err


def test_batch_retry_none_sends_back_the_first_brief_s_nones_once(coll, monkeypatch, capsys):
    freeze(monkeypatch)
    s = {k: put(coll, k) for k in ("N1", "N2", "N4", "N5")}
    s["N3"] = put(coll, "N3", **SOURCES)
    for k, sha in s.items():
        lit_identify.route(sha, "agent", cands=[own(int(k[1]))])
    old_batch("I0001", {s[k]: [own(int(k[1]))] for k in ("N1", "N3", "N4", "N5")}, 30, closed="abandoned")
    for k in ("N1", "N3"):
        old_said("I0001", s[k], 60, "none", answer="none", candidate=None)
    old_said("I0001", s["N5"], 60, "refused: the author quote isn't on page 1")
    lit_store.append_jsonl(folder() / "batches.jsonl", {          # a batch under the brief of 0.7.3
        "id": "I0002", "event": "open", "time": at(70), "files": [s["N2"]], "candidates": {s["N2"]: [own(2)]},
        "brief": 2})
    old_said("I0002", s["N2"], 80, "none", answer="none", candidate=None)
    old_batch("I0003", {s["N4"]: [own(4)]}, 90)                      # still open
    old_said("I0001", s["N4"], 100, "none", answer="none", candidate=None)
    capsys.readouterr()
    assert lit("collection", "batch", "--retry-none") == 0
    assert capsys.readouterr().out.splitlines() == [
        "batch --retry-none: 1 file sent back to agents (lit collection batch); 1 held back in an open batch"]
    line = state("candidates.jsonl")[-1]
    assert (line["sha256"], line["route"], line["retry"]) == (s["N1"], "agent", True)
    assert line["candidates"] == [own(1)]
    assert lit_store.moment(line["time"]) > lit_store.moment(at(60))

    old_batch("I0009", {s["N1"]: [own(1)]}, 190, closed="done")     # a late none, from another old batch
    old_said("I0009", s["N1"], 200, "none", answer="none", candidate=None)
    assert lit_identify.last_word(s["N1"], lit_identify.latest("candidates.jsonl"),
                                  lit_identify.latest("said.jsonl"))["verdict"] == "none"
    n = len(state("candidates.jsonl"))
    assert lit("collection", "batch", "--retry-none") == 0
    assert capsys.readouterr().out.splitlines() == [
        "batch --retry-none: 0 files sent back to agents (lit collection batch); 1 held back in an open batch"]
    assert len(state("candidates.jsonl")) == n


def test_after_retry_none_the_next_batch_writes_the_file_in_frozen_time(coll, monkeypatch, capsys):
    freeze(monkeypatch)
    sha = put(coll, 1)
    lit_identify.route(sha, "agent", cands=[own(1)])
    old_batch("I0001", {sha: [own(1)]}, 0, closed="done")
    old_said("I0001", sha, 0, "none", answer="none", candidate=None)
    assert lit_identify.latest("candidates.jsonl")[sha]["time"] == lit_identify.latest("said.jsonl")[sha]["time"]
    assert lit("collection", "batch", "--retry-none") == 0
    capsys.readouterr()
    assert lit("collection", "batch") == 0
    assert capsys.readouterr().out.startswith("batch: I0002: 1 file: dispatch an agent")
    opened = [b for b in state("batches.jsonl") if b["event"] == "open"][-1]
    assert opened["files"] == [sha] and opened["brief"] == 3 and opened["candidates"] == {sha: [own(1)]}


@pytest.mark.parametrize("more", [["--count"], ["--all"], ["--reopen", "I0001"]])
def test_batch_retry_none_stands_alone(coll, capsys, more):
    assert lit("collection", "batch", "--retry-none", *more) == 2
    assert "batch --retry-none stands alone: no --count, --all or --reopen with it" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["ingest", "--again"], ["batch", "--retry-none"]])
def test_both_refuse_while_the_list_has_answers_not_applied(coll, capsys, args):
    import csv
    import io
    sha = put_text(coll, b"an invented scan", [""])
    lit_identify.route(sha, "user", "scan")
    assert lit("collection", "review") == 0
    path = lit_collection.open_collection().review / f"{me()}.csv"
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    rows[0]["answer"] = "not a paper"
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    path.write_bytes(buf.getvalue().encode("utf-8-sig"))
    n = (len(state("candidates.jsonl")), len(state("said.jsonl")))
    capsys.readouterr()
    assert lit("collection", *args) == 2
    assert (f"apply the answers in review/{me()}.csv first, or clear them: lit collection apply"
            in capsys.readouterr().err)
    assert (len(state("candidates.jsonl")), len(state("said.jsonl"))) == n


def list_path():
    return lit_collection.open_collection().review / f"{me()}.csv"


def fill_list(data: bytes, answers: dict) -> None:
    """A list's bytes written back with these answers filled in (sha256 -> answer), as Excel saves it."""
    import csv
    import io
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    for r in rows:
        r["answer"] = answers.get(r["sha256"], r["answer"])
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    list_path().write_bytes(buf.getvalue().encode("utf-8-sig"))


@pytest.mark.parametrize("args", [["ingest", "--again"], ["batch", "--retry-none"]])
def test_both_say_to_apply_or_clear_a_row_apply_refused(coll, net, capsys, args):
    """Q8: a row apply refused stays filled in; the two commands say to apply it or clear it, as review does."""
    sha = put_text(coll, b"an invented scan", [""])
    lit_identify.route(sha, "user", "scan")
    assert lit("collection", "review") == 0
    fill_list(list_path().read_bytes(), {sha: "doi:10.5555/nothing.here"})
    assert lit("collection", "apply") == 0
    capsys.readouterr()
    assert lit("collection", *args) == 2
    assert capsys.readouterr().err.strip().splitlines()[-1] == (
        f"lit: apply the answers in review/{me()}.csv first, or clear them: lit collection apply")


def test_retry_none_rewrites_the_list_and_apply_skips_a_row_off_it(coll, net, monkeypatch, capsys):
    """Q1: --retry-none takes a file off the user's list, so it writes the list again at its end; a row filled in
    afterwards on a copy of the old list is skipped by apply as no longer on the list."""
    freeze(monkeypatch)
    sha = put(coll, 1)
    lit_identify.route(sha, "agent", cands=[own(1)])
    old_batch("I0001", {sha: [own(1)]}, 0, closed="done")
    old_said("I0001", sha, 0, "none", answer="none", candidate=None)
    assert lit("collection", "review") == 0
    assert list(review_rows()) == [sha]
    old_list = list_path().read_bytes()
    capsys.readouterr()
    assert lit("collection", "batch", "--retry-none") == 0
    assert capsys.readouterr().out.splitlines() == [
        "batch --retry-none: 1 file sent back to agents (lit collection batch)",
        f"review: nothing waits for the user; {list_path()} has no rows"]
    assert review_rows() == {}
    fill_list(old_list, {sha: "10.5555/w.1"})
    net.add("api.openalex.org", "/works", ok(oa_work(9001, TITLE, ["Kim Quiller"], 2019, "10.5555/w.1")))
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"apply: {sha[:12]}: no longer on the list, skipped",
        "apply: 0 applied, 0 refused, 0 settled since and skipped; 1 no longer on the list"]
    assert net.requests == [] and ids(coll) == []


def test_ingest_again_rewrites_the_list(coll, monkeypatch, capsys):
    """Q1: ingest --again accepts an answer that now stands, so the file leaves the user's list, which it writes again
    at its end."""
    freeze(monkeypatch)
    sha = put(coll, 1, first_page(author="Kim Quillera, Rob Roeb"))
    lit_identify.route(sha, "agent", cands=[own(1)])
    old_batch("I0001", {sha: [own(1)]}, 0, closed="done")
    old_said("I0001", sha, 0, "refused: the author quote isn't on page 1")
    assert lit("collection", "review") == 0
    assert list(review_rows()) == [sha]
    capsys.readouterr()
    assert lit("collection", "ingest", "--again") == 0
    assert capsys.readouterr().out.splitlines() == [
        "ingest --again: 1 judged again: 1 accepted (1 paper, 0 versions, 0 parts), 0 still refused",
        f"review: nothing waits for the user; {list_path()} has no rows"]
    assert review_rows() == {}


def test_the_usage_s_identify_line_names_the_readings_search():
    import lit_cli
    assert ("    identify                      find candidates, settle what the automatic test can, search the agents' "
            "readings,\n") in lit_cli.USAGE


# -- after the re-check of the review fixes (main session) -------------------------------------------------------------

@pytest.mark.parametrize("second", ["New Evidence", "More Evidence", "Effects", "[Second Edition]", "1990-2020"])
def test_every_word_of_the_quoted_title_must_be_in_the_record_s_title(coll, net, second):
    """Re-check of S1: a continuation line of words the title-word rule leaves out (common words, numbers, bracketed
    text) still marks the same author's earlier paper as another paper: every word of the quote counts."""
    first = "Widget Taxes and Town Budgets in Hill Counties"
    page = "\n".join([f"{first}:", second, "Kim Quiller", "Town Studies 2020", *FILLER]) + "\n"
    sha = waiting(coll, page=page, quotes={"title": f"{first}: {second}", "year": "2020"})
    search(net, [oa_work(9101, first, ["Kim Quiller"], 2019, "10.5555/earlier")])
    assert lit("collection", "identify") == 0
    assert [e for e in events(coll, "id") if e["sha256"] == sha] == []


def test_a_shown_rival_standing_by_a_letter_mark_competes(coll, net):
    """Re-check of S7: a shown candidate is judged by the agent-quote author rule too, letter marks counted."""
    other = "Gizmo Pricing Among Rural Retailers Today"
    page = "\n".join([TITLE, "Kim Quiller", "Town Studies 2019", other, "Ann Quista, Bo Bee", "2019", *FILLER]) + "\n"
    rival = {"cid": "C2", "records": [rec("W9108", other, "Ann Quist", 2019)], "from": ["a title search"]}
    sha = waiting(coll, page=page, cands=[WRONG, rival])
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert [e for e in events(coll, "id") if e["sha256"] == sha] == []


@pytest.mark.parametrize("source", ["known", "web"])
def test_a_paper_shown_by_a_shared_identifier_counts_as_shown(coll, net, source):
    """Re-check of S5: a candidate shown as a run's record (source known or web) carrying the paper's DOI is the paper
    the agent was shown, though lit_merge's joining leaves such records' identifiers out."""
    shown = {"cid": "C2", "records": [{"source": source, "source_id": "k1", "fields": {
        "title": TITLE, "authors": ["Kim Quiller"], "doi": "10.5555/w.1"}}], "from": ["the run's paper W0001"]}
    sha = waiting(coll, cands=[WRONG, shown])
    search(net, [MINE])
    assert lit("collection", "identify") == 0
    assert [e for e in events(coll, "id") if e["sha256"] == sha] == []
    assert last_routing(sha)["route"] == "user"


def test_a_late_reading_for_a_file_in_an_open_batch_is_counted_with_the_batch(coll, capsys):
    """Re-check of Q6: ingest doesn't say such a file waits for a search, and status counts it in its open batch."""
    sha = routed(coll, 1)
    assert lit("collection", "batch") == 0
    assert lit("collection", "batch", "--reopen", "I0001") == 0
    assert lit("collection", "batch") == 0
    capsys.readouterr()
    assert lit("collection", "ingest", answers(reading(sha), bid="I0001")) == 0
    assert "waits for a search" not in capsys.readouterr().out.replace("0 wait for a search", "")
    assert lit("collection", "status") == 0
    waiting_line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("waiting:"))
    assert "(1 in an open batch)" in waiting_line
