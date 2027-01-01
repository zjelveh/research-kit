"""The run's store (lit spec §4): codes, the lock, calls.jsonl, saved responses, records, papers and the queue."""
import csv
import json
import os
import re
from datetime import datetime, timedelta, timezone

import pytest

import lit_cli
import lit_store
from lit_paths import LitError
from lit_store import Busy, Store


@pytest.fixture
def run(tmp_path):
    r = tmp_path / "run"
    r.mkdir()
    return r


def test_the_codes():
    assert lit_store.OUTCOMES == ("ok", "cached", "rate-limited", "deferred", "paywalled", "blocked", "not-found",
                                  "wrong-paper", "error")
    assert (lit_store.EXIT_OK, lit_store.EXIT_ERROR, lit_store.EXIT_OPENALEX, lit_store.EXIT_DEFERRED,
            lit_store.EXIT_BUSY) == (0, 2, 75, 76, 77)


def test_a_missing_run_folder_says_how_to_make_one(tmp_path):
    with pytest.raises(LitError, match="lit init"):
        with Store.open(tmp_path / "nope", "merge"):
            pass


def test_a_second_command_on_a_locked_run_is_busy(run):
    with Store.open(run, "search"):
        with pytest.raises(Busy, match=re.escape(f"{run} is busy (search, pid {os.getpid()})")):
            with Store.open(run, "merge"):
                pass
    with Store.open(run, "merge"):                          # released
        pass


def test_busy_exits_77_with_its_line(run, capsys, monkeypatch):
    def probe(args):
        with Store.open(run, "merge"):
            return 0
    monkeypatch.setitem(lit_cli.COMMANDS, "probe", probe)
    with Store.open(run, "search"):
        assert lit_cli.main(["probe"]) == 77
    assert capsys.readouterr().err.strip() == f"lit: {run} is busy (search, pid {os.getpid()})"


