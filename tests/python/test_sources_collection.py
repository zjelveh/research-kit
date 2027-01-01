"""A project whose PDFs are in lit's collection (collection wiring spec §4.1, §4.2, §4.4): what `sources.py` reads
there, and what it says when it can't. The lit is this checkout's, in a process of its own; the collection is a scratch
folder."""
import ast
import csv
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import check_bib
import hook_rules
import source_collection
import source_library
import source_refs
import sources
from build_fixture import git, write
from kitlib import KitError
from shared_kit import LIT, Collection, add, add_here, clone, declare
from source_library import Library
from sources_kit import (GIZMOS, WIDGETS, Claude, all_rows, html, ids, linked, names, pdf, project, put, reasons,
                         record, rows, run, sha)

SCRIPTS = Path(sources.__file__).resolve().parent
BETTER = pdf("Widgets in Small Towns: A Field Study", "the published version")
REPORT = pdf("The widget report of an invented town")
AS_ROOT = os.geteuid() == 0
AWAY = "gone from lit's collection, or not synced back yet"


@pytest.fixture
def coll(tmp_path, monkeypatch):
    return Collection(tmp_path, monkeypatch)


@pytest.fixture
def p(tmp_path, coll):
    out = project(tmp_path / "proj")
    declare(out)
    return out


@pytest.fixture
def moved(p, coll):
    """smith2019's file and a report, only in the collection."""
    assert add(p, WIDGETS, "--key", "smith2019") == 0 and add(p, REPORT, "--name", "report") == 0
    coll.move(p, "pdfs/smith2019.pdf", "sources/report.pdf")
    return p


def lit(p):
    return p / "notes" / "lit"


def said(p, capsys, *command):
    """(exit, output, errors) of a command."""
    capsys.readouterr()
    code = run(p, *command)
    out = capsys.readouterr()
    return code, out.out, out.err


def shelf(p):
    lib = Library(p)
    lib.read_record()
    lib.read_index(save=False)
    return source_refs.Shelf(lib)


def away(coll, how, p, monkeypatch):
    """The ways in which a project's files in the collection can't be asked for."""
    if how == "unreachable":
        coll.folder.rename(coll.folder.with_name("unmounted"))
    elif how in ("out", "undeclared"):
        (p / "lit.toml").unlink() if how == "undeclared" else declare(p, "out")
    elif how == "no lit":
        monkeypatch.setenv("LIT_HOME", str(coll.root / "nowhere"))
    elif how == "old lit":
        coll.version("0.7.4")
    elif how == "unset":
        coll.set(None)


AWAYS = ("unreachable", "out", "undeclared", "no lit", "old lit", "unset")


# -- asking lit --------------------------------------------------------------------------------------------------------

def test_lit_is_asked_once_a_command_and_only_when_a_file_is_not_in_the_folders(p, coll, capsys):
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0
    for command in (["needs"], ["index"], ["check", "smith2019"], ["none", "roe2001", "--why", "a book"], ["path"]):
        assert coll.started(p, *command) == 0, command
    coll.move(p, "pdfs/smith2019.pdf")
    for command in (["needs"], ["index"], ["check"], ["check", "smith2019"], ["none", "act1998", "--why", "a book"],
                    ["path", "smith2019"]):
        assert coll.started(p, *command) == 1, command
    assert coll.started(p, "add", put(p.parent / "r.pdf", REPORT), "--name", "report") == 3
    assert [c.split()[1] for c in coll.calls[-3:]] == ["path", "put", "extract"]
    assert all(c == f"collection path --stdin --project-dir {p} --json" for c in coll.calls if " path " in c)


@pytest.mark.parametrize("how", ["no lit", "old lit"])
def test_without_a_lit_that_knows_the_collection_the_kit_works_in_the_folders(tmp_path, monkeypatch, capsys, how):
    coll = Collection(tmp_path, monkeypatch)
    p = project(tmp_path / "proj")
    away(coll, how, p, monkeypatch)
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    code, out, err = said(p, capsys, "check")
    assert code == 1 and "lost (1): " in out and err == "" and coll.calls == []       # no word of lit
    declare(p)
    code, out, err = said(p, capsys, "check")
    assert "lost (1): " in out and err.count("lit 0.8.0 is needed") == 1 and coll.calls == []
    assert ("lit isn't found" if how == "no lit" else "lit 0.7.4") in err


def test_a_file_that_lit_read_just_now_is_not_read_again(moved, coll, monkeypatch, capsys):
    read, sha256 = [], source_library.sha256
    monkeypatch.setattr(source_library, "sha256", lambda path: read.append(Path(path)) or sha256(path))
    for command in (["check"], ["path"], ["index"]):
        assert run(moved, *command) in (0, 1)
    assert [x for x in read if x.is_relative_to(coll.folder)] == []


def test_lit_is_asked_after_the_rows_were_read(moved, coll):
    lib = Library(moved)
    assert lib.files() == {}                                                    # no row and no record yet
    lib.read_record()
    lib.read_index(save=False)
    assert set(lib.files()) == {"pdfs/smith2019.pdf", "sources/report.pdf"}


def test_the_version_of_lit_is_read_through_one_function(moved, coll, monkeypatch, capsys):
    monkeypatch.setattr(source_collection, "version", lambda lit: "0.10.0")
    assert said(moved, capsys, "check", "smith2019")[0] == 0
    monkeypatch.setattr(source_collection, "version", lambda lit: "unknown")
    assert said(moved, capsys, "check", "smith2019")[0] == 1
    (moved / "lit.toml").unlink()                                        # the record says it alone: it has such files
    assert "lit 0.8.0 is needed" in said(moved, capsys, "check", "smith2019")[2]


@pytest.mark.parametrize("trouble", ["exit 2", "no answer in time", "no JSON", "another shape", "a file left out"])
def test_trouble_with_lit_is_an_error_and_never_no_collection(moved, coll, monkeypatch, capsys, trouble):
    good = {"project": {"state": "in", "name": "x", "why": "", "collection": str(coll.folder)}, "files": {}}
    if trouble == "exit 2":
        coll.answers("", 2, "lit: the settings are damaged")
    elif trouble == "no answer in time":
        coll.launcher("exec sleep 30")
        monkeypatch.setattr(source_collection, "WAIT_S", 0.3)
    else:
        coll.answers({"no JSON": "not JSON", "another shape": "[1]", "a file left out": json.dumps(good)}[trouble])
    before = (record(moved), all_rows(moved))
    for command in (["check"], ["check", "smith2019"], ["needs"], ["path"], ["index"],
                    ["none", "smith2019", "--why", "gone"], ["add", put(moved.parent / "b.pdf", BETTER), "--key",
                                                             "smith2019"]):
        code, out, err = said(moved, capsys, *command)
        assert code == 2 and "lost" not in out + err and err.startswith("sources: ERROR: "), command
        assert ("the settings are damaged" if trouble == "exit 2" else "lit") in err
    assert (record(moved), all_rows(moved)) == before and names(moved) == []


