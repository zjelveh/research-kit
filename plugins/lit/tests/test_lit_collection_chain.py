"""The part chain (collection spec §3.6, lit 0.7.4), in the view: a part that names a file follows that file's own
part; a loop of parts is one paper, keyed by its smallest SHA-256, its members on the list only; a user's part in a loop
stands and the non-user parts in it are set aside; a non-user part whose chain ends at an excluded file, a file that
is not a paper, a file with no copy left in a project that is in, or a paper the user refused for the file, is cut,
and its file counts as unidentified, on the list only. Events are made by hand; every name and identifier is
invented."""
import pytest

from collection_kit import A, B, event, filed, ided, rec, seen
from lit_collection_papers import View

S1, S2, S3, S4 = "1" * 64, "2" * 64, "3" * 64, "4" * 64
RUN = "notes/lit/searches/run"


def part(sha, of, who="agent", relation="version", at=0, replaces=()) -> dict:
    target = {"sha256": of} if len(of) == 64 else {"identifiers": [of]}
    e = event("part", at=at, sha256=sha, relation=relation, of=target, replaces=list(replaces))
    e["by"] = who
    return e


def files(*shas) -> list[dict]:
    return [filed(s, path=f"notes/lit/pdfs/{s[:4]}.pdf") for s in shas]


def test_a_loop_of_parts_is_one_paper_and_its_members_are_on_the_list_only():
    view = View([*files(S1, S2), part(S1, S2), part(S2, S1, "auto")])
    assert list(view.papers) == [f"file:{S1}"]
    assert sorted(view.papers[f"file:{S1}"].files + view.papers[f"file:{S1}"].parts) == [S1, S2]
    for sha, other in ((S1, S2), (S2, S1)):
        f = view.files[sha]
        assert (f.state, f.key) == ("unidentified", f"file:{S1}")
        assert f.broken == f"in a loop of versions with {other[:12]}"


def test_a_longer_loop_and_a_file_that_runs_into_it():
    view = View([*files(S1, S2, S3, S4), part(S2, S3), part(S3, S4), part(S4, S2), part(S1, S3)])
    assert list(view.papers) == [f"file:{S2}"]
    assert view.files[S2].broken == f"in a loop of versions with {S3[:12]}, {S4[:12]}"
    f = view.files[S1]                          # not in the loop: it goes with the loop's paper, a part as before
    assert (f.state, f.key, f.broken) == ("part", f"file:{S2}", None)
    assert S1 in view.papers[f"file:{S2}"].parts


def test_a_user_s_part_in_a_loop_stands_and_the_others_are_set_aside():
    mine, agent = part(S1, S2, "user"), part(S2, S1, "agent")
    view = View([*files(S1, S2), mine, agent])
    assert view.files[S1].state == "part" and view.files[S1].key == f"file:{S2}"
    assert view.files[S1].broken is None
    assert view.files[S2].state == "unidentified" and view.files[S2].settled == [] and view.files[S2].broken is None
    assert view.papers[f"file:{S2}"].parts == [S1]
    assert view.aside(S2) == [agent["id"]] and view.aside(S1) == []    # what a writer for S2 replaces (review M1)


def test_a_writer_that_replaces_a_set_aside_part_leaves_no_conflict():
    """M1: an `id` written for a file whose part was set aside replaces that part too, so the file is identified, not
    a conflict, though the loop is gone once it is identified."""
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    mine, agent = part(S1, S2, "user"), part(S2, S1, "agent")
    alone = View([*files(S1, S2), mine, agent, ided(S2, r, "agent", at=5)])
    assert alone.files[S2].state == "conflict"                  # replacing nothing: the set-aside part comes back
    view = View([*files(S1, S2), mine, agent, ided(S2, r, "agent", replaces=[agent["id"]], at=5)])
    assert view.files[S2].state == "identified" and view.files[S1].key == view.files[S2].key == "doi:10.5555/p.1"


