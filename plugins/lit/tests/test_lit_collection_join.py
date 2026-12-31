"""The file join (collection spec §3.6 point 1, lit 0.7.4): `identify`, after its other steps, joins two files of one
paper, found by a phrase search of a file's own title on page 1 of the page index, when both first pages print that
title on lines of their own and the same first author, neither opens as a notice or an answer, no refusal and no
agent's comparison stands between them; an appendix is the `part` of the other; a file with identified partners
names one of them, files with only unidentified partners name their group's root. Files and texts are made by hand
(put_text); there is no network, so no file here may wait for identify's first step."""
from datetime import datetime, timedelta, timezone

import pytest

import lit_collection
import lit_identify
import lit_store
from collection_kit import A, coll, events, lit, own_id  # noqa: F401 - coll: fixture
from lit_fake import FILLER
from versions_kit import SOURCES, TITLE, page, put, rec, review_rows, state, view

T0 = datetime.now(timezone.utc) + timedelta(days=1)       # after every event the test writes
RULE = "the same title and first author on both first pages"
_tick = iter(range(1, 100000))


def at() -> str:
    return lit_store.iso_ms(T0 + timedelta(seconds=next(_tick)))


def answered(sha, title=TITLE, author="Kim Quiller", year="2019", answer="paper",
             verdict="refused: the quoted year isn't the candidate's", bid="I0001") -> None:
    """A file routed to agents and answered, its answer refused: its latest word is on the user's list, and its own
    title and first author are the answer's quotes."""
    lit_identify.folder().mkdir(parents=True, exist_ok=True)
    lit_store.append_jsonl(lit_identify.folder() / "candidates.jsonl",
                           {"time": at(), "sha256": sha, "route": "agent", "candidates": []})
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
        "time": at(), "batch": bid, "sha256": sha, "answer": answer, "candidate": "C1",
        "quotes": {"title": title, "author": author, "year": year}, "verdict": verdict, "note": ""})


def identified(coll, sha, record) -> None:
    from lit_collection_papers import identifiers
    lit_collection.open_collection().append("id", sha256=sha, paper=True, identifiers=identifiers(record["fields"]),
                                            record=record, by="agent", evidence={}, replaces=[])


def copy(coll, name, first=None, **source) -> str:
    sha = put(coll, name, first, **source)
    answered(sha)
    return sha


def parts(coll) -> list:
    return [(e["sha256"], e["of"], e["relation"], e["by"]) for e in events(coll, "part")]


def joined_line(out) -> list:
    return [x for x in out.splitlines() if "joined to another file" in x]


def test_two_unidentified_files_of_one_paper_join_and_a_sources_file_names_the_public_one(coll, capsys):
    public = copy(coll, "public", page(year=2019))
    private = copy(coll, "private", page(year=2022), **SOURCES)       # years three apart join: no year test
    capsys.readouterr()
    assert lit("collection", "identify") == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["identify: 0 files: 0 settled by the automatic test, 0 for agents (lit collection batch --count), "
                   "0 for the user's list (lit collection review)",
                   "identify: 1 file joined to another file of the same paper (1 version, 0 parts)"]
    [e] = events(coll, "part")
    assert (e["sha256"], e["of"], e["relation"], e["by"], e["rule"]) == (
        private, {"sha256": public}, "version", "auto", RULE)
    assert e["evidence"] == {"title": TITLE, "author": "quiller"} and e["replaces"] == []
    v = view()
    assert v.files[private].state == "part" and v.files[private].key == f"file:{public}"
    before = events(coll)
    assert lit("collection", "identify") == 0                     # a second identify writes nothing new
    assert events(coll) == before and joined_line(capsys.readouterr().out) == []


def test_the_root_of_a_group_is_the_smallest_public_file(coll, capsys):
    shas = sorted(copy(coll, n) for n in ("one", "two", "three"))
    assert lit("collection", "identify") == 0
    assert joined_line(capsys.readouterr().out) == [
        "identify: 2 files joined to another file of the same paper (2 versions, 0 parts)"]
    assert sorted(parts(coll)) == [(s, {"sha256": shas[0]}, "version", "auto") for s in shas[1:]]


