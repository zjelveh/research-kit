"""Old copies (collection wiring spec §5, §8 points 8 and 9): `sources.py collect` puts the library's files and the lit
runs' PDFs in lit's collection, `collect --delete` counts the old copies in the project, `--yes` deletes them, and
`restore` copies them back. The lit is this checkout's, in a process of its own; the collection is a scratch folder;
the clock is moved on, never waited for."""
import ast
import fcntl
import json
import os
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

import source_collect
import source_collection
from build_fixture import git
from shared_kit import PAPER, Clock, Collection, add, add_here, clone, declare
from source_library import Library, new_row
from sources_kit import GIZMOS, WIDGETS, html, linked, names, pdf, project, put, record, run, sha
from test_sources_collection import away, said
from test_sources_storing import other

REPORT = pdf("The widget report of an invented town")
BETTER = pdf("Widgets in Small Towns: A Field Study", "the published version")
LOOSE = pdf("A loose note on widgets that no row names")
NOTES = pdf("Invented notes on widgets, kept private")
AWAY = "gone from lit's collection, or not synced back yet"


@pytest.fixture
def coll(tmp_path, monkeypatch):
    return Collection(tmp_path, monkeypatch)


@pytest.fixture
def clock(coll, monkeypatch):
    return Clock(monkeypatch)


@pytest.fixture
def p(tmp_path, coll):
    out = project(tmp_path / "proj")
    declare(out)
    return out


@pytest.fixture
def old(p, coll):
    """smith2019's file and a report, kept in the project's folders as before it used the collection."""
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0 and add_here(p, REPORT, "--name", "report") == 0
    return p


@pytest.fixture
def ready(old, coll, clock, capsys):
    """The two in the collection for two days, and in the project's folders too."""
    assert said(old, capsys, "collect")[0] == 0
    clock.on(days=2)
    return old


def lit(p):
    return p / "notes" / "lit"


def go(p, capsys) -> tuple[int, str, str]:
    return said(p, capsys, "collect", "--delete", "--yes")


def collected(p) -> dict[str, bool]:
    """Whether this computer's record says, by each file's last line, that it is only in the collection."""
    return {x["file"]: bool(x.get("collected")) for x in record(p) if x.get("file")}


def library(p) -> dict[str, bytes]:
    return {n: (lit(p) / n).read_bytes() for n in names(p)}


# -- collect: check and add (§5.1) -------------------------------------------------------------------------------------

def test_collect_puts_what_the_collection_lacks_and_deletes_no_file(old, coll, tmp_path, capsys):
    assert add_here(old, NOTES, "--name", "notes", "--private") == 0
    assert add_here(old, html(), "--name", "register", name="register.html") == 0
    put(lit(old) / "sources" / "loose.pdf", LOOSE)
    (lit(old) / "sources" / "link.pdf").symlink_to(put(tmp_path / "elsewhere.pdf", GIZMOS))
    before, lines = library(old), record(old)
    code, out, err = said(old, capsys, "collect")
    assert (code, err) == (0, "")
    assert out == ("collect: notes/lit/: 6 files, 3 of them in lit's collection (3 added now); left out:\n"
                   "  sources/link.pdf: a link, and lit's collection reads nothing through a link\n"
                   "  sources/notes.pdf: it is private\n"
                   "  sources/register.html: lit's collection takes PDFs and Word files only\n")
    assert all(coll.path(x).read_bytes() == x for x in (WIDGETS, REPORT, LOOSE))
    assert not any(coll.path(x).exists() for x in (NOTES, GIZMOS))
    assert {e["from"]["path"] for e in coll.events()} == {f"notes/lit/{n}" for n in (
        "pdfs/smith2019.pdf", "sources/report.pdf", "sources/loose.pdf")}
    assert library(old) == before and record(old) == lines
    events = coll.events()
    assert said(old, capsys, "collect")[1].startswith("collect: notes/lit/: 6 files, 3 of them in lit's collection (0 "
                                                       "added now); left out:\n")
    assert coll.events() == events


def test_a_file_that_git_tracks_is_put_too_and_never_deleted(ready, coll, capsys):
    git(ready, "add", "-f", "notes/lit/pdfs/smith2019.pdf")
    coll.path(WIDGETS).chmod(0o644)
    coll.path(WIDGETS).unlink()
    assert said(ready, capsys, "collect")[0] == 0 and coll.path(WIDGETS).read_bytes() == WIDGETS
    code, out, _ = go(ready, capsys)
    assert code == 0 and names(ready) == ["pdfs/smith2019.pdf"] and "1 file: git tracks it: pdfs/smith2019.pdf" in out


def test_a_file_that_lit_says_has_to_stay_is_marked_so(old, coll, capsys):
    from test_sources_storing import only_for
    answer = {"project": {"state": "in", "name": "proj", "why": "", "collection": str(coll.folder)}, "files": {
        s: {"state": "no", "path": None, "first": None, "stored": None, "names": [], "refused": {
            f"notes/lit/{n}": {"code": "stays", "why": "an invented reason"}}}
        for s, n in ((sha(WIDGETS), "pdfs/smith2019.pdf"), (sha(REPORT), "sources/report.pdf"))}}
    only_for(coll, "put", f"cat <<'END'\n{json.dumps(answer)}\nEND\nexit 0")
    code, out, _ = said(old, capsys, "collect")
    assert code == 0 and "  sources/report.pdf: an invented reason\n" in out
    assert {x["sha256"]: x["stays"] for x in record(old) if x.get("stays")} == {
        sha(WIDGETS): "an invented reason", sha(REPORT): "an invented reason"}
    assert said(old, capsys, "check", "--collection")[0] == 0                        # not listed as missing any more


# -- the count, and --yes (§5.2) ---------------------------------------------------------------------------------------

