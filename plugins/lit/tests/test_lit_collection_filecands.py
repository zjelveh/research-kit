"""Other files as candidates (collection spec §3.6 point 2, lit 0.7.4): `batch` adds up to 3 other files, F1 to F3,
found by a search of page 1 in the page index for any word of the file's title-like lines; `ingest` takes only
`version` or `part` for one, and accepts it only when the other file is a partner as the file join defines it and the
pair passes with the agent's quotes; when only the title fails on the other file's page, a `version` waits for a
comparison. Files and texts are made by hand (put_text): no poppler, no network."""
import json

import pytest

import lit_collection
import lit_identify
import lit_store
import lit_versions
from collection_kit import coll, events, lit  # noqa: F401 - coll: fixture
from lit_fake import FILLER
from versions_kit import (SOURCES, TITLE, answers, cand, fill_list, folder, page, put, rec, review_rows, state,
                          verdicts, view)

BARE = "\n".join([TITLE, "Kim Quiller", "Town Studies 2019"]) + "\n"        # page 1 with no filler


def bare(title=TITLE, author="Kim Quiller", year=2019, head=()) -> str:
    return "\n".join([*head, title, author, f"Town Studies {year}"]) + "\n"


def routed(coll, name, first=BARE, cands=(), **source) -> str:
    sha = put(coll, name, first, **source)
    lit_identify.route(sha, "agent", cands=list(cands))
    return sha


def opened() -> dict:
    return [b for b in state("batches.jsonl") if b["event"] == "open"][-1]


def quotes(sha, kind="version", candidate="F1", title=TITLE, author="Kim Quiller", year="2019") -> dict:
    return {"file": sha, "answer": kind, "candidate": candidate, "title": title, "author": author, "year": year}


def ingest(*objs, bid="I0001"):
    assert lit("collection", "ingest", answers(*objs, bid=bid)) == 0


def last_said(sha) -> dict:
    return [x for x in state("said.jsonl") if x["sha256"] == sha][-1]


# -- batch ------------------------------------------------------------------------------------------------------------

def test_batch_adds_up_to_three_other_files_best_first(coll, capsys):
    f = routed(coll, "f", cands=[cand("C1", rec("W9001", "Gizmo Pricing in Rural Counties and Towns", "Rob Roe"))])
    best = put(coll, "best", BARE)
    good = [put(coll, f"good {n}", bare(f"Widget Taxes and Hill Counties {n}", "Ann Poe")) for n in (1, 2)]
    weak = [put(coll, f"weak {n}", bare("Studies of Gizmos Far Away", "Ned Foe", 2001)) for n in (1, 2)]
    assert lit("collection", "batch") == 0
    shown = opened()["file_candidates"][f]
    assert [c["cid"] for c in shown] == ["F1", "F2", "F3"]
    assert shown[0]["sha256"] == best and {c["sha256"] for c in shown[1:]} == set(good)
    assert not {c["sha256"] for c in shown} & set(weak)
    assert shown[0]["where"] == f"proj-a, notes/lit/pdfs/{best[:12]}.pdf"
    assert shown[0]["lines"] == f"{TITLE} Kim Quiller Town Studies 2019"
    text = (folder() / "batches" / "I0001.md").read_text(encoding="utf-8")
    assert ("- C1: Rob Roe (2019). Gizmo Pricing in Rural Counties and Towns. Found by a title search.\n"
            f"- F1: a file in the collection (proj-a, notes/lit/pdfs/{best[:12]}.pdf), with these title-like lines on "
            f"page 1: {TITLE} Kim Quiller Town Studies 2019\n- F2: ") in text
    assert opened()["candidates"][f][0]["cid"] == "C1"           # index candidates kept apart


