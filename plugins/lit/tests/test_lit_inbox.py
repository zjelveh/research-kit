"""lit inbox and lit confirm (lit spec §6.2, §6.5): ranking by the DOI, a pass, a missing paper, then matched words
(a generic title can't take every file) and the author; --as; an existing file kept as .prev.pdf; a digest filed
before skipped, unless --as names it; a good file never replaced without --as; scans, short titles and unreadable
files; unmatched files left in place and never logged; the inbox and the hand-written files never modified."""
import hashlib
import json
import os
from pathlib import Path

import pytest

import lit_cli
import lit_inbox
import lit_merge
import lit_retrieval
import lit_store
from lit_fake import make_run, paper_pdf, pdf_bytes, stop_at
from lit_store import Store

pytestmark = pytest.mark.needs_poppler
PAPERS = [("W1", "Widgets in Small Towns: A Field Study", "Jane Doe", "10.1234/w.1"),
          ("W2", "Widgets: An Introduction for Towns", "Rob Roe", None),               # generic: 3 common words
          ("W3", "Gizmos of the Rural North", "Ann Poe", "10.1234/g.3"),
          ("W4", "Town Widgets", "Lee Moe", None)]                                       # a short title
GOOD = paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe")


@pytest.fixture
def run(tmp_path):
    r = make_run(tmp_path, selected="W0001 1\nW0002\nW0003\nW0004\n")
    with Store.open(r, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": sid,
                            "fields": {"title": t, "authors": [a], "year": 2019, "openalex": sid,
                                       **({"doi": d} if d else {})}} for sid, t, a, d in PAPERS])
        lit_merge.merge(store)
    return r


def put(run, name, data):
    (run / "inbox" / name).write_bytes(data)


def snapshot(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir() if p.is_file()}


def retrieval(run):
    with Store.open(run, "status") as store:
        return {w: r["retrieval"] for w, r in store.works().items()}


def inbox_lines(run):
    with Store.open(run, "status") as store:
        return [(c["paper"], c["by"], c.get("identity"), c["file"]) for c in store.calls() if c["service"] == "inbox"]


def test_ranking_by_doi_then_matched_words_with_a_generic_title(run, capsys):
    put(run, "a.pdf", paper_pdf("An Introduction to Widgets in Small Towns: A Field Study", "Jane Doe and Rob Roe"))
    put(run, "b.pdf", paper_pdf("Rural Notes", "Ann Poe", doi="10.1234/g.3"))
    before = snapshot(run / "inbox")
    assert lit_cli.main(["inbox", str(run)]) == 0
    out = capsys.readouterr().out
    a, b = out.split("b.pdf:")
    assert "1. W0001" in a and "2. W0002" in a and "title words 3 of 3" in a      # 5 matched beat the generic 3
    assert "1. W0003" in b and "DOI on page 1" in b
    assert "would be filed as W0001 (ok (library))" in a and "would be filed as W0003" in b
    assert retrieval(run)["W0001"] == "" and snapshot(run / "inbox") == before


def test_title_words_without_the_first_author_are_left_for_a_person(run, capsys):
    # Every title word of W0001 and W0002, but neither first author: title words alone never pass.
    put(run, "a.pdf", paper_pdf("An Introduction to Widgets in Small Towns: A Field Study", "Kim Zoe"))
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "W0001 (not tried): check; title words 5 of 5 (1.00); author not found" in out
    assert "left in place: W0001 matches by title words only: name it with --as if it is the paper" in out
    assert "inbox: 0 filed, 1 left in place" in out
    assert retrieval(run)["W0001"] == ""


def test_a_generic_title_never_replaces_a_good_file(run, capsys):
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    put(run, "generic.pdf", paper_pdf("Widgets: An Introduction for Small Towns, a Field Study", "Rob Roe"))
    put(run, "again.pdf", paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", doi="10.1234/w.1"))
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    out = capsys.readouterr().out
    # the missing paper it passes for, but W0001's title words are all there too (lit 0.7.4, lit spec §6.5's doubt)
    assert "W0002 matches, but W0001 has as many of its title words found: name one with --as" in out
    assert "W0001 matches but has a file (ok (library)): name it with --as to replace it" in out
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == GOOD and not (run / "pdfs" / "W0001.prev.pdf").exists()


def test_apply_keeps_the_old_file_and_never_flips_between_copies(run, capsys):
    put(run, "a.pdf", GOOD)
    put(run, "unknown.pdf", paper_pdf("Sprockets and the Market Town", "Kim Zoe"))
    put(run, "notes.txt", b"not a pdf")
    before = snapshot(run / "inbox")
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    pdfs = run / "pdfs"
    assert (pdfs / "W0001.pdf").read_bytes() == GOOD and retrieval(run)["W0001"] == "ok (library)"
    put(run, "a-again.pdf", GOOD)                                        # the same file under another name
    better = paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", doi="10.1234/w.1")
    put(run, "a-better.pdf", better)
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "a-better.pdf=W0001"]) == 0
    assert "a-again.pdf:\n  filed before (as W0001); skipped" in capsys.readouterr().out
    assert (pdfs / "W0001.pdf").read_bytes() == better and (pdfs / "W0001.prev.pdf").read_bytes() == GOOD
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0              # a rerun: every copy filed before
    assert (pdfs / "W0001.pdf").read_bytes() == better and "0 filed" in capsys.readouterr().out
    assert inbox_lines(run) == [("W0001", "script", "pass", "a.pdf"), ("W0001", "person", "doi", "a-better.pdf")]
    assert "unknown.pdf" not in (run / "calls.jsonl").read_text()            # never logs a file it didn't file
    assert all(snapshot(run / "inbox")[k] == v for k, v in before.items())


def test_as_corrects_a_filing_and_only_sets_the_retrieval_of_the_same_bytes(run, capsys):
    put(run, "a.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "a.pdf=W0002"]) == 0     # it was W0002's after all
    assert "warning: filed before as W0001, which keeps that file and its retrieval" in capsys.readouterr().out
    assert (run / "pdfs" / "W0002.pdf").read_bytes() == GOOD and retrieval(run)["W0002"] == "ok (library)"
    with Store.open(run, "status") as store:
        store.set_retrieval("W0001", "check")
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "a.pdf=W0001"]) == 0
    assert "filed as W0001 (ok (library)) (it was that file already)" in capsys.readouterr().out
    assert not (run / "pdfs" / "W0001.prev.pdf").exists() and retrieval(run)["W0001"] == "ok (library)"