def test_the_count_deletes_nothing_and_says_what_stays_and_why(old, coll, clock, capsys):
    assert said(old, capsys, "collect")[0] == 0
    before, lines = library(old), record(old)
    code, out, _ = said(old, capsys, "collect", "--delete")
    size = len(WIDGETS) + len(REPORT)
    assert code == 0 and out.endswith(
        "collect: notes/lit/: 0 files (0 bytes) can be deleted; 2 stay:\n"
        "  2 files: lit's collection has had it for less than 24 hours, or doesn't say since when: "
        "pdfs/smith2019.pdf, sources/report.pdf\n"
        "Nothing was deleted: `sources.py collect --delete --yes` deletes what can go\n")
    clock.on(days=2)
    code, out, _ = said(old, capsys, "collect", "--delete")
    assert code == 0 and out.endswith(f"collect: notes/lit/: 2 files ({size} bytes) can be deleted\n"
                                      "Nothing was deleted: `sources.py collect --delete --yes` deletes what can go\n")
    assert library(old) == before and record(old) == lines


def test_yes_deletes_the_old_copies_and_the_files_open_from_the_collection(ready, coll, capsys):
    code, out, _ = go(ready, capsys)
    assert code == 0 and f"collect: notes/lit/: deleted 2 files ({len(WIDGETS) + len(REPORT)} bytes)\n" in out
    assert names(ready) == [] and collected(ready) == {"pdfs/smith2019.pdf": True, "sources/report.pdf": True}
    assert coll.path(WIDGETS).read_bytes() == WIDGETS and coll.path(REPORT).read_bytes() == REPORT
    assert said(ready, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(WIDGETS)}\n"
    assert said(ready, capsys, "check", "smith2019")[:2] == (0, "smith2019: pdfs/smith2019.pdf, in lit's collection\n")
    out = said(ready, capsys, "check")[1]
    assert "smith2019" not in out and "lost" not in out and "not in the collection" not in out
    lines = record(ready)
    assert go(ready, capsys)[1].startswith("collect: notes/lit/: 0 files, 0 of them") and record(ready) == lines


def test_yes_without_delete_is_refused(old):
    with pytest.raises(SystemExit) as e:
        run(old, "collect", "--yes")
    assert e.value.code == 2


# -- each condition, broken on its own (§8.8) --------------------------------------------------------------------------

def _record(p, change) -> None:
    """This computer's record, each line changed (None drops it)."""
    path = Library(p).record_file
    path.write_text("".join(json.dumps(y) + "\n" for x in record(p) if (y := change(x))))


def _no_row(p, coll, monkeypatch):
    path = lit(p) / "sources.csv"
    path.write_text("".join(x for x in path.read_text().splitlines(keepends=True) if "report.pdf" not in x))
    _record(p, lambda x: None if x.get("file") == "sources/report.pdf" else x)


def _changed(p, coll, monkeypatch):
    """A person saved notes into it, and those bytes are in the collection too, for two days."""
    with (lit(p) / "sources" / "report.pdf").open("ab") as fh:
        fh.write(b"\n% notes\n")
    coll.put(p, "sources/report.pdf")
    _events(coll, lambda e: {**e, "time": _at(-48)}, sha((lit(p) / "sources" / "report.pdf").read_bytes()))


def _link(p, coll, monkeypatch):
    """The file's name is a link to a copy elsewhere."""
    copy = put(p.parent / "elsewhere" / "report.pdf", REPORT)
    (lit(p) / "sources" / "report.pdf").unlink()
    (lit(p) / "sources" / "report.pdf").symlink_to(copy)


def _not_taken(p, coll, monkeypatch):
    real = source_collection.takes
    monkeypatch.setattr(source_collection, "takes", lambda path: path.name != "report.pdf" and real(path))


def _private(p, coll, monkeypatch):
    lib = Library(p)
    with lib.writing():
        lib.mark(sha(REPORT), private=True)


def _stays(p, coll, monkeypatch):
    lib = Library(p)
    with lib.writing():
        lib.mark(sha(REPORT), stays="it came from another project")


def _tracked(p, coll, monkeypatch):
    git(p, "add", "-f", "notes/lit/sources/report.pdf")


def _git_fails(p, coll, monkeypatch):
    """Only the question about the report has no answer."""
    real = subprocess.run
    monkeypatch.setattr(source_collect.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(
        args, 128, b"", b"fatal") if "report.pdf" in str(args[-1]) else real(args, **kw))


def _on_the_report(monkeypatch, then) -> None:
    """`then` is done when the first condition is asked about the report: after lit answered."""
    real = source_collect.no_use
    monkeypatch.setattr(source_collect, "CONDITIONS", tuple(
        (lambda c: (then() if c.name == "sources/report.pdf" else None) or real(c)) if x is real else x
        for x in source_collect.CONDITIONS))


def _gone(p, coll, monkeypatch):
    """The collection's file goes after lit said where it is."""
    _on_the_report(monkeypatch, lambda: coll.path(REPORT).unlink(missing_ok=True))


def _other_bytes(p, coll, monkeypatch):
    def spoil():
        at, then = coll.path(REPORT), coll.path(REPORT).stat().st_mtime
        at.chmod(0o644)
        at.write_bytes(REPORT[:-1] + b"X")
        os.utime(at, (then, then))
    _on_the_report(monkeypatch, spoil)


def _stored_link(p, coll, monkeypatch):
    """The collection's name becomes a link to a copy elsewhere, after lit said where it is."""
    def swap():
        copy = put(coll.root / "copy" / "r.pdf", REPORT)
        coll.path(REPORT).unlink()
        coll.path(REPORT).symlink_to(copy)
    _on_the_report(monkeypatch, swap)


def _one_file(p, coll, monkeypatch):
    """The library's name and the collection's are two names of one file."""
    (lit(p) / "sources" / "report.pdf").unlink()
    os.link(coll.path(REPORT), lit(p) / "sources" / "report.pdf")