def test_a_damaged_sha_in_a_row_is_not_asked_for(moved, coll, capsys):
    text = (lit(moved) / "sources.csv").read_text()
    (lit(moved) / "sources.csv").write_text(text + "sources/x.pdf,,,,web,2026-01-01,5,ABC,\n")
    code, out, err = said(moved, capsys, "check", "smith2019")
    assert (code, err) == (0, "")


def test_what_lit_says_on_its_error_output_is_passed_on(moved, coll, capsys):
    coll.launcher(f'echo "lit: a disk without a mode" >&2\nexec "$LIT_PYTHON" -I "{coll.home}/start.py" "$@"')
    code, out, err = said(moved, capsys, "check", "smith2019")
    assert code == 0 and "lit: a disk without a mode" in err


def test_the_launcher_of_this_checkout_answers_too(moved, coll, monkeypatch, capsys):
    """Without the tests' own start.py: the collection is in a temporary folder then, which lit doesn't use."""
    monkeypatch.setenv("LIT_HOME", str(LIT))
    monkeypatch.setattr(source_collection, "version", lambda lit: "0.8.0")
    code, out, err = said(moved, capsys, "check", "smith2019")
    assert code == 1 and "temporary folder" in out and "lost" not in out


# -- in the collection -------------------------------------------------------------------------------------------------

def test_a_paper_only_in_the_collection_counts_as_stored(moved, coll, capsys):
    before = coll.snapshot()
    assert said(moved, capsys, "check", "smith2019")[:2] == (0, "smith2019: pdfs/smith2019.pdf, in lit's collection\n")
    code, out, _ = said(moved, capsys, "check")
    assert "lost" not in out and "smith2019" not in out and "report" not in out and "no stored copy (2)" in out
    assert said(moved, capsys, "needs")[0] == 0
    assert "smith2019" not in (lit(moved) / "inbox" / "needs_download.md").read_text()
    code, out, err = said(moved, capsys, "none", "smith2019", "--why", "x")
    assert code == 1 and "smith2019 has a copy, pdfs/smith2019.pdf" in err
    code, out, err = said(moved, capsys, "none", "sources/report.pdf", "--why", "x")
    assert code == 1 and "is there" in err and "lit's collection" in err
    put(lit(moved) / "inbox" / "again.pdf", REPORT)
    assert "waiting in the inbox" not in said(moved, capsys, "check")[1]
    assert coll.snapshot() == before and names(moved) == []


def test_ok_counts_the_files_in_the_collection(p, coll, tmp_path, capsys):
    for data, key, name in ((WIDGETS, "smith2019", "w.pdf"), (GIZMOS, "roe2001", "g.pdf"),
                            (html("The Town Widgets Act"), "act1998", "a.html")):
        assert add(p, data, "--key", key, name=name) == 0
    coll.move(p, "pdfs/smith2019.pdf", "pdfs/roe2001.pdf")
    assert said(p, capsys, "check")[:2] == (0, "ok: 3 references have a stored copy or a reason; 3 files in the "
                                               "library, 2 of them only in lit's collection\n")


def test_another_file_for_a_key_whose_copy_is_in_the_collection_is_refused(moved, coll, capsys):
    before = (coll.snapshot(), record(moved), all_rows(moved))
    code, _, err = said(moved, capsys, "add", put(moved.parent / "b.pdf", BETTER), "--key", "smith2019")
    assert code == 1 and "smith2019 has a file already" in err and "lit's collection" in err and "--replace" in err
    assert (coll.snapshot(), record(moved), all_rows(moved)) == before and names(moved) == []


def test_a_replace_that_is_refused_has_set_no_file_aside(p, coll, capsys):
    """Two files of one key, one in the folder and one that isn't synced here: the first stays where it is too."""
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    put(lit(p) / "pdfs" / "smith2019-2.pdf", GIZMOS)
    assert run(p, "index") == 0 and rows(p)["pdfs/smith2019-2.pdf"]["key"] == "smith2019"
    coll.later(WIDGETS)
    coll.computer("host-b")                                # one that hasn't had it from the collection yet
    before = (record(p), all_rows(p), names(p))
    code, _, err = said(p, capsys, "add", put(p.parent / "b.pdf", BETTER), "--key", "smith2019", "--replace")
    assert code == 1 and "not synced here yet" in err and (record(p), all_rows(p), names(p)) == before


def test_a_file_in_the_collection_takes_the_place_of_another_one(moved, coll, capsys):
    assert add_here(moved, GIZMOS, "--key", "roe2001", "--anyway") == 0
    code, out, _ = said(moved, capsys, "add", put(moved.parent / "r.pdf", REPORT), "--key", "roe2001", "--replace",
                        "--anyway")
    assert code == 0 and "sources/report.pdf is now notes/lit/pdfs/roe2001.pdf" in out
    assert names(moved) == ["pdfs/roe2001--old-1.pdf"] and rows(moved)["pdfs/roe2001.pdf"]["sha256"] == sha(REPORT)


def test_the_same_bytes_again_are_stored_already_and_a_download_goes(moved, coll, capsys):
    before = coll.snapshot()
    download = put(lit(moved) / "inbox" / ".web-w.pdf", WIDGETS)
    code, out, _ = said(moved, capsys, "add", download, "--key", "smith2019", "--url", "https://example.org/w.pdf")
    assert code == 0 and "stored already, as notes/lit/pdfs/smith2019.pdf (only in lit's collection)" in out
    assert not download.exists() and names(moved) == [] and coll.snapshot() == before
    assert rows(moved)["pdfs/smith2019.pdf"]["url"] == "https://example.org/w.pdf"
    assert record(moved)[-1]["collected"] is True                     # as the line before it said
    report = put(moved.parent / "r.pdf", REPORT)
    assert said(moved, capsys, "add", report, "--name", "report")[0] == 0 and names(moved) == [] and report.is_file()
    coll.folder.rename(coll.folder.with_name("unmounted"))
    assert "lost" not in said(moved, capsys, "check")[1]


def test_a_new_file_never_takes_the_name_of_one_in_the_collection(moved, coll):
    assert add(moved, GIZMOS, "--name", "report") == 0
    assert rows(moved)["sources/report-2.pdf"]["sha256"] == sha(GIZMOS) and names(moved) == []


def test_index_adds_the_row_of_a_file_in_the_collection_and_no_line_for_another_computers(moved, coll, tmp_path,
                                                                                         capsys):
    mine = all_rows(moved)
    (lit(moved) / "sources.csv").unlink()                               # as on a branch from before
    assert "sources/report.pdf: its row isn't in this index" in said(moved, capsys, "check")[1]
    assert said(moved, capsys, "index")[0] == 0
    assert [(r["file"], r["sha256"], r["bytes"]) for r in all_rows(moved)] == \
        [(r["file"], r["sha256"], r["bytes"]) for r in mine]
    lines = len(record(moved))
    assert run(moved, "index") == 0 and len(record(moved)) == lines
    b = clone(moved, tmp_path / "b" / "proj")
    coll.computer("host-b")
    assert said(b, capsys, "index")[0] == 0 and record(b) == [] and all_rows(b) == all_rows(moved)


