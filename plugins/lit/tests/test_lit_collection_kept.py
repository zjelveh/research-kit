"""Kept files from runs (collection spec §3.1, plan settled points 10, 11 and 30): every kept file gives a `file`
event; an `auto` id only by the automatic test (a printed DOI alone isn't enough); `check` and `scan` files get none
and go to identification; a person's word (`--as` once settled, `confirm yes`) gives `user`, replacing what isn't a
user's; `confirm no` withdraws; fetch's kept files too; each log line once; `sync` writes the same and leaves the run
folder unchanged; a kept file whose bytes are gone is skipped."""
import hashlib

import pytest

import lit_collection
import lit_collection_db
import lit_merge
from collection_kit import (coll, events, lit, page1_pdf, project, roots, run_in, set_collection,  # noqa: F401
                            snapshot)
from lit_fake import FILLER, pdf, pdf_bytes
from lit_store import Store

pytestmark = pytest.mark.needs_poppler
RUN = "notes/lit/searches/run"
AUTO = "page 1: title, first author, year"
PAPERS = [(1, "Widgets in Small Towns: A Field Study", "Jane Doe", 2019),
          (2, "Gizmo Pricing in Rural Counties and Towns", "Rob Roe", 2018),
          (3, "Town Councils and Their Widget Budgets", "Ann Poe", 2020),
          (4, "Widget Markets in Mountain Villages", "Lee Moe", 2017),
          (5, "Gizmos and Widgets in Coastal Towns", "Kim Zoe", 2021)]
CHECK = page1_pdf("Town Councils and Widget Practices", "Bob Smith", 2020)    # 3 of W0003's 4 title words, no author
SCAN = pdf_bytes([])


def orec(n, title, author, year, **more) -> dict:
    return {"source": "openalex", "source_id": f"W900{n}",
            "fields": {"title": title, "authors": [author], "year": year, "doi": f"10.5555/w.{n}",
                       "openalex": f"W900{n}", **more}}


def own(n) -> bytes:
    _, title, author, year = PAPERS[n - 1]
    return page1_pdf(title, author, year)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make(tmp_path, selected="W0001\nW0002\nW0003\nW0004\nW0005\n", urls=None, name="proj-a"):
    """proj-a (or `name`) and its run; `urls` gives a paper's open-access PDF URL by number."""
    p = project(tmp_path / "work", name)
    run = run_in(p, n=0, selected=selected)
    with Store.open(run, "merge") as store:
        store.add_records([orec(*x, **({"pdf_urls": [(urls or {})[x[0]]]} if x[0] in (urls or {}) else {}))
                           for x in PAPERS], strand="s1")
        lit_merge.merge(store)
    return p, run


def put(run, name, data):
    (run / "inbox").mkdir(exist_ok=True)
    (run / "inbox" / name).write_bytes(data)


def ident(p) -> dict:
    return {"name": p.name, "roots": list(roots(p))}


def ids(folder) -> list:
    return events(folder, "id")


def view():
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        return db.view


def test_a_kept_file_gets_auto_only_by_the_automatic_test(coll, tmp_path):
    p, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    [f] = events(coll, "file")
    assert f["sha256"] == sha(own(1)) and f["ext"] == "pdf" and f["pages"] == 3 and f["bytes"] == len(own(1))
    assert set(f["from"]) == {"project", "run", "lit_id", "line"}
    assert f["from"]["project"] == ident(p) and f["from"]["run"] == RUN and f["from"]["lit_id"] == "W0001"
    assert f["from"]["line"].endswith(f" {sha(own(1))}")
    [i] = ids(coll)
    assert i["by"] == "auto" and i["rule"] == AUTO and i["sha256"] == f["sha256"] and i["paper"] is True
    assert i["record"]["source"] == "openalex" and i["record"]["source_id"] == "W9001"
    assert set(i["record"]) == {"source", "source_id", "fields"}
    assert i["identifiers"] == ["doi:10.5555/w.1", "openalex:W9001"] and i["replaces"] == []
    assert i["from"] == f["from"]
    assert (coll / "files" / f"{f['sha256']}.pdf").read_bytes() == own(1)
    assert events(coll, "text")[0]["sha256"] == f["sha256"]
    assert view().files[f["sha256"]].state == "identified"