def test_an_unidentified_file_joins_an_identified_one_and_follows_it(coll, capsys):
    first = put(coll, "article", page())
    r = rec("W9001", doi="10.5555/w.1")
    identified(coll, first, r)
    copy_ = copy(coll, "copy", page(year=2017))
    assert lit("collection", "identify") == 0
    assert parts(coll) == [(copy_, {"sha256": first}, "version", "auto")]
    assert view().files[copy_].key == "doi:10.5555/w.1"
    third = copy(coll, "third", page(year=2016))                  # a third copy joins too
    assert lit("collection", "identify") == 0
    assert (third, {"sha256": first}, "version", "auto") in parts(coll)
    again = rec("W9002", doi="10.5555/w.2")                       # identified again: the copies follow it
    lit_collection.open_collection().append(
        "id", sha256=first, paper=True, identifiers=["doi:10.5555/w.2", "openalex:W9002"], record=again, by="user",
        answer="10.5555/w.2", replaces=[e["id"] for e in events(coll, "id")])
    v = view()
    assert v.files[copy_].key == v.files[third].key == "doi:10.5555/w.2"


def test_an_identified_partner_is_taken_before_groups(coll):
    a = copy(coll, "a")
    b = copy(coll, "b")
    known = put(coll, "known")
    identified(coll, known, rec("W9001", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert sorted(parts(coll)) == sorted([(a, {"sha256": known}, "version", "auto"),
                                          (b, {"sha256": known}, "version", "auto")])


def test_partners_in_two_identified_papers_no_join(coll):
    f = copy(coll, "f")
    for n, name in enumerate(("one", "two"), 1):
        sha = put(coll, name)
        identified(coll, sha, rec(f"W900{n}", doi=f"10.5555/w.{n}"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == [] and view().files[f].state == "unidentified"


FULL = "Widget Taxes and Town Budgets: Evidence from Hill Counties"
TWO_LINES = ("Widget Taxes and Town Budgets:", "Evidence from Hill Counties")


def lines_page(*title_lines, author="Kim Quiller", year=2019) -> str:
    return "\n".join([*title_lines, author, f"Town Studies {year}", *FILLER]) + "\n"


def test_an_index_title_without_the_file_s_subtitle_doesn_t_join(coll):
    """Both pages print the title and its subtitle on two lines, so the file's quoted title stands on both; the other
    file is identified by an index record whose title drops the subtitle: not the same words, no join."""
    f = copy(coll, "f", lines_page(*TWO_LINES))
    answered(f, title=FULL)
    g = put(coll, "g", lines_page(*TWO_LINES))
    identified(coll, g, rec("W9001", "Widget Taxes and Town Budgets", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_revisited_on_a_line_of_its_own_doesn_t_join(coll):
    f = copy(coll, "f")
    g = put(coll, "g", lines_page(TITLE, "Revisited"))
    answered(g, title=f"{TITLE} Revisited")
    assert lit("collection", "identify") == 0
    assert parts(coll) == [] and view().files[f].state == view().files[g].state == "unidentified"


def test_the_same_title_with_the_first_authors_in_another_order_doesn_t_join(coll):
    f = copy(coll, "f", page(author="Kim Quiller and Rob Roe"))
    g = put(coll, "g", page(author="Rob Roe and Kim Quiller"))
    answered(g, author="Rob Roe")
    assert lit("collection", "identify") == 0
    assert parts(coll) == [] and view().files[f].state == "unidentified"


@pytest.mark.parametrize("good,bad", [("f", "g"), ("f2", "g2")], ids=["the bad page's SHA-256 first",
                                                                     "the good page's first"])
def test_a_title_found_only_inside_a_longer_line_doesn_t_join(coll, good, bad):
    copy(coll, good)
    g = put(coll, bad, "\n".join([f"Notes on {TITLE} and more", "Kim Quiller", "Town Studies 2019", *FILLER]))
    answered(g)                         # its agent quoted the title, which stands on no line of its own there
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_an_identified_partner_whose_first_page_lacks_the_surname_doesn_t_join(coll):
    copy(coll, "f")
    g = put(coll, "g", page(author="Rob Roe"))
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))           # its record names Kim Quiller first
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


NOTICE_HEAD = ("Reply to the Discussants", "Town Studies Quarterly")      # not next to the title


def test_an_identified_partner_that_opens_as_a_reply_doesn_t_join(coll):
    copy(coll, "f")
    g = put(coll, "g", page(head=NOTICE_HEAD))
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_a_reply_with_an_identified_partner_doesn_t_join(coll):
    copy(coll, "f", page(head=NOTICE_HEAD))
    g = put(coll, "g")
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


@pytest.mark.parametrize("how", ["excluded", "busy", "not a paper said"])
def test_an_identified_partner_excluded_busy_or_said_not_a_paper_is_no_partner(coll, how):
    copy(coll, "f")
    g = put(coll, "g")
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    if how == "excluded":
        lit_collection.open_collection().append("excluded", what=f"sha256:{g}", why="a duplicate")
    elif how == "busy":
        lit_store.append_jsonl(lit_identify.folder() / "batches.jsonl", {
            "id": "I0002", "event": "open", "time": at(), "files": [g], "candidates": {g: []}, "brief": 2})
    else:
        answered(g, answer="not-a-paper", verdict="not a paper")
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_a_page_that_opens_as_a_reply_doesn_t_join(coll):
    copy(coll, "f")
    copy(coll, "reply", page(head=("Reply to the Discussants",)))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_guideline_editions_quoted_with_an_institution_don_t_join(coll):
    title = "Recommendations for the Conduct of Widget Studies"
    for n, author in enumerate(("International Committee of Widget Journal Editors", "ICWJE")):
        sha = put(coll, f"edition {n}", page(title, author))
        answered(sha, title=title, author=author)
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


@pytest.mark.parametrize("heading", ["Online Appendix", "Supplementary Materials for", "SI Appendix", "S1 Appendix",
                                     "Online Appendix to", "Online Appendix to the Widget Tax Study", "Appendix B",
                                     "Supporting Information"])
def test_an_appendix_heading_joins_as_a_part(coll, heading):
    paper = copy(coll, "paper")
    appendix = copy(coll, "appendix", page(head=(heading,)))
    assert lit("collection", "identify") == 0
    assert parts(coll) == [(appendix, {"sha256": paper}, "part", "auto")]


def test_a_title_that_starts_with_an_appendix_word_doesn_t_make_an_appendix(coll):
    title = "Supplemental Nutrition Assistance Program and Town Budgets"
    shas = sorted(put(coll, n, page(title)) for n in ("x", "y"))
    for sha in shas:
        answered(sha, title=title)
    assert lit("collection", "identify") == 0
    assert parts(coll) == [(shas[1], {"sha256": shas[0]}, "version", "auto")]


def test_two_appendix_pages_don_t_join(coll):
    copy(coll, "x", page(head=("Online Appendix",)))
    copy(coll, "y", page(head=("Appendix A",)))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_a_group_member_failing_with_the_root_doesn_t_join(coll):
    """Three copies of one paper, all unidentified: an agent compared one member with the root and answered
    `different`, so that member fails with the root, and the group doesn't join."""
    shas = sorted(copy(coll, n) for n in ("one", "two", "three"))
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
        "time": at(), "batch": "V0001", "sha256": shas[2], "answer": "different", "candidate": "F1",
        "of": {"sha256": shas[0]}, "pairs": [], "verdict": "compared: different", "note": "two studies"})
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_a_pair_an_agent_compared_as_different_doesn_t_join(coll):
    f, g = sorted([copy(coll, "f"), copy(coll, "g")])
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
        "time": at(), "batch": "V0001", "sha256": f, "answer": "unsure", "candidate": "F1", "of": {"sha256": g},
        "pairs": [], "verdict": "compared: unsure", "note": "can't tell"})
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_a_partner_whose_paper_holds_an_identifier_the_user_refused_for_the_file(coll):
    r = rec("W9001", doi="10.5555/w.1")
    f = put(coll, "f")
    g = put(coll, "g")
    identified(coll, g, r)
    c = lit_collection.open_collection()
    run = "notes/lit/searches/run"
    c.append("paper", project=A, run=run, lit_id="W0001", records=[r], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=f, withdraws=[], **{"from": {"project": A, "run": run, "lit_id": "W0001",
                                                                    "line": "t r"}})
    answered(f)                         # routed and answered after the person's no
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_busy_settled_and_unapplied_files_are_untouched(coll):
    """A file in an open batch, one waiting for an agent, a not-a-paper file and a file whose list row has an answer
    not applied are neither joined nor partners."""
    from versions_kit import fill_list
    base = copy(coll, "base")
    busy = copy(coll, "busy")
    lit_store.append_jsonl(lit_identify.folder() / "batches.jsonl", {
        "id": "I0002", "event": "open", "time": at(), "files": [busy], "candidates": {busy: []}, "brief": 2})
    nap = put(coll, "nap")
    answered(nap, answer="not-a-paper", verdict="not a paper")
    waiting = put(coll, "waiting")
    answered(waiting)
    lit_identify.route(waiting, "agent", after=at())
    assert lit("collection", "identify") == 0
    assert parts(coll) == []
    listed = copy(coll, "listed")
    assert lit("collection", "review") == 0
    fill_list({listed: "not a paper"})
    assert lit("collection", "identify") == 0
    assert parts(coll) == []
    assert base in review_rows()