def test_a_file_in_a_worktrees_own_folder_goes_once_the_collection_has_its_bytes(moved, coll, capsys):
    wt = linked(moved)
    mine = put(lit(wt) / "sources" / "again.pdf", REPORT)
    before = coll.snapshot()
    code, out, _ = said(wt, capsys, "index")
    assert code == 0 and not mine.exists() and "in lit's collection already, as sources/report.pdf" in out
    assert coll.snapshot() == before and names(moved) == []
    assert coll.calls[-1].endswith(f"--project-dir {moved} --json")                 # the main checkout's folder


def test_strays_leave_out_what_the_collection_has(p, coll, tmp_path, monkeypatch, capsys):
    big = pdf("A long invented report", pad=40000)
    assert add(p, big, "--name", "long") == 0
    coll.move(p, "sources/long.pdf")
    claude = Claude(tmp_path, monkeypatch)
    put(claude.scratch(p) / "copy.pdf", big)
    code, out, _ = said(p, capsys, "strays")
    assert code == 0 and "1 in the project" in out
    (lit(p) / "sources.csv").write_text("damaged\nfile\n")
    assert said(p, capsys, "strays")[0] == 2                                        # it can't tell now
    (p / "lit.toml").unlink()
    assert said(p, capsys, "strays")[0] == 1                                        # as without a collection


# -- a row of another computer -----------------------------------------------------------------------------------------

@pytest.fixture
def second(moved, coll, tmp_path):
    """The project on a second computer, which has the rows and a synced collection, and no file or record."""
    b = clone(moved, tmp_path / "b" / "proj")
    coll.computer("host-b")
    return b


def test_another_computers_file_is_read_from_the_collection(second, coll, capsys):
    assert said(second, capsys, "check", "smith2019")[:2] == (0, "smith2019: pdfs/smith2019.pdf, in lit's "
                                                                 "collection\n")
    code, out, _ = said(second, capsys, "check")
    assert "on another computer" not in out and "lost" not in out
    code, out, _ = said(second, capsys, "path", "smith2019", "sources/report.pdf", "notes/lit/sources/report.pdf")
    assert code == 0 and out == (f"smith2019: {coll.path(WIDGETS)}\nsources/report.pdf: {coll.path(REPORT)}\n"
                                 f"notes/lit/sources/report.pdf: {coll.path(REPORT)}\n")
    code, _, err = said(second, capsys, "add", put(second.parent / "b.pdf", BETTER), "--key", "smith2019")
    assert code == 1 and "smith2019 has a file already" in err


def test_a_file_that_is_arriving_is_said_to_be_on_its_way(second, coll, capsys):
    away = coll.later(WIDGETS)
    day = json.loads(next((coll.folder / "index").glob("*.jsonl")).read_text().splitlines()[0])["time"][:10]
    assert said(second, capsys, "check", "smith2019")[:2] == (
        0, f"smith2019: pdfs/smith2019.pdf, in lit's collection since {day}, not synced here yet\n")
    code, out, _ = said(second, capsys, "check")
    assert f"  pdfs/smith2019.pdf (since {day})\n" in out and "lost" not in out and "smith2019 (cited)" not in out
    assert said(second, capsys, "needs")[0] == 0
    assert "smith2019" not in (lit(second) / "inbox" / "needs_download.md").read_text()
    code, _, err = said(second, capsys, "none", "smith2019", "--why", "x")
    assert code == 1 and "smith2019 has a copy, pdfs/smith2019.pdf" in err
    code, _, err = said(second, capsys, "path", "smith2019")
    assert code == 1
    code, _, err = said(second, capsys, "add", put(second.parent / "b.pdf", BETTER), "--key", "smith2019")
    assert code == 1 and "smith2019 has a file already" in err and "not synced here yet" in err
    code, _, err = said(second, capsys, "add", put(second.parent / "b.pdf", BETTER), "--key", "smith2019", "--replace")
    assert code == 1 and "not synced here yet" in err and names(second) == []
    assert add(second, WIDGETS, "--key", "smith2019") == 0 and names(second) == []         # its bytes are there now
    away.rename(coll.path(WIDGETS))
    assert said(second, capsys, "check", "smith2019")[1] == "smith2019: pdfs/smith2019.pdf, in lit's collection\n"


def test_a_file_arriving_for_over_a_week_is_one_to_look_at(second, coll, capsys):
    coll.later(WIDGETS)
    for key in ("roe2001", "act1998"):
        assert run(second, "none", key, "--why", "a book") == 0
    code, out, _ = said(second, capsys, "check")
    assert code == 0 and "ok: " in out                                             # on its way is no error
    index = next((coll.folder / "index").glob("*.jsonl"))
    lines = [json.loads(x) for x in index.read_text().splitlines()]
    index.write_text("".join(json.dumps({**x, "time": "2020-01-02T10:00:00.000+00:00"}) + "\n" for x in lines))
    code, out, _ = said(second, capsys, "check")
    assert code == 1 and "not synced here for over 7 days (1)" in out and "pdfs/smith2019.pdf (since 2020-01-02)" in out


# -- gone, and what couldn't be asked ----------------------------------------------------------------------------------

def test_a_file_gone_from_the_collection_is_listed_with_the_lost_ones(moved, coll, capsys):
    coll.path(WIDGETS).unlink()
    code, out, _ = said(moved, capsys, "check")
    assert code == 1 and "lost (1): " in out and f"  pdfs/smith2019.pdf: {AWAY}" in out
    assert said(moved, capsys, "check", "smith2019")[:2] == (1, f"smith2019: pdfs/smith2019.pdf is {AWAY}\n")
    assert said(moved, capsys, "none", "pdfs/smith2019.pdf", "--why", "gone for good")[0] == 0
    assert reasons(moved) == [("smith2019", "pdfs/smith2019.pdf", sha(WIDGETS), "gone for good")]
    assert "lost" not in said(moved, capsys, "check")[1].replace("lost file settled", "")


def test_a_file_gone_from_both_places_is_said_to_be_gone_from_the_collection(p, coll, capsys):
    """The record doesn't say that it was there; lit's index does."""
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0
    coll.put(p, "pdfs/smith2019.pdf")
    for path in (lit(p) / "pdfs" / "smith2019.pdf", coll.path(WIDGETS)):
        path.unlink()
    assert said(p, capsys, "check", "smith2019")[1] == f"smith2019: pdfs/smith2019.pdf is {AWAY}\n"


def test_a_lost_file_is_said_to_have_the_link_of_one_in_the_collection(p, coll, capsys):
    url = ("--url", "https://www.example.org/town.pdf")
    assert add(p, REPORT, "--name", "report", *url) == 0 and add_here(p, GIZMOS, "--name", "old", *url) == 0
    coll.move(p, "sources/report.pdf")
    (lit(p) / "sources" / "old.pdf").unlink()
    out = said(p, capsys, "check")[1]
    assert "  sources/old.pdf: gone from " in out and "; sources/report.pdf came from the same link" in out