def test_a_printed_doi_alone_is_not_enough(coll, tmp_path):
    _, run = make(tmp_path)
    printed = pdf_bytes(["doi:10.5555/w.2", *FILLER], FILLER, FILLER)
    put(run, "doi.pdf", printed)
    assert lit("inbox", run, "--apply") == 0
    with Store.open(run, "status") as store:
        assert [c["identity"] for c in store.calls() if c["service"] == "inbox"] == ["doi"]
    [f] = events(coll, "file")
    assert f["sha256"] == sha(printed) and f["from"]["lit_id"] == "W0002"
    assert ids(coll) == []


def test_check_and_scan_get_no_id(coll, tmp_path, net):
    _, run = make(tmp_path, selected="W0003\n", urls={3: "https://pub.example.org/w3.pdf"})
    net.add("pub.example.org", "/w3.pdf", pdf(CHECK))
    assert lit("fetch", run) == 0
    with Store.open(run, "status") as store:
        assert store.works()["W0003"]["retrieval"] == "check"
    put(run, "scan.pdf", SCAN)
    assert lit("inbox", run, "--apply", "--as", "scan.pdf=W0004") == 0
    with Store.open(run, "status") as store:
        assert store.works()["W0004"]["retrieval"] == "scan"
    got = {e["sha256"]: e for e in events(coll, "file")}
    assert set(got) == {sha(CHECK), sha(SCAN)}
    assert got[sha(CHECK)]["from"]["lit_id"] == "W0003" and got[sha(SCAN)]["from"]["lit_id"] == "W0004"
    assert ids(coll) == []
    v = view()
    for digest, w in ((sha(CHECK), "W0003"), (sha(SCAN), "W0004")):
        f = v.files[digest]
        assert f.state == "unidentified"
        assert [(s["project"]["name"], s["run"], s["lit_id"]) for s in f.sources] == [("proj-a", RUN, w)]


def test_a_person_s_word_gives_user(coll, tmp_path, net):
    _, run = make(tmp_path, selected="W0003\n", urls={3: "https://pub.example.org/w3.pdf"})
    put(run, "two.pdf", own(2))
    assert lit("inbox", run, "--apply", "--as", "two.pdf=W0002") == 0
    [i] = ids(coll)
    assert i["by"] == "user" and i["sha256"] == sha(own(2)) and i["record"]["source_id"] == "W9002"
    assert i["identifiers"] == ["doi:10.5555/w.2", "openalex:W9002"] and i["replaces"] == []
    assert i["from"]["lit_id"] == "W0002"

    net.add("pub.example.org", "/w3.pdf", pdf(CHECK))
    assert lit("fetch", run) == 0
    assert len(ids(coll)) == 1
    c = lit_collection.open_collection()
    first = c.append("id", sha256=sha(CHECK), paper=True, identifiers=["doi:10.5555/w.3"],
                     record=orec(*PAPERS[2]), by="auto", rule=AUTO, replaces=[])
    assert lit("confirm", run, "W0003", "yes") == 0
    mine = ids(coll)[-1]
    assert mine["by"] == "user" and mine["sha256"] == sha(CHECK) and mine["record"]["source_id"] == "W9003"
    assert mine["replaces"] == [first] and mine["from"]["lit_id"] == "W0003"
    assert view().files[sha(CHECK)].state == "identified"

    put(run, "scan.pdf", SCAN)
    assert lit("inbox", run, "--apply", "--as", "scan.pdf=W0004") == 0
    assert [e["sha256"] for e in ids(coll)] == [sha(own(2)), sha(CHECK), sha(CHECK)]
    assert lit("confirm", run, "W0004", "yes") == 0
    last = ids(coll)[-1]
    assert last["by"] == "user" and last["sha256"] == sha(SCAN) and last["record"]["source_id"] == "W9004"
    assert last["replaces"] == []


