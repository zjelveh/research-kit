"""New files in a project that uses lit's collection (collection wiring spec §3.3, §3.5): a file goes into the
collection only, in the order store, older file aside, line, retrieval, text, and a stop at each step leaves the paper
with a file that can be opened. A collection that can't be reached stops the command before it changes a file. A file
of a project that is out, and one whose name the collection has with other bytes, stay in the run. A person's no
copies the file out of the collection. The hook puts back bytes that the collection lost. In every other project a
file goes to pdfs/, as before."""
import json
import os
import shutil
from pathlib import Path

import pytest

import lit_collection
import lit_retrieval
import lit_store
from build_fixture import git, write
from collection_kit import (clock, coll, computer, events, lit, project, run_in, set_collection,  # noqa: F401
                            snapshot)
from lit_fake import pdf, stop_at
from lit_store import Store
from test_lit_runfiles import (SCAN, collected, fill, found, here, line, names, own, plain, run, sha,  # noqa: F401
                               theirs)

pytestmark = pytest.mark.needs_poppler
URL = "https://pub.example.org/w{}.pdf"
NEW = own(1, "a later version")


def put(run, name, data) -> Path:
    (run / "inbox").mkdir(exist_ok=True)
    (run / "inbox" / name).write_bytes(data)
    return run / "inbox" / name


def give(run, n, data, name="x.pdf", folder=None) -> int:
    """A person files `data` as paper n."""
    if folder is None:
        put(run, name, data)
    return lit("inbox", run, *([folder] if folder else []), "--apply", "--as", f"{name}=W000{n}")


def linked(run, net, n, data) -> None:
    """Paper n is selected, and its index record has a link to a PDF that gives `data`."""
    with (run / "selected.txt").open("a") as fh:
        fh.write(f"W000{n}\n")
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": f"W900{n}", "fields": {"pdf_urls": [URL.format(n)]}}])
    net.add("pub.example.org", f"/w{n}.pdf", pdf(data))


def asked(net, n) -> int:
    return sum(1 for r in net.requests if r["url"] == URL.format(n))


def value(run, wid="W0001") -> str:
    return Store(run).works()[wid]["retrieval"]


def files(coll) -> set:
    folder = coll / "files"
    return {p.name for p in folder.iterdir()} if folder.is_dir() else set()


def beside(run) -> list:
    folder = run / "pdfs"
    return sorted(p.name for p in folder.iterdir() if p.name != "rejected") if folder.is_dir() else []


def rejected(run) -> dict:
    folder = run / "pdfs" / "rejected"
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else {}


def text_of(data) -> str:
    return f"W0001-{sha(data)[:12]}.txt"


def image_of(data) -> str:
    return f"W0001-{sha(data)[:12]}-p1.png"


def lines(run, wid="W0001") -> list:
    return [c for c in Store(run).calls() if c.get("by") and c["paper"] == wid]


def everywhere(run, coll) -> set:
    """The SHA-256 of every PDF in the run and in the collection."""
    return {sha(p.read_bytes()) for folder in (run / "pdfs", coll / "files") if folder.is_dir()
            for p in folder.rglob("*.pdf")}


# -- where a new file goes ---------------------------------------------------------------------------------------------

def test_a_file_from_the_inbox_goes_into_the_collection_only(run, coll, capsys):
    assert give(run, 1, own(1)) == 0
    assert "filed as W0001 (ok (library))" in capsys.readouterr().out
    assert files(coll) == {f"{sha(own(1))}.pdf"} and beside(run) == [text_of(own(1))]
    assert "Widgets in Small Towns" in (run / "pdfs" / text_of(own(1))).read_text()
    assert value(run) == "ok (library)"
    [c] = lines(run)
    assert (c["sha256"], c["size"], c.get("stays")) == (sha(own(1)), len(own(1)), None)
    [e] = events(coll, "file")
    assert (e["sha256"], e["whole"], e["from"]["lit_id"]) == (sha(own(1)), True, "W0001")
    assert found(run).where == "collection" and (run / "inbox" / "x.pdf").read_bytes() == own(1)


def test_a_download_goes_into_the_collection_only(run, coll, net):
    linked(run, net, 1, own(1))
    assert lit("fetch", run) == 0
    assert files(coll) == {f"{sha(own(1))}.pdf"} and beside(run) == [text_of(own(1))]
    assert value(run) == "ok (script)" and [e["whole"] for e in events(coll, "file")] == [True]
    assert lit("fetch", run) == 0 and asked(net, 1) == 1


def test_a_copy_that_an_agent_found_goes_into_the_collection_only(run, coll, net):
    linked(run, net, 1, own(1))
    (run / "agents").mkdir(exist_ok=True)
    f = run / "agents" / "find-1.jsonl"
    f.write_text(json.dumps({"paper": "W0001", "url": URL.format(1)}) + "\n")
    assert lit("ingest", run, f) == 0
    assert files(coll) == {f"{sha(own(1))}.pdf"} and beside(run) == [text_of(own(1))]
    assert value(run) == "ok (agent link)"


def test_a_scan_s_page_image_is_in_the_run(run, coll):
    assert give(run, 1, SCAN) == 0
    assert files(coll) == {f"{sha(SCAN)}.pdf"} and beside(run) == [image_of(SCAN)] and value(run) == "scan"


def test_a_refused_download_never_goes_into_the_collection(run, coll, net):
    linked(run, net, 1, own(2))
    assert lit("fetch", run) == 0
    assert files(coll) == set() and list(rejected(run).values()) == [own(2)]


@pytest.mark.parametrize("declared", ["out", None])
def test_in_another_project_a_file_goes_to_the_run(coll, tmp_path, net, declared):
    from collection_kit import run_in
    other = fill(run_in(project(tmp_path / "work", "proj-b", declared), n=0))
    linked(other, net, 1, own(1))
    assert lit("fetch", other) == 0 and give(other, 2, own(2)) == 0
    assert beside(other) == ["W0001.pdf", "W0001.txt", "W0002.pdf", "W0002.txt"] and files(coll) == set()
    assert not any("stays" in c for c in Store(other).calls())


def test_a_run_with_a_link_among_its_files_keeps_its_new_files(run, coll, tmp_path, capsys):
    """Nothing of such a run goes to the collection, as the hook says after the command."""
    (tmp_path / "elsewhere.txt").write_text("notes\n")
    (run / "more.txt").symlink_to(tmp_path / "elsewhere.txt")
    assert give(run, 1, own(1)) == 0
    assert "is a link, and lit's collection reads nothing through a link" in capsys.readouterr().err
    assert files(coll) == set() and names(run) == {"W0001.pdf": own(1)} and found(run).where == "run"
    (run / "more.txt").unlink()
    assert lit("collection", "sync", run) == 0 and files(coll) == {f"{sha(own(1))}.pdf"}


# -- a file that replaces another --------------------------------------------------------------------------------------