def test_a_gone_file_whose_key_has_a_newer_one_reads_as_replaced(moved, coll, capsys):
    coll.path(WIDGETS).unlink()
    assert add(moved, BETTER, "--key", "smith2019") == 0 and "pdfs/smith2019-2.pdf" in rows(moved)
    out = said(moved, capsys, "check")[1]
    assert "pdfs/smith2019.pdf: replaced by pdfs/smith2019-2.pdf" in out and "lost (" not in out


def test_a_file_that_the_record_puts_in_the_collection_and_no_event_names_is_gone(moved, coll, capsys):
    """Dropbox was set up again, and hasn't brought the index back either."""
    coll.path(WIDGETS).unlink()
    for path in (coll.folder / "index").iterdir():
        path.unlink()
    assert AWAY in said(moved, capsys, "check", "smith2019")[1]


@pytest.mark.parametrize("how", AWAYS)
def test_a_file_that_couldnt_be_looked_for_is_never_lost_nor_downloaded_again(moved, coll, monkeypatch, capsys, how):
    before = record(moved)
    away(coll, how, moved, monkeypatch)
    why = {"unreachable": "can't be reached", "out": "is declared out", "undeclared": "hasn't declared",
           "no lit": "lit isn't found", "old lit": "lit 0.7.4", "unset": "no collection is set"}[how]
    code, out, _ = said(moved, capsys, "check", "smith2019")
    assert code == 1 and out.startswith("smith2019: pdfs/smith2019.pdf: can't be opened in lit's collection: ")
    assert why in out
    code, out, _ = said(moved, capsys, "check")
    assert code == 1 and "lost" not in out and "smith2019 (cited)" not in out
    assert "can't be opened in lit's collection (2)" in out and why in out
    code, out, _ = said(moved, capsys, "needs")
    assert code == 1 and "not checked: 1 reference" in out and why in out
    assert "smith2019" not in (lit(moved) / "inbox" / "needs_download.md").read_text()
    for name in ("smith2019", "pdfs/smith2019.pdf"):
        code, _, err = said(moved, capsys, "none", name, "--why", "x")
        assert code == 1 and "can't be opened in lit's collection" in err and why in err
    for more in ([], ["--replace"]):
        code, _, err = said(moved, capsys, "add", put(moved.parent / "b.pdf", BETTER), "--key", "smith2019", *more)
        if how in ("unreachable", "no lit", "old lit"):                 # no file is stored meanwhile
            assert code == 2 and "nothing was stored" in err and why in err
        else:
            assert code == 1 and "smith2019 has a file already" in err and why in err
    code, out, _ = said(moved, capsys, "path", "sources/report.pdf")
    assert code == 1 and why in out
    assert record(moved) == before and names(moved) == []


def test_a_missing_file_is_not_lost_while_the_collection_cannot_be_reached(p, coll, capsys):
    """The record doesn't say that it is in the collection: the user deleted the project's copy."""
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0
    coll.put(p, "pdfs/smith2019.pdf")
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    assert said(p, capsys, "check", "smith2019")[0] == 0
    coll.folder.rename(coll.folder.with_name("unmounted"))
    code, out, _ = said(p, capsys, "check")
    assert code == 1 and "lost" not in out and "can't be reached" in out


def test_a_full_check_never_says_ok_while_the_collection_cannot_be_reached(p, coll, capsys):
    for data, key, name in ((WIDGETS, "smith2019", "w.pdf"), (GIZMOS, "roe2001", "g.pdf"),
                            (html("The Town Widgets Act"), "act1998", "a.html")):
        assert add_here(p, data, "--key", key, name=name) == 0
    coll.put(p, "pdfs/smith2019.pdf", "pdfs/roe2001.pdf")
    assert said(p, capsys, "check")[0] == 0
    coll.folder.rename(coll.folder.with_name("unmounted"))
    code, out, _ = said(p, capsys, "check")
    assert code == 1 and "not checked: " in out and "can't be reached" in out and "ok: " not in out


@pytest.mark.skipif(AS_ROOT, reason="root reads any file")
def test_a_file_of_the_collection_that_cannot_be_read_is_named_with_the_reason(moved, coll, capsys):
    coll.path(WIDGETS).chmod(0)
    code, out, _ = said(moved, capsys, "check")
    coll.path(WIDGETS).chmod(0o444)
    assert code == 1 and "pdfs/smith2019.pdf: it is there, and can't be read here" in out
    assert "lost" not in out


def test_no_file_is_said_to_be_replaced_by_one_that_couldnt_be_looked_for(moved, coll, tmp_path, monkeypatch, capsys):
    """Two files of one key: the one in the folder is deleted, and the other is in the collection."""
    for name in ("pdfs/smith2019-2.pdf", "pdfs/smith2019-10.pdf", "pdfs/smith2019-3.pdf"):
        put(lit(moved) / name, pdf("Widgets in Small Towns: A Field Study", name))
    assert run(moved, "index") == 0
    coll.move(moved, "pdfs/smith2019-10.pdf")                     # by name before the two that are deleted now
    for n in (2, 3):
        (lit(moved) / "pdfs" / f"smith2019-{n}.pdf").unlink()
    assert "pdfs/smith2019-2.pdf: replaced by pdfs/smith2019-10.pdf" in said(moved, capsys, "check")[1]
    away(coll, "out", moved, monkeypatch)
    out = said(moved, capsys, "check")[1]
    assert "replaced by" not in out and "  pdfs/smith2019-2.pdf: gone from" in out


def test_a_file_on_its_way_is_not_said_to_be_replaced(moved, coll, capsys):
    """A second file of the key, in the folder, makes it neither replaced nor lost."""
    put(lit(moved) / "pdfs" / "smith2019-2.pdf", BETTER)
    assert run(moved, "index") == 0
    coll.later(WIDGETS)
    coll.computer("host-b")                                # one that hasn't had it from the collection yet
    out = said(moved, capsys, "check")[1]
    assert "  pdfs/smith2019.pdf (since " in out and "replaced by" not in out and "lost" not in out


def test_a_source_that_is_in_the_folder_too_is_read_there(p, coll, capsys):
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0
    coll.put(p, "pdfs/smith2019.pdf")
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {lit(p) / 'pdfs' / 'smith2019.pdf'}\n"
    put(lit(p) / "pdfs" / "smith2019.pdf", BETTER)                        # the user changed the file in the folder
    assert "its bytes changed" in said(p, capsys, "check", "smith2019")[1]
    assert said(p, capsys, "path", "pdfs/smith2019.pdf")[1].endswith(f"{lit(p) / 'pdfs' / 'smith2019.pdf'}\n")


def test_a_file_in_the_folder_is_not_counted_again_under_another_computers_name(p, coll, capsys):
    assert add_here(p, REPORT, "--name", "report") == 0
    coll.put(p, "sources/report.pdf")
    write_rows(p, [*all_rows(p), {**all_rows(p)[0], "file": "sources/town.pdf"}])
    for key in ("smith2019", "roe2001", "act1998"):
        assert run(p, "none", key, "--why", "a book") == 0
    assert said(p, capsys, "check")[1].endswith("; 1 files in the library\n")


