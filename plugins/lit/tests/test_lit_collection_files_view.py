"""The collection's files in the view (collection spec §2.2, §2.3, §2.6, §3.3): a file's own paper until it is
settled, `id` events joining it to its paper, replacements (a user's only by the user's), withdrawals, conflicts,
parts, "not a paper", exclusions, the owner rule with claims, projects that went out (by name or root commit) and came
back, and the text each computer reads."""
import random

from collection_kit import A, B, event, filed, ided, rec, seen
from lit_collection_papers import Here, View

S1, S2, S3 = "1" * 64, "2" * 64, "3" * 64


def live(view, sha=S1) -> list[str]:
    return [e["id"] for e in view.files[sha].settled]


def by(e, who) -> dict:
    e["by"] = who
    return e


def test_a_file_without_a_settlement_is_its_own_paper():
    events = [filed(S1)]
    view = View(events)
    assert list(view.papers) == [f"file:{S1}"]
    f = view.files[S1]
    assert f.state == "unidentified" and f.here is False and f.key == f"file:{S1}"
    assert f.sources == [{"project": A, "path": "notes/lit/pdfs/x.pdf", "sources": False}]
    assert View(events, Here(frozenset({S1}), frozenset())).files[S1].here is True


def test_an_id_joins_a_file_to_its_paper():
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    view = View([filed(S1), ided(S1, r), seen(A, lit_id="W0003", records=[r])])
    assert list(view.papers) == ["doi:10.5555/w.1"]
    p = view.papers["doi:10.5555/w.1"]
    assert p.files == [S1] and [s.lit_id for s in p.sightings] == ["W0003"]
    f = view.files[S1]
    assert (f.state, f.by, f.key) == ("identified", "auto", "doi:10.5555/w.1")
    assert view.paper_of(f"sha256:{S1}") is p and view.paper_of(S1) is p


def test_a_user_s_id_is_replaced_only_by_the_user_s():
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    a = ided(S1, r, "auto", at=0)
    b = ided(S1, r, "agent", [a["id"]], at=10)
    assert live(View([filed(S1), a, b])) == [b["id"]]
    assert View([filed(S1), a, b]).files[S1].by == "agent"

    u = ided(S1, r, "user", at=0)
    c = ided(S1, rec("openalex", "W9002", doi="10.5555/w.2"), "agent", [u["id"]], at=10)
    assert live(View([filed(S1), u, c])) == [u["id"]]
    assert View([filed(S1), u, c]).files[S1].key == "doi:10.5555/w.1"
    u2 = ided(S1, rec("openalex", "W9003", doi="10.5555/w.3"), "user", [u["id"]], at=20)
    view = View([filed(S1), u, c, u2])
    assert live(view) == [u2["id"]]
    assert (view.files[S1].state, view.files[S1].by, view.files[S1].key) == ("identified", "user", "doi:10.5555/w.3")


def test_a_replacement_that_splits_a_group_and_a_rebuild_agree():
    agent = ided(S1, rec("openalex", "W9001", doi="10.5555/a.1", pmid="77"), "agent", at=0)
    run = seen(A, lit_id="W0001", records=[rec("crossref", "10.5555/b.2", doi="10.5555/b.2", pmid="77")])
    joined = View([filed(S1), agent, run])
    assert list(joined.papers) == ["doi:10.5555/a.1"]
    assert {s.lit_id for s in joined.papers["doi:10.5555/a.1"].sightings} == {"W0001"}

    user = ided(S1, rec("openalex", "W9001", doi="10.5555/a.1"), "user", [agent["id"]], at=10)
    events = [filed(S1), agent, run, user]
    view = View(events)
    assert sorted(view.papers) == ["doi:10.5555/a.1", "doi:10.5555/b.2"]
    assert view.papers["doi:10.5555/a.1"].files == [S1]
    assert view.papers["doi:10.5555/b.2"].sightings[0].lit_id == "W0001"
    for n in range(3):
        mixed = list(events)
        random.Random(n).shuffle(mixed)
        again = View(mixed)
        assert {k: (p.files, p.identifiers) for k, p in again.papers.items()} == \
            {k: (p.files, p.identifiers) for k, p in view.papers.items()}


