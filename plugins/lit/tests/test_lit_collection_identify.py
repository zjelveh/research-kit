"""Candidates, `identify` and `resume` (collection spec §3.3 steps 1 and 2, §2.5's call store): every DOI on the first
pages looked up; the title query cleaned of emails, addresses, links and download stamps, and never sent for a file
from notes/lit/sources/; the automatic step; Crossref's search only when OpenAlex has no passing candidate; a page
that only cites its candidate goes to an agent; a run's paper is a candidate and a refused one isn't; scans and files
without text go to the user; only the owner identifies; a deferral queued and resumed; nothing sent twice; the call
store in lit's state folder."""
import hashlib
from datetime import datetime, timedelta, timezone

import pytest

import lit_collection
import lit_collection_db
import lit_identify
import lit_limits
import lit_merge
import lit_paths
import lit_store
from collection_kit import coll, computer, events, lit, own_id, page1_pdf, project, run_in  # noqa: F401 - coll
from lit_fake import FILLER, cr_item, oa_work, ok, pdf, pdf_bytes, status
from lit_store import Store

pytestmark = pytest.mark.needs_poppler
TITLE = "Widgets in Small Towns: A Field Study"
OWN = page1_pdf(TITLE, "Jane Doe", 2019)
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100
MINE = oa_work(9001, TITLE, ["Jane Doe"], 2019, "10.5555/w.1")
RELATED = oa_work(9002, "Gizmo Pricing and Widgets in Rural Counties", ["Rob Roe"], 2018, "10.5555/w.2")
UNRELATED = oa_work(9008, "Harbour Gizmos of the Northern Coast", ["Kim Zoe"], 2015, "10.5555/w.8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add(p, data: bytes, name="x.pdf", folder="notes/lit/pdfs") -> str:
    path = p / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    assert lit("collection", "add", path) == 0
    return sha(data)


def searching(r) -> bool:
    return "search" in r["params"]


def biblio(r) -> bool:
    return "query.bibliographic" in r["params"]


def oa_search(net, answer):
    """OpenAlex's title search: works (a list of dicts), answers in order (a list of Raw), or a function of the
    request."""
    if isinstance(answer, list) and all(isinstance(w, dict) for w in answer):
        answer = ok({"results": answer})
    net.add("api.openalex.org", "/works", answer, when=searching)


def cr_search(net, items):
    net.add("api.crossref.org", "/works", ok({"message": {"items": items}}), when=biblio)


def asked(net, host, test=lambda r: True) -> list:
    return [r for r in net.requests if r["host"] == host and test(r)]


def candidates() -> dict:
    return {x["sha256"]: x for x in lit_store.read_jsonl(lit_paths.state_dir() / "collection" / "candidates.jsonl")}


@pytest.fixture
def proj(coll, tmp_path):
    return project(tmp_path / "work")


def test_every_doi_on_the_first_pages_is_looked_up(proj, net, capsys):
    data = pdf_bytes(["A Report on Gizmos", "Rob Roe", "doi:10.5555/w.1.", *FILLER],
                     ["https://doi.org/10.5555/w.2?x=1 and 10.5555/w.3", *FILLER], FILLER)
    digest = add(proj, data)
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", ok(MINE))
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.2", ok(RELATED))
    net.add("api.crossref.org", "/works/10.5555/w.3", ok({"message": cr_item("10.5555/w.3", "Town Rules Revisited")}))
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    dois = [r["path"].removeprefix("/works/https://doi.org/") for r in asked(net, "api.openalex.org")
            if r["path"].startswith("/works/https://doi.org/")]
    assert dois == ["10.5555/w.1", "10.5555/w.2", "10.5555/w.3"]
    assert [r["path"] for r in asked(net, "api.crossref.org", lambda r: r["path"].startswith("/works/"))] == [
        "/works/10.5555/w.3"]
    line = candidates()[digest]
    assert line["route"] == "agent"
    got = {r["source_id"]: c["from"] for c in line["candidates"] for r in c["records"]}
    assert got == {"W9001": ["DOI 10.5555/w.1 on the first pages"], "W9002": ["DOI 10.5555/w.2 on the first pages"],
                   "10.5555/w.3": ["DOI 10.5555/w.3 on the first pages"]}
    assert [c["cid"] for c in line["candidates"]] == ["C1", "C2", "C3"]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "identify: 1 file: 0 settled by the automatic test, 1 for agents (lit collection batch --count), "
        "0 for the user's list (lit collection review)")