def unheld(sha, record=None, names=None, who="agent", at=0) -> dict:
    """A part naming identifiers, with the record it came from when given, as an agent's version answer writes it."""
    from lit_collection_papers import identifiers
    e = event("part", at=at, sha256=sha, relation="version", replaces=[], evidence={},
              of={"identifiers": names or identifiers(record["fields"])}, **({"record": record} if record else {}))
    e["by"] = who
    return e


def test_a_part_naming_identifiers_no_paper_holds_makes_them_its_file_s_paper_s():
    """I1 (the code review, 2026-12-22): a part whose identifiers no paper holds gives them, and its record, to its
    file's own paper, so the file is found by them; an older part without a record gives its identifiers."""
    r = rec("openalex", "W9001", doi="10.5555/ssrn.1", title="Town Budgets Under Widget Taxes")
    view = View([*files(S1, S2), unheld(S1, r), unheld(S2, names=["doi:10.5555/old.2"])])
    f = view.files[S1]
    assert (f.state, f.key) == ("part", "doi:10.5555/ssrn.1")
    p = view.paper_of("openalex:W9001")
    assert (p.key, p.parts, p.identifiers) == ("doi:10.5555/ssrn.1", [S1], ["doi:10.5555/ssrn.1", "openalex:W9001"])
    assert p.records == [r] and view.paper_of_record(("openalex", "W9001")).key == p.key
    assert ("openalex", "W9001") in view.records
    old = view.paper_of("doi:10.5555/old.2")
    assert (old.key, old.parts, old.records) == ("doi:10.5555/old.2", [S2], [])
    assert view.files[S2].key == "doi:10.5555/old.2"


def test_parts_that_share_an_unheld_identifier_are_one_paper_and_a_follower_goes_with_them():
    r = rec("openalex", "W9001", doi="10.5555/ssrn.1")
    view = View([*files(S1, S2, S3), unheld(S1, r), unheld(S2, names=["openalex:W9001"]), part(S3, S1)])
    assert view.files[S1].key == view.files[S2].key == view.files[S3].key == "doi:10.5555/ssrn.1"
    assert sorted(view.papers["doi:10.5555/ssrn.1"].parts) == [S1, S2, S3]


def test_a_part_follows_its_identifiers_once_a_paper_holds_them():
    r = rec("openalex", "W9001", doi="10.5555/ssrn.1")
    view = View([*files(S1), unheld(S1, r), seen(A, records=[rec("crossref", "10.5555/ssrn.1",
                                                                     doi="10.5555/ssrn.1")])])
    p = view.papers["doi:10.5555/ssrn.1"]
    assert view.files[S1].key == p.key and p.parts == [S1] and len(p.sightings) == 1


def test_a_part_whose_target_s_paper_is_excluded_by_one_of_its_files_is_cut():
    """Re-check of the review fixes (2026-12-22): `excluded file:<sha>` of an identified target cuts the chain, as
    an exclusion of the target's paper by an identifier does."""
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    view = View([*files(S1, S2), part(S1, S2), ided(S2, r), event("excluded", what=f"file:{S2}", why="x")])
    assert view.files[S1].state == "unidentified"
    assert view.files[S1].broken == f"its version link is cut: the file it leads to ({S2[:12]}) is excluded"


def test_parts_naming_identifiers_never_group_across_a_distinct_pair():
    """Re-check (2026-12-22): two parts whose records share a PMID, their DOIs a distinct pair, stay two papers."""
    ra = rec("crossref", "10.5555/a.1", doi="10.5555/a.1", pmid="777")
    rb = rec("crossref", "10.5555/b.1", doi="10.5555/b.1", pmid="777")
    view = View([*files(S1, S2), unheld(S1, ra), unheld(S2, rb),
                 event("distinct", a="doi:10.5555/a.1", b="doi:10.5555/b.1")])
    assert view.files[S1].key == "doi:10.5555/a.1" and view.files[S2].key == "doi:10.5555/b.1"
    assert "doi:10.5555/b.1" not in view.papers["doi:10.5555/a.1"].identifiers