def test_never_the_file_itself_nor_one_in_its_paper_and_page_1_only(coll):
    f = routed(coll, "f")
    follower = put(coll, "follower", BARE)                        # a part of f: in f's paper
    lit_collection.open_collection().append("part", sha256=follower, relation="version", of={"sha256": f},
                                            by="user", answer=f"version of {f}", replaces=[])
    later = put(coll, "later", "Nothing to see on this first page at all\n", rest=(BARE + "\n".join(FILLER),))
    one_word = put(coll, "one word", bare("Ferries of the Northern Lakes", "Ted Loe", 2001, head=("Hill",)))
    assert lit("collection", "batch") == 0
    shown = opened()["file_candidates"][f]
    assert [c["sha256"] for c in shown] == [one_word]               # any word matches, on page 1 only
    assert later not in {c["sha256"] for c in shown}


def test_settled_away_and_excluded_files_aren_t_candidates(coll):
    f = routed(coll, "f")
    c = lit_collection.open_collection()
    gone = put(coll, "gone", BARE)
    c.append("excluded", what=f"sha256:{gone}", why="a duplicate")
    nope = put(coll, "nope", BARE)
    c.append("id", sha256=nope, paper=False, identifiers=[], record=None, by="user", answer="not a paper", replaces=[])
    kept = put(coll, "kept", BARE)
    assert lit("collection", "batch") == 0
    assert [x["sha256"] for x in opened()["file_candidates"][f]] == [kept]


def test_a_sources_file_s_lines_are_searched_only_here(coll, net):
    f = routed(coll, "draft", **SOURCES)
    other = put(coll, "other", BARE)
    assert lit("collection", "batch") == 0
    assert [x["sha256"] for x in opened()["file_candidates"][f]] == [other]
    assert net.requests == []


def test_retry_none_doesn_t_copy_file_candidates(coll):
    """A `none` from a batch under the first brief: --retry-none routes the file with its index candidates only, and
    the next batch adds file candidates afresh."""
    f = put(coll, "f", BARE)
    other = put(coll, "other", BARE)
    own = cand("C1", rec("W9001", "Gizmo Pricing in Rural Counties and Towns", "Rob Roe"))
    lit_identify.route(f, "agent", cands=[own])
    t = lit_store.iso_ms(lit_store._now())
    lit_store.append_jsonl(folder() / "batches.jsonl", {
        "id": "I0001", "event": "open", "time": t, "files": [f], "candidates": {f: [own]},
        "file_candidates": {f: [{"cid": "F1", "sha256": other, "where": "x", "lines": "y"}]}})
    lit_store.append_jsonl(folder() / "batches.jsonl", {"id": "I0001", "event": "close", "time": t, "why": "done"})
    lit_store.append_jsonl(folder() / "said.jsonl", {
        "time": lit_identify.later_than(t), "batch": "I0001", "sha256": f, "answer": "none", "candidate": None,
        "quotes": {"title": None, "author": None, "year": None}, "verdict": "none", "note": "n"})
    assert lit("collection", "batch", "--retry-none") == 0
    line = state("candidates.jsonl")[-1]
    assert line["retry"] is True and line["candidates"] == [own] and "file_candidates" not in line
    assert lit("collection", "batch") == 0
    assert [x["sha256"] for x in opened()["file_candidates"][f]] == [other]


# -- ingest -----------------------------------------------------------------------------------------------------------

def test_paper_naming_a_file_candidate_is_refused(coll):
    f = routed(coll, "f")
    put(coll, "g", BARE)
    assert lit("collection", "batch") == 0
    ingest(quotes(f, "paper"))
    assert verdicts()[f] == "refused: a file candidate takes version or part"
    assert events(coll, "part") == []


def test_a_version_with_the_join_s_conditions_is_accepted_as_a_part(coll, capsys):
    f = routed(coll, "f")
    g = put(coll, "g", bare(year=2016))
    assert lit("collection", "batch") == 0
    capsys.readouterr()
    ingest(quotes(f))
    assert capsys.readouterr().out.splitlines() == [
        "ingest: I0001: 1 accepted (0 papers, 1 version, 0 parts); 0 wait for a search of the agent's reading (lit "
        "collection identify); 0 for the user's list (lit collection review)"]
    [e] = events(coll, "part")
    assert (e["sha256"], e["of"], e["relation"], e["by"]) == (f, {"sha256": g}, "version", "agent")
    assert e["evidence"] == {"title": TITLE, "author": "Kim Quiller", "year": "2019"}
    s = last_said(f)
    assert (s["verdict"], s["candidate"], s["of"]) == ("accepted", "F1", {"sha256": g})
    assert view().files[f].key == f"file:{g}"


