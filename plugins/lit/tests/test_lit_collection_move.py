"""The old copies in a run's pdfs/ (collection wiring spec §5.2, §5.3): `lit collection collect` adds what the
collection lacks; with --delete it counts what can go; with --yes it deletes, each file only when every condition holds
right then; and `lit collection restore` copies the files back. No PDF is ever lost: each condition broken on its own
keeps the file, bytes that change stop the command, and a stop at each write leaves every file in the run or in the
collection."""
import ast
import inspect
import io
import json
import os
import shutil
import stat
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import lit_collection
import lit_collection_move as move
import lit_retrieval
import lit_runfiles
import lit_store
import lit_where
from build_fixture import git, write
from collection_kit import (clock, coll, computer, events, lit, project, roots, run_in,  # noqa: F401
                            set_collection, set_time, snapshot)
from lit_store import Store
from test_lit_runfiles import SCAN, Stopped, fill, found, here, line, names, own, plain, run, sha, shas  # noqa: F401

pytestmark = pytest.mark.needs_poppler
NEW, NOTES = own(1, "a later version"), own(1) + b"\n% notes that a person saved into it\n"


def at(coll, data) -> Path:
    return coll / "files" / f"{sha(data)}.pdf"


def kept(run, n, data=None, name=None, **more) -> bytes:
    """Paper n's file as a run had it before its project used the collection: its line, the PDF and its text."""
    data = data or own(n)
    line(run, f"W000{n}", data, **more)
    stem = name or f"W000{n}"
    here(run, f"{stem}.pdf", data)
    here(run, f"{stem}.txt", f"the text of {sha(data)[:12]}".encode())
    return data


def collect(run, *args) -> int:
    return lit("collection", "collect", run, *args)


def go(run) -> int:
    return collect(run, "--delete", "--yes")


def restore(run) -> int:
    return lit("collection", "restore", run)


def texts(run) -> dict:
    return {p.name: p.read_text() for p in (run / "pdfs").glob("*.txt")}


def said(capsys, code, *args) -> list[str]:
    """What the command prints after its sync."""
    capsys.readouterr()
    assert lit("collection", *args) == code
    return [x for x in capsys.readouterr().out.splitlines() if not x.startswith("sync: ")]


@pytest.fixture
def old(run, coll, clock):
    """A run whose three papers' files have been in the collection for two days, and are in pdfs/ too. Paper 1 had an
    earlier file."""
    kept(run, 1, NEW, "W0001.prev")
    for n in (1, 2, 3):
        kept(run, n)
    assert collect(run) == 0
    clock.on(days=2)
    return run


ALL = {"W0001.prev.pdf": NEW, "W0001.pdf": own(1), "W0002.pdf": own(2), "W0003.pdf": own(3)}


# -- collect -----------------------------------------------------------------------------------------------------------

def test_collect_adds_what_is_missing_and_names_the_rest(run, coll, capsys):
    kept(run, 1)
    kept(run, 2, stays="it came from another project")
    here(run, "W0003.pdf", own(3))
    here(run, "W0001.prev.pdf", NEW)
    kept(run, 3, SCAN, "W0003.prev")
    at(coll, SCAN).parent.mkdir(exist_ok=True)
    at(coll, SCAN).write_bytes(SCAN[:200])
    before = snapshot(run)
    assert said(capsys, 0, "collect", run) == [
        f"collect: {run}: 5 PDFs in pdfs/, 1 of them in the collection; not there:",
        "  2 PDFs: no line of the run's log names it: W0001.prev.pdf, W0003.pdf",
        "  1 PDF: it came from a project that isn't in lit's collection: W0002.pdf",
        "  1 PDF: the collection has its name with other bytes (a copy that is arriving, or was changed), or as a "
        "link: W0003.prev.pdf"]
    assert at(coll, own(1)).read_bytes() == own(1) and not at(coll, own(2)).exists()
    assert snapshot(run) == before
    assert [e["sha256"] for e in events(coll, "file") if e["whole"]] == [sha(own(1))]


def test_a_run_whose_files_are_all_there(run, coll, capsys):
    kept(run, 1)
    out = f"collect: {run}: 1 PDF in pdfs/, 1 of them in the collection"
    assert said(capsys, 0, "collect", run) == [out] and said(capsys, 0, "collect", run, run) == [out]
    shutil.rmtree(run / "pdfs")
    assert said(capsys, 0, "collect", run) == [f"collect: {run}: 0 PDFs in pdfs/, 0 of them in the collection"]


def test_the_count_deletes_and_writes_nothing(old, coll, capsys):
    here(old, "notes.pdf", b"%PDF by hand")
    kept(old, 2, own(2, "filed today"))
    before = snapshot(old)
    out = said(capsys, 0, "collect", old, "--delete")
    size = len(NEW) + len(own(1)) + len(own(3))
    assert out[1:] == [
        "  1 PDF: no line of the run's log names it: notes.pdf",
        f"collect: {old}: 3 PDFs ({size} bytes) can be deleted; 2 stay:",
        "  1 PDF: the collection has had it for less than 24 hours, or doesn't say since when: W0002.pdf",
        "  1 PDF: lit gives no file a name like this one: notes.pdf"]
    assert snapshot(old) == before


def test_yes_deletes_and_the_papers_are_read_from_the_collection(old, coll, capsys):
    here(old, "W0003-p1.png", b"an image")
    (old / "pdfs" / "rejected").mkdir()
    here(old, "rejected/W0002-aaaaaaaaaaaa.pdf", b"%PDF refused")
    before = snapshot(coll / "files")
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert out[1:] == [f"collect: {old}: deleted 4 PDFs ({sum(map(len, ALL.values()))} bytes)",
                       "  pdfs/rejected/ isn't touched (1 PDF)"]
    assert names(old) == {} and (old / "pdfs" / "rejected" / "W0002-aaaaaaaaaaaa.pdf").is_file()
    assert texts(old) == {f"{n[:5]}-{sha(d)[:12]}.txt": f"the text of {sha(d)[:12]}" for n, d in ALL.items()}
    assert (old / "pdfs" / f"W0003-{sha(own(3))[:12]}-p1.png").read_bytes() == b"an image"
    assert snapshot(coll / "files") == before
    for n in (1, 2, 3):
        f = found(old, f"W000{n}")
        assert (f.where, f.sha, f.path.read_bytes()) == ("collection", sha(own(n)), own(n))
        assert lit_runfiles.beside(Store(old), f"W000{n}").text.read_text() == f"the text of {f.sha[:12]}"
    assert said(capsys, 0, "collect", old, "--delete", "--yes")[1] == f"collect: {old}: deleted 0 PDFs (0 bytes)"
    assert json.loads((old / "commands.jsonl").read_text().splitlines()[-2])["command"] == "collect"


# -- each condition, broken on its own ---------------------------------------------------------------------------------

def _line_elsewhere(old, coll, clock, monkeypatch):
    """Paper 2 has another file now, by its line."""
    line(old, "W0002", own(2, "its file now"))


def _no_line(old, coll, clock, monkeypatch):
    calls = (old / "calls.jsonl").read_text().splitlines(keepends=True)
    (old / "calls.jsonl").write_text("".join(x for x in calls if sha(own(2)) not in x))


def _changed(old, coll, clock, monkeypatch):
    """A person saved notes into it, and those bytes are in the collection too, by another project."""
    data = own(2) + b"\n% notes\n"
    here(old, "W0002.pdf", data)
    at(coll, data).write_bytes(data)
    set_time(at(coll, data), lit_store._now() - timedelta(days=2))
    clock.on(days=-2)
    lit_collection.open_collection().append("file", sha256=sha(data), bytes=9, ext="pdf", pages=3, whole=True,
                                            **{"from": {"path": "notes/x.pdf", "sources": False}})
    clock.on(days=2)