def test_a_part_whose_record_crosses_a_distinct_pair_is_cut():
    """Re-check (2026-12-22): a record carrying both identifiers of a distinct pair joins no paper (§2.3), and an
    agent's part naming it doesn't bring it into one: the part is cut, and its file goes to the list."""
    rx = rec("crossref", "10.5555/a.1", doi="10.5555/a.1", pmid="777")
    pair = event("distinct", a="doi:10.5555/a.1", b="pmid:777")
    view = View([*files(S1), seen(A, records=[rx]), pair, unheld(S1, rx)])
    assert view.files[S1].state == "unidentified"
    assert view.files[S1].broken == ("its version link is cut: the record it names crosses two papers the user said "
                                     "are different")
    assert view.paper_of_record(("crossref", "10.5555/a.1")) is None
    mine = View([*files(S1), seen(A, records=[rx]), pair, unheld(S1, rx, who="user")])
    assert mine.files[S1].state == "part"                       # the user's word stands


def test_a_part_naming_an_identifier_an_identified_file_s_paper_holds_goes_with_it():
    """A paper holds an identifier when an `id` of one of its files names it, its record aside: a part naming that
    identifier goes with that paper."""
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    named = ided(S2, r, "user")
    named["identifiers"] = [*named["identifiers"], "doi:10.5555/typed.1"]
    view = View([*files(S1, S2), named, unheld(S1, names=["doi:10.5555/typed.1"])])
    assert view.files[S1].key == view.files[S2].key == "doi:10.5555/p.1"
    assert view.papers["doi:10.5555/p.1"].parts == [S1]


def test_a_part_whose_target_s_paper_is_excluded_is_cut():
    """I2: a target excluded through its identified paper (an identifier excluded), or by its own paper's key
    (file:), cuts the part, as an exclusion of the file itself does."""
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    view = View([*files(S1, S2), part(S1, S2), ided(S2, r), event("excluded", what="openalex:W9001", why="x")])
    assert view.files[S1].broken == f"its version link is cut: the file it leads to ({S2[:12]}) is excluded"
    view = View([*files(S1, S2), part(S1, S2), event("excluded", what=f"file:{S2}", why="x")])
    assert view.files[S1].broken == f"its version link is cut: the file it leads to ({S2[:12]}) is excluded"
    view = View([*files(S1, S2), part(S1, S2), unheld(S2, r), event("excluded", what="doi:10.5555/p.1", why="x")])
    assert view.files[S1].broken == f"its version link is cut: the file it leads to ({S2[:12]}) is excluded"
    assert view.files[S2].state == "part" and view.files[S2].broken is None


def test_two_user_parts_in_a_loop_are_one_paper_each_on_the_list():
    view = View([*files(S1, S2), part(S1, S2, "user"), part(S2, S1, "user")])
    assert list(view.papers) == [f"file:{S1}"]
    assert view.files[S1].broken == f"in a loop of versions with {S2[:12]}"
    assert view.files[S2].broken == f"in a loop of versions with {S1[:12]}"


def test_a_part_whose_target_is_excluded_is_cut():
    view = View([*files(S1, S2), part(S1, S2), event("excluded", what=f"sha256:{S2}", why="a duplicate")])
    f = view.files[S1]
    assert (f.state, f.key) == ("unidentified", f"file:{S1}")
    assert f.broken == f"its version link is cut: the file it leads to ({S2[:12]}) is excluded"


def test_a_part_whose_target_is_not_a_paper_is_cut():
    nope = event("id", sha256=S2, paper=False, identifiers=[], record=None, answer="not a paper", replaces=[])
    nope["by"] = "user"
    view = View([*files(S1, S2), part(S1, S2), nope])
    assert view.files[S1].state == "unidentified"
    assert view.files[S1].broken == f"its version link is cut: the file it leads to ({S2[:12]}) is not a paper"


