"""The user's checks (screening spec §7): review.csv and apply, decide, the pilot compared with the screeners, the
random sample of the exclusions and its error rate."""
import csv
import json
import math
from collections import Counter

import pytest

import lit_criteria
import lit_merge
import lit_screen
from lit_store import Store
from screen_kit import (FULL, add, answer, batches, change, decisions, fill, full, judge, lit, make, read, record, settings,
                        sheet, state)

OUT = "exclude:no-towns"


@pytest.fixture
def run(tmp_path):
    """Six papers, no pilot, and no sample: each test sets what it needs."""
    r = make(tmp_path)
    change(r, "pilot = 0", "pilot = 0\nsample = 0")
    sync(r)
    return r


def sync(run) -> str:
    with Store.open(run, "screen") as store:
        return lit_criteria.sync(store)["version"]


def put(run, wid, *args, **kw):
    with Store.open(run, "screen") as store:
        judge(store, wid, *args, **kw)


def loaded(run, what):
    with Store.open(run, "status") as store:
        return what(lit_screen.load(store))


def mine(run) -> list[tuple]:
    return [(d["paper"], d["decision"], d["code"], d["note"]) for d in decisions(run) if d["by"] == "person"]


# -- review.csv ------------------------------------------------------------------------------------------------------

def seed_for(first, papers, purpose="sample:abstract") -> str:
    """A seed that puts this paper first in a random order."""
    seeds = (f"{n:032x}" for n in range(999))
    return next(s for s in seeds if min(papers, key=lambda w: lit_screen.order(s, purpose, w)) == first)


def crowd(tmp_path, drawn="W0010"):
    """A paper for each `why`, the pilot's and the sample's among them; `drawn` is the sample."""
    notice = {"updated_by": [{"kind": "retraction", "doi": "10.5555/notice.1"}]}
    fix = {"updated_by": [{"kind": "correction", "doi": "10.5555/notice.2"}]}
    run = make(tmp_path, n=12, special={7: notice, 8: fix})
    change(run, "pilot = 0", "pilot = 1\nsample = 1")
    sync(run)
    with Store.open(run, "verify") as store:
        store.add_records([record(5)], known="poe")
        lit_merge.merge(store)
        store.set_screening({"seed": seed_for(drawn, ("W0005", "W0009", "W0010")), "pilot": ["W0006"]})
        for wid, answers in (("W0005", (OUT, OUT)), ("W0006", (OUT, OUT)), ("W0001", ("include", "include")),
                             ("W0002", (OUT, OUT)), ("W0003", ("include", OUT)), ("W0007", ("include", "unsure")),
                             ("W0008", ("include", "include")), ("W0009", (OUT, OUT)), ("W0010", (OUT, OUT)),
                             ("W0011", ("review", "review"))):
            judge(store, wid, *answers, second="include" if wid == "W0009" else None)
    assert lit("link", run, "W0001", "W0002") == 0                            # decided differently, so merged
    return run


@pytest.mark.parametrize("drawn", ["W0010", "W0005", "W0009"])
def test_everything_that_waits_for_the_user_once_and_in_order(tmp_path, capsys, drawn):
    """A paper of the sample is judged blind, also when it's a known paper or the second pass would bring it back."""
    run = crowd(tmp_path, drawn)
    assert loaded(run, lambda scr: (scr.sample(), set(scr.population()))) == ([drawn], {"W0005", "W0009", "W0010"})
    want = {"W0005": "known-excluded", "W0006": "pilot", "W0009": "second-pass", "W0001": "merged",
            "W0003": "disagreement", "W0007": "retracted", drawn: "sample"}
    capsys.readouterr()
    assert lit("screen", run, "review") == 0
    rows = sheet(run)
    assert {r["paper"]: r["why"] for r in rows} == want
    places = [lit_screen.WHY.index(r["why"]) for r in rows]
    assert places == sorted(places) and {r["stage"] for r in rows} == {"abstract"}
    out = capsys.readouterr().out
    assert f"{len(want)} papers for the user" in out and str(run / "review.csv") in out and "1 pilot" in out
    assert "not-empirical, no-towns" in out and f"lit screen {run} apply" in out
    assert "2 papers aren't screened yet, so the sample can still change" in out          # W0004 and W0012


def test_the_pilot_and_the_sample_are_judged_blind(tmp_path):
    run = crowd(tmp_path)
    lit("screen", run, "review")
    rows = {r["paper"]: r for r in sheet(run)}
    for r in rows.values():
        blind = r["why"] in ("pilot", "sample")
        assert (r["agents"] == "hidden until you decide") == blind, r
        assert bool(r["seen"]) != blind                                       # it shows no decision
    assert rows["W0003"]["agents"] == "include lens: include | codes lens: exclude (no-towns)"
    assert rows["W0003"]["seen"].split() == [d["id"] for d in decisions(run) if d["paper"] == "W0003"]
    assert rows["W0001"]["agents"] == ("include lens: include | codes lens: include | as W0002, include lens: exclude "
                                       "(no-towns) | as W0002, codes lens: exclude (no-towns)")
    assert rows["W0007"]["agents"] == ("notice: retraction 10.5555/notice.1 | include lens: include | "
                                       "codes lens: unsure")