def test_scans_short_titles_unreadable_files_and_as(run, capsys):
    put(run, "scan.pdf", pdf_bytes([]))
    put(run, "short.pdf", paper_pdf("Town Widgets", "Lee Moe"))
    put(run, "broken.pdf", b"%PDF-1.4\nnot really a pdf\n")
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "a scan (no text layer): name its paper with --as" in out
    assert "W0004 has a title of fewer than 3 words" in out
    assert "broken.pdf:\n  unreadable (poppler can't read it); left in place" in out and "3 left in place" in out
    assert retrieval(run)["W0004"] == ""
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0003", "--as", "short.pdf=W0004",
                         "--as", "broken.pdf=W0002"]) == 0
    got = retrieval(run)
    assert got["W0003"] == "scan" and got["W0004"] == "ok (library)" and got["W0002"] == ""
    assert (run / "pdfs" / "W0003-p1.png").is_file()
    assert {p: by for p, by, _, _ in inbox_lines(run)} == {"W0003": "person", "W0004": "person"}
    assert lit_cli.main(["confirm", str(run), "W0003", "yes"]) == 0
    assert retrieval(run)["W0003"] == "ok (library)"


def test_with_as_apply_files_only_the_named_files_and_reports_the_others(run, capsys):
    """lit 0.7.4 (lit spec §6.5): when --as names any file, --apply files only the named files; the others are
    reported as they would be without --apply, and filing them takes a run without --as."""
    put(run, "a.pdf", GOOD)                                              # passes for W0001: not named
    put(run, "g.pdf", paper_pdf("Gizmos of the Rural North", "Ann Poe"))  # named for W0003
    put(run, "unknown.pdf", paper_pdf("Sprockets and the Market Town", "Kim Zoe"))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "g.pdf=W0003"]) == 0
    out = capsys.readouterr().out
    assert "a.pdf:\n  1. W0001 (not tried): pass;" in out
    assert "  would be filed as W0001 (ok (library)) by a run without --as\n" in out
    assert "g.pdf:\n  filed as W0003 (ok (library))\n" in out
    assert "unknown.pdf:" in out and "  left in place: not matched" in out
    assert out.splitlines()[-1] == "inbox: 1 filed, 1 left in place; 1 would be filed by a run without --as"
    got = retrieval(run)
    assert got["W0001"] == "" and got["W0003"] == "ok (library)"
    assert not (run / "pdfs" / "W0001.pdf").exists()
    assert inbox_lines(run) == [("W0003", "person", "pass", "g.pdf")]
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0              # the rest, without --as
    assert retrieval(run)["W0001"] == "ok (library)"
    assert capsys.readouterr().out.splitlines()[-1] == "inbox: 1 filed, 1 left in place"


def test_a_file_held_back_by_as_never_counts_as_filed_for_a_named_one(run, capsys):
    """A file --as doesn't name isn't filed, so a named file with the same bytes isn't warned of a filing before (the
    code review, 2026-12-22), with --apply or without it; held-back files still see each other, as a run without --as
    would."""
    put(run, "a.pdf", GOOD)                                              # not named: held back
    put(run, "a2.pdf", GOOD)                                             # the same bytes, not named
    put(run, "b.pdf", GOOD)                                              # the same bytes, named for W0003
    for flags in ([], ["--apply"]):
        assert lit_cli.main(["inbox", str(run), *flags, "--as", "b.pdf=W0003"]) == 0
        out = capsys.readouterr().out
        assert "a.pdf:\n  1. W0001 (not tried): pass;" in out
        assert "  would be filed as W0001 (ok (library)) by a run without --as\n" in out
        assert "a2.pdf:\n  filed before (as W0001); skipped\n" in out
        assert "b.pdf:\n  filed as W0003" in out or "b.pdf:\n  would be filed as W0003" in out
        assert "warning: filed before" not in out
    assert retrieval(run)["W0001"] == "" and retrieval(run)["W0003"] == "ok (library)"


def test_a_best_match_with_a_rival_as_well_found_is_left_for_a_person(run, capsys):
    """lit 0.7.4 (lit spec §6.5, a project's report): --apply files the best match by itself only when no other
    selected paper has as high a share of its title words found and as many of them. Here W0002 passes on 3 title
    words of 3 and its author; W0001 has all 5 of its title words, but not its author (a garbled author line)."""
    put(run, "a.pdf", paper_pdf("An Introduction to Widgets in Small Towns: A Field Study", "Rob Roe"))
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "1. W0002 (not tried): pass; title words 3 of 3 (1.00); author found" in out
    assert "2. W0001 (not tried): check; title words 5 of 5 (1.00); author not found" in out
    assert ("  left in place: W0002 matches, but W0001 has as many of its title words found: name one with --as\n"
            in out)
    assert retrieval(run)["W0002"] == "" and not (run / "pdfs" / "W0002.pdf").exists()
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "a.pdf=W0001"]) == 0
    assert retrieval(run)["W0001"] == "ok (library)"


def test_a_match_on_the_doi_is_never_doubted(run, capsys):
    """The doubt never holds back a match on the DOI printed on page 1 (re-check of the review fixes, 2026-12-22): a
    page that prints W0003's DOI is W0003's, even when another selected paper's title words are all on it."""
    put(run, "b.pdf", paper_pdf("Rural Notes on Widgets in Small Towns: A Field Study", "Ann Poe", doi="10.1234/g.3"))
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "1. W0003" in out and "DOI on page 1" in out
    assert "has as many of its title words found" not in out
    assert retrieval(run)["W0003"] == "ok (library)"