def _events(coll, change, of: str = sha(REPORT)) -> None:
    """The `file` events about the report, or about the file of another SHA-256, changed in the index."""
    for path in (coll.folder / "index").glob("*.jsonl"):
        out = []
        for x in path.read_text().splitlines():
            e = json.loads(x)
            out.append(json.dumps(change(e) if e["kind"] == "file" and e["sha256"] == of else e) + "\n")
        path.write_text("".join(out))


def _at(hours: float) -> str:
    return (source_collect.now() + timedelta(hours=hours)).isoformat(timespec="milliseconds")


def _time(path: Path, hours: float) -> None:
    t = (source_collect.now() + timedelta(hours=hours)).timestamp()
    os.utime(path, (t, t))


def _new_event(p, coll, monkeypatch):
    _events(coll, lambda e: {**e, "time": _at(-23)})


def _future_event(p, coll, monkeypatch):
    _events(coll, lambda e: {**e, "time": _at(72)})


def _new_file(p, coll, monkeypatch):
    """An old event names a file that was stored a moment ago: the collection had lost it."""
    _time(coll.path(REPORT), -23)


def _future_file(p, coll, monkeypatch):
    _time(coll.path(REPORT), 72)


def _no_time(p, coll, monkeypatch):
    os.utime(coll.path(REPORT), (0, 0))


def _said_new(p, coll, monkeypatch):
    """lit said that the file was stored a moment ago; its time is an old one again before the look."""
    then = coll.path(REPORT).stat().st_mtime
    _time(coll.path(REPORT), -1)
    _on_the_report(monkeypatch, lambda: os.utime(coll.path(REPORT), (then, then)))


def _out_now(p, coll, monkeypatch):
    """The project's lit.toml says `in` when smith2019's file is looked at, and no longer when the report is."""
    seen = []
    monkeypatch.setattr(source_collection, "says_in", lambda lib: not seen.append(lib) and len(seen) == 1)


def _outside(p, coll, monkeypatch):
    """lit names a copy of the report that isn't in its files/ folder."""
    copy = put(coll.root / "copy" / "report.pdf", REPORT)
    _time(copy, -48)
    real = source_collection.ask

    def ask(lib, *args, **kw):
        got = real(lib, *args, **kw)
        f = got.files.get(sha(REPORT))
        return got._replace(files={**got.files, sha(REPORT): f._replace(path=copy)}) if f else got
    monkeypatch.setattr(source_collection, "ask", ask)


BROKEN = {
    "no-row": (_no_row, "no_record", "no row of the index and no line of this computer's record names it"),
    "changed": (_changed, "no_record", "it changed since it was saved (a PDF with notes, for example)"),
    "link": (_link, "a_link", "it is a link"),
    "not-taken": (_not_taken, "not_taken", "lit's collection takes PDFs and Word files only"),
    "private": (_private, "private", "it is private"),
    "stays": (_stays, "stays", "has to stay out of lit's collection"),
    "tracked": (_tracked, "tracked", "git tracks it"),
    "git-fails": (_git_fails, "tracked", "git can't say whether it tracks it"),
    "gone": (_gone, "not_there", None),
    "other-bytes": (_other_bytes, "other_bytes", "the collection's copy has other bytes"),
    "stored-link": (_stored_link, "not_there", "the collection's copy is a link, or isn't a file"),
    "outside": (_outside, "not_there", "lit named a copy outside its collection's files/ folder"),
    "one-file": (_one_file, "one_file", "are one file on the disk"),
    "new-event": (_new_event, "new_there", "lit's collection has had it for less than 24 hours"),
    "future-event": (_future_event, "new_there", "lit's collection has had it for less than 24 hours"),
    "new-file": (_new_file, "just_stored", "the collection's copy was stored less than 24 hours ago"),
    "future-file": (_future_file, "just_stored", "the collection's copy was stored less than 24 hours ago"),
    "no-time": (_no_time, "just_stored", "or its time can't be read"),
    "said-new": (_said_new, "just_stored", "the collection's copy was stored less than 24 hours ago"),
    "out-now": (_out_now, "no_use", "the project's lit.toml doesn't say now that it is in the collection")}


def _repair(coll) -> None:
    """The collection's copy of the report as lit stored it two days ago, for the run without the condition."""
    at = coll.path(REPORT)
    if at.is_symlink() or not at.is_file() or at.read_bytes() != REPORT:
        if os.path.lexists(at):
            at.unlink()
        at.write_bytes(REPORT)
        _time(at, -48)


@pytest.mark.parametrize("how", BROKEN)
def test_each_condition_broken_on_its_own_keeps_the_file(ready, coll, monkeypatch, capsys, how):
    """The report stays, with its reason, and smith2019's file goes. Without that condition the report is deleted: no
    other one covers for it. (But where the collection's file is gone, the next condition can't look at it, and the
    file stays.)"""
    breaks, condition, why = BROKEN[how]
    report = lit(ready) / "sources" / "report.pdf"
    with monkeypatch.context() as m:
        breaks(ready, coll, m)
        code, out, err = go(ready, capsys)
        assert code == 0, err
        assert os.path.lexists(report) and not (lit(ready) / "pdfs" / "smith2019.pdf").exists()
        if why:
            [reason] = [x for x in out[out.index("collect: notes/lit/: deleted"):].splitlines() if "report.pdf" in x]
            assert reason.startswith("  1 file: ") and why in reason, reason
        assert not collected(ready).get("sources/report.pdf")
        _repair(coll)
        m.setattr(source_collect, "CONDITIONS", tuple(x for x in source_collect.CONDITIONS if x.__name__ != condition))
        assert go(ready, capsys)[0] == 0
        assert os.path.lexists(report) == (how == "gone"), how


def test_every_condition_has_a_test():
    tested = {c for _, c, _ in BROKEN.values()}
    assert {c.__name__ for c in source_collect.CONDITIONS} == tested