def test_the_title_query_is_cleaned(proj, net):
    dropped = ["Downloaded by 10.1.2.3 on 1 May 2024", "jane@example.org", "https://example.org/w",
               "This content downloaded from 10.1.2.3"]
    add(proj, pdf_bytes([*dropped, TITLE, "Jane Doe", *FILLER], FILLER, FILLER))
    oa_search(net, [])
    assert lit("collection", "identify") == 0
    [search] = asked(net, "api.openalex.org", searching)
    q = search["params"]["search"]
    assert TITLE in q and "Jane Doe" in q and search["params"]["per-page"] == "5"
    for line in dropped:
        assert line not in q
    assert "@" not in q and "10.1.2.3" not in q and "http" not in q and "ownloaded" not in q
    [biblio_call] = asked(net, "api.crossref.org", biblio)
    assert biblio_call["params"]["query.bibliographic"] == q


def test_no_title_search_for_a_file_from_notes_lit_sources(proj, net):
    add(proj, pdf_bytes([TITLE, "Jane Doe", "2019", "doi:10.5555/w.1", *FILLER], FILLER, FILLER), "draft.pdf",
        "notes/lit/sources")
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", ok(MINE))
    assert lit("collection", "identify") == 0
    assert [r for r in net.requests if searching(r) or biblio(r)] == []
    assert [r["path"] for r in net.requests] == ["/works/https://doi.org/10.5555/w.1"]
    [i] = events(lit_collection.open_collection().folder, "id")
    assert i["by"] == "auto" and i["record"]["source_id"] == "W9001"


def test_the_automatic_step_settles_a_paper_s_own_page(proj, net, capsys):
    digest = add(proj, OWN)
    oa_search(net, [RELATED, MINE])
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    [i] = events(lit_collection.open_collection().folder, "id")
    assert i["sha256"] == digest and i["by"] == "auto" and i["rule"] == "page 1: title, first author, year"
    assert i["record"]["source"] == "openalex" and i["record"]["source_id"] == "W9001" and i["paper"] is True
    assert i["identifiers"] == ["doi:10.5555/w.1", "openalex:W9001"] and i["replaces"] == []
    assert asked(net, "api.crossref.org") == []
    assert digest not in candidates()
    assert "1 settled by the automatic test" in capsys.readouterr().out


def test_crossref_searches_only_when_openalex_has_no_passing_candidate(proj, net):
    digest = add(proj, OWN)
    oa_search(net, [UNRELATED])
    cr_search(net, [cr_item("10.5555/w.1", TITLE, [("Jane", "Doe")], 2019)])
    assert lit("collection", "identify") == 0
    [call] = asked(net, "api.crossref.org", biblio)
    assert call["params"]["rows"] == "5"
    [i] = events(lit_collection.open_collection().folder, "id")
    assert i["sha256"] == digest and i["by"] == "auto" and i["record"]["source"] == "crossref"


def test_a_page_that_only_cites_its_candidate_goes_to_an_agent(proj, net):
    citing = pdf_bytes(["Gizmo Effects in Rural Counties", "Ann Poe", "2021",
                        "As Doe (2019) found for widgets in small towns, gizmos follow the same rules.", *FILLER],
                       ["doi:10.5555/w.1", *FILLER], FILLER)
    digest = add(proj, citing)
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", ok(MINE))
    oa_search(net, [])
    cr_search(net, [])
    assert lit("collection", "identify") == 0
    assert events(lit_collection.open_collection().folder, "id") == []
    line = candidates()[digest]
    assert line["route"] == "agent"
    [c1] = line["candidates"]
    assert c1["cid"] == "C1" and [r["source_id"] for r in c1["records"]] == ["W9001"]
    assert c1["from"] == ["DOI 10.5555/w.1 on the first pages"]