def test_an_appendix_answering_page_makes_a_part(coll):
    f = routed(coll, "f", bare(head=("Online Appendix",)))
    g = put(coll, "g", BARE)
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    [e] = events(coll, "part")
    assert (e["sha256"], e["of"], e["relation"]) == (f, {"sha256": g}, "part")


def test_an_appendix_as_the_other_file_is_refused(coll):
    f = routed(coll, "f")
    put(coll, "appendix", bare(head=("Supplementary Materials for",)))
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    assert verdicts()[f] == "refused: the other file is an appendix"


def test_both_appendices_are_refused(coll):
    f = routed(coll, "f", bare(head=("Appendix A",)))
    put(coll, "g", bare(head=("SI Appendix",)))
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    assert verdicts()[f] == "refused: both files are appendices"


def test_a_public_file_is_never_made_a_version_of_a_sources_file(coll):
    f = routed(coll, "f")
    put(coll, "draft", BARE, **SOURCES)
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    assert verdicts()[f] == ("refused: the other file is in a private sources folder; a public file isn't made its "
                             "version")


def test_a_quoted_title_inside_a_line_of_the_answering_page_is_refused(coll):
    f = routed(coll, "f", "\n".join([f"Notes on {TITLE} and more", "Kim Quiller", "Town Studies 2019"]) + "\n")
    put(coll, "g", BARE)
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    assert verdicts()[f] == "refused: the quoted title doesn't stand on lines of its own on the file's first page"


def test_the_title_not_on_the_other_page_a_version_waits_for_a_comparison_a_part_is_refused(coll):
    f = routed(coll, "f")
    g = put(coll, "g", bare("Town Budgets and Widget Taxes in Hill Counties"))
    h = routed(coll, "h")
    assert lit("collection", "batch") == 0
    cid = {c["sha256"]: c["cid"] for c in opened()["file_candidates"][h]}
    ingest(quotes(f, candidate={c["sha256"]: c["cid"] for c in opened()["file_candidates"][f]}[g]),
           quotes(h, "part", candidate=cid[g]))
    s = last_said(f)
    assert (s["verdict"], s["compare"]) == ("version, to compare", {"sha256": g})
    assert verdicts()[h] == "refused: the quoted title doesn't stand on the other file's first page"
    assert events(coll, "part") == []


def test_the_surname_missing_on_the_other_page_is_refused(coll):
    f = routed(coll, "f")
    put(coll, "g", bare(author="Rob Roe"))
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    assert verdicts()[f] == "refused: the quoted author isn't on the other file's first page"


def test_an_institution_as_the_quoted_author_is_refused(coll):
    f = routed(coll, "f", bare(author="Town Widget Council"))
    put(coll, "g", bare(author="Town Widget Council"))
    assert lit("collection", "batch") == 0
    ingest(quotes(f, author="Town Widget Council"))
    assert verdicts()[f] == ("refused: the quoted author gives no surname (an institution, a placeholder or a name of "
                             "one word)")


BUSY = "the other file waits for a search of its agent's reading or for a comparison"