def test_a_part_whose_target_has_no_copy_left_in_a_project_that_s_in_is_cut():
    view = View([filed(S1), filed(S2, project=B, path="notes/lit/pdfs/b.pdf"), part(S1, S2),
                 event("project-out", project=B)])
    assert S2 not in view.files
    assert view.files[S1].state == "unidentified"
    assert view.files[S1].broken == (f"its version link is cut: the file it leads to ({S2[:12]}) has no copy left "
                                     "in a project that is in")


def test_a_cut_chain_counts_from_its_last_file():
    """A chain S1 -> S2 -> S3, S3 excluded: both non-user parts are cut; a user's part on the way stands."""
    events = [*files(S1, S2, S3), part(S1, S2), part(S2, S3), event("excluded", what=f"sha256:{S3}", why="x")]
    view = View(events)
    assert view.files[S1].broken and view.files[S2].broken
    view = View([*files(S1, S2, S3), part(S1, S2), part(S2, S3, "user"), event("excluded", what=f"sha256:{S3}",
                                                                               why="x")])
    assert view.files[S2].state == "part" and view.files[S2].broken is None
    assert view.files[S1].broken == f"its version link is cut: the file it leads to ({S3[:12]}) is excluded"


def test_a_user_s_part_is_never_cut():
    view = View([*files(S1, S2), part(S1, S2, "user"), event("excluded", what=f"sha256:{S2}", why="a duplicate")])
    assert view.files[S1].state == "part" and view.files[S1].broken is None


def refusal(sha, at=5) -> dict:
    return event("not-this-paper", at=at, sha256=sha, withdraws=[],
                 **{"from": {"project": A, "run": RUN, "lit_id": "W0001", "line": "t r"}})


def test_a_refused_paper_doesn_t_come_back_through_a_partner_identified_later():
    """S1 follows S2; S2 is identified later as the paper the user refused for S1: S1's part is cut."""
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    events = [seen(A, records=[r]), *files(S1, S2), refusal(S1), part(S1, S2, "auto", at=10)]
    assert View(events).files[S1].state == "part"
    view = View([*events, ided(S2, r, "agent", at=20)])
    f = view.files[S1]
    assert (f.state, f.key) == ("unidentified", f"file:{S1}")
    assert f.broken == "its version link is cut: it leads to a paper the user said this file isn't"
    assert view.files[S2].key == "doi:10.5555/p.1" and S1 not in view.papers["doi:10.5555/p.1"].parts


def test_a_refused_paper_doesn_t_come_back_after_a_later_confirm_no():
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    events = [seen(A, records=[r]), *files(S1, S2), ided(S2, r, "agent", at=1), part(S1, S2, "agent", at=2)]
    assert View(events).files[S1].key == "doi:10.5555/p.1"
    view = View([*events, refusal(S1, at=30)])
    assert view.files[S1].state == "unidentified" and view.files[S1].broken.startswith("its version link is cut")


def test_a_writer_s_chain_check_follows_the_view_and_what_it_wrote():
    """Before writing a part that names a file, a writer follows the chain from that file through the view's parts and
    those it has written this command: when it reaches the file, nothing is written (§3.6)."""
    view = View([*files(S1, S2, S3), part(S2, S1)])
    assert view.chain_reaches(S2, S1) and view.chain_reaches(S1, S1)
    assert not view.chain_reaches(S3, S1)
    assert view.chain_reaches(S3, S1, {S3: S2})                  # S3 -> S2 written this command, S2 -> S1 in the view
    loop = View([*files(S1, S2, S3), part(S1, S2), part(S2, S1)])
    assert not loop.chain_reaches(S1, S3)                       # a loop that doesn't hold the file ends the walk