def test_as_must_name_a_pdf_in_the_folder_and_a_paper_in_works(run, capsys):
    put(run, "a.pdf", pdf_bytes([]))
    put(run, "notes.txt", b"%PDF not really")
    put(run, "fake.pdf", b"<html>a login page</html>")
    (run / "inbox" / "sub.pdf").mkdir()
    for pair, why in (("missing.pdf=W0001", "no PDF file missing.pdf"), ("notes.txt=W0001", "no PDF file notes.txt"),
                      ("sub.pdf=W0001", "no PDF file sub.pdf"), ("fake.pdf=W0001", "fake.pdf is not a PDF"),
                      ("a.pdf=W0099", "W0099: no such paper"), ("a.pdf", "write <file.pdf>=W0012")):
        assert lit_cli.main(["inbox", str(run), "--apply", "--as", pair]) == 2, pair
        assert why in capsys.readouterr().err, pair
    assert retrieval(run)["W0001"] == ""


def test_another_folder_and_a_missing_one(run, tmp_path, capsys):
    other = tmp_path / "downloads"
    other.mkdir()
    (other / "w.pdf").write_bytes(paper_pdf("Gizmos of the Rural North", "Ann Poe"))
    assert lit_cli.main(["inbox", str(run), str(other), "--apply"]) == 0
    assert retrieval(run)["W0003"] == "ok (library)" and (other / "w.pdf").exists()
    assert lit_cli.main(["inbox", str(run), str(tmp_path / "nowhere")]) == 2
    assert "no inbox folder" in capsys.readouterr().err
    (run / "inbox").rmdir()                                            # a run made before lit 0.2.0
    assert lit_cli.main(["inbox", str(run)]) == 0 and (run / "inbox").is_dir()


def test_confirm_no_takes_the_file_out_and_the_earlier_copy_can_be_filed_again(run, capsys):
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0    # replaces a good file
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert retrieval(run)["W0001"] == "missing: wrong-paper"
    assert not any((run / "pdfs" / f"W0001{x}").exists() for x in (".pdf", "-p1.png"))
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2
    assert "no file waiting for a person" in capsys.readouterr().err
    with Store.open(run, "status") as store:
        last = store.calls()[-1]
    assert (last["outcome"], last["by"], last["paper"]) == ("wrong-paper", "person", "W0001")
    put(run, "again.pdf", (run / "pdfs" / "W0001.prev.pdf").read_bytes())         # the earlier copy, filed again
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "again.pdf=W0001"]) == 0
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == GOOD and retrieval(run)["W0001"] == "ok (library)"


def test_as_and_confirm_accept_a_retired_id(run, capsys):
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0004"]) == 0
    assert lit_cli.main(["link", str(run), "W0002", "W0004"]) == 0                 # W0004 is W0002 now
    assert retrieval(run)["W0002"] == "scan" and (run / "pdfs" / "W0002-p1.png").is_file()
    assert lit_cli.main(["confirm", str(run), "W0004", "yes"]) == 0
    assert "W0004 merged into W0002; using W0002" in capsys.readouterr().err
    assert retrieval(run)["W0002"] == "ok (library)"                                # an inbox file, not a script's


def test_hand_written_files_are_never_written(run):
    hand = ("plan.md", "known.csv", "selected.txt", "notes.md")
    before = {name: (run / name).read_bytes() for name in hand}
    f = run / "agents" / "find-1.jsonl"
    f.write_text(json.dumps({"paper": "W0001", "status": "nothing", "searches_used": 2}) + "\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 0
    assert {name: (run / name).read_bytes() for name in hand} == before


@pytest.mark.parametrize("no", ["W0001", "W0002"])
def test_a_no_never_touches_the_same_bytes_that_a_merge_kept(run, no):
    """One PDF under two citations. The user says that it isn't one of the papers, and then that the two are one paper."""
    put(run, "a.pdf", GOOD)
    for wid in ("W0001", "W0002"):
        assert lit_cli.main(["inbox", str(run), "--apply", "--as", f"a.pdf={wid}"]) == 0
    assert lit_cli.main(["confirm", str(run), no, "no"]) == 0
    for command in (["link", str(run), "W0001", "W0002"], ["merge", str(run)], ["inbox", str(run)]):
        assert lit_cli.main(command) == 0
        assert (run / "pdfs" / "W0001.pdf").read_bytes() == GOOD and retrieval(run)["W0001"] == "ok (library)"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0                                  # and now it isn't
    assert lit_cli.main(["inbox", str(run)]) == 0 and not list((run / "pdfs").glob("W0001*"))


def test_confirm_needs_the_line_that_brought_the_file(run, capsys):
    (run / "pdfs").mkdir()
    (run / "pdfs" / "W0001.pdf").write_bytes(GOOD)                      # put there by hand: no line in calls.jsonl
    with Store.open(run, "status") as store:
        store.set_retrieval("W0001", "check")
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2
    assert "calls.jsonl doesn't say how its file came" in capsys.readouterr().err
    assert retrieval(run)["W0001"] == "check"


def test_a_file_that_cant_be_read_is_reported_and_the_rest_go_on(run, capsys, monkeypatch):
    put(run, "locked.pdf", GOOD)
    put(run, "w3.pdf", paper_pdf("Gizmos of the Rural North", "Ann Poe"))
    real = Path.read_bytes

    def read_bytes(self):
        if self.name == "locked.pdf":
            raise PermissionError(13, "Permission denied")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert "locked.pdf:\n  can't be read (Permission denied); left in place" in capsys.readouterr().out
    assert retrieval(run)["W0003"] == "ok (library)" and retrieval(run)["W0001"] == ""


@pytest.mark.parametrize("point", ["before-move", "before-text", "before-retrieval"])
def test_an_inbox_filing_stopped_part_way_is_finished_by_the_next_run(run, monkeypatch, capsys, point):
    put(run, "a.pdf", GOOD)
    owner, name = {"before-move": (lit_inbox, "keep"), "before-text": (lit_retrieval, "atomic"),
                   "before-retrieval": (lit_store.Store, "set_retrieval")}[point]
    restore = stop_at(monkeypatch, owner, name)
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply"])
    restore()
    assert retrieval(run)["W0001"] == "" and inbox_lines(run) == [("W0001", "script", "pass", "a.pdf")]
    capsys.readouterr()
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    out = capsys.readouterr().out
    assert ("filed as W0001" if point == "before-move" else "filed before (as W0001); skipped") in out
    pdfs = run / "pdfs"
    assert retrieval(run)["W0001"] == "ok (library)" and (pdfs / "W0001.pdf").read_bytes() == GOOD
    assert "Widgets in Small Towns" in (pdfs / "W0001.txt").read_text()
    assert sorted(p.name for p in pdfs.iterdir()) == ["W0001.pdf", "W0001.txt"]


@pytest.mark.parametrize("point", ["aside", "before-text"])
def test_a_replacement_stopped_part_way_never_leaves_the_paper_without_its_file(run, monkeypatch, point):
    put(run, "a.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    better = paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", doi="10.1234/w.1")
    put(run, "b.pdf", better)
    pdfs = run / "pdfs"
    if point == "aside":                     # the old file set aside as .prev, the new one not yet in
        restore = stop_at(monkeypatch, lit_retrieval.os, "replace",
                          when=lambda src, dst: Path(dst).name == "W0001.pdf")
    else:
        restore = stop_at(monkeypatch, lit_retrieval, "atomic")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply", "--as", "b.pdf=W0001"])
    restore()
    assert (pdfs / "W0001.pdf").read_bytes() == (GOOD if point == "aside" else better)
    assert lit_cli.main(["inbox", str(run)]) == 0                       # any later command puts the text back
    assert ("10.1234/w.1" in (pdfs / "W0001.txt").read_text()) == (point == "before-text")
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "b.pdf=W0001"]) == 0
    assert (pdfs / "W0001.pdf").read_bytes() == better and (pdfs / "W0001.prev.pdf").read_bytes() == GOOD
    assert "10.1234/w.1" in (pdfs / "W0001.txt").read_text() and retrieval(run)["W0001"] == "ok (library)"
    assert not [p.name for p in pdfs.iterdir() if p.name.startswith(".")]