@pytest.mark.parametrize("how,why", [
    ("loop", "the other file's version link broke"),
    ("not a paper", "the other file is settled as a part, a conflict or not a paper"),
    ("unapplied", "the other file's row on the user's list has an answer not applied yet"),
    ("a search", BUSY),
    ("a comparison", BUSY),
    ("an open comparison batch", BUSY),
])
def test_the_other_file_must_be_a_partner(coll, how, why):
    f = routed(coll, "f")
    g = put(coll, "g", BARE)
    assert lit("collection", "batch") == 0
    c = lit_collection.open_collection()
    if how == "loop":
        x = put(coll, "x", bare("Ferries of the Northern Lakes", "Ted Loe"))
        c.append("part", sha256=g, relation="version", of={"sha256": x}, by="agent", replaces=[], evidence={})
        c.append("part", sha256=x, relation="version", of={"sha256": g}, by="agent", replaces=[], evidence={})
    elif how == "not a paper":
        c.append("id", sha256=g, paper=False, identifiers=[], record=None, by="user", answer="not a paper",
                 replaces=[])
    elif how == "unapplied":
        lit_identify.route(g, "user", "scan")
        assert lit("collection", "review") == 0
        fill_list({g: "not a paper"})
    elif how == "a search":
        lit_store.append_jsonl(folder() / "said.jsonl", {
            "time": lit_identify.later_than(None), "batch": "I0000", "sha256": g, "answer": "none", "candidate": None,
            "quotes": {"title": TITLE, "author": "Kim Quiller", "year": "2019"}, "verdict": "none, read", "note": ""})
    else:
        lit_identify.route(g, "compare", compare={"record": rec("W9001")}, text="x " * 50, source="s")
        if how == "an open comparison batch":
            lit_store.append_jsonl(folder() / "batches.jsonl", {
                "id": "V0001", "event": "open", "kind": "compare", "time": lit_identify.later_than(None),
                "files": [g], "compare": {}})
            lit_identify.route(g, "user", "scan")       # a late word: in the open comparison batch, still busy
    ingest(quotes(f))
    assert verdicts()[f] == f"refused: {why}"


@pytest.mark.parametrize("how", ["waits for an agent", "in an open identification batch",
                                 "a late reading in an open identification batch"])
def test_a_partner_waiting_for_an_agent_is_no_hindrance_to_an_answer(coll, how):
    """I3 (the code review, 2026-12-22): for an answer naming a file candidate, a partner that waits for an agent, or
    sits in an open identification batch (the same batch too), isn't busy; the part chain and the cut handle what
    follows."""
    f = routed(coll, "f")
    g = put(coll, "g", BARE)
    if how == "waits for an agent":
        assert lit("collection", "batch") == 0
        lit_identify.route(g, "agent")
    else:
        lit_identify.route(g, "agent")
        assert lit("collection", "batch") == 0               # f and g in one batch
        if how.startswith("a late reading"):                # a late answer to an abandoned batch: g still in this one
            lit_store.append_jsonl(folder() / "said.jsonl", {
                "time": lit_identify.later_than(None), "batch": "I0000", "sha256": g, "answer": "none",
                "candidate": None, "quotes": {"title": TITLE, "author": "Kim Quiller", "year": "2019"},
                "verdict": "none, read", "note": ""})
    cid = {c["sha256"]: c["cid"] for c in opened()["file_candidates"][f]}[g]
    ingest(quotes(f, candidate=cid))
    assert verdicts()[f] == "accepted"
    assert [(e["sha256"], e["of"]) for e in events(coll, "part")] == [(f, {"sha256": g})]


def test_a_file_made_a_part_in_the_same_ingest_is_no_partner(coll, capsys):
    """S7: three files in one batch; a is accepted as a version of b, so c's answer naming a is refused (a is a part
    now), and `--again` refuses it too: no chain c -> a -> b."""
    a, b, c = routed(coll, "aaa"), routed(coll, "bbb", bare(year=2018)), routed(coll, "ccc", bare(year=2017))
    assert lit("collection", "batch") == 0
    fc = opened()["file_candidates"]
    cid = {s: {x["sha256"]: x["cid"] for x in fc[s]} for s in (a, b, c)}
    ingest(quotes(a, candidate=cid[a][b]), quotes(c, candidate=cid[c][a], year="2017"),
           {"batch": opened()["id"], "status": "done", "files": 2})         # b unanswered, the batch closed
    v = verdicts()
    assert v[a] == "accepted"
    assert v[c] == "refused: the other file is settled as a part, a conflict or not a paper"
    capsys.readouterr()
    assert lit("collection", "ingest", "--again") == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("ingest --again: 1 judged again: 0 accepted")
    assert [(e["sha256"], e["of"]["sha256"]) for e in events(coll, "part")] == [(a, b)]


