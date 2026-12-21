"""Runs write to the collection (collection spec §3.1, §2.6): `paper` events with index records only, from
records.jsonl, written again only when they change; absorbed lit IDs; `decision` events as the views show them, so an
unjudged pilot or sample paper is never revealed; a project not declared in writes nothing (said once); no setting,
nothing at all; an unreachable collection said once; `status` writes nothing; `sync` leaves the run folder unchanged
and refuses a run not in; a project declared out later gets its `project-out`."""
import lit_criteria
import lit_paths
import lit_project
import lit_screen
from build_fixture import git
from collection_kit import (coll, events, lit, project, roots, run_in, set_collection,  # noqa: F401 - coll: fixture
                            snapshot)
from lit_store import Store
from screen_kit import FULL, file, judge, read, record

RUN = "notes/lit/searches/run"
NOT_DECLARED = "hasn't declared whether it is in lit's collection"


def ident(p) -> dict:
    return {"name": p.name, "roots": list(roots(p))}


def index_files(folder) -> list:
    return sorted((folder / "index").iterdir()) if (folder / "index").is_dir() else []


def latest(folder, kind="decision") -> dict:
    """The latest event of each subject: (lit ID, stage) for decisions, lit ID for papers."""
    out = {}
    for e in events(folder, kind):
        out[(e["lit_id"], e["stage"]) if kind == "decision" else e["lit_id"]] = e
    return out


def test_paper_events_carry_index_records_only(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p, n=0)
    with Store.open(run, "search") as store:
        store.add_records([record(1, pmid="77", openalex="W9001", version_dois=["10.5555/v.1"])], strand="s1")
        store.add_records([{"source": "known", "source_id": "k1", "fields": {"title": "A known widget paper"}},
                           {"source": "web", "source_id": "https://example.org/k1",
                            "fields": {"title": "A known widget paper", "doi": "10.5555/maybe.wrong"}}], known="k1")
        store.add_records([record(3)], strand="s1")
        store.add_records([record(3)], strand="w1")
    assert events(coll, "paper") == []
    assert lit("merge", run) == 0
    papers = latest(coll, "paper")
    assert sorted(papers) == ["W0001", "W0002", "W0003"] and len(events(coll, "paper")) == 3
    one = papers["W0001"]
    assert one["run"] == RUN and one["project"] == ident(p)
    [r] = one["records"]
    assert r["source"] == "openalex" and r["fields"]["pmid"] == "77" and r["fields"]["version_dois"] == ["10.5555/v.1"]
    assert one["found_by"] == ["s1"] and one["absorbed"] == []
    two = papers["W0002"]
    assert two["records"] == [] and two["found_by"] == ["known"] and two["title"] == "A known widget paper"
    assert papers["W0003"]["found_by"] == ["s1", "w1"]


def test_a_changed_field_writes_the_paper_again_and_nothing_else(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p)
    first = events(coll)
    assert len(first) == 3
    with Store.open(run, "abstracts") as store:
        store.add_records([record(2, abstract="A new abstract about widgets and gizmos in towns.")])
    new = events(coll)[len(first):]
    assert [(e["kind"], e["lit_id"]) for e in new] == [("paper", "W0002")]
    assert new[0]["records"][0]["fields"]["abstract"].startswith("A new abstract")
    assert lit("merge", run) == 0
    assert len(events(coll)) == len(first) + 1


def test_absorbed_ids_go_with_the_paper(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p)
    assert lit("link", run, "W0001", "W0003") == 0
    one = latest(coll, "paper")["W0001"]
    assert one["absorbed"] == ["W0003"]
    import lit_collection
    import lit_collection_db
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        assert sorted(s.lit_id for s in db.view.sightings) == ["W0001", "W0002"]