@pytest.mark.parametrize("point", ["after-the-line", "before-retrieval"])
def test_a_confirm_no_stopped_part_way_can_be_run_again(run, monkeypatch, point):
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0
    if point == "after-the-line":
        restore = stop_at(monkeypatch, Path, "unlink", when=lambda self, **k: self.name == "W0001-p1.png")
    else:
        restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["confirm", str(run), "W0001", "no"])
    restore()
    with Store.open(run, "status") as store:
        assert store.calls()[-1]["outcome"] == "wrong-paper"           # the line first, then the files
    assert retrieval(run)["W0001"] == "scan" and not (run / "pdfs" / "W0001.pdf").exists()
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert retrieval(run)["W0001"] == "missing: wrong-paper"
    assert not any((run / "pdfs" / f"W0001{x}").exists() for x in (".pdf", ".txt", "-p1.png"))


def test_three_papers_linked_into_one_keep_every_file(run, capsys):
    titles = {"W0001": PAPERS[0][1], "W0002": PAPERS[1][1], "W0003": PAPERS[2][1]}
    files = {w: paper_pdf(t, "Kim Zoe") for w, t in titles.items()}
    pdfs = run / "pdfs"
    pdfs.mkdir()
    with Store.open(run, "status") as store:
        for w, data in files.items():
            (pdfs / f"{w}.pdf").write_bytes(data)
            (pdfs / f"{w}.txt").write_text(titles[w])
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=w, identity="pass", by="script",
                           url=f"https://files.example.org/{w}.pdf", sha256=hashlib.sha256(data).hexdigest(),
                           size=len(data))
            store.set_retrieval(w, "ok (script)")
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    assert lit_cli.main(["link", str(run), "W0001", "W0003"]) == 0
    assert {p.read_bytes() for p in pdfs.glob("W0001*.pdf")} == set(files.values())
    assert (pdfs / "W0001.prev-W0003.txt").read_text() == titles["W0003"]
    put(run, "w3-again.pdf", files["W0003"])
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert "filed before (as W0001); skipped" in capsys.readouterr().out


def test_the_dry_run_says_what_apply_would_do(run, capsys):
    put(run, "a.pdf", GOOD)
    put(run, "b.pdf", paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", doi="10.1234/w.1"))
    put(run, "c.pdf", GOOD)                                              # a copy of a.pdf
    assert lit_cli.main(["inbox", str(run)]) == 0
    dry = capsys.readouterr().out
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    wet = capsys.readouterr().out
    assert dry.count("would be filed as") == 1 and wet.count("filed as") == 1
    assert dry.replace(" with --apply", "").replace("would be filed as", "filed as") \
        .replace("1 would be filed", "1 filed").replace(" (no --apply)", "") == wet
    assert "inbox: 1 would be filed, 1 left in place (no --apply)" in dry


def test_a_tie_between_the_top_two_files_nothing(tmp_path, capsys):
    r = make_run(tmp_path, selected="W0001\nW0002\n")
    with Store.open(r, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": sid, "fields": {
            "title": "Widgets in Small Towns: A Field Study", "authors": ["Jane Doe"], "year": year, "openalex": sid}}
            for sid, year in (("W1", 2019), ("W2", 1990))])
        lit_merge.merge(store)
    put(r, "a.pdf", GOOD)
    assert lit_cli.main(["inbox", str(r), "--apply"]) == 0
    assert "left in place: W0001 and W0002 match it equally: name one with --as" in capsys.readouterr().out
    assert retrieval(r) == {"W0001": "", "W0002": ""} and not (r / "pdfs" / "W0001.pdf").exists()


def test_confirm_logs_the_url_of_the_line_that_brought_its_file(run):
    pdfs = run / "pdfs"
    pdfs.mkdir()
    with Store.open(run, "status") as store:
        for w in ("W0001", "W0002"):
            data = paper_pdf(f"File of {w}", "Kim Zoe")
            (pdfs / f"{w}.pdf").write_bytes(data)
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=w, identity="check", by="script",
                           url=f"https://files.example.org/{w}.pdf", request=f"r-{w}",
                           sha256=hashlib.sha256(data).hexdigest(), size=len(data))
            store.set_retrieval(w, "check")
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0     # W0002's line now W0001's, and the later one
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 0
    with Store.open(run, "status") as store:
        last = store.calls()[-1]
    assert (last["url"], last["request"], last["by"], last["outcome"]) == \
        ("https://files.example.org/W0001.pdf", "r-W0001", "person", "ok")
    assert retrieval(run)["W0001"] == "ok (script)"