def test_a_file_settled_by_the_user_is_untouched(coll):
    copy(coll, "f")
    g = copy(coll, "g")
    nope = lit_collection.open_collection()
    nope.append("id", sha256=g, paper=False, identifiers=[], record=None, by="user", answer="not a paper",
                replaces=[])
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_another_computer_s_file_is_not_written_for(coll, monkeypatch, tmp_path):
    """A file owned by another computer has no own title here (its agents' quotes are that computer's), and is
    never written a part from here."""
    import os

    from collection_kit import computer, host
    own_id("c-0000000b")
    mine = copy(coll, "mine")
    theirs = put(coll, "theirs")
    here = os.environ["LIT_STATE_DIR"], os.environ["LIT_CACHE_DIR"]
    computer(monkeypatch, tmp_path, "host-c")
    own_id("c-00000001", "host-c")
    lit_collection.open_collection().append("claim", sha256s=[theirs])
    monkeypatch.setenv("LIT_STATE_DIR", here[0])
    monkeypatch.setenv("LIT_CACHE_DIR", here[1])
    host(monkeypatch, "host-a")
    answered(theirs)                    # quotes this computer holds for a file it no longer owns
    assert view().files[theirs].owner == "c-00000001"
    assert lit("collection", "identify") == 0
    assert parts(coll) == [] and view().files[mine].state == "unidentified"