def test_decisions_as_the_views_show_them(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p, n=7)
    (run / "criteria.md").write_text(FULL.replace("pilot = 0", "pilot = 2\nsample = 2"), encoding="utf-8")
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        store.set_screening({"seed": "cd" * 16, "pilot": ["W0001", "W0002"]})
        judge(store, "W0001", "include", "include")
        judge(store, "W0002", "exclude:no-towns", "exclude:no-towns")
        for n in range(3, 7):
            judge(store, f"W{n:04d}", "exclude:no-towns", "exclude:no-towns")
        judge(store, "W0007", "include", "include")
    with Store.open(run, "status") as store:
        sample = lit_screen.load(store).sample()
    assert len(sample) == 2 and set(sample) < {"W0003", "W0004", "W0005", "W0006"}
    got = latest(coll)
    for w in ("W0001", "W0002"):                                      # the pilot, judged by agents, not the user
        assert got[(w, "abstract")]["state"] == {"kind": "undecided", "by": "", "code": "", "waiting": False,
                                                 "hidden": False}
    for w in sample:
        assert got[(w, "abstract")]["state"] == {"kind": "exclude", "by": "agents", "code": "", "waiting": False,
                                                 "hidden": True}
    for w in {"W0003", "W0004", "W0005", "W0006"} - set(sample):
        assert got[(w, "abstract")]["state"]["code"] == "no-towns"
    assert not [e for e in events(coll, "decision") if e["lit_id"] in sample and e["state"]["code"]]
    assert not [e for e in events(coll, "decision") if "why" in e["state"] or "why" in e]
    assert [w for (w, stage) in got if stage == "fulltext"] == ["W0007"]
    assert got[("W0007", "abstract")]["state"]["kind"] == "forward"

    with Store.open(run, "screen") as store:
        for w in sample:
            judge(store, w, person="exclude:no-towns")
    got = latest(coll)
    for w in sample:
        assert got[(w, "abstract")]["state"] == {"kind": "exclude", "by": "person", "code": "no-towns",
                                                 "waiting": False, "hidden": False}

    file(run, 7)
    with Store.open(run, "screen") as store:
        read(store, "W0007", "include")
    assert latest(coll)[("W0007", "fulltext")]["state"]["kind"] == "include"
    assert [w for (w, stage) in latest(coll) if stage == "fulltext"] == ["W0007"]


def test_a_project_not_declared_in_writes_nothing(coll, tmp_path, capsys):
    work = tmp_path / "work"
    c = project(work, "proj-c", None)
    run = run_in(c)
    capsys.readouterr()
    assert lit("merge", run) == 0
    assert index_files(coll) == []
    said = [x for x in capsys.readouterr().err.splitlines() if "collection" in x]
    assert len(said) == 1 and NOT_DECLARED in said[0]
    assert f'add the line collection = "in" to {c.resolve() / "lit.toml"}' in said[0]

    b = project(work, "proj-b", "out")
    run = run_in(b)
    assert lit("merge", run) == 0
    assert index_files(coll) == []
    assert "collection" not in capsys.readouterr().err

    plain = tmp_path / "plain"
    run = run_in(plain)
    capsys.readouterr()
    assert lit("merge", run) == 0
    said = [x for x in capsys.readouterr().err.splitlines() if "collection" in x]
    assert len(said) == 1 and "can't tell this run's project" in said[0]
    assert index_files(coll) == []


def test_without_a_setting_nothing_happens(tmp_path, monkeypatch, capsys):
    def never(*a, **k):
        raise AssertionError("project_of called with no collection set")
    monkeypatch.setattr(lit_project, "project_of", never)
    run = run_in(tmp_path)
    assert lit("merge", run) == 0
    assert "collection" not in capsys.readouterr().err
    lit_paths.config_dir().mkdir(parents=True, exist_ok=True)
    (lit_paths.config_dir() / "settings.toml").write_text('library_search = "https://example.org/find"\n')
    lit("merge", run)
    assert "collection" not in capsys.readouterr().err