@pytest.mark.parametrize("how", ["event", "file"])
def test_a_day_is_24_hours_by_the_event_and_by_the_file(old, coll, clock, capsys, how):
    """Both count: each is 24 hours old or just short of it, while the other is older."""
    assert said(old, capsys, "collect")[0] == 0
    clock.on(days=3)
    for hours, left in ((-23.99, True), (-24.01, False)):
        if how == "file":
            _time(coll.path(REPORT), hours)
        else:
            _events(coll, lambda e: {**e, "time": _at(hours)})
        assert go(old, capsys)[0] == 0 and ("sources/report.pdf" in names(old)) == left


def test_a_time_that_can_t_be_read_is_too_recent():
    for text, ok in ((None, False), ("", False), ("yesterday", False), ("2020-01-01T00:00:00Z", True),
                     ("2020-01-01T00:00:00", True), ("9999-12-31T00:00:00+00:00", False)):
        assert source_collect.a_day_ago(source_collect.moment(text)) == ok, text


def test_an_event_older_than_the_file_that_it_names_keeps_the_file(ready, coll, capsys):
    """The collection lost the report, and it was stored again just now: its event is two days old."""
    coll.path(REPORT).chmod(0o644)
    coll.path(REPORT).unlink()
    assert said(ready, capsys, "collect")[0] == 0 and coll.path(REPORT).is_file()
    _time(coll.path(REPORT), 0)
    code, out, _ = go(ready, capsys)
    assert code == 0 and names(ready) == ["sources/report.pdf"]
    assert "1 file: the collection's copy was stored less than 24 hours ago, or its time can't be read: " \
           "sources/report.pdf" in out


def test_bytes_changed_between_the_count_and_yes_keep_the_file(ready, coll, clock, capsys):
    assert "2 files" in said(ready, capsys, "collect", "--delete")[1]
    with (lit(ready) / "sources" / "report.pdf").open("ab") as fh:
        fh.write(b"\n% notes\n")
    clock.on(days=2)
    code, out, _ = go(ready, capsys)
    assert code == 0 and names(ready) == ["sources/report.pdf"] and "it changed since it was saved" in out


@pytest.mark.parametrize("when", ["while it is read", "before it is deleted"])
def test_bytes_that_change_while_the_command_reads_them_stop_it(ready, coll, monkeypatch, capsys, when):
    """smith2019's file goes first; the report changes, and stays, and the command stops (exit 1) with what it did."""
    report = lit(ready) / "sources" / "report.pdf"

    def touch():
        os.utime(report, ns=(1, report.stat().st_mtime_ns + 5))
    if when == "while it is read":
        real = source_collect.sha256
        monkeypatch.setattr(source_collect, "sha256", lambda path: (touch() if path == report else None) or real(path))
    else:
        real = source_collect._delete
        monkeypatch.setattr(source_collect, "_delete", lambda c: (touch() if c.path == report else None) or real(c))
    code, out, err = go(ready, capsys)
    assert code == 1 and f"{report} changed while it was read" in err and "the command stops here" in err
    assert names(ready) == ["sources/report.pdf"] and "collect: notes/lit/: deleted 1 file" in out
    assert collected(ready)["sources/report.pdf"] == (when == "before it is deleted")    # stopped before its line


def test_a_file_that_changes_once_lit_answered_stays(ready, coll, monkeypatch, capsys):
    """The report gets other bytes after lit was asked, and this computer's row and record name them (as no command
    could write meanwhile, the library being locked): lit wasn't asked about them, so the file stays."""
    real = source_collect.no_use

    def look(c):
        if c.name == "sources/report.pdf":
            put(c.path, LOOSE)
            row = new_row(file=c.name, sha256=sha(LOOSE), origin="user", saved="2026-12-31")
            c.lib.rows.append(row)
            c.lib.log(row)
        return real(c)
    monkeypatch.setattr(source_collect, "CONDITIONS",
                        tuple(look if x is real else x for x in source_collect.CONDITIONS))
    code, out, _ = go(ready, capsys)
    assert code == 0 and names(ready) == ["sources/report.pdf"]
    assert "1 file: lit wasn't asked about these bytes: the file changed while this command ran" in out


def test_what_has_to_stay_out_is_never_given_to_lit(old, coll, tmp_path, capsys):
    """Not only refused by lit: the kit gives lit no private file, no file that has to stay out, no kind that the
    collection doesn't take, and no link."""
    assert add_here(old, NOTES, "--name", "notes", "--private") == 0
    assert add_here(old, html(), "--name", "register", name="register.html") == 0
    assert add_here(old, LOOSE, "--name", "loose") == 0
    lib = Library(old)
    with lib.writing():
        lib.mark(sha(LOOSE), stays="it came from another project")
    (lit(old) / "sources" / "link.pdf").symlink_to(put(tmp_path / "elsewhere.pdf", GIZMOS))
    given = tmp_path / "given-to-put.txt"
    real = coll.home / "real"
    shutil.copy(coll.home / "bin" / "lit", real)
    coll.launcher(f'if [ "$2" = put ]; then tee "{given}" | "{real}" "$@"; exit $?; fi\nexec "{real}" "$@"')
    assert said(old, capsys, "collect")[0] == 0
    names_given = {json.loads(x)["name"] for x in given.read_text().splitlines()}
    assert names_given == {"notes/lit/pdfs/smith2019.pdf", "notes/lit/sources/report.pdf"}