PAPERS = [(1, TITLE, "Jane Doe", 2019), (3, "Town Councils and Their Widget Budgets", "Ann Poe", 2020)]
CHECK = page1_pdf("Town Councils and Widget Practices", "Bob Smith", 2020)


def test_a_run_s_paper_is_a_candidate_and_a_refused_one_is_not(proj, net):
    run = run_in(proj, n=0, selected="W0001\nW0002\n")
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": f"W900{n}",
                            "fields": {"title": t, "authors": [a], "year": y, "doi": f"10.5555/w.{n}",
                                       "openalex": f"W900{n}",
                                       **({"pdf_urls": ["https://pub.example.org/w3.pdf"]} if n == 3 else {})}}
                           for n, t, a, y in PAPERS], strand="s1")
        lit_merge.merge(store)
    net.add("pub.example.org", "/w3.pdf", pdf(CHECK))
    assert lit("fetch", run) == 0
    (run / "inbox").mkdir(exist_ok=True)
    (run / "inbox" / "doe.pdf").write_bytes(OWN)
    assert lit("inbox", run, "--apply") == 0
    assert lit("confirm", run, "W0001", "no") == 0
    oa_search(net, lambda req: ok({"results": [MINE] if TITLE in req["params"]["search"] else []}))
    cr_search(net, [])
    assert lit("collection", "identify") == 0
    got = candidates()
    [c1] = got[sha(CHECK)]["candidates"]
    assert [r["source_id"] for r in c1["records"]] == ["W9003"] and c1["from"] == ["the run's paper W0002"]
    assert got[sha(OWN)]["route"] == "agent" and got[sha(OWN)]["candidates"] == []
    assert events(lit_collection.open_collection().folder, "id")[-1]["by"] == "auto"     # the inbox's, withdrawn


def test_scans_and_files_without_text_go_to_the_user(proj, net, capsys):
    scan = add(proj, pdf_bytes([]), "scan.pdf")
    doc = add(proj, OLE, "old.doc")
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    got = candidates()
    assert (got[scan]["route"], got[scan]["why"], got[scan]["candidates"]) == ("user", "scan", [])
    assert (got[doc]["route"], got[doc]["why"], got[doc]["candidates"]) == ("user", "no text", [])
    assert net.requests == []
    assert "2 for the user's list (lit collection review)" in capsys.readouterr().out


def test_only_the_owner_identifies(proj, net, monkeypatch, tmp_path, capsys):
    own_id("c-00000001")
    add(proj, OWN)
    computer(monkeypatch, tmp_path, "host-b")
    own_id("c-0000000b", "host-b")
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert net.requests == []
    assert capsys.readouterr().out.splitlines()[-1].endswith("; 1 owned by another computer")
    assert candidates() == {}


def test_identify_reads_a_text_no_computer_read(proj, net):
    digest = sha(OWN)
    c = lit_collection.open_collection()
    path = proj / "x.pdf"
    path.write_bytes(OWN)
    c.store(path, digest, "pdf")
    c.append("file", sha256=digest, bytes=len(OWN), ext="pdf", pages=None,
             **{"from": {"project": {"name": "proj-a", "roots": []}, "path": "x.pdf", "sources": False}})
    oa_search(net, [MINE])
    assert lit("collection", "identify") == 0
    [t] = events(c.folder, "text")
    assert t["sha256"] == digest and t["pages"] == 3
    assert events(c.folder, "id")[0]["sha256"] == digest