def test_not_this_paper_withdraws():
    auto = ided(S1, rec("openalex", "W9001", doi="10.5555/w.1"), "auto")
    no = event("not-this-paper", at=10, sha256=S1, withdraws=[auto["id"]])
    view = View([filed(S1), auto, no])
    assert view.files[S1].state == "unidentified" and list(view.papers) == [f"file:{S1}"]


def test_two_ids_that_disagree_are_a_conflict():
    one = ided(S1, rec("openalex", "W9001", doi="10.5555/w.1"), "agent", by="c-00000001")
    other = ided(S1, rec("openalex", "W9002", doi="10.5555/w.2"), "agent", by="c-00000002")
    view = View([filed(S1), one, other])
    assert view.files[S1].state == "conflict" and list(view.papers) == [f"file:{S1}"]

    same = ided(S1, rec("crossref", "10.5555/w.1", doi="10.5555/w.1"), "agent", by="c-00000002")
    view = View([filed(S1), one, same])
    assert view.files[S1].state == "identified" and list(view.papers) == ["doi:10.5555/w.1"]


def test_a_part_attaches_to_its_paper():
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    part = by(event("part", sha256=S1, relation="part", of={"identifiers": ["doi:10.5555/w.1"]}, replaces=[]), "agent")
    view = View([filed(S1), part, seen(A, records=[r])])
    assert list(view.papers) == ["doi:10.5555/w.1"]
    assert view.papers["doi:10.5555/w.1"].parts == [S1] and view.papers["doi:10.5555/w.1"].files == []
    assert view.files[S1].state == "part" and view.files[S1].key == "doi:10.5555/w.1"

    version = by(event("part", sha256=S1, relation="version", of={"sha256": S2}, replaces=[]), "user")
    view = View([filed(S1), filed(S2, path="notes/lit/pdfs/y.pdf"), version])
    assert list(view.papers) == [f"file:{S2}"] and view.papers[f"file:{S2}"].parts == [S1]

    unknown = by(event("part", sha256=S1, relation="part", of={"identifiers": ["doi:10.5555/none"]}, replaces=[]),
                 "agent")
    view = View([filed(S1), unknown])              # identifiers no paper holds: its own paper's (the code review, I1)
    assert list(view.papers) == ["doi:10.5555/none"] and view.files[S1].state == "part"
    assert view.papers["doi:10.5555/none"].parts == [S1]


def test_not_a_paper():
    nope = by(event("id", sha256=S1, paper=False, identifiers=[], record=None, answer="not a paper", replaces=[]),
              "user")
    view = View([filed(S1), nope])
    assert view.files[S1].state == "not a paper" and list(view.papers) == [f"file:{S1}"]


def test_two_chapters_of_one_book_stay_apart():
    chapter = {"title": "A chapter on widgets", "isbn": "9780000000001", "authors": ["Jane Doe"], "year": 2019}
    one = ided(S1, {"source": "crossref", "source_id": "chapter-1", "fields": chapter}, "agent")
    two = ided(S2, {"source": "crossref", "source_id": "chapter-2", "fields": chapter}, "agent")
    view = View([filed(S1), filed(S2, path="notes/lit/pdfs/y.pdf"), one, two])
    assert sorted(view.papers) == [f"file:{S1}", f"file:{S2}"]
    assert view.files[S1].state == view.files[S2].state == "identified"
    assert len(view.papers[f"file:{S1}"].records) == 1