def test_confirm_no_withdraws(coll, tmp_path):
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    [auto] = ids(coll)
    assert auto["by"] == "auto"
    assert lit("confirm", run, "W0001", "no") == 0
    [no] = events(coll, "not-this-paper")
    assert no["sha256"] == sha(own(1)) and no["withdraws"] == [auto["id"]]
    assert no["from"]["lit_id"] == "W0001" and no["from"]["run"] == RUN and no["from"]["line"]
    assert view().files[sha(own(1))].state == "unidentified"


def test_fetch_s_kept_file_too(coll, tmp_path, net):
    _, run = make(tmp_path, selected="W0005\n", urls={5: "https://pub.example.org/w5.pdf"})
    net.add("pub.example.org", "/w5.pdf", pdf(own(5)))
    assert lit("fetch", run) == 0
    [f] = events(coll, "file")
    assert f["sha256"] == sha(own(5)) and f["from"]["lit_id"] == "W0005"
    [i] = ids(coll)
    assert i["by"] == "auto" and i["record"]["source_id"] == "W9005" and i["sha256"] == f["sha256"]


def test_each_log_line_once_and_sync_writes_them(coll, tmp_path):
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    before = events(coll)
    assert lit("merge", run) == 0
    assert events(coll) == before

    set_collection("")
    _, other = make(tmp_path / "second", name="proj-b")     # another project: two proj-a repositories made in one
    #                                                        second have one root commit, so they are one project
    put(other, "doe.pdf", own(1))
    assert lit("inbox", other, "--apply") == 0
    set_collection(coll)
    n = len(events(coll))
    was = snapshot(other)
    assert lit("collection", "sync", other) == 0
    assert snapshot(other) == was
    new = events(coll)[n:]
    files = [e for e in new if e["kind"] == "file"]
    autos = [e for e in new if e["kind"] == "id"]
    assert len(files) == 1 and files[0]["sha256"] == sha(own(1)) and files[0]["from"]["lit_id"] == "W0001"
    assert len(autos) == 1 and autos[0]["by"] == "auto" and autos[0]["record"]["source_id"] == "W9001"
    assert autos[0]["from"] == files[0]["from"]
    assert not [e for e in new if e["kind"] == "text"]                  # the bytes were in the collection already
    n = len(events(coll))
    assert lit("collection", "sync", other) == 0
    assert len(events(coll)) == n
    assert lit("merge", other) == 0
    assert len(events(coll)) == n


def test_a_kept_file_whose_bytes_are_gone_is_skipped(coll, tmp_path):
    set_collection("")
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    (run / "pdfs" / "W0001.pdf").unlink()
    set_collection(coll)
    assert lit("collection", "sync", run) == 0
    assert events(coll, "file") == [] and ids(coll) == []


# -- review fixes S7, S10 (2026-12-21) ---------------------------------------------------------------------------------

def test_a_file_the_user_settled_gets_no_auto(coll, tmp_path):
    """S7: a kept file the user has settled already gets its file event, but no auto id that could disagree."""
    p, run = make(tmp_path)
    data = own(1)
    c = lit_collection.open_collection()
    c.append("file", sha256=sha(data), bytes=len(data), ext="pdf", pages=3,
             **{"from": {"project": ident(p), "path": "notes/elsewhere.pdf", "sources": False}})
    c.append("id", sha256=sha(data), paper=True, identifiers=["doi:10.5555/w.2", "openalex:W9002"],
             record=orec(*PAPERS[1]), by="user", answer="10.5555/w.2", replaces=[])
    put(run, "doe.pdf", data)
    assert lit("inbox", run, "--apply") == 0
    assert [e["by"] for e in ids(coll)] == ["user"] and len(events(coll, "file")) == 2
    assert view().files[sha(data)].state == "identified"


PRE = {"source": "arxiv", "source_id": "2101.00001",
       "fields": {"title": PAPERS[0][1], "authors": ["Jane Doe"], "year": 2019, "arxiv": "2101.00001",
                  "doi": "10.48550/arxiv.2101.00001", "type": "preprint"}}