def test_a_deferral_is_queued_and_resumed(proj, net, monkeypatch, capsys):
    digest = add(proj, OWN)
    oa_search(net, [status(429, "Insufficient budget", {"x-ratelimit-reset": "60"}), ok({"results": [MINE]})])
    capsys.readouterr()
    assert lit("collection", "identify") == 75
    assert any(x.startswith("DEFERRED: openalex until ") for x in capsys.readouterr().out.splitlines())
    queue = lit_store.read_jsonl(lit_paths.state_dir() / "collection" / "queue.jsonl")
    assert [e["work"] for e in queue] == [{"command": "identify", "file": digest}]
    assert events(lit_collection.open_collection().folder, "id") == [] and candidates() == {}

    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    assert lit("collection", "resume") == 0
    [i] = events(lit_collection.open_collection().folder, "id")
    assert i["sha256"] == digest and i["by"] == "auto"
    assert lit_store.read_jsonl(lit_paths.state_dir() / "collection" / "queue.jsonl") == []
    capsys.readouterr()
    assert lit("collection", "resume") == 0
    assert capsys.readouterr().out.splitlines() == ["resume: nothing due"]


def test_identify_and_resume_count_the_files_they_queue(proj, net, monkeypatch, capsys):
    """A queued file isn't left out of the line: the deferral says when the limit resets, the line how many wait."""
    add(proj, OWN)
    budget = status(429, "Insufficient budget", {"x-ratelimit-reset": "60"})
    oa_search(net, [budget, budget, ok({"results": [MINE]})])
    capsys.readouterr()
    assert lit("collection", "identify") == 75
    assert capsys.readouterr().out.splitlines()[0] == (
        "identify: 0 files: 0 settled by the automatic test, 0 for agents (lit collection batch --count), 0 for the "
        "user's list (lit collection review); 1 queued for lit collection resume")
    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    assert lit("collection", "resume") == 75
    assert capsys.readouterr().out.splitlines()[0] == (
        "resume: 0 files: 0 settled by the automatic test, 0 for agents (lit collection batch --count), 0 for the "
        "user's list (lit collection review); 1 queued for lit collection resume")


def test_identify_again_sends_nothing(proj, net):
    add(proj, OWN)
    add(proj, pdf_bytes(["Gizmo Effects in Rural Counties", "Ann Poe", "2021", *FILLER], FILLER, FILLER), "y.pdf")
    oa_search(net, [MINE])
    cr_search(net, [])
    assert lit("collection", "identify") == 0
    n, before = len(net.requests), events(lit_collection.open_collection().folder)
    assert n > 0
    assert lit("collection", "identify") == 0
    assert len(net.requests) == n
    assert events(lit_collection.open_collection().folder) == before


def test_the_call_store_is_in_lit_s_state_folder(proj, net, coll, tmp_path):
    add(proj, OWN)
    oa_search(net, [MINE])
    assert lit("collection", "identify") == 0
    calls = lit_store.read_jsonl(lit_paths.state_dir() / "collection" / "calls.jsonl")
    assert calls and {c["service"] for c in calls} == {"openalex"} and {c["purpose"] for c in calls} == {"identify"}
    assert all(c["paper"] == sha(OWN)[:16] for c in calls)
    assert (lit_paths.state_dir() / "collection" / "responses").is_dir()
    for folder in (coll, proj):
        assert not [p for p in folder.rglob("*") if p.name in ("calls.jsonl", "responses", "queue.jsonl",
                                                                "candidates.jsonl")]
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        assert db.view.files[sha(OWN)].state == "identified"


def test_identify_lets_the_database_go_before_it_calls(coll, proj, net):
    """S4: identify holds this computer's database lock only while it reads the database, never through a call."""
    from collection_kit import db_lock_free
    digest = add(proj, OWN)
    free = []

    def answer(req):
        free.append(db_lock_free())
        return ok({"results": [MINE]})
    oa_search(net, answer)
    assert lit("collection", "identify") == 0
    assert free == [True]
    assert [e["sha256"] for e in events(coll, "id")] == [digest]