def test_excluded_files_and_papers():
    view = View([filed(S1), event("excluded", what=f"sha256:{S1}", why="a duplicate scan")])
    assert view.files[S1].excluded == "a duplicate scan"

    events = [seen(A, records=[rec("pubmed", "77", pmid="77")]), event("excluded", what="pmid:77", why="off topic")]
    assert View(events).papers["pmid:77"].excluded == "off topic"
    events.append(seen(B, records=[rec("openalex", "W9003", doi="10.5555/w.3", pmid="77")]))
    view = View(events)
    assert list(view.papers) == ["doi:10.5555/w.3"] and view.papers["doi:10.5555/w.3"].excluded == "off topic"


def test_the_owner_rule_and_claims():
    events = [filed(S1, by="c-00000002", at=0), filed(S1, by="c-00000001", at=10)]
    assert View(events).owner(S1) == "c-00000001"
    events.append(event("claim", by="c-00000003", sha256s=[S1], **{"from": "c-00000001"}))
    assert View(events).owner(S1) == "c-00000003"
    events.append(event("claim", by="c-00000002", sha256s=[S1]))
    view = View(events)
    assert view.owner(S1) == "c-00000002" and view.files[S1].claimed_by == ["c-00000002", "c-00000003"]
    events += [event("claim", by="c-00000002", sha256s=[S1], **{"from": "c-00000003"}),
               event("claim", by="c-00000003", sha256s=[S1], **{"from": "c-00000002"})]
    assert View(events).owner(S1) == "c-00000002"
    assert View(events).owner(S3) is None


def test_a_project_that_went_out_is_hidden_on_another_computer():
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    events = [seen(A, records=[r]), seen(B, records=[r]), filed(S1, A)]
    assert {s.project["name"] for s in View(events).papers["doi:10.5555/w.1"].sightings} == {"proj-a", "proj-b"}
    out = event("project-out", by="c-0000000b", at=10, project=A)
    view = View(events + [out])
    assert [s.project["name"] for s in view.papers["doi:10.5555/w.1"].sightings] == ["proj-b"]
    assert S1 not in view.files and f"file:{S1}" not in view.papers
    assert view.hidden(A) and not view.hidden(B)
    assert view.projects() == {"proj-a": "out"}

    copy = event("project-out", by="c-0000000b", at=10, project={"name": "copy", "roots": A["roots"]})
    view = View(events + [copy])
    assert [s.project["name"] for s in view.papers["doi:10.5555/w.1"].sightings] == ["proj-b"]
    assert S1 not in view.files and view.hidden(A)

    back = event("project-in", by="c-0000000b", at=20, project=A)
    view = View(events + [out, back])
    assert {s.project["name"] for s in view.papers["doi:10.5555/w.1"].sightings} == {"proj-a", "proj-b"}
    assert S1 in view.files and not view.hidden(A)
    assert view.projects() == {"proj-a": "in"}


def test_a_hidden_project_s_records_join_nothing():
    b1 = seen(B, lit_id="W0001", records=[rec("openalex", "W9001", doi="10.5555/b.1", pmid="1")])
    b2 = seen(B, lit_id="W0002", records=[rec("crossref", "10.5555/b.2", doi="10.5555/b.2")])
    bridge = seen(A, lit_id="W0001", records=[rec("pubmed", "1", pmid="1", doi="10.5555/b.2")])
    assert len(View([b1, b2, bridge]).papers) == 1
    view = View([b1, b2, bridge, event("project-out", at=10, project=A)])
    assert sorted(view.papers) == ["doi:10.5555/b.1", "doi:10.5555/b.2"]


def test_texts_here_choose_the_lowest_computer_s():
    def text(computer, scan):
        return event("text", by=computer, sha256=S1, text_sha256=computer[-1] * 64, pages=3, chars=900, first=600,
                     thin=0, scan=scan, cut=False, timeout=False, unreadable=False)
    events = [filed(S1), text("c-00000002", False), text("c-00000001", True)]
    view = View(events, Here(frozenset({S1}), frozenset({(S1, "c-00000002")})))
    assert view.files[S1].text["id"].startswith("c-00000002:") and view.files[S1].text["scan"] is False
    view = View(events, Here(frozenset({S1}), frozenset({(S1, "c-00000002"), (S1, "c-00000001")})))
    assert view.files[S1].text["id"].startswith("c-00000001:") and view.files[S1].text["scan"] is True
    assert View(events, Here(frozenset({S1}), frozenset())).files[S1].text is None