def test_the_other_file_s_agent_said_it_isn_t_this_file_s_paper(coll):
    """S2, for an answer naming a file candidate: the other file's agent, shown this file as a candidate, answered
    `none`: refused."""
    f = put(coll, "f", BARE)
    g = put(coll, "g", BARE)
    lit_identify.route(g, "agent", cands=[])
    assert lit("collection", "batch") == 0                      # g's batch lists f as a file candidate
    ingest({"file": g, "answer": "none", "candidate": None, "note": "not that one"})
    lit_identify.route(f, "agent", cands=[])
    assert lit("collection", "batch") == 0
    cid = {c["sha256"]: c["cid"] for c in opened()["file_candidates"][f]}[g]
    ingest(quotes(f, candidate=cid), bid=opened()["id"])
    assert verdicts()[f] == "refused: the other file's agent said it isn't this file's paper"


def test_a_malformed_list_blocks_no_command_that_doesn_t_need_it(coll, capsys):
    """M2: the user's list is read only for the check of answers not applied: a list saved badly doesn't stop
    `batch`, an `ingest` with no answer naming a file candidate, or an `identify` with no file to join."""
    from versions_kit import list_path
    f = routed(coll, "f", cands=[cand("C1", rec("W9001", "Gizmo Pricing in Rural Counties and Towns", "Rob Roe"))])
    list_path().parent.mkdir(parents=True, exist_ok=True)
    list_path().write_text("not a list at all\n", encoding="utf-8")
    assert lit("collection", "batch") == 0
    ingest({"file": f, "answer": "not-a-paper", "candidate": None, "note": "a form"})
    assert verdicts()[f] == "not a paper"
    assert lit("collection", "identify") == 0


def test_a_refusal_when_the_chain_reaches_the_file(coll):
    f = routed(coll, "f")
    g = put(coll, "g", BARE)
    assert lit("collection", "batch") == 0
    lit_collection.open_collection().append("part", sha256=g, relation="version", of={"sha256": f}, by="user",
                                            answer=f"version of {f}", replaces=[])
    ingest(quotes(f))
    assert verdicts()[f] == "refused: the other file is already a version of this one"
    assert lit("collection", "review") == 0
    assert review_rows()[f]["agent"].startswith("F1, refused: the other file is already a version of this one")


def test_the_list_names_the_file_candidate_an_answer_named(coll):
    f = routed(coll, "f", cands=[cand("C1", rec("W9001", "Gizmo Pricing in Rural Counties and Towns", "Rob Roe",
                                                doi="10.5555/g.1"))])
    g = put(coll, "g", bare(author="Rob Roe"))
    assert lit("collection", "batch") == 0
    ingest(quotes(f))
    assert lit("collection", "review") == 0
    row = review_rows()[f]
    assert row["candidates"] == (f"C1: Roe 2019, Gizmo Pricing in Rural Counties and Towns, doi:10.5555/g.1 | "
                                 f"F1: a file ({g[:12]}, proj-a, notes/lit/pdfs/{g[:12]}.pdf)")
    assert json.dumps(row)                                         # a plain row


def test_the_quotes_must_pass_the_page_tests_on_the_answering_page(coll):
    f = routed(coll, "f")
    put(coll, "g", BARE)
    assert lit("collection", "batch") == 0
    ingest(quotes(f, year="2014"))
    assert verdicts()[f] == "refused: the year quote isn't on page 1"