def test_a_person_s_word_names_only_the_record_it_matched(coll, tmp_path):
    """S10: the run joined a preprint and its article by title; a person's word on the preprint's file names only the
    preprint's identifiers (the record lit_identity's best version matched), so the collection doesn't join them."""
    p = project(tmp_path / "work")
    run = run_in(p, n=0, selected="W0001\n")
    with Store.open(run, "merge") as store:
        store.add_records([orec(*PAPERS[0]), PRE], strand="s1")
        lit_merge.merge(store)
        assert len(store.works()) == 1
    put(run, "pre.pdf", page1_pdf(PAPERS[0][1], "Jane Doe", 2019, doi="10.48550/arxiv.2101.00001"))
    assert lit("inbox", run, "--apply", "--as", "pre.pdf=W0001") == 0
    [i] = ids(coll)
    assert i["by"] == "user" and i["record"]["source"] == "arxiv"
    assert i["identifiers"] == ["doi:10.48550/arxiv.2101.00001", "arxiv:2101.00001"]
    v = view()
    assert v.paper_of("doi:10.5555/w.1").key != v.paper_of("arxiv:2101.00001").key


def test_the_record_a_person_s_word_names():
    """S10: the record whose version scores best on the file's first pages; on a tie, or with no text, the paper's
    best index record."""
    import lit_collection_runs
    article = orec(*PAPERS[0])
    assert lit_collection_runs.matched_record([PRE, article], None) is article


# -- review fixes S15, S17 (2026-12-21) --------------------------------------------------------------------------------

def test_a_kept_file_still_arriving_from_another_computer(coll, tmp_path, capsys):
    """S17: the run's kept file is in files/ already but doesn't match yet: sync writes its events, leaves the copy
    alone, and exits 0."""
    set_collection("")
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    set_collection(coll)
    (coll / "files").mkdir(exist_ok=True)
    (coll / "files" / f"{sha(own(1))}.pdf").write_bytes(own(1)[:50])
    assert lit("collection", "sync", run) == 0
    assert [e["sha256"] for e in events(coll, "file")] == [sha(own(1))]
    assert (coll / "files" / f"{sha(own(1))}.pdf").read_bytes() == own(1)[:50]


def test_runs_write_no_absolute_path(coll, tmp_path):
    """S15: nothing absolute goes into an event from a run, and the hook writes nothing in the run folder that names
    the collection's folder or lit's own folders."""
    import lit_paths
    from collection_kit import absolute_strings
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    assert lit("confirm", run, "W0001", "no") == 0
    assert absolute_strings(events(coll), tmp_path) == []
    for path in run.rglob("*"):
        if path.is_file() and path.suffix in (".jsonl", ".csv", ".md", ".json", ".txt"):
            text = path.read_text(encoding="utf-8", errors="replace")
            assert str(coll) not in text and str(lit_paths.state_dir()) not in text, path


# -- links are never followed (lit 0.7.1, the user 2026-12-21) ---------------------------------------------------------

USERS_CALL = "whether what it leads to belongs in the collection is the user's call"

def test_a_kept_file_that_is_a_link_is_not_followed(coll, tmp_path, capsys):
    """A run whose kept PDF is a link is refused by sync, which names the link: nothing of the run is read (re-check
    fix: the full-text decisions are checked against these bytes too)."""
    set_collection("")
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    kept = run / "pdfs" / "W0001.pdf"
    elsewhere = tmp_path / "elsewhere" / "W0001.pdf"
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(kept.read_bytes())
    kept.unlink()
    kept.symlink_to(elsewhere)
    set_collection(coll)
    capsys.readouterr()
    assert lit("collection", "sync", run) == 2
    assert events(coll) == [] and list((coll / "files").iterdir()) == []
    assert capsys.readouterr().err.strip() == (
        f"lit: {kept} is a link, and lit's collection reads nothing through a link, so nothing of {run} goes there; "
        f"{USERS_CALL}")


