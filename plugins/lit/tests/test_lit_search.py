"""lit search and lit resume (lit spec §5.1, §4): strands page by page to their cap, deferrals queued with their exit
codes, views rebuilt, and the queue run after the reset without repeating a saved answer."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import lit_cli
import lit_limits
import lit_paths
import lit_search
import lit_store
from lit_fake import make_run, oa_work, ok, s2_paper, status
from lit_http import Client, Deferred
from lit_store import Store

STRANDS = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets"
cap = 450

[[strand]]
id = "s2"
source = "s2"
query = "widgets"

[[strand]]
id = "w1"
source = "web"
query = "reports on widgets"
allowance = 4
'''
DAILY = status(429, "Insufficient budget", {"x-ratelimit-reset": "60"})


def oa_page(req):
    p = int(req["params"]["page"])
    return ok({"meta": {"count": 600},
               "results": [oa_work(p * 1000 + i, f"Invented widget study {p}-{i}") for i in range(200)]})


def s2_ok(net):
    net.add("api.semanticscholar.org", "/graph/v1/paper/search",
            ok({"total": 2, "data": [s2_paper("p1", "An S2 widget paper"), s2_paper("p2", "Another one")]}))


def test_index_strands_page_by_page_to_their_cap(tmp_path, net, capsys):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", oa_page)
    s2_ok(net)
    assert lit_cli.main(["search", str(run)]) == 0
    with Store.open(run, "status") as store:
        recs = store.records()
        assert sum("s1" in r["strands"] for r in recs) == 450 and sum("s2" in r["strands"] for r in recs) == 2
        assert len(store.works()) == 452
    assert [r["params"]["page"] for r in net.requests if r["host"] == "api.openalex.org"] == ["1", "2", "3"]
    assert "s1: 450 records (openalex)" in capsys.readouterr().out


def test_each_page_is_written_before_the_next_call(tmp_path, net):
    run = make_run(tmp_path, STRANDS)
    seen = []

    def page(req):
        path = run / "records.jsonl"
        seen.append(len(path.read_text().splitlines()) if path.exists() else 0)
        return oa_page(req)
    net.add("api.openalex.org", "/works", page)
    lit_cli.main(["search", str(run), "s1"])
    assert seen == [0, 200, 400]


def test_a_web_strand_or_an_unknown_one_is_refused(tmp_path, capsys):
    run = make_run(tmp_path, STRANDS)
    assert lit_cli.main(["search", str(run), "w1"]) == 2
    assert "w1 is a web strand" in capsys.readouterr().err
    assert lit_cli.main(["search", str(run), "nope"]) == 2


def test_a_daily_limit_queues_prints_deferred_and_exits_75(tmp_path, net, capsys):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", [oa_page, DAILY])
    s2_ok(net)
    assert lit_cli.main(["search", str(run)]) == 75
    assert "DEFERRED: openalex until" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        (entry,) = store.queue()
        assert entry["work"] == {"command": "search", "strand": "s1", "state": {"page": 2}, "found": 200}
        assert entry["budget"] and sum("s1" in r["strands"] for r in store.records()) == 200
    assert (run / "status.md").read_text().startswith(lit_store.HEADER)        # rebuilt after the deferral
    before = net.count("api.openalex.org")
    assert lit_cli.main(["search", str(run), "s1"]) == 75                      # later calls: queued, not asked
    assert net.count("api.openalex.org") == before


def test_resume_after_the_reset_never_repeats_a_saved_answer(tmp_path, net, monkeypatch):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", [oa_page, DAILY, oa_page])
    lit_cli.main(["search", str(run), "s1"])
    assert lit_cli.main(["resume", str(run)]) == 0                             # nothing due: the sentinel holds
    later = datetime.now(timezone.utc) + timedelta(seconds=120)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    asked = len(net.requests)
    assert lit_cli.main(["resume", str(run)]) == 0
    assert [r["params"]["page"] for r in net.requests[asked:]] == ["2", "3"]
    with Store.open(run, "status") as store:
        assert store.queue() == [] and sum("s1" in r["strands"] for r in store.records()) == 450
    assert len((run / "queue_done.jsonl").read_text().splitlines()) == 1
    asked = len(net.requests)
    assert lit_cli.main(["search", str(run), "s1"]) == 0 and len(net.requests) == asked   # all saved answers


def test_a_rerun_after_the_reset_settles_the_queued_entry(tmp_path, net, monkeypatch):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", [oa_page, DAILY, oa_page])
    lit_cli.main(["search", str(run), "s1"])
    later = datetime.now(timezone.utc) + timedelta(seconds=120)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    assert lit_cli.main(["search", str(run), "s1"]) == 0
    with Store.open(run, "status") as store:
        assert store.queue() == []
    assert json.loads((run / "queue_done.jsonl").read_text())["work"]["strand"] == "s1"


def test_a_failed_page_stops_the_strand_queues_it_and_exits_2(tmp_path, net, capsys):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", [oa_page, status(400)])
    s2_ok(net)
    assert lit_cli.main(["search", str(run)]) == 2
    assert "s1: stopped by error (HTTP 400) after 200 records; queued for lit resume" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        (entry,) = store.queue()
    assert (entry["work"]["state"], entry["reason"], entry["budget"]) == ({"page": 2}, "error (HTTP 400)", False)


CURSOR = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets"
'''


def test_a_cursor_restart_counts_page_one_once(tmp_path, net, capsys):
    run = make_run(tmp_path, CURSOR)

    def answer(req):
        cursor = req["params"].get("cursor")
        start = {"c2": 200, "c3": 400}.get(cursor, 0)
        n = 0 if cursor == "c4" else 200
        return ok({"meta": {"count": 25000, "next_cursor": {"*": "c2", "c2": "c3", "c3": "c4"}.get(cursor)},
                   "results": [oa_work(start + i, f"Invented widget study {start + i}") for i in range(n)]})
    net.add("api.openalex.org", "/works", answer)
    assert lit_cli.main(["search", str(run)]) == 0
    assert "s1: 600 records (openalex)" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        assert len(store.records()) == 600


def test_a_queued_crossref_cursor_starts_over(tmp_path, net):
    net.add("api.crossref.org", "/works", status(503))
    with Store.open(make_run(tmp_path), "search") as store:
        strand = {"id": "s9", "source": "crossref", "query": "widgets", "filters": {}, "cap": None}
        with pytest.raises(Deferred) as e:
            lit_search.run_strand(store, Client(store, lit_paths.settings()), strand, {"cursor": "abc"}, 12000)
    assert e.value.work == {"command": "search", "strand": "s9", "state": {"cursor": "*"}, "found": 0}


def test_a_lasting_s2_429_queues_and_exits_76(tmp_path, net, capsys):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", oa_page)
    net.add("api.semanticscholar.org", "/graph", status(429))
    assert lit_cli.main(["search", str(run)]) == 76
    assert "DEFERRED: s2 until" in capsys.readouterr().out


TWO_S2 = '''[[strand]]
id = "s2"
source = "s2"
query = "widgets"

[[strand]]
id = "s3"
source = "s2"
query = "gizmos"
'''


def test_three_failures_move_a_queued_call_to_failed_and_untried_ones_wait(tmp_path, net, monkeypatch):
    run = make_run(tmp_path, TWO_S2)
    net.add("api.semanticscholar.org", "/graph", status(503))
    lit_cli.main(["search", str(run)])                          # s2 fails; s3 is deferred without being tried
    t = datetime.now(timezone.utc)
    for i in range(1, 4):
        monkeypatch.setattr(lit_store, "_now", lambda i=i: t + timedelta(minutes=11 * i))
        lit_cli.main(["resume", str(run)])
    (waiting,) = [json.loads(x) for x in (run / "queue.jsonl").read_text().splitlines()]
    assert (waiting["work"]["strand"], waiting["attempts"]) == ("s3", 0)    # never tried: never a failure
    (failed,) = [json.loads(x) for x in (run / "queue_failed.jsonl").read_text().splitlines()]
    assert failed["attempts"] == 3 and failed["work"]["strand"] == "s2"


def test_a_burst_429_leaves_the_budget_alone_so_resume_runs_the_list_call(tmp_path, net, monkeypatch):
    run = make_run(tmp_path, CURSOR)
    burst = status(429, "Rate limit exceeded. Please retry in 200 seconds.",
                   {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "36000"})
    net.add("api.openalex.org", "/works", [burst, burst, ok({"meta": {"count": 1},
                                                             "results": [oa_work(1, "Invented widget study")]})])
    assert lit_cli.main(["search", str(run)]) == 75                    # past the 5-minute cap: queued
    assert lit_limits.sentinel(None) is None
    later = datetime.now(timezone.utc) + timedelta(minutes=11)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    asked = net.count()
    assert lit_cli.main(["resume", str(run)]) == 0
    assert net.count() == asked + 1
    with Store.open(run, "status") as store:
        assert store.queue() == [] and len(store.records()) == 1


def test_a_queued_strand_gone_from_the_plan_fails_resume_with_exit_2(tmp_path, net, monkeypatch, capsys):
    run = make_run(tmp_path, STRANDS)
    net.add("api.openalex.org", "/works", [oa_page, DAILY])
    s2_ok(net)
    assert lit_cli.main(["search", str(run)]) == 75
    (run / "plan.md").write_text((run / "plan.md").read_text().replace('id = "s1"', 'id = "s9"'))
    later = datetime.now(timezone.utc) + timedelta(seconds=120)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    assert lit_cli.main(["resume", str(run)]) == 2
    assert "queued strand s1 is no longer in plan.md" in capsys.readouterr().err


def test_a_stopped_strand_counts_as_a_failure_so_reruns_end_in_queue_failed(tmp_path, net):
    run = make_run(tmp_path, CURSOR)
    net.add("api.openalex.org", "/works", status(400))
    for n in (1, 2):
        assert lit_cli.main(["search", str(run)]) == 2
        with Store.open(run, "status") as store:
            assert store.queue()[0]["attempts"] == n
    assert lit_cli.main(["search", str(run)]) == 2
    with Store.open(run, "status") as store:
        assert store.queue() == [] and store.queue_failed()[0]["attempts"] == 3
    lines = (run / "status.md").read_text().splitlines()
    assert any(x.startswith("- s1 (openalex): failed after 3 tries (error (HTTP 400))") for x in lines)


def test_run_strand_takes_a_page_s_own_call(tmp_path, monkeypatch):
    run = make_run(tmp_path, STRANDS)

    class Own:
        @staticmethod
        def fetch_page(client, strand, state):
            return [{"source": "openalex", "source_id": "W1", "fields": {"title": "A widget paper"}}], None, 1, \
                "own-call"

    class Last:
        last_request = "another-call"

    monkeypatch.setitem(lit_search.SOURCES, "own", Own)
    store = Store(run)
    assert lit_search.run_strand(store, Last(), {"id": "s1", "source": "own", "cap": None}) == 1
    assert [r["calls"] for r in store.records()] == [["own-call"]]
