"""The user's checks at full text (screening spec §5, §7): the rows of review.csv with their file, what apply and decide
take, a wrong document taken out, a duplicate settled by a link, a file replaced meanwhile, the sample (blind) and its
error rate, and the second pass."""
import csv
import json
from pathlib import Path

import pytest

import lit_criteria
import lit_screen
from lit_fake import stop_at
from lit_store import Store
from screen_kit import (FULL, OK, batches, change, decisions, file, fill, full, full_state, judge, lit, read, settings,
                        sheet)

OUT = "exclude:no-comparison"
ALONE = FULL.replace("readers = 1", "readers = 1\nsample = 0\nsample_fulltext = 0")


@pytest.fixture
def run(tmp_path):
    """Six papers at full text, one reader, no samples."""
    return full(tmp_path, criteria=ALONE)


def put(run, wid, *args, **kw):
    with Store.open(run, "screen") as store:
        read(store, wid, *args, **kw)


def sync(run) -> str:
    with Store.open(run, "screen") as store:
        return lit_criteria.sync(store)["version"]


def loaded(run, what):
    with Store.open(run, "status") as store:
        return what(lit_screen.load(store))


def mine(run) -> list[tuple]:
    return [(d["paper"], d["decision"], d["code"], d["note"]) for d in decisions(run) if d["by"] == "person"]


def decide(run, *args) -> int:
    return lit("screen", run, "decide", *args, "--stage", "fulltext")


def waits(run) -> None:
    """A paper for each thing that can wait at full text."""
    put(run, "W0001", "unsure")
    put(run, "W0002", OUT, check="overturn")
    put(run, "W0003", "duplicate")
    put(run, "W0004", "wrong-document")
    put(run, "W0005", "include", quote="fail")
    put(run, "W0005", "include", quote="fail")
    put(run, "W0006", OUT, quote="unchecked")


# -- review.csv ------------------------------------------------------------------------------------------------------------

def test_the_rows_at_full_text(run, capsys):
    waits(run)
    capsys.readouterr()
    assert lit("screen", run, "review") == 0
    rows = {r["paper"]: r for r in sheet(run)}
    assert {(r["why"], r["stage"]) for r in rows.values()} == {("fulltext", "fulltext")} and len(rows) == 6
    for w, r in rows.items():
        assert r["file"] == f"pdfs/{w}.pdf" and (run / r["file"]).exists() and r["abstract"]
        sha = loaded(run, lambda scr: scr.current_pdf(w))
        assert r["seen"].split() == [*(d["id"] for d in decisions(run) if d["paper"] == w and d["stage"] == "fulltext"),
                                     f"pdf:{sha[:12]}"]
    quote = f'quote, page 2: "{OK["text"]}"'
    assert rows["W0001"]["agents"] == ("a reader is unsure | reader: unsure; quote on design, page 2: "
                                       f'"{OK["text"]}"; read: pp. 1-9')
    assert rows["W0002"]["agents"] == ("the checker doesn't uphold the exclusion | reader: exclude (no-comparison); "
                                       f"{quote}; read: pp. 1-9 | checker: overturn; read: pp. 1-9")
    assert rows["W0003"]["agents"].startswith("a reader says that it is the same paper as another one | if it is, join them "
                                              f"with: lit link {run} W0003 W9999 | reader: duplicate; the same as W9999")
    assert "isn't this paper" in rows["W0004"]["agents"]
    assert rows["W0005"]["agents"].count("(not found in the paper's text: its words, numbers and signs") == 1        # the last reading
    assert "(not checked: the page is a scan)" in rows["W0006"]["agents"]
    out = capsys.readouterr().out
    assert ("6 papers for the user (at full text: 1 unsure, 1 whose PDF may be another document, 1 that may be the same as "
            "another paper, 1 whose exclusion the checker doesn't uphold, 1 with a quote that isn't in the paper, 1 "
            "excluded on a scan's quotes)") in out
    assert "  decision at full text: include, exclude, review, wrong-document; code, with exclude: no-towns, no-comparison" in out
    assert "unsure, exclude" not in out                                             # no row on title and abstract