def test_bytes_that_are_private_under_another_name_stay_out(p, coll, capsys):
    """roe2001 is private here, and so is its appendix; a copy of the appendix under a name of its own has private
    bytes: collect leaves it out, and check doesn't list it as one for the collection, as `private` and `add` see it
    (review finding P3)."""
    assert add_here(p, WIDGETS, "--key", "roe2001", "--private", "--anyway") == 0
    put(lit(p) / "pdfs" / "roe2001--appendix.pdf", GIZMOS)
    put(lit(p) / "sources" / "copy.pdf", GIZMOS)
    assert sha(GIZMOS) in said(p, capsys, "private")[1]
    assert "not in the collection" not in said(p, capsys, "check")[1]
    code, out, _ = said(p, capsys, "collect")
    assert code == 0 and "  sources/copy.pdf: it is private\n" in out
    assert not list((coll.folder / "files").glob(f"{sha(GIZMOS)}*")) and coll.events() == []



def test_a_file_whose_bytes_are_private_under_another_name_is_not_deleted(ready, coll, capsys):
    """smith2019's bytes are in the collection, and a copy of them is roe2001's appendix, private by its key: the file
    of smith2019 has private bytes and stays, as collect sees it (review finding P3)."""
    assert add_here(ready, NOTES, "--key", "roe2001", "--private", "--anyway") == 0
    put(lit(ready) / "pdfs" / "roe2001--appendix.pdf", WIDGETS)
    code, out, _ = go(ready, capsys)
    assert (lit(ready) / "pdfs" / "smith2019.pdf").is_file(), out
    assert "it is private: pdfs/roe2001--appendix.pdf, pdfs/roe2001.pdf, pdfs/smith2019.pdf" in out and code == 0


def test_bytes_that_another_computers_row_gives_a_private_key_stay_out(p, coll, capsys):
    """A copy stored before the project joined; then another computer's row gives roe2001's appendix its bytes, and
    roe2001 is private here: `private`, check and collect hold the copy private, as add does (re-check of P3, R1)."""
    assert add_here(p, WIDGETS, "--key", "roe2001", "--private", "--anyway") == 0
    assert add_here(p, GIZMOS, "--name", "copy") == 0
    with (lit(p) / "sources.csv").open("a") as fh:
        fh.write(f"pdfs/roe2001--appendix.pdf,roe2001,,,user,2026-12-31,{len(GIZMOS)},{sha(GIZMOS)},\n")
    assert sha(GIZMOS) in said(p, capsys, "private")[1]
    assert "not in the collection" not in said(p, capsys, "check")[1]
    code, out, _ = said(p, capsys, "collect")
    assert code == 0 and "  sources/copy.pdf: it is private\n" in out and not coll.path(GIZMOS).is_file()

@pytest.mark.parametrize("where", ["after the record's line", "after the first deletion"])
def test_a_stop_between_two_deletions_then_a_second_run(ready, coll, monkeypatch, capsys, where):
    """smith2019's file goes, then the command stops: before the report's line in the record, or after it. The next run
    deletes the report, and writes its line once."""
    which = "_delete" if where == "after the record's line" else "let_go"
    real, done = getattr(source_collect, which), []

    def stop(c):
        if done:
            raise KeyboardInterrupt
        done.append(c.name)
        return real(c)
    monkeypatch.setattr(source_collect, which, stop)
    with pytest.raises(KeyboardInterrupt):
        go(ready, capsys)
    assert names(ready) == ["sources/report.pdf"]
    assert collected(ready) == {"pdfs/smith2019.pdf": True, "sources/report.pdf": where == "after the record's line"}
    assert said(ready, capsys, "check", "smith2019")[0] == 0 and "lost" not in said(ready, capsys, "check")[1]
    monkeypatch.setattr(source_collect, which, real)
    assert go(ready, capsys)[0] == 0 and names(ready) == []
    assert collected(ready) == {"pdfs/smith2019.pdf": True, "sources/report.pdf": True}
    assert sum(1 for x in record(ready) if x.get("collected")) == 2
    assert coll.path(WIDGETS).read_bytes() == WIDGETS and coll.path(REPORT).read_bytes() == REPORT


def test_one_function_deletes_and_it_has_one_caller():
    tree = ast.parse(Path(source_collect.__file__).read_text(encoding="utf-8"))
    calls = [(f.name, n) for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) for n in ast.walk(f)
             if isinstance(n, ast.Call)]
    assert [f for f, n in calls if isinstance(n.func, ast.Name) and n.func.id == "_delete"] == ["let_go"]
    unlinks = [f for f, n in calls if isinstance(n.func, ast.Attribute) and n.func.attr in ("unlink", "remove")]
    assert unlinks == ["_delete"]


def test_a_link_on_the_way_to_a_file_keeps_it(old, tmp_path):
    (lit(old) / "sources" / "via").symlink_to(put(tmp_path / "away" / "x.pdf", GIZMOS).parent)
    lib = Library(old)
    assert source_collect.a_link(source_collect.Old(lib, "sources/via/x.pdf", lit(old) / "sources" / "via" / "x.pdf")) \
        == "there is a link on the way to it"
    here = put(lit(old) / "sources" / "x.pdf", GIZMOS)
    assert source_collect.a_link(source_collect.Old(lib, "sources/x.pdf", here)) is None


def test_links_and_names_that_the_index_can_t_hold_are_left_out_and_named(old, coll, clock, tmp_path, capsys):
    away_ = put(tmp_path / "away" / "a.pdf", GIZMOS).parent
    (lit(old) / "sources" / "linked").symlink_to(away_)
    put(lit(old) / "sources" / "odd\nname.pdf", LOOSE)
    (lit(old) / "searches").mkdir()
    (lit(old) / "searches" / "elsewhere").symlink_to(away_)
    code, out, _ = said(old, capsys, "collect")
    assert code == 0 and "  sources/linked: a link, and lit's collection reads nothing through a link\n" in out
    assert "  sources/odd\\nname.pdf: the index can't hold its name: rename it\n" in out
    assert "collect: notes/lit/searches/elsewhere: left as it is: a link" in out
    assert not coll.path(GIZMOS).exists() and not coll.path(LOOSE).exists()
    clock.on(days=2)
    code, out, _ = go(old, capsys)
    assert code == 0 and "collect: notes/lit/: deleted 2 files" in out
    assert "  1 file: a link, and lit's collection reads nothing through a link: sources/linked\n" in out
    assert "  1 file: the index can't hold its name: rename it: sources/odd\\nname.pdf\n" in out
    assert (lit(old) / "sources" / "odd\nname.pdf").is_file() and (away_ / "a.pdf").is_file()