def test_the_targets_and_the_followers():
    view = View([*files(S1, S2, S3), part(S1, S3), part(S2, S3, "user")])
    assert view.part_target(S1) == S3 and view.part_target(S3) is None
    assert view.followers(S3) == [S1, S2]
    loop = View([*files(S1, S2), part(S1, S2), part(S2, S1)])
    assert loop.part_target(S1) == S2 and loop.followers(S1) == [S2]


# -- on the list only, through lit collection's commands --------------------------------------------------------------

import lit_collection  # noqa: E402
import lit_identify  # noqa: E402
from collection_kit import coll, events, lit  # noqa: E402,F401 - coll: fixture
from versions_kit import fill_list, me, put, review_rows, state, verdicts, view  # noqa: E402

BROKE = "the file's version link broke"


def test_apply_s_loop_puts_both_files_in_one_paper_each_on_the_list(coll, capsys):
    a, b = sorted([put(coll, "a"), put(coll, "b")])
    for sha in (a, b):
        lit_identify.route(sha, "user", "scan")
    assert lit("collection", "review") == 0
    fill_list({a: f"version of {b}", b: f"version of {a}"})
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "apply: 2 applied, 0 refused, 0 settled since and skipped"
    assert [(e["sha256"], e["by"], e["of"]) for e in events(coll, "part")] == [
        (a, "user", {"sha256": b}), (b, "user", {"sha256": a})]
    v = view()
    assert v.files[a].key == v.files[b].key == f"file:{a}"
    assert lit("collection", "review") == 0
    rows = review_rows()
    assert {rows[a]["why"], rows[b]["why"]} == {BROKE}
    assert rows[a]["agent"] == (f"in a loop of versions with {b[:12]}; followed by: {b[:12]} (proj-a, "
                                f"notes/lit/pdfs/{b[:12]}.pdf)")
    assert rows[b]["agent"].startswith(f"in a loop of versions with {a[:12]}; followed by: {a[:12]}")


def test_a_cut_part_is_on_the_list_only_and_untouched_by_the_first_step_and_again(coll, capsys):
    x, g = put(coll, "x"), put(coll, "g")
    c = lit_collection.open_collection()
    c.append("part", sha256=x, relation="version", of={"sha256": g}, by="auto", replaces=[],
             rule="the same title and first author on both first pages", evidence={"title": "t", "author": "a"})
    c.append("excluded", what=f"sha256:{g}", why="a duplicate")
    assert view().files[x].broken == f"its version link is cut: the file it leads to ({g[:12]}) is excluded"
    before = (state("candidates.jsonl"), events(coll))
    capsys.readouterr()
    assert lit("collection", "identify") == 0                  # no call (no network here), nothing written
    assert capsys.readouterr().out.splitlines()[0].startswith("identify: 0 files:")
    assert (state("candidates.jsonl"), events(coll)) == before
    lit_store_line = {"time": "2026-12-21T10:00:00.000+00:00", "batch": "I0001", "sha256": x, "answer": "paper",
                      "candidate": "C1", "quotes": {"title": "t", "author": "a", "year": "2019"},
                      "verdict": "refused: the author quote isn't on page 1", "note": ""}
    import lit_store
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", lit_store_line)
    assert lit("collection", "ingest", "--again") == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "ingest --again: 0 judged again: 0 accepted (0 papers, 0 versions, 0 parts), 0 still refused")
    assert lit("collection", "status") == 0
    assert any(line.startswith("waiting: ") and "1 on the user's list" in line
               for line in capsys.readouterr().out.splitlines())
    assert lit("collection", "review") == 0
    assert review_rows()[x]["why"] == BROKE
    assert review_rows()[x]["agent"] == f"its version link is cut: the file it leads to ({g[:12]}) is excluded"
    assert verdicts()[x].startswith("refused")