def test_calls_are_appended_never_rewritten_and_scrubbed(run, monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-123")
    with Store.open(run, "search") as store:
        store.log_call(service="openalex", purpose="s1", outcome="ok", request="abc", http=200, count=3,
                       url="https://api.openalex.org/works?filter=x&api_key=k-secret-123")
    first = (run / "calls.jsonl").read_text()
    with Store.open(run, "search") as store:
        store.log_call(service="crossref", purpose="verify", outcome="not-found", request="def", http=404)
        with pytest.raises(ValueError):
            store.log_call(service="crossref", purpose="verify", outcome="maybe")
    text = (run / "calls.jsonl").read_text()
    assert text.startswith(first) and "k-secret-123" not in text
    lines = [json.loads(x) for x in text.splitlines()]
    assert [x["outcome"] for x in lines] == ["ok", "not-found"]
    assert set(lines[0]) == {"time", "service", "purpose", "request", "url", "http", "outcome", "count"}
    assert lines[0]["url"].endswith("api_key=[removed]") and "count" not in lines[1]


def test_only_2xx_and_404_answers_are_saved(run):
    with Store.open(run, "search") as store:
        store.save_response("abc", 200, '{"results": []}')
        store.save_response("def", 404, "")
        with pytest.raises(ValueError):
            store.save_response("ghi", 429, "slow down")
        assert store.response("abc") == {"http": 200, "body": '{"results": []}'}
        assert store.response("def")["http"] == 404 and store.response("ghi") is None
    assert sorted(p.name for p in (run / "responses").iterdir()) == ["abc", "def"]


def test_a_torn_last_line_is_skipped_once_and_mended_by_the_next_append(run, capsys):
    (run / "calls.jsonl").write_text('{"service": "openalex", "purpose": "s1", "outcome": "ok"}\n{"time": "x", "serv')
    with Store.open(run, "search") as store:
        assert [c["outcome"] for c in store.calls()] == ["ok"]
        store.calls()
        store.log_call(service="crossref", purpose="s2", outcome="ok")
        assert [c["outcome"] for c in store.calls()] == ["ok", "ok"]
    err = capsys.readouterr().err
    assert err.count("an unfinished last line") == 2            # one when read, one when the append drops it
    assert (run / "calls.jsonl").read_text().count("\n") == 2 and "serv\n" not in (run / "calls.jsonl").read_text()
    (run / "calls.jsonl").write_text('{"service": "openalex", "purpose": "s1", "outcome": "ok"}')   # whole JSON: kept
    with Store.open(run, "search") as store:
        store.log_call(service="crossref", purpose="s2", outcome="error")
        assert [c["outcome"] for c in store.calls()] == ["ok", "error"]


def test_views_carry_the_header_and_are_rebuilt_after_an_error(run):
    with pytest.raises(RuntimeError):
        with Store.open(run, "search"):
            raise RuntimeError("boom")
    for view in ("status.md", "recall.md"):
        assert (run / view).read_text().splitlines()[0] == lit_store.HEADER


def rec(source, sid, **fields):
    return {"source": source, "source_id": sid, "fields": fields}


def test_ids_are_assigned_once_and_a_record_seen_again_gains_a_strand(run):
    with Store.open(run, "search") as store:
        ids = store.add_records([rec("openalex", "W1", title="A"), rec("crossref", "10.1/a", title="A")],
                                strand="s1", call="c1")
        assert ids == ["R00001", "R00002"]
        assert store.add_records([rec("openalex", "W1", title="A", abstract="x" * 90)], strand="s2",
                                 call="c2") == ["R00001"]
        assert store.add_records([rec("s2", "p9", title="B")], known="seed") == ["R00003"]
    rows = [json.loads(x) for x in (run / "records.jsonl").read_text().splitlines()]
    assert [r["id"] for r in rows] == ["R00001", "R00002", "R00003"]
    assert rows[0]["strands"] == ["s1", "s2"] and rows[0]["calls"] == ["c1", "c2"]
    assert rows[0]["fields"] == {"title": "A", "abstract": "x" * 90} and rows[2]["known"] == ["seed"]


def test_empty_values_never_overwrite_and_flags_and_verify_replace(run):
    with Store.open(run, "verify") as store:
        store.add_records([{**rec("known", "seed", title="T"), "flags": ["unverified"],
                            "verify": {"verdict": "not found"}}])
        store.add_records([{**rec("known", "seed", title=""), "flags": [], "verify": {"verdict": "verified"}}])
        (row,) = store.records()
    assert row["fields"]["title"] == "T" and row["flags"] == [] and row["verify"] == {"verdict": "verified"}


def test_ids_stay_stable_across_reruns(run):
    with Store.open(run, "search") as store:
        store.add_records([rec("openalex", f"W{i}") for i in range(3)], strand="s1")
    with Store.open(run, "search") as store:
        assert store.add_records([rec("openalex", "W9"), rec("openalex", "W1")], strand="s1") == ["R00004", "R00002"]


def blank(wid, **over):
    return {c: "" for c in lit_store.WORK_COLUMNS} | {"id": wid} | over


def test_works_round_trip_with_every_column(run):
    with Store.open(run, "merge") as store:
        row = blank("W0001", records="R00001 R00002", title='A, with "quotes"\nand a line')
        store.write_works({"W0001": row})
        assert store.works() == {"W0001": row} and store.next_work_number() == 2


def test_retired_ids_are_never_reused_and_resolve(run):
    with Store.open(run, "merge") as store:
        store.write_works({"W0001": blank("W0001"), "W0003": blank("W0003")})
        store.retire("W0003", "W0001", "same DOI 10.1/a")
        store.write_works({"W0001": blank("W0001")})
        assert store.next_work_number() == 4                          # W0003 is retired, not free
        assert store.resolve("W0003") == "W0001" and store.resolve("W0001") == "W0001"
    (row,) = list(csv.DictReader((run / "retired.csv").open()))
    assert (row["id"], row["merged_into"], row["why"]) == ("W0003", "W0001", "same DOI 10.1/a")


def test_a_retired_papers_pdf_moves_to_the_kept_one(run):
    pdfs = run / "pdfs"
    pdfs.mkdir()
    for name, text in (("W0001.pdf", "one"), ("W0002.pdf", "two"), ("W0003.pdf", "three")):
        (pdfs / name).write_text(text)
    with Store.open(run, "merge") as store:
        store.retire("W0002", "W0004", "x")                           # the kept paper has none: it takes the file
        store.retire("W0003", "W0001", "x")                           # it has one: the other becomes .prev.pdf
    assert (pdfs / "W0004.pdf").read_text() == "two"
    assert (pdfs / "W0001.pdf").read_text() == "one" and (pdfs / "W0001.prev.pdf").read_text() == "three"


def test_selected_resolves_retired_ids_keeps_the_higher_priority_and_warns(run, capsys):
    (run / "selected.txt").write_text("W0001 3\nW0002 1  # from the review\n")
    with Store.open(run, "merge") as store:
        store.retire("W0002", "W0001", "x")
        assert store.selected() == {"W0001": 1}
    assert "selected.txt: W0002 merged into W0001; using W0001" in capsys.readouterr().err


def test_distinct_pairs(run):
    with Store.open(run, "link") as store:
        store.add_distinct("W0002", "W0001")
        store.add_distinct("W0001", "W0002")                         # once
        assert store.distinct() == {frozenset({"W0001", "W0002"})}
    assert (run / "distinct.csv").read_text().splitlines()[1].startswith("W0001,W0002,")


class Deferral(Exception):
    """Stands in for lit_http.Deferred."""

    def __init__(self, service, reason="x", until=None, budget=False, work=None, untried=False, error=False):
        self.service, self.reason, self.until, self.budget = service, reason, until, budget
        self.untried, self.error = untried, error
        self.work = work or {"command": "search", "strand": "s1", "state": {"page": 2}, "found": 200}


NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr(lit_store, "_now", lambda: NOW)


def test_a_deferral_is_queued_once_per_work_and_sets_the_exit_code(run, now):
    with Store.open(run, "search") as store:
        assert store.exit_code() == 0
        store.defer(Deferral("s2", work={"command": "search", "strand": "s2", "state": None}))
        assert store.exit_code() == 76
        store.defer(Deferral("openalex", "daily limit", NOW + timedelta(hours=9), True))
        store.defer(Deferral("openalex", "daily limit", NOW + timedelta(hours=9), True,
                             {"command": "search", "strand": "s1", "state": {"page": 3}, "found": 400}))
        assert store.exit_code() == 75                                # OpenAlex wins over 76
        q = store.queue()
        assert [e["id"] for e in q] == ["Q0001", "Q0002"] and q[1]["work"]["state"] == {"page": 3}
        assert q[0]["due"] == "2026-12-09T15:10:00+00:00"            # no sentinel: 10 minutes
        assert q[1]["due"] == "2026-12-10T00:00:00+00:00" and q[1]["budget"]
        assert store.deferral_lines() == ["DEFERRED: openalex until 2026-12-10 00:00 UTC",
                                          "DEFERRED: s2 until 2026-12-09 15:10 UTC"]


def test_due_entries_and_blocked_services(run, now):
    with Store.open(run, "search") as store:
        store.defer(Deferral("s2"))
        store.defer(Deferral("openalex", until=NOW + timedelta(hours=1), budget=True,
                             work={"command": "verify", "key": "k"}))
        assert store.due(NOW) == []
        later = NOW + timedelta(hours=2)
        assert [e["service"] for e in store.due(later)] == ["s2", "openalex"]
        assert [e["service"] for e in store.due(later, blocked={"openalex"})] == ["s2"]


def test_done_and_three_failures_other_than_the_budget(run, now):
    with Store.open(run, "resume") as store:
        store.defer(Deferral("s2"))
        cr_work = {"command": "ingest", "file": "agents/w1-1.jsonl"}
        store.defer(Deferral("crossref", work=cr_work))
        store.finish(store.queue()[0])
        for _ in range(5):                                            # the budget never counts
            store.requeue(store.queue()[0], Deferral("crossref", budget=True, work=cr_work))
        assert store.queue()[0]["attempts"] == 0
        for n in (1, 2):
            store.requeue(store.queue()[0], Deferral("crossref", work=cr_work))
            assert store.queue()[0]["attempts"] == n
        store.requeue_failure(store.queue()[0], "something broke")
        assert store.queue() == []
    done = [json.loads(x) for x in (run / "queue_done.jsonl").read_text().splitlines()]
    failed = [json.loads(x) for x in (run / "queue_failed.jsonl").read_text().splitlines()]
    assert [e["id"] for e in done] == ["Q0001"] and [e["id"] for e in failed] == ["Q0002"]
    assert failed[0]["attempts"] == 3 and failed[0]["reason"] == "something broke"
    with Store.open(run, "search") as store:
        store.defer(Deferral("s2"))
        assert store.queue()[0]["id"] == "Q0003"                     # never reused


def test_an_untried_deferral_is_not_a_failure_and_a_stop_exits_2(run, now):
    with Store.open(run, "resume") as store:
        store.defer(Deferral("s2"))
        for _ in range(4):
            store.requeue(store.queue()[0], Deferral("s2", untried=True))
        assert store.queue()[0]["attempts"] == 0 and store.exit_code() == 76
    with Store.open(run, "search") as store:
        store.defer(Deferral("crossref", "error (HTTP 400)", error=True, work={"command": "search", "strand": "s2"}))
        assert store.exit_code() == 2 and store.deferral_lines() == []


def test_work_that_succeeds_outside_resume_settles_its_entry(run, now):
    with Store.open(run, "search") as store:
        store.defer(Deferral("openalex", until=NOW, budget=True))
        store.defer(Deferral("s2", work={"command": "search", "strand": "s2", "state": None}))
        store.settle({"command": "search", "strand": "s1", "state": None, "found": 0})
        assert [e["work"]["strand"] for e in store.queue()] == ["s2"]
    assert json.loads((run / "queue_done.jsonl").read_text())["work"]["strand"] == "s1"


def test_a_crash_while_finishing_loses_no_entry(run, now):
    with Store.open(run, "resume") as store:
        store.defer(Deferral("s2"))
        entry = store.queue()[0]

        def crash(entries):
            raise OSError("disk full")
        store._write_queue = crash                                       # this store only
        with pytest.raises(OSError):
            store.finish(entry)
        del store._write_queue
        assert [e["id"] for e in store.queue()] == [entry["id"]]         # still queued: it runs again
    assert json.loads((run / "queue_done.jsonl").read_text())["id"] == entry["id"]


@pytest.mark.parametrize("exc", [RuntimeError, KeyboardInterrupt])
def test_the_lock_is_released_after_an_exception(run, exc):
    with pytest.raises(exc):
        with Store.open(run, "search"):
            raise exc()
    with Store.open(run, "merge"):                          # not busy
        pass


SEPARATORS = "Town\u2028Studies\u2029Annual\u0085Review"     # characters str.splitlines() splits on, JSON doesn't


def test_a_record_holding_line_separators_is_written_and_read_back(tmp_path, net):
    from lit_fake import cr_item, make_run, ok
    run = make_run(tmp_path, '[[strand]]\nid = "c1"\nsource = "crossref"\nquery = "widgets"\n')
    net.add("api.crossref.org", "/works", ok({"message": {"total-results": 1, "items": [
        cr_item("10.1234/sep.1", "Widgets and their separators in towns", **{"container-title": [SEPARATORS]})]}}))
    assert lit_cli.main(["search", str(run)]) == 0
    assert lit_cli.main(["merge", str(run)]) == 0
    with Store.open(run, "status") as store:
        (r,) = store.records()
        assert r["fields"]["venue"] == SEPARATORS and store.works()["W0001"]["venue"] == SEPARATORS


def test_a_retired_papers_scan_image_moves_and_prev_goes_with_the_pdf(run):
    pdfs = run / "pdfs"
    pdfs.mkdir()
    for name in ("W0001.pdf", "W0002.pdf", "W0002.txt", "W0003.pdf", "W0003-p1.png"):
        (pdfs / name).write_text(name)
    with Store.open(run, "merge") as store:
        store.retire("W0002", "W0001", "x")                     # W0001 has a file: W0002's go to .prev
        store.retire("W0003", "W0004", "x")                     # W0004 has none: W0003's take its name
    assert (pdfs / "W0001.prev.pdf").read_text() == "W0002.pdf" and (pdfs / "W0001.prev.txt").exists()
    assert not (pdfs / "W0001.txt").exists()
    assert (pdfs / "W0004.pdf").read_text() == "W0003.pdf" and (pdfs / "W0004-p1.png").exists()


def test_a_merge_never_overwrites_a_file_and_takes_the_retired_papers_earlier_copies(run):
    pdfs = run / "pdfs"
    pdfs.mkdir()
    for name in ("W0001.pdf", "W0001.txt", "W0001.prev.pdf", "W0002.pdf", "W0002.txt", "W0002.prev.pdf",
                 "W0002.prev-p1.png", "W0003.pdf", "W0003-p1.png", "W0004.prev.pdf"):
        (pdfs / name).write_text(name)
    with Store.open(run, "merge") as store:
        store.retire("W0002", "W0001", "x")                     # W0001.prev.pdf is taken: a free name
        store.retire("W0003", "W0001", "x")
        store.retire("W0004", "W0005", "x")                     # W0005 has nothing: W0004's earlier copy is its own
    assert {p.name: p.read_text() for p in pdfs.iterdir()} == {
        "W0001.pdf": "W0001.pdf", "W0001.txt": "W0001.txt", "W0001.prev.pdf": "W0001.prev.pdf",
        "W0001.prev-W0002.pdf": "W0002.pdf", "W0001.prev-W0002.txt": "W0002.txt",
        "W0001.prev-W0002-2.pdf": "W0002.prev.pdf", "W0001.prev-W0002-2-p1.png": "W0002.prev-p1.png",
        "W0001.prev-W0003.pdf": "W0003.pdf", "W0001.prev-W0003-p1.png": "W0003-p1.png",
        "W0005.prev.pdf": "W0004.prev.pdf"}


def test_retrieval_values(run):
    assert [lit_store.has_file(v) for v in ("ok (script)", "check", "scan", "missing: paywalled", "")] == \
        [True, True, True, False, False]
    assert lit_store.carried(["missing: paywalled", "ok (library)"]) == "ok (library)"
    assert lit_store.carried(["check", "ok (script)"]) == "check"          # the kept paper's file stays
    assert lit_store.carried(["", "missing: not-found"]) == "missing: not-found"
    with Store.open(run, "merge") as store:
        store.write_works({"W0001": {**{c: "" for c in lit_store.WORK_COLUMNS}, "id": "W0001"}})
        store.set_retrieval("W0001", "scan")
        assert store.works()["W0001"]["retrieval"] == "scan"
        with pytest.raises(LitError, match="W0009"):
            store.set_retrieval("W0009", "scan")


def test_batches_get_ids_that_go_up_across_reopen_and_close_once(run):
    with Store.open(run, "screen") as store:
        assert store.batches() == {} and store.next_batch() == "B0001"
        assert store.add_batch(stage="abstract", purpose="screen", lens="include", criteria="abc",
                               papers=["W0001", "W0002"], file="screen/abstract/B0001-include.md") == "B0001"
        assert store.add_batch(stage="abstract", purpose="screen", lens="codes", criteria="abc", papers=["W0001"],
                               file="screen/abstract/B0002-codes.md") == "B0002"
        assert store.close_batch("B0001", "done") is True
    with Store.open(run, "screen") as store:
        assert store.add_batch(stage="abstract", purpose="stale", lens="codes", criteria="abd", papers=["W0002"],
                               file="x") == "B0003"
        one, two, _ = store.batches().values()
        assert one["closed"] and one["why"] == "done" and two["closed"] is None
        assert one["papers"] == ["W0001", "W0002"] and one["lens"] == "include" and one["time"]
        assert store.close_batch("B0001", "closed") is False                             # the first close stands
        assert store.batches()["B0001"] == one
        with pytest.raises(LitError, match="B0009: no such batch"):
            store.close_batch("B0009", "done")
    lines = lit_store.read_jsonl(run / "batches.jsonl")
    assert [(x["id"], x["event"]) for x in lines] == [("B0001", "open"), ("B0002", "open"), ("B0001", "close"),
                                                      ("B0003", "open")]


def test_decisions_are_appended_with_ids_that_go_up_across_reopen(run, capsys):
    one = {"paper": "W0001", "stage": "abstract", "batch": "B0001", "by": "include", "criteria": "abc",
           "decision": "exclude", "code": "no-towns", "note": "rural"}
    with Store.open(run, "screen") as store:
        assert store.decisions() == []
        assert [store.add_decision(**one), store.add_decision(**{**one, "by": "codes"})] == ["D00001", "D00002"]
    before = (run / "decisions.jsonl").read_text()
    (run / "decisions.jsonl").write_text(before + '{"id": "D00003", "pap')                  # a crash mid-write
    with Store.open(run, "screen") as store:
        assert store.add_decision(paper="W0001", stage="abstract", by="person", criteria="abc",
                                  decision="include") == "D00003"
        rows = store.decisions()
    assert (run / "decisions.jsonl").read_text().startswith(before)
    assert [d["id"] for d in rows] == ["D00001", "D00002", "D00003"]
    assert {k: v for k, v in rows[0].items() if k not in ("id", "time")} == one
    assert (rows[2]["batch"], rows[2]["code"], rows[2]["note"]) == (None, "", "")
    assert "an unfinished last line" in capsys.readouterr().err


def test_the_screening_settings_are_written_whole(run):
    with Store.open(run, "screen") as store:
        assert store.screening() == {}
        store.set_screening({"seed": "ab" * 16, "pilot": ["W0003"]})
        assert store.screening() == {"seed": "ab" * 16, "pilot": ["W0003"]}
    (run / "screening.json").write_text("{")
    with Store.open(run, "screen") as store:
        with pytest.raises(LitError, match="screening.json: not JSON"):
            store.screening()


def test_a_merge_s_time_tells_what_was_decided_before_it(run):
    """Decisions made before and after a merge are told apart by time (screening spec §6), so both have ms."""
    with Store.open(run, "screen") as store:
        store.retire("W0002", "W0001", "lit link")
        store.add_decision(paper="W0001", stage="abstract", by="person", criteria="abc", decision="include")
        merged, decided = store.retired()["W0002"]["time"], store.decisions()[0]["time"]
    assert all(re.search(r"\.\d{3}\+00:00$", t) for t in (merged, decided)) and merged <= decided


# -- times that only go up ---------------------------------------------------------------------------------------------

def decided(store, wid, *, by="person") -> str:
    store.log_call(service="inbox", purpose="inbox", outcome="ok", paper=wid, by=by)
    return store.calls()[-1]["time"]


def test_the_times_of_a_paper_s_decisions_and_merges_only_go_up(run, monkeypatch):
    """This computer's clock goes back, or the last line came from one whose clock is ahead."""
    clock = [datetime(2026, 12, 31, 12, tzinfo=timezone.utc)]
    monkeypatch.setattr(lit_store, "_now", lambda: clock[0])
    with Store.open(run, "inbox") as store:
        assert decided(store, "W0002") == "2026-12-31T12:00:00.000+00:00"
        clock[0] -= timedelta(hours=1)
        assert decided(store, "W0002", by="script") == "2026-12-31T12:00:00.001+00:00"
        assert decided(store, "W0003") == "2026-12-31T11:00:00.000+00:00"                      # about another paper
        store.retire("W0002", "W0001", "lit link")
        assert store.retired()["W0002"]["time"] == "2026-12-31T12:00:00.002+00:00"
        assert decided(store, "W0001") == "2026-12-31T12:00:00.003+00:00"
        store.retire("W0003", "W0001", "lit link")
        assert store.retired()["W0003"]["time"] == "2026-12-31T12:00:00.004+00:00"
        clock[0] += timedelta(hours=2)
        assert decided(store, "W0003") == "2026-12-31T13:00:00.000+00:00"
        clock[0] -= timedelta(hours=2)
        store.log_call(service="unpaywall", purpose="fetch", outcome="ok", paper="W0001")        # no decision
        assert store.calls()[-1]["time"] == "2026-12-31T11:00:00+00:00"


def test_many_merges_read_the_log_once(run, monkeypatch):
    """The time of the last merge is kept from one to the next, also for the paper that was merged into."""
    import lit_store
    now = lit_store._now()
    with Store.open(run, "test") as store:
        for n in range(1, 8):
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=f"W000{n}", by="script")
        reads = []
        monkeypatch.setattr(lit_store, "read_jsonl", lambda p, real=lit_store.read_jsonl: reads.append(p) or real(p))
        monkeypatch.setattr(lit_store, "_now", lambda: now)
        for n in range(2, 8):
            store.retire(f"W000{n}", f"W000{n - 1}" if n % 2 else "W0001", "test")
        assert len([p for p in reads if p.name == "calls.jsonl"]) <= 1
        times = [row["time"] for row in store.retired().values()]
        assert store.later("W0007") > max(times)
        store._kept.clear()
        assert store.later("W0007") > max(times)