def test_another_computers_file_is_read_there_also_after_this_one_replaced_its_own(moved, coll, capsys):
    """Both stored the same bytes under one name; here they were changed, and that was told."""
    put(lit(moved) / "pdfs" / "smith2019.pdf", BETTER)
    lib = Library(moved)
    with lib.writing():
        old = lib.known("pdfs/smith2019.pdf", sha(WIDGETS))
        new = {**old, "sha256": sha(BETTER), "bytes": str(len(BETTER))}
        lib.set_row(new)
        lib.log(new, replaces=[["pdfs/smith2019.pdf", sha(WIDGETS)]])
    assert {r["sha256"] for r in all_rows(moved)} >= {sha(WIDGETS), sha(BETTER)}
    assert said(moved, capsys, "path", "smith2019")[1] == f"smith2019: {lit(moved) / 'pdfs' / 'smith2019.pdf'}\n"
    out = said(moved, capsys, "path")[1]
    assert f"pdfs/smith2019.pdf: {coll.path(WIDGETS)}\n" in out and "on another computer" not in out


def test_a_link_that_leads_nowhere_hides_no_file_of_the_collection(moved, coll, capsys):
    (lit(moved) / "pdfs" / "smith2019.pdf").symlink_to(moved / "nowhere.pdf")
    assert said(moved, capsys, "check", "smith2019")[0] == 0


# -- one name, two files, and a file set aside elsewhere ---------------------------------------------------------------

@pytest.fixture
def two(p, coll, tmp_path):
    """Two computers each stored a file as pdfs/smith2019.pdf; both are in the collection, and a third has the rows of
    both, and no record of its own. (a, b, c), with c the computer at hand."""
    b = clone(p, tmp_path / "b" / "proj")
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    coll.move(p, "pdfs/smith2019.pdf")
    coll.computer("host-b")
    assert add(b, BETTER, "--key", "smith2019") == 0
    coll.move(b, "pdfs/smith2019.pdf")
    git(b, "add", "-A")
    git(b, "commit", "-q", "-m", "b")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "a")
    git(p, "pull", "-q", "--no-rebase", "--no-edit", str(b), "main")
    c = clone(p, tmp_path / "c" / "proj")
    coll.computer("host-c")
    assert len(ids(c)) == 2
    return p, b, c


def test_a_name_with_two_files_is_the_computers_own_else_refused(two, coll, capsys):
    a, b, c = two
    assert said(a, capsys, "path", "pdfs/smith2019.pdf", "smith2019")[:2] == (
        0, f"pdfs/smith2019.pdf: {coll.path(WIDGETS)}\nsmith2019: {coll.path(WIDGETS)}\n")
    code, out, err = said(c, capsys, "path", "pdfs/smith2019.pdf")
    assert code == 1 and "two files" in out and sha(WIDGETS) in out and sha(BETTER) in out
    code, _, err = said(c, capsys, "add", lit(c) / "pdfs" / "smith2019.pdf", "--name", "other")
    assert code == 1 and "two files" in err and sha(WIDGETS) in err and sha(BETTER) in err
    assert said(c, capsys, "check", "smith2019")[0] == 0                                   # it has a copy all the same
    out = said(c, capsys, "path")[1]
    assert str(coll.path(WIDGETS)) in out and str(coll.path(BETTER)) in out
    before = (all_rows(c), coll.snapshot())
    third = ["add", put(c.parent / "g.pdf", GIZMOS), "--key", "smith2019", "--anyway"]
    code, _, err = said(c, capsys, *third)
    assert code == 1 and "smith2019 has a file already" in err and sha(WIDGETS)[:12] in err
    assert (all_rows(c), coll.snapshot()) == before and names(c) == []
    assert said(c, capsys, *third, "--replace")[0] == 0                                    # both are set aside
    assert said(c, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(GIZMOS)}\n"
    assert {(r["file"], r["sha256"]) for r in all_rows(c) if "--old-" in r["file"]} == {
        (f"pdfs/smith2019--old-{n}.pdf", s) for n, s in enumerate(sorted((sha(WIDGETS), sha(BETTER))), 1)}
    coll.computer("host-a")                                # its own is gone: the name isn't the other computer's
    coll.path(WIDGETS).unlink()
    out = said(a, capsys, "path", "pdfs/smith2019.pdf")[1]
    assert AWAY in out and "changed" not in said(a, capsys, "check")[1]


def test_a_key_whose_name_has_two_files_of_two_other_computers_has_no_path(two, coll, capsys):
    """As the name has none: neither is given by the order of their SHA-256s (review finding F2)."""
    a, b, c = two
    code, out, err = said(c, capsys, "path", "smith2019")
    assert code == 1 and "two files" in out and sha(WIDGETS) in out and sha(BETTER) in out
    code, out, err = said(c, capsys, "check", "smith2019")
    assert code == 0 and "two files" in out and sha(WIDGETS) in out and sha(BETTER) in out      # a copy all the same
    code, _, err = said(c, capsys, "none", "smith2019", "--why", "not needed")
    assert code == 1 and "two files" in err and all(r["origin"] != "none" for r in all_rows(c))



@pytest.mark.parametrize("keyless", [WIDGETS, BETTER])
def test_a_keyless_row_among_the_two_files_gives_the_key_no_path_either(two, coll, capsys, keyless):
    """One of the two rows has no key, so its file is the key's copy by its name only: the key still has two files,
    whichever of them sorts first (re-check of F2)."""
    c = two[2]
    index = c / "notes" / "lit" / "sources.csv"
    with index.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if r["sha256"] == sha(keyless):
            r["key"] = ""
    with index.open("w", newline="") as fh:
        out = csv.DictWriter(fh, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)
    code, out, err = said(c, capsys, "path", "smith2019")
    assert code == 1 and "two files" in out and sha(WIDGETS) in out and sha(BETTER) in out, (code, out, err)

def test_a_computers_own_copy_can_be_added_again_beside_another_computers(two, coll, capsys):
    a = two[0]
    coll.computer("host-a")
    code, out, _ = said(a, capsys, "add", put(a.parent / "w.pdf", WIDGETS), "--key", "smith2019")
    assert code == 0 and "stored already" in out and names(a) == []


def test_a_download_that_the_collection_has_does_not_wait_in_the_inbox(two, coll, capsys):
    c = two[2]
    for data in (WIDGETS, GIZMOS):
        put(lit(c) / "inbox" / f"{sha(data)[:6]}.pdf", data)
    out = said(c, capsys, "check")[1]
    assert "waiting in the inbox (1)" in out and f"{sha(GIZMOS)[:6]}.pdf" in out