def test_the_list_names_the_files_that_follow_a_file(coll):
    g, x = put(coll, "g"), put(coll, "x")
    lit_identify.route(g, "user", "scan")
    lit_collection.open_collection().append("part", sha256=x, relation="part", of={"sha256": g}, by="agent",
                                            replaces=[], evidence={})
    assert lit("collection", "review") == 0
    assert review_rows()[g]["agent"] == f"followed by: {x[:12]} (proj-a, notes/lit/pdfs/{x[:12]}.pdf)"
    assert x not in review_rows()


# -- a file whose part was set aside (the code review, 2026-12-22: S1, M1) --------------------------------------------

from lit_fake import oa_work, ok  # noqa: E402
from versions_kit import SOURCES, TITLE, answers, cand, rec as record  # noqa: E402

BARE = "\n".join([TITLE, "Kim Quiller", "Town Studies 2019"]) + "\n"
WAITING = ("waiting: 0 for an agent (0 in an open batch), 0 for a search of an agent's reading (lit collection "
           "identify), 0 for the other version's text (lit collection identify), 0 for a comparison (lit collection "
           "batch), 0 on the user's list, 0 owned by another computer; 1 not looked at yet (lit collection identify)")


def accepted_part(c, sha, other, verdict="accepted") -> None:
    """A file whose agent's answer (or comparison) was accepted as a version of another file."""
    import lit_store
    lit_identify.route(sha, "agent", cands=[])
    lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
        "time": lit_identify.later_than(None), "batch": "I0099", "sha256": sha, "answer": "version",
        "candidate": "F1", "quotes": {"title": TITLE, "author": "Kim Quiller", "year": "2019"}, "verdict": verdict,
        "note": "", "of": {"sha256": other}})
    c.append("part", sha256=sha, relation="version", of={"sha256": other}, by="agent", evidence={"title": TITLE},
             replaces=[])


def waiting_line(capsys) -> str:
    capsys.readouterr()
    assert lit("collection", "status") == 0
    return next(x for x in capsys.readouterr().out.splitlines() if x.startswith("waiting"))


@pytest.mark.parametrize("verdict", ["accepted", "compared: same, accepted"])
def test_a_file_whose_part_the_user_set_aside_is_identified_again(coll, net, capsys, verdict):
    """S1: two files whose agents made each a version of the other (a loop); the user answers one row "version of"
    the other, so the other's part is set aside, and its latest word is still the accepted answer. identify's first
    step takes it again, as a file not looked at yet (status counts it so), and its `auto` id replaces the part set
    aside (M1): the file is identified, not a conflict, and the other file follows it."""
    c = lit_collection.open_collection()
    a, b = put(coll, "a", BARE), put(coll, "b", BARE.replace("2019", "2018"))
    accepted_part(c, a, b)
    accepted_part(c, b, a, verdict)
    assert lit("collection", "review") == 0
    fill_list({a: f"version of {b}"})
    assert lit("collection", "apply") == 0
    v = view()
    assert v.files[b].state == "unidentified" and v.files[b].broken is None and v.aside(b)
    assert b not in lit_identify.for_user(v, me())
    assert waiting_line(capsys) == WAITING
    r = record("W9001", TITLE, "Kim Quiller", 2018, doi="10.5555/w.1")
    net.add("api.openalex.org", "/works", ok({"results": [oa_work(9001, TITLE, ["Kim Quiller"], 2018,
                                                                 "10.5555/w.1")]}))
    assert lit("collection", "identify") == 0
    [auto] = [e for e in events(coll, "id") if e["sha256"] == b]
    assert auto["by"] == "auto" and auto["replaces"] == v.aside(b)
    v = view()
    assert v.files[b].state == "identified" and v.files[a].key == v.files[b].key == "doi:10.5555/w.1"
    assert r["fields"]["doi"] in v.files[b].key