def test_a_loop_member_and_a_cut_part_are_untouched_by_the_join(coll):
    a, b = sorted([copy(coll, "a"), copy(coll, "b")])
    c = lit_collection.open_collection()
    for x, y in ((a, b), (b, a)):
        c.append("part", sha256=x, relation="version", of={"sha256": y}, by="agent", replaces=[], evidence={})
    third = copy(coll, "third")
    before = len(events(coll, "part"))
    assert lit("collection", "identify") == 0
    assert len(events(coll, "part")) == before and view().files[third].state == "unidentified"


def test_a_comparison_line_and_a_routing_to_compare_keep_a_file_busy(coll):
    f = copy(coll, "f")
    g = copy(coll, "g")
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
        "time": at(), "batch": "I0001", "sha256": g, "answer": "version", "candidate": "C1",
        "quotes": {"title": TITLE, "author": "Kim Quiller", "year": "2019"}, "verdict": "version, to compare",
        "compare": {"record": rec("W9001", "Another Title for the Widget Study")}, "note": ""})
    lit_store.append_jsonl(lit_identify.folder() / "candidates.jsonl", {
        "time": at(), "sha256": g, "route": "compare", "candidates": [], "text": "x " * 50,
        "source": "the abstract in the candidate's record", "compare": {"record": rec("W9001", "Another")}})
    assert lit("collection", "identify") == 0
    assert parts(coll) == [] and view().files[f].state == "unidentified"
    assert state("candidates.jsonl")[-1]["route"] == "compare"