def test_a_project_in_undoes_only_its_own_project_out():
    """S1: a project-out hides what it matches (by root commits when both have them); only a project-in of that same
    project (same name, a shared root commit) undoes it."""
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    events = [seen(A, records=[r]), seen(B, records=[r])]
    copy = {"name": "copy", "roots": A["roots"]}
    out = event("project-out", at=10, project=copy)
    assert View(events + [out]).hidden(A)
    assert View(events + [out, event("project-in", at=20, project=A)]).hidden(A)
    assert not View(events + [out, event("project-in", at=20, project=copy)]).hidden(A)
    same_name = {"name": "proj-a", "roots": ["c" * 40]}
    assert not View(events + [event("project-out", at=10, project=same_name)]).hidden(A)
    grown = {"name": "proj-a", "roots": [*A["roots"], "c" * 40]}
    mine = event("project-out", at=10, project=A)
    assert not View(events + [mine, event("project-in", at=20, project=grown)]).hidden(A)
    view = View(events + [out])
    assert view.last_marked(A) is None and view.last_marked(copy)["kind"] == "project-out"
    assert view.hidden_by_others() == {"proj-a": ["copy"]}


def test_sightings_of_a_project_whose_roots_grew_are_one():
    """S12: a repository that merged in unrelated history has more root commits; its sightings stay one per lit ID."""
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    grown = {"name": "proj-a", "roots": [*A["roots"], "c" * 40]}
    view = View([seen(A, records=[r]), seen(grown, records=[r], at=10)])
    assert [(s.project, s.lit_id) for s in view.sightings] == [(grown, "W0001")]
    other = {"name": "proj-a", "roots": ["d" * 40]}
    assert len(View([seen(A, records=[r]), seen(other, records=[r], at=10)]).sightings) == 2


def _many(n: int) -> tuple:
    """n files, each with its text, an id, a claim and a run's sighting; every tenth a part of the file before it."""
    events, texts = [], set()
    for i in range(n):
        sha = f"{i:064x}"
        events += [filed(sha, path=f"notes/lit/pdfs/{i}.pdf"),
                   event("text", sha256=sha, text_sha256="f" * 64, pages=10, scan=False),
                   event("claim", sha256s=[sha])]
        r = rec("openalex", f"W{100000 + i}", doi=f"10.5555/w.{i}")
        if i % 10 == 9:
            part = event("part", sha256=sha, relation="part", of={"sha256": f"{i - 1:064x}"}, replaces=[])
            part["by"] = "agent"
            events.append(part)
        else:
            events.append(ided(sha, r))
        events.append(seen(A, lit_id=f"W{i:05d}", records=[r]))
        texts.add((sha, "c-0000000a"))
    return events, Here(frozenset(), frozenset(texts))


def test_building_the_view_is_linear():
    """S5: text and claim events are indexed by file once per view, so 8,000 files take about four times what 2,000
    take (within a factor of 6), not sixteen. CPU time, the garbage collector off, each the best of three (a loaded
    machine only ever adds time)."""
    import gc
    import time

    def took(n: int) -> float:
        events, here = _many(n)
        best = None
        for _ in range(3):
            gc.collect()
            gc.disable()
            try:
                t0 = time.process_time()
                view = View(events, here)
                spent = time.process_time() - t0
            finally:
                gc.enable()
            best = spent if best is None else min(best, spent)
        assert len(view.files) == n and view.files[f"{n - 1:064x}"].state == "part"
        return best

    assert took(8000) < 6 * took(2000)


# -- review fixes S7, S10, S11 (2026-12-21) ----------------------------------------------------------------------------