@pytest.fixture
def replaced(moved, coll, tmp_path):
    """smith2019's file was set aside on another computer, for a better one, and both are in the collection: the old
    file has this computer's row under its first name, and the other's as --old-1. The other computer's rows are
    written as `add --replace` writes them there."""
    assert add(moved, BETTER, "--name", "better") == 0
    coll.move(moved, "sources/better.pdf")
    rows_ = all_rows(moved)
    old = next(r for r in rows_ if r["sha256"] == sha(WIDGETS))
    new = next(r for r in rows_ if r["sha256"] == sha(BETTER))
    out = [r for r in rows_ if r is not new] + [{**old, "file": "pdfs/smith2019--old-1.pdf"},
                                               {**new, "file": "pdfs/smith2019-2.pdf", "key": "smith2019"}]
    b = clone(moved, tmp_path / "b" / "proj")
    for p in (moved, b):
        write_rows(p, out)
    lib = Library(moved)                                 # this computer never had the better one
    kept = [x for x in lib.record_file.read_text().splitlines() if sha(BETTER) not in x]
    lib.record_file.write_text("\n".join(kept) + "\n")
    return moved, b


def write_rows(p, found):
    with (lit(p) / "sources.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, source_library.COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(source_library.order(found))


def test_a_file_set_aside_on_one_computer_is_the_keys_copy_nowhere(replaced, coll, capsys):
    for n, p in enumerate(replaced):
        coll.computer(f"host-{n}")
        assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(BETTER)}\n"
        assert said(p, capsys, "check", "smith2019")[1] == "smith2019: pdfs/smith2019-2.pdf, in lit's collection\n"
        code, _, err = said(p, capsys, "add", put(p.parent / "x.pdf", GIZMOS), "--key", "smith2019", "--anyway")
        assert code == 1 and "pdfs/smith2019-2.pdf" in err and "pdfs/smith2019.pdf" not in err


def test_a_file_that_is_put_back_later_is_the_keys_copy_again(replaced, coll, capsys):
    p = replaced[0]
    rows_ = all_rows(p)
    better = next(r for r in rows_ if r["sha256"] == sha(BETTER))
    write_rows(p, [*rows_, {**better, "file": "pdfs/smith2019--old-2.pdf"}])
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(WIDGETS)}\n"


def test_of_files_set_aside_in_turns_the_highest_number_of_each_counts(replaced, coll, capsys):
    """old-1, then old-2 for the other, then old-3 for the first again."""
    p = replaced[0]
    rows_ = all_rows(p)
    one, better = (next(r for r in rows_ if r["sha256"] == sha(x)) for x in (WIDGETS, BETTER))
    write_rows(p, [*rows_, {**better, "file": "pdfs/smith2019--old-2.pdf"},
                   {**one, "file": "pdfs/smith2019--old-3.pdf"}])
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(BETTER)}\n"


@pytest.mark.parametrize("key", ["smith2019", ""])
def test_the_replacement_is_the_keys_copy_also_while_it_is_arriving(replaced, coll, capsys, key):
    """The old file's rows have the key, or its name alone says whose it is."""
    b = replaced[1]
    write_rows(b, [{**r, "key": key if r["sha256"] == sha(WIDGETS) else r["key"]} for r in all_rows(b)])
    coll.computer("host-b")
    coll.later(BETTER)
    code, out, _ = said(b, capsys, "check", "smith2019")
    assert code == 0 and "pdfs/smith2019-2.pdf, in lit's collection since" in out
    coll.later(WIDGETS)
    code, _, err = said(b, capsys, "add", put(b.parent / "x.pdf", GIZMOS), "--key", "smith2019", "--anyway")
    assert code == 1 and "pdfs/smith2019-2.pdf (" in err and "pdfs/smith2019.pdf" not in err


def test_a_file_set_aside_elsewhere_is_in_no_ones_way(replaced, coll, capsys):
    """The better file is in this computer's folder: a third one takes its place there."""
    p = replaced[0]
    coll.computer("host-a")
    put(lit(p) / "pdfs" / "smith2019-2.pdf", BETTER)
    assert run(p, "index") == 0
    before = coll.snapshot()
    assert add(p, GIZMOS, "--key", "smith2019", "--replace", "--anyway") == 0
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(GIZMOS)}\n"
    assert {sha((lit(p) / n).read_bytes()) for n in names(p)} == {sha(BETTER)}
    after = coll.snapshot()
    assert all(after[n] == x for n, x in before.items() if n.startswith("files/"))


def test_the_file_in_the_folder_is_the_keys_copy_before_another_computers(replaced, coll, capsys):
    """Neither was set aside."""
    p = replaced[0]
    write_rows(p, [r for r in all_rows(p) if "--old-" not in r["file"]])
    put(lit(p) / "pdfs" / "smith2019.pdf", WIDGETS)
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {lit(p) / 'pdfs' / 'smith2019.pdf'}\n"


def test_a_part_set_aside_elsewhere_leaves_the_paper_alone(moved, coll, capsys):
    """--appendix--old-1 is about the appendix."""
    old = next(r for r in all_rows(moved) if r["key"])
    write_rows(moved, [*all_rows(moved), {**old, "file": "pdfs/smith2019--appendix--old-1.pdf"}])
    assert said(moved, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(WIDGETS)}\n"


# -- path --------------------------------------------------------------------------------------------------------------

def test_path_says_where_each_source_can_be_opened(moved, coll, tmp_path, capsys):
    assert add(moved, html("The Town Widgets Act"), "--key", "act1998", name="a.html") == 0
    assert add(moved, GIZMOS, "--key", "smith2019", "--part", "appendix", "--anyway") == 0
    here = lit(moved) / "pdfs"
    assert said(moved, capsys, "path")[:2] == (0, f"pdfs/act1998.html: {here / 'act1998.html'}\n"
                                                  f"pdfs/smith2019--appendix.pdf: {coll.path(GIZMOS)}\n"
                                                  f"pdfs/smith2019.pdf: {coll.path(WIDGETS)}\n"
                                                  f"sources/report.pdf: {coll.path(REPORT)}\n")
    code, out, _ = said(moved, capsys, "path", "roe2001", "sources/none.pdf", "smith2019")
    assert code == 1 and out == (f"roe2001: no stored copy, and no reason\nsources/none.pdf: no such file in the "
                                 f"library\nsmith2019: {coll.path(WIDGETS)}\n")
    assert run(moved, "none", "roe2001", "--why", "a book") == 0
    assert said(moved, capsys, "path", "roe2001")[1] == "roe2001: no copy: a book\n"
    coll.path(REPORT).unlink()
    code, out, _ = said(moved, capsys, "path")
    assert code == 0 and f"sources/report.pdf: {AWAY}\n" in out
    (here / "act1998.html").unlink()
    assert "act1998: lost: pdfs/act1998.html is gone from this computer\n" == said(moved, capsys, "path", "act1998")[1]


def test_path_check_collection_and_check_bib_write_nothing(tmp_path, coll, capsys):
    p = project(tmp_path / "proj")
    assert said(p, capsys, "path")[:2] == (0, "") and not (lit(p) / "sources").exists()
    declare(p)
    assert add(p, WIDGETS, "--key", "smith2019") == 0 and add(p, REPORT, "--name", "report") == 0
    coll.move(p, "pdfs/smith2019.pdf", "sources/report.pdf")
    index = lit(p) / "sources.csv"
    head, *lines = index.read_text().splitlines()
    index.write_text("\n".join([head, *reversed(lines)]) + "\n")                    # as a merge can leave it
    before = (index.read_text(), record(p))
    for command in (["path"], ["path", "smith2019"], ["check", "--collection"]):
        assert said(p, capsys, *command)[0] == 0
    bib(p, capsys)
    assert (index.read_text(), record(p)) == before
    run(p, "check")
    assert index.read_text() != before[0]                                           # which others put in order