def test_a_file_whose_name_the_collection_has_with_other_bytes_stays(old, coll, clock, capsys):
    put(coll.path(REPORT), b"%PDF-1.4 other bytes under the report's name")
    code, out, _ = said(old, capsys, "collect")
    assert code == 0 and "  sources/report.pdf: lit's collection has another file under its name" in out
    clock.on(days=2)
    assert go(old, capsys)[0] == 0 and names(old) == ["sources/report.pdf"]


# -- what stops the commands -------------------------------------------------------------------------------------------

def test_a_file_that_has_another_computers_bytes_under_this_computers_name_stays(p, coll, clock, tmp_path, capsys):
    """This computer stored smith2019's file; another computer stored a better one under that name; the user then saved
    the better one over this computer's file. Its bytes changed since this computer saved it: it stays, as `check`
    says, whatever row of another computer's names those bytes (review finding F3)."""
    b = clone(p, tmp_path / "b" / "proj")
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0
    coll.put(p, "pdfs/smith2019.pdf")
    coll.computer("host-b")
    assert add(b, BETTER, "--key", "smith2019") == 0
    git(b, "add", "-A")
    git(b, "commit", "-q", "-m", "b")
    coll.computer("host-a")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "a")
    git(p, "pull", "-q", "--no-rebase", "--no-edit", str(b), "main")
    put(lit(p) / "pdfs" / "smith2019.pdf", BETTER)
    clock.on(days=2)
    code, out, err = go(p, capsys)
    assert code == 0 and (lit(p) / "pdfs" / "smith2019.pdf").read_bytes() == BETTER
    assert "1 file: its bytes changed since it was saved; if that is right, `add` it again: pdfs/smith2019.pdf" in out
    assert collected(p) == {"pdfs/smith2019.pdf": False}


def test_restore_tells_two_files_of_one_name_apart(ready, coll, tmp_path, capsys):
    """Two lines of this computer's record give one name to two files, both only in the collection: lit copies one
    back and refuses the other, and each answer is read as that file's (review finding F3)."""
    assert go(ready, capsys)[0] == 0
    line = {"sha256": sha(BETTER), "name": "notes/lit/pdfs/smith2019.pdf", "path": str(put(tmp_path / "b.pdf", BETTER))}
    coll.lit("collection", "put", "--stdin", "--project-dir", ready, "--json", text=json.dumps(line))
    lib = Library(ready)
    with lib.writing():
        lib.log(new_row(file="pdfs/smith2019.pdf", key="smith2019", sha256=sha(BETTER), origin="user",
                        saved="2026-12-31"), collected=True)
    code, out, _ = said(ready, capsys, "restore")
    back = (lit(ready) / "pdfs" / "smith2019.pdf").read_bytes()
    other = BETTER if back == WIDGETS else WIDGETS
    assert code == 1 and "restore: notes/lit/: 2 files copied back; not copied:\n" in out, out
    assert f"  pdfs/smith2019.pdf ({sha(other)}): there is another file with that name, and lit writes over none" in out
    assert library(ready) == {"pdfs/smith2019.pdf": back, "sources/report.pdf": REPORT}


def test_in_a_linked_worktree_each_command_stops_and_names_the_main_checkout(ready, coll, capsys):
    wt = linked(ready)
    for command in (["collect"], ["collect", "--delete", "--yes"], ["restore"]):
        code, _, err = said(wt, capsys, *command)
        assert code == 2 and f"run `sources.py {command[0]}" in err and str(ready) in err, command
    assert len(names(ready)) == 2


@pytest.mark.parametrize("how", ["no lit", "old lit", "unset", "unreachable", "out", "undeclared"])
def test_without_a_collection_that_the_project_uses_collect_writes_nothing(old, coll, clock, monkeypatch, capsys, how):
    assert said(old, capsys, "collect")[0] == 0
    clock.on(days=2)
    away(coll, how, old, monkeypatch)
    before = (library(old), record(old), stored(coll))
    for command in (["collect"], ["collect", "--delete"], ["collect", "--delete", "--yes"]):
        code, out, err = said(old, capsys, *command)
        assert code == 2 and "can't run: " in err and out == "", command
        assert ("lit 0.8.0 or later" in err) == (how in ("no lit", "old lit")), err
    assert (library(old), record(old), stored(coll)) == before


def stored(coll) -> dict:
    """The files of the collection, its index aside, where lit itself writes that a project went out."""
    return {k: v for k, v in coll.snapshot().items() if not k.startswith("index/")}


@pytest.mark.parametrize("command", ["path", "put"])
@pytest.mark.parametrize("then", ["echo 'lit: it is broken' >&2; exit 2", "echo '[]'; exit 0", "echo '{'; exit 0"])
def test_trouble_with_lit_stops_collect_before_any_write_or_deletion(ready, coll, capsys, command, then):
    from test_sources_storing import only_for
    only_for(coll, command, then)
    before = (library(ready), record(ready))
    code, _, err = go(ready, capsys)
    assert code == 2 and "lit" in err and (library(ready), record(ready)) == before


# -- the runs: through lit ---------------------------------------------------------------------------------------------

@pytest.fixture
def with_run(ready, coll, clock, capsys):
    """A lit run whose W0001's file is in its pdfs/ and in the collection, for two days."""
    run_ = coll.run(ready, PAPER, keep=True)
    clock.on(days=2)
    return run_