def test_both_stages_in_one_file_in_order(tmp_path, capsys):
    run = full(tmp_path, n=6, criteria=ALONE)
    with Store.open(run, "screen") as store:
        judge(store, "W0001", "include", "exclude:no-towns")                        # forwarded, the screeners split on it
        read(store, "W0001", "unsure")
        read(store, "W0002", OUT, check="uphold", second="include")
        judge(store, "W0003", "exclude:no-towns", "exclude:no-towns", second="include")
    lit("screen", run, "review")
    assert [(r["why"], r["stage"], r["paper"]) for r in sheet(run)] == [
        ("fulltext", "fulltext", "W0001"), ("second-pass", "abstract", "W0003"), ("second-pass", "fulltext", "W0002"),
        ("disagreement", "abstract", "W0001")]
    out = capsys.readouterr().out
    assert "4 rows on 3 papers for the user (1 second-pass, 1 disagreement; at full text: 1 unsure, 1 that a second pass " \
        "would bring back)" in out
    assert "  decision: include, unsure, exclude, review; code" in out and "  decision at full text: include, exclude" in out
    fill(run, {("fulltext", "W0001"): "include", ("abstract", "W0001"): "unsure", ("fulltext", "W0002"): OUT,
               ("abstract", "W0003"): "exclude:no-towns"})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0 and capsys.readouterr().err == ""
    assert [(d["paper"], d["stage"], d["decision"]) for d in decisions(run) if d["by"] == "person"] == [
        ("W0001", "fulltext", "include"), ("W0003", "abstract", "exclude"), ("W0002", "fulltext", "exclude"),
        ("W0001", "abstract", "unsure")]
    assert lit("screen", run, "review") == 0 and sheet(run) == []


# -- apply -----------------------------------------------------------------------------------------------------------------

def test_apply_at_full_text_records_the_file_and_each_row_once(run, capsys):
    waits(run)
    lit("screen", run, "review")
    fill(run, {"W0001": "include::it has them", "W0002": OUT, "W0005": "review", "W0006": "exclude:no-towns"})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert "4 decisions recorded: 1 include, 2 exclude, 1 review" in out.out and out.err == ""
    assert "2 papers still wait for the user (at full text: 1 whose PDF may be another document, 1 that may be" in out.out
    assert mine(run) == [("W0001", "include", "", "it has them"), ("W0002", "exclude", "no-comparison", ""),
                         ("W0005", "review", "", ""), ("W0006", "exclude", "no-towns", "")]
    for d in decisions(run)[-4:]:
        assert d["pdf"] == loaded(run, lambda scr: scr.current_pdf(d["paper"])) and d["stage"] == "fulltext" and d["pdf"]
    assert [full_state(run, f"W000{n}")[:4] for n in (1, 2, 5, 6)] == [
        ("include", False, "person", ""), ("exclude", False, "person", "no-comparison"), ("review", False, "person", ""),
        ("exclude", False, "person", "no-towns")]
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert "no new decisions" in out.out and out.err == "" and len(mine(run)) == 4


@pytest.mark.parametrize("given,message", [
    ("unsure", "a decision at full text other than include, exclude, review, wrong-document"),
    ("duplicate", "a duplicate is settled with: lit link {run} W0003 W9999"),
    ("exclude", "exclude needs a code: no-towns, no-comparison"),
    ("exclude:not-empirical", "'not-empirical' isn't a code for full text (no-towns, no-comparison)"),
    ("wrong-document:no-towns", "a code goes with exclude only"), ("::a note alone", "no decision")])
def test_a_row_at_full_text_that_apply_cant_record(run, capsys, given, message):
    waits(run)
    lit("screen", run, "review")
    fill(run, {"W0003": given})
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    assert f"(W0003): {message.format(run=run)}" in err and "skipped" in err and mine(run) == []
    assert lit("screen", run, "review") == 2                                        # what the user wrote isn't lost


def test_a_row_whose_pdf_was_replaced_or_whose_paper_left_is_skipped(run, capsys):
    waits(run)
    lit("screen", run, "review")
    fill(run, {"W0001": "include", "W0002": "include", "W0004": "include", "W0005": "include"})
    file(run, 1, data=b"%PDF another file")
    with Store.open(run, "screen") as store:
        judge(store, "W0002", person="exclude:no-towns")
    assert lit("confirm", run, "W0004", "no") == 0
    file(run, 5, identity="check")
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    for w, why in (("W0001", "its PDF was replaced since the file was written"), ("W0002", "excluded on title and abstract"),
                   ("W0004", "without a file"), ("W0005", "waiting for a person to settle its file: lit confirm")):
        assert f"({w}): {why}" in err, w
    assert mine(run) == [("W0002", "exclude", "no-towns", "")]