def _no_value(old, coll, clock, monkeypatch):
    """The paper's retrieval says that it has no file, though a person said yes to it."""
    store = Store(old)
    store.log_call(service="download", purpose="fetch", outcome="ok", paper="W0002", by="person", request="r1",
                   file_sha256=sha(own(2)))
    store.set_retrieval("W0002", "missing: blocked")


def _stays(old, coll, clock, monkeypatch):
    line(old, "W0002", own(2), stays="it came from another project")


def _tracked(old, coll, clock, monkeypatch):
    git(old, "add", "-f", "pdfs/W0002.pdf")


def _git_fails(old, coll, clock, monkeypatch):
    """Only the question about paper 2's file has no answer: the project is still told by git."""
    real = move.lit_project._git
    monkeypatch.setattr(move.lit_project, "_git", lambda folder, *a: None if a[-1].endswith("W0002.pdf")
                        else real(folder, *a))


def _gone(old, coll, clock, monkeypatch):
    """The collection's file goes between the sync and the look."""
    real = move.no_use
    monkeypatch.setattr(move, "CONDITIONS", tuple(
        (lambda c: at(coll, own(2)).unlink(missing_ok=True) or real(c)) if x is real else x for x in move.CONDITIONS))


def _other_bytes(old, coll, clock, monkeypatch):
    real = move.no_use

    def spoil(c):
        at(coll, own(2)).chmod(0o644)
        at(coll, own(2)).write_bytes(own(2)[:-1] + b"X")
        set_time(at(coll, own(2)), lit_store._now() - timedelta(days=2))
        return real(c)
    monkeypatch.setattr(move, "CONDITIONS", tuple(spoil if x is real else x for x in move.CONDITIONS))


def _stored_link(old, coll, clock, monkeypatch):
    """The collection's name is a link to a copy elsewhere."""
    copy = coll.parent / "elsewhere.pdf"
    copy.write_bytes(own(2))
    at(coll, own(2)).unlink()
    at(coll, own(2)).symlink_to(copy)
    old_time = lit_store._now() - timedelta(days=2)
    os.utime(at(coll, own(2)), (old_time.timestamp(),) * 2, follow_symlinks=False)


def _one_file(old, coll, clock, monkeypatch):
    """The run's name and the collection's are two names of one file."""
    (old / "pdfs" / "W0002.pdf").unlink()
    os.link(at(coll, own(2)), old / "pdfs" / "W0002.pdf")


def _events(coll, change) -> None:
    """The events about paper 2's file, changed in the index."""
    for path in (coll / "index").glob("*.jsonl"):
        out = []
        for x in path.read_text().splitlines():
            e = json.loads(x)
            if e["kind"] == "file" and e["sha256"] == sha(own(2)):
                e = change(e)
            out += [json.dumps(e) + "\n"] if e else []
        path.write_text("".join(out))


def _new_event(old, coll, clock, monkeypatch):
    when = lit_store.iso_ms(lit_store._now() - timedelta(hours=23))
    _events(coll, lambda e: {**e, "time": when})


def _future_event(old, coll, clock, monkeypatch):
    when = lit_store.iso_ms(lit_store._now() + timedelta(days=3))
    _events(coll, lambda e: {**e, "time": when})


def _new_file(old, coll, clock, monkeypatch):
    """An old event names a file that was stored a moment ago: the collection had lost it."""
    set_time(at(coll, own(2)), lit_store._now() - timedelta(hours=23))


def _future_file(old, coll, clock, monkeypatch):
    set_time(at(coll, own(2)), lit_store._now() + timedelta(days=3))


def _no_time(old, coll, clock, monkeypatch):
    os.utime(at(coll, own(2)), (0, 0))


def _another_paper(old, coll, clock, monkeypatch):
    """Two branches gave two papers one ID: the last line names the other one's PDF."""
    line(old, "W0002", own(3))
    here(old, "W0002.pdf", own(3))


BROKEN = {
    "line-elsewhere": (_line_elsewhere, move.no_record, "it isn't the paper's current file"),
    "no-line": (_no_line, move.no_record, "no line of the run's log names it"),
    "changed": (_changed, move.no_record, "its bytes aren't the ones that the run's log names"),
    "no-value": (_no_value, move.no_record, "the paper's retrieval doesn't say that it has a file"),
    "stays": (_stays, move.it_stays, "it came from a project that isn't in lit's collection"),
    "tracked": (_tracked, move.in_git, "git tracks it"),
    "git-fails": (_git_fails, move.in_git, "git can't say whether it tracks it"),
    "gone": (_gone, move.not_collected, "it is gone from the collection, or not synced back yet"),
    "other-bytes": (_other_bytes, move.not_collected, "the collection has its name with other bytes"),
    "stored-link": (_stored_link, move.not_collected, "or as a link"),
    "one-file": (_one_file, move.one_file, "are one file on the disk"),
    "new-event": (_new_event, move.new_there, "the collection has had it for less than 24 hours"),
    "future-event": (_future_event, move.new_there, "the collection has had it for less than 24 hours"),
    "new-file": (_new_file, move.just_stored, "the collection's copy was stored less than 24 hours ago"),
    "future-file": (_future_file, move.just_stored, "the collection's copy was stored less than 24 hours ago"),
    "no-time": (_no_time, move.just_stored, "or its time can't be read"),
    "another-paper": (_another_paper, move.not_used, "from the collection it wouldn't be used")}


@pytest.mark.parametrize("how", BROKEN)
def test_each_condition_broken_on_its_own_keeps_the_file(old, coll, clock, monkeypatch, capsys, how):
    """The file stays, with its reason, and the other papers' files go. Without that condition the file is deleted: no
    other one covers for it, so the reason is tested here. (But where it is gone from the collection, the next condition
    can't look at it, and the file stays.)"""
    breaks, condition, why = BROKEN[how]
    with monkeypatch.context() as m:
        breaks(old, coll, clock, m)
        data = (old / "pdfs" / "W0002.pdf").read_bytes()
        out = said(capsys, 0, "collect", old, "--delete", "--yes")
        assert names(old) == {"W0002.pdf": data}
        [reason] = [x for x in out[out.index(next(x for x in out if "deleted 3 PDFs" in x)):] if "W0002.pdf" in x]
        assert reason.startswith("  1 PDF: ") and why in reason
        m.setattr(move, "CONDITIONS", tuple(x for x in move.CONDITIONS if x is not condition))
        assert go(old) == 0 and names(old) == ({"W0002.pdf": data} if how == "gone" else {})


def test_every_condition_has_a_test():
    tested = {c for _, c, _ in BROKEN.values()}
    assert set(move.CONDITIONS) - tested == {move.no_use, move.a_link, move.odd_name}           # the tests below


@pytest.mark.parametrize("how", ["event", "file"])
def test_a_day_is_24_hours_by_the_event_and_by_the_file(run, coll, clock, how):
    """Both count: each is 24 hours old or just short of it, while the other is older."""
    kept(run, 2)
    assert collect(run) == 0
    clock.on(days=3)
    for hours, left in ((23.99, True), (24.01, False)):
        when = lit_store._now() - timedelta(hours=hours)
        if how == "file":
            set_time(at(coll, own(2)), when)
        else:
            _events(coll, lambda e: {**e, "time": lit_store.iso_ms(when)})
        assert go(run) == 0 and bool(names(run)) == left


