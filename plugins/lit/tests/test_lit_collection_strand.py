"""The `collection` strand (collection spec §4.4, plan settled points 18 and 19): its records carry each paper's best
index record and merge with the run's index records; papers keyed file: or run:, and those the collection knows only
from this run, are left out and counted; the two indexes fused by rank; a record's ID stable across a key change; one
calls.jsonl line, which its records name as their call; status.md's line; no setting or a project not declared in
fails before any call; an unreachable folder stops the strand and queues it. Events and texts are made by hand
(put_text): no poppler; OpenAlex is replayed (net)."""
import json
import re
import shutil
from datetime import datetime, timedelta, timezone

import lit_collection
import lit_collection_db
import lit_limits
import lit_openalex
import lit_store
from collection_kit import B, coll, lit, project, put_text, roots, run_in, set_collection  # noqa: F401 - coll: fixture
from lit_collection_find import fts_query
from lit_fake import FILLER, oa_work, ok
from lit_store import Store

RUN = "notes/lit/searches/run"
T = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
STRANDS = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets"

[[strand]]
id = "c1"
source = "collection"
query = "widgets in towns"
cap = {cap}
'''
QUERY = "widgets in towns"


def oa(n, title, doi=None, **more) -> dict:
    """An OpenAlex record as lit's parser writes it."""
    return lit_openalex.parse_work(oa_work(n, title, doi=doi, **more))


def cr(doi, title, **more) -> dict:
    return {"source": "crossref", "source_id": doi,
            "fields": {"title": title, "authors": ["Jane Doe"], "year": 2019, "doi": doi, "venue": "Town Studies",
                       **more}}


def pm(pmid, title, **more) -> dict:
    return {"source": "pubmed", "source_id": pmid,
            "fields": {"title": title, "authors": ["Jane Doe"], "year": 2019, "pmid": pmid, **more}}


def held(*records, project=B, lit_id="W0001", run=RUN) -> str:
    return lit_collection.open_collection().append("paper", project=project, run=run, lit_id=lit_id,
                                                   records=list(records), found_by=["s1"], absorbed=[])


def ided(sha, record, by="auto") -> str:
    import lit_collection_papers
    return lit_collection.open_collection().append(
        "id", sha256=sha, paper=True, identifiers=lit_collection_papers.identifiers(record["fields"]), record=record,
        by=by, replaces=[])


def page(*lines) -> str:
    return "\n".join([*lines, *FILLER]) + "\n"


def from_b(name) -> dict:
    return {"project": B, "path": f"notes/lit/pdfs/{name}.pdf", "sources": False}


def a_run(tmp_path, cap=200):
    p = project(tmp_path / "work")
    return p, run_in(p, n=0, strands=STRANDS.replace("{cap}", str(cap)))


def s1(net, *works):
    net.add("api.openalex.org", "/works", ok({"meta": {"count": len(works)}, "results": list(works)}))


def records(run) -> list:
    path = run / "records.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def mine(run, strand="c1") -> list:
    return [r for r in records(run) if strand in r["strands"]]


def clock(monkeypatch, when) -> None:
    monkeypatch.setattr(lit_store, "_now", lambda: when)
    monkeypatch.setattr(lit_limits, "_now", lambda: when)


def test_its_records_merge_with_index_records_and_a_duplicate_is_one_paper(coll, tmp_path, net, capsys):
    one = oa(9001, "Widgets in small towns", doi="10.5555/w.1")
    held(one)
    p, run = a_run(tmp_path)
    s1(net, oa_work(9001, "Widgets in small towns", doi="10.5555/w.1"))
    assert lit("search", run) == 0
    got = {(r["source"], r["source_id"]): r for r in records(run)}
    assert got[("openalex", "W9001")]["strands"] == ["s1"]
    c = got[("collection", "doi:10.5555/w.1")]
    assert c["strands"] == ["c1"] and c["fields"] == one["fields"]
    assert "c1: 1 records (collection)" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        assert len(store.works()) == 1


def test_each_hit_carries_the_best_index_record(coll, tmp_path, net):
    two = cr("10.5555/w.2", "Widgets in towns of the south", pmid="72")
    held(pm("72", "Widgets in towns of the south", doi="10.5555/w.2"), two, lit_id="W0002")
    three = oa(9003, "Widgets in towns of the west", doi="10.5555/w.3")
    held(cr("10.5555/w.3", "Widgets in towns of the west"), three, lit_id="W0003")
    p, run = a_run(tmp_path)
    s1(net)
    assert lit("search", run) == 0
    got = {r["source_id"]: r for r in mine(run)}
    assert set(got) == {"doi:10.5555/w.2", "doi:10.5555/w.3"}
    assert got["doi:10.5555/w.2"]["fields"] == two["fields"]
    assert got["doi:10.5555/w.3"]["fields"] == three["fields"]


def test_file_and_run_papers_and_papers_only_this_run_holds_are_left_out(coll, tmp_path, net, capsys):
    p, run = a_run(tmp_path)
    put_text(coll, b"unidentified", [page("Widgets in towns, a draft")], **from_b("draft"))
    s2 = {"source": "s2", "source_id": "abc123", "fields": {"title": "Widgets in towns, an S2 record", "year": 2019}}
    held(s2, lit_id="W0005")                                  # no identifier: a run: paper
    held(oa(9009, "Widgets in towns of the north", doi="10.5555/w.9"),
         project={"name": "proj-a", "roots": list(roots(p))}, lit_id="W0009")
    s1(net)
    capsys.readouterr()
    assert lit("search", run) == 0
    assert mine(run) == []
    out = capsys.readouterr().out
    assert "c1: left out 3 papers: 2 with no index record, 1 known to the collection only from this run" in out
    [line] = [c for c in Store(run).calls() if c["service"] == "collection"]
    assert line["outcome"] == "not-found" and line["count"] == 0
    assert line["left_out"] == {"no_index_record": 2, "only_this_run": 1}


def test_both_indexes_are_fused_by_rank(coll, tmp_path, net):
    a = oa(9101, "Widgets in towns and the many small villages of the far north beyond the hills", doi="10.5555/a")
    b = oa(9102, "Gizmo pricing", doi="10.5555/b")
    c = oa(9103, "Widgets in towns", doi="10.5555/c")
    held(a, lit_id="W0001")
    held(b, lit_id="W0002")
    held(c, lit_id="W0003")
    ided(put_text(coll, b"b's file", [page("Widgets in towns.", "Widgets in towns again.", "Towns and widgets.")],
                  **from_b("b")), b)
    ided(put_text(coll, b"c's file", [page("Widgets were seen in towns once.")], **from_b("c")), c)
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:     # the fixture's premise
        q = fts_query(QUERY)
        assert [db.view.paper_of_record(n).key for n, _ in db.records_ranked(q)] == ["doi:10.5555/c", "doi:10.5555/a"]
        assert [db.view.files[sha].key for sha, *_ in db.pages_ranked(q)] == ["doi:10.5555/b", "doi:10.5555/c"]
    p, run = a_run(tmp_path)
    s1(net)
    assert lit("search", run) == 0
    assert [r["source_id"] for r in mine(run)] == ["doi:10.5555/c", "doi:10.5555/b", "doi:10.5555/a"]
    p2, run2 = a_run(tmp_path / "again", cap=2)
    s1(net)
    assert lit("search", run2) == 0
    assert [r["source_id"] for r in mine(run2)] == ["doi:10.5555/c", "doi:10.5555/b"]


def test_a_record_s_id_stays_when_the_key_changes(coll, tmp_path, net):
    held(pm("77", "Widgets in towns, from the medical index"), lit_id="W0007")
    p, run = a_run(tmp_path)
    s1(net)
    assert lit("search", run) == 0
    [first] = mine(run)
    assert first["source"] == "collection" and first["source_id"] == "pmid:77"
    held(cr("10.5555/w.7", "Widgets in towns, from the medical index", pmid="77"), lit_id="W0008")
    assert lit("search", run) == 0
    [again] = [r for r in records(run) if r["source"] == "collection"]
    assert again["id"] == first["id"] and again["source_id"] == "pmid:77"
    assert again["fields"]["doi"] == "10.5555/w.7"


def test_the_calls_line_and_the_records_call(coll, tmp_path, net, monkeypatch):
    clock(monkeypatch, T)
    held(oa(9001, "Widgets in small towns", doi="10.5555/w.1"), lit_id="W0001")
    held(oa(9002, "Widgets in towns of the south", doi="10.5555/w.2"), lit_id="W0002")
    for n in (3, 4, 5):
        held(oa(9000 + n, f"Gizmo study number {n}", doi=f"10.5555/w.{n}"), lit_id=f"W000{n}")
    p, run = a_run(tmp_path)
    s1(net, oa_work(9301, "Another widget paper", doi="10.5555/z.1"))
    assert lit("search", run) == 0
    [line] = [c for c in Store(run).calls() if c["service"] == "collection"]
    assert line["purpose"] == "c1" and line["outcome"] == "ok" and line["count"] == 2 and line["held"] == 5
    assert line["left_out"] == {"no_index_record": 0, "only_this_run": 0}
    assert re.fullmatch(r"[0-9a-f]{64}", line["request"])
    assert all(r["calls"] == [line["request"]] for r in mine(run)) and len(mine(run)) == 2
    assert all(line["request"] not in r["calls"] for r in mine(run, "s1"))
    status = (run / "status.md").read_text(encoding="utf-8")
    assert "- c1 (collection): done, 2 records, 1 requests; the collection held 5 papers on 2026-12-21" in status


def test_no_collection_or_a_project_not_in_fails_before_any_call(coll, tmp_path, net, capsys):
    held(oa(9001, "Widgets in small towns", doi="10.5555/w.1"))
    p, run = a_run(tmp_path)
    set_collection("")
    s1(net)
    capsys.readouterr()
    assert lit("search", run) == 2
    assert "a collection strand needs lit's collection, and none is set" in capsys.readouterr().err
    assert net.requests == []
    set_collection(coll)
    other = project(tmp_path / "elsewhere", "proj-c", declared=None)
    run_c = run_in(other, n=0, strands=STRANDS.replace("{cap}", "200"))
    capsys.readouterr()
    assert lit("search", run_c) == 2
    err = capsys.readouterr().err
    assert "only in a project declared in" in err and "proj-c" in err
    assert net.requests == []
    out = project(tmp_path / "outside", "proj-d", declared="out")
    run_d = run_in(out, n=0, strands=STRANDS.replace("{cap}", "200"))
    assert lit("search", run_d) == 2
    assert "proj-d is declared out" in capsys.readouterr().err
    assert net.requests == []


def test_an_empty_query_fails_before_any_call(coll, tmp_path, net, capsys):
    p = project(tmp_path / "work")
    run = run_in(p, n=0, strands=STRANDS.replace("{cap}", "200").replace(QUERY, "?!"))
    s1(net)
    capsys.readouterr()
    assert lit("search", run) == 2
    assert "c1: no words to search for" in capsys.readouterr().err
    assert net.requests == []


def test_an_unreachable_folder_stops_the_strand_and_queues_it(coll, tmp_path, net, monkeypatch, capsys):
    clock(monkeypatch, T)
    held(oa(9001, "Widgets in small towns", doi="10.5555/w.1"))
    p, run = a_run(tmp_path)
    s1(net, oa_work(9301, "Another widget paper", doi="10.5555/z.1"))
    away = tmp_path / "away"
    shutil.move(str(coll), str(away))
    capsys.readouterr()
    assert lit("search", run) == 2
    assert mine(run, "s1") != []
    [entry] = Store(run).queue()
    assert entry["work"]["strand"] == "c1" and entry["service"] == "collection"
    assert "can't be reached" in entry["reason"] and str(tmp_path) not in entry["reason"]
    assert "c1: stopped by" in capsys.readouterr().out
    shutil.move(str(away), str(coll))
    clock(monkeypatch, T + timedelta(minutes=11))
    assert lit("resume", run) == 0
    assert Store(run).queue() == []
    assert [r["source_id"] for r in mine(run)] == ["doi:10.5555/w.1"]
    assert "- c1 (collection): done, 1 records, 1 requests; the collection held 1 paper on 2026-12-21" in \
        (run / "status.md").read_text(encoding="utf-8")