def test_a_wrong_document_goes_back_to_retrieval(run, capsys):
    """What `lit confirm <W> no` does, from a row; and `lit inbox --as` undoes it."""
    waits(run)
    sha = loaded(run, lambda scr: scr.current_pdf("W0004"))
    body = (run / "pdfs" / "W0004.pdf").read_bytes()
    lit("screen", run, "review")
    fill(run, {"W0004": "wrong-document::it is a letter"})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert "confirm: W0004: missing: wrong-paper" in out.out and "1 decision recorded: 1 wrong-document" in out.out
    assert out.err == "" and not (run / "pdfs" / "W0004.pdf").exists()
    assert mine(run) == [("W0004", "wrong-document", "", "it is a letter")] and decisions(run)[-1]["pdf"] == sha
    assert full_state(run, "W0004") == lit_screen.State("undecided")
    assert "W0004" not in loaded(run, lambda scr: scr.to_read("reader"))
    assert lit("screen", run, "apply") == 0                                         # again: in silence
    out = capsys.readouterr()
    assert "no new decisions" in out.out and out.err == ""
    file(run, 4, data=body)                                                         # undone: the readers' word is back
    assert full_state(run, "W0004").why == "wrong-document"
    assert decide(run, "include", "W0004") == 0 and full_state(run, "W0004").kind == "include"


def test_a_wrong_document_whose_file_lit_never_logged_is_named_and_the_rest_recorded(run, capsys):
    put(run, "W0001", "unsure")
    put(run, "W0002", "unsure")
    (run / "pdfs" / "W0001.pdf").write_bytes(b"%PDF put there by hand, of another size")
    put(run, "W0001", "unsure")
    lit("screen", run, "review")
    fill(run, {"W0001": "wrong-document", "W0002": "include"})
    assert lit("screen", run, "apply") == 0
    err = capsys.readouterr().err
    assert "(W0001): W0001: calls.jsonl doesn't say how its file came, so lit doesn't delete it" in err and "--as" not in err
    assert mine(run) == [("W0002", "include", "", "")] and (run / "pdfs" / "W0001.pdf").exists()
    assert decide(run, "wrong-document", "W0003", "W0001") == 2 and (run / "pdfs" / "W0003.pdf").exists()     # none of them


STOPS = {"before the file went": (Path, "unlink", lambda self, **k: self.name == "W0001.pdf"),
         "before works.csv": (Store, "set_retrieval", lambda *a: True),
         "before the decision": (Store, "add_decision", lambda self, **k: k["decision"] == "wrong-document"),
         "after the first decision": (Store, "add_decision", lambda self, **k: k["paper"] == "W0002")}


@pytest.mark.parametrize("stop", STOPS)
@pytest.mark.parametrize("then", ["apply", "review", "batch"])
def test_a_wrong_document_that_stopped_part_way_is_recorded_by_the_next_apply(run, monkeypatch, capsys, stop, then):
    for w in ("W0001", "W0002", "W0003"):
        put(run, w, "wrong-document")
    sha = loaded(run, lambda scr: scr.current_pdf("W0001"))
    lit("screen", run, "review")
    fill(run, {"W0001": "wrong-document::a letter", "W0002": "wrong-document", "W0003": "include"})
    owner, name, when = STOPS[stop]
    restore = stop_at(monkeypatch, owner, name, when=when)
    with pytest.raises(KeyboardInterrupt):
        lit("screen", run, "apply")
    restore()
    capsys.readouterr()
    if then == "review":                                                             # the rows aren't lost
        assert lit("screen", run, "review") == 2 and "apply first" in capsys.readouterr().err
    if then == "batch":
        assert lit("screen", run, "batch", "--stage", "fulltext") == 0
        assert "W0001" not in list(batches(run).values())[-1]["papers"] and not (run / "pdfs" / "W0001.pdf").exists()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert mine(run) == [("W0001", "wrong-document", "", "a letter"), ("W0002", "wrong-document", "", ""),
                         ("W0003", "include", "", "")]
    assert next(d for d in decisions(run) if d["by"] == "person")["pdf"] == sha
    assert "--as" not in out.out + out.err and "skipped" not in out.err
    assert lit("screen", run, "apply") == 0 and "no new decisions" in capsys.readouterr().out
    assert lit("screen", run, "review") == 0 and sheet(run) == [] and len(mine(run)) == 3