@pytest.mark.parametrize("times,ok", [((), False), (("",), False), (("yesterday",), False), (("9999-99-99",), False),
                                      (("2020-01-01T00:00:00Z",), True), (("2020-01-01T00:00:00Z", "x"), True)])
def test_a_file_without_an_event_or_with_a_time_that_can_t_be_read_is_too_recent(times, ok):
    index = SimpleNamespace(files={"a" * 64: [{"time": t} for t in times]} if times else {})
    assert (move.new_there(SimpleNamespace(sha="a" * 64, use=SimpleNamespace(index=index))) == "") == ok


def test_an_unreadable_file_stays_and_the_others_go(old, coll, monkeypatch, capsys):
    real = lit_retrieval.sha256

    def no(path):
        if Path(path) == at(coll, own(2)) and asking():
            raise PermissionError(13, "Permission denied")
        return real(path)
    monkeypatch.setattr(lit_retrieval, "sha256", no)
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert "  1 PDF: lit can't check it (Permission denied): W0002.pdf" in out and list(names(old)) == ["W0002.pdf"]


def asking() -> bool:
    """Whether a condition is what reads the file now, and not the sync before it."""
    return any(f.function == "why_it_stays" for f in inspect.stack())


def test_a_file_that_can_t_be_deleted_stays(old, monkeypatch, capsys):
    real = os.unlink

    def no(path, *a, **k):
        if str(path).endswith("W0002.pdf"):
            raise PermissionError(13, "Permission denied")
        return real(path, *a, **k)
    monkeypatch.setattr(os, "unlink", no)
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert "  1 PDF: it can't be deleted (Permission denied): W0002.pdf" in out and list(names(old)) == ["W0002.pdf"]


def test_git_is_asked_only_where_there_is_a_repository(run, coll, clock, tmp_path, monkeypatch):
    """A run outside git has no file that git tracks. That isn't told apart by git's failure, which keeps the file."""
    case = lambda pdf: move.Case(Store(pdf.parent.parent), pdf)                    # noqa: E731
    here(run, "W0001.pdf", own(1))
    outside = tmp_path / "plain" / "pdfs"
    outside.mkdir(parents=True)
    (outside / "W0001.pdf").write_bytes(own(1))
    assert move.in_git(case(run / "pdfs" / "W0001.pdf")) == move.in_git(case(outside / "W0001.pdf")) == ""
    monkeypatch.setenv("PATH", str(tmp_path / "no-git-here"))
    assert move.in_git(case(run / "pdfs" / "W0001.pdf")) == "git can't say whether it tracks it"
    assert move.in_git(case(outside / "W0001.pdf")) == ""
    (tmp_path / "plain" / ".git").symlink_to(tmp_path / "nowhere")
    assert move.in_git(case(outside / "W0001.pdf")) == "git can't say whether it tracks it"


def test_a_name_with_signs_is_asked_about_as_it_is(run):
    """`W0001.prev-2.pdf` and the like are names, not patterns; a tracked file beside it isn't it."""
    for name in ("W0001.pdf", "W0001.prev.pdf"):
        here(run, name, own(1))
    git(run, "add", "-f", "pdfs/W0001.prev.pdf")
    assert move.in_git(move.Case(Store(run), run / "pdfs" / "W0001.pdf")) == ""
    assert move.in_git(move.Case(Store(run), run / "pdfs" / "W0001.prev.pdf")) == "git tracks it"


# -- which file of the paper it is -------------------------------------------------------------------------------------

def test_a_copy_set_aside_needs_a_line_of_its_own(old, coll, clock, capsys):
    here(old, "W0001.prev-2.pdf", own(1, "from before the log"))
    here(old, "W0002.prev.pdf", own(3))                                         # paper 3's file, not paper 2's
    here(old, "W0003.prev (conflicted copy).pdf", own(3))
    here(old, "W0044.pdf", own(3))
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert sorted(names(old)) == ["W0001.prev-2.pdf", "W0002.prev.pdf", "W0003.prev (conflicted copy).pdf", "W0044.pdf"]
    assert "  2 PDFs: no line of the run's log names it: W0001.prev-2.pdf, W0002.prev.pdf" in out
    assert "  1 PDF: lit gives no file a name like this one: W0003.prev (conflicted copy).pdf" in out
    assert "  1 PDF: works.csv has no paper with this ID: W0044.pdf" in out


def test_a_copy_set_aside_that_is_the_paper_s_file_gets_the_second_look_too(old, capsys):
    """pdfs/<W>.pdf isn't there, and the paper's file is read from its .prev copy, without a second look. From the
    collection it wouldn't be, and `restore` wouldn't copy it."""
    line(old, "W0002", own(3))
    here(old, "W0002.prev.pdf", own(3))
    (old / "pdfs" / "W0002.pdf").unlink()
    assert found(old, "W0002").where == "prev"
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert names(old) == {"W0002.prev.pdf": own(3)} and "from the collection it wouldn't be used" in out[-1]
    assert found(old, "W0002").sha == sha(own(3))


def test_a_refused_copy_stays(old, capsys):
    """Two copies of a file that a person refused: one went to rejected/, and the other stays. `restore` brings back no
    refused file, though the collection has it."""
    here(old, "W0002.prev.pdf", own(2))
    assert lit("confirm", old, "W0002", "no") == 0 and lit("confirm", old, "W0003", "no") == 0
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert "  1 PDF: a person said that it isn't the paper: W0002.prev.pdf" in out
    assert names(old) == {"W0002.prev.pdf": own(2)} and restore(old) == 0
    assert names(old) == {k: v for k, v in ALL.items() if k[:5] == "W0001"} | {"W0002.prev.pdf": own(2)}
    assert shas(old / "pdfs" / "rejected") == {sha(own(2)), sha(own(3))}


def test_a_merged_paper_s_files_go_and_come_back(old, capsys):
    assert lit("link", old, "W0001", "W0002") == 0
    was = names(old)
    assert sorted(was) == ["W0001.pdf", "W0001.prev-W0002.pdf", "W0001.prev.pdf", "W0003.pdf"]
    assert go(old) == 0 and names(old) == {}
    assert restore(old) == 0
    now = names(old)
    assert now["W0001.pdf"] == own(1) and sorted(now.values()) == sorted(was.values())