def test_path_from_a_linked_worktree_names_the_main_checkouts_file(p, coll, capsys):
    wt = linked(p)
    assert add_here(wt, WIDGETS, "--key", "smith2019") == 0
    assert said(wt, capsys, "path", "smith2019")[1] == f"smith2019: {lit(p) / 'pdfs' / 'smith2019.pdf'}\n"
    coll.put(p, "pdfs/smith2019.pdf")
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    assert said(wt, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(WIDGETS)}\n"


# -- not in the collection ---------------------------------------------------------------------------------------------

def test_check_lists_the_files_that_the_collection_takes_and_lacks(p, coll, tmp_path, capsys):
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0 and add_here(p, REPORT, "--name", "report") == 0
    assert add(p, html("The Town Widgets Act"), "--key", "act1998", name="a.html") == 0       # a kind it doesn't take
    assert add(p, GIZMOS, "--name", "secret", "--private") == 0
    assert add_here(p, BETTER, "--name", "theirs") == 0
    lib = Library(p)
    with lib.writing():                                               # as `add` marks one from a project that is out
        lib.log(lib.known("sources/theirs.pdf", sha(BETTER)), stays="it is in another project")
    (lit(p) / "sources" / "link.pdf").symlink_to(put(tmp_path / "elsewhere.pdf", REPORT))
    for command in (["check"], ["check", "--collection"]):
        code, out, _ = said(p, capsys, *command)
        assert code == 1 and ("not in the collection (2): `collect` adds them\n  pdfs/smith2019.pdf\n"
                              "  sources/report.pdf\n") in out
    assert out.count("\n") == 3                                                    # that list alone
    coll.put(p, "pdfs/smith2019.pdf", "sources/report.pdf")
    code, out, _ = said(p, capsys, "check", "--collection")
    assert code == 0 and out.startswith("ok: ")
    coll.path(REPORT).unlink()                                                      # gone from there: it is missing
    assert "  sources/report.pdf\n" in said(p, capsys, "check", "--collection")[1]
    coll.computer("host-b")
    assert "not in the collection" not in said(p, capsys, "check", "--collection")[1]       # arriving, for this one


def test_the_list_is_of_this_project_only_while_it_uses_the_collection(p, coll, monkeypatch, capsys):
    assert add_here(p, WIDGETS, "--key", "smith2019") == 0
    for how in ("undeclared", "out", "unset"):
        away(coll, how, p, monkeypatch)
        code, out, _ = said(p, capsys, "check", "--collection")
        assert code == 0 and out.startswith("ok: this project doesn't use lit's collection"), how
        assert "not in the collection" not in said(p, capsys, "check")[1]
    declare(p)
    coll.set(coll.folder)
    for how in ("unreachable", "old lit", "no lit"):
        away(coll, how, p, monkeypatch)
        code, out, _ = said(p, capsys, "check", "--collection")
        assert code == 1 and out.startswith("not checked: ") and "ok" not in out, how


def test_a_link_in_the_inbox_is_listed_as_a_link_and_not_as_a_file_to_add(p, coll, tmp_path, capsys):
    """A link isn't a stored copy, nor a download to read and add: `add` follows it only when the user names it
    (review finding P7)."""
    src = put(tmp_path / "elsewhere" / "w.pdf", WIDGETS)
    link = lit(p) / "inbox" / "w.pdf"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(src)
    code, out, _ = said(p, capsys, "check")
    assert code == 1 and "waiting in the inbox" not in out and f"  {link}: a link, not a stored copy\n" in out
    assert run(p, "add", link, "--key", "smith2019") == 0 and coll.path(WIDGETS).read_bytes() == WIDGETS
    assert str(link) not in said(p, capsys, "check")[1]


def test_check_collection_takes_no_key(p, capsys):
    with pytest.raises(SystemExit):
        run(p, "check", "--collection", "smith2019")
    assert "--collection takes no key" in capsys.readouterr().err


def test_the_kit_and_lit_agree_on_the_kinds_that_the_collection_takes(tmp_path):
    word = tmp_path / "report.docx"
    with zipfile.ZipFile(word, "w") as z:
        z.writestr("word/document.xml", "<w/>")
    no_text = tmp_path / "other.docx"
    with zipfile.ZipFile(no_text, "w") as z:
        z.writestr("word/other.xml", "<w/>")
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 100
    files = [word, no_text, put(tmp_path / "a.docm", word.read_bytes()), put(tmp_path / "b.doc", ole),
             put(tmp_path / "b.dot", ole), put(tmp_path / "b.xls", ole), put(tmp_path / "c.pdf", WIDGETS),
             put(tmp_path / "c.txt", WIDGETS), put(tmp_path / "d.html", html()), put(tmp_path / "e.png", b"\x89PNG"),
             put(tmp_path / "f.docx", b"PK\x03\x04 cut off"), put(tmp_path / "g.pdf", b"text")]
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from lit_collection_text import kind_of; "
            "print([kind_of(p) is not None for p in sys.argv[2:]])")
    theirs = subprocess.run([sys.executable, "-B", "-c", code, str(LIT / "scripts"), *map(str, files)],
                            capture_output=True, text=True, check=True).stdout.strip()
    assert str([source_collection.takes(f) for f in files]) == theirs and "True" in theirs and "False" in theirs


# -- check_bib.py, the hooks -------------------------------------------------------------------------------------------

def bib(p, capsys):
    capsys.readouterr()
    assert check_bib.main(["--project", str(p)]) == 0
    out = capsys.readouterr()
    return out.out + out.err


def test_check_bibs_line_says_when_it_couldnt_check(moved, coll, monkeypatch, capsys):
    assert "no stored copy: 2 cited references (" in bib(moved, capsys) and "not checked" not in bib(moved, capsys)
    away(coll, "unreachable", moved, monkeypatch)
    out = bib(moved, capsys)
    assert "no stored copy: 2 cited references (" in out
    assert "stored copies not checked: 1 cited reference" in out and "can't be reached" in out
    coll.answers("", 2, "lit: damaged")
    out = bib(moved, capsys)
    assert "check_bib: warning: stored copies not checked: " in out and "lit: damaged" in out
    assert "no stored copy" not in out