def test_the_runs_old_copies_go_through_lit(ready, with_run, coll, capsys):
    code, out, err = said(ready, capsys, "collect", "--delete")
    assert code == 0 and f"collect: {with_run}: 1 PDF ({len(PAPER)} bytes) can be deleted\n" in out
    assert (with_run / "pdfs" / "W0001.pdf").is_file()
    code, out, err = go(ready, capsys)
    assert code == 0 and f"collect: {with_run}: deleted 1 PDF ({len(PAPER)} bytes)\n" in out, (out, err)
    assert not (with_run / "pdfs" / "W0001.pdf").exists() and names(ready) == []
    assert f"collection collect {with_run} --delete --yes" in coll.calls


def test_a_run_that_another_command_uses_is_skipped_and_named(ready, with_run, coll, capsys):
    with (with_run / ".lit.lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        code, out, _ = go(ready, capsys)
    assert code == 0 and f"collect: {with_run}: no PDF was deleted: " in out
    assert (with_run / "pdfs" / "W0001.pdf").is_file() and names(ready) == []


def test_when_lit_stops_on_a_run_no_file_of_the_library_is_deleted(ready, with_run, coll, capsys):
    (with_run / "pdfs" / "W0002.pdf").symlink_to(coll.root / "w1.pdf")
    code, out, err = go(ready, capsys)
    assert code == 2 and "left as it is" in out and "no file of the library was looked at for deletion" in err
    assert len(names(ready)) == 2 and (with_run / "pdfs" / "W0001.pdf").is_file()


def test_a_file_of_a_run_that_changes_while_lit_reads_it_stops_collect(ready, with_run, coll, capsys):
    from test_sources_storing import only_for
    only_for(coll, "collect", "echo 'lit: it changed while lit read it' >&2; exit 1")
    code, _, err = go(ready, capsys)
    assert code == 1 and "lit stopped on a run: a file changed while it was read" in err and len(names(ready)) == 2


@pytest.mark.parametrize("box", [True, False])
def test_the_count_says_when_the_project_is_in_a_dropbox_folder(coll, clock, tmp_path, capsys, box):
    p = project(tmp_path / ("Dropbox" if box else "work") / "proj")
    declare(p)
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0 and said(p, capsys, "collect")[0] == 0
    clock.on(days=2)
    out = said(p, capsys, "collect", "--delete")[1]
    assert ("deleted here goes on every computer, and for everyone who shares the folder" in out) == box
    assert names(p) == ["pdfs/smith2019.pdf"]


# -- restore (§5.3, §8 point 9) ----------------------------------------------------------------------------------------

def everything(p) -> dict[str, bytes]:
    """The PDFs of the project's folders: the library's and the runs'."""
    found = {f.relative_to(p).as_posix(): f.read_bytes() for f in lit(p).rglob("*")
             if f.is_file() and f.suffix in (".pdf", ".html") and "rejected" not in f.parts}
    return dict(sorted(found.items()))


def test_restore_brings_back_the_same_bytes_under_the_same_names(ready, with_run, coll, capsys):
    before = everything(ready)
    assert go(ready, capsys)[0] == 0 and everything(ready) != before
    code, out, err = said(ready, capsys, "restore")
    assert (code, err) == (0, "") and "restore: notes/lit/: 2 files copied back\n" in out
    assert everything(ready) == before and not source_collection.has_collected(_read(ready))
    assert said(ready, capsys, "restore")[1].startswith("restore: notes/lit/: 0 files copied back, 2 there already")


def _read(p) -> Library:
    lib = Library(p)
    lib.read_record()
    return lib


def _blocked(p, coll, tmp_path) -> None:
    """A clone declared out, which tells the collection; this checkout's `in` is older."""
    q = clone(p, tmp_path / "q" / "proj")
    declare(q, "out")
    coll.lit("collection", "path", "--project-dir", q, "--json")


@pytest.mark.parametrize("state", ["out", "undeclared", "blocked"])
def test_restore_works_for_a_project_that_doesn_t_use_the_collection(ready, with_run, coll, tmp_path, monkeypatch,
                                                                     capsys, state):
    before = everything(ready)
    assert go(ready, capsys)[0] == 0
    if state == "blocked":
        _blocked(ready, coll, tmp_path)
    else:
        away(coll, state, ready, monkeypatch)
    assert said(ready, capsys, "collect")[0] == 2                                  # it doesn't use the collection
    code, out, err = said(ready, capsys, "restore")
    assert code == 0, (out, err)
    assert everything(ready) == before


@pytest.mark.parametrize("how", ["no lit", "old lit", "unset", "unreachable"])
def test_restore_says_why_it_can_t_run(ready, coll, monkeypatch, capsys, how):
    assert go(ready, capsys)[0] == 0
    away(coll, how, ready, monkeypatch)
    lines = record(ready)
    code, out, err = said(ready, capsys, "restore")
    assert code == 2 and "restore can't run: " in err and names(ready) == [] and record(ready) == lines


def test_restore_never_writes_over_another_file(ready, coll, capsys):
    assert go(ready, capsys)[0] == 0
    put(lit(ready) / "pdfs" / "smith2019.pdf", GIZMOS)
    code, out, _ = said(ready, capsys, "restore")
    assert code == 1 and "  pdfs/smith2019.pdf: there is another file with that name, and lit writes over none" in out
    assert library(ready) == {"pdfs/smith2019.pdf": GIZMOS, "sources/report.pdf": REPORT}
    assert collected(ready) == {"pdfs/smith2019.pdf": True, "sources/report.pdf": False}


def test_restore_all_brings_back_the_files_that_only_other_computers_rows_name(ready, coll, tmp_path, capsys):
    assert go(ready, capsys)[0] == 0
    b = clone(ready, tmp_path / "b" / "proj")
    coll.computer("host-b")
    assert said(b, capsys, "restore")[1].startswith("restore: notes/lit/: 0 files copied back\n")
    assert names(b) == []
    code, out, _ = said(b, capsys, "restore", "--all")
    assert code == 0 and library(b) == {"pdfs/smith2019.pdf": WIDGETS, "sources/report.pdf": REPORT}


def test_restore_in_a_fresh_clone_says_what_only_other_computers_rows_name(p, coll, tmp_path, capsys):
    """The clone's record is empty, so restore copies none of the files that are only in the collection; it says how
    many it left out and that --all copies them, and exits 1 (review finding F4)."""
    assert add(p, WIDGETS, "--key", "smith2019") == 0 and add(p, REPORT, "--name", "report") == 0
    fresh = clone(p, tmp_path / "again" / "proj")
    code, out, err = said(fresh, capsys, "restore")
    assert code == 1 and names(fresh) == [] and out.startswith("restore: notes/lit/: 0 files copied back\n")
    assert "2 files that only other computers' rows name were left out: `sources.py restore --all` copies them" in out
    assert said(fresh, capsys, "restore", "--all")[0] == 0
    code, out, _ = said(fresh, capsys, "restore")
    assert code == 0 and "left out" not in out and library(fresh) == {"pdfs/smith2019.pdf": WIDGETS,
                                                                       "sources/report.pdf": REPORT}



@pytest.mark.parametrize("case", ["a loss settled here", "a file that stays out"])
def test_restore_counts_no_file_that_it_must_not_or_can_not_copy(p, coll, tmp_path, capsys, case):
    """A loss that this computer settled with `none`, whose bytes another project stored later; and a file that stays
    out of the collection, which the collection lacks: restore doesn't count either as one that --all copies, and
    --all copies neither: the first is no file to copy back, and of the second it says that the collection lacks it
    (re-check of F4)."""
    if case == "a loss settled here":
        assert add_here(p, WIDGETS, "--key", "smith2019") == 0
        (lit(p) / "pdfs" / "smith2019.pdf").unlink()
        assert run(p, "none", "pdfs/smith2019.pdf", "--why", "gone for good") == 0
        q = project(tmp_path / "third").rename(tmp_path / "third" / "widget-survey")
        git(q, "commit", "-q", "--amend", "-m", "the widget survey's first commit")
        declare(q)
        assert add(q, WIDGETS, "--key", "smith2019") == 0 and coll.path(WIDGETS).is_file()
        at = p
    else:
        assert run(p, "add", other(tmp_path, "out", REPORT), "--name", "report") == 0
        at = clone(p, tmp_path / "again" / "proj")
    code, out, _ = said(at, capsys, "restore")
    assert code == 0 and "left out" not in out, out
    code, out, _ = said(at, capsys, "restore", "--all")
    assert (code, out) == ((0, "restore: notes/lit/: 0 files copied back\n") if case == "a loss settled here" else
                           (1, "restore: notes/lit/: 0 files copied back; not copied:\n"
                               "  sources/report.pdf: not in the collection\n"))
    assert names(at) == []

def test_restore_all_leaves_a_name_that_this_computers_own_file_has(ready, coll, tmp_path, capsys):
    assert go(ready, capsys)[0] == 0
    b = clone(ready, tmp_path / "b" / "proj")
    coll.computer("host-b")
    put(lit(b) / "sources" / "report.pdf", GIZMOS)
    lib = Library(b)
    with lib.writing():
        lib.log(new_row(file="sources/report.pdf", sha256=sha(GIZMOS), origin="user", saved="2026-12-31"))
    code, out, _ = said(b, capsys, "restore", "--all")
    assert code == 1 and "  sources/report.pdf: this computer's own file has that name\n" in out
    assert library(b) == {"pdfs/smith2019.pdf": WIDGETS, "sources/report.pdf": GIZMOS}


def test_restore_refuses_a_library_folder_that_is_a_link(ready, coll, tmp_path, capsys):
    assert go(ready, capsys)[0] == 0
    shutil.move(lit(ready) / "sources", tmp_path / "moved")
    (lit(ready) / "sources").symlink_to(tmp_path / "moved")
    code, _, err = said(ready, capsys, "restore")
    assert code == 2 and "restore can't run: " in err and "is a link" in err
    assert not (tmp_path / "moved" / "report.pdf").exists()


def test_restore_names_a_run_that_another_command_uses(ready, with_run, coll, capsys):
    assert go(ready, capsys)[0] == 0
    with (with_run / ".lit.lock").open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        code, out, _ = said(ready, capsys, "restore")
    assert code == 1 and "run this again once it is done" in out and len(names(ready)) == 2
    assert not (with_run / "pdfs" / "W0001.pdf").exists()


def test_restore_all_leaves_a_name_with_two_files_of_two_other_computers(ready, coll, tmp_path, capsys):
    assert go(ready, capsys)[0] == 0
    b = clone(ready, tmp_path / "b" / "proj")
    coll.computer("host-b")
    assert add(b, GIZMOS, "--name", "report", "--anyway") == 0                # sources/report-2.pdf: no clash here
    rows_ = (lit(b) / "sources.csv").read_text()
    path = lit(b) / "sources.csv"
    path.write_text(rows_.replace("sources/report-2.pdf", "sources/report.pdf"))
    c = clone(b, tmp_path / "c" / "proj")
    coll.computer("host-c")
    code, out, _ = said(c, capsys, "restore", "--all")
    assert code == 1 and "  sources/report.pdf: the name of two files of two computers: " in out
    assert sha(REPORT) in out and sha(GIZMOS) in out and library(c) == {"pdfs/smith2019.pdf": WIDGETS}


def test_nothing_of_the_collection_is_changed_or_removed(ready, with_run, coll, capsys):
    before = {k: v for k, v in coll.snapshot().items() if k.startswith("files/")}
    assert go(ready, capsys)[0] == 0 and said(ready, capsys, "restore")[0] == 0
    after = {k: v for k, v in coll.snapshot().items() if k.startswith("files/")}
    assert after == before