# -- after the code review (2026-12-22) -------------------------------------------------------------------------------

def batch_line(bid, sha, cands=(), fcands=()) -> None:
    """An identification batch that listed these candidates for the file, closed."""
    lit_identify.folder().mkdir(parents=True, exist_ok=True)
    lit_store.append_jsonl(lit_identify.folder() / "batches.jsonl", {
        "id": bid, "event": "open", "time": at(), "files": [sha], "candidates": {sha: list(cands)},
        "file_candidates": {sha: list(fcands)}, "brief": 2})
    lit_store.append_jsonl(lit_identify.folder() / "batches.jsonl", {"id": bid, "event": "close", "time": at(),
                                                                       "why": "answered"})


@pytest.mark.parametrize("answer", ["none", "another candidate", "none to a file candidate"])
def test_no_join_into_a_paper_the_agent_said_the_file_isn_t(coll, answer):
    """S2: the file's agent was shown the partner's paper (or the partner itself, as F1) and answered `none`, or named
    another candidate: the join doesn't put the file into that paper."""
    from versions_kit import cand
    r = rec("W9001", doi="10.5555/p.1")
    g = put(coll, "article", page(year=2019))
    identified(coll, g, r)
    f = put(coll, "brief", page(year=2024))
    other = cand("C2", rec("W9002", "Gizmo Pricing in Rural Counties and Towns", "Rob Roe", doi="10.5555/q.2"))
    shown = [cand("C1", rec("W9001", doi="10.5555/p.1", source="crossref")), other]
    fcands = [{"cid": "F1", "sha256": g, "where": "x", "lines": TITLE}] if answer.endswith("file candidate") else []
    batch_line("I0003", f, [] if fcands else shown, fcands)
    kind, cid, verdict = {"none": ("none", None, "none"), "none to a file candidate": ("none", None, "none"),
                          "another candidate": ("paper", "C2",
                                                "refused: the quoted title isn't the candidate's")}[answer]
    answered(f, year="2024", answer=kind, verdict=verdict, bid="I0003")
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {**state("said.jsonl")[-1], "candidate": cid,
                                                                  "time": at()})
    assert lit("collection", "identify") == 0
    assert parts(coll) == [] and view().files[f].state == "unidentified"


@pytest.mark.parametrize("named", ["C1", "F1"])
def test_an_answer_naming_the_partner_s_paper_doesn_t_block_the_join(coll, named):
    """The file's agent named the partner's paper (C1), or the partner itself (F1), and its answer was refused: the
    agent didn't say the file isn't that paper, so the join goes on."""
    from versions_kit import cand
    r = rec("W9001", doi="10.5555/p.1")
    g = put(coll, "article", page(year=2019))
    identified(coll, g, r)
    f = put(coll, "copy", page(year=2017))
    batch_line("I0003", f, [cand("C1", r)], [{"cid": "F1", "sha256": g, "where": "x", "lines": TITLE}])
    answered(f, year="2017", answer="paper" if named == "C1" else "version", bid="I0003")    # refused
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {**state("said.jsonl")[-1], "candidate": named,
                                                                  "time": at()})
    assert lit("collection", "identify") == 0
    assert parts(coll) == [(f, {"sha256": g}, "version", "auto")]


SUB_A, SUB_B = "Evidence from Hill Counties", "A Replication in Coastal Counties"
MAIN = "Widget Taxes and Town Budgets"


@pytest.mark.parametrize("second", [(SUB_B,), ("Revisited",), ("A Comment",), ("New Evidence",), ()],
                         ids=["another subtitle", "revisited", "a comment", "new evidence", "no subtitle"])