@pytest.mark.parametrize("stop", STOPS)
def test_a_wrong_document_decided_in_chat_can_be_run_again_for_all_the_papers(run, monkeypatch, capsys, stop):
    owner, name, when = STOPS[stop]
    restore = stop_at(monkeypatch, owner, name, when=when)
    with pytest.raises(KeyboardInterrupt):
        decide(run, "wrong-document", "W0001", "W0002", "W0003")
    restore()
    capsys.readouterr()
    for _ in range(2):
        assert decide(run, "wrong-document", "W0001", "W0002", "W0003") == 0
        out = capsys.readouterr()
        assert "--as" not in out.out + out.err
        assert [x[:2] for x in mine(run)] == [(f"W000{n}", "wrong-document") for n in (1, 2, 3)]
    assert "W0003: its PDF is out already, and the decision is on record" in out.out
    assert [x["retrieval"] for x in works(run)][:3] == ["missing: wrong-paper"] * 3
    file(run, 1, data=b"%PDF and this one isn't it either")
    assert decide(run, "wrong-document", "W0001") == 0 and len(mine(run)) == 4
    assert lit("confirm", run, "W0004", "no") == 0                                   # in two steps: the user says so after
    assert decide(run, "wrong-document", "W0004", "--note", "a letter") == 0 and mine(run)[-1][0] == "W0004"
    assert decide(run, "include", "W0004") == 2 and "W0004 is without a file" in capsys.readouterr().err


def works(run) -> list[dict]:
    return list(csv.DictReader((run / "works.csv").open(encoding="utf-8")))


@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("other_read", [True, False])
def test_a_duplicate_typed_in_a_row_is_settled_once_the_papers_are_joined(run, capsys, named, other_read):
    put(run, "W0001", "unsure")
    if named:
        with Store.open(run, "screen") as store:
            scr = lit_screen.load(store)
            store.add_decision(paper="W0001", stage="fulltext", batch=list(store.batches())[-1], by="reader",
                               criteria=scr.version, decision="duplicate", of="W0002", pdf=scr.current_pdf("W0001"), quotes={})
    if other_read:
        put(run, "W0002", "include")
    put(run, "W0003", "duplicate")
    lit("screen", run, "review")
    fill(run, {"W0001": "duplicate", "W0003": "duplicate"})
    assert lit("screen", run, "apply") == 0
    other = "W0002" if named else "<the other paper>"
    assert f"(W0001): a duplicate is settled with: lit link {run} W0001 {other}; skipped" in capsys.readouterr().err
    assert lit("link", run, "W0001", "W0002") == 0
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert "W0001 W0001" not in out.err and "(W0001)" not in out.err and "W0003 W9999" in out.err
    assert "(W0001): joined with W0002 since: the duplicate is settled" in out.out and mine(run) == []
    fill(run, {"W0003": ""})
    assert lit("screen", run, "review") == 0


def test_a_duplicate_typed_for_the_paper_that_went_into_another_is_settled_too(run, capsys):
    put(run, "W0002", "unsure")
    lit("screen", run, "review")
    fill(run, {"W0002": "duplicate"})
    assert lit("link", run, "W0001", "W0002") == 0
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr()
    assert out.err == "" and "(W0002): joined with W0001 since: the duplicate is settled" in out.out
    assert lit("screen", run, "review") == 0


# -- decide --------------------------------------------------------------------------------------------------------------