def test_a_merge_that_stopped_is_finished_first(old, monkeypatch, capsys):
    with monkeypatch.context() as m:
        m.setattr(Store, "rehome", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            lit("link", old, "W0001", "W0002")
    before = snapshot(old / "pdfs")
    said(capsys, 0, "collect", old, "--delete")
    assert snapshot(old / "pdfs") == before
    assert go(old) == 0 and names(old) == {} and restore(old) == 0
    assert set(names(old).values()) == set(ALL.values())


# -- the run and the project -------------------------------------------------------------------------------------------

def test_a_project_that_doesn_t_use_the_collection(old, coll, capsys):
    write(old.parents[3] / "lit.toml", 'collection = "out"\n')
    before = snapshot(old / "pdfs")
    for args in ((), ("--delete",), ("--delete", "--yes")):
        assert said(capsys, 2, "collect", old, *args) == [
            f"collect: {old}: left as it is: proj-a is declared out of lit's collection"]
        assert snapshot(old / "pdfs") == before


def test_a_project_that_goes_out_while_the_command_runs(old, monkeypatch, capsys):
    """The declaration is read again for each file."""
    real = move._let_go

    def then_out(c):
        why = real(c)
        write(old.parents[3] / "lit.toml", 'collection = "out"\n')
        return why
    monkeypatch.setattr(move, "_let_go", then_out)
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert f"collect: {old}: deleted 1 PDF ({len(own(1))} bytes); 3 stay:" in out and len(names(old)) == 3
    assert "the run doesn't use lit's collection now: proj-a is declared out" in out[-1]


def test_a_folder_that_can_t_be_reached_stops_first(old, tmp_path, capsys):
    set_collection(tmp_path / "elsewhere")
    before = snapshot(old)
    for args in ((), ("--delete",), ("--delete", "--yes")):
        assert collect(old, *args) == 2 and "can't be reached" in capsys.readouterr().err
    assert restore(old) == 2 and snapshot(old) == before and not (tmp_path / "elsewhere").exists()
    set_collection("")
    assert go(old) == 2 and restore(old) == 2 and snapshot(old) == before


def test_what_isn_t_a_run_and_yes_alone(old, tmp_path, capsys):
    before = snapshot(old)
    assert lit("collection", "collect", old, tmp_path, "--delete", "--yes") == 2
    assert "not a lit run folder" in capsys.readouterr().err
    assert collect(old, "--yes") == 2 and "--yes goes with --delete" in capsys.readouterr().err
    assert lit("collection", "restore") == 2 and lit("collection", "restore", old, "--stdin") == 2
    assert lit("collection", "restore", tmp_path) == 2
    assert snapshot(old) == before


def second(old, clock, name="second") -> Path:
    """Another run of the same project, with a file that can go."""
    other = old.parent / name
    shutil.copytree(old, other)
    (other / "pdfs" / "W0001.prev.pdf").unlink()
    assert collect(other) == 0
    return other


def test_a_run_with_a_link_among_its_files_is_left_and_the_others_go_on(old, clock, tmp_path, capsys):
    other = second(old, clock)
    (tmp_path / "more.txt").write_text("notes\n")
    (old / "more.txt").symlink_to(tmp_path / "more.txt")
    for args in (("--delete",), ("--delete", "--yes")):
        out = said(capsys, 2, "collect", old, other, *args)
        assert out[0].startswith(f"collect: {old}: left as it is: {old}/more.txt is a link")
        assert len(names(old)) == 4
    assert names(other) == {}
    (tmp_path / "way").symlink_to(old.parent)
    assert lit("collection", "collect", tmp_path / "way" / "run", "--delete", "--yes") == 2 and len(names(old)) == 4


def test_a_link_that_appears_meanwhile_keeps_every_file(old, monkeypatch, tmp_path, capsys):
    real = move._let_go

    def then_link(c):
        why = real(c)
        (old / "more.txt").symlink_to(tmp_path)
        return why
    monkeypatch.setattr(move, "_let_go", then_link)
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert len(names(old)) == 3 and "  3 PDFs: there is a link among the run's files" in out[-1]


def test_a_pdf_that_is_a_link_or_a_folder(old, tmp_path):
    """Asked on its own, too: whatever let it come this far."""
    pdf = old / "pdfs" / "W0002.pdf"
    pdf.unlink()
    pdf.symlink_to(tmp_path / "x.pdf")
    assert "link" in move.a_link(move.Case(Store(old), pdf))
    pdf.unlink()
    pdf.mkdir()
    assert move.a_link(move.Case(Store(old), pdf)) == "it isn't a file" and pdf not in move.pdfs_of(old)


def test_a_run_that_another_command_uses_is_skipped(old, clock, capsys):
    other = second(old, clock)
    with Store.open(old, "fetch"):
        for args, word in ((("--delete",), "can be deleted now"), (("--delete", "--yes"), "was deleted")):
            out = said(capsys, 0, "collect", old, other, *args)
            assert any(x.startswith(f"collect: {old}: no PDF {word}: ") and "run this again once it is done" in x
                       for x in out)
        assert len(names(old)) == 4 and names(other) == {}
        assert said(capsys, 77, "restore", old, other)[0].startswith(f"restore: {old} is busy (fetch")
        assert len(names(other)) == 4
    assert not lit_store.busy(old) and go(old) == 0 and names(old) == {}


def test_a_run_with_an_open_full_text_batch_is_skipped(old, capsys):
    with Store.open(old, "screen") as store:
        more = {"lens": "reader", "criteria": "c1", "papers": ["W0001"], "file": "x"}
        bid = store.add_batch(stage="fulltext", purpose="read", **more)
        store.add_batch(stage="abstract", purpose="screen", **more)
    before = snapshot(old / "pdfs")
    for args in (("--delete",), ("--delete", "--yes")):
        out = said(capsys, 0, "collect", old, *args)
        assert f"{bid} is open at full text, and the agents have the PDFs' paths" in out[-1]
        assert snapshot(old / "pdfs") == before
    with Store.open(old, "screen") as store:
        store.close_batch(bid, "done")
    assert go(old) == 0 and names(old) == {}                                    # the other batch is on abstracts


@pytest.mark.parametrize("how", ["name", "marker", "cache"])
def test_the_count_says_that_the_run_is_in_a_dropbox_folder(coll, clock, tmp_path, capsys, how):
    box = tmp_path / ("Dropbox (Towns)" if how == "name" else "synced")
    old = fill(run_in(project(box / "work"), n=0))
    kept(old, 1)
    assert collect(old) == 0
    said_ = "what is deleted here goes on every computer, and for everyone who shares the folder"
    if how == "marker":
        (box / ".dropbox").write_text("")
    if how == "cache":
        (box / ".dropbox.cache").mkdir()
    assert not any(said_ in x for x in said(capsys, 0, "collect", old, "--delete"))             # none can go yet
    clock.on(days=2)
    assert f"  The run is in a Dropbox folder ({box}): {said_}" in said(capsys, 0, "collect", old, "--delete")
    assert move.in_dropbox(old) == box


def test_a_home_folder_with_dropbox_s_settings_isn_t_a_dropbox_folder(old, tmp_path, capsys):
    (tmp_path / ".dropbox").mkdir()
    assert move.in_dropbox(old) is None
    assert not any("Dropbox" in x for x in said(capsys, 0, "collect", old, "--delete") if "The run is in" in x)


# -- bytes that change -------------------------------------------------------------------------------------------------

def test_bytes_changed_after_the_count_keep_the_file(old, capsys):
    assert f"4 PDFs ({sum(map(len, ALL.values()))} bytes) can be deleted" in \
        " ".join(said(capsys, 0, "collect", old, "--delete"))
    here(old, "W0001.pdf", NOTES)
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert names(old) == {"W0001.pdf": NOTES} and "a PDF that was changed since, such as one with notes" in out[-1]


@pytest.mark.parametrize("which", ["run", "collection"])
@pytest.mark.parametrize("change", ["written", "replaced", "swapped"])
@pytest.mark.parametrize("when", ["check", "texts"])
def test_bytes_changed_between_the_check_and_the_deletion_stop_the_command(old, coll, monkeypatch, capsys, which,
                                                                          change, when):
    """The last look at paper 2's file found it the same; then a person saves notes into it, or another file of the same
    size and time takes its name."""
    path = old / "pdfs" / "W0002.pdf" if which == "run" else at(coll, own(2))
    later = own(2)[:-2] + b"!\n"                                                 # as long as before

    def save():
        if change == "written":
            path.chmod(0o644)
            path.write_bytes(later)
        else:
            when_ = path.stat()
            path.with_suffix(".new").write_bytes(later)
            if change == "swapped":
                os.utime(path.with_suffix(".new"), ns=(when_.st_atime_ns, when_.st_mtime_ns))
            os.replace(path.with_suffix(".new"), path)
    owner, name = (move, "_let_go") if when == "check" else (move, "_delete")
    real = getattr(move, name)

    def then(c):
        if c.wid == "W0002":
            save()
        return real(c)
    with monkeypatch.context() as m:
        m.setattr(owner, name, then)
        capsys.readouterr()
        assert go(old) == 1
    out, err = capsys.readouterr()
    assert f"{path} changed while lit read it" in err and "the command stops here" in err
    assert f"collect: {old}: deleted 2 PDFs" in out and sorted(names(old)) == ["W0002.pdf", "W0003.pdf"]
    assert names(old)["W0002.pdf"] == (later if which == "run" else own(2))
    assert go(old) == 0
    assert list(names(old)) == ["W0002.pdf"]                    # with notes; or its copy in the collection was spoiled


@pytest.mark.parametrize("which", ["run", "collection"])
def test_bytes_that_change_while_they_are_read_stop_the_command(old, coll, monkeypatch, capsys, which):
    path = old / "pdfs" / "W0002.pdf" if which == "run" else at(coll, own(2))
    real = lit_retrieval.sha256

    def reads(p):
        out = real(p)
        if Path(p) == path and asking():
            path.chmod(0o644)
            path.write_bytes(own(2) + b"more")
        return out
    monkeypatch.setattr(lit_retrieval, "sha256", reads)
    for args in (("--delete",), ("--delete", "--yes")):
        capsys.readouterr()
        assert collect(old, *args) == 1
        assert f"{path} changed while lit read it" in capsys.readouterr().err and "W0002.pdf" in names(old)
        path.chmod(0o644)
        path.write_bytes(own(2))


def test_the_bytes_are_read_and_not_remembered(old, coll, monkeypatch, capsys):
    """The command read the file before, in its sync: a change that leaves its size and time is still found."""
    real, path = move.why_it_stays, at(coll, own(2))

    def spoiled(c):
        if c.wid == "W0002":
            when = path.stat()
            path.chmod(0o644)
            path.write_bytes(own(2)[:-2] + b"!\n")
            os.utime(path, ns=(when.st_atime_ns, when.st_mtime_ns))
        return real(c)
    monkeypatch.setattr(move, "why_it_stays", spoiled)
    assert go(old) == 0 and list(names(old)) == ["W0002.pdf"]


def test_a_long_list_is_cut_and_a_large_size_is_in_megabytes():
    tally = move.Tally()
    for n in range(1, 24):
        tally.add(Path(f"W{n:04}.pdf"), 5, "a reason")
    tally.add(Path("W0099.pdf"), 1_250_000, "")
    [line_] = tally.reasons()
    assert line_.startswith("  23 PDFs: a reason: W0001.pdf, ") and line_.endswith(", W0020.pdf and 3 more")
    assert tally.said(True) == "deleted 1 PDF (1.2 MB); 23 stay:"


# -- one place deletes -------------------------------------------------------------------------------------------------

def test_one_function_deletes_and_it_has_one_caller():
    tree = ast.parse(Path(move.__file__).read_text(encoding="utf-8"))
    calls = [(f.name, n) for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) for n in ast.walk(f)
             if isinstance(n, ast.Call)]
    assert [f for f, n in calls if isinstance(n.func, ast.Name) and n.func.id == "_delete"] == ["_let_go"]
    unlinks = [f for f, n in calls if isinstance(n.func, ast.Attribute) and n.func.attr in ("unlink", "remove")]
    assert sorted(unlinks) == ["_current", "_delete", "_let_go", "copy"]        # the others: texts, temporary copies