def test_a_filing_finished_by_recover_is_seen_by_the_rest_of_the_command(run, monkeypatch, capsys):
    put(run, "a.pdf", GOOD)
    restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply"])
    restore()
    put(run, "b.pdf", paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", doi="10.1234/w.1"))
    capsys.readouterr()
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert "W0001 matches but has a file (ok (library)): name it with --as" in capsys.readouterr().out
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == GOOD and retrieval(run)["W0001"] == "ok (library)"


@pytest.mark.parametrize("at", [1, 2, 3])
@pytest.mark.parametrize("own", [False, True], ids=["kept-had-none", "kept-had-one"])
def test_a_link_stopped_while_moving_files_is_finished_by_the_next_command(run, monkeypatch, at, own):
    pdfs = run / "pdfs"
    pdfs.mkdir()
    one, two, draft = (paper_pdf(t, "Kim Zoe") for t in (PAPERS[0][1], PAPERS[1][1], PAPERS[1][1] + " draft"))
    with Store.open(run, "status") as store:
        for w, data in (("W0001", one), ("W0002", two))[0 if own else 1:]:
            (pdfs / f"{w}.pdf").write_bytes(data)
            (pdfs / f"{w}.txt").write_text(w)
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=w, identity="pass", by="script",
                           url=f"https://files.example.org/{w}.pdf", sha256=hashlib.sha256(data).hexdigest(),
                           size=len(data))
            store.set_retrieval(w, "ok (script)")
        (pdfs / "W0002.prev.pdf").write_bytes(draft)
        store.set_retrieval("W0001", "ok (script)" if own else "missing: paywalled")
    calls = []
    restore = stop_at(monkeypatch, lit_store.os, "replace",
                      when=lambda src, dst: Path(src).name.startswith("W0002") and len(calls.append(1) or calls) == at)
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["link", str(run), "W0001", "W0002"])
    restore()
    assert lit_cli.main(["merge", str(run)]) == 0
    assert not list(pdfs.glob("W0002*"))                                # nothing left under the retired ID
    assert {p.read_bytes() for p in pdfs.glob("W0001*.pdf")} == ({one} if own else set()) | {two, draft}
    assert (pdfs / "W0001.pdf").read_bytes() == (one if own else two)
    assert retrieval(run) == {"W0001": "ok (script)", "W0003": "", "W0004": ""}
    assert lit_cli.main(["inbox", str(run)]) == 0 and (pdfs / "W0001.txt").exists()


def test_a_replacement_never_overwrites_an_earlier_copy(run, capsys):
    pdfs = run / "pdfs"
    second, third = (paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", page2=(f"Copy {n}",))
                     for n in (2, 3))
    put(run, "a.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    for name, data in (("b.pdf", second), ("c.pdf", third)):
        put(run, name, data)
        assert lit_cli.main(["inbox", str(run), "--apply", "--as", f"{name}=W0001"]) == 0
    assert (pdfs / "W0001.pdf").read_bytes() == third and (pdfs / "W0001.prev.pdf").read_bytes() == GOOD
    assert (pdfs / "W0001.prev-2.pdf").read_bytes() == second and (pdfs / "W0001.prev-2.txt").exists()
    put(run, "b-again.pdf", second)
    capsys.readouterr()
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert "b-again.pdf:\n  filed before (as W0001); skipped" in capsys.readouterr().out


def test_a_set_aside_copy_that_already_is_the_file_is_reused(run):
    put(run, "a.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    pdfs = run / "pdfs"
    os.link(pdfs / "W0001.pdf", pdfs / "W0001.prev.pdf")                # as a replacement that stopped left it
    better = paper_pdf("Widgets in Small Towns: A Field Study", "Jane Doe", doi="10.1234/w.1")
    put(run, "b.pdf", better)
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "b.pdf=W0001"]) == 0
    assert (pdfs / "W0001.pdf").read_bytes() == better and (pdfs / "W0001.prev.pdf").read_bytes() == GOOD
    assert os.stat(pdfs / "W0001.prev.pdf").st_nlink == 1 and not list(pdfs.glob("W0001.prev-*"))


def test_a_replacement_that_never_came_in_leaves_the_papers_file_and_value(run, monkeypatch):
    scan = pdf_bytes([])
    put(run, "scan.pdf", scan)
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0
    put(run, "b.pdf", GOOD)
    restore = stop_at(monkeypatch, lit_inbox, "keep")                   # logged, then stopped before the move
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply", "--as", "b.pdf=W0001"])
    restore()
    assert lit_cli.main(["inbox", str(run)]) == 0
    pdfs = run / "pdfs"
    assert retrieval(run)["W0001"] == "scan" and (pdfs / "W0001.pdf").read_bytes() == scan
    assert (pdfs / "W0001-p1.png").exists() and not (pdfs / "W0001.txt").exists()


@pytest.mark.parametrize("name,data,value", [("scan.pdf", pdf_bytes([]), "scan"),
                                             ("other.pdf", paper_pdf("Sprockets of the Market Town", "Kim Zoe"),
                                              "ok (library)")], ids=["scan", "failing-check"])
def test_a_persons_filing_stopped_before_its_retrieval_gets_the_persons_value(run, monkeypatch, name, data, value):
    put(run, name, data)
    restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply", "--as", f"{name}=W0001"])
    restore()
    assert lit_cli.main(["inbox", str(run)]) == 0
    assert retrieval(run)["W0001"] == value and (run / "pdfs" / "W0001.pdf").read_bytes() == data


