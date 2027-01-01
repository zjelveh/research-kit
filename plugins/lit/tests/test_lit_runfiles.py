"""One function finds a paper's file (collection wiring spec §3.1, §3.2): pdfs/<W>.pdf when it is the file that the
paper's line names, else a .prev copy, else the collection; an older file under the paper's name is named, not read; a
file of the collection is looked at again before it is used; its text and page image have names of their own; and
`lit path` says where each paper's files are. Without a collection, pdfs/<W>.pdf is the paper's file, as before."""
import hashlib
import json
import os
import re
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

import lit_collection
import lit_pdf
import lit_retrieval
import lit_runfiles
import lit_store
import lit_where
from collection_kit import (clock, coll, computer, host, lit, page1_pdf, project, run_in,  # noqa: F401
                            set_collection, set_time)
from lit_fake import make_run, pdf_bytes
from lit_store import Store

pytestmark = pytest.mark.needs_poppler
TITLES = {1: ("Widgets in Small Towns: A Field Study", "Jane Doe"),
          2: ("Gizmo Pricing in Rural Counties and Towns", "Rob Roe"),
          3: ("Town Councils and Their Widget Budgets", "Ann Poe")}
SCAN = pdf_bytes([])


def own(n, more="") -> bytes:
    """Paper n's PDF; `more` makes another file of the same paper."""
    title, author = TITLES[n]
    return page1_pdf(title, author, lines=[more] if more else ())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fill(run):
    """Papers W0001 to W0003, each with an index record."""
    import lit_merge
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": f"W900{n}", "fields": {
            "title": title, "authors": [author], "year": 2019, "doi": f"10.5555/w.{n}", "openalex": f"W900{n}"}}
            for n, (title, author) in TITLES.items()], strand="s1")
        lit_merge.merge(store)
    return run


@pytest.fixture
def run(coll, tmp_path):
    """A run of a project that uses the collection."""
    return fill(run_in(project(tmp_path / "work"), n=0))


@pytest.fixture
def plain(tmp_path):
    """A run with no collection set."""
    return fill(make_run(tmp_path))


def line(run, wid, data, *, identity="pass", value="ok (script)", by="script", **more) -> None:
    """The line of a kept file, and the paper's retrieval; the file itself isn't put anywhere."""
    store = Store(run)
    store.log_call(service="download", purpose="fetch", outcome="ok", paper=wid, identity=identity, by=by,
                   request=f"r-{sha(data)[:8]}", sha256=sha(data), size=len(data), **more)
    store.set_retrieval(wid, value)


def here(run, name, data) -> None:
    (run / "pdfs").mkdir(exist_ok=True)
    (run / "pdfs" / name).write_bytes(data)


def collected(tmp_path, data, whole=True) -> str:
    """A file in the collection with its event; the SHA-256."""
    src = tmp_path / "src.pdf"
    src.write_bytes(data)
    c = lit_collection.open_collection()
    c.store(src, sha(data), "pdf")
    c.append("file", sha256=sha(data), bytes=len(data), ext="pdf", pages=3, whole=whole,
             **{"from": {"path": "notes/x.pdf", "sources": False}})
    return sha(data)


def found(run, wid="W0001") -> lit_runfiles.PaperFile:
    return lit_runfiles.paper_file(Store(run), wid)


# -- where the file is -------------------------------------------------------------------------------------------------

def test_the_file_in_the_run_that_the_line_names(run):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    f = found(run)
    assert (f.sha, f.path, f.where, f.why, f.old) == (sha(own(1)), run / "pdfs" / "W0001.pdf", "run", "", None)


def test_a_file_in_the_run_that_no_line_names_is_the_paper_s(run):
    Store(run).set_retrieval("W0001", "ok (script)")
    here(run, "W0001.pdf", own(1))
    f = found(run)
    assert (f.sha, f.where, f.line) == (sha(own(1)), "run", None)


def test_an_older_file_under_the_paper_s_name_isn_t_read(run, coll, tmp_path, capsys):
    """This computer has the file that the paper had before another computer replaced it."""
    new = own(1, "a later version")
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    line(run, "W0001", new)
    collected(tmp_path, new)
    f = found(run)
    assert (f.sha, f.where, f.old) == (sha(new), "collection", run / "pdfs" / "W0001.pdf")
    assert f.path == coll / "files" / f"{sha(new)}.pdf"
    store = Store(run)
    capsys.readouterr()
    assert lit_runfiles.opened(store, "W0001").path == f.path and lit_runfiles.beside(store, "W0001").text
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and "pdfs/W0001.pdf isn't the file that the run's log names for the paper" in err[0]
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == own(1)


@pytest.mark.parametrize("declared", ["out", None])
def test_in_a_project_that_doesn_t_use_the_collection_the_name_decides(coll, tmp_path, declared):
    other = fill(run_in(project(tmp_path / "work", "proj-b", declared), n=0))
    line(other, "W0001", own(2))
    here(other, "W0001.pdf", own(1))
    collected(tmp_path, own(2))
    f = found(other)
    assert (f.sha, f.where, f.old) == (sha(own(1)), "run", None)
    (other / "pdfs" / "W0001.pdf").unlink()
    f = found(other)
    assert f.path is None and f.why == "pdfs/W0001.pdf isn't on this computer" and f.sha == sha(own(2))


def test_with_no_collection_the_name_decides(plain):
    line(plain, "W0001", own(2))
    here(plain, "W0001.pdf", own(1))
    f = found(plain)
    assert (f.sha, f.where, f.old) == (sha(own(1)), "run", None)


@pytest.mark.parametrize("whose", ["changed", "earlier", "another paper's"])
def test_a_file_that_isn_t_read_is_said_to_be_what_it_is(run, whose, capsys):
    """A PDF with notes has bytes that no line names: it isn't an earlier file, and `lit inbox --as` files it."""
    line(run, "W0001", own(1, "an earlier version"))
    line(run, "W0001", own(1))
    line(run, "W0002", own(2))
    here(run, "W0001.pdf", {"changed": own(1) + b"\n% notes\n", "earlier": own(1, "an earlier version"),
                            "another paper's": own(2)}[whose])
    lit_runfiles.opened(Store(run), "W0001")
    err = capsys.readouterr().err
    assert "pdfs/W0001.pdf isn't the file that the run's log names for the paper" in err and "it isn't read" in err
    assert ("one that it had before" in err) == (whose == "earlier")
    assert ("changed since it was filed" in err and "`lit inbox --as`" in err) == (whose == "changed")


def test_a_file_that_was_refused_on_another_computer_is_an_old_copy(run):
    """A person's no, made elsewhere, took the file out of the paper: the copy that is still here isn't its file."""
    line(run, "W0001", own(2))
    here(run, "W0001.pdf", own(2))
    store = Store(run)
    store.log_call(service="download", purpose="fetch", outcome="wrong-paper", paper="W0001", by="person",
                   request="r1", file_sha256=sha(own(2)))
    store.set_retrieval("W0001", "missing: wrong-paper")
    f = found(run)
    assert (f.sha, f.path, f.where, f.old) == ("", None, "none", run / "pdfs" / "W0001.pdf")


def test_a_copy_set_aside_that_is_the_paper_s_file(run):
    line(run, "W0001", own(1))
    here(run, "W0001.prev.pdf", own(2))
    here(run, "W0001.prev-2.pdf", own(1))
    f = found(run)
    assert (f.path, f.where, f.sha) == (run / "pdfs" / "W0001.prev-2.pdf", "prev", sha(own(1)))
    got = lit_runfiles.beside(Store(run), "W0001")
    assert got.text == run / "pdfs" / "W0001.prev-2.txt" and TITLES[1][0] in got.text.read_text()
    assert not (run / "pdfs" / "W0001.txt").exists()


def test_a_paper_whose_retrieval_says_it_has_none(run, tmp_path):
    collected(tmp_path, own(1))
    line(run, "W0001", own(1), value="missing: wrong-paper")
    assert found(run)[1:4] == ("", None, "none")