# -- a stop at each write ----------------------------------------------------------------------------------------------

def everywhere(run, coll) -> set:
    return shas(run / "pdfs") | shas(coll / "files")


def whole(run, coll) -> None:
    """Every file is in the run or in the collection, each paper has its own, and no text is beside another's PDF."""
    assert {sha(x) for x in ALL.values()} <= everywhere(run, coll)
    for n in (1, 2, 3):
        f = found(run, f"W000{n}")
        assert f.sha == sha(own(n)) == sha(f.path.read_bytes())
    for name, text in texts(run).items():
        pdf = run / "pdfs" / f"{name.removesuffix('.txt')}.pdf"
        of = sha(pdf.read_bytes())[:12] if pdf.is_file() else name.removesuffix(".txt")[-12:]
        assert text == f"the text of {of}" or "Invented" in text or "invented" in text, name
        assert pdf.is_file() or name.removesuffix(".txt")[-13] == "-", name


AFTER = {"again": lambda run: go(run), "restore": lambda run: restore(run), "merge": lambda run: lit("merge", run),
         "file": lambda run: file_new(run), "no": lambda run: lit("confirm", run, "W0002", "no"),
         "link": lambda run: lit("link", run, "W0002", "W0003"), "fetch": lambda run: lit("fetch", run)}


def file_new(run) -> int:
    (run / "inbox" / "x.pdf").write_bytes(own(2, "filed after the stop"))
    return lit("inbox", run, "--apply", "--as", "x.pdf=W0002")


def writes(run, coll, monkeypatch, *args) -> int:
    """How many writes a command makes that Stopped counts, in a copy of the run and the collection put back after."""
    keep = [(folder, folder.with_name(f"{folder.name}.keep")) for folder in (run, coll)]
    for folder, to in keep:
        shutil.copytree(folder, to)
    state = lit_store.Path(os.environ["LIT_STATE_DIR"])
    shutil.copytree(state, state.with_name("state.keep"))
    stop = Stopped(monkeypatch, 0, False)
    with stop:
        assert lit(*args) == 0
    for folder, to in (*keep, (state, state.with_name("state.keep"))):
        shutil.rmtree(folder)
        shutil.move(to, folder)
    return stop.count


@pytest.mark.parametrize("dead", [False, True])
@pytest.mark.parametrize("what", ["collect", "restore"])
def test_a_stop_at_each_write_then_other_commands(old, coll, monkeypatch, net, tmp_path, what, dead):
    """Each write in turn is the last one: after it no file is lost, each paper's is found, and the next command, of
    each kind, works as if the stop hadn't been."""
    here(old, "W0003-p1.png", b"an image")
    if what == "restore":
        assert go(old) == 0
    command = ("collection", what, old, *(("--delete", "--yes") if what == "collect" else ()))
    n = writes(old, coll, monkeypatch, *command)
    assert n >= 8
    saved = tmp_path / "saved"
    shutil.copytree(old, saved / "run")
    shutil.copytree(coll, saved / "coll")
    afters = sorted(AFTER)
    for k in range(1, n + 1):
        for folder, to in ((saved / "run", old), (saved / "coll", coll)):
            shutil.rmtree(to)
            shutil.copytree(folder, to)
        stop = Stopped(monkeypatch, k, dead)
        with stop:
            lit(*command)
        assert stop.hit, k
        whole(old, coll)
        after = afters[k % len(afters)]
        assert AFTER[after](old) == 0, (k, after)
        assert {sha(x) for x in ALL.values()} <= everywhere(old, coll), (k, after)
        assert not [p for p in (old / "pdfs").iterdir() if p.name.startswith(".")], (k, after)
        if after == "again":
            assert names(old) == {}, k
        if after == "restore":
            assert names(old) == ALL, k
        if after in ("again", "restore", "merge", "fetch"):
            whole(old, coll)
        if after == "file":
            assert found(old, "W0002").sha == sha(own(2, "filed after the stop")), k
        if after == "no":
            assert (old / "pdfs" / "rejected" / f"W0002-{sha(own(2))[:12]}.pdf").read_bytes() == own(2), k