def test_the_file_is_written_for_excel(tmp_path):
    run = make(tmp_path, n=2, special={1: {"title": "=SUM(1) of widgets", "venue": "@Towns", "abstract": "-5% \n gizmos",
                                           "authors": ["Zoë Ünal", "Jane Doe"]},
                                       2: {"abstract": "word " * 1000}})
    sync(run)
    for w in ("W0001", "W0002"):
        put(run, w, "include", OUT)
    assert lit("screen", run, "review") == 0
    raw = (run / "review.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbfwhy,stage,paper,title,authors,year,venue,doi,abstract,file,agents,seen,"
                          b"decision,code,note\n")
    one, two = sheet(run)
    assert (one["title"], one["venue"], one["abstract"]) == ("'=SUM(1) of widgets", "'@Towns", "'-5% gizmos")
    assert one["authors"] == "Zoë Ünal; Jane Doe" and one["doi"] == "10.5555/w.1" and one["year"] == "2019"
    assert two["abstract"].endswith("[cut at 3,000 of 4,999 characters]")
    assert (one["decision"], one["code"], one["note"]) == ("", "", "")


def test_review_with_nothing_waiting(run, capsys):
    put(run, "W0001", "include", "include")
    assert lit("screen", run, "review") == 0
    assert "nothing waits for the user" in capsys.readouterr().out and sheet(run) == []


# -- apply -----------------------------------------------------------------------------------------------------------

def split3(run):
    """Three disagreements in review.csv."""
    for w in ("W0001", "W0002", "W0003"):
        put(run, w, "include", OUT)
    assert lit("screen", run, "review") == 0


def test_apply_records_each_filled_row_once(run, capsys):
    split3(run)
    fill(run, {"W0001": " Include ", "W0002": "exclude:no-towns:only farms"})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    assert mine(run) == [("W0001", "include", "", ""), ("W0002", "exclude", "no-towns", "only farms")]
    last = decisions(run)[-1]
    assert last["criteria"] == sync(run) and last["batch"] is None and last["seen"] == ["D00003", "D00004"]
    out = capsys.readouterr()
    assert "2 decisions recorded: 1 include, 1 exclude" in out.out and "1 paper still waits" in out.out
    assert out.err == ""
    assert state(run, "W0002")[:4] == ("exclude", False, "person", "no-towns")
    assert lit("screen", run, "apply") == 0                                   # again: in silence
    out = capsys.readouterr()
    assert len(mine(run)) == 2 and "no new decisions" in out.out and out.err == ""
    fill(run, {"W0001": "unsure", "W0003": "review"})                         # one edited, one filled in since
    assert lit("screen", run, "apply") == 0
    assert mine(run)[2:] == [("W0001", "unsure", "", ""), ("W0003", "review", "", "")]
    assert lit("screen", run, "apply") == 0 and len(mine(run)) == 4


def test_a_row_applied_before_stays_silent_whatever_came_since(run, capsys):
    split3(run)
    fill(run, {"W0001": "include", "W0002": "include"})
    lit("screen", run, "apply")
    put(run, "W0001", person=OUT)                                             # the user's later word, in chat
    lit("link", run, "W0001", "W0002")
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert out.err == "" and "no new decisions" in out.out and len(mine(run)) == 3


@pytest.mark.parametrize("sep,encoding", [(";", "utf-8-sig"), (";", "cp1252"), (",", "cp1252"), (",", "utf-8")])
def test_apply_reads_what_a_spreadsheet_saves(tmp_path, capsys, sep, encoding):
    run = make(tmp_path, n=2, special={1: {"authors": ["Zoë Ünal"]}})
    sync(run)
    put(run, "W0001", "include", OUT)
    lit("screen", run, "review")
    fill(run, {"W0001": "exclude:no-towns:près de Zürich; a village"}, sep=sep, encoding=encoding)
    assert lit("screen", run, "apply") == 0
    assert mine(run) == [("W0001", "exclude", "no-towns", "près de Zürich; a village")]
    assert capsys.readouterr().err == ""