def test_an_unreachable_collection_is_said_once(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    set_collection("")
    plain_run = run_in(project(tmp_path / "other"))
    set_collection(tmp_path / "gone")
    run = run_in(p)
    capsys.readouterr()
    assert lit("merge", run) == 0
    said = [x for x in capsys.readouterr().err.splitlines() if "collection" in x]
    assert len(said) == 1 and "can't be reached" in said[0] and f"lit collection sync {run}" in said[0]
    lit("merge", plain_run)
    assert sorted(snapshot(run)) == sorted(snapshot(plain_run))
    assert not (tmp_path / "gone").exists()


def test_status_writes_nothing(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p)
    before = events(coll)
    assert lit("status", run) == 0
    assert events(coll) == before


def test_sync_leaves_the_run_folder_unchanged(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    set_collection("")
    run = run_in(p)
    (run / "criteria.md").write_text(FULL, encoding="utf-8")
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        judge(store, "W0001", "include", "include")
    set_collection(coll)
    assert events(coll) == []
    before = snapshot(run)
    capsys.readouterr()
    assert lit("collection", "sync", run) == 0
    assert snapshot(run) == before
    assert capsys.readouterr().out.splitlines() == [f"sync: proj-a, {RUN}: 3 papers, 4 decisions written"]
    written = events(coll)
    assert lit("collection", "sync", run) == 0
    assert events(coll) == written
    assert capsys.readouterr().out.splitlines() == [f"sync: proj-a, {RUN}: nothing new"]
    assert lit("merge", run) == 0                         # what the hook would write: nothing more
    assert events(coll) == written


def test_sync_refuses_a_run_not_in(coll, tmp_path, capsys):
    c = project(tmp_path / "work", "proj-c", None)
    run = run_in(c)
    capsys.readouterr()
    assert lit("collection", "sync", run) == 2
    out = capsys.readouterr().out
    assert str(run) in out and NOT_DECLARED in out and 'add the line collection = "in"' in out
    assert index_files(coll) == []
    assert lit("collection", "sync", tmp_path / "work") == 2
    assert "not a lit run folder" in capsys.readouterr().err


def test_a_run_in_a_project_declared_out_later(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p)
    n = len(events(coll))
    (p / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    git(p, "commit", "-qam", "out")
    assert lit("merge", run) == 0
    new = events(coll)[n:]
    assert [e["kind"] for e in new] == ["project-out"] and new[0]["project"] == ident(p)
    with Store.open(run, "abstracts") as store:
        store.add_records([record(2, abstract="Changed while the project is out.")])
    assert events(coll)[n:] == new


def test_run_events_are_the_hook_s(coll, tmp_path):
    import lit_collection_runs
    p = project(tmp_path / "work")
    run = run_in(p)
    with Store.open(run, "status") as store:
        pairs = lit_collection_runs.run_events(store, lit_project.project_of(run))
    assert [(payload["kind"], payload["lit_id"]) for _, payload in pairs] == [("paper", f"W000{n}") for n in (1, 2, 3)]
    assert [s for s, _ in pairs] == [f"paper|proj-a|{','.join(roots(p))}|{RUN}|W000{n}" for n in (1, 2, 3)]


def test_an_error_in_the_hook_never_changes_the_command_s_exit(coll, tmp_path, monkeypatch, capsys):
    """S3: any error in the hook is said once, with `lit collection sync`, and the command's exit stays its own."""
    import sqlite3

    import lit_collection_db
    import pytest
    from lit_paths import LitError
    p = project(tmp_path / "work")
    run = run_in(p)

    def full(self):
        raise sqlite3.OperationalError("database or disk is full")
    monkeypatch.setattr(lit_collection_db.Database, "_update", full)
    capsys.readouterr()
    assert lit("merge", run) == 0
    said = [x for x in capsys.readouterr().err.splitlines() if "collection" in x]
    assert said == [f"lit: collection: OperationalError: database or disk is full; the run's own record is complete: "
                    f"lit collection sync {run} writes it there later"]

    def odd(self):
        raise RuntimeError("an invented failure")
    monkeypatch.setattr(lit_collection_db.Database, "_update", odd)
    with pytest.raises(LitError, match="the command's own error"):
        with Store.open(run, "merge"):
            raise LitError("the command's own error")
    assert "RuntimeError: an invented failure" in capsys.readouterr().err


def test_the_hook_never_waits_for_the_database(coll, tmp_path, capsys):
    """S4: while another command holds this computer's database lock, a run's hook says so once and goes on; sync
    writes the run later."""
    import fcntl
    import threading

    import lit_collection_db
    p = project(tmp_path / "work")
    run = run_in(p)
    n = len(events(coll))
    lock = lit_collection_db.folder() / "collection.lock"
    capsys.readouterr()
    with lock.open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        safety = threading.Timer(20, lambda: fcntl.flock(fh, fcntl.LOCK_UN))     # lets a hook that waits go on
        safety.start()
        try:
            with Store.open(run, "abstracts") as store:
                store.add_records([record(2, abstract="An abstract written while the database was busy.")])
        finally:
            safety.cancel()
    said = [x for x in capsys.readouterr().err.splitlines() if "collection" in x]
    assert len(said) == 1 and "busy" in said[0] and f"lit collection sync {run} writes it there later" in said[0]
    assert len(events(coll)) == n
    assert lit("collection", "sync", run) == 0
    assert [e["lit_id"] for e in events(coll)[n:]] == ["W0002"]


# -- review fixes S8, S9 (2026-12-21) ----------------------------------------------------------------------------------

def test_a_full_text_decision_follows_a_paper_that_drops_out(coll, tmp_path):
    """S8: a paper included at full text, then excluded by the user on title and abstract: the collection's full-text
    state becomes out. A paper never decided at full text writes no full-text event."""
    p = project(tmp_path / "work")
    run = run_in(p, n=2)
    (run / "criteria.md").write_text(FULL, encoding="utf-8")
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        judge(store, "W0001", "include", "include")
        judge(store, "W0002", "exclude:no-towns", "exclude:no-towns")
    file(run, 1)
    with Store.open(run, "screen") as store:
        read(store, "W0001", "include")
    assert latest(coll)[("W0001", "fulltext")]["state"]["kind"] == "include"
    with Store.open(run, "screen") as store:
        judge(store, "W0001", person="exclude:no-towns")
    got = latest(coll)
    assert got[("W0001", "fulltext")]["state"] == {"kind": "out", "by": "", "code": "", "waiting": False,
                                                   "hidden": False}
    assert ("W0002", "fulltext") not in got


def test_two_copies_of_one_run_don_t_rewrite_each_other(coll, tmp_path):
    """S9: a main checkout and a worktree on another branch hold one run with a paper that differs; each compares
    with its own last write, so after the first round neither writes it again."""
    p = project(tmp_path / "work")
    run = run_in(p)
    git(p, "add", "-A")
    git(p, "commit", "-qm", "run")
    assert lit("merge", run) == 0
    wt = tmp_path / "wt"
    git(p, "worktree", "add", "-q", "-b", "side", str(wt))
    rw = wt / run.relative_to(p)
    with Store.open(rw, "abstracts") as store:
        store.add_records([record(1, abstract="An abstract only the side branch has.")])
    counts = []
    for _ in range(3):
        assert lit("merge", run) == 0
        assert lit("merge", rw) == 0
        counts.append(len(events(coll, "paper")))
    assert counts[0] == counts[1] == counts[2] == 4
    written = sorted((lit_paths.state_dir() / "collection" / "written").iterdir())
    assert len(written) == 2
    assert not any(str(tmp_path) in path.read_text(encoding="utf-8") for path in written)


def test_a_new_collection_folder_gets_the_run_s_papers(tmp_path, coll):
    """After the re-check: the local record of what a copy of a run wrote is kept per collection, and a subject the
    collection has no event of is always written, so `sync` fills a new collection folder (or an index file restored
    to an older copy)."""
    a = project(tmp_path / "w1", "proj-a", "in")
    ra = run_in(a)
    assert lit("merge", ra) == 0
    assert len(events(coll, "paper")) == 3
    other = tmp_path / "Dropbox" / "lit-collection-2"
    other.mkdir()
    set_collection(other)
    assert lit("collection", "sync", ra) == 0
    assert len(events(other, "paper")) == 3