def test_a_filing_stopped_before_its_retrieval_and_then_merged_is_adopted_by_the_kept_paper(run, monkeypatch):
    data = paper_pdf(PAPERS[1][1], "Rob Roe")
    put(run, "w2.pdf", data)
    restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply", "--as", "w2.pdf=W0002"])
    restore()
    with Store.open(run, "search") as store:                            # a merge by a command that doesn't recover
        store.add_records([{"source": "crossref", "source_id": "10.1234/w.1",
                            "fields": {"doi": "10.1234/w.1", "openalex": "W2"}}])
        lit_merge.merge(store)
        assert store.resolve("W0002") == "W0001" and store.works()["W0001"]["retrieval"] == ""
    assert lit_cli.main(["inbox", str(run)]) == 0
    assert retrieval(run)["W0001"] == "ok (library)" and (run / "pdfs" / "W0001.pdf").read_bytes() == data


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_a_confirm_stopped_part_way_is_finished_by_the_next_command(run, monkeypatch, answer):
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0
    if answer == "no":                                                  # the PDF set aside, its page image still there
        restore = stop_at(monkeypatch, Path, "unlink", when=lambda self, **k: self.name == "W0001-p1.png")
    else:
        restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["confirm", str(run), "W0001", answer])
    restore()
    assert lit_cli.main(["inbox", str(run)]) == 0
    pdfs = run / "pdfs"
    if answer == "yes":
        assert retrieval(run)["W0001"] == "ok (library)" and (pdfs / "W0001.pdf").exists()
    else:
        assert retrieval(run)["W0001"] == "missing: wrong-paper" and not list(pdfs.glob("W0001[.-]*"))


def test_confirm_first_finishes_a_replacement_that_stopped(run, monkeypatch, capsys):
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0
    put(run, "b.pdf", GOOD)
    restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply", "--as", "b.pdf=W0001"])
    restore()
    capsys.readouterr()
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2            # the scan is gone: GOOD came in
    assert "W0001 has no file waiting for a person (retrieval: ok (library))" in capsys.readouterr().err
    with Store.open(run, "status") as store:
        assert not [c for c in store.calls() if c.get("by") == "person" and not c.get("sha256")]


def two_files(run, *, w1: bool, confirmed: bool = False):
    """W0001 with a file (A, ok (script)) or none (missing: paywalled); W0002 with B, a pass, or a check a person
    confirmed (ok (script) either way)."""
    pdfs = run / "pdfs"
    pdfs.mkdir(exist_ok=True)
    a, b = paper_pdf(PAPERS[0][1], "Kim Zoe"), paper_pdf(PAPERS[1][1], "Kim Zoe")
    with Store.open(run, "status") as store:
        for w, data in (("W0001", a), ("W0002", b))[0 if w1 else 1:]:
            (pdfs / f"{w}.pdf").write_bytes(data)
            (pdfs / f"{w}.txt").write_text(w)
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=w, by="script",
                           identity="check" if confirmed and w == "W0002" else "pass", request=f"r{w}",
                           url=f"https://files.example.org/{w}.pdf", sha256=hashlib.sha256(data).hexdigest(),
                           size=len(data))
            if confirmed and w == "W0002":
                store.log_call(service="download", purpose="fetch", outcome="ok", paper=w, identity="check",
                               by="person", url=f"https://files.example.org/{w}.pdf", request=f"r{w}")
            store.set_retrieval(w, "ok (script)")
        if not w1:
            store.set_retrieval("W0001", "missing: paywalled")
    return a, b


def test_after_a_stopped_link_recover_fixes_the_papers_row_before_filing(run, monkeypatch, capsys):
    _, b = two_files(run, w1=False, confirmed=True)
    restore = stop_at(monkeypatch, lit_store.os, "replace", when=lambda src, dst: Path(src).name == "W0002.txt")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["link", str(run), "W0001", "W0002"])               # W0002.pdf moved, works.csv not written
    restore()
    put(run, "new.pdf", paper_pdf(PAPERS[0][1], "Jane Doe", doi="10.1234/w.1"))
    capsys.readouterr()
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert "W0001 matches but has a file (ok (script)): name it with --as" in capsys.readouterr().out
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == b
    assert retrieval(run) == {"W0001": "ok (script)", "W0003": "", "W0004": ""}       # W0002's row folded


def test_recover_moves_a_file_left_under_a_retired_id(run):
    a, b = two_files(run, w1=True)
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    pdfs = run / "pdfs"
    left = paper_pdf(PAPERS[1][1] + " draft", "Kim Zoe")
    (pdfs / "W0002.pdf").write_bytes(left)                              # under the retired ID, works.csv right
    assert lit_cli.main(["inbox", str(run)]) == 0
    assert not list(pdfs.glob("W0002*")) and (pdfs / "W0001.prev-W0002.pdf").read_bytes() == left
    assert (pdfs / "W0001.pdf").read_bytes() == a and (pdfs / "W0001.prev.pdf").read_bytes() == b


def test_a_merge_by_a_command_that_doesnt_recover_moves_a_stopped_links_files_first(run, monkeypatch):
    _, b = two_files(run, w1=False)
    restore = stop_at(monkeypatch, lit_store.os, "replace", when=lambda src, dst: Path(src).name == "W0002.pdf")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["link", str(run), "W0001", "W0002"])               # retired.csv written, nothing moved
    restore()
    with Store.open(run, "search") as store:
        lit_merge.merge(store)
        assert store.works()["W0001"]["retrieval"] == "ok (script)" and "W0002" not in store.works()
    pdfs = run / "pdfs"
    assert (pdfs / "W0001.pdf").read_bytes() == b and not list(pdfs.glob("W0002*"))