def test_two_pages_join_only_when_their_title_lines_down_to_the_author_hold_the_same_words(coll, second):
    """S3, M9: the same author's two papers whose agents quoted only the main title: on both pages the lines from the
    title's first line down to the line with the surname must hold the same words, so a subtitle or a continuation
    line on one page that the other lacks (or prints otherwise) fails the pair."""
    a = put(coll, "first", lines_page(MAIN, SUB_A, year=2016))
    b = put(coll, "second", lines_page(MAIN, *second, year=2023))
    answered(a, title=MAIN)
    answered(b, title=MAIN)
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_the_same_title_lines_on_both_pages_join(coll):
    a = put(coll, "first", lines_page(MAIN, SUB_A, year=2016))
    b = put(coll, "second", lines_page(MAIN, SUB_A, year=2019))
    answered(a, title=MAIN)
    answered(b, title=MAIN)
    assert lit("collection", "identify") == 0
    assert len(parts(coll)) == 1


def test_a_letter_mark_glued_to_the_surname_doesn_t_count_for_the_join(coll):
    """The pair's author test takes glued digits only: "Quillera," on the other page isn't Quiller."""
    copy(coll, "f")
    g = put(coll, "g", page(author="Kim Quillera, Rob Roe"))
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []
    h = put(coll, "h", page(author="Kim Quiller1, Rob Roe"))      # digits count
    identified(coll, h, rec("W9002", doi="10.5555/w.2"))
    assert lit("collection", "identify") == 0
    assert parts(coll)[0][1] == {"sha256": h}


@pytest.mark.parametrize("author", ["ICWJE", "Quiller"])
def test_a_quoted_author_of_one_word_gives_no_surname(coll, author):
    """M10: an author quoted as one word on both pages (an acronym, as for two editions of a guideline, or a family
    name alone) gives no surname: no join."""
    title = "Recommendations for the Conduct of Widget Studies"
    for n in (1, 2):
        sha = put(coll, f"edition {n}", page(title, author, 2010 + n))
        answered(sha, title=title, author=author)
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


@pytest.mark.parametrize("quoted,theirs,joins", [("Kim Quiller", "Quiller", True), ("Kim Quiller", "QUILLER", False),
                                                ("Supreme Court", "Supreme Court", False)],
                         ids=["a family name alone", "one token in capitals", "a court"])
def test_a_record_s_author_given_as_a_family_name_alone_is_a_person(coll, quoted, theirs, joins):
    """M10: a record's first author given as a family name alone is a person whose surname is that name; one token in
    capitals (an acronym) gives none; and a court, the United States or a state (lit_match.court_or_state) is an
    institution, giving none, quoted or in a record."""
    f = put(coll, "f", page(author=quoted))
    answered(f, author=quoted)
    g = put(coll, "g", page(author=quoted))
    identified(coll, g, rec("W9001", author=theirs, doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert bool(parts(coll)) is joins


def test_a_partner_compared_through_a_record_of_its_paper_doesn_t_join(coll):
    """An agent compared the file with a record of the partner's paper and answered `different`: no join."""
    f = copy(coll, "f")
    g = put(coll, "g")
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
        "time": at(), "batch": "V0001", "sha256": f, "answer": "different", "candidate": "C1",
        "of": {"identifiers": ["doi:10.5555/w.1"]}, "pairs": [], "verdict": "compared: different", "note": "two"})
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_a_partner_waiting_for_a_search_of_its_reading_is_busy(coll):
    copy(coll, "f")
    g = put(coll, "g")
    answered(g, answer="none", verdict="none, read")              # waits for a search of its agent's reading
    assert lit("collection", "identify") == 2                    # no network: its reading's search stays queued
    assert lit_identify.waiting_for_search(view(), lit_collection.open_collection().computer()) == [g]
    assert parts(coll) == []