def test_each_reason_a_file_of_the_collection_can_t_be_opened(run, coll, tmp_path, monkeypatch):
    line(run, "W0001", own(1))
    f = found(run)
    assert (f.where, f.path, f.sha) == ("no", None, sha(own(1)))
    assert "isn't on this computer, and lit's collection doesn't have it" in f.why
    collected(tmp_path, own(1))
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    f = found(run)
    assert (f.where, f.path) == ("gone", None) and "gone from the collection, or not synced back yet" in f.why
    computer(monkeypatch, tmp_path, "host-b")
    f = found(run)
    assert (f.where, f.path) == ("arriving", None) and "not synced here yet" in f.why
    assert lit_collection.open_collection() and f.why.count("20") >= 1                    # the day of its event
    set_collection(tmp_path / "elsewhere")
    f = found(run)
    assert (f.where, f.path, f.sha) == ("unreachable", None, sha(own(1))) and "can't be reached" in f.why


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_file_of_the_collection_that_can_t_be_read(run, coll, tmp_path, monkeypatch):
    line(run, "W0001", own(1))
    (coll / "files" / f"{collected(tmp_path, own(1))}.pdf").chmod(0)
    monkeypatch.setattr(lit_retrieval, "_digests", {})                      # as in the next command
    f = found(run)
    assert (f.where, f.path) == ("unreadable", None) and "in lit's collection, and can't be read" in f.why


def test_the_name_still_doesn_t_decide_while_the_folder_can_t_be_reached(run, tmp_path):
    line(run, "W0001", own(1, "a later version"))
    here(run, "W0001.pdf", own(1))
    set_collection(tmp_path / "elsewhere")
    f = found(run)
    assert f.path is None and f.old == run / "pdfs" / "W0001.pdf"


# -- a second look -----------------------------------------------------------------------------------------------------

def test_a_file_that_isn_t_the_paper_isn_t_used(run, tmp_path, monkeypatch):
    """Two branches gave two papers one ID: the last line names the other one's PDF."""
    collected(tmp_path, own(2))
    line(run, "W0001", own(2))
    assert found(run).where == "collection"
    asked, real = [], lit_pdf.text
    monkeypatch.setattr(lit_pdf, "text", lambda *a, **k: asked.append(a) or real(*a, **k))
    store = Store(run)
    f = lit_runfiles.opened(store, "W0001")
    assert (f.path, f.where) == (None, "doubt") and "file it again with `lit inbox --as`" in f.why
    assert lit_runfiles.opened(store, "W0001") == f and len(asked) == 1                    # once a command
    assert lit_runfiles.beside(store, "W0001") == (None, None)


def test_a_file_that_the_check_would_leave_to_a_person_is_used(run, tmp_path):
    """The check was looser once: a file that it passed then can be a `check` today, which isn't a refusal."""
    data = page1_pdf(TITLES[1][0], "Zed Nobody")
    collected(tmp_path, data)
    line(run, "W0001", data)
    f = lit_runfiles.opened(Store(run), "W0001")
    assert (f.sha, f.where, f.why) == (sha(data), "collection", "")


@pytest.mark.parametrize("identity", ["check", "scan", None])
def test_a_person_s_file_isn_t_looked_at_again(run, tmp_path, identity):
    collected(tmp_path, own(2))
    line(run, "W0001", own(2), identity=identity, by="person")
    assert lit_runfiles.opened(Store(run), "W0001").where == "collection"


def test_a_file_in_the_run_isn_t_looked_at_again(run):
    line(run, "W0001", own(2))
    here(run, "W0001.pdf", own(2))
    assert lit_runfiles.opened(Store(run), "W0001").where == "run"


# -- the text and the page image ---------------------------------------------------------------------------------------

def test_a_text_of_a_file_in_the_run_keeps_its_name(run):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    assert lit_runfiles.beside(Store(run), "W0001") == (None, None)       # made by a command that holds the run only
    with Store.open(run, "merge") as store:
        got = lit_runfiles.beside(store, "W0001")
    assert got == (run / "pdfs" / "W0001.txt", None) and TITLES[1][0] in got.text.read_text()


def test_the_text_of_a_file_in_the_collection_names_the_file(run, coll, tmp_path, monkeypatch):
    collected(tmp_path, own(1))
    line(run, "W0001", own(1))
    here(run, "W0001.txt", b"the text of an earlier file")
    store = Store(run)
    got = lit_runfiles.beside(store, "W0001")
    assert got == (run / "pdfs" / f"W0001-{sha(own(1))[:12]}.txt", None)
    assert TITLES[1][0] in got.text.read_text()
    assert (run / "pdfs" / "W0001.txt").read_bytes() == b"the text of an earlier file"
    monkeypatch.setattr(lit_runfiles.lit_retrieval, "write_beside", None)       # there already: not made again
    assert lit_runfiles.beside(store, "W0001") == got
    assert sorted(p.name for p in (coll / "files").iterdir()) == [f"{sha(own(1))}.pdf"]


def test_a_fresh_clone_without_a_pdfs_folder(run, tmp_path):
    collected(tmp_path, own(1))
    line(run, "W0001", own(1))
    assert not (run / "pdfs").exists()
    assert lit_runfiles.beside(Store(run), "W0001").text.is_file()


def test_a_scan_is_told_by_its_line_then_by_its_image(run, coll, tmp_path):
    collected(tmp_path, SCAN)
    line(run, "W0001", SCAN, identity="scan", value="scan")
    store = Store(run)
    assert lit_runfiles.is_scan(store, "W0001") and not (run / "pdfs").exists()
    got = lit_runfiles.beside(store, "W0001")
    assert got == (None, run / "pdfs" / f"W0001-{sha(SCAN)[:12]}-p1.png") and got.image.read_bytes()[:4] == b"\x89PNG"
    assert sorted(p.name for p in (run / "pdfs").iterdir()) == [got.image.name]               # no temporary file
    assert sorted(p.name for p in (coll / "files").iterdir()) == [f"{sha(SCAN)}.pdf"]     # nothing beside the file
    line(run, "W0002", own(2))
    here(run, "W0002.pdf", own(2))
    assert not lit_runfiles.is_scan(Store(run), "W0002")
    here(run, "W0002-p1.png", b"an image")
    assert lit_runfiles.is_scan(Store(run), "W0002")
    line(run, "W0001", SCAN, identity="scan", value="ok (script)", by="person")             # a confirmed one
    assert lit_runfiles.is_scan(Store(run), "W0001")


def test_a_file_poppler_can_t_read_has_neither(run, tmp_path):
    bad = b"%PDF-1.4\nnot really a pdf\n"
    collected(tmp_path, bad)
    line(run, "W0001", bad, identity="check", value="check")
    assert lit_runfiles.beside(Store(run), "W0001") == (None, None)


def test_examine_writes_a_scan_s_image_where_it_is_told(run, coll, tmp_path):
    path = coll / "files" / f"{collected(tmp_path, SCAN)}.pdf"
    (run / "pdfs").mkdir()
    image = run / "pdfs" / ".collection-1.png"
    assert lit_retrieval.examine(path, image).chars == 0 and image.is_file()
    assert sorted(p.name for p in (coll / "files").iterdir()) == [path.name]


# -- lit path ----------------------------------------------------------------------------------------------------------

def test_lit_path_says_where_the_pdf_and_its_text_are(run, coll, tmp_path, capsys):
    collected(tmp_path, own(1))
    line(run, "W0001", own(1))
    line(run, "W0002", own(2))
    here(run, "W0002.pdf", own(2))
    here(run, "W0002.txt", b"its text")
    before = (run / "commands.jsonl").read_bytes()
    capsys.readouterr()
    assert lit("path", run, "W0001", "W0002", "W0003") == 0
    short = sha(own(1))[:12]
    assert capsys.readouterr().out.splitlines() == [
        f"W0001: {coll}/files/{sha(own(1))}.pdf",
        f"  text: {run.resolve()}/pdfs/W0001-{short}.txt",
        f"W0002: {run.resolve()}/pdfs/W0002.pdf",
        f"  text: {run.resolve()}/pdfs/W0002.txt",
        "W0003: can't be opened here: it has no file (retrieval: not tried)"]
    assert (run / "pdfs" / f"W0001-{short}.txt").is_file() and (run / "commands.jsonl").read_bytes() == before


def test_lit_path_works_while_another_command_holds_the_run(run, tmp_path, capsys):
    """It takes no lock, so it writes no text under a name that a later file can take."""
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    with Store.open(run, "fetch"):
        capsys.readouterr()
        assert lit("path", run, "W0001") == 0
        assert capsys.readouterr().out.splitlines() == [
            f"W0001: {run.resolve()}/pdfs/W0001.pdf", f"  text: none yet: `lit merge {run}` makes it"]
        assert not (run / "pdfs" / "W0001.txt").exists()


def test_lit_path_names_a_scan_an_old_copy_and_a_missing_file(run, tmp_path, capsys):
    line(run, "W0001", own(1, "a later version"))
    here(run, "W0001.pdf", own(1))
    collected(tmp_path, SCAN)
    line(run, "W0002", SCAN, identity="scan", value="scan")
    capsys.readouterr()
    assert lit("path", run, "W0001", "W0002") == 0
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert lines[0].startswith("W0001: can't be opened here: its file isn't on this computer")
    assert lines[2] == f"  page image: {run.resolve()}/pdfs/W0002-{sha(SCAN)[:12]}-p1.png"
    assert "pdfs/W0001.pdf isn't the file that the run's log names" in err