# -- two computers -----------------------------------------------------------------------------------------------------

def test_a_file_that_isn_t_synced_here_stays(old, coll, clock, tmp_path, monkeypatch, capsys):
    """The run and its collection on a second computer: one file is still arriving, one is part-written. Its own sync
    stores the first; the second one waits."""
    computer(monkeypatch, tmp_path, "host-b")
    at(coll, own(1)).unlink()
    at(coll, own(2)).chmod(0o644)
    at(coll, own(2)).write_bytes(own(2)[:300])
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert sorted(names(old)) == ["W0001.pdf", "W0002.pdf"]
    assert any("stored less than 24 hours ago" in x and "W0001.pdf" in x for x in out)
    assert any("with other bytes" in x and "W0002.pdf" in x for x in out)
    at(coll, own(2)).chmod(0o644)
    at(coll, own(2)).write_bytes(own(2))                                        # it came, with the time that it had
    set_time(at(coll, own(2)), lit_store._now() - timedelta(days=2))
    clock.on(days=1)
    assert go(old) == 0 and names(old) == {}


def test_a_file_whose_event_isn_t_synced_here_stays(old, coll, clock, tmp_path, monkeypatch, capsys):
    """The bytes came before the other computer's index did: this one can't tell since when they are there."""
    for path in (coll / "index").iterdir():
        path.unlink()
    computer(monkeypatch, tmp_path, "host-b")
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert names(old) == ALL and "  4 PDFs: the collection has had it for less than 24 hours" in out[-1]


def test_restore_on_a_second_computer(old, coll, tmp_path, monkeypatch, capsys):
    assert go(old) == 0
    computer(monkeypatch, tmp_path, "host-b")
    data = at(coll, own(2)).read_bytes()
    at(coll, own(2)).unlink()
    out = said(capsys, 0, "restore", old)
    assert out[0].startswith(f"restore: {old}: 3 PDFs copied back")
    assert out[1].startswith("  W0002: not copied: in the collection, not synced here yet (first stored 20")
    at(coll, own(2)).write_bytes(data)
    assert restore(old) == 0 and names(old) == ALL


def test_an_old_copy_on_a_second_computer_stays(old, coll, clock, tmp_path, monkeypatch, capsys):
    """Another computer replaced paper 2's file. This one still has the earlier file, and so has the collection."""
    computer(monkeypatch, tmp_path, "host-b")
    other = second(old, clock)
    (other / "pdfs" / "W0002.pdf").unlink()
    assert file_new(other) == 0
    for name in ("calls.jsonl", "works.csv"):
        shutil.copy(other / name, old / name)                                   # what git brings
    clock.on(days=2)
    out = said(capsys, 0, "collect", old, "--delete", "--yes")
    assert names(old) == {"W0002.pdf": own(2)} and any("it isn't the paper's current file" in x for x in out)
    assert restore(old) == 0                                                    # it is set aside for the current one
    new = own(2, "filed after the stop")
    assert names(old) == {**ALL, "W0002.pdf": new, "W0002.prev.pdf": own(2)}
    assert found(old, "W0002").sha == sha(new)


# -- restore -----------------------------------------------------------------------------------------------------------

def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_restore_brings_back_what_was_deleted(old, coll, capsys):
    scan = SCAN + b"\n% of paper 3\n"
    line(old, "W0003", scan, identity="scan", value="scan", by="person")
    here(old, "W0003.pdf", scan)
    (old / "pdfs" / "W0003.txt").unlink()
    here(old, "W0003.prev.pdf", own(3))
    here(old, "W0003-p1.png", b"an image")
    assert collect(old) == 0
    set_time(at(coll, scan), lit_store._now() - timedelta(days=2))
    _events_of(coll, scan)
    was, had = names(old), texts(old)
    assert go(old) == 0 and names(old) == {}
    before, calls = snapshot(coll / "files"), (old / "calls.jsonl").read_bytes()
    out = said(capsys, 0, "restore", old)
    assert out == [f"restore: {old}: 5 PDFs copied back ({size(was)})"]
    assert names(old) == was and texts(old) == had
    assert (old / "pdfs" / "W0003-p1.png").read_bytes() == b"an image" and len(list((old / "pdfs").iterdir())) == 9
    assert snapshot(coll / "files") == before and (old / "calls.jsonl").read_bytes() == calls
    assert all(mode(p) & 0o200 for p in (old / "pdfs").glob("*.pdf"))
    assert said(capsys, 0, "restore", old) == [f"restore: {old}: 0 PDFs copied back (0 bytes), 5 there already"]


def size(files: dict) -> str:
    return move.size_said(sum(map(len, files.values())))


def _events_of(coll, data) -> None:
    for path in (coll / "index").glob("*.jsonl"):
        rows = [json.loads(x) for x in path.read_text().splitlines()]
        when = lit_store.iso_ms(lit_store._now() - timedelta(days=2))
        path.write_text("".join(json.dumps({**e, "time": when} if e.get("sha256") == sha(data) else e) + "\n"
                                for e in rows))


@pytest.mark.parametrize("state", ["in", "out", "undeclared", "blocked", "link"])
def test_restore_works_whatever_the_project_says(old, coll, tmp_path, capsys, state):
    p, run = old.parents[3], old
    assert go(old) == 0
    if state in ("out",):
        write(p / "lit.toml", 'collection = "out"\n')
    if state == "undeclared":
        (p / "lit.toml").unlink()
    if state == "blocked":
        from collection_kit import roots
        lit_collection.open_collection().append("project-out", project={"name": p.name, "roots": list(roots(p))},
                                                commit=None)
    if state == "link":
        (tmp_path / "way").symlink_to(p)
        run = tmp_path / "way" / old.relative_to(p)
    assert lit_where.use(run).state == state
    before = snapshot(coll / "files")
    assert restore(run) == 0
    assert names(old) == ALL and snapshot(coll / "files") == before


def test_a_file_that_isn_t_in_the_collection_is_named(old, coll, capsys):
    assert go(old) == 0
    at(coll, own(2)).unlink()
    at(coll, NEW).unlink()
    line(old, "W0003", own(3, "never came"))
    out = said(capsys, 0, "restore", old)
    assert out[0].startswith(f"restore: {old}: 2 PDFs copied back")
    assert [x.split(" (first")[0] for x in out[1:]] == [
        f"  W0001: an earlier file ({sha(NEW)[:12]}): not copied: gone from the collection, or not synced back yet",
        "  W0002: not copied: gone from the collection, or not synced back yet",
        "  W0003: not copied: not in the collection"]
    assert names(old) == {"W0001.pdf": own(1), "W0003.prev.pdf": own(3)}


def test_restore_never_writes_over_a_file(old, capsys):
    """A PDF that no line names stays under the paper's name: the paper's own comes back beside it."""
    assert go(old) == 0
    here(old, "W0001.pdf", NOTES)
    here(old, "W0001.txt", b"the text of the one with notes")
    here(old, "W0001.prev.pdf", b"%PDF from before the log")
    out = said(capsys, 0, "restore", old)
    assert "  W0001: pdfs/W0001.pdf is another file, and stays: the paper's is beside it, as W0001.prev-2.pdf" in out
    assert names(old) == {**ALL, "W0001.pdf": NOTES, "W0001.prev.pdf": b"%PDF from before the log",
                          "W0001.prev-2.pdf": own(1), "W0001.prev-3.pdf": NEW}
    assert texts(old)["W0001.txt"] == "the text of the one with notes" and restore(old) == 0
    assert len(names(old)) == 6