def test_own_title_needs_its_author_on_the_page_and_a_user_s_id_comes_first(coll):
    """A file's own title: an unidentified file's quotes count only with the quoted author on its page 1; an identified
    file's comes from its user's `id` before another live `id`."""
    import lit_versions
    f = copy(coll, "f")
    answered(f, author="Rob Roe")                                 # not on f's page: f has no own title
    g = put(coll, "g")
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []
    v = view()
    ctx = lit_versions.Context(lit_collection.open_collection(), v, lit_collection.open_collection().computer())
    assert ctx.own(f) is None
    h = put(coll, "h", lines_page(MAIN, SUB_A))
    first = rec("W9002", MAIN, doi="10.5555/h.1")
    second = rec("W9003", f"{MAIN}: {SUB_A}", doi="10.5555/h.1")
    identified(coll, h, first)
    from lit_collection_papers import identifiers
    lit_collection.open_collection().append("id", sha256=h, paper=True, identifiers=identifiers(second["fields"]),
                                            record=second, by="user", answer="10.5555/h.1", replaces=[])
    v = view()
    assert sorted(e["by"] for e in v.files[h].settled) == ["agent", "user"]
    ctx = lit_versions.Context(lit_collection.open_collection(), v, lit_collection.open_collection().computer())
    assert ctx.own(h)[0] == f"{MAIN}: {SUB_A}"


def test_the_symmetric_refusal_rule_of_the_pair(coll):
    """The pair fails when the file's paper holds an identifier the user refused for the other file (pair_faults,
    called directly: the join and the file candidates only ever test an unidentified file against another)."""
    import lit_versions
    r = rec("W9001", doi="10.5555/w.1")
    f = put(coll, "f")
    identified(coll, f, r)
    g = put(coll, "g")
    c = lit_collection.open_collection()
    run = "notes/lit/searches/run"
    c.append("paper", project=A, run=run, lit_id="W0001", records=[r], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=g, withdraws=[], **{"from": {"project": A, "run": run, "lit_id": "W0001",
                                                                    "line": "t r"}})
    ctx = lit_versions.Context(c, view(), c.computer())
    assert "the user said the other file isn't this file's paper" in lit_versions.pair_faults(
        ctx, f, g, TITLE, "Kim Quiller", own_g=False)


def test_a_public_file_never_names_a_sources_file_as_its_identified_partner(coll):
    copy(coll, "public")
    g = put(coll, "draft", **SOURCES)
    identified(coll, g, rec("W9001", doi="10.5555/w.1"))
    assert lit("collection", "identify") == 0
    assert parts(coll) == []


def test_an_appendix_heading_on_lines_2_to_10_only():
    import lit_versions
    head = [f"Line {n} of the running head" for n in range(1, 10)]
    assert lit_versions.opens_as_appendix("\n".join([*head, "Online Appendix", TITLE]))          # line 10
    assert lit_versions.opens_as_appendix("\n".join(["Town Studies", "Appendix B", TITLE]))      # line 2
    assert not lit_versions.opens_as_appendix("\n".join([*head, "Another head line", "Online Appendix", TITLE]))


@pytest.mark.parametrize("extra", [
    (TITLE + "1",), ("by",), ("Preliminary draft, please do not cite",), ("December 2018",), ("Research Article",)],
    ids=["a footnote digit on the title", "a by line", "a draft's line", "a date line", "a journal's label"])
def test_a_line_that_says_nothing_about_the_paper_on_one_page_only_still_joins(coll, capsys, extra):
    """The re-check of the review fixes (2026-12-22): only the lines between the title and the author's line are
    compared, and a "by", a date or a draft's or journal's label there, on one page only, doesn't keep two copies of
    one paper apart; a footnote mark on the title's line is the title's."""
    lines = [*extra, "Kim Quiller"] if extra[0].startswith(TITLE) else [TITLE, *extra, "Kim Quiller"]
    f = put(coll, "f", "\n".join([*lines, "Town Studies 2016", *FILLER]) + "\n")
    g = put(coll, "g", "\n".join([TITLE, "Kim Quiller", "Town Studies 2019", *FILLER]) + "\n")
    answered(f, year="2016")
    answered(g)
    assert lit("collection", "identify") == 0
    assert len(parts(coll)) == 1