def test_lit_path_all_lists_every_file_a_paper_had(run, coll, tmp_path, capsys):
    """A file that another one replaced can be in the collection only: --all says where, so it can be filed again."""
    for data in (own(1), own(1, "a second version"), own(1, "a third version")):
        line(run, "W0001", data)
    collected(tmp_path, own(1))
    collected(tmp_path, own(1, "a third version"))
    here(run, "W0001.prev.pdf", own(1, "a file from before the log"))
    capsys.readouterr()
    assert lit("path", run, "W0001", "--all") == 0
    out = capsys.readouterr().out.splitlines()
    day = Store(run).calls()[0]["time"][:10]
    first, second, third = (sha(own(1, x)) for x in ("", "a second version", "a third version"))
    assert out == [
        f"W0001: {coll}/files/{third}.pdf",
        f"  text: {run.resolve()}/pdfs/W0001-{third[:12]}.txt",
        f"  now: {third}, filed {day}: {coll}/files/{third}.pdf",
        f"  before: {second}, filed {day}: can't be opened here: its file isn't on this computer, and lit's collection "
        "doesn't have it",
        f"  before: {first}, filed {day}: {coll}/files/{first}.pdf",
        f"  before: {sha(own(1, 'a file from before the log'))}, not in the log: {run.resolve()}/pdfs/W0001.prev.pdf"]


def test_lit_path_all_names_a_refused_file(run, coll, tmp_path, capsys):
    line(run, "W0001", own(2))
    here(run, "W0001.pdf", own(2))
    assert lit("confirm", run, "W0001", "no") == 0
    capsys.readouterr()
    assert lit("path", run, "W0001", "--all") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "W0001: can't be opened here: it has no file (retrieval: missing: wrong-paper)"
    assert out[1].startswith(f"  refused: {sha(own(2))}, filed ")
    assert out[1].endswith(f": {run.resolve()}/pdfs/rejected/W0001-{sha(own(2))[:12]}.pdf")


def test_lit_path_of_a_retired_and_of_an_unknown_id(run, capsys):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    assert lit("link", run, "W0001", "W0003") == 0
    capsys.readouterr()
    assert lit("path", run, "W0003") == 0
    out, err = capsys.readouterr()
    assert out.startswith("W0001: ") and "W0003 merged into W0001; using W0001" in err
    assert lit("path", run, "W0044") == 2 and "W0044: no such paper" in capsys.readouterr().err
    assert lit("path", run / "nowhere", "W0001") == 2


def test_lit_path_without_a_collection(plain, capsys):
    line(plain, "W0001", own(1))
    line(plain, "W0002", own(2))
    here(plain, "W0001.pdf", own(1))
    here(plain, "W0001.txt", b"its text")
    capsys.readouterr()
    assert lit("path", plain, "W0001", "W0002") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"W0001: {plain.resolve()}/pdfs/W0001.pdf", f"  text: {plain.resolve()}/pdfs/W0001.txt",
        "W0002: can't be opened here: pdfs/W0002.pdf isn't on this computer"]


# -- merges (§3.5) ----------------------------------------------------------------------------------------------------

def names(run) -> dict:
    return {p.name: p.read_bytes() for p in (run / "pdfs").iterdir() if p.suffix == ".pdf"}


@pytest.mark.parametrize("state", ["here", "gone", "unreachable"])
def test_a_merge_keeps_the_kept_paper_s_file_wherever_it_is(run, coll, tmp_path, state):
    """The kept paper's file is in the collection only: the retired paper's PDF never gets its name, or it would be
    read with the kept paper's retrieval."""
    collected(tmp_path, own(1))
    line(run, "W0001", own(1))
    line(run, "W0002", own(2), value="check", identity="check")
    here(run, "W0002.pdf", own(2))
    here(run, "W0002.txt", b"its text")
    if state == "gone":
        (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    if state == "unreachable":
        set_collection(tmp_path / "elsewhere")
    assert lit("link", run, "W0001", "W0002") == 0
    assert names(run) == {"W0001.prev.pdf": own(2)} and (run / "pdfs" / "W0001.prev.txt").exists()
    store = Store(run)
    assert store.works()["W0001"]["retrieval"] == "ok (script)"
    set_collection(coll)
    assert found(run).sha == sha(own(1)) and found(run).where == ("gone" if state == "gone" else "collection")


def test_a_merge_gives_the_name_to_the_first_file_when_the_kept_paper_has_none(run):
    line(run, "W0002", own(2))
    here(run, "W0002.pdf", own(2))
    assert lit("link", run, "W0001", "W0002") == 0
    assert names(run) == {"W0001.pdf": own(2)} and found(run).where == "run"
    assert Store(run).works()["W0001"]["retrieval"] == "ok (script)"


def test_a_merge_of_three_counts_the_files_that_came_before(run, tmp_path):
    """W0002's file, in the collection only, is the merged paper's (its retrieval is carried): W0003's PDF, merged
    after it in the same command, is set aside."""
    collected(tmp_path, own(2))
    line(run, "W0002", own(2))
    line(run, "W0003", own(3), value="check", identity="check")
    here(run, "W0003.pdf", own(3))
    import lit_merge
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "crossref", "source_id": "10.5555/all", "fields": {
            "title": TITLES[1][0], "authors": ["Jane Doe"], "year": 2019, "doi": "10.5555/w.1",
            "version_dois": ["10.5555/w.2", "10.5555/w.3"]}}], strand="s1")
        lit_merge.merge(store)
        assert list(store.works()) == ["W0001"]
    assert names(run) == {"W0001.prev.pdf": own(3)}
    f = found(run)
    assert (f.sha, f.where) == (sha(own(2)), "collection") and Store(run).works()["W0001"]["retrieval"] == "ok (script)"


def test_a_merge_never_writes_over_an_old_copy(run, tmp_path):
    later = own(1, "a later version")
    collected(tmp_path, later)
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    line(run, "W0001", later)
    line(run, "W0002", own(2))
    here(run, "W0002.pdf", own(2))
    assert lit("link", run, "W0001", "W0002") == 0
    assert names(run) == {"W0001.pdf": own(1), "W0001.prev.pdf": own(2)} and found(run).sha == sha(later)