def test_a_user_s_word_overrules_every_other_that_disagrees():
    """S7: a live user settlement overrules every non-user settlement that disagrees with it, on every computer, even
    one that names nothing in `replaces`; only two user settlements that disagree are a conflict."""
    x = rec("openalex", "W9001", doi="10.5555/x.1")
    y = rec("openalex", "W9002", doi="10.5555/y.1")
    u = ided(S1, x, "user", at=0)
    view = View([filed(S1), u, ided(S1, y, "auto", by="c-0000000b", at=10), ided(S1, x, "agent", at=5)])
    f = view.files[S1]
    assert (f.state, f.key, f.by) == ("identified", "doi:10.5555/x.1", "user")
    assert sorted(e["by"] for e in f.settled) == ["agent", "user"]
    part = event("part", sha256=S1, relation="version", of={"identifiers": ["doi:10.5555/x.1"]}, replaces=[])
    part["by"] = "user"
    assert View([filed(S1), seen(A, records=[x]), part, ided(S1, y, "auto", at=10)]).files[S1].state == "part"
    assert View([filed(S1), u, ided(S1, y, "user", at=20)]).files[S1].state == "conflict"
    assert View([filed(S1), ided(S1, x, "auto"), ided(S1, y, "agent", at=5)]).files[S1].state == "conflict"


def test_a_record_crossing_a_distinct_pair_joins_no_paper():
    """S11: a record that carries both identifiers of a distinct pair is kept apart from both papers (never merged
    into one by its key), its run's sighting is known by its run, and the view lists it; two papers a distinct pair
    holds apart that share a key aren't merged either."""
    r1 = rec("openalex", "W9001", doi="10.5555/a.1")
    r2 = rec("openalex", "W9002", doi="10.5555/b.1")
    bad = rec("crossref", "10.5555/a.1", doi="10.5555/a.1", version_dois=["10.5555/b.1"])
    d = event("distinct", a="doi:10.5555/a.1", b="doi:10.5555/b.1")
    view = View([seen(A, lit_id="W0001", records=[r1]), seen(A, lit_id="W0002", records=[r2]),
                 seen(B, lit_id="W0003", records=[bad]), d])
    assert view.paper_of("doi:10.5555/b.1").key == "doi:10.5555/b.1"
    assert [r["source_id"] for r in view.paper_of("doi:10.5555/a.1").records] == ["W9001"]
    assert view.crossing == [("crossref", "10.5555/a.1")]
    assert [s.paper for s in view.sightings if s.lit_id == "W0003"] == ["run:proj-b/notes/lit/searches/run/W0003"]

    p1 = rec("openalex", "W9011", doi="10.5555/x.1", pmid="11")
    p2 = rec("crossref", "10.5555/x.1", doi="10.5555/x.1", pmid="22")
    view = View([seen(A, lit_id="W0001", records=[p1]), seen(B, lit_id="W0002", records=[p2]),
                 event("distinct", a="pmid:11", b="pmid:22")])
    assert [r["source_id"] for r in view.papers["doi:10.5555/x.1"].records] == ["10.5555/x.1"]
    assert view.crossing == [("openalex", "W9011")]


def test_a_person_s_no_drops_a_later_non_user_id_of_that_paper():
    """After the re-check: identify's view can predate a run's `confirm no` on the same computer, so its auto id for
    the refused paper lands after the refusal; the view drops it whenever it was written, and a person's own word on
    that paper still counts."""
    f = "3" * 64
    r = rec("openalex", "W9001", doi="10.5555/p.1")
    no = event("not-this-paper", at=5, sha256=f, withdraws=[],
               **{"from": {"project": A, "run": "notes/lit/searches/run", "lit_id": "W0001", "line": "t r"}})
    v = View([seen(A, records=[r]), filed(f), no, ided(f, r, "auto", at=10)])
    assert v.files[f].state != "identified"
    v = View([seen(A, records=[r]), filed(f), no, ided(f, r, "user", at=10)])
    assert v.files[f].state == "identified"