def test_an_older_file_in_the_run_is_set_aside_and_its_name_freed(run, coll):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    here(run, "W0001.txt", b"its text")
    assert give(run, 1, NEW) == 0
    assert beside(run) == sorted([text_of(NEW), "W0001.prev.pdf", "W0001.prev.txt"])
    assert (run / "pdfs" / "W0001.prev.pdf").read_bytes() == own(1)
    assert (run / "pdfs" / "W0001.prev.txt").read_bytes() == b"its text"
    assert (found(run).sha, found(run).where) == (sha(NEW), "collection")
    assert {e["sha256"] for e in events(coll, "file")} == {sha(own(1)), sha(NEW)}      # the older one too, by the hook


def test_an_older_file_in_the_collection_only_has_no_copy_in_the_run(run, coll, capsys):
    assert give(run, 1, own(1)) == 0 and give(run, 1, NEW) == 0
    assert names(run) == {} and found(run).sha == sha(NEW)
    capsys.readouterr()
    assert lit("path", run, "W0001", "--all") == 0
    assert f"before: {sha(own(1))}" in capsys.readouterr().out
    assert give(run, 1, own(1)) == 0 and found(run).sha == sha(own(1))                      # --as brings it back


def test_a_second_older_file_takes_the_next_free_name(run):
    here(run, "W0001.prev.pdf", b"%PDF an earlier copy")
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    assert give(run, 1, NEW) == 0
    assert names(run) == {"W0001.prev.pdf": b"%PDF an earlier copy", "W0001.prev-2.pdf": own(1)}


def test_a_copy_set_aside_already_is_used_again(run):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    os.link(run / "pdfs" / "W0001.pdf", run / "pdfs" / "W0001.prev.pdf")
    assert give(run, 1, NEW) == 0
    assert names(run) == {"W0001.prev.pdf": own(1)} and (run / "pdfs" / "W0001.prev.pdf").stat().st_nlink == 1


def test_an_old_copy_is_set_aside_when_the_paper_gets_a_file_again(run, coll, net):
    """The paper's file was refused on another computer, and a copy of it is still here: fetch downloads another."""
    line(run, "W0001", own(2))
    here(run, "W0001.pdf", own(2))
    line(run, "W0001", own(2))
    store = Store(run)
    store.log_call(service="download", purpose="fetch", outcome="wrong-paper", paper="W0001", by="person",
                   request="r1", file_sha256=sha(own(2)))
    store.set_retrieval("W0001", "missing: wrong-paper")
    linked(run, net, 1, own(1))
    assert lit("fetch", run) == 0
    assert value(run) == "ok (script)" and found(run).sha == sha(own(1)) and names(run) == {"W0001.prev.pdf": own(2)}


def test_without_a_collection_a_refused_file_that_is_still_here_doesn_t_stop_fetch(plain, net):
    """As in a project that uses the collection: another computer's no took the file out of the paper."""
    line(plain, "W0001", own(2))
    here(plain, "W0001.pdf", own(2))
    assert lit("confirm", plain, "W0001", "no") == 0
    here(plain, "W0001.pdf", own(2))
    linked(plain, net, 1, own(1))
    assert lit("fetch", plain) == 0
    assert value(plain) == "ok (script)" and names(plain) == {"W0001.pdf": own(1), "W0001.prev.pdf": own(2)}


def test_a_file_put_in_the_run_by_hand_is_still_left_alone_by_fetch(run, net, capsys):
    linked(run, net, 1, own(1))
    here(run, "W0001.pdf", b"%PDF by hand")
    assert lit("fetch", run) == 0
    assert "pdfs/W0001.pdf is there but lit didn't file it" in capsys.readouterr().out and asked(net, 1) == 0


# -- a stop at each step -----------------------------------------------------------------------------------------------

def is_part(self, **_) -> bool:
    return Path(self).name.startswith(".inbox-") and Path(self).suffix == ".part"


STEPS = {"before-store": (lit_collection.Collection, "store", None),
         "before-aside": (lit_retrieval, "set_aside", None),
         "before-freed": (Path, "unlink", lambda self, **k: self.name == "W0001.pdf"),
         "before-line": (Store, "log_call", lambda *a, **k: k.get("sha256")),
         "before-value": (Store, "set_retrieval", None),
         "before-text": (lit_retrieval, "write_beside", None),
         "before-temporary": (Path, "unlink", is_part)}
LOGGED = ("before-value", "before-text", "before-temporary")        # the line is written: the new file is the paper's


def stopped(monkeypatch, step, *args) -> None:
    owner, name, when = STEPS[step]
    restore = stop_at(monkeypatch, owner, name, **({"when": when} if when else {}))
    with pytest.raises(KeyboardInterrupt):
        lit(*args)
    restore()


@pytest.mark.parametrize("after", ["again", "link", "no", "fetch"])
@pytest.mark.parametrize("step", STEPS)
def test_a_replacement_that_stops_anywhere_leaves_a_file_that_can_be_opened(run, coll, net, monkeypatch, step, after):
    """The paper had a scan in the run, and a person files its text version."""
    linked(run, net, 1, own(1))
    line(run, "W0001", SCAN, identity="scan", value="scan", by="person")
    here(run, "W0001.pdf", SCAN)
    assert give(run, 2, own(2)) == 0
    put(run, "new.pdf", NEW)
    stopped(monkeypatch, step, "inbox", run, "--apply", "--as", "new.pdf=W0001")
    now = NEW if step in LOGGED else SCAN
    f = found(run)
    assert f.sha == sha(now) == sha(f.path.read_bytes()) and f.old is None
    assert value(run) == ("ok (library)" if step in LOGGED[1:] else "scan")
    assert {sha(SCAN), sha(now)} <= everywhere(run, coll)
    known = "ok (library)" if step in LOGGED else "scan"                # what the next command makes of it
    if after == "again":
        assert give(run, 1, NEW, "new.pdf") == 0
        assert (value(run), found(run).sha) == ("ok (library)", sha(NEW))
        assert names(run) == {"W0001.prev.pdf": SCAN} and lit("path", run, "W0001") == 0 and text_of(NEW) in beside(run)
    elif after == "link":
        assert lit("link", run, "W0001", "W0002") == 0
        assert (value(run), found(run).sha) == (known, sha(now))
    elif after == "no":
        assert lit("confirm", run, "W0001", "no") == 0
        assert value(run) == "missing: wrong-paper" and found(run)[1:4] == ("", None, "none")
        assert rejected(run) == {f"W0001-{sha(now)[:12]}.pdf": now}
        assert lines(run)[-1]["file_sha256"] == sha(now)
    else:
        assert lit("fetch", run) == 0 and asked(net, 1) == 0            # it has a file
        assert (value(run), found(run).sha) == (known, sha(now))
    assert {sha(SCAN), sha(now)} <= everywhere(run, coll)
    assert not [p for p in (run / "pdfs").iterdir() if p.name.startswith(".")]


