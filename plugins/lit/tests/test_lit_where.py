"""Whether a project uses the collection, and where a file of it is (collection wiring spec §2): each state of a
project, with the reason in words; each answer for a SHA-256, on one computer and on two; an event of an older lit,
which doesn't say whether the file was whole; and what a command that stores a file asks first."""
import hashlib
import json
import os
from datetime import timedelta

import pytest

import lit_collection
import lit_collection_db
import lit_paths
import lit_store
import lit_where
from build_fixture import git, write
from collection_kit import coll, computer, events, project, roots, run_in, set_collection  # noqa: F401
from lit_paths import LitError
from lit_store import Store, moment

DATA = b"%PDF-1.4 an invented paper on widgets"
SHA = hashlib.sha256(DATA).hexdigest()
HERE = {"path": "notes/lit/pdfs/doe2019.pdf", "sources": False}


def stored(coll, tmp_path, data=DATA) -> str:
    """Invented bytes put in the collection's files/, without an event; their SHA-256."""
    src = tmp_path / "src.pdf"
    src.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    assert lit_collection.Collection(coll).store(src, sha, "pdf")
    return sha


def said(sha=SHA, **more) -> str:
    """This computer's `file` event about a file; its ID."""
    return lit_collection.open_collection().append("file", sha256=sha, bytes=len(DATA), ext="pdf", pages=None,
                                                   **{"from": dict(HERE)}, **more)


def gone(coll, sha=SHA) -> None:
    path = coll / "files" / f"{sha}.pdf"
    path.unlink()


# -- a project ---------------------------------------------------------------------------------------------------------

def test_a_project_declared_in_uses_the_collection(coll, tmp_path):
    p = project(tmp_path / "work")
    u = lit_where.use(p / "notes")
    assert (u.state, u.why, u.uses) == ("in", "", True)
    assert u.coll.folder == coll and u.project.name == "proj-a" and u.project.roots == roots(p)


def test_out_and_undeclared(coll, tmp_path):
    for name, declared, state, why in (("proj-b", "out", "out", "proj-b is declared out"),
                                       ("proj-c", None, "undeclared", "proj-c hasn't declared")):
        u = lit_where.use(project(tmp_path / "work", name, declared))
        assert u.state == state and why in u.why and not u.uses and u.coll is None
    plain = tmp_path / "plain"
    plain.mkdir()
    u = lit_where.use(plain)
    assert u.state == "undeclared" and "outside git" in u.why