def test_records_whose_times_go_back_are_read(run):
    """A run from before the times only went up: a line in seconds, one without a zone, and a merge before both."""
    lines = [{"time": "2026-12-31T12:00:00+00:00", "service": "inbox", "purpose": "inbox", "outcome": "ok",
              "paper": "W0002", "by": "person"},
             {"time": "2026-12-31T10:00:00", "service": "inbox", "purpose": "inbox", "outcome": "ok",
              "paper": "W0001", "by": "person"}]
    (run / "calls.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (run / "retired.csv").write_text("id,merged_into,time,why\nW0002,W0001,2026-12-31T09:00:00+00:00,lit link\n")
    store = Store(run)
    assert store.later("W0001") > "2026-12-31T12:00:00" and store.later("W0009")
    assert [c["time"] for c in store.calls()] == [x["time"] for x in lines]


def test_a_screening_s_decision_after_a_merge_comes_after_it(run, monkeypatch):
    """The merge has the time of a line from a computer whose clock is ahead: what is decided now was still decided
    after it (Screening._pool)."""
    now = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(lit_store, "_now", lambda: now + timedelta(hours=1))
    decided(Store(run), "W0002")
    monkeypatch.setattr(lit_store, "_now", lambda: now)
    with Store.open(run, "screen") as store:
        store.retire("W0002", "W0001", "lit link")
        store.add_batch(stage="abstract", purpose="screen", papers=["W0001", "W0003"])
        store.add_batch(stage="abstract", purpose="screen", papers=["W0003"])
        store.add_decision(paper="W0001", stage="abstract", by="person", criteria="abc", decision="include")
        merged, batches = store.retired()["W0002"]["time"], store.batches()
        assert batches["B0001"]["time"] > merged and store.decisions()[0]["time"] > merged
        assert batches["B0002"]["time"] == lit_store.iso_ms(now)