def test_a_run_reached_through_a_link_writes_nothing(coll, tmp_path, capsys):
    """A run whose path goes through a link writes nothing to the collection after a command, and sync refuses it; the
    run by its own path writes."""
    set_collection("")
    p, run = make(tmp_path)
    via = tmp_path / "via"
    via.symlink_to(p, target_is_directory=True)
    linked = via / RUN
    put(linked, "doe.pdf", own(1))
    set_collection(coll)
    capsys.readouterr()
    assert lit("inbox", linked, "--apply") == 0
    assert (f"lit: collection: {linked} goes through a link ({via}), and lit's collection reads nothing through a "
            f"link, so nothing of this run goes there; {USERS_CALL}") in capsys.readouterr().err.splitlines()
    assert events(coll) == []
    assert lit("collection", "sync", linked) == 2
    assert capsys.readouterr().err.strip() == (f"lit: {linked} goes through a link ({via}), and lit's collection reads "
                                               f"nothing through a link; {USERS_CALL}")
    assert events(coll) == []
    assert lit("collection", "sync", run) == 0
    assert len(events(coll, "file")) == 1


def kept_then_linked(tmp_path, coll):
    """proj-a's run with W0001 kept while no collection was set, then its pdfs/W0001.pdf made a link to a copy."""
    set_collection("")
    p, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    kept = run / "pdfs" / "W0001.pdf"
    elsewhere = tmp_path / "elsewhere" / "W0001.pdf"
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(kept.read_bytes())
    kept.unlink()
    kept.symlink_to(elsewhere)
    set_collection(coll)
    return p, run


def test_the_hook_names_a_kept_file_that_is_a_link(coll, tmp_path, capsys):
    """Review fix: after a command, a run whose kept file is a link writes nothing, and the hook names the link."""
    _, run = kept_then_linked(tmp_path, coll)
    capsys.readouterr()
    assert lit("merge", run) == 0
    assert (f"lit: collection: {run / 'pdfs' / 'W0001.pdf'} is a link, and lit's collection reads nothing through a "
            f"link, so nothing of this run goes there; {USERS_CALL}") in capsys.readouterr().err.splitlines()
    assert events(coll) == []


def test_a_linked_pdfs_folder_is_named_not_read(coll, tmp_path, capsys):
    """A run whose pdfs/ folder is a link: sync refuses it, naming the link, and reads nothing in it."""
    set_collection("")
    _, run = make(tmp_path)
    put(run, "doe.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    moved = tmp_path / "elsewhere"
    (run / "pdfs").rename(moved)
    (run / "pdfs").symlink_to(moved, target_is_directory=True)
    set_collection(coll)
    capsys.readouterr()
    assert lit("collection", "sync", run) == 2
    assert capsys.readouterr().err.strip() == (
        f"lit: {run / 'pdfs'} is a link, and lit's collection reads nothing through a link, so nothing of {run} goes "
        f"there; {USERS_CALL}")
    assert events(coll) == []


def test_a_run_whose_own_file_is_a_link_writes_nothing(coll, tmp_path, capsys):
    """Review fix: a run one of whose own files is a link writes nothing; sync refuses it, the hook says so."""
    set_collection("")
    _, run = make(tmp_path)
    records = run / "records.jsonl"
    elsewhere = tmp_path / "elsewhere.jsonl"
    elsewhere.write_bytes(records.read_bytes())
    records.unlink()
    records.symlink_to(elsewhere)
    set_collection(coll)
    capsys.readouterr()
    assert lit("collection", "sync", run) == 2
    assert capsys.readouterr().err.strip() == (
        f"lit: {records} is a link, and lit's collection reads nothing through a link, so nothing of {run} goes there; "
        f"{USERS_CALL}")
    assert events(coll) == []
    selected = run / "selected.txt"              # merge rewrites records.jsonl, which would replace its link
    records.unlink()
    records.write_bytes(elsewhere.read_bytes())
    elsewhere.write_bytes(selected.read_bytes())
    selected.unlink()
    selected.symlink_to(elsewhere)
    assert lit("merge", run) == 0
    assert (f"lit: collection: {selected} is a link, and lit's collection reads nothing through a link, so nothing of "
            f"this run goes there; {USERS_CALL}") in capsys.readouterr().err.splitlines()
    assert events(coll) == []