def test_no_collection_set_asks_nothing_of_the_project(tmp_path, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the project was looked at with no collection set")
    monkeypatch.setattr(lit_where.lit_project, "project_of", never)
    u = lit_where.use(tmp_path)
    assert u.state == "unset" and not u.uses and "no collection is set" in u.why


def test_a_folder_reached_through_a_link(coll, tmp_path):
    p = project(tmp_path / "work")
    (tmp_path / "via").symlink_to(p, target_is_directory=True)
    u = lit_where.use(tmp_path / "via" / "notes")
    assert u.state == "link" and not u.uses and str(tmp_path / "via") in u.why


def test_a_folder_that_can_t_be_reached(coll, tmp_path):
    p, out = project(tmp_path / "work"), project(tmp_path / "work", "proj-b", "out")
    set_collection(tmp_path / "elsewhere")
    u = lit_where.use(p)
    assert u.state == "unreachable" and u.uses and str(tmp_path / "elsewhere") in u.why and u.coll is None
    assert not (tmp_path / "elsewhere").exists()
    assert lit_where.use(out).state == "out"                # a project that doesn't use it isn't stopped by that


def test_settings_or_a_declaration_that_can_t_be_read_stop_a_store_too(coll, tmp_path):
    """lit can't tell then whether the project uses the collection: storing in the project could make a second
    place."""
    p = project(tmp_path / "work")
    write(p / "lit.toml", 'collection = "perhaps"\n')
    u = lit_where.use(p)
    assert u.state == "unreachable" and "lit.toml" in u.why
    write(p / "lit.toml", 'collection = "in"\n')
    (lit_paths.config_dir() / "settings.toml").write_text('colour = "red"\n')
    u = lit_where.use(p)
    assert u.state == "unreachable" and "colour" in u.why


def test_blocked_is_the_same_answer_from_the_database_s_events(coll, tmp_path):
    """A checkout whose lit.toml is older than the project's going out."""
    p = project(tmp_path / "work")
    c = lit_collection.open_collection()
    c.append("project-out", project={"name": "proj-a", "roots": list(roots(p))}, commit=None)
    u = lit_where.use(p)
    assert u.state == "blocked" and not u.uses and u.coll is None
    assert lit_where.blocked(u.project, lit_collection_db.current(c).index) in u.why
    c.append("project-in", project={"name": "proj-a", "roots": list(roots(p))})
    assert lit_where.use(p).state == "in" and lit_where.blocked(u.project, lit_collection_db.current(c).index) is None


def test_another_project_s_going_out_doesn_t_block(coll, tmp_path):
    p, b = project(tmp_path / "work"), project(tmp_path / "work", "proj-b", "out")
    lit_collection.open_collection().append("project-out", project={"name": b.name, "roots": []}, commit=None)
    assert lit_where.use(p).state == "in"


@pytest.mark.parametrize("how", ["the folder renamed", "a clone"])
def test_a_project_that_went_out_is_out_under_another_name_too(coll, tmp_path, monkeypatch, how):
    """In a checkout with an older `in`, whatever its folder is called. A commit that says `in` later opens it again."""
    p, q = project(tmp_path / "work"), tmp_path / "work" / "renamed"
    ident = {"name": p.name, "roots": list(roots(p))}
    if how == "a clone":
        git(tmp_path, "clone", "-q", str(p), str(q))
    else:
        p.rename(q)
    assert lit_where.use(q).state == "in"
    c = lit_collection.open_collection()
    c.append("project-out", project=ident, commit=None)
    u = lit_where.use(q)
    assert u.state == "blocked" and "a project with the same first commit, proj-a, was declared out on" in u.why
    c.append("project-in", project={"name": "third", "roots": ident["roots"]})
    assert lit_where.use(q).state == "blocked"              # another project came in: this one is still hidden
    later(monkeypatch, q)
    assert lit_where.use(q).state == "in"
    with monkeypatch.context() as m:                        # it went out again after that commit, from another copy
        then = lit_store._now() + timedelta(minutes=2)
        m.setattr(lit_store, "_now", lambda: then)
        c.append("project-out", project={"name": "third", "roots": ident["roots"]}, commit=None)
    assert "third, was declared out on" in lit_where.use(q).why


def later(monkeypatch, p) -> None:
    """The project's lit.toml committed again, a minute from now."""
    write(p / "lit.toml", '# still\ncollection = "in"\n')
    with monkeypatch.context() as m:
        m.setenv("GIT_COMMITTER_DATE", (lit_store._now() + timedelta(minutes=1)).isoformat())
        git(p, "commit", "-qam", "in")


def test_mark_tells_a_project_s_declaration_once(coll, tmp_path, monkeypatch):
    """`project-out` only for one that the index still shows, by a file or by a run's paper."""
    c = lit_collection.open_collection()

    def mark(p):
        return lit_where.mark(c, lit_where.Index(c), lit_where.lit_project.project_of(p))
    paper, plain, never = (project(tmp_path / "work", n, "out") for n in ("proj-b", "proj-c", "proj-d"))
    c.append("paper", project={"name": "proj-b", "roots": list(roots(paper))}, run="r", lit_id="W0001", records=[])
    c.append("file", sha256=SHA, **{"from": {**HERE, "project": {"name": "proj-c", "roots": list(roots(plain))}}})
    assert [mark(p) for p in (paper, plain, never) * 2] == ["project-out", "project-out", None, None, None, None]
    write(plain / "lit.toml", 'collection = "in"\n')
    assert mark(plain) is None                              # not committed since it went out
    later(monkeypatch, plain)
    assert mark(plain) == "project-in" and mark(plain) is None
    assert mark(project(tmp_path / "work", "proj-e", None)) is None


def test_an_older_branch_that_says_out_doesn_t_take_the_project_out(coll, tmp_path, monkeypatch):
    """A worktree on a branch from before the project joined; the newest declaration counts, committed or not."""
    p, tree = project(tmp_path / "work", declared="out"), tmp_path / "tree"
    git(p, "worktree", "add", "-q", "-b", "side", str(tree))
    later(monkeypatch, p)
    c = lit_collection.open_collection()
    c.append("file", sha256=SHA, **{"from": {**HERE, "project": {"name": p.name, "roots": list(roots(p))}}})

    def mark(folder):
        return lit_where.mark(c, lit_where.Index(c), lit_where.lit_project.project_of(folder))
    assert lit_where.use(tree).state == "out" and mark(tree) is None and lit_where.use(p).state == "in"
    write(tree / "lit.toml", '# again\ncollection = "out"\n')                  # said now: not committed yet
    assert mark(tree) == "project-out"
    c.append("project-in", project={"name": p.name, "roots": list(roots(p))})
    git(tree, "checkout", "-q", "--", "lit.toml")
    assert mark(tree) is None
    git(tree, "merge", "-q", "main")
    write(tree / "lit.toml", 'collection = "out"\n')
    git(tree, "commit", "-qam", "out")                      # by a clock that is behind, on top of the `in`
    assert mark(tree) == "project-out"


def test_an_out_is_told_also_when_another_branch_said_out_later(coll, tmp_path, monkeypatch):
    p, tree = project(tmp_path / "work", declared="out"), tmp_path / "tree"
    git(p, "worktree", "add", "-q", "-b", "side", str(tree))
    write(p / "lit.toml", '# still\ncollection = "out"\n')
    git(p, "commit", "-qam", "out, with a reason")
    c = lit_collection.open_collection()
    c.append("file", sha256=SHA, **{"from": {**HERE, "project": {"name": p.name, "roots": list(roots(p))}}})
    assert lit_where.mark(c, lit_where.Index(c), lit_where.lit_project.project_of(tree)) == "project-out"


def test_the_database_is_never_opened(coll, tmp_path, monkeypatch):

    def never(*a, **k):
        raise AssertionError("the database was opened")
    monkeypatch.setattr(lit_collection_db, "open_db", never)
    p = project(tmp_path / "work")
    stored(coll, tmp_path)
    said()
    assert lit_where.use(p).answer(SHA).state == "here"


# -- a file ------------------------------------------------------------------------------------------------------------

def test_here_with_its_path_and_times(coll, tmp_path):
    p = project(tmp_path / "work")
    stored(coll, tmp_path)
    path = coll / "files" / f"{SHA}.pdf"
    os.utime(path, (1_700_000_000, 1_700_000_000))
    a = lit_where.use(p).answer(SHA)                        # no event names it yet: a command stopped before that
    assert (a.state, a.path, a.first) == ("here", path, None)
    assert moment(a.stored).timestamp() == 1_700_000_000
    said()
    said()
    a = lit_where.use(p).answer(SHA)
    assert a.state == "here" and a.first == events(coll)[0]["time"]


def test_no_event_and_no_file(coll, tmp_path):
    u = lit_where.use(project(tmp_path / "work"))
    assert u.answer(SHA) == lit_where.Answer("no")
    for bad in ("", "*", "0" * 63, "../" + "0" * 61):
        assert u.answer(bad).state == "no"


def test_only_a_sha256_is_looked_up(coll, tmp_path, monkeypatch):
    """What a run's log says is only text: no file outside files/ is read for it."""
    u, read = lit_where.use(project(tmp_path / "work")), []
    (coll / "secret.pdf").write_bytes(DATA)
    monkeypatch.setattr(lit_where.lit_retrieval, "digest", lambda path: read.append(path) or "")
    assert u.answer("../secret").state == "no" and read == []


def test_a_link_in_files_is_no_file_of_the_collection(coll, tmp_path):
    """What it leads to can be a person's own file, whose mode isn't lit's to change."""
    u, mine = lit_where.use(project(tmp_path / "work")), tmp_path / "mine.pdf"
    mine.write_bytes(DATA)
    mine.chmod(0o640)
    (coll / "files" / f"{SHA}.pdf").symlink_to(mine)
    assert u.answer(SHA).state == "no" and u.coll.file_path(SHA) is None
    u.coll.clean_parts()
    assert mine.stat().st_mode & 0o777 == 0o640 and u.coll.strays() == [f"files/{SHA}.pdf"]
    assert u.coll.store(mine, SHA, "pdf") is None and (coll / "files" / f"{SHA}.pdf").is_symlink()
    assert SHA not in lit_collection_db.current(u.coll).view.here.files


def test_a_file_that_goes_while_it_is_read_is_gone(coll, tmp_path, monkeypatch):
    stored(coll, tmp_path)
    said()
    u = lit_where.use(project(tmp_path / "work"))
    monkeypatch.setattr(lit_where.lit_retrieval, "digest", lambda path: path.unlink() or path.stat())
    assert u.answer(SHA).state == "gone"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_file_that_can_t_be_read(coll, tmp_path):
    p = project(tmp_path / "work")
    stored(coll, tmp_path)
    said(whole=False)
    path = coll / "files" / f"{SHA}.pdf"
    path.chmod(0)
    u = lit_where.use(p)
    assert u.answer(SHA) == lit_where.Answer("unreadable", None, events(coll)[0]["time"])
    assert lit_where.whole_now(u.coll, u.index) == 0        # and the command goes on


def test_a_new_event_for_a_file_that_arrived(coll, tmp_path):
    """It says what this computer's latest event says, but none about a project that is out."""
    c, mine, out = lit_collection.open_collection(), project(tmp_path / "work"), {"name": "proj-out", "roots": []}
    for own, name in ((False, "proj-a"), (True, "proj-a"), (False, "proj-out")):
        where = {**HERE, "project": {"name": name, "roots": list(roots(mine)) if name == "proj-a" else []}}
        c.append("file", sha256=SHA, bytes=3, ext="pdf", pages=2, whole=False, **{"from": where},
                 **({"own": True} if own else {}))
    c.append("project-out", project=out, commit=None)
    assert lit_where.whole_now(c, lit_where.Index(c)) == 0
    stored(coll, tmp_path)
    assert lit_where.whole_now(c, lit_where.Index(c)) == 1 and lit_where.whole_now(c, lit_where.Index(c)) == 0
    e = events(coll, "file")[-1]
    assert (e["from"]["project"]["name"], e["own"], e["whole"], e["pages"]) == ("proj-a", True, True, 2)
    c.append("project-out", project={"name": "proj-a", "roots": list(roots(mine))}, commit=None)
    (coll / "index" / f"{c.computer()}.jsonl").write_text("".join(
        json.dumps(e) + "\n" for e in events(coll) if not e.get("whole")))
    assert lit_where.whole_now(c, lit_where.Index(c)) == 0


def test_a_file_that_was_whole_here_is_gone(coll, tmp_path):
    p = project(tmp_path / "work")
    stored(coll, tmp_path)
    said(whole=True)
    gone(coll)
    a = lit_where.use(p).answer(SHA)
    assert (a.state, a.path, a.stored) == ("gone", None, None) and a.first == events(coll)[0]["time"]


def test_an_annotated_file_is_gone_not_arriving(coll, tmp_path):
    p = project(tmp_path / "work")
    stored(coll, tmp_path)
    said(whole=True)
    path = coll / "files" / f"{SHA}.pdf"
    path.unlink()
    path.write_bytes(DATA + b" and a note")                 # saved over by a program that replaces the file
    a = lit_where.use(p).answer(SHA)
    assert a.state == "gone" and a.path is None


def test_an_older_event_of_this_computer_counts_as_whole(coll, tmp_path):
    p = project(tmp_path / "work")
    said()
    assert lit_where.use(p).answer(SHA).state == "gone"


def test_a_file_another_computer_stored_is_arriving_here(coll, tmp_path, monkeypatch):
    p = project(tmp_path / "work")
    computer(monkeypatch, tmp_path, "host-b")
    set_collection(coll)
    said(whole=True)
    computer(monkeypatch, tmp_path, "host-c")
    assert lit_where.use(p).answer(SHA).state == "arriving"
    (coll / "files" / f"{SHA}.pdf").write_bytes(DATA[:9])   # part-written
    assert lit_where.use(p).answer(SHA).state == "arriving"
    said(whole=False)                                       # this computer's own event about its partial copy
    assert lit_where.use(p).answer(SHA).state == "arriving"
    (coll / "files" / f"{SHA}.pdf").write_bytes(DATA)
    assert lit_where.use(p).answer(SHA).state == "here"
    said(whole=True)
    gone(coll)
    assert lit_where.use(p).answer(SHA).state == "gone"


def test_the_first_event_is_the_earliest_of_any_computer(coll, tmp_path, monkeypatch):
    p = project(tmp_path / "work")
    said()
    first = events(coll)[0]["time"]
    computer(monkeypatch, tmp_path, "host-b")
    said()
    a = lit_where.use(p).answer(SHA)
    assert a.first == first and a.state == "gone"           # host-b's own older event says it was whole


def test_an_unfinished_last_line_is_skipped(coll, tmp_path):
    p = project(tmp_path / "work")
    said()
    [index] = (coll / "index").iterdir()
    with index.open("a") as fh:
        fh.write('{"id": "' + index.stem + ':2", "kind": "fi')
    assert lit_where.use(p).answer(SHA).state == "gone"


# -- once a command, and before a file is stored -----------------------------------------------------------------------

def test_a_run_s_command_asks_once(coll, tmp_path, monkeypatch):
    run = run_in(project(tmp_path / "work"), n=0)
    real, asked = lit_where.lit_project.project_of, []
    monkeypatch.setattr(lit_where.lit_project, "project_of", lambda *a: asked.append(a) or real(*a))
    store = Store(run)
    assert lit_where.of(store) is lit_where.of(store) and lit_where.of(store).state == "in" and len(asked) == 1
    assert lit_where.of(Store(run)).state == "in" and len(asked) == 2


def test_need_stops_a_command_before_it_stores(coll, tmp_path):
    p = project(tmp_path / "work")
    run = run_in(p, n=0)
    assert lit_where.need(Store(run)).state == "in"
    set_collection(tmp_path / "elsewhere")
    with pytest.raises(LitError) as e:
        lit_where.need(Store(run))
    assert e.value.exit_code == 2
    assert "no file was downloaded or changed" in str(e.value) and str(tmp_path / "elsewhere") in str(e.value)
    write(p / "lit.toml", 'collection = "out"\n')
    git(p, "commit", "-qam", "out")
    assert lit_where.need(Store(run)).state == "out"        # it stores in the run, as before
    set_collection("")
    assert lit_where.need(Store(run)).state == "unset"