def test_the_edit_hook_never_asks_lit_and_knows_the_collected_files(moved, coll, tmp_path, monkeypatch):
    lib = Library(moved)
    with lib.writing():                                 # found before the .bib had its entry: a file without a key
        lib.log({**lib.known("pdfs/smith2019.pdf", sha(WIDGETS)), "file": "pdfs/nokey2020.pdf", "sha256": sha(GIZMOS),
                 "key": ""}, collected=True)
    text = (lit(moved) / "sources.csv").read_text()
    (lit(moved) / "sources.csv").write_text(text + f"pdfs/other2021.pdf,,,,found,2026-01-01,5,{sha(BETTER)},\n")

    def boom(*a, **k):
        raise AssertionError("lit was asked")
    monkeypatch.setattr(source_collection, "run_lit", boom)
    keys = {"smith2019", "nokey2020", "other2021", "roe2001"}
    assert hook_rules.without_copy(moved, keys) == ["roe2001"]
    declare(moved, "out")
    assert hook_rules.without_copy(moved, keys) == ["other2021", "roe2001"]        # a row alone, as before build 2


def test_the_session_start_never_asks_lit(moved, coll):
    kit = SCRIPTS.parent / "bin" / "kit"
    before = len(coll.calls)
    out = subprocess.run([str(kit), "session-start"], input=json.dumps({"cwd": str(moved)}), cwd=moved, text=True,
                         capture_output=True, env=os.environ)
    assert out.returncode == 0 and len(coll.calls) == before


def fetched(p, coll, claude, data, url="https://www.example.org/reports/town.pdf"):
    """(what Claude is told, how often lit was started) after a WebFetch that saved a file."""
    import post_fetch
    folder = claude.results(p)
    put(folder / "webfetch-1.pdf", data)
    before = len(coll.calls)
    said_, new = post_fetch.catch(p, {
        "session_id": "s-1", "transcript_path": f"{folder.parent}.jsonl", "cwd": str(p), "tool_input": {"url": url},
        "tool_response": {"result": f"[Binary content saved to {folder / 'webfetch-1.pdf'}]"}})
    return said_, len(coll.calls) - before


def test_the_webfetch_hook_stores_no_second_copy_of_a_file_in_the_collection(moved, coll, tmp_path, monkeypatch):
    claude = Claude(tmp_path, monkeypatch)
    before = coll.snapshot()
    said_, asked = fetched(moved, coll, claude, REPORT)
    assert asked == 1 and "in lit's collection already" in said_ and str(coll.path(REPORT)) in said_
    assert names(moved) == [] and coll.snapshot() == before
    assert "https://www.example.org/reports/town.pdf" in {r["url"] for r in all_rows(moved)}
    assert record(moved)[-1]["collected"] is True
    said_, asked = fetched(moved, coll, claude, GIZMOS)
    assert asked == 0 and "is stored as" in said_ and len(names(moved)) == 1         # no row has it: lit isn't asked


@pytest.mark.parametrize("how", ["unreachable", "arriving", "exit 2"])
def test_the_webfetch_hook_stores_the_file_when_the_collection_cannot_give_it(moved, coll, tmp_path, monkeypatch, how):
    claude = Claude(tmp_path, monkeypatch)
    if how == "arriving":
        coll.later(REPORT)
    elif how == "exit 2":
        coll.answers("", 2, "lit: damaged")
    else:
        away(coll, how, moved, monkeypatch)
    said_, _ = fetched(moved, coll, claude, REPORT)
    assert "is stored as" in said_ and [sha((lit(moved) / n).read_bytes()) for n in names(moved)] == [sha(REPORT)]


# -- the collection's folder is never changed --------------------------------------------------------------------------

CHANGES = {"unlink", "rename", "replace", "remove", "rmdir", "removedirs", "renames", "rmtree", "move", "link",
           "link_to", "hardlink_to", "truncate"}


def unguarded(path: Path) -> list[str]:
    """The calls in a script that move, replace or delete a path without Library.own_path."""
    def guarded(node) -> bool:
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "own_path"
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in CHANGES:
            continue
        of = node.func.value
        module = isinstance(of, ast.Name) and of.id in ("os", "shutil")
        if not module and (node.func.attr == "replace" and len(node.args) != 1                # a text's
                           or isinstance(of, ast.Name) and of.id in ("lib", "self")):         # Library.rename
            continue
        if not all(guarded(x) for x in (node.args if module else (of, *node.args))):
            out.append(f"{path.name}:{node.lineno}: {ast.unparse(node)}")
    return out


def test_every_move_and_deletion_of_the_library_goes_through_one_guard(tmp_path):
    scripts = [*sorted(SCRIPTS.glob("source*.py")), SCRIPTS / "post_fetch.py"]
    assert {"source_library.py", "sources.py"} <= {s.name for s in scripts}
    assert [x for s in scripts for x in unguarded(s)] == []
    bad = write(tmp_path / "bad.py", "import os\npath.unlink()\nos.replace(a, lib.own_path(b))\np.replace(q)\n"
                                     "'a'.replace('a', 'b')\nlib.own_path(p).unlink()\nlib.rename(a, b)\n")
    assert [x.split(":")[1] for x in unguarded(bad)] == ["2", "3", "4"]


def test_the_guard_refuses_a_path_in_the_collection_whatever_link_leads_there(moved, coll, tmp_path):
    before = coll.snapshot()
    link = tmp_path / "link"
    link.symlink_to(coll.folder / "files")
    lib = Library(moved)                                                             # lit wasn't asked
    for path in (coll.path(WIDGETS), link / coll.path(WIDGETS).name, coll.folder / "index" / "x"):
        with pytest.raises(KitError, match="in lit's collection"):
            lib.own_path(path)
    mine = lit(moved) / "sources" / "mine.pdf"
    mine.symlink_to(coll.path(REPORT))
    assert lib.own_path(mine) == mine and lib.own_path(moved / "x") == moved / "x"      # the link is the project's
    assert coll.snapshot() == before
    lib.read_record()
    lib.read_index(save=False)
    assert lib.shared.folder == coll.folder
    shutil.rmtree(coll.folder / "index")                               # not synced yet: the folder that lit named
    with pytest.raises(KitError, match="in lit's collection"):
        lib.own_path(coll.path(WIDGETS))


def test_a_library_folder_that_is_a_link_into_the_collection_changes_no_file_there(moved, coll, capsys):
    before = coll.snapshot()
    shutil.rmtree(lit(moved) / "sources")
    (lit(moved) / "sources").symlink_to(coll.folder / "files")
    one = lit(moved) / "sources" / coll.path(REPORT).name
    assert said(moved, capsys, "add", one, "--key", "roe2001", "--anyway")[0] == 2
    assert said(moved, capsys, "add", put(moved.parent / "g.pdf", GIZMOS), "--name", "gizmos")[0] == 2
    assert coll.snapshot() == before


def test_no_command_changes_the_collection(moved, coll, tmp_path, monkeypatch, capsys):
    before = coll.snapshot()
    for command in (["check"], ["check", "--collection"], ["check", "smith2019"], ["needs"], ["index"], ["path"],
                    ["private"], ["where"], ["strays", "--all"], ["none", "roe2001", "--why", "a book"]):
        assert said(moved, capsys, *command)[0] in (0, 1), command
    assert coll.snapshot() == before


def test_private_prints_no_file_of_the_collection_and_asks_nothing(moved, coll, capsys):
    before = len(coll.calls)
    assert said(moved, capsys, "private")[:2] == (0, "") and len(coll.calls) == before