@pytest.mark.parametrize("case", ["same-url", "older-line"])
def test_a_stopped_no_is_never_applied_to_a_file_a_merge_brought_in(run, monkeypatch, case):
    """A confirm no stops after setting W0001's PDF aside; a merge by a command that doesn't recover then moves W0002's
    file into the empty W0001.pdf. same-url: both came from one URL, so only the confirmed file's sha256 tells them
    apart. older-line: the confirm line has no sha256 of its file, so the line that brought the file must share its
    request."""
    pdfs = run / "pdfs"
    pdfs.mkdir()
    f, g = paper_pdf(PAPERS[0][1] + " notes", "Kim Zoe"), paper_pdf(PAPERS[1][1], "Rob Roe")
    url = {"W0001": "https://files.example.org/w.pdf",
           "W0002": "https://files.example.org/w.pdf" if case == "same-url" else "https://files.example.org/g.pdf"}
    with Store.open(run, "status") as store:
        for w, data, identity, value in (("W0001", f, "check", "check"), ("W0002", g, "pass", "ok (script)")):
            (pdfs / f"{w}.pdf").write_bytes(data)
            (pdfs / f"{w}.txt").write_text(w)
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=w, identity=identity,
                           by="script", url=url[w], request=f"req {url[w]}", sha256=hashlib.sha256(data).hexdigest(),
                           size=len(data))
            store.set_retrieval(w, value)
    if case == "same-url":
        restore = stop_at(monkeypatch, Path, "unlink", when=lambda self, **k: self.name == "W0001.txt")
        with pytest.raises(KeyboardInterrupt):
            lit_cli.main(["confirm", str(run), "W0001", "no"])
        restore()
    else:                                                               # as a lit before 0.2.0's last fix logged it
        with Store.open(run, "status") as store:
            store.log_call(service="download", purpose="fetch", outcome="wrong-paper", paper="W0001",
                           identity="check", by="person", url=url["W0001"], request=f"req {url['W0001']}")
        (pdfs / "W0001.pdf").unlink()
    assert not (pdfs / "W0001.pdf").exists()
    with Store.open(run, "search") as store:                            # a merge by a command that doesn't recover
        store.add_records([{"source": "crossref", "source_id": "10.1234/w.1",
                            "fields": {"doi": "10.1234/w.1", "openalex": "W2"}}])
        lit_merge.merge(store)
        assert store.resolve("W0002") == "W0001"
    assert lit_cli.main(["inbox", str(run)]) == 0
    assert (pdfs / "W0001.pdf").read_bytes() == g and retrieval(run)["W0001"] != "missing: wrong-paper"


@pytest.mark.parametrize("command", ["link", "merge"])
def test_link_and_merge_recover_first_so_the_kept_paper_gets_the_files_value(run, monkeypatch, command):
    data = paper_pdf(PAPERS[1][1], "Rob Roe")
    put(run, "w2.pdf", data)
    restore = stop_at(monkeypatch, lit_store.Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["inbox", str(run), "--apply", "--as", "w2.pdf=W0002"])   # W0002.pdf in, its value not set
    restore()
    if command == "link":
        assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    else:
        with Store.open(run, "search") as store:                        # a record that joins them, not yet merged
            store.add_records([{"source": "crossref", "source_id": "10.1234/w.1",
                                "fields": {"doi": "10.1234/w.1", "openalex": "W2"}}])
        assert lit_cli.main(["merge", str(run)]) == 0
    with Store.open(run, "status") as store:                            # read without recovering
        assert store.works()["W0001"]["retrieval"] == "ok (library)"
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == data


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_a_confirm_run_again_after_it_finished_says_so(run, monkeypatch, capsys, answer):
    put(run, "scan.pdf", pdf_bytes([]))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "scan.pdf=W0001"]) == 0
    restore = stop_at(monkeypatch, lit_store, "atomic", when=lambda path, text: Path(path).name == "status.md")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["confirm", str(run), "W0001", answer])           # stopped while rebuilding the views
    restore()
    value = "ok (library)" if answer == "yes" else "missing: wrong-paper"
    assert retrieval(run)["W0001"] == value
    capsys.readouterr()
    assert lit_cli.main(["confirm", str(run), "W0001", answer]) == 0
    assert f"confirm: W0001: {value} (confirmed already)" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        assert len([c for c in store.calls() if c.get("by") == "person" and not c.get("sha256")]) == 1
    # a no after a yes takes the file out again (a wrong document found by reading it); a yes after a no has no file
    assert lit_cli.main(["confirm", str(run), "W0001", "no" if answer == "yes" else "yes"]) == (0 if answer == "yes" else 2)
    assert retrieval(run)["W0001"] == "missing: wrong-paper"


# -- confirm no on an ok file, and bytes a person refused (screening spec §5) ---------------------------------------------

def refuse_good(run) -> None:
    """W0001's file came in by itself, and reading it showed that it is another paper."""
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0 and retrieval(run)["W0001"] == "ok (library)"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0


def test_confirm_no_takes_an_ok_file_out(run, capsys):
    refuse_good(run)
    assert "confirm: W0001: missing: wrong-paper" in capsys.readouterr().out
    assert retrieval(run)["W0001"] == "missing: wrong-paper" and not list((run / "pdfs").glob("W0001*"))
    with Store.open(run, "status") as store:
        last = store.calls()[-1]
    assert (last["outcome"], last["by"], last["purpose"], last["identity"], last["file_sha256"]) == \
        ("wrong-paper", "person", "inbox", "pass", hashlib.sha256(GOOD).hexdigest())
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0                       # run again
    assert "(confirmed already)" in capsys.readouterr().out
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2


def test_yes_is_still_only_for_a_file_that_waits(run, capsys):
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2
    assert "W0001 has no file waiting for a person (retrieval: ok (library))" in capsys.readouterr().err


def test_a_reason_is_given_only_when_there_is_one(run, capsys):
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2
    assert "(retrieval: ok (library))\n" in capsys.readouterr().err
    (run / "pdfs" / "W0001.pdf").unlink()
    assert lit_cli.main(["confirm", str(run), "W0001", "yes"]) == 2
    assert "(retrieval: ok (library)): pdfs/W0001.pdf isn't on this computer\n" in capsys.readouterr().err


def test_the_inbox_files_bytes_a_person_refused_only_when_the_user_names_the_paper(run, capsys):
    refuse_good(run)
    capsys.readouterr()
    put(run, "copy.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert capsys.readouterr().out.count("filed before (as W0001); skipped") == 2
    assert retrieval(run)["W0001"] == "missing: wrong-paper" and not list((run / "pdfs").glob("W0001*"))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "copy.pdf=W0003"]) == 0      # it may be another paper's
    assert "keeps that file" not in capsys.readouterr().out and retrieval(run)["W0003"] == "ok (library)"
    put(run, "other.pdf", paper_pdf(PAPERS[0][1], "Jane Doe", "10.1234/w.1"))               # other bytes are welcome
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0 and retrieval(run)["W0001"] == "ok (library)"