def test_decide_at_full_text(run, capsys):
    put(run, "W0001", "include")
    assert decide(run, "exclude", "W0001", "W0002", "--code", "no-comparison", "--note", "none at all") == 0
    assert mine(run) == [(w, "exclude", "no-comparison", "none at all") for w in ("W0001", "W0002")]
    assert all(d["pdf"] for d in decisions(run)[-2:])
    assert decide(run, "wrong-document", "W0003") == 0 and full_state(run, "W0003").kind == "undecided"
    assert (run / "works.csv").read_text().count("missing: wrong-paper") == 1
    capsys.readouterr()
    before = len(decisions(run))
    for args, message in ((("unsure", "W0004"), "a decision at full text other than include, exclude, review, wrong-document"),
                          (("include", "W0003"), "W0003 is without a file"),
                          (("exclude", "W0004", "--code", "not-empirical"), "isn't a code for full text"),
                          (("include", "W0004", "W0099"), "W0099: no such paper")):
        assert decide(run, *args) == 2
        assert message in capsys.readouterr().err, args
    assert lit("screen", run, "decide", "wrong-document", "W0004", "--stage", "abstract") == 2
    assert "a decision other than include, unsure, exclude, review" in capsys.readouterr().err
    assert len(decisions(run)) == before


def test_decide_refuses_a_paper_that_isn_t_at_full_text(tmp_path, capsys):
    run = full(tmp_path, n=6, criteria=ALONE)
    with Store.open(run, "screen") as store:
        judge(store, "W0001", person="exclude:no-towns")
        judge(store, "W0002", person="review")
        store.set_screening({"seed": "ab", "pilot": ["W0004"]})
    file(run, 3, identity="scan")
    change(run, "pilot = 0", "pilot = 1")
    for w, why in (("W0001", "excluded on title and abstract"), ("W0002", "set aside as a review on title and abstract"),
                   ("W0003", f"waiting for a person to settle its file: lit confirm {run} W0003 yes|no"),
                   ("W0004", "not screened on title and abstract yet")):
        capsys.readouterr()
        assert decide(run, "include", w) == 2 and f"{w} is {why}" in capsys.readouterr().err, w
    settings(run, "[settings]", '[settings]\ntypes = ["book"]')
    assert decide(run, "include", "W0005") == 2 and "out of scope by plan.md's settings (type)" in capsys.readouterr().err
    assert [d for d in decisions(run) if d["stage"] == "fulltext"] == []


def test_a_retraction_is_asked_about_at_full_text_once_the_paper_is_included(run, capsys):
    with Store.open(run, "screen") as store:
        rows = store.works()
        rows["W0001"]["retraction"] = "retraction (10.5555/r.1, 2020)"
        store.write_works(rows)
    lit("screen", run, "review")
    assert [(r["why"], r["stage"]) for r in sheet(run)] == [("retracted", "abstract")]
    put(run, "W0001", "include")
    lit("screen", run, "review")
    rows = sheet(run)
    assert [(r["why"], r["stage"]) for r in rows] == [("retracted", "fulltext")]
    assert rows[0]["agents"].startswith("notice: retraction (10.5555/r.1, 2020) | reader: include; quote on design, page 2:")
    fill(run, {"W0001": "include"})
    assert lit("screen", run, "apply") == 0
    assert lit("screen", run, "review") == 0 and sheet(run) == []


# -- the sample at full text, and the second pass ----------------------------------------------------------------------------

def sampled(tmp_path, n=8, size=3, **kw):
    """Papers excluded at full text by a reader and its checker, with `size` of them the sample."""
    run = full(tmp_path, n=n, criteria=FULL.replace("readers = 1", f"readers = 1\nsample_fulltext = {size}\nmax_errors = 1"),
               **kw)
    with Store.open(run, "screen") as store:
        store.set_screening({"seed": "cd" * 16, "pilot": []})
        for i in range(1, n + 1):
            read(store, f"W000{i}", OUT, check="uphold")
    return run, loaded(run, lambda scr: scr.sample("fulltext"))


def says(run) -> str:
    return "\n".join(loaded(run, lambda scr: lit_screen.sample_lines(scr, "<run>", "fulltext")))