@pytest.mark.parametrize("g_first", [True, False])
def test_an_answer_naming_a_file_waits_for_that_file_s_answer_in_the_same_batch(coll, g_first):
    """Re-check of the review fixes (2026-12-22): a file-candidate answer is judged after the batch's other answers,
    so the other file's `none`, given with this file among its candidates, refuses it, whatever the answers' order."""
    f = routed(coll, "fff")
    g = routed(coll, "ggg", bare(year=2018))
    assert lit("collection", "batch") == 0
    fc = opened()["file_candidates"]
    assert any(c["sha256"] == f for c in fc[g])
    cid = {c["sha256"]: c["cid"] for c in fc[f]}[g]
    a_f = quotes(f, candidate=cid)
    a_g = {"file": g, "answer": "none", "candidate": None, "note": "f is a different paper",
           "title": TITLE, "author": "Kim Quiller", "year": "2018"}
    ingest(*((a_g, a_f) if g_first else (a_f, a_g)))
    assert verdicts()[f].startswith("refused: ")
    assert events(coll, "part") == []


def test_two_copies_that_both_named_the_paper_s_record_join(coll, capsys):
    """Re-check (2026-12-22): copies f and g, each the other's file candidate, both answer `paper C1`; g's answer
    stands, f's is refused on its year. Naming the record while only the other file was shown says nothing against
    it, so identify joins f to g's paper."""
    r = rec("W9001", TITLE, "Kim Quiller", 2019, doi="10.5555/p.1")
    g = put(coll, "article", page(year=2019))
    f = put(coll, "copy", page(year=2019, head=("Working paper",)))
    for s in (g, f):
        lit_identify.route(s, "agent", cands=[cand("C1", r)])
    assert lit("collection", "batch") == 0
    b = opened()
    assert any(c["sha256"] == f for c in b["file_candidates"][g])
    ingest({"file": g, "answer": "paper", "candidate": "C1", "title": TITLE, "author": "Kim Quiller", "year": "2019"},
           {"file": f, "answer": "paper", "candidate": "C1", "title": TITLE, "author": "Kim Quiller", "year": "2015"},
           bid=b["id"])
    assert verdicts()[g] == "accepted" and verdicts()[f].startswith("refused: ")
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    assert "identify: 1 file joined" in capsys.readouterr().out
    v = view()
    assert v.files[f].key == v.files[g].key == "doi:10.5555/p.1"


def test_a_version_answer_whose_other_page_adds_a_subtitle_waits_for_a_comparison(coll):
    """The re-check (2026-12-22): when everything but the lines between the title and the author holds on the other
    file's first page (it adds a subtitle line), a `version` answer naming it waits for a comparison."""
    f = routed(coll, "fff")
    g = routed(coll, "ggg", "\n".join([TITLE, "A Replication in Coastal Counties", "Kim Quiller",
                                        "Town Studies 2018"]) + "\n")
    assert lit("collection", "batch") == 0
    cid = {c["sha256"]: c["cid"] for c in opened()["file_candidates"][f]}[g]
    ingest(quotes(f, candidate=cid))
    assert verdicts()[f] == lit_versions.TO_COMPARE


def test_a_file_made_a_version_of_a_record_in_the_same_ingest_is_no_partner(coll):
    """The re-check (2026-12-22): b's `version` of a record is accepted earlier in the same ingest, so a's answer
    naming b is refused (b is a part now), as for a part naming a file (S7)."""
    r = rec("W9001", TITLE, "Kim Quiller", 2018, doi="10.5555/p.1")
    b = put(coll, "bbb", bare(year=2018))
    a = put(coll, "aaa", BARE)
    lit_identify.route(b, "agent", cands=[cand("C1", r)])
    lit_identify.route(a, "agent", cands=[])
    assert lit("collection", "batch") == 0
    bl = opened()
    cid = {c["sha256"]: c["cid"] for c in bl["file_candidates"][a]}[b]
    ingest({"file": b, "answer": "version", "candidate": "C1", "title": TITLE, "author": "Kim Quiller",
            "year": "2018"}, quotes(a, candidate=cid), bid=bl["id"])
    assert verdicts()[b] == "accepted"
    assert verdicts()[a] == "refused: the other file is settled as a part, a conflict or not a paper"