def test_an_agent_s_answer_for_a_file_whose_part_was_set_aside_replaces_it(coll, capsys):
    """M1: once the first step sends such a file to agents, an accepted answer replaces the part set aside."""
    c = lit_collection.open_collection()
    a, b = put(coll, "a", BARE), put(coll, "b", BARE.replace("2019", "2018"))
    accepted_part(c, a, b)
    accepted_part(c, b, a)
    c.append("part", sha256=a, relation="version", of={"sha256": b}, by="user", answer=f"version of {b}",
             replaces=[])
    r = record("W9001", TITLE, "Kim Quiller", 2018, doi="10.5555/w.1")
    lit_identify.route(b, "agent", cands=[cand("C1", r)], after=state("said.jsonl")[-1]["time"])
    assert lit("collection", "batch") == 0
    batch = [x for x in state("batches.jsonl") if x["event"] == "open"][-1]["id"]
    old = view().aside(b)
    assert old
    assert lit("collection", "ingest", answers({"file": b, "answer": "paper", "candidate": "C1", "title": TITLE,
                                                "author": "Kim Quiller", "year": "2018"}, bid=batch)) == 0
    [e] = [e for e in events(coll, "id") if e["sha256"] == b]
    assert e["by"] == "agent" and e["replaces"] == old
    assert view().files[b].state == "identified"


def test_the_join_replaces_a_part_set_aside(coll):
    """M1: a sources file whose join part was set aside by the user's loop joins a public copy; the new part replaces
    the old, so the file is a part, not a conflict."""
    import lit_store
    c = lit_collection.open_collection()
    a = put(coll, "a", BARE)
    b = put(coll, "b", BARE.replace("2019", "2018"), **SOURCES)
    copy_ = put(coll, "copy", BARE.replace("2019", "2017"))
    c.append("part", sha256=b, relation="version", of={"sha256": a}, by="auto", replaces=[],
             rule="the same title and first author on both first pages", evidence={"title": TITLE, "author": "quiller"})
    c.append("part", sha256=a, relation="version", of={"sha256": b}, by="user", answer=f"version of {b}",
             replaces=[])
    for sha in (b, copy_):                  # each routed and answered, refused: on the list, with an own title
        lit_identify.route(sha, "agent", cands=[])
        lit_store.append_jsonl(lit_identify.folder() / "said.jsonl", {
            "time": lit_identify.later_than(state("candidates.jsonl")[-1]["time"]), "batch": "I0001", "sha256": sha,
            "answer": "paper",
            "candidate": "C1", "quotes": {"title": TITLE, "author": "Kim Quiller", "year": "2019"},
            "verdict": "refused: the quoted year isn't the candidate's", "note": ""})
    old = view().aside(b)
    assert old
    assert lit("collection", "identify") == 0
    [e] = [e for e in events(coll, "part") if e["sha256"] == b and e["of"] == {"sha256": copy_}]
    assert e["replaces"] == old
    v = view()
    assert v.files[b].state == "part" and v.files[b].key == f"file:{copy_}"


def test_the_user_s_answer_for_a_file_whose_part_was_set_aside_replaces_it(coll, capsys):
    """M1 at `apply` (the re-check, 2026-12-22): the user's settlement of a file whose part a user's part set aside
    replaces that part too, so the two never make a conflict."""
    c = lit_collection.open_collection()
    a, b = put(coll, "a", BARE), put(coll, "b", BARE.replace("2019", "2018"))
    accepted_part(c, a, b)
    accepted_part(c, b, a)
    c.append("part", sha256=a, relation="version", of={"sha256": b}, by="user", answer=f"version of {b}",
             replaces=[])
    old = view().aside(b)
    assert old
    lit_identify.route(b, "user", cands=[], after=state("said.jsonl")[-1]["time"])
    assert lit("collection", "review") == 0
    fill_list({b: "not a paper"})
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    [e] = [e for e in events(coll, "id") if e["sha256"] == b]
    assert e["by"] == "user" and set(old) <= set(e["replaces"])
    assert view().files[b].state == "not a paper"