def test_as_undoes_a_mistaken_no(run, capsys):
    refuse_good(run)
    capsys.readouterr()
    for end in ((), ("--apply",)):                                                            # it says so either way
        assert lit_cli.main(["inbox", str(run), *end, "--as", "good.pdf=W0001"]) == 0
        out = capsys.readouterr().out
        assert "a person said that this file isn't W0001 (lit confirm no); --as files it all the same" in out
        assert "keeps that file" not in out
    assert retrieval(run)["W0001"] == "ok (library)" and (run / "pdfs" / "W0001.pdf").read_bytes() == GOOD
    for again in (["inbox", str(run), "--apply"], ["status", str(run)], ["confirm", str(run), "W0001", "no"],
                  ["inbox", str(run), "--apply"]):                             # the next no counts, and is undone by a name only
        assert lit_cli.main(again) == 0
    assert retrieval(run)["W0001"] == "missing: wrong-paper"


def test_what_a_person_refused_holds_for_the_paper_it_merged_into(run, capsys):
    refuse_good(run)
    put(run, "b.pdf", paper_pdf(PAPERS[1][1], "Rob Roe"))
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "b.pdf=W0002"]) == 0
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    assert retrieval(run)["W0001"] == "ok (library)"                                        # W0002's file, not refused
    capsys.readouterr()
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0                                # none of them by itself
    assert "0 filed" in capsys.readouterr().out and (run / "pdfs" / "W0001.pdf").read_bytes() != GOOD
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", "good.pdf=W0001"]) == 0
    assert "isn't W0001" in capsys.readouterr().out and (run / "pdfs" / "W0001.pdf").read_bytes() == GOOD


def test_a_no_on_a_file_put_there_by_hand_blocks_no_other_file_s_link(run, capsys):
    a, _ = two_files(run, w1=True)
    (run / "pdfs" / "W0001.pdf").write_bytes(GOOD)
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 2
    err = capsys.readouterr().err
    assert "take pdfs/W0001.pdf out of the run yourself" in err and "--as" not in err and (run / "pdfs" / "W0001.pdf").exists()
    (run / "pdfs" / "W0001.pdf").unlink()
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0 and retrieval(run)["W0001"] == "missing: wrong-paper"


@pytest.mark.parametrize("value", ["check", "scan"])
def test_a_no_never_deletes_a_file_put_there_by_hand_in_place_of_one_that_waits(run, capsys, value):
    waiting = pdf_bytes([]) if value == "scan" else GOOD
    with Store.open(run, "status") as store:
        store.log_call(service="unpaywall", purpose="fetch", outcome="ok", paper="W0001", identity=value,
                       sha256=hashlib.sha256(waiting).hexdigest())
        store.set_retrieval("W0001", value)
    (run / "pdfs").mkdir(exist_ok=True)
    pdf = run / "pdfs" / "W0001.pdf"
    pdf.write_bytes(b"%PDF by hand")
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 2
    assert "take pdfs/W0001.pdf out of the run yourself" in capsys.readouterr().err
    assert pdf.read_bytes() == b"%PDF by hand" and retrieval(run)["W0001"] == value
    pdf.write_bytes(waiting)                                                                # the file that waits
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert not pdf.exists() and retrieval(run)["W0001"] == "missing: wrong-paper"


def test_the_line_of_a_paper_s_file_after_merges(run):
    """W0002's file is set aside as .prev when W0001 has one of its own, so it isn't the paper's after a no either."""
    a, b = two_files(run, w1=True)
    sha = {x: hashlib.sha256(x).hexdigest() for x in (a, b, GOOD)}

    def line():
        with Store.open(run, "status") as store:
            c = lit_retrieval.file_lines(store.calls(), store.retired())("W0001")
            return c and (c.get("sha256") or c.get("file_sha256"))
    assert line() == sha[a]
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    assert line() == sha[a]
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert line() is None
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0 and line() == sha[GOOD]


@pytest.mark.parametrize("point", ["before-the-files", "pdf-gone", "before-retrieval"])
@pytest.mark.parametrize("again", ["confirm", "inbox"])
def test_a_no_on_an_ok_file_that_stopped_is_finished(run, monkeypatch, capsys, point, again):
    put(run, "good.pdf", GOOD)
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    stop = {"before-the-files": (Path, "unlink", lambda self, **k: self.name == "W0001.pdf"),
            "pdf-gone": (Path, "unlink", lambda self, **k: self.name == "W0001.txt"),
            "before-retrieval": (lit_store.Store, "set_retrieval", lambda *a, **k: True)}[point]
    restore = stop_at(monkeypatch, stop[0], stop[1], when=stop[2])
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["confirm", str(run), "W0001", "no"])
    restore()
    assert retrieval(run)["W0001"] == "ok (library)"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"] if again == "confirm" else ["inbox", str(run)]) == 0
    assert retrieval(run)["W0001"] == "missing: wrong-paper" and not list((run / "pdfs").glob("W0001*"))


def test_a_stopped_no_on_a_merged_paper_never_refuses_the_file_set_aside(run, monkeypatch):
    a, b = two_files(run, w1=True)
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    restore = stop_at(monkeypatch, Path, "unlink", when=lambda self, **k: self.name == "W0001.txt")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["confirm", str(run), "W0001", "no"])
    restore()
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert retrieval(run)["W0001"] == "missing: wrong-paper"
    with Store.open(run, "status") as store:
        assert lit_retrieval.refused(store) == {("W0001", hashlib.sha256(a).hexdigest())}
    assert (run / "pdfs" / "W0001.prev.pdf").read_bytes() == b


@pytest.mark.parametrize("here", [True, False])
def test_an_earlier_no_never_touches_the_file_that_a_merge_brought(run, here):
    """W0001's file was refused after W0002's came in; the merge gives W0001 the file of W0002. The last decision on the
    paper is the no, on a file that is gone. Also on a computer that has the store and not the PDFs."""
    _, b = two_files(run, w1=True)
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0
    assert retrieval(run)["W0001"] == "ok (script)" and (run / "pdfs" / "W0001.pdf").read_bytes() == b
    if not here:
        (run / "pdfs" / "W0001.pdf").unlink()
    assert lit_cli.main(["inbox", str(run)]) == 0
    assert retrieval(run)["W0001"] == "ok (script)"