@pytest.mark.parametrize("step", ["before-store", "before-line", "before-value", "before-text"])
def test_a_download_that_stops_is_asked_again_only_when_no_line_names_it(run, coll, net, monkeypatch, step):
    linked(run, net, 1, own(1))
    stopped(monkeypatch, step, "fetch", run)
    assert files(coll) == (set() if step == "before-store" else {f"{sha(own(1))}.pdf"})
    assert value(run) == ("ok (script)" if step == "before-text" else "")
    assert [c["sha256"] for c in lines(run)] == ([sha(own(1))] if step in LOGGED else [])
    assert lit("fetch", run) == 0
    assert value(run) == "ok (script)" and found(run).where == "collection" and names(run) == {}
    assert asked(net, 1) == (1 if step in LOGGED else 2) and len(lines(run)) == 1
    assert len(events(coll, "file")) == 1


def test_a_stop_before_the_retrieval_of_a_paper_that_then_merges(run, coll, monkeypatch):
    """The last line of the merged paper is about W0002's file, which is its file too: it has none of its own."""
    put(run, "b.pdf", own(2))
    stopped(monkeypatch, "before-value", "inbox", run, "--apply", "--as", "b.pdf=W0002")
    assert value(run, "W0002") == ""
    merged_without_recovering(run)
    assert value(run) == ""
    assert lit("merge", run) == 0
    assert (value(run), found(run).sha, found(run).where) == ("ok (library)", sha(own(2)), "collection")


def merged_without_recovering(run) -> None:
    """W0002 merges into W0001 in a command that finishes nothing first, as a search does."""
    import lit_merge
    with Store.open(run, "search") as store:
        store.add_records([{"source": "crossref", "source_id": "10.5555/both", "fields": {
            "title": "Widgets in Small Towns: A Field Study", "authors": ["Jane Doe"], "year": 2019,
            "doi": "10.5555/w.1", "version_dois": ["10.5555/w.2"]}}], strand="s1")
        lit_merge.merge(store)
        assert store.resolve("W0002") == "W0001"


def test_the_line_of_a_merged_paper_s_file_never_gives_its_status_to_another(run, coll, monkeypatch):
    """W0001 has a scan that waits. W0002's filing stopped before its retrieval, and then W0002 merged into W0001: the
    last line is about W0002's file, which is set aside."""
    assert give(run, 1, SCAN) == 0
    put(run, "b.pdf", own(2))
    stopped(monkeypatch, "before-value", "inbox", run, "--apply", "--as", "b.pdf=W0002")
    merged_without_recovering(run)
    assert lit("merge", run) == 0
    assert (value(run), found(run).sha) == ("scan", sha(SCAN))


@pytest.mark.parametrize("stops", [1, 2])
def test_a_merge_after_a_stopped_link_keeps_the_retrieval_of_the_paper_s_file(run, coll, monkeypatch, stops):
    """W0003 merged into W0001, which has its file now, and the link stopped before works.csv was written. Then W0002,
    with a file of its own, merges too, in a command that finishes nothing first, and that can stop there as well."""
    line(run, "W0003", own(3), identity="check", value="check")
    line(run, "W0002", own(2))
    for n in (2, 3):
        here(run, f"W000{n}.pdf", own(n))
    restore = stop_at(monkeypatch, Store, "write_works")
    with pytest.raises(KeyboardInterrupt):
        lit("link", run, "W0001", "W0003")
    if stops == 2:
        with pytest.raises(KeyboardInterrupt):
            merged_without_recovering(run)
    restore()
    merged_without_recovering(run)
    for _ in range(2):
        assert (value(run), found(run).sha) == ("check", sha(own(3)))
        assert lit("merge", run) == 0


# -- what a stopped command left, in a clone too ----------------------------------------------------------------------

def test_recover_works_without_a_pdfs_folder(run, coll, tmp_path):
    collected(tmp_path, own(1))
    line(run, "W0001", own(1), value="")
    assert not (run / "pdfs").exists()
    assert lit("merge", run) == 0
    assert value(run) == "ok (script)" and not (run / "pdfs").exists()


def test_recover_waits_for_a_file_that_can_t_be_opened(run, coll, tmp_path):
    line(run, "W0001", own(1), value="")
    assert lit("merge", run) == 0 and value(run) == ""
    collected(tmp_path, own(1))
    assert lit("merge", run) == 0 and value(run) == "ok (script)"


@pytest.mark.parametrize("place", ["collection", "prev"])
def test_a_confirmed_scan_stays_confirmed(run, coll, tmp_path, place):
    assert give(run, 1, SCAN) == 0 and lit("confirm", run, "W0001", "yes") == 0
    if place == "prev":
        here(run, "W0001.prev.pdf", SCAN)
    assert value(run) == "ok (library)"
    for command in (("merge", run), ("fetch", run), ("inbox", run, "--apply")):
        assert lit(*command) == 0 and value(run) == "ok (library)"


@pytest.mark.parametrize("clone", [False, True])
def test_a_yes_that_stopped_is_finished(run, coll, monkeypatch, clone):
    assert give(run, 1, SCAN) == 0
    stopped(monkeypatch, "before-value", "confirm", run, "W0001", "yes")
    assert value(run) == "scan"
    if clone:
        for p in (run / "pdfs").iterdir():
            p.unlink()
        (run / "pdfs").rmdir()
    assert lit("merge", run) == 0
    assert value(run) == "ok (library)" and found(run).where == "collection"


def test_a_text_of_an_old_copy_isn_t_made(run, coll, tmp_path):
    collected(tmp_path, NEW)
    line(run, "W0001", own(1))
    line(run, "W0001", NEW)
    here(run, "W0001.pdf", own(1))
    assert lit("merge", run) == 0
    assert beside(run) == ["W0001.pdf"]


def test_the_screening_finishes_a_stopped_filing_in_a_clone(run, coll, tmp_path):
    import lit_screen
    collected(tmp_path, own(1))
    line(run, "W0001", own(1), value="")
    with Store.open(run, "screen") as store:
        lit_screen.finish(store)
    assert value(run) == "ok (script)"


# -- the collection can't be reached -----------------------------------------------------------------------------------

def test_a_command_that_stores_a_file_stops_first(run, coll, tmp_path, net, capsys):
    linked(run, net, 1, own(1))
    put(run, "b.pdf", own(2))
    here(run, "W0003.pdf", b"%PDF by hand")
    here(run, ".download-left.part", b"%PDF of a command that stopped")
    find = run / "agents" / "find-1.jsonl"
    find.parent.mkdir(exist_ok=True)
    find.write_text(json.dumps({"paper": "W0001", "url": URL.format(1)}) + "\n"
                    + json.dumps({"paper": "W0001", "status": "found", "searches_used": 1}) + "\n")
    set_collection(tmp_path / "elsewhere")
    line(run, "W0003", own(3), value="")
    was, log = snapshot(run / "pdfs"), (run / "calls.jsonl").read_bytes()
    net.requests.clear()
    for command in (("fetch", run), ("ingest", run, find), ("inbox", run, "--apply"),
                    ("inbox", run, "--apply", "--as", "b.pdf=W0002")):
        capsys.readouterr()
        assert lit(*command) == 2, command
        err = capsys.readouterr().err
        assert "can't be reached" in err and "no file was downloaded or changed" in err, command
        assert snapshot(run / "pdfs") == was and (run / "calls.jsonl").read_bytes() == log and net.requests == []
    assert lit("inbox", run) == 0                                       # one that files nothing goes on
    assert lit("merge", run) == 0 and not (tmp_path / "elsewhere").exists()