def test_identify_leaves_a_file_the_user_settled(coll, net, capsys):
    """S7: identify writes nothing, and calls nothing, for a file the user has settled (it is no longer
    unidentified)."""
    from collection_kit import put_text
    digest = put_text(coll, OWN, [f"{TITLE}\nJane Doe\n2019\n" + "\n".join(FILLER)])
    lit_collection.open_collection().append("id", sha256=digest, paper=False, identifiers=[], record=None,
                                            by="user", answer="not a paper", replaces=[])
    assert lit("collection", "identify") == 0
    assert net.requests == [] and [e["by"] for e in events(coll, "id")] == ["user"]


# -- review fixes I-B2, I-I3 (2026-12-21) ------------------------------------------------------------------------------

def test_a_correction_page_printing_the_original_s_doi_goes_to_an_agent(proj, net):
    """I-B2: a page headed by a line that is only "CORRECTION", printing the original's title, authors, year and DOI,
    is a notice: no automatic id as the original."""
    data = pdf_bytes(["Town Studies", "CORRECTION", f"Article title: {TITLE}", "Authors: Jane Doe",
                      "Journal: Town Studies, 2019", "doi:10.5555/w.1", *FILLER], FILLER, FILLER)
    digest = add(proj, data)
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", ok(MINE))
    oa_search(net, [MINE])
    cr_search(net, [])
    assert lit("collection", "identify") == 0
    assert events(lit_collection.open_collection().folder, "id") == []
    assert candidates()[digest]["route"] == "agent"


@pytest.mark.parametrize("stamp", [
    "[ Access provided at 1 May 2024 from University of Widgets ]",
    "Authorized licensed use limited to: University of Widgets. Downloaded on May 01,2024 at 10:00:00 UTC",
    "Downloaded on 1 May 2024 by a reader of Town Studies",
    "Licensed to the Widget County Public Reading Room",
    "Copy provided by the Widget University Library for its readers",
    "This content downloaded from Widget Hall on Mon, 1 May 2024"])
def test_more_download_stamps_never_reach_a_title_search(stamp):
    """I-I3: lines with a download stamp go from the title query."""
    query = lit_identify.query_lines("\n".join([stamp, TITLE, "Jane Doe", *FILLER]))
    assert TITLE in query and "Widget University" not in query and "Widget County" not in query
    assert stamp not in query and "University of Widgets" not in query and "Widget Hall" not in query


def test_identify_tells_a_file_that_is_gone_from_one_that_is_arriving(coll, monkeypatch, tmp_path, capsys):
    """Neither has a text here: one was whole here and is gone, one was still arriving when its event was written, and
    one is here while another computer's text of it isn't."""
    import lit_collection_text
    c = lit_collection.open_collection()
    where = {"project": {"name": "proj-a", "roots": ["a" * 40]}, "path": "notes/lit/pdfs/x.pdf", "sources": False}
    c.files.mkdir(exist_ok=True)
    (c.files / f"{sha(OWN)}.pdf").write_bytes(OWN)
    own_id("c-00000001")
    for name, whole in (("a" * 64, True), ("b" * 64, False), (sha(OWN), True)):
        c.append("file", sha256=name, bytes=10, ext="pdf", pages=3, whole=whole, **{"from": where})
    with monkeypatch.context() as m:
        computer(m, tmp_path, "host-b")
        t = lit_collection_text.measured("pdf", "Invented words. " * 200, sha(OWN))
        lit_collection.open_collection().append(
            "text", sha256=sha(OWN), text_sha256="f" * 64, pages=t.pages, chars=t.chars, first=t.first, thin=t.thin,
            scan=t.scan, cut=t.cut, timeout=t.timeout, unreadable=t.unreadable)
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    [said] = [x for x in capsys.readouterr().out.splitlines() if x.startswith("identify: 0 files: ")]
    assert said.endswith("; 2 not synced here yet; 1 gone from the collection, or not synced back yet")