def test_an_empty_file_under_a_paper_s_name_is_replaced(old):
    assert go(old) == 0
    here(old, "W0001.pdf", b"")
    assert restore(old) == 0 and names(old) == ALL


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_collect_names_a_file_of_the_collection_that_can_t_be_read(old, coll, monkeypatch, capsys):
    assert lit("collection", "collect", old) == 0
    at(coll, own(2)).chmod(0)
    monkeypatch.setattr(lit_retrieval, "_digests", {})
    [(why, those)] = move.missing(old, lit_where.use(old)).stay.items()
    assert "it is in the collection, and can't be read here" in why and those == ["W0002.pdf"]


def test_an_open_batch_keeps_an_old_copy_where_it_is(old, capsys):
    """In a project that went out, agents have the path of the file under the paper's name."""
    new = own(2, "filed later")
    kept(old, 2, new)
    assert collect(old) == 0
    here(old, "W0002.pdf", own(2))
    with Store.open(old, "screen") as store:
        store.add_batch(stage="fulltext", purpose="read", lens="reader", criteria="c1", papers=["W0002"], file="x")
    assert restore(old) == 0
    assert names(old) == {**ALL, "W0002.prev.pdf": new}


def test_a_text_without_its_pdf_goes_first(old, capsys):
    """Its PDF was deleted by hand: a text or a page image is never left beside another file's PDF."""
    assert go(old) == 0
    for name in (f"W0001-{sha(own(1))[:12]}.txt", f"W0002-{sha(own(2))[:12]}.txt"):
        (old / "pdfs" / name).unlink()
    here(old, "W0001.txt", b"the text of another file")
    here(old, "W0001-p1.png", b"another file's page")
    here(old, "W0001.prev.txt", b"the text of another file")
    assert restore(old) == 0
    assert names(old) == {**{k: v for k, v in ALL.items() if ".prev" not in k}, "W0001.prev-2.pdf": NEW}
    got = texts(old)
    assert "Widgets in Small Towns" in got["W0001.txt"] and got["W0001.prev-2.txt"] == f"the text of {sha(NEW)[:12]}"
    assert "Gizmo Pricing" in got["W0002.txt"] and not (old / "pdfs" / "W0001-p1.png").exists()


def test_a_file_that_isn_t_the_paper_isn_t_copied(old, coll, capsys):
    """Two branches gave two papers one ID: §3.1's second look."""
    assert go(old) == 0
    line(old, "W0002", own(3))
    out = said(capsys, 0, "restore", old)
    why = "the file that the run's log names for it doesn't look like this paper"
    assert any(x.startswith(f"  W0002: not copied: {why}") for x in out)
    assert names(old) == {**{k: v for k, v in ALL.items() if k != "W0002.pdf"}, "W0002.prev.pdf": own(2)}


def test_a_copy_that_isn_t_the_file_is_never_kept(old, monkeypatch, capsys):
    assert go(old) == 0
    real = shutil.copyfile

    def spoiled(src, dst, **k):
        real(src, dst, **k)
        if sha(own(2)) in str(src):
            Path(dst).write_bytes(b"%PDF half")
    monkeypatch.setattr(shutil, "copyfile", spoiled)
    out = said(capsys, 0, "restore", old)
    assert "  W0002: not copied as pdfs/W0002.pdf: it changed while it was copied: run this again" in out
    assert sorted(names(old)) == ["W0001.pdf", "W0001.prev.pdf", "W0003.pdf"]
    assert not [p for p in (old / "pdfs").iterdir() if p.name.startswith(".")]


def test_a_name_taken_meanwhile_isn_t_written_over(old, monkeypatch, capsys):
    """A person saves a file under the name between the look and the copy; also on a disk without hard links."""
    assert go(old) == 0
    real = lit_collection.take_name

    def late(part, final):
        if final.name == "W0002.pdf":
            final.write_bytes(b"%PDF saved just now")
        real(part, final)
    monkeypatch.setattr(lit_collection, "take_name", late)
    monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError(95, "Operation not supported")))
    out = said(capsys, 0, "restore", old)
    assert f"  W0002: not copied as pdfs/W0002.pdf: {move.TAKEN}" in out
    assert names(old) == {**ALL, "W0002.pdf": b"%PDF saved just now"}


def test_only_the_run_s_own_files_come_back(old, coll):
    """The collection has more than what the run's lines name."""
    from test_lit_runfiles import collected
    assert go(old) == 0
    collected(old.parent, own(2, "of another project"))
    assert restore(old) == 0 and names(old) == ALL


def test_a_pdfs_folder_that_is_a_link_is_refused(old, tmp_path, capsys):
    assert go(old) == 0
    shutil.move(old / "pdfs", tmp_path / "moved")
    (old / "pdfs").symlink_to(tmp_path / "moved")
    assert restore(old) == 2 and "is a link" in capsys.readouterr().err
    assert not list((tmp_path / "moved").glob("*.pdf"))


def test_a_clone_without_a_pdfs_folder(old):
    assert go(old) == 0
    shutil.rmtree(old / "pdfs")
    assert restore(old) == 0 and names(old) == ALL


# -- restore --stdin ---------------------------------------------------------------------------------------------------

def stdin(monkeypatch, *items) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{x if isinstance(x, str) else json.dumps(x)}\n"
                                                          for x in items)))


def item(data, name="notes/lit/pdfs/doe2019.pdf") -> dict:
    return {"sha256": sha(data), "name": name}


def ask(capsys, monkeypatch, p, *items) -> dict:
    stdin(monkeypatch, *items)
    capsys.readouterr()
    assert lit("collection", "restore", "--stdin", "--project-dir", p, "--json") == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    return json.loads(out)


@pytest.fixture
def lib(old, coll):
    """A project that went out, whose library's files are in the collection."""
    p = project(old.parents[4], "proj-l")
    write(p / "lit.toml", 'collection = "out"\n')
    return p


def test_the_shape_of_restore_s_answer(old, lib, coll, monkeypatch, capsys):
    a, b = "notes/lit/pdfs/doe2019.pdf", "notes/lit/sources/doe.pdf"
    before = snapshot(coll / "files")
    got = ask(capsys, monkeypatch, lib, item(own(1), a), item(own(1), b), item(own(1), b), item(own(2, "nowhere")))
    first = next(e["time"] for e in events(coll, "file") if e["sha256"] == sha(own(1)))
    assert got["files"][sha(own(1))].pop("stored") and got == {
        "project": {"state": "out", "name": "proj-l", "why": "proj-l is declared out of lit's collection",
                    "collection": None},
        "files": {
            sha(own(1)): {"state": "here", "path": str(at(coll, own(1))), "first": first, "restored": [a, b],
                          "refused": {}},
            sha(own(2, "nowhere")): {"state": "no", "path": None, "first": None, "stored": None, "restored": [],
                                     "refused": {a: "there is another file with that name, and lit writes over none"}}}}
    assert (lib / a).read_bytes() == (lib / b).read_bytes() == own(1) and mode(lib / a) & 0o200
    assert snapshot(coll / "files") == before
    assert sorted(p.name for p in (lib / "notes").rglob("*") if p.is_file()) == ["doe.pdf", "doe2019.pdf"]
    got = ask(capsys, monkeypatch, lib, item(own(1), a))                        # again: it is there
    assert got["files"][sha(own(1))]["restored"] == [a]