def test_a_queued_fetch_stops_first_too(run, coll, tmp_path, net, capsys):
    from datetime import datetime, timedelta, timezone
    linked(run, net, 1, own(1))
    with Store.open(run, "fetch") as store:
        store.enqueue("openalex", "rate limit", datetime.now(timezone.utc) - timedelta(hours=1), {"command": "fetch"},
                      budget=False)
    set_collection(tmp_path / "elsewhere")
    net.requests.clear()
    assert lit("resume", run) == 2 and net.requests == [] and beside(run) == []


# -- the collection has the name with other bytes ----------------------------------------------------------------------

def arriving(coll, data) -> Path:
    """Another computer's copy, of which half is here."""
    (coll / "files").mkdir(exist_ok=True)
    path = coll / "files" / f"{sha(data)}.pdf"
    path.write_bytes(data[:len(data) // 2])
    return path


def test_a_whole_copy_stays_in_the_run_while_another_computer_s_arrives(run, coll, capsys):
    line(run, "W0001", SCAN, identity="scan", value="scan")
    here(run, "W0001.pdf", SCAN)
    part = arriving(coll, NEW)
    assert give(run, 1, NEW) == 0
    assert "W0001: lit's collection has this file's name with other bytes" in capsys.readouterr().err
    assert names(run) == {"W0001.pdf": NEW, "W0001.prev.pdf": SCAN} and (run / "pdfs" / "W0001.txt").is_file()
    assert part.read_bytes() == NEW[:len(NEW) // 2] and value(run) == "ok (library)"
    assert "stays" not in lines(run)[-1]
    assert [e["whole"] for e in events(coll, "file") if e["sha256"] == sha(NEW)] == [False]
    part.unlink()
    part.write_bytes(NEW)                                               # it came
    assert lit("merge", run) == 0
    assert [e["whole"] for e in events(coll, "file") if e["sha256"] == sha(NEW)] == [False, True]
    assert found(run).where == "run"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_copy_in_the_collection_that_can_t_be_read_stops_no_filing(run, coll, capsys):
    """The new file stays in the run, as while another computer's copy arrives, and the command's others are filed."""
    stored = arriving(coll, own(1))
    stored.chmod(0)
    put(run, "y.pdf", own(2))
    put(run, "x.pdf", own(1))
    assert lit("inbox", run, "--apply", "--as", "x.pdf=W0001", "--as", "y.pdf=W0002") == 0
    assert "W0001: lit's collection has this file's name, and it can't be read" in capsys.readouterr().err
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == own(1) and found(run).where == "run"
    assert value(run, "W0002").startswith("ok") and f"{sha(own(2))}.pdf" in files(coll)


def test_a_download_stays_in_the_run_too(run, coll, net):
    linked(run, net, 1, own(1))
    arriving(coll, own(1))
    assert lit("fetch", run) == 0
    assert names(run) == {"W0001.pdf": own(1)} and value(run) == "ok (script)" and found(run).where == "run"


# -- a file of a project that is out -----------------------------------------------------------------------------------

@pytest.fixture
def away(coll, tmp_path) -> Path:
    """A folder of a project that is declared out, with a PDF of paper 1."""
    folder = project(tmp_path / "work", "proj-out", "out") / "papers"
    folder.mkdir()
    (folder / "x.pdf").write_bytes(own(1))
    return folder


def test_a_file_of_a_project_that_is_out_stays_in_the_run(run, coll, away, tmp_path, capsys):
    line(run, "W0001", SCAN, identity="scan", value="scan")
    here(run, "W0001.pdf", SCAN)
    assert give(run, 1, own(1), folder=away) == 0
    out = capsys.readouterr().out
    assert "stays in the run: it is in another project: proj-out is declared out" in out
    assert names(run) == {"W0001.pdf": own(1), "W0001.prev.pdf": SCAN} and value(run) == "ok (library)"
    said = lines(run)[-1]["stays"]
    assert "isn't in lit's collection" in said
    assert "proj-out" not in said and str(tmp_path) not in said         # the log is committed with the project
    for command in (("merge", run), ("collection", "sync", run)):
        assert lit(*command) == 0
    assert f"{sha(own(1))}.pdf" not in files(coll) and sha(own(1)) not in {e["sha256"] for e in events(coll, "file")}
    assert (found(run).where, found(run).sha) == ("run", sha(own(1)))


@pytest.mark.parametrize("how", ["link", "folder"])
def test_the_real_path_counts(run, coll, away, how):
    if how == "link":
        (run / "inbox").mkdir(exist_ok=True)
        (run / "inbox" / "x.pdf").symlink_to(away / "x.pdf")
        folder = run / "inbox"
    else:
        folder = run.parent / "their-papers"
        folder.symlink_to(away, target_is_directory=True)
    assert give(run, 1, own(1), folder=folder) == 0
    assert files(coll) == set() and names(run) == {"W0001.pdf": own(1)} and lines(run)[-1]["stays"]


def test_a_file_of_a_project_that_is_in_goes_into_the_collection(run, coll, tmp_path):
    folder = project(tmp_path / "work", "proj-in")
    (folder / "x.pdf").write_bytes(own(1))
    loose = tmp_path / "downloads"
    loose.mkdir()
    (loose / "x.pdf").write_bytes(own(2))
    assert give(run, 1, own(1), folder=folder) == 0 and give(run, 2, own(2), folder=loose) == 0
    assert files(coll) == {f"{sha(own(1))}.pdf", f"{sha(own(2))}.pdf"} and names(run) == {}


def test_a_file_that_stays_never_gets_in_by_way_of_the_run(run, coll, away):
    """A no puts it in pdfs/rejected/, and --as files it again from there: it is still the other project's."""
    assert give(run, 1, own(1), folder=away) == 0 and lit("confirm", run, "W0001", "no") == 0
    assert give(run, 1, own(1), f"W0001-{sha(own(1))[:12]}.pdf", run / "pdfs" / "rejected") == 0
    assert names(run) == {"W0001.pdf": own(1)} and lines(run)[-1]["stays"] and files(coll) == set()
    assert events(coll, "file") == [] and events(coll, "id") == [] and events(coll, "not-this-paper") == []
    assert give(run, 1, own(1), "again.pdf") == 0                       # it is the paper's file already
    assert lines(run)[-1]["stays"] and files(coll) == set()


def test_the_same_bytes_from_a_download_go_into_the_collection(run, coll, away, net):
    """What anyone can download is no secret of the other project."""
    assert give(run, 2, own(1), folder=away) == 0
    linked(run, net, 1, own(1))
    assert lit("fetch", run) == 0
    assert files(coll) == {f"{sha(own(1))}.pdf"} and [e["from"]["lit_id"] for e in events(coll, "file")] == ["W0001"]


def test_the_check_s_answer_says_that_it_would_stay(run, coll, away, capsys):
    assert lit("inbox", run, away, "--as", "x.pdf=W0001") == 0
    out = capsys.readouterr().out
    assert "would be filed as W0001" in out and "stays in the run: it is in another project" in out


@pytest.mark.parametrize("start", ["undeclared", "out", "no collection set"])
def test_a_file_that_was_filed_before_the_project_joined_stays(coll, away, tmp_path, capsys, start):
    """The line says so whatever the run's own project says of the collection, since it can join later."""
    p = project(tmp_path / "work", "proj-b", {"undeclared": None, "out": "out"}.get(start, "in"))
    run = fill(run_in(p, n=0))
    if start == "no collection set":
        set_collection("")
    assert give(run, 1, own(1), folder=away) == 0 and give(run, 2, own(2)) == 0
    assert ("it stays in the run" in capsys.readouterr().out) is (start != "no collection set")
    assert [bool(lines(run, w)[-1].get("stays")) for w in ("W0001", "W0002")] == [True, False]
    set_collection(coll)
    write(p / "lit.toml", '# it joins\ncollection = "in"\n')
    git(p, "add", "-A")
    git(p, "commit", "-qm", "in")
    assert lit("merge", run) == 0 and lit("collection", "sync", run) == 0
    assert files(coll) == {f"{sha(own(2))}.pdf"} and {e["sha256"] for e in events(coll, "file")} == {sha(own(2))}


def beside_run(run, name="run2"):
    """Another run of the same project."""
    other = run.with_name(name)
    shutil.copytree(run, other, ignore=shutil.ignore_patterns("pdfs", "calls.jsonl"))
    return other


@pytest.mark.parametrize("how", ["from the run", "a copy in the inbox", "from the library", "a copy, downloaded"])
def test_a_file_that_stays_in_one_run_stays_in_the_others(run, coll, away, how, capsys):
    other = beside_run(run)
    assert give(run, 1, own(1), folder=away) == 0
    capsys.readouterr()
    folder = {"from the run": run / "pdfs", "from the library": run.parents[1] / "pdfs",
              "a copy, downloaded": away.parents[1] / "downloads"}.get(how)
    if how in ("from the library", "a copy, downloaded"):
        shutil.copytree(run / "pdfs", folder)
    assert give(other, 1, own(1), "W0001.pdf", folder) == 0
    assert "stays in the run: it was filed before from another project" in capsys.readouterr().out
    assert lines(other)[-1]["stays"] and files(coll) == set() and events(coll, "file") == []


def test_a_copy_in_a_project_that_is_in_stays_too(run, coll, away, tmp_path):
    """Its runs say where they got the file."""
    other = fill(run_in(project(tmp_path / "work", "proj-c"), n=0))
    assert give(other, 1, own(1), folder=away) == 0
    assert give(run, 1, own(1), "W0001.pdf", other / "pdfs") == 0
    assert lines(run)[-1]["stays"] and files(coll) == set()


def test_a_file_of_the_library_that_the_kit_marked_stays_too(run, coll, capsys):
    """`sources.py add` stored it in the project's library, from a project that isn't in, and its record says so."""
    top = run.parents[3]
    record = top / ".git" / "research-kit" / "sources.jsonl"
    record.parent.mkdir()
    record.write_text(json.dumps({"sha256": sha(own(1)), "stays": "it is in another project"}) + "\n")
    folder = run.parents[1] / "sources"
    folder.mkdir()
    (folder / "x.pdf").write_bytes(own(1))
    assert give(run, 1, own(1), folder=folder) == 0
    assert "stays in the run: it was filed before from another project" in capsys.readouterr().out
    assert lines(run)[-1]["stays"] and lit("collection", "sync", run) == 0
    assert files(coll) == set() and events(coll, "file") == []


# -- a project's own files (§3.3, §3.4) --------------------------------------------------------------------------------

@pytest.mark.parametrize("folder, mine", [
    ("drafts", True), ("notes/lit/sources", True), ("notes/lit/pdfs", False), ("notes/lit/searches/run/inbox", False),
    ("../downloads", False), ("../proj-c/drafts", True), ("../proj-c/notes/lit/pdfs", False)])
def test_a_project_s_own_file_is_marked(run, coll, tmp_path, net, folder, mine):
    """On the line and in the event, so that no other project gets it."""
    from test_lit_fetch_collection import select
    project(tmp_path / "work", "proj-c")
    where = run.parents[3] / folder
    where.mkdir(parents=True, exist_ok=True)
    (where / "x.pdf").write_bytes(own(1))
    assert give(run, 1, own(1), folder=where) == 0
    assert (lines(run)[-1].get("own"), [e.get("own") for e in events(coll, "file")]) == ((True, [True]) if mine else
                                                                                         (None, [None]))
    other = fill(run_in(project(tmp_path / "work", "proj-z"), n=0))
    select(other, 1)
    assert lit("fetch", other) == 0
    assert (value(other), found(other).sha) == (("missing: not-found", "") if mine else
                                                ("ok (collection)", sha(own(1))))


def test_a_copy_of_a_project_s_own_file_is_marked_too(run, coll):
    """Filed again from the run, or in another run, it is still the project's."""
    drafts, other = run.parents[3] / "drafts", beside_run(run)
    drafts.mkdir()
    (drafts / "x.pdf").write_bytes(own(1))
    assert give(run, 1, own(1), folder=drafts) == 0 and give(run, 1, own(1)) == 0 and give(other, 1, own(1)) == 0
    assert [c["own"] for r in (run, other) for c in lines(r)] == [True] * 3


def test_a_project_s_own_file_is_marked_before_the_project_joins(coll, tmp_path, capsys):
    p = project(tmp_path / "work", "proj-b", None)
    run, drafts = fill(run_in(p, n=0)), p / "drafts"
    drafts.mkdir()
    (drafts / "x.pdf").write_bytes(own(1))
    set_collection("")
    assert give(run, 1, own(1), folder=drafts) == 0 and lines(run)[-1]["own"] is True
    set_collection(coll)
    write(p / "lit.toml", 'collection = "in"\n')
    assert lit("collection", "sync", run) == 0 and [e["own"] for e in events(coll, "file")] == [True]


def test_a_draft_of_a_project_outside_git_is_marked_before_its_lit_toml_is_there(coll, tmp_path):
    """The draft's folder alone doesn't say that it is in a project: the run is in one."""
    p = tmp_path / "work" / "plain"
    run, drafts = fill(run_in(p, n=0)), p / "drafts"
    drafts.mkdir()
    (drafts / "x.pdf").write_bytes(own(1))
    assert give(run, 1, own(1), folder=drafts) == 0 and lines(run)[-1].get("own") is True
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "x.pdf").write_bytes(own(2))
    assert give(run, 2, own(2), folder=tmp_path / "downloads") == 0 and "own" not in lines(run, "W0002")[-1]


@pytest.mark.parametrize("step", ["before-value", "before-text-in-run"])
def test_a_filing_that_stays_and_stops_is_finished(run, coll, away, monkeypatch, step):
    owner, name = (Store, "set_retrieval") if step == "before-value" else (lit_retrieval, "write_beside")
    restore = stop_at(monkeypatch, owner, name)
    with pytest.raises(KeyboardInterrupt):
        give(run, 1, own(1), folder=away)
    restore()
    assert lit("merge", run) == 0
    assert value(run) == "ok (library)" and beside(run) == ["W0001.pdf", "W0001.txt"] and files(coll) == set()


@pytest.mark.parametrize("why", ["stays", "arriving"])
@pytest.mark.parametrize("step", ["before-move", "before-line"])
def test_a_file_kept_in_the_run_is_there_before_its_line(run, coll, away, monkeypatch, step, why):
    """After a stop the paper's line names the scan that it had, which can be opened, and the next filing puts the
    new file in its place once."""
    here(run, "W0001.pdf", SCAN)
    line(run, "W0001", SCAN, identity="scan", value="scan", by="person")
    if why == "arriving":
        arriving(coll, own(1))
    folder = away if why == "stays" else None
    owner, name, when = ((os, "replace", lambda *a, **k: str(a[0]).endswith(".part")) if step == "before-move"
                         else STEPS["before-line"])
    restore = stop_at(monkeypatch, owner, name, when=when)
    with pytest.raises(KeyboardInterrupt):
        give(run, 1, own(1), folder=folder)
    restore()
    assert lit("merge", run) == 0
    f = found(run)
    assert f.sha == sha(SCAN) == sha(f.path.read_bytes()) and value(run) == "scan" and len(lines(run)) == 1
    assert give(run, 1, own(1), folder=folder) == 0
    assert names(run) == {"W0001.pdf": own(1), "W0001.prev.pdf": SCAN} and found(run).where == "run"
    assert value(run) == "ok (library)" and (run / "pdfs" / "W0001.txt").is_file()


def test_a_no_on_a_line_whose_file_never_came_says_to_file_it_again(run, coll, away, capsys):
    """The line is of a filing that stopped before the project used the collection. The scan that the paper had is an
    old copy: taking it out of the run wouldn't help."""
    here(run, "W0001.pdf", SCAN)
    line(run, "W0001", SCAN, identity="scan", value="scan", by="person")
    line(run, "W0001", own(1), value="scan", by="person")
    assert names(run)["W0001.pdf"] == SCAN and value(run) == "scan"
    capsys.readouterr()
    assert lit("confirm", run, "W0001", "no") == 2
    said = capsys.readouterr().err
    assert "file it again with lit inbox --as" in said and "take pdfs/" not in said
    assert give(run, 1, own(1), folder=away) == 0 and names(run)["W0001.pdf"] == own(1) and value(run) == "ok (library)"


def test_a_copy_that_a_killed_command_left_in_the_collection_is_no_obstacle(run, coll):
    """Another process can have the same number later, as in a container; the copy can't be written over."""
    assert give(run, 2, own(2)) == 0
    part = coll / "files" / f"{sha(own(1))}.pdf.{lit_collection.Collection(coll).computer()}.{os.getpid()}.part"
    part.write_bytes(own(1)[:200])
    part.chmod(0o444)
    assert give(run, 1, own(1)) == 0 and files(coll) == {f"{sha(own(1))}.pdf", f"{sha(own(2))}.pdf"}


# -- a PDF that was filed before (§3.5) --------------------------------------------------------------------------------

@pytest.fixture
def selected(run):
    (run / "selected.txt").write_text("W0001\nW0002\n")
    return run


def test_the_inbox_stores_a_missing_file_again(selected, coll, capsys):
    run = selected
    assert give(run, 1, SCAN) == 0 and lit("confirm", run, "W0001", "yes") == 0
    (coll / "files" / f"{sha(SCAN)}.pdf").unlink()
    was = lines(run)
    capsys.readouterr()
    assert lit("inbox", run) == 0
    assert "would be stored again" in capsys.readouterr().out and files(coll) == set()
    assert lit("inbox", run, "--apply") == 0
    out = capsys.readouterr().out
    assert "filed before (as W0001), and its file is gone from the collection" in out and "stored again" in out
    assert "inbox: 1 filed" in out and "warning" not in out
    assert files(coll) == {f"{sha(SCAN)}.pdf"} and found(run).where == "collection" and names(run) == {}
    assert value(run) == "ok (library)" and lines(run) == was           # the person's yes stands
    capsys.readouterr()
    assert lit("inbox", run, "--apply") == 0
    assert "filed before (as W0001); skipped" in capsys.readouterr().out


def test_a_file_stored_again_gets_the_retrieval_that_its_filing_didn_t_set(selected, coll, monkeypatch):
    """The filing that replaced a check stopped after its line, and then the collection lost the file."""
    run = selected
    line(run, "W0001", own(1), identity="check", value="check")
    here(run, "W0001.pdf", own(1))
    put(run, "x.pdf", NEW)
    stopped(monkeypatch, "before-value", "inbox", run, "--apply", "--as", "x.pdf=W0001")
    (coll / "files" / f"{sha(NEW)}.pdf").unlink()
    assert lit("merge", run) == 0 and value(run) == "check"                  # not without its file
    assert lit("inbox", run, "--apply") == 0
    assert (value(run), found(run).sha, found(run).where) == ("ok (library)", sha(NEW), "collection")
    assert len(lines(run)) == 2


def test_a_dry_inbox_knows_a_filed_file_while_the_collection_can_t_be_reached(selected, coll, tmp_path, capsys):
    run = selected
    assert give(run, 1, own(1)) == 0
    set_collection(tmp_path / "elsewhere")
    capsys.readouterr()
    assert lit("inbox", run) == 0
    out = capsys.readouterr().out
    assert "filed before (as W0001); skipped" in out and "inbox: 0 would be filed" in out


def test_a_file_held_back_by_as_isn_t_stored_again(selected, coll, capsys):
    run = selected
    assert give(run, 1, own(1)) == 0
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    capsys.readouterr()
    assert give(run, 2, own(2), "b.pdf") == 0
    assert "would be stored again by a run without --as" in capsys.readouterr().out
    assert f"{sha(own(1))}.pdf" not in files(coll)


def test_only_the_paper_s_own_file_is_stored_again(selected, coll, capsys):
    """An earlier file of the paper, and one that a person refused, are skipped as before."""
    run = selected
    assert give(run, 1, own(1), "a.pdf") == 0 and give(run, 1, NEW, "b.pdf") == 0
    assert give(run, 2, own(3), "c.pdf") == 0 and lit("confirm", run, "W0002", "no") == 0
    for data in (own(1), own(3)):
        (coll / "files" / f"{sha(data)}.pdf").unlink()
    capsys.readouterr()
    assert lit("inbox", run, "--apply") == 0
    assert capsys.readouterr().out.count("; skipped") == 3 and files(coll) == {f"{sha(NEW)}.pdf"}


def test_a_file_that_another_computer_stored_gets_this_computer_s_event(selected, coll, tmp_path, monkeypatch):
    """It is whole here now, so it is gone, not arriving, when it is deleted later."""
    run = selected
    assert give(run, 1, own(1)) == 0
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    computer(monkeypatch, tmp_path, "host-b")
    assert found(run).where == "arriving"
    assert lit("inbox", run, "--apply") == 0 and found(run).where == "collection"
    assert [e["host"] for e in events(coll, "file")].count("host-b") == 1
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    assert found(run).where == "gone"


def test_a_missing_file_that_stays_comes_back_into_the_run(selected, coll, away):
    run = selected
    assert give(run, 1, own(1), folder=away) == 0
    (run / "pdfs" / "W0001.pdf").unlink()
    put(run, "again.pdf", own(1))
    assert lit("inbox", run, "--apply") == 0
    assert names(run) == {"W0001.pdf": own(1)} and files(coll) == set() and (run / "pdfs" / "W0001.txt").is_file()


def test_a_copy_of_a_project_that_is_out_doesn_t_bring_a_collected_file_back(selected, coll, away, capsys):
    """The paper's line doesn't say that the file stays, so the hook would store it: only --as files this copy."""
    run = selected
    assert give(run, 1, own(1)) == 0
    (run / "inbox" / "x.pdf").unlink()
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    capsys.readouterr()
    assert lit("inbox", run, away, "--apply") == 0
    out = capsys.readouterr().out
    assert "name it with --as to file it in the run" in out and "1 left in place" in out
    assert files(coll) == set() and names(run) == {}
    assert give(run, 1, own(1), folder=away) == 0
    assert names(run) == {"W0001.pdf": own(1)} and files(coll) == set()


def test_a_missing_file_whose_name_is_arriving_comes_back_into_the_run(selected, coll):
    run = selected
    assert give(run, 1, own(1)) == 0
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    arriving(coll, own(1))
    here(run, "W0001.pdf", NEW)
    line(run, "W0001", NEW)
    line(run, "W0001", own(1))
    assert lit("inbox", run, "--apply") == 0
    assert names(run) == {"W0001.pdf": own(1), "W0001.prev.pdf": NEW} and found(run).where == "run"


def test_in_another_project_a_missing_file_isn_t_stored_again(plain, capsys):
    (plain / "selected.txt").write_text("W0001\n")
    assert give(plain, 1, own(1)) == 0
    (plain / "pdfs" / "W0001.pdf").unlink()
    capsys.readouterr()
    assert lit("inbox", plain, "--apply") == 0
    assert "W0001 matches but has a file (ok (library))" in capsys.readouterr().out and names(plain) == {}


# -- a person's no (§3.5) ----------------------------------------------------------------------------------------------

def test_a_no_copies_the_file_out_of_the_collection(run, coll, capsys):
    assert give(run, 1, own(1)) == 0
    capsys.readouterr()
    assert lit("confirm", run, "W0001", "no") == 0
    name = f"W0001-{sha(own(1))[:12]}.pdf"
    assert f"the file is kept as pdfs/rejected/{name}" in capsys.readouterr().out
    assert rejected(run) == {name: own(1)} and beside(run) == [] and files(coll) == {f"{sha(own(1))}.pdf"}
    assert (run / "pdfs" / "rejected" / name).stat().st_mode & 0o200    # an ordinary file of the run
    assert value(run) == "missing: wrong-paper" and len(events(coll, "not-this-paper")) == 1
    assert give(run, 1, own(1), name, run / "pdfs" / "rejected") == 0   # the way to undo it stays the same
    assert value(run) == "ok (library)" and found(run).where == "collection"


def test_a_no_leaves_an_old_copy_where_it_is(run, coll):
    """An old copy under the paper's name isn't the file that was refused."""
    assert give(run, 1, NEW) == 0
    here(run, "W0001.pdf", own(1))
    here(run, "W0001.txt", b"its text")
    line(run, "W0001", own(1))
    line(run, "W0001", NEW)
    assert found(run).old and lit("confirm", run, "W0001", "no") == 0
    assert rejected(run) == {f"W0001-{sha(NEW)[:12]}.pdf": NEW} and beside(run) == ["W0001.pdf", "W0001.txt"]
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == own(1)


def test_without_a_collection_a_no_leaves_a_file_that_isn_t_the_paper_s(plain):
    """W0001 has W0002's file, which is on another computer, and a file that it had itself before is here."""
    line(plain, "W0001", own(3))
    line(plain, "W0001", NEW)
    assert lit("confirm", plain, "W0001", "no") == 0
    line(plain, "W0002", own(2))
    assert lit("link", plain, "W0001", "W0002") == 0
    here(plain, "W0001.pdf", own(3))
    here(plain, "W0001.txt", b"its text")
    assert found(plain).old and lit("confirm", plain, "W0001", "no") == 0
    assert names(plain) == {"W0001.pdf": own(3)} and rejected(plain) == {} and (plain / "pdfs" / "W0001.txt").is_file()


def test_a_no_moves_the_file_of_the_run_and_a_copy_set_aside(run, coll):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    here(run, "W0001.txt", b"its text")
    line(run, "W0002", own(2))
    here(run, "W0002.prev.pdf", own(2))
    here(run, "W0002.prev.txt", b"its text")
    assert lit("confirm", run, "W0001", "no") == 0 and lit("confirm", run, "W0002", "no") == 0
    assert set(rejected(run).values()) == {own(1), own(2)} and beside(run) == []


NO_STEPS = {"before-line": (Store, "log_call", None), "before-copy": (lit_retrieval.shutil, "copyfile", None),
            "before-move": (lit_retrieval, "reject", None),
            "before-text": (Path, "unlink", lambda self, **k: self.name == text_of(NEW)),
            "before-value": (Store, "set_retrieval", None)}


@pytest.mark.parametrize("after", ["again", "merge", "fetch", "file"])
@pytest.mark.parametrize("old", [False, True])
@pytest.mark.parametrize("step", NO_STEPS)
def test_a_no_that_stops_anywhere_is_finished_with_the_file_on_its_line(run, coll, net, monkeypatch, step, old, after):
    assert give(run, 1, NEW) == 0
    if old:
        line(run, "W0001", own(1))
        here(run, "W0001.pdf", own(1))
        line(run, "W0001", NEW)
    linked(run, net, 1, NEW)                                            # the link gives the refused file again
    owner, name, when = NO_STEPS[step]
    restore = stop_at(monkeypatch, owner, name, **({"when": when} if when else {}))
    with pytest.raises(KeyboardInterrupt):
        lit("confirm", run, "W0001", "no")
    restore()
    assert f"{sha(NEW)}.pdf" in files(coll) and (not old or names(run)["W0001.pdf"] == own(1))
    if after == "file":
        assert give(run, 1, SCAN, "scan.pdf") == 0
        assert (value(run), found(run).sha) == ("scan", sha(SCAN))
        assert not old or names(run) == {"W0001.prev.pdf": own(1)}
    else:
        assert lit(*{"again": ("confirm", run, "W0001", "no"), "merge": ("merge", run),
                     "fetch": ("fetch", run)}[after]) == 0
        said = step != "before-line" or after == "again"        # the earlier file was replaced: it isn't given back
        no = "missing: not-found" if after == "fetch" else "missing: wrong-paper"
        assert value(run) == (no if said else "ok (script)" if old else "ok (library)")
        assert names(run) == ({"W0001.pdf": own(1)} if old else {})
    if step != "before-line":
        assert rejected(run) == {f"W0001-{sha(NEW)[:12]}.pdf": NEW}
        assert [c["file_sha256"] for c in lines(run) if c["outcome"] == "wrong-paper"] == [sha(NEW)]
    assert not [p for p in (run / "pdfs").iterdir() if p.name.startswith(".")]


def test_a_no_on_a_file_that_isn_t_here_names_it(run, coll):
    """A check whose file is gone: the line has its SHA-256, so lit never files those bytes for the paper again."""
    line(run, "W0001", own(1), identity="check", value="check")
    assert lit("confirm", run, "W0001", "no") == 0
    assert lines(run)[-1]["file_sha256"] == sha(own(1)) and value(run) == "missing: wrong-paper" and rejected(run) == {}


def test_a_no_while_the_project_is_out_names_the_file_too(run, coll, tmp_path, net, monkeypatch, clock):
    """Its file is in the collection only, where the project can't look: once it is in again, fetch doesn't take from
    there what the person refused, which another project has as this paper."""
    theirs(monkeypatch, tmp_path, 1, own(1), "cited")
    line(run, "W0001", own(1), identity="check", value="check")
    assert lit("collection", "sync", run) == 0
    root = run.parents[3]
    for answer in ("out", "in"):
        clock.on(minutes=1)
        write(root / "lit.toml", f'collection = "{answer}"\n# {answer} now\n')
        with monkeypatch.context() as m:
            m.setenv("GIT_COMMITTER_DATE", lit_store._now().isoformat())
            git(root, "commit", "-qam", answer)
        clock.on(minutes=1)
        assert lit("collection", "sync", run) == (2 if answer == "out" else 0)                    # it says so
        if answer == "out":
            assert found(run).where == "absent" and lit("confirm", run, "W0001", "no") == 0
            assert lines(run)[-1]["file_sha256"] == sha(own(1))
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0
    assert (value(run), found(run).sha) == ("ok (script)", sha(NEW))


def test_a_no_stops_while_the_collection_can_t_be_reached(run, coll, tmp_path, capsys):
    """The copy for pdfs/rejected/ can't be made, so nothing is said of the file."""
    assert give(run, 1, own(1)) == 0
    was = lines(run)
    set_collection(tmp_path / "elsewhere")
    assert lit("confirm", run, "W0001", "no") == 2
    assert "can't be reached" in capsys.readouterr().err and lines(run) == was and value(run) == "ok (library)"


def test_a_stopped_no_is_finished_while_the_collection_can_t_be_reached(run, coll, tmp_path, monkeypatch):
    """The paper has no file any more, which a merge has to know; the collection keeps the refused one."""
    assert give(run, 1, own(1)) == 0
    stopped(monkeypatch, "before-value", "confirm", run, "W0001", "no")
    set_collection(tmp_path / "elsewhere")
    assert lit("merge", run) == 0
    assert value(run) == "missing: wrong-paper"


def test_a_copy_that_isn_t_the_file_is_never_kept_as_the_refused_one(run, coll, monkeypatch, capsys):
    assert give(run, 1, own(1)) == 0
    real = lit_retrieval.shutil.copyfile
    monkeypatch.setattr(lit_retrieval.shutil, "copyfile",
                        lambda src, dst: Path(dst).write_bytes(b"%PDF half") and dst)
    assert lit("confirm", run, "W0001", "no") == 2
    assert "changed while it was copied" in capsys.readouterr().err and rejected(run) == {} and beside(run) == [
        text_of(own(1))]
    monkeypatch.setattr(lit_retrieval.shutil, "copyfile", real)
    assert lit("merge", run) == 0                                       # finished by the next command
    assert list(rejected(run).values()) == [own(1)] and value(run) == "missing: wrong-paper"


def test_a_wrong_document_is_copied_out_too(coll, tmp_path):
    from test_lit_screen_fulltext import ready
    r = ready(project(tmp_path / "work") / "notes" / "lit" / "searches")
    assert lit("collection", "sync", r) == 0
    data = {w: (r / "pdfs" / f"{w}.pdf").read_bytes() for w in ("W0001", "W0002")}
    for p in (r / "pdfs").iterdir():
        p.unlink()
    assert lit("screen", r, "decide", "wrong-document", "W0001", "--stage", "fulltext") == 0
    assert list(rejected(r).values()) == [data["W0001"]] and value(r) == "missing: wrong-paper"


# -- the hook (§3.3) ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["hook", "sync"])
def test_bytes_that_the_collection_lost_are_put_back(run, coll, how):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    line(run, "W0002", own(2))
    here(run, "W0002.prev.pdf", own(2))
    assert lit("collection", "sync", run) == 0 and len(files(coll)) == 2
    was = events(coll)
    for name in files(coll):
        (coll / "files" / name).unlink()
    assert lit(*(("merge", run) if how == "hook" else ("collection", "sync", run))) == 0
    assert files(coll) == {f"{sha(own(1))}.pdf", f"{sha(own(2))}.pdf"} and events(coll) == was


def test_bytes_put_back_for_another_computer_get_this_one_s_event(run, coll, tmp_path, monkeypatch):
    line(run, "W0001", own(1))
    here(run, "W0001.pdf", own(1))
    assert lit("collection", "sync", run) == 0
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    settled = events(coll, "id")
    computer(monkeypatch, tmp_path, "host-b")
    assert lit("merge", run) == 0
    assert len(settled) == 1 and events(coll, "id") == settled          # the paper isn't identified a second time
    assert sorted((e["host"], e["whole"]) for e in events(coll, "file")) == [("host-a", True), ("host-b", True)]
    was = events(coll)
    assert lit("merge", run) == 0 and events(coll) == was


def test_a_refused_file_isn_t_put_back(run, coll):
    assert give(run, 1, own(1)) == 0 and lit("confirm", run, "W0001", "no") == 0
    (coll / "files" / f"{sha(own(1))}.pdf").unlink()
    assert lit("merge", run) == 0 and files(coll) == set()
