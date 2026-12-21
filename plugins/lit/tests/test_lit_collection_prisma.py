"""PRISMA's "own collection" (collection spec §4.4): a collection strand's records count under other methods, as own
collection; a paper a database strand also found counts under databases, and its collection record as a duplicate;
the box and the methods line say when the collection was searched and how many papers it held; a run without the
strand is as before. Records and the strand's calls.jsonl line are written straight to the store (screen_kit)."""
import json

import lit_criteria
import lit_merge
from lit_fake import make_run
from lit_store import Store
from screen_kit import CRITERIA, adds_up, data, judge, record

STRANDS = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets"

[[strand]]
id = "c1"
source = "collection"
query = "widgets in towns"
cap = 200
'''
TIME = "2026-12-21T09:00:00+00:00"


def own(n) -> dict:
    """A collection strand's record of an invented paper: its index record's fields, under its key."""
    return {"source": "collection", "source_id": f"doi:10.5555/w.{n}", "fields": record(n)["fields"]}


def screened(tmp_path, strands=STRANDS, collection=True):
    run = make_run(tmp_path, strands)
    (run / "criteria.md").write_text(CRITERIA, encoding="utf-8")
    with Store.open(run, "search") as store:
        store.add_records([record(1)], strand="s1")
        if collection:
            store.add_records([own(1), own(2)], strand="c1", call="c1-call")
            store.log_call(service="collection", purpose="c1", outcome="ok", request="c1-call", count=2, held=5,
                           left_out={"no_index_record": 0, "only_this_run": 0})
            lines = [json.loads(x) for x in (run / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
            lines[-1]["time"] = TIME
            (run / "calls.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        else:
            store.add_records([record(2)], known="seed")
        lit_merge.merge(store)
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        judge(store, "W0001", "include", "include")
    return run


def test_own_collection_counts_under_other_methods(tmp_path):
    run = screened(tmp_path)
    c = adds_up(run)
    assert c["identified"]["other"]["by_source"]["collection"] == 2
    assert c["identified"]["databases"] == {"by_source": {"openalex": 1}, "total": 1}
    assert c["papers"] == {"databases": 1, "other": 1, "total": 2}
    assert c["duplicates"]["other"] == 1 and c["duplicates"]["databases"] == 0


def test_the_box_and_the_methods_line(tmp_path):
    run = screened(tmp_path)
    md = (run / "prisma.md").read_text(encoding="utf-8")
    [row] = [x for x in md.splitlines() if x.startswith("| Identified by other methods |")]
    assert row == "| Identified by other methods | 2 | own collection 2 |"
    assert ("- Own collection: strand c1 searched the user's own collection, the papers found or read for earlier "
            "work, on 2026-12-21, when it held 5 papers.") in md.split("## How the counts work")[1].split("\n## ")[0]
    assert data(run)["collection"] == [{"strand": "c1", "date": "2026-12-21", "held": 5, "records": 2}]
    assert "own collection 2" in (run / "prisma.tex").read_text(encoding="utf-8")


def test_a_run_without_the_strand_is_as_before(tmp_path):
    run = screened(tmp_path, STRANDS.split("\n\n[[strand]]\nid = \"c1\"")[0] + "\n", collection=False)
    c = adds_up(run)
    assert "collection" not in c
    assert "Own collection" not in (run / "prisma.md").read_text(encoding="utf-8")
    assert c["identified"]["other"]["by_source"] == {"web": 0, "known": 1, "lookup": 0, "citation": 0,
                                                     "collection": 0}