def test_a_merge_that_stopped_before_the_move(run, tmp_path, monkeypatch):
    """The next command moves the retired paper's file by the same rule, over the merges before that one."""
    collected(tmp_path, own(1))
    line(run, "W0001", own(1))
    line(run, "W0002", own(2))
    here(run, "W0002.pdf", own(2))
    with monkeypatch.context() as m:
        m.setattr(Store, "rehome", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            lit("link", run, "W0001", "W0002")
    assert names(run) == {"W0002.pdf": own(2)}
    assert lit("merge", run) == 0
    assert names(run) == {"W0001.prev.pdf": own(2)} and found(run).sha == sha(own(1))
    assert Store(run).works()["W0001"]["retrieval"] == "ok (script)"


def test_after_a_no_the_kept_paper_has_no_file(run, tmp_path):
    line(run, "W0001", own(3))
    here(run, "W0001.pdf", own(3))
    assert lit("confirm", run, "W0001", "no") == 0
    line(run, "W0002", own(2))
    here(run, "W0002.pdf", own(2))
    assert lit("link", run, "W0001", "W0002") == 0
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == own(2)
    assert found(run).sha == sha(own(2)) and Store(run).works()["W0001"]["retrieval"] == "ok (script)"


def test_a_retired_paper_s_made_texts_go_and_no_other_file(run):
    short = "0123456789ab"
    gone = [f"W0002-{short}.txt", f"W0002-{short}-p1.png"]
    stay = [f"W0002-{short}c.txt", f"W0002-{short[:-1]}.txt", f"W0002-{short.upper()}.txt", "W0002-notes.txt",
            f"W0002-{short}.pdf", f"W0002-{short}.txt.bak", f"W00021-{short}.txt", f"W0003-{short}.txt",
            f"W0002-{short}-p2.png"]
    for name in gone + stay:
        here(run, name, b"x")
    assert lit("link", run, "W0001", "W0002") == 0
    assert sorted(p.name for p in (run / "pdfs").iterdir()) == sorted(stay)


def test_without_a_collection_a_merge_keeps_the_kept_papers_file_too(plain):
    """The kept paper's file isn't on this computer, and the retired paper's is. It doesn't take the name: the kept
    paper's retrieval is about its own file."""
    line(plain, "W0001", own(1))
    line(plain, "W0002", own(2))
    here(plain, "W0002.pdf", own(2))
    assert lit("link", plain, "W0001", "W0002") == 0
    assert names(plain) == {"W0001.prev.pdf": own(2)}


def value(run, wid="W0001") -> str:
    return Store(run).works()[wid]["retrieval"]


@pytest.fixture(params=["run", "plain"])
def each(request):
    """A run of a project that uses the collection, then one with no collection set."""
    return request.getfixturevalue(request.param)


def two(run) -> tuple[bytes, bytes]:
    """W0001 and W0002 with a file each, that of W0001 another paper's."""
    for n, data in ((1, own(3)), (2, own(2))):
        line(run, f"W000{n}", data)
        here(run, f"W000{n}.pdf", data)
    return own(3), own(2)


def test_a_merge_after_a_no_comes_after_it_when_the_clock_goes_back(each, clock):
    """A no and a merge are ordered by their times: the merge brought the file of W0002, which the no isn't about."""
    refused, other = two(each)
    assert lit("confirm", each, "W0001", "no") == 0
    clock.on(hours=-1)
    assert lit("link", each, "W0001", "W0002") == 0
    for _ in range(2):
        assert (value(each), found(each).sha) == ("ok (script)", sha(other))
        assert lit("merge", each) == 0
    assert shas(each / "pdfs" / "rejected") == {sha(refused)}


@pytest.mark.parametrize("again", ["merge", "no"])
def test_a_no_after_a_merge_comes_after_it_when_the_clock_goes_back(each, clock, monkeypatch, again):
    """A no that stopped after its line is finished, and the same no again never takes out another file."""
    refused, other = two(each)
    assert lit("link", each, "W0001", "W0002") == 0
    clock.on(hours=-1)
    with monkeypatch.context() as m:
        m.setattr(lit_retrieval, "reject", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            lit("confirm", each, "W0001", "no")
    assert value(each) == "ok (script)"
    for command in ([("merge", each)] if again == "merge" else []) + [("confirm", each, "W0001", "no")] * 2:
        assert lit(*command) == 0
        assert (value(each), found(each).sha) == ("missing: wrong-paper", "")
    assert shas(each / "pdfs" / "rejected") == {sha(refused)} and names(each) == {"W0001.prev.pdf": other}


@pytest.mark.parametrize("first", [2, 3])
def test_a_chain_of_merges_on_a_computer_that_has_the_last_file_only(each, first):
    """Elsewhere W0003, whose file waits for a person, merged into W0002, which has a file, and W0002 into W0001, which
    has none. The one PDF of this computer isn't the paper's file."""
    for n in (first, 5 - first):
        line(each, f"W000{n}", own(n), **({"value": "check", "identity": "check"} if n == 3 else {}))
        here(each, f"W000{n}.pdf", own(n))
    assert lit("link", each, "W0002", "W0003") == 0 and lit("link", each, "W0001", "W0002") == 0
    assert (value(each), found(each).sha) == ("ok (script)", sha(own(2)))
    shutil.rmtree(each / "pdfs")
    here(each, "W0003.pdf", own(3))
    assert lit("merge", each) == 0
    assert names(each) == {"W0001.prev.pdf": own(3)}
    assert (value(each), found(each).sha) == ("ok (script)", sha(own(2)))


def test_a_chain_of_merges_gives_the_name_to_the_file_that_the_paper_has(each):
    """W0003's file is W0002's, then W0001's: on a computer that has it under its first name it gets the last one."""
    line(each, "W0003", own(3))
    here(each, "W0003.pdf", own(3))
    assert lit("link", each, "W0002", "W0003") == 0 and lit("link", each, "W0001", "W0002") == 0
    os.replace(each / "pdfs" / "W0001.pdf", each / "pdfs" / "W0003.pdf")
    assert lit("merge", each) == 0
    assert names(each) == {"W0001.pdf": own(3)} and (value(each), found(each).where) == ("ok (script)", "run")


def test_files_that_no_line_names_go_in_the_order_of_their_ids(each):
    """W0003 merged into W0002, then W0002 into W0001, on another computer: W0002's own file is the paper's."""
    for n, said in ((2, "ok (script)"), (3, "check")):
        Store(each).set_retrieval(f"W000{n}", said)
        here(each, f"W000{n}.pdf", own(n))
    kept = names(each)
    assert lit("link", each, "W0002", "W0003") == 0 and lit("link", each, "W0001", "W0002") == 0
    after = names(each)
    assert after == {"W0001.pdf": own(2), "W0001.prev.pdf": own(3)} and value(each) == "ok (script)"
    shutil.rmtree(each / "pdfs")
    for name, data in kept.items():
        here(each, name, data)
    assert lit("merge", each) == 0
    assert names(each) == after


def test_a_no_since_the_merge_counts_on_a_computer_that_moves_the_file_later(each):
    """W0001 had a file of its own, which was refused after W0002 merged into it: W0002's file was set aside then, and
    it is here too, where the merge comes later."""
    two(each)
    assert lit("link", each, "W0001", "W0002") == 0 and lit("confirm", each, "W0001", "no") == 0
    shutil.rmtree(each / "pdfs")
    here(each, "W0002.pdf", own(2))
    assert lit("merge", each) == 0
    assert names(each) == {"W0001.prev.pdf": own(2)}
    assert (value(each), found(each).sha) == ("missing: wrong-paper", "")


@pytest.mark.parametrize("there", [True, False])
def test_a_merge_sets_aside_a_refused_file_that_is_still_here(each, there):
    """The kept paper's file was refused on another computer. `there`: whether this one has the merged paper's file."""
    refused, other = two(each)
    assert lit("confirm", each, "W0001", "no") == 0
    shutil.rmtree(each / "pdfs")
    here(each, "W0001.pdf", refused)
    here(each, "W0001.txt", b"the text of the refused file")
    if there:
        here(each, "W0002.pdf", other)
    assert lit("link", each, "W0001", "W0002") == 0
    assert names(each) == ({"W0001.pdf": other} if there else {})
    assert shas(each / "pdfs" / "rejected") == {sha(refused)}
    assert not (each / "pdfs" / "W0001.txt").is_file() or there and "refused" not in (
        each / "pdfs" / "W0001.txt").read_text()
    f = found(each)
    assert (value(each), f.sha, f.old) == ("ok (script)", sha(other), None)


def test_a_refused_file_of_the_merged_paper_is_never_the_kept_paper_s(each):
    """W0002's file was refused on another computer, and is still here under its name when W0002 merges."""
    _, refused = two(each)
    assert lit("confirm", each, "W0001", "no") == 0 and lit("confirm", each, "W0002", "no") == 0
    shutil.rmtree(each / "pdfs")
    here(each, "W0002.pdf", refused)
    here(each, "W0002.txt", b"its text")
    assert lit("link", each, "W0001", "W0002") == 0
    assert names(each) == {} and [p.name for p in (each / "pdfs").iterdir()] == ["rejected"]
    assert shas(each / "pdfs" / "rejected") == {sha(refused)} and value(each) == "missing: wrong-paper"


def test_an_earlier_file_of_a_paper_that_has_none_gives_its_name_to_the_merged_paper_s(each):
    """Another computer replaced W0001's file, then refused the new one. The first is still here when W0002 merges: with
    W0002's retrieval it would be read as W0002's file."""
    _, other = two(each)
    line(each, "W0001", own(1, "a later version"))
    here(each, "W0001.pdf", own(1, "a later version"))
    assert lit("confirm", each, "W0001", "no") == 0
    here(each, "W0001.pdf", own(3))
    assert lit("link", each, "W0001", "W0002") == 0
    assert names(each) == {"W0001.pdf": other, "W0001.prev.pdf": own(3)}
    assert (value(each), found(each).sha) == ("ok (script)", sha(other))


def test_a_file_put_there_by_hand_keeps_its_name_in_a_merge(each):
    line(each, "W0002", own(2))
    here(each, "W0002.pdf", own(2))
    here(each, "W0001.pdf", own(1))
    assert lit("link", each, "W0001", "W0002") == 0
    assert names(each) == {"W0001.pdf": own(1), "W0001.prev.pdf": own(2)}


def filed_from(run, data) -> Path:
    """A folder of downloads with one file, x.pdf."""
    folder = run.parent / "downloads"
    folder.mkdir(exist_ok=True)
    (folder / "x.pdf").write_bytes(data)
    return folder


def test_a_refused_file_that_another_computer_still_has_isn_t_read(each):
    """In every project: the paper gets another file, and the refused one never comes back with its retrieval."""
    refused, _ = two(each)
    assert lit("confirm", each, "W0001", "no") == 0
    here(each, "W0001.pdf", refused)
    f = found(each)
    assert (f.sha, f.path, f.old) == ("", None, each / "pdfs" / "W0001.pdf")
    line(each, "W0001", own(1))                                                 # another computer gets the paper
    f = found(each)
    assert (f.sha, f.path, f.old) == (sha(own(1)), None, each / "pdfs" / "W0001.pdf")
    line(each, "W0001", refused, by="person")                                   # the no was a mistake
    assert (found(each).sha, found(each).where) == (sha(refused), "run")


def test_a_no_that_was_undone_counts_no_more(plain):
    """Also when a later filing stopped after its line, so that the line names another file than the one here."""
    assert lit("inbox", plain, filed_from(plain, own(1)), "--apply", "--as", "x.pdf=W0001") == 0
    store = Store(plain)
    store.log_call(service="inbox", purpose="inbox", outcome="wrong-paper", paper="W0001", by="person",
                   file_sha256=sha(own(1)))
    assert found(plain).old is not None
    assert lit("inbox", plain, filed_from(plain, own(1)), "--apply", "--as", "x.pdf=W0001") == 0
    line(plain, "W0001", own(1, "a later version"))
    assert lit("merge", plain) == 0
    assert (found(plain).sha, found(plain).where, found(plain).old) == (sha(own(1)), "run", None)


@pytest.mark.parametrize("undone", [True, False])
def test_a_no_and_a_filing_count_by_their_times(plain, undone):
    """A merge of two branches can put the later line first in the log."""
    line(plain, "W0001", own(1), by="person")
    store = Store(plain)
    store.log_call(service="inbox", purpose="inbox", outcome="wrong-paper", paper="W0001", by="person",
                   file_sha256=sha(own(1)))
    log = plain / "calls.jsonl"
    *before, filing, no = log.read_text().splitlines()
    if undone:
        filing = json.dumps({**json.loads(filing), "time": "2099-01-01T10:00:00.000+00:00"})
    log.write_text("\n".join([*before, *((filing, no) if undone else (no, filing))]) + "\n")
    assert lit_retrieval.refused(Store(plain)) == (set() if undone else {("W0001", sha(own(1)))})


@pytest.mark.parametrize("confirmed", [1, 2])
def test_a_merge_of_papers_with_the_same_bytes_keeps_the_kept_paper_s_retrieval(each, confirmed):
    """One scan was filed for both, and a person said yes to one of them: the last line of the merged paper is about the
    other one's file."""
    for n in (confirmed, 3 - confirmed):
        line(each, f"W000{n}", SCAN, identity="scan", value="scan", by="person")
        here(each, f"W000{n}.pdf", SCAN)
        if n == confirmed == 1:
            assert lit("confirm", each, "W0001", "yes") == 0
    if confirmed == 2:
        assert lit("confirm", each, "W0002", "yes") == 0
    said = "ok (script)" if confirmed == 1 else "scan"
    assert value(each) == said and lit("link", each, "W0001", "W0002") == 0
    for command in ("merge", "merge"):
        assert value(each) == said and lit(command, each) == 0


def test_a_merge_of_papers_with_the_same_bytes_that_passed_for_one(each):
    """The check left the file to a person for W0001, and passed it for W0002."""
    line(each, "W0001", own(2), identity="check", value="check")
    line(each, "W0002", own(2))
    for wid in ("W0001", "W0002"):
        here(each, f"{wid}.pdf", own(2))
    assert lit("link", each, "W0001", "W0002") == 0
    for _ in range(2):
        assert value(each) == "check" and lit("merge", each) == 0


def test_a_text_without_its_pdf_goes_when_a_merged_scan_takes_the_name(each):
    here(each, "W0001.txt", b"the text of a file that was deleted by hand")
    line(each, "W0002", SCAN, identity="scan", value="scan")
    here(each, "W0002.pdf", SCAN)
    here(each, "W0002-p1.png", b"its page")
    assert lit("link", each, "W0001", "W0002") == 0
    assert names(each) == {"W0001.pdf": SCAN} and not (each / "pdfs" / "W0001.txt").exists()
    assert (each / "pdfs" / "W0001-p1.png").is_file()


# -- every reader ------------------------------------------------------------------------------------------------------

def filed(run, n, data=None) -> bytes:
    """Paper n's PDF filed by a person through the inbox: into the collection."""
    data = data or own(n)
    (run / "inbox" / f"{n}.pdf").write_bytes(data)
    assert lit("inbox", run, "--apply", "--as", f"{n}.pdf=W000{n}") == 0
    (run / "inbox" / f"{n}.pdf").unlink()
    return data


def only_collected(run) -> None:
    """The run as a fresh clone of it: its PDFs are in the collection only."""
    shutil.rmtree(run / "pdfs")


def test_the_inbox_knows_a_file_that_is_only_in_the_collection(run, capsys):
    (run / "selected.txt").write_text("W0001\nW0002\n")
    filed(run, 1)
    only_collected(run)
    (run / "inbox" / "again.pdf").write_bytes(own(1))
    capsys.readouterr()
    assert lit("inbox", run, "--apply") == 0
    assert "filed before (as W0001); skipped" in capsys.readouterr().out and names(run) == {}
    assert lit("inbox", run, "--apply", "--as", "again.pdf=W0001") == 0
    assert "(it was that file already)" in capsys.readouterr().out and names(run) == {}


def test_the_inbox_files_again_what_can_t_be_opened(run, coll, capsys):
    filed(run, 1)
    only_collected(run)
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    (run / "inbox" / "again.pdf").write_bytes(own(1))
    capsys.readouterr()
    assert lit("inbox", run, "--apply", "--as", "again.pdf=W0001") == 0
    assert "already" not in capsys.readouterr().out and names(run) == {}
    assert (coll / "files" / f"{sha(own(1))}.pdf").read_bytes() == own(1) and found(run).where == "collection"


def test_confirm_reads_a_file_that_is_only_in_the_collection(run, coll, capsys):
    filed(run, 1, SCAN)
    other = filed(run, 2, SCAN + b"\n% another scan\n")
    assert Store(run).works()["W0001"]["retrieval"] == "scan"
    only_collected(run)
    assert lit("confirm", run, "W0001", "yes") == 0
    assert Store(run).works()["W0001"]["retrieval"] == "ok (library)"
    assert Store(run).calls()[-1]["file_sha256"] == sha(SCAN)
    (coll / "files" / f"{sha(other)}.pdf").unlink()
    capsys.readouterr()
    assert lit("confirm", run, "W0002", "yes") == 2                     # a yes needs the file here
    assert "gone from the collection" in capsys.readouterr().err
    assert Store(run).works()["W0002"]["retrieval"] == "scan"


def test_a_no_on_a_file_that_is_only_in_the_collection_leaves_it_there(run, coll):
    filed(run, 1, own(2))
    only_collected(run)
    assert lit("confirm", run, "W0001", "no") == 0
    assert Store(run).works()["W0001"]["retrieval"] == "missing: wrong-paper"
    assert (coll / "files" / f"{sha(own(2))}.pdf").read_bytes() == own(2)


def test_the_hook_finds_the_bytes_in_the_collection_last(run, coll, tmp_path, capsys):
    """A kept file whose event was never written, and which is only in the collection, gets its event."""
    from collection_kit import events
    from lit_collection_runs import kept_path
    collected(tmp_path, own(1))
    line(run, "W0001", own(1))
    c = lit_collection.open_collection()
    assert kept_path(Store(run), "W0001", sha(own(1)), c) == coll / "files" / f"{sha(own(1))}.pdf"
    here(run, "W0001.prev.pdf", own(1))
    assert kept_path(Store(run), "W0001", sha(own(1)), c) == run / "pdfs" / "W0001.prev.pdf"
    (run / "pdfs" / "W0001.prev.pdf").unlink()
    assert lit("collection", "sync", run) == 0
    assert [e["from"].get("lit_id") for e in events(coll, "file")] == [None, "W0001"]


def test_status_says_lit_path_in_a_project_that_uses_the_collection(run, plain):
    for r in (run, plain):
        with Store.open(r, "fetch") as store:
            store.set_retrieval("W0001", "scan")
            store.set_retrieval("W0002", "check")
    text = (run / "status.md").read_text()
    assert "- W0001: scan: look at its page image (`lit path <run> W0001`), then `lit confirm <run> W0001 yes`" in text
    assert "- W0002: check: check its PDF (`lit path <run> W0002`), then `lit confirm <run> W0002 yes` or `no`" in text
    assert "pdfs/W000" not in text
    assert "- W0001: scan: look at pdfs/W0001-p1.png" in (plain / "status.md").read_text()


def test_identical_files_are_told_by_their_lines(run, tmp_path):
    from lit_views import identical_files
    collected(tmp_path, own(1))
    for wid in ("W0001", "W0002"):
        line(run, wid, own(1))
    store = Store(run)
    assert identical_files(store, store.works()) == [("W0001", "W0002")] and not (run / "pdfs").exists()


# -- full-text screening -----------------------------------------------------------------------------------------------

@pytest.fixture
def screening(coll, tmp_path):
    """A run in a project that uses the collection: W0001 to W0003 forwarded with a PDF each, a scan the third, as a
    fresh clone has it: the PDFs are in the collection only."""
    from test_lit_screen_fulltext import put, ready
    run = ready(project(tmp_path / "work") / "notes" / "lit" / "searches")
    put(run, 3, SCAN)
    line(run, "W0003", SCAN, identity="scan", value="scan", by="person")
    assert lit("confirm", run, "W0003", "yes") == 0
    assert lit("collection", "sync", run) == 0
    only_collected(run)
    return run


def test_papers_are_read_from_the_collection(screening, coll, capsys):
    from test_lit_screen_fulltext import batch, batches, decisions, include, ingest, newest, text
    run = screening
    assert batch(run) == 0
    b = batches(run)[newest(run)]
    assert b["papers"] == ["W0001", "W0002", "W0003"] and b["scans"] == ["W0003"]
    body = text(run, b["id"])
    for wid in b["papers"]:
        assert f"- PDF: {coll}/files/{b['pdfs'][wid]}.pdf" in body
    assert body.count("It is a scan") == 1 and body.count("- Pages: 3") == 2
    assert ingest(run, b["id"], include("W0001"), status=None) == 0
    (run / "screen" / "text" / "W0002.txt").unlink()                    # made again from the collection's file
    assert ingest(run, b["id"], include("W0001"), include("W0002"), include("W0003", page=1)) == 0
    made = [d for d in decisions(run) if d["stage"] == "fulltext"]
    assert [(d["paper"], d["pdf"], d["quotes"]["design"]["check"]) for d in made] == [
        ("W0001", b["pdfs"]["W0001"], "ok"), ("W0002", b["pdfs"]["W0002"], "ok"),
        ("W0003", b["pdfs"]["W0003"], "unchecked")]
    assert not list((run / "pdfs").glob("*.pdf")) and all(p.suffix == ".pdf" for p in (coll / "files").iterdir())


def test_a_paper_that_can_t_be_opened_is_named_with_the_reason(screening, coll, tmp_path, capsys, monkeypatch):
    from test_lit_screen_fulltext import batch, batches, newest
    run = screening
    shas = {w: found(run, w).sha for w in ("W0001", "W0002", "W0003")}
    (coll / "files" / f"{shas['W0001']}.pdf").unlink()
    capsys.readouterr()
    assert batch(run, "--count") == 0
    assert "W0001: its file is gone from the collection, or not synced back yet; left out" in capsys.readouterr().err
    computer(monkeypatch, tmp_path, "host-b")
    real = lit_pdf.text
    monkeypatch.setattr(lit_pdf, "text", lambda pdf, *a, **k: "Another title by someone else.\n" * 40 + "\f"
                        if shas["W0002"] in str(pdf) else real(pdf, *a, **k))
    assert batch(run) == 0
    err = capsys.readouterr().err
    assert "W0001: its file is in lit's collection, not synced here yet (stored 20" in err
    assert "W0002: the file that the run's log names for it doesn't look like this paper" in err
    assert batches(run)[newest(run)]["papers"] == ["W0003"]


def test_a_decision_holds_for_the_file_that_the_line_names(screening, coll, capsys):
    """An old copy under the paper's name, on another computer, changes no decision."""
    from test_lit_screen_fulltext import batch, full_state, include, ingest, newest
    run = screening
    batch(run)
    assert ingest(run, newest(run), include("W0001"), include("W0002"), include("W0003")) == 0
    assert full_state(run, "W0001").kind == "include"
    here(run, "W0001.pdf", b"%PDF-1.4 the file it had before")
    assert full_state(run, "W0001").kind == "include"
    (coll / "files" / f"{found(run).sha}.pdf").unlink()
    assert full_state(run, "W0001").kind == "include"


# -- no file under another's status, and none lost ---------------------------------------------------------------------

class Stopped:
    """Within it, a command stops at its n-th write, which isn't made (a copy is made by half): of a file that moves,
    is linked, copied or deleted, a line of the run's log or an event of the collection. `dead`: no later write is made
    either, as when the process is killed; else the command's own clean-up runs, as after Ctrl-C. `hit`: whether the
    command came that far."""

    def __init__(self, monkeypatch, n: int, dead: bool):
        self.monkeypatch, self.n, self.dead, self.count, self.hit = monkeypatch, n, dead, 0, False

    def __enter__(self):
        self.patch = self.monkeypatch.context()
        m = self.patch.__enter__()
        for owner, name in ((os, "replace"), (os, "link"), (os, "unlink"), (shutil, "copyfile"),
                            (lit_store, "append_jsonl"), (lit_store, "append_csv"),
                            (lit_collection.Collection, "append")):
            m.setattr(owner, name, self.counted(getattr(owner, name)))
        return self

    def counted(self, real):
        def write(*a, **k):
            self.count += 1
            if self.count == self.n or self.hit and self.dead:
                self.hit = True
                if real is self.copy:
                    Path(a[1]).write_bytes(Path(a[0]).read_bytes()[:200])
                raise KeyboardInterrupt
            return real(*a, **k)
        return write

    copy = staticmethod(shutil.copyfile)

    def __exit__(self, kind, *_):
        self.patch.__exit__(None, None, None)
        return kind is KeyboardInterrupt


def shas(folder) -> set:
    """The SHA-256s of the PDFs in a folder and its folders, without the temporary copies."""
    return {sha(p.read_bytes()) for p in folder.rglob("*.pdf") if p.name[0] != "."} if folder.is_dir() else set()


LIBRARY = {"path": "notes/lit/pdfs/key.pdf", "sources": False}
THEIRS = {"cited": [LIBRARY], "run": [{"lit_id": "W0009", "line": "2026-12-20T10:00:00+00:00 r"}],    # and its run
          "arriving": [LIBRARY], "draft": [{"path": "notes/lit/sources/draft.pdf", "sources": True}],
          "both": [{"path": "drafts/x.pdf", "sources": False}, LIBRARY]}        # each place of another project's file


def theirs(monkeypatch, tmp_path, n, data, kind) -> None:
    """A file of another project in the collection, identified as paper n by a person there: written by another
    computer, and its bytes not here yet, when it is `arriving`."""
    title, author = TITLES[n]
    record = {"source": "openalex", "source_id": f"W900{n}", "fields": {
        "title": title, "authors": [author], "year": 2019, "doi": f"10.5555/w.{n}", "openalex": f"W900{n}"}}
    with monkeypatch.context() as m:
        if kind == "arriving":
            computer(m, tmp_path, "host-b")
        c = lit_collection.open_collection()
        c.files.mkdir(exist_ok=True)
        if kind != "arriving":
            (c.files / f"{sha(data)}.pdf").write_bytes(data)
            set_time(c.files / f"{sha(data)}.pdf", lit_store._now())
        for place in THEIRS[kind]:
            run = {} if "path" in place else {"run": f"notes/lit/searches/{sha(data)[:8]}"}
            c.append("file", sha256=sha(data), bytes=len(data), ext="pdf", pages=3, whole=True,
                     **{"from": {"project": {"name": "proj-z", "roots": ["f" * 40]}, **run, **place}})
        c.append("id", sha256=sha(data), paper=True, identifiers=[f"doi:10.5555/w.{n}"], record=record, by="user",
                 replaces=[])


def a_day_old(coll, it) -> bool:
    """Whether the collection has had a file for 24 hours, by its first event and by the file."""
    ago = lit_store._now() - timedelta(hours=24)
    first = lit_where.Index(lit_collection.open_collection()).files[it][0]["time"]
    return lit_store.moment(first) <= ago and (coll / "files" / f"{it}.pdf").stat().st_mtime <= ago.timestamp()


def mixed(run, coll, waits) -> list[str]:
    """The texts of pdfs/ that aren't the text of the PDF that their name gives: the one beside them, or the one whose
    SHA-256 starts as the name says. One whose PDF isn't there is wrong too when the name gives no SHA-256, unless a
    filing or an answer that stopped `waits` for the next command."""
    out = []
    for text in (run / "pdfs").glob("W*.txt"):
        first = re.fullmatch(r"W\d+-([0-9a-f]{12})", text.stem)
        pdf = next((coll / "files").glob(f"{first[1]}*.pdf"), None) if first else text.with_suffix(".pdf")
        if pdf is None or not pdf.is_file():
            out += [] if first or waits else [f"{text.name}: no PDF"]
        elif text.read_text() != the_text(sha(pdf.read_bytes()), pdf):
            out.append(text.name)
    return out


def the_text(sha, pdf, known={}) -> str:                                        # noqa: B006
    if sha not in known:
        known[sha] = lit_pdf.text(pdf, 1, None)
    return known[sha]


@pytest.mark.parametrize("seed", range(10))
def test_random_filings_merges_and_answers_never_mix_or_lose_a_file(run, coll, tmp_path, net, monkeypatch, clock, seed):
    """What the run says of each paper is compared with a plain model after each step: its file and that file's
    retrieval. A file comes from a person, from a download, from a project that is out, or from the collection, which
    another project's files go into: fetch takes one that is a paper's there, downloads no paper that has one here or
    arriving, and never takes a draft or a file that a person refused. Half of the commands stop at a random write: the
    paper then has its new file when the log says so, else its earlier one, and the next command gives it the
    retrieval. In between, the run goes to a second computer and back, which has PDFs of its own and a clock that is
    ahead or behind (the clock goes back at other times too), PDFs go from the run (a fresh clone), earlier files come
    back under a paper's name, and the collection's folder can't be reached during a merge. `collect --delete --yes`
    deletes copies from the run, only those that the collection has had for a day, and `restore` brings them back."""
    import random

    from lit_fake import pdf
    rng, model, had = random.Random(seed), {f"W000{n}": None for n in TITLES}, {f"W000{n}": [] for n in TITLES}
    files = {n: [own(n), own(n, "a later version"), SCAN + f"\n% scan {n}\n".encode()] for n in TITLES}
    private = {n: own(n, "a version that isn't out yet") for n in TITLES}
    out = project(tmp_path / "work", "proj-out", "out")
    served, waits, stopped = {}, False, False       # what each link gives; whether a command is to be finished
    refused = set()                                 # the SHA-256s of the files that a person said no to
    noes = {w: set() for w in model}                # the same for each paper, those of merged papers too
    shelf = {w: {k: set() for k in THEIRS} for w in model}         # another project's files, by paper and kind
    others = {n: [] for n in TITLES}                               # the same files' bytes
    second, ahead, places = tmp_path / "the other computer", rng.choice((-3, 3)), ("STATE", "CACHE")
    second.mkdir()                                  # that one's PDFs, while the run is here
    hosts = [("host-a", *(os.environ[f"LIT_{x}_DIR"] for x in places)),
             ("host-c", *(str(tmp_path / "host-c" / x.lower()) for x in places))]
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": f"W900{n}", "fields": {
            "pdf_urls": [f"https://pub.example.org/w{n}.pdf"]}} for n in TITLES])
    for n in TITLES:
        net.add("pub.example.org", f"/w{n}.pdf", lambda req, n=n: pdf(served[n]))

    def command(*args) -> list[dict]:
        """Runs a command, which can stop; the lines of decisions that it wrote."""
        nonlocal waits, stopped
        was = len(Store(run).calls())
        stop = Stopped(monkeypatch, rng.randint(1, 24) if rng.random() < 0.5 else 0, rng.random() < 0.5)
        with stop:
            assert lit(*args) == 0
        waits = stopped = stop.hit
        return [c for c in Store(run).calls()[was:] if c.get("by")]

    def given(w: str) -> set[str]:
        """Another project's files that fetch takes for a paper: one that only that project's run has is given while
        each run that had it still has it, so not after this run got another file."""
        return (shelf[w]["cited"] | shelf[w]["run"] - {sha(x) for x in had[w]}) - noes[w]

    for step in range(24):
        act = rng.choice(("file", "file", "file", "private", "fetch", "fetch", "link", "yes", "yes", "yes", "no", "no",
                          "clone", "old", "theirs", "theirs", "arrive", *("collect", "restore", "switch") * 3))
        clock.on(hours=rng.choice((0, 0, 1, 9, 25, -1, -9)))
        fits = {"yes": [w for w, said in model.items() if said and said[1] == "scan"],
                "no": [w for w, said in model.items() if said]}.get(act)
        wid = rng.choice(sorted(fits or model))
        n, where = int(wid[-1]), (step, act, wid)
        before = shas(run / "pdfs")
        if act in ("file", "private"):
            data = rng.choice(files[n]) if act == "file" else private[n]
            folder = run / "inbox" if act == "file" else out
            (folder / "x.pdf").write_bytes(data)
            wrote, stays = command("inbox", run, folder, "--apply", "--as", f"x.pdf={wid}"), run / "pdfs" / f"{wid}.pdf"
            if act == "private" and waits and not wrote and stays.is_file() and sha(stays.read_bytes()) == sha(data):
                waits = False       # stopped between the move and the line, which is then the person's to finish
                assert lit("inbox", run, folder, "--apply", "--as", f"x.pdf={wid}") == 0
                wrote = [c for c in Store(run).calls() if c.get("sha256") == sha(data)][-1:]
            assert waits or len(wrote) == 1, where
            if wrote:
                model[wid] = [sha(data), "scan" if data.startswith(SCAN) else "ok (library)", "ok (library)"]
                had[wid].append(data)                   # it is in its place before its line is written
        elif act == "fetch":
            (run / "selected.txt").write_text("".join(f"{w}\n" for w in model))
            served.update({k: rng.choice(files[k]) for k in TITLES})
            was = {w: row["retrieval"] for w, row in Store(run).works().items() if not waits and model[w] is None}
            for c in command("fetch", run):
                w, ours = c["paper"], c["service"] == "collection"
                data = next(x for x in files[int(w[-1])] + others[int(w[-1])] if sha(x) == c["sha256"])
                assert model[w] is None and sha(data) not in noes[w], where
                assert not ours or sha(data) not in shelf[w]["draft"] | shelf[w]["both"] | shelf[w]["arriving"], where
                assert ours or not given(w) | shelf[w]["arriving"] - noes[w], where
                value = "ok (collection)" if ours else "ok (script)"
                model[w] = [sha(data), "scan" if data.startswith(SCAN) else value, value]
                had[w].append(data)
            for w in was if not waits else ():
                assert model[w] or not given(w), (*where, w)                                            # it is taken
                assert model[w] or not shelf[w]["arriving"] - noes[w] or \
                    Store(run).works()[w]["retrieval"] == was[w], (*where, w)                               # it waits
        elif act == "link" and len(model) > 1:
            kept, gone = sorted(rng.sample(sorted(model), 2))
            away, waited = rng.random() < 0.3, waits
            set_collection(tmp_path / "elsewhere" if away else coll)
            command("link", run, kept, gone)
            set_collection(coll)
            waits = waits or waited and away
            refused = set() if waited and away else refused   # a no that stopped is finished without copying its file
            if gone in Store(run).retired():
                noes[kept] |= noes.pop(gone)
                for k, those in shelf.pop(gone).items():
                    shelf[kept][k] |= those
                model[kept] = model[kept] or model[gone]
                had[kept] += had.pop(gone)
                files[int(kept[-1])] += files[int(gone[-1])]
                others[int(kept[-1])] += others[int(gone[-1])]
                del model[gone]
        elif fits:
            if command("confirm", run, wid, act):
                refused |= {model[wid][0]} & (before | shas(coll / "files")) if act == "no" else set()    # it was here
                noes[wid] |= {model[wid][0]} if act == "no" else set()
                model[wid] = [model[wid][0], model[wid][2], model[wid][2]] if act == "yes" else None
        elif act == "switch" and not waits:
            for a, b in ((run / "pdfs", second / "leaving"), (second / "pdfs", run / "pdfs"),
                         (second / "leaving", second / "pdfs")):
                if a.exists():
                    os.replace(a, b)
            hosts.reverse()
            host(monkeypatch, hosts[0][0])
            for x, folder in zip(places, hosts[0][1:]):
                monkeypatch.setenv(f"LIT_{x}_DIR", folder)
            clock.on(hours=ahead)
            before, ahead = shas(run / "pdfs"), -ahead
            assert lit("merge", run) == 0       # a merge there is finished here: the retired paper's file gets the name
        elif act == "clone":
            assert lit("collection", "sync", run) == 0
            for p in (run / "pdfs").glob("*") if rng.random() < 0.5 else (run / "pdfs").glob("W000?.*"):
                if p.is_file() and (p.suffix != ".pdf" or sha(p.read_bytes()) in shas(coll / "files")):
                    p.unlink()
            before = set()
        elif act == "theirs":
            kind, more = rng.choice(sorted(THEIRS)), f"their copy {step}"
            data = rng.choice((own(n, more), SCAN + f"\n% {more} of {n}\n".encode()))
            theirs(monkeypatch, tmp_path, n, data, kind)
            others[n].append(data)
            shelf[wid][kind].add(sha(data))
        elif act == "arrive" and shelf[wid]["arriving"]:
            it = shelf[wid]["arriving"].pop()
            (coll / "files" / f"{it}.pdf").write_bytes(next(x for x in others[n] if sha(x) == it))
            set_time(coll / "files" / f"{it}.pdf", lit_store._now())
            shelf[wid]["cited"].add(it)
        elif act == "old" and had[wid] and not any((run / "pdfs" / f"{wid}{x}").exists() for x in (".pdf", ".txt")):
            here(run, f"{wid}.pdf", rng.choice(had[wid]))
        elif act in ("collect", "restore"):
            waited, kept = waits, shas(coll / "files")
            assert not command("collection", act, run, *(("--delete", "--yes") if act == "collect" else ())), where
            waits = waits and waited                        # a stop in one of these leaves no more to finish
            gone = before - shas(run / "pdfs")
            assert kept <= shas(coll / "files") and (act == "collect" or not gone), where
            assert all(a_day_old(coll, it) for it in gone), where           # so each of them is in the collection
            before -= gone
            if act == "restore" and not stopped:
                for w, said in model.items():               # but a file of proj-out can be a .prev copy, and stays one
                    assert not said or said[0] not in shas(coll / "files") \
                        or sha((run / "pdfs" / f"{w}.pdf").read_bytes()) == said[0], (*where, w)
                assert {sha(x) for w in had for x in had[w] if sha(x) not in noes[w]} <= \
                    shas(run / "pdfs") | shas(second) - shas(coll / "files"), where
        assert not mixed(run, coll, waits), where
        assert before <= shas(run / "pdfs"), where
        store = Store(run)
        assert waits or sorted(store.works()) == sorted(model), where
        for w, said in model.items():
            value, f = store.works()[w]["retrieval"], lit_runfiles.paper_file(store, w)
            if waits:                                       # the next command gives the retrieval: its file only
                assert not f.path or sha(f.path.read_bytes()) == f.sha in {sha(x) for x in had[w]}, (*where, w)
                continue
            assert ([f.sha, value] if said else f.sha) == (said[:2] if said else ""), (*where, w)
            assert not said or (sha(f.path.read_bytes()) == said[0] if f.path else         # else it is on the other one
                                said[0] in shas(second) - shas(coll / "files")
                                - {sha(p.read_bytes()) for p in (run / "pdfs").glob(f"{w}.*pdf")}), (*where, w)
        for w, all_of_it in had.items():
            for data in all_of_it:
                assert sha(data) in shas(run / "pdfs") | shas(coll / "files") | shas(second), (*where, w)
        assert not {sha(x) for x in private.values()} & shas(coll / "files"), where
        assert waits or refused <= shas(run / "pdfs" / "rejected") | shas(second), where