def test_a_name_that_leaves_the_project_is_refused(old, lib, coll, tmp_path, monkeypatch, capsys):
    out = tmp_path / "outside"
    out.mkdir()
    (lib / "notes").mkdir()
    (lib / "notes" / "way").symlink_to(out)
    (lib / "x.pdf").symlink_to(out / "x.pdf")
    bad = ["../x.pdf", "notes/../../x.pdf", str(out / "x.pdf"), "notes/way/x.pdf", "x.pdf", ".", "notes"]
    got = ask(capsys, monkeypatch, lib, *(item(own(1), name) for name in bad))["files"][sha(own(1))]
    assert got["restored"] == [] and sorted(got["refused"]) == sorted(bad)
    assert "link" in got["refused"]["x.pdf"] and "notes/way is a link" in got["refused"]["notes/way/x.pdf"]
    assert list(out.iterdir()) == [] and not (lib.parent / "x.pdf").exists()


NONE = "0" * 64


@pytest.mark.parametrize("bad", ["not json", '["a"]', {"name": "a.pdf"}, {"sha256": "x", "name": "a.pdf"},
                                 {"sha256": NONE}, {"sha256": NONE, "name": ""}, {"sha256": NONE, "name": 3},
                                 {"sha256": NONE, "name": "a\0.pdf"}, {"sha256": NONE, "name": "m\udcfcller.pdf"},
                                 f'{{"sha256": "{NONE}", "name": "\\ud800"}}'])
def test_a_bad_line_stops_restore_before_a_file_is_written(old, lib, monkeypatch, capsys, bad):
    stdin(monkeypatch, item(own(1)), bad)
    before = snapshot(lib)
    capsys.readouterr()
    assert lit("collection", "restore", "--stdin", "--project-dir", lib) == 2
    assert "restore: line 2: " in capsys.readouterr().err and snapshot(lib) == before


def test_a_project_that_went_out_is_told_to_the_collection(old, lib, coll, monkeypatch, capsys):
    """Its library can be all that lit has of it. Once, and only when the index shows it."""
    where = {"project": {"name": lib.name, "roots": list(roots(lib))}, "path": "notes/lit/pdfs/doe2019.pdf"}
    ask(capsys, monkeypatch, lib, item(own(1)))
    assert events(coll, "project-out") == []
    lit_collection.open_collection().append("file", sha256=sha(own(1)), **{"from": where})
    for _ in range(2):
        assert ask(capsys, monkeypatch, lib, item(own(1)))["files"][sha(own(1))]["restored"]
    assert [e["project"] for e in events(coll, "project-out")] == [where["project"]]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_file_that_can_t_be_read_and_the_rest_come_back(old, lib, coll, monkeypatch, capsys):
    at(coll, own(1)).chmod(0)
    monkeypatch.setattr(lit_retrieval, "_digests", {})                          # as in the kit's next command
    got = ask(capsys, monkeypatch, lib, item(own(1), "a.pdf"), item(own(2), "b.pdf"))["files"]
    assert got[sha(own(1))]["state"] == "unreadable" and got[sha(own(1))]["restored"] == []
    assert "in the collection, and can't be read here" in got[sha(own(1))]["refused"]["a.pdf"]
    assert got[sha(own(2))]["restored"] == ["b.pdf"] and (lib / "b.pdf").read_bytes() == own(2)


def test_an_empty_file_under_a_name_is_no_file(old, lib, monkeypatch, capsys):
    """A killed restore leaves one on a disk without hard links."""
    (lib / "a.pdf").touch()
    (lib / "real").touch()
    (lib / "b.pdf").symlink_to(lib / "real")
    got = ask(capsys, monkeypatch, lib, item(own(1), "a.pdf"), item(own(1), "b.pdf"))["files"][sha(own(1))]
    assert got["restored"] == ["a.pdf"] and "is a link" in got["refused"]["b.pdf"]
    assert (lib / "a.pdf").read_bytes() == own(1) and (lib / "real").read_bytes() == b""


@pytest.mark.parametrize("order", [1, -1])
def test_a_name_that_was_restored_isn_t_refused_too(old, lib, monkeypatch, capsys, order):
    """Two lines give it for one file: at the second one another program's file was there for a moment."""
    answers = iter(("", move.TAKEN)[::order])
    monkeypatch.setattr(move, "give", lambda *a: next(answers))
    got = ask(capsys, monkeypatch, lib, item(own(1)), item(own(1)))["files"][sha(own(1))]
    assert (got["restored"], got["refused"]) == (["notes/lit/pdfs/doe2019.pdf"], {})


def test_restore_of_names_in_words(old, lib, coll, tmp_path, monkeypatch, capsys):
    (lib / "file").write_text("in the way\n")
    stdin(monkeypatch, item(own(1)), item(own(2), "file/x.pdf"), item(NEW, "file"))
    capsys.readouterr()
    assert lit("collection", "restore", "--stdin", "--project-dir", lib) == 0
    assert capsys.readouterr().out.splitlines() == [
        "restore: notes/lit/pdfs/doe2019.pdf: restored",
        "restore: file/x.pdf: not restored: it can't be copied (File exists)",
        "restore: file: not restored: there is another file with that name, and lit writes over none"]
    assert lit("collection", "restore", "--stdin", "--project-dir", lib / "nowhere") == 2
    set_collection(tmp_path / "elsewhere")
    stdin(monkeypatch, item(own(2), "y.pdf"))
    assert lit("collection", "restore", "--stdin", "--project-dir", lib) == 2 and not (lib / "y.pdf").exists()


# -- a project that went out without restore (§5.3) --------------------------------------------------------------------

def test_fetch_names_restore(old, coll, tmp_path, net, capsys):
    assert go(old) == 0
    (old / "selected.txt").write_text("W0001\nW0002\nW0003\n")
    write(old.parents[3] / "lit.toml", 'collection = "out"\n')
    at(coll, own(2)).unlink()
    at(coll, own(3)).rename(tmp_path / "moved.pdf")
    at(coll, own(3)).symlink_to(tmp_path / "moved.pdf")                 # a link is no file of the collection
    capsys.readouterr()
    assert lit("fetch", old) == 0
    out = capsys.readouterr().out
    assert (f"fetch: W0001: its file is in lit's collection, which this run doesn't use now (proj-a is declared out of "
            f"lit's collection): `lit collection restore {old}` copies it back; not downloaded again") in out
    assert "restore" not in out.replace(f"collection restore {old}", "", 1) and "W0002: " not in out \
        and "W0003: " not in out
    assert restore(old) == 0
    capsys.readouterr()
    assert lit("fetch", old) == 0 and "restore" not in capsys.readouterr().out


def test_the_full_text_screening_names_restore(coll, clock, tmp_path, capsys):
    from test_lit_screen_fulltext import batch, batches, newest, ready
    p = project(tmp_path / "work")
    run = ready(p / "notes" / "lit" / "searches")
    assert collect(run) == 0
    clock.on(days=2)
    assert go(run) == 0 and names(run) == {}
    write(p / "lit.toml", 'collection = "out"\n')
    capsys.readouterr()
    assert batch(run) == 0
    err = capsys.readouterr().err
    assert err.count(f"`lit collection restore {run}` copies it back; left out") == 3
    assert restore(run) == 0 and batch(run) == 0 and batches(run)[newest(run)]["papers"] == ["W0001", "W0002", "W0003"]


def test_without_a_collection_no_message_changes(plain, net, capsys):
    line(plain, "W0001", own(1))
    (plain / "selected.txt").write_text("W0001\n")
    assert lit("fetch", plain) == 0 and "W0001: " not in capsys.readouterr().out
    assert lit("collection", "collect", plain) == 2 and lit("collection", "restore", plain) == 2