def test_apply_finds_columns_by_name(run):
    split3(run)
    rows = sheet(run)
    with (run / "review.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["Decision", "paper ", "mine", "why", "note", "code", "seen", "stage"])
        w.writeheader()
        w.writerow({"Decision": "include", "paper ": "W0001", "mine": "x", **{k: rows[0][k] for k in (
            "why", "seen", "stage")}})
    assert lit("screen", run, "apply") == 0 and mine(run) == [("W0001", "include", "", "")]


@pytest.mark.parametrize("body,message", [
    (b"PK\x03\x04\x00\x00not a csv", "save it as CSV"), (b"paper,decision\nW0001,include\n", "no column why"),
    (b"", "no column")])
def test_a_file_that_is_no_review_is_refused(run, capsys, body, message):
    split3(run)
    (run / "review.csv").write_bytes(body)
    assert lit("screen", run, "apply") == 2 and message in capsys.readouterr().err
    assert lit("screen", run, "review") == 2 and (run / "review.csv").read_bytes() == body   # never replaced unread


def test_apply_without_a_file(run, capsys):
    assert lit("screen", run, "apply") == 2
    assert f"lit screen {run} review" in capsys.readouterr().err


@pytest.mark.parametrize("given,message", [
    ("maybe", "a decision other than include, unsure, exclude, review"),
    ("exclude", "exclude needs a code: not-empirical, no-towns"),
    ("exclude:no-comparison", "'no-comparison' isn't a code for title and abstract"),
    ("include:no-towns", "a code goes with exclude only"),
    (":no-towns", "no decision"), ("::a note alone", "no decision")])
def test_a_row_apply_cant_record_is_skipped_and_named(run, capsys, given, message):
    split3(run)
    fill(run, {"W0001": given, "W0002": "include"})
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    assert f"review.csv row 2 (W0001): {message}" in err and "skipped" in err
    assert mine(run) == [("W0002", "include", "", "")]


def test_rows_that_name_no_paper_or_one_twice(run, capsys):
    split3(run)
    rows = sheet(run)
    rows = [{**rows[0], "decision": "include"}, {**rows[0], "decision": "unsure"},
            {**rows[1], "paper": "W0099", "decision": "include"}, {**rows[2], "stage": "third", "decision": "include"}]
    with (run / "review.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    assert "row 3 (W0001): the file has this paper twice" in err and "row 4 (W0099): no such paper" in err
    assert "row 5 (W0003): a stage other than abstract and fulltext" in err
    assert mine(run) == [("W0001", "include", "", "")]


def test_a_row_whose_screening_changed_since_is_skipped_and_named(run, capsys):
    split3(run)
    fill(run, {"W0001": "include", "W0002": "include", "W0003": "exclude:no-towns"})
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    put(run, "W0001", "include", "include")                                   # screened again
    put(run, "W0002", person=OUT)                                             # decided in chat
    lit("link", run, "W0003", "W0004")                                        # W0004 was never judged
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    assert "row 2 (W0001): its screening changed since the file was written" in err
    assert "row 3 (W0002): its screening changed" in err and "lit screen" in err and "W0003" not in err
    assert mine(run) == [("W0002", "exclude", "no-towns", ""), ("W0003", "exclude", "no-towns", "")]


def test_a_row_whose_paper_merged_into_another_is_skipped(run, capsys):
    split3(run)
    fill(run, {"W0002": "include"})
    lit("link", run, "W0001", "W0002")
    assert lit("screen", run, "apply") == 0
    assert "row 3 (W0002): it merged into W0001 since" in capsys.readouterr().err and mine(run) == []


def test_the_agents_may_finish_while_the_user_judges_blind(run, capsys):
    """A blind row shows no decision, so agents' decisions that come in later don't make it out of date."""
    change(run, "pilot = 0", "pilot = 6")
    lit("screen", run, "batch", "--stage", "abstract", "--pilot")
    lit("screen", run, "review")
    fill(run, {f"W000{i}": "include" for i in range(1, 7)})
    for bid in ("B0001", "B0002"):
        lit("screen", run, "ingest", answer(run, bid))
    assert lit("screen", run, "apply") == 0 and capsys.readouterr().err == ""
    assert len(mine(run)) == 6


def test_a_paper_out_of_scope_since_is_skipped(run, capsys):
    split3(run)
    fill(run, {"W0001": "include"})
    settings(run, "[settings]", '[settings]\ntypes = ["book"]')
    assert lit("screen", run, "apply") == 0
    assert "row 2 (W0001): out of scope by plan.md's settings (type)" in capsys.readouterr().err and mine(run) == []


def test_a_crash_while_applying_is_finished_by_the_next_apply(run, monkeypatch):
    split3(run)
    fill(run, {"W0001": "include", "W0002": "include", "W0003": "include"})
    real = Store.add_decision

    def dies(self, **fields):
        if fields["paper"] == "W0002":
            raise RuntimeError("killed")
        return real(self, **fields)
    with monkeypatch.context() as m:
        m.setattr(Store, "add_decision", dies)
        assert lit("screen", run, "apply") == 2
    assert lit("screen", run, "apply") == 0
    assert [m[0] for m in mine(run)] == ["W0001", "W0002", "W0003"]


def test_review_never_replaces_rows_not_applied(run, capsys):
    split3(run)
    fill(run, {"W0001": "include", "W0002": "exclude:no-place"})
    before = (run / "review.csv").read_bytes()
    assert lit("screen", run, "review") == 2
    err = capsys.readouterr().err
    assert "2 filled rows that aren't applied (W0001, W0002)" in err and f"lit screen {run} apply" in err
    assert (run / "review.csv").read_bytes() == before
    lit("screen", run, "apply")
    assert lit("screen", run, "review") == 2                                  # the code to be corrected
    fill(run, {"W0002": "exclude:no-towns"})
    lit("screen", run, "apply")
    assert lit("screen", run, "review") == 0
    assert [r["paper"] for r in sheet(run)] == ["W0003"]


def test_review_names_a_row_it_drops_because_its_screening_changed(run, capsys):
    """Apply can never record it, so it doesn't hold up the next file; what the user wrote is printed."""
    split3(run)
    fill(run, {"W0001": "exclude:no-towns:a farm"})
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    put(run, "W0001", "unsure", OUT)
    lit("screen", run, "apply")
    capsys.readouterr()
    assert lit("screen", run, "review") == 0
    out = capsys.readouterr().out
    assert "row 2 (W0001)" in out and "exclude (no-towns): a farm" in out and "wasn't recorded" in out
    assert {r["paper"] for r in sheet(run)} == {"W0001", "W0002", "W0003"}


@pytest.mark.parametrize("action", [("review",), ("apply",), ("decide", "include", "W0001", "--stage", "abstract")])
def test_the_user_s_actions_read_the_rules_first(run, capsys, action):
    split3(run)
    change(run, "pilot = 0", "pilot = -1")
    assert lit("screen", run, *action) == 2 and "criteria.md:7: pilot" in capsys.readouterr().err
    change(run, "pilot = -1", "pilot = 0")
    settings(run, "```toml", "```")
    assert lit("screen", run, *action) == 2 and "plan.md" in capsys.readouterr().err


def test_a_field_longer_than_the_csv_module_s_limit_is_read(run, capsys):
    split3(run)
    fill(run, {"W0001": "include:" + ":" + "z" * 200_000})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0 and capsys.readouterr().err == ""
    assert mine(run) == [("W0001", "include", "", "z" * 200_000)]
    assert lit("screen", run, "review") == 0


def test_a_decision_cleared_in_an_applied_row_is_named_and_stands(run, capsys):
    split3(run)
    fill(run, {"W0001": "include", "W0002": "exclude:no-towns:a farm"})
    lit("screen", run, "apply")
    fill(run, {"W0001": "", "W0002": "::a farm"})                      # the note was left in the second
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    assert ("review.csv row 2 (W0001): its decision was cleared, but the one on record stands: include. To change it, "
            "fill in another one") in err
    assert "review.csv row 3 (W0002): its decision was cleared, but the one on record stands: exclude (no-towns)." in err
    assert "row 4" not in err and len(mine(run)) == 2 and state(run, "W0001").kind == "forward"
    assert lit("screen", run, "review") == 0                                  # nothing that apply could still record
    out = capsys.readouterr()
    assert "row 2 (W0001): its decision was cleared" in out.err and [r["paper"] for r in sheet(run)] == ["W0003"]


def test_a_new_note_on_a_cleared_row_is_never_lost(run, capsys):
    split3(run)
    fill(run, {"W0001": "include"})
    lit("screen", run, "apply")
    fill(run, {"W0001": "::a farm, on second thought"})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    assert "row 2 (W0001): a new code or note with no decision" in capsys.readouterr().err
    assert lit("screen", run, "review") == 2                      # the row isn't recorded, so its file isn't replaced
    assert next(r["note"] for r in sheet(run) if r["paper"] == "W0001") == "a farm, on second thought"


# -- decide ----------------------------------------------------------------------------------------------------------

def decide(run, *args) -> int:
    return lit("screen", run, "decide", *args, "--stage", "abstract")


def test_decide_records_what_the_user_said_in_chat(run, capsys):
    lit("link", run, "W0002", "W0003")
    capsys.readouterr()
    assert decide(run, "exclude", "W0001", "W0003", "--code", "no-towns", "--note", "only farms") == 0
    out = capsys.readouterr()
    assert "W0003 merged into W0002; using W0002" in out.err and "2 decisions recorded: 2 exclude" in out.out
    assert mine(run) == [("W0001", "exclude", "no-towns", "only farms"), ("W0002", "exclude", "no-towns", "only farms")]
    assert decide(run, "include", "W0004") == 0 and state(run, "W0004")[:3] == ("forward", False, "person")


@pytest.mark.parametrize("args,message", [
    (("exclude", "W0001"), "exclude needs a code"), (("exclude", "W0001", "--code", "nope"), "'nope' isn't a code"),
    (("include", "W0001", "--code", "no-towns"), "a code goes with exclude only"),
    (("include", "W0001", "W0099"), "W0099: no such paper"), (("maybe", "W0001"), "invalid choice")])
def test_a_decision_that_is_refused_records_nothing(run, capsys, args, message):
    assert decide(run, *args) == 2
    assert message in capsys.readouterr().err and decisions(run) == []


def test_decide_out_of_scope(run, capsys):
    settings(run, "[settings]", '[settings]\ntypes = ["book"]')
    assert decide(run, "include", "W0001") == 2 and "out of scope" in capsys.readouterr().err
    assert decisions(run) == []


# -- retractions -----------------------------------------------------------------------------------------------------

def test_a_retraction_waits_until_the_user_decides_knowing_it(run, capsys):
    """A notice that fetch finds after the user's decision brings the paper back, once."""
    put(run, "W0001", "include", "include")
    put(run, "W0002", "include", OUT)
    assert decide(run, "include", "W0002") == 0
    with Store.open(run, "fetch") as store:
        for n in (1, 2):
            store.add_records([{**record(n), "fields": {"updated_by": [{"kind": "retraction", "doi": f"10.5555/r.{n}"}]}}])
        lit_merge.merge(store)
    lit("screen", run, "review")
    assert [(r["why"], r["paper"]) for r in sheet(run)] == [("retracted", "W0001"), ("retracted", "W0002")]
    fill(run, {"W0001": "exclude:not-empirical"})
    lit("screen", run, "apply")
    capsys.readouterr()
    assert decide(run, "include", "W0002") == 0
    assert "W0002 has a notice: retraction 10.5555/r.2" in capsys.readouterr().out
    lit("screen", run, "review")
    assert sheet(run) == []


# -- the pilot -------------------------------------------------------------------------------------------------------

def test_the_pilot_compares_the_user_with_each_screener(run, capsys):
    change(run, "pilot = 0", "pilot = 6")
    lit("screen", run, "batch", "--stage", "abstract", "--pilot")
    capsys.readouterr()
    lit("screen", run, "ingest", answer(run, "B0001", {"W0001": OUT, "W0002": "exclude:not-empirical", "W0003": "unsure"}))
    assert "pilot: " not in capsys.readouterr().out                           # nothing to compare: the user is blind
    lit("screen", run, "review")
    fill(run, {"W0001": "include", "W0002": OUT, "W0003": "include", "W0004": "include"})
    capsys.readouterr()
    lit("screen", run, "apply")
    out = capsys.readouterr().out
    assert "pilot: the user has judged 4 of 6 papers" in out
    assert "include lens: 2 of 4 the same as the user" in out and "codes lens: no decisions yet" in out
    assert "  1 where the user said include and it said exclude (no-towns): W0001" in out
    assert "  1 where the user said exclude (no-towns) and it said exclude (not-empirical): W0002" in out
    lit("screen", run, "ingest", answer(run, "B0002", {"W0002": OUT}))        # and when a pilot batch comes in
    out = capsys.readouterr().out
    assert "codes lens: 4 of 4 the same as the user" in out and "W0005" not in out and "W0006" not in out


def test_new_rules_are_compared_with_the_decisions_the_user_made(run, capsys):
    change(run, "pilot = 0", "pilot = 6")
    lit("screen", run, "batch", "--stage", "abstract", "--pilot")
    for bid in ("B0001", "B0002"):
        lit("screen", run, "ingest", answer(run, bid, default=OUT))
    decide(run, "include", *[f"W000{i}" for i in range(1, 7)])
    assert "include lens: 0 of 6 the same as the user" in capsys.readouterr().out
    change(run, "No towns in the sample.", "No small towns.")
    lit("screen", run, "batch", "--stage", "abstract", "--pilot")
    capsys.readouterr()
    lit("screen", run, "ingest", answer(run, "B0003"), answer(run, "B0004", {"W0006": OUT}))
    out = capsys.readouterr().out
    assert "include lens: 6 of 6 the same as the user" in out and "codes lens: 5 of 6 the same as the user" in out
    assert len(mine(run)) == 6
    lit("screen", run, "batch", "--stage", "abstract")
    capsys.readouterr()
    decide(run, "include", "W0001")                                           # no new pilot decisions, the same lines
    assert "codes lens: 5 of 6 the same as the user" in capsys.readouterr().out


def test_back_under_earlier_rules_the_pilot_is_compared_by_those(run, capsys):
    change(run, "pilot = 0", "pilot = 6")
    for rule, agents in (("No small towns.", OUT), ("No tiny towns.", "include")):
        change(run, "No towns in the sample." if agents == OUT else "No small towns.", rule)
        before = set(batches(run))
        lit("screen", run, "batch", "--stage", "abstract", "--pilot")
        for bid in sorted(set(batches(run)) - before):
            lit("screen", run, "ingest", answer(run, bid, default=agents))
    capsys.readouterr()
    decide(run, "include", *[f"W000{i}" for i in range(1, 7)])
    assert "include lens: 6 of 6 the same as the user" in capsys.readouterr().out
    change(run, "No tiny towns.", "No small towns.")                          # back to the first
    decide(run, "include", "W0001")
    out = capsys.readouterr().out
    assert "include lens: 0 of 6 the same as the user" in out and "earlier criteria" not in out
    change(run, "No small towns.", "No towns at all.")                        # no decisions under these: the latest
    decide(run, "include", "W0001")
    out = capsys.readouterr().out
    assert "include lens: 6 of 6 the same as the user" in out and "under earlier criteria" in out


def views(run) -> dict:
    """What lit's own files say, apart from the times."""
    names = ("status.md", "recall.md", "needs_download.md", "works.csv", "prisma.md", "prisma.json", "prisma.tex")
    return {n: (run / n).read_text().split("\n## Time\n")[0] for n in names}


def test_nothing_lit_writes_or_prints_tells_the_agents_decisions_on_the_pilot(tmp_path, capsys):
    """Whatever the agents said, every file and every line is the same until the user has judged the pilot. W0001 and
    W0002 could be one paper's versions, which lit suggests only where one of them goes forward."""
    title = "Gizmos, sprockets and levers in rural towns"
    said = []
    for name, agents in (("a", {"W0001": OUT, "W0002": "exclude:not-empirical", "W0003": "review", "W0004": OUT}),
                         ("b", {"W0005": "review", "W0006": OUT})):
        (tmp_path / name).mkdir()
        run = make(tmp_path / name, selected="W0003\nW0004 1\n", special={1: {"title": title}, 2: {
            "title": f"{title}: new evidence"}, 3: {"year": 2012}, 4: {"year": 2012}, 5: {"year": 2012}, 6: {"year": 2012}})
        change(run, "pilot = 0", "pilot = 6")
        capsys.readouterr()
        lit("screen", run, "batch", "--stage", "abstract", "--pilot")
        for bid in ("B0001", "B0002"):
            lit("screen", run, "ingest", answer(run, bid, agents))
        lit("merge", run)
        lit("screen", run, "review")
        out = capsys.readouterr()
        said.append(({**views(run), "review.csv": (run / "review.csv").read_text()},
                     (out.out + out.err).replace(str(run), "RUN")))
    assert said[0] == said[1]
    files, printed = said[0]
    assert "6 decisions recorded; what they say is hidden until the user has judged the pilot" in printed
    flow = json.loads(files["prisma.json"])
    assert (flow["screened"], flow["open"]["not_screened"], flow["open"]["pilot"], flow["sought"]) == (0, 6, 6, 0)
    assert "| Not screened yet | 6 | waiting for the user in the pilot 6 |" in files["prisma.md"]
    assert ("- title and abstract: 0 forwarded, 0 excluded, 0 reviews set aside, 6 not screened yet (6 waiting for the "
            "user in the pilot)") in files["status.md"]
    assert "in selected.txt" not in files["status.md"]
    decide(run, "exclude", "W0004", "--code", "no-towns")                     # judged: now it counts
    assert "- in selected.txt but excluded: W0004" in views(run)["status.md"]
    for i in (1, 2, 3, 5, 6):
        decide(run, "include", f"W000{i}")
    assert json.loads(views(run)["prisma.json"])["screened"] == 6 and "W0001 (priority 3)" in views(run)["needs_download.md"]


def test_a_pilot_set_to_none_hides_nothing(run):
    """The user is no longer asked to judge it, so its papers count by what the agents decided."""
    change(run, "pilot = 0", "pilot = 6")
    lit("screen", run, "batch", "--stage", "abstract", "--pilot")
    for bid in ("B0001", "B0002"):
        lit("screen", run, "ingest", answer(run, bid))
    assert state(run, "W0001") == lit_screen.State("undecided", why="pilot")
    change(run, "pilot = 6", "pilot = 0")
    sync(run)
    assert state(run, "W0001").kind == "forward"


def test_no_file_gives_the_agents_reason_for_a_paper_of_the_sample(tmp_path, capsys):
    run = make(tmp_path, n=8, selected="W0001\nW0002\n")
    change(run, "pilot = 0", "pilot = 0\nsample = 8")
    with Store.open(run, "verify") as store:
        store.add_records([record(3)], known="poe")
        lit_merge.merge(store)
    lit("screen", run, "batch", "--stage", "abstract")
    capsys.readouterr()
    for bid in ("B0001", "B0002"):
        lit("screen", run, "ingest", answer(run, bid, default=OUT))
    with Store.open(run, "screen") as store:
        judge(store, "W0004", second="include")
    lit("screen", run, "review")
    out = capsys.readouterr()
    assert {(r["why"], r["agents"], r["seen"]) for r in sheet(run)} == {("sample", "hidden until you decide", "")}
    lines = [x for text in (*views(run).values(), out.out, out.err) for x in text.splitlines()]
    assert not [x for x in lines if "W000" in x and any(y in x for y in ("no-towns", "as it says", "second pass"))]


@pytest.mark.parametrize("stage", ["abstract", "fulltext"])
def test_every_file_and_line_is_the_same_whatever_the_agents_said_of_an_unjudged_sample(tmp_path, capsys, stage):
    """Which code excluded a paper of the sample, how near its quote is, and what a second pass said of it."""
    said = []
    for name in "ab":
        (tmp_path / name).mkdir()
        size = "sample = 0\nsample_fulltext = 3" if stage == "fulltext" else "sample = 3\nsample_fulltext = 0"
        run = full(tmp_path / name, n=8, criteria=FULL.replace("readers = 1", f"readers = 1\n{size}"))
        with Store.open(run, "screen") as store:
            store.set_screening({"seed": "cd" * 16, "pilot": []})
            sample = sorted((f"W{n:04d}" for n in range(1, 9)),
                            key=lambda w: lit_screen.order("cd" * 16, f"sample:{stage}", w))[:3]
            for w in (f"W{n:04d}" for n in range(1, 9)):
                code = "exclude:no-towns" if name == "b" and w in sample else \
                    "exclude:not-empirical" if stage == "abstract" else "exclude:no-comparison"
                if stage == "abstract":
                    judge(store, w, code, code)
                else:
                    read(store, w, code, check="uphold", quote="near" if name == "b" and w == sample[0] else "ok")
            for w, second in ((sample[0], "include"), (sample[1], "exclude:no-towns")):
                second = second if name == "a" else "exclude:no-comparison" if stage == "fulltext" else "unsure"
                judge(store, w, second=second) if stage == "abstract" else read(store, w, second=second)
            assert lit_screen.load(store).sample(stage) == sample
        capsys.readouterr()
        for args in (("review",), *(("batch", "--stage", stage, "--again", again, "--count") for again in ("second-pass", "stale")),
                     ("batch", "--stage", stage, "--count")):
            assert lit("screen", run, *args) == 0
        lit("screen", run, "batch", "--stage", "abstract", "--again", "second-pass", "--all")
        for bid, b in batches(run).items():
            if not b["closed"]:
                assert sample[2] in b["papers"]
                lit("screen", run, "ingest", answer(run, bid, {sample[2]: "include" if name == "a" else "review"}, default=OUT))
        out = capsys.readouterr()
        said.append(({**views(run), "review.csv": (run / "review.csv").read_text(), "included": (run / "included.csv").read_text()},
                     (out.out + out.err).replace(str(run), "RUN")))
    files, printed = said[0]
    for name in files:
        assert files[name] == said[1][0][name], name
    assert printed == said[1][1]
    box = json.loads(files["prisma.json"])["excluded"] if stage == "abstract" else \
        json.loads(files["prisma.json"])["full_text"]["excluded"]
    assert box["total"] == 8 and box["hidden"] == 3 and sum(box["agents"].values()) == 5
    assert "| in the sample, its reason hidden until judged | | 3 | 0 | 3 |" in files["prisma.md"]
    assert all("3 in the sample, reasons hidden until judged" in files[f] for f in ("prisma.tex", "prisma.md"))
    assert "  1 in the sample, its reason hidden until judged" in printed
    if stage == "abstract":
        assert "what they say is hidden until the user has judged the sample" in printed
    else:
        assert files["prisma.md"].count("In the sample: its reason is hidden") == 3
    decide(run, "exclude", sample[0], "--code", "no-towns") if stage == "abstract" else \
        lit("screen", run, "decide", "exclude", sample[0], "--stage", "fulltext", "--code", "no-towns")
    assert "its reason hidden until judged | | 2 | 0 | 2 |" in (run / "prisma.md").read_text()


# -- the sample ------------------------------------------------------------------------------------------------------

def excluded(run, numbers, seed="cd" * 16, pilot=()):
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        store.set_screening({"seed": seed, "pilot": list(pilot)})
        for n in numbers:
            judge(store, f"W{n:04d}", OUT, OUT)


def test_the_sample_is_drawn_by_the_seed_from_the_agents_exclusions(tmp_path):
    run = make(tmp_path, n=20, settings='languages = ["en"]\n', special={1: {"language": "fr"}})
    change(run, "pilot = 0", "pilot = 2\nsample = 4")
    excluded(run, range(1, 16), pilot=["W0002", "W0016"])
    put(run, "W0003", person="include")                                       # overturned: still of the population
    put(run, "W0017", person=OUT)                                             # the user's own exclusion isn't
    put(run, "W0018", "include", OUT)
    put(run, "W0019", OUT, OUT, second="include")                             # excluded by the two screeners
    want = sorted((f"W{n:04d}" for n in (*range(3, 16), 19)),
                  key=lambda w: lit_screen.order("cd" * 16, "sample:abstract", w))
    assert loaded(run, lambda scr: scr.population()) == want and loaded(run, lambda scr: scr.sample()) == want[:4]
    moved = run.rename(tmp_path / "renamed")
    assert loaded(moved, lambda scr: scr.sample()) == want[:4]
    judged = want[0]
    put(moved, judged, person="include")
    assert loaded(moved, lambda scr: scr.sample()) == want[:4]                # a judgement moves nothing
    change(moved, "No towns in the sample.", "No small towns.")
    sync(moved)
    put(moved, want[1], "include", "include")                                 # forwarded now, so another comes in
    assert loaded(moved, lambda scr: scr.sample()) == [want[0], *want[2:5]]
    assert state(moved, judged)[:3] == ("forward", False, "person")


def test_the_draw_is_uniform_and_not_the_pilot_s():
    papers = [f"W{n:04d}" for n in range(1, 21)]
    seeds = [f"{n:032x}" for n in range(2000)]

    def first(purpose, seed, size=5):
        return sorted(papers, key=lambda w: lit_screen.order(seed, purpose, w))[:size]
    hits = Counter(w for s in seeds for w in first("sample:abstract", s))
    assert all(abs(hits[w] / 2000 - 0.25) < 0.04 for w in papers)
    both = sum(len(set(first("sample:abstract", s)) & set(first("pilot", s))) for s in seeds) / 2000
    assert abs(both - 5 * 5 / 20) < 0.1                                       # what two independent draws share


def test_clopper_pearson():
    """Known values: 0 of 50 has the closed form; 5 of 100 and 10 of 20 are in the tables."""
    lo, hi = lit_screen.interval(0, 50)
    assert lo == 0 and hi == pytest.approx(1 - 0.025 ** (1 / 50), abs=1e-9) and f"{hi:.1%}" == "7.1%"
    assert lit_screen.interval(5, 100) == pytest.approx((0.0164, 0.1128), abs=1e-4)
    assert lit_screen.interval(10, 20) == pytest.approx((0.2720, 0.7280), abs=1e-4)
    lo, hi = lit_screen.interval(50, 50)
    assert hi == 1 and lo == pytest.approx(0.025 ** (1 / 50), abs=1e-9)
    lo, hi = lit_screen.interval(40, 3000)                                    # beyond a float's range of binomials
    assert 0.0095 < lo < 40 / 3000 < hi < 0.0182 and not math.isnan(lo)


def says(run) -> str:
    return "\n".join(loaded(run, lambda scr: lit_screen.sample_lines(scr, "<run>")))


def test_the_error_rate_comes_once_every_sample_paper_is_judged(tmp_path, capsys):
    run = make(tmp_path, n=40)
    change(run, "pilot = 0", "pilot = 0\nsample = 10\nmax_errors = 1")
    sync(run)
    assert says(run) == "no exclusions by the agents yet"
    excluded(run, range(1, 41))
    sample = loaded(run, lambda scr: scr.sample())
    for w in sample[:9]:
        put(run, w, person=OUT)
    assert says(run) == "1 of the sample's 10 exclusions waits for the user; no error rate until all are judged"
    assert decide(run, "exclude", sample[9], "--code", "not-empirical") == 0  # another reason isn't a wrong exclusion
    hi = 1 - 0.025 ** (1 / 10)
    assert says(run) == (f"0 of 10 wrong: at most {hi:.1%} (95% interval), so at most about {round(hi * 40)} of the 40 "
                         "exclusions")
    assert says(run) in capsys.readouterr().out
    for w in sample[:2]:
        put(run, w, person="unsure")
    text = says(run)
    assert text.startswith("2 of 10 wrong: 20.0% (95% interval 2.5% to 55.6%), so about 2 to 22 of the 40 exclusions")
    assert "more than max_errors (1)" in text and "lit screen <run> batch --stage abstract --again second-pass" in text
    with Store.open(run, "screen") as store:
        for w in lit_screen.load(store).unchecked():
            judge(store, w, second=OUT)
    assert "second-pass" not in says(run)                                     # every exclusion has had its second pass


def test_after_screening_again_the_sample_and_the_agreement_are_under_the_new_rules(tmp_path, capsys):
    run = make(tmp_path, n=6)
    change(run, "pilot = 0", "pilot = 0\nsample = 10")
    excluded(run, range(1, 7))
    for n in range(1, 7):
        put(run, f"W000{n}", person="include" if n < 4 else OUT)
    assert says(run) == "the user judged all 6 exclusions by the agents: 3 wrong"
    change(run, "No towns in the sample.", "No small towns.")
    lit("screen", run, "batch", "--stage", "abstract", "--again", "stale", "--count")
    out = capsys.readouterr().out
    assert "6 papers to screen again" in out and "  6 excluded by no-towns (changed)" in out
    assert "the user has decided 6 of them: those decisions stand" in out
    before = set(batches(run))
    lit("screen", run, "batch", "--stage", "abstract", "--again", "stale")
    for bid in sorted(set(batches(run)) - before):
        lit("screen", run, "ingest", answer(run, bid, {"W0005": OUT, "W0006": OUT}))
    assert says(run) == "the user judged all 2 exclusions by the agents: 0 wrong"
    assert loaded(run, lambda scr: sorted(scr.pairs())) == [("exclude", "exclude")] * 2 + [("include", "include")] * 4
    assert [state(run, f"W000{n}").kind for n in range(1, 7)] == ["forward"] * 3 + ["exclude"] * 3


def test_a_sample_of_every_exclusion_is_a_count(tmp_path):
    run = make(tmp_path, n=6)
    change(run, "pilot = 0", "pilot = 0\nsample = 10")
    excluded(run, range(1, 5))
    for n in range(1, 5):
        put(run, f"W000{n}", person="include" if n == 1 else OUT)
    assert says(run) == "the user judged all 4 exclusions by the agents: 1 wrong"
    change(run, "sample = 10", "sample = 0")
    sync(run)
    assert says(run) == "no sample (sample = 0 in criteria.md)"


def test_the_whole_way_from_the_pilot_to_the_sample(tmp_path, capsys):
    """Through the commands alone: the pilot, its judgement, the full run, the user's checks."""
    run = make(tmp_path, n=30)
    change(run, "pilot = 0", "pilot = 5\nsample = 3")
    lit("screen", run, "batch", "--stage", "abstract", "--pilot")
    for bid in ("B0001", "B0002"):
        lit("screen", run, "ingest", answer(run, bid, default=OUT))
    lit("screen", run, "review")
    pilot = [r["paper"] for r in sheet(run)]
    assert len(pilot) == 5 and {r["why"] for r in sheet(run)} == {"pilot"}    # its exclusions aren't the sample's
    fill(run, dict.fromkeys(pilot, OUT))
    lit("screen", run, "apply")
    add(run, [31])
    assert lit("screen", run, "batch", "--stage", "abstract") == 0
    three, four = list(batches(run))[2:]
    split = batches(run)[three]["papers"][0]
    lit("screen", run, "ingest", answer(run, three, {split: "include"}, default=OUT), answer(run, four, default=OUT))
    lit("screen", run, "review")
    rows = sheet(run)
    assert [r["why"] for r in rows] == ["disagreement"] + ["sample"] * 3 and rows[0]["paper"] == split
    fill(run, {r["paper"]: "include" for r in rows})
    capsys.readouterr()
    lit("screen", run, "apply")
    out = capsys.readouterr().out
    assert "4 decisions recorded: 4 include" in out and "sample: 3 of 3 wrong: 100.0%" in out
    assert "nothing more waits for the user" in out
    assert json.loads((run / "screening.json").read_text())["pilot"] and len(mine(run)) == 9