@pytest.mark.parametrize("seed", range(5))
def test_random_two_computers_never_give_a_paper_a_refused_file_or_another_s_status(plain, tmp_path, net, monkeypatch,
                                                                                    clock, seed):
    """Without a collection, where the name decides: the run's records go between two computers (git), and each has its
    own PDFs, so it lacks what came on the other one, and still has what was refused or replaced there. One's clock is
    ahead, and both go back at times. After each command, every paper that has a file has the retrieval that its last
    decision gave it, and the file that can be opened here is that one, or one that the same paper had before it: never
    a file that a person refused for the paper, and never one of a paper that merged into it. A command that stops is
    run again. The same bytes can be filed for two papers."""
    import random

    from lit_fake import pdf
    run, rng, both = plain, random.Random(seed), SCAN + b"\n% one scan for all of them\n"
    files = {n: [own(n), own(n, "a later version"), page1_pdf(TITLES[n][0], "Zed Nobody"), both,
                 SCAN + f"\n% scan {n}\n".encode()] for n in TITLES}
    model = {f"W000{n}": None for n in TITLES}      # a paper's file: SHA-256, retrieval, that after a yes, those before
    before, noes = ({w: set() for w in model} for _ in range(2))       # the files a paper had, and those refused for it
    ever, served = set(), {}
    pdfs, away, ahead = run / "pdfs", tmp_path / "the other computer", rng.choice((-3, 3))
    away.mkdir()
    pdfs.mkdir(exist_ok=True)
    (run / "selected.txt").write_text("".join(f"{w}\n" for w in model))
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": f"W900{n}", "fields": {
            "pdf_urls": [f"https://pub.example.org/w{n}.pdf"]}} for n in TITLES])
    for n in TITLES:
        net.add("pub.example.org", f"/w{n}.pdf", lambda req, n=n: pdf(served[n]))

    def command(*args) -> None:
        """Runs a command, again when it stopped, and tells the model what its lines say."""
        was = len(Store(run).calls())
        stop = Stopped(monkeypatch, rng.randint(1, 16) if rng.random() < 0.4 else 0, rng.random() < 0.5)
        with stop:
            assert lit(*args) in (0, 2)
        assert not stop.hit or lit(*args) in (0, 2)
        for c in Store(run).calls()[was:]:
            if not c.get("by"):
                continue
            w, it, yes = c["paper"], c.get("sha256") or c["file_sha256"], lit_retrieval.ok_value(c["purpose"])
            if c["outcome"] != "ok":
                noes[w].add(it)
                model[w] = None
                continue
            before[w].add(it)
            ever.add(it)
            model[w] = (it, lit_retrieval.line_value(c) if c.get("sha256") else yes, yes, set(before[w]))
        for gone, row in Store(run).retired().items():
            if gone in model:
                kept = row["merged_into"]
                noes[kept] |= noes.pop(gone)
                before[kept] |= before.pop(gone)
                model[kept] = model[kept] or model[gone]
                del model[gone]

    for step in range(24):
        act = rng.choice(("file", "file", "file", "fetch", "link", "merge", *("yes", "no", "switch") * 2))
        clock.on(minutes=rng.choice((0, 1, 50, -1, -50)))
        waiting = [w for w, has in model.items() if has and has[1] in ("check", "scan")]
        wid = rng.choice(sorted(waiting if act == "yes" and waiting else [w for w in model if model[w]] or model
                                if act == "no" else model))
        where = (step, act, wid)
        if act == "file":
            (run / "inbox" / "x.pdf").write_bytes(rng.choice(files[int(wid[-1])]))
            command("inbox", run, "--apply", "--as", f"x.pdf={wid}")
        elif act == "fetch":
            served.update({n: rng.choice(files[n]) for n in TITLES})
            command("fetch", run)
        elif act == "link" and len(model) > 1 and rng.random() < 0.6:
            command("link", run, *sorted(rng.sample(sorted(model), 2)))
        elif act in ("yes", "no"):
            command("confirm", run, wid, act)
        elif act == "switch":
            for a, b in ((pdfs, away / "leaving"), (away / "pdfs", pdfs), (away / "leaving", away / "pdfs")):
                if a.exists():
                    os.replace(a, b)
            pdfs.mkdir(exist_ok=True)
            clock.on(hours=ahead)
            ahead = -ahead
        elif act == "merge":
            command("merge", run)
        store = Store(run)
        assert sorted(store.works()) == sorted(model), where
        assert ever <= shas(pdfs) | shas(away), where
        for w, has in model.items():
            value, f = store.works()[w]["retrieval"], lit_runfiles.paper_file(store, w)
            if has is None:
                assert not lit_store.has_file(value) and f.sha not in noes[w], (*where, w, value, f)
                continue
            assert value == has[1], (*where, w, value, has)
            if f.path is None:
                assert not any(sha(p.read_bytes()) == has[0] for p in pdfs.glob(f"{w}.*pdf")), (*where, w, has)
                continue
            assert f.sha == sha(f.path.read_bytes()), (*where, w)
            assert f.sha == has[0] or f.sha in has[3] - noes[w], (*where, w, f, has)


def test_what_is_kept_on_the_store_goes_when_the_store_writes(run):
    store = Store(run)
    writes = (lambda: store.log_call(service="download", purpose="fetch", outcome="error", paper="W0001"),
              lambda: store.set_retrieval("W0001", "missing: blocked"), lambda: store.retire("W0003", "W0002", "x"),
              lambda: store.add_records([], strand="s1"))
    for n, write in enumerate(writes):
        assert store.cached("n", lambda: n) == n == store.cached("n", lambda: -1)
        write()