def test_the_sample_at_full_text_and_its_error_rate(tmp_path, capsys):
    run, sample = sampled(tmp_path)
    lit("screen", run, "review")
    rows = sheet(run)
    assert [r["paper"] for r in rows] == sorted(sample) and {(r["why"], r["stage"], r["agents"]) for r in rows} == {
        ("sample", "fulltext", "hidden until you decide")}
    assert all(r["file"] and r["seen"].startswith("pdf:") and "D0" not in r["seen"] for r in rows)
    assert says(run) == "3 of the sample's 3 exclusions wait for the user; no error rate until all are judged"
    fill(run, {sample[0]: "include", sample[1]: "exclude:no-towns", sample[2]: "review"})
    capsys.readouterr()
    assert lit("screen", run, "apply") == 0
    out = capsys.readouterr().out
    want = "1 of 3 wrong: 33.3% (95% interval 0.8% to 90.6%), so about 1 to 6 of the 8 exclusions"  # a review isn't included
    assert says(run) == want and f"sample at full text: {want}" in out and "sample: " not in out.replace("sample: 1", "")
    assert decide(run, "include", sample[1]) == 0                                    # on second thought
    out = capsys.readouterr().out
    assert "sample at full text: 2 of 3 wrong" in out
    assert "more than max_errors (1)" in out and f"lit screen {run} batch --stage fulltext --again second-pass" in out
    change(run, "sample_fulltext = 3", "sample_fulltext = 0")
    sync(run)
    assert says(run) == "no sample (sample_fulltext = 0 in criteria.md)"


def test_a_paper_of_the_sample_that_is_the_wrong_document_leaves_it(tmp_path):
    run, sample = sampled(tmp_path)
    assert decide(run, "wrong-document", sample[0]) == 0
    after = loaded(run, lambda scr: scr.sample("fulltext"))
    assert after[:2] == sample[1:] and len(after) == 3 and sample[0] not in after
    assert loaded(run, lambda scr: len(scr.population("fulltext"))) == 7


def views(run) -> dict:
    names = ("status.md", "recall.md", "needs_download.md", "works.csv", "prisma.md", "prisma.json", "prisma.tex",
             "included.csv", "review.csv")
    return {n: (run / n).read_text().split("\n## Time\n")[0] for n in names if (run / n).exists()}


def test_nothing_tells_the_agents_decisions_on_an_unjudged_paper_of_the_sample(tmp_path, capsys):
    """Also when a second pass would bring the paper back, a quote is only nearly the paper's, or the paper is known."""
    run, sample = sampled(tmp_path)
    with Store.open(run, "screen") as store:
        rows = store.works()
        rows[sample[2]]["known"] = "yes"
        store.write_works(rows)
        read(store, sample[0], OUT, check="uphold", quote="near", absent="")
        read(store, sample[1], second="include")
    capsys.readouterr()
    lit("screen", run, "review")
    lit("screen", run, "batch", "--stage", "fulltext", "--count")
    lit("status", run)
    out = capsys.readouterr()
    assert {r["why"] for r in sheet(run)} == {"sample"}
    lines = [x for text in (*views(run).values(), out.out, out.err) for x in text.splitlines()]
    told = ("no-comparison", OK["text"], "second pass", "nearly", "pp. 1-9", "No comparison")
    assert not [x for x in lines if any(w in x for w in sample) and any(t in x for t in told)]


def test_the_second_pass_at_full_text_comes_to_the_user(tmp_path, capsys):
    run, sample = sampled(tmp_path, size=0)
    put(run, "W0001", second="include")
    put(run, "W0002", second="exclude:no-towns")
    lit("screen", run, "review")
    rows = sheet(run)
    assert [(r["why"], r["stage"], r["paper"]) for r in rows] == [("second-pass", "fulltext", "W0001")]
    assert rows[0]["agents"].startswith("a second pass would bring it back | reader: exclude (no-comparison)")
    assert "second pass: include" in rows[0]["agents"]
    fill(run, {"W0001": "include"})
    assert lit("screen", run, "apply") == 0 and full_state(run, "W0001")[:3] == ("include", False, "person")


def test_the_sample_at_full_text_can_change_while_papers_are_still_read(tmp_path, capsys):
    run, _ = sampled(tmp_path)
    with Store.open(run, "screen") as store:
        judge(store, "W0001", "include", "include")
        store.set_retrieval("W0001", "ok (script)")
    file(run, 1, data=b"%PDF another file, not read yet")
    capsys.readouterr()
    lit("screen", run, "review")
    assert "1 paper is still to be read or checked, so the sample at full text can still change" in capsys.readouterr().out
    assert json.loads((run / "screening.json").read_text())["seed"]
