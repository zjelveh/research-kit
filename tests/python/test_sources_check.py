"""sources.py check, none and needs, the inbox, and check_bib.py's line (source library spec §4.4-4.6, §6, §10.4-5)."""
import os
import shlex
import shutil
import subprocess

import pytest

import check_bib
import source_library
from build_fixture import CONFIG, git, set_config, write
from sources_kit import (GIZMOS, WIDGETS, all_rows, html, ids, linked, names, pdf, project, put, reasons, record,
                         rows, run, sha)


@pytest.fixture
def p(tmp_path):
    return project(tmp_path)


def lit(p):
    return p / "notes" / "lit"


def check(p, capsys, *keys):
    """(exit, output) of a check; what came before it is dropped."""
    capsys.readouterr()
    code = run(p, "check", *keys)
    return code, capsys.readouterr().out


def complete(p, tmp_path):
    """The manuscript's two papers and the talk's act, each with a copy."""
    for data, name, key in ((WIDGETS, "w.pdf", "smith2019"), (GIZMOS, "g.pdf", "roe2001"),
                            (html("The Town Widgets Act"), "a.html", "act1998")):
        assert run(p, "add", put(tmp_path / name, data), "--key", key) == 0


# -- the four lists --------------------------------------------------------------------------------------------------

def test_no_stored_copy_lists_the_manuscripts_the_slides_and_the_maps_references(p, tmp_path, capsys):
    write(lit(p) / "map.md", "# Map\n\n## Towns\n- `poe2022` — a claim that nobody read — threads: RQ1 — unread\n"
                             "- `read2021` — one claim — threads: RQ1 — read\n"
                             "- `skim2020` - one claim - threads: RQ1 - **skimmed** (pp. 1-9)\n- no key here — read\n")
    code, out = check(p, capsys)
    assert code == 1 and "no stored copy (5): " in out
    listed = [x.split()[0] for x in out.splitlines() if x.startswith("  ")]
    assert listed == ["act1998", "read2021", "roe2001", "skim2020", "smith2019"]
    assert '  smith2019 (cited): "Widgets in Small Towns: A Field Study", https://doi.org/10.1234/w.1' in out
    assert "  read2021 (read)\n" in out and '(cited): "Gizmos of the Rural North", https://example.org/gizmos' in out


def test_ok_only_when_everything_is_there(p, tmp_path, capsys):
    complete(p, tmp_path)
    assert check(p, capsys) == (0, "ok: 3 references have a stored copy or a reason; 3 files in the library\n")


def test_nocite_star_cites_every_entry(p, tmp_path, capsys):
    (p / "paper" / "main.tex").write_text("\\nocite{*}\\bibliography{refs}")
    shutil.rmtree(p / "slides")
    assert check(p, capsys)[1].count("(cited)") == 3


def test_lost_and_changed(p, tmp_path, capsys):
    complete(p, tmp_path)
    f = put(tmp_path / "r.pdf", pdf("A report"))
    assert run(p, "add", f, "--name", "r", "--url", "https://example.org/r.pdf") == 0
    (lit(p) / "sources" / "r.pdf").unlink()
    (lit(p) / "pdfs" / "roe2001.pdf").write_bytes(pdf("cut"))
    code, out = check(p, capsys)
    assert code == 1 and "lost (2): " in out and "ok:" not in out and "no stored copy" not in out
    assert f"sources/r.pdf: gone from {p}; it came from https://example.org/r.pdf" in out
    assert "pdfs/roe2001.pdf: its bytes changed since it was saved" in out
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    assert check(p, capsys, "smith2019") == (1, "smith2019: lost: pdfs/smith2019.pdf is gone from this computer\n")
    assert "no stored copy (1)" in check(p, capsys)[1]                      # so that `needs` has it too
    assert run(p, "add", tmp_path / "w.pdf", "--key", "smith2019") == 0     # got again
    other = put(tmp_path / "r2.pdf", pdf("A report", "printed again"))
    assert run(p, "add", other, "--name", "r", "--url", "https://example.org/r.pdf") == 0     # another print of it
    out = check(p, capsys)[1]                                  # no key: still lost, with the file of the same link
    assert "sources/r-2.pdf" in names(p) and "sources/r.pdf: gone" in out and "replaced by another" not in out
    assert "sources/r-2.pdf came from the same link" in out


def test_the_same_link_hint_is_a_command_that_runs_for_a_name_with_a_space(p, tmp_path, capsys):
    """Names a person gives by hand (index records them where they are) can hold spaces and quotes."""
    assert run(p, "add", put(tmp_path / "m.pdf", pdf("A memo")), "--name", "m", "--url", "https://example.org/m") == 0
    assert run(p, "add", put(tmp_path / "n.pdf", pdf("A memo", "again")), "--name", "n",
               "--url", "https://example.org/m") == 0
    (lit(p) / "sources" / "m.pdf").rename(lit(p) / "sources" / "water memo.pdf")
    (lit(p) / "sources" / "n.pdf").rename(lit(p) / "sources" / "land order.pdf")
    assert run(p, "index") == 0
    (lit(p) / "sources" / "water memo.pdf").unlink()
    out = check(p, capsys)[1]
    hints = [shlex.split(h) for h in out.split("`sources.py ")[1:] for h in [h.split("`", 1)[0]]]
    (args,) = [a for a in hints if a[1] == "sources/water memo.pdf"]
    assert args[0] == "none" and args[-1] == "replaced by sources/land order.pdf"
    assert run(p, *args) == 0 and "sources/water memo.pdf: gone" not in check(p, capsys)[1]


def test_a_lost_file_that_is_back_keeps_what_was_known_of_it(p, tmp_path):
    f = put(tmp_path / "r.pdf", pdf("A report"))
    assert run(p, "add", f, "--name", "r", "--url", "https://example.org/r.pdf") == 0
    (lit(p) / "sources" / "r.pdf").unlink()
    assert run(p, "add", f, "--name", "r") == 0 and rows(p)["sources/r.pdf"]["url"] == "https://example.org/r.pdf"


def test_after_git_clean_every_file_is_listed_as_lost(p, tmp_path, capsys):
    complete(p, tmp_path)
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "sources")
    git(p, "clean", "-ffdxq", "-e", "paper")
    assert names(p) == [] and len(rows(p)) == 3
    code, out = check(p, capsys)
    assert code == 1 and "lost (3)" in out and "no stored copy (3)" in out and "another computer" not in out


def test_not_in_the_index(p, tmp_path, capsys):
    complete(p, tmp_path)
    put(lit(p) / "sources" / "new.pdf", pdf("New"))
    (lit(p) / "sources" / "dead.pdf").symlink_to(tmp_path / "nowhere")
    assert run(p, "add", put(tmp_path / "d.pdf", pdf("Draft")), "--name", "draft", "--private") == 0
    code, out = check(p, capsys)
    assert code == 1 and "not in the index (2): `index` writes their rows\n" \
        "  sources/dead.pdf: a link that leads to no file\n  sources/new.pdf\n" in out
    assert "draft" not in out and "1 private, not in the index" in out
    (lit(p) / "sources" / "dead.pdf").unlink()
    assert run(p, "index") == 0 and check(p, capsys)[0] == 0


def test_waiting_in_the_inbox(p, tmp_path, capsys):
    complete(p, tmp_path)
    inbox = lit(p) / "inbox"
    put(inbox / "download (1).pdf", pdf("A third paper"))
    put(inbox / "known.pdf", WIDGETS)                                       # its bytes are stored
    put(inbox / "half.pdf.crdownload", b"%PDF")
    code, out = check(p, capsys)
    assert code == 1 and "waiting in the inbox (1)" in out and f"  {inbox / 'download (1).pdf'}\n" in out
    assert run(p, "add", inbox / "download (1).pdf", "--name", "third") == 0
    assert check(p, capsys)[0] == 0 and (inbox / "download (1).pdf").is_file()


# -- other computers and worktrees -----------------------------------------------------------------------------------

def test_a_coauthors_clone_before_and_after_it_adds_a_file(p, tmp_path, capsys):
    complete(p, tmp_path)
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "sources")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(p), str(clone)], check=True)
    shutil.copytree(p / "paper", clone / "paper")
    want = "ok: 3 references have a stored copy or a reason; 0 files in the library\n"
    assert check(clone, capsys) == (0, "3 files are on another computer\n" + want)
    assert run(clone, "add", put(tmp_path / "r.pdf", pdf("A report")), "--name", "r") == 0
    assert check(clone, capsys) == (0, "3 files are on another computer\n" + want.replace("0 files", "1 files"))
    assert check(clone, capsys, "smith2019")[1] == "smith2019: pdfs/smith2019.pdf, on another computer\n"
    own = pdf("Widgets in Small Towns: A Field Study", "with a library's stamp")      # its own copy of a paper
    assert run(clone, "add", put(tmp_path / "own.pdf", own), "--key", "smith2019") == 0
    assert list(rows(clone)) == ["pdfs/act1998.html", "pdfs/roe2001.pdf", "pdfs/smith2019-2.pdf", "pdfs/smith2019.pdf",
                                 "sources/r.pdf"]
    assert check(clone, capsys, "smith2019")[1] == "smith2019: pdfs/smith2019-2.pdf\n"
    assert run(clone, "add", tmp_path / "g.pdf", "--key", "roe2001") == 0               # the same bytes: the same row
    assert len(rows(clone)) == 5 and "pdfs/roe2001.pdf" in names(clone)
    other = put(lit(clone) / "pdfs" / "act1998.html", html("Another print"))     # a name another computer's row has
    assert "  pdfs/act1998.html\n" in check(clone, capsys)[1]                   # new here: no row of its bytes
    assert run(clone, "index") == 0 and names(clone)[0] == "pdfs/act1998.html"         # no file is renamed
    theirs = next(r for r in all_rows(p) if r["file"] == "pdfs/act1998.html")
    assert theirs in all_rows(clone) and ("pdfs/act1998.html", sha(other.read_bytes())) in ids(clone)


def test_a_file_that_a_coauthor_replaced_keeps_both_rows_apart(p, tmp_path, capsys):
    """Each of two computers has its own copy of a paper; one of them then replaces it. The other's file keeps its name
    and gets its row again; the replacement's rows are the coauthor's."""
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "clone", "-q", str(p), str(other / "proj")], check=True)
    clone = other / "proj"
    shutil.copytree(p / "paper", clone / "paper")
    better = put(tmp_path / "better.pdf", pdf("Widgets in Small Towns: A Field Study", "the published version"))
    f = put(tmp_path / "w.pdf", WIDGETS)
    for checkout in (p, clone):
        assert run(checkout, "add", f, "--key", "smith2019") == 0
    assert run(clone, "add", better, "--key", "smith2019", "--replace") == 0
    shutil.copy(lit(clone) / "sources.csv", lit(p) / "sources.csv")          # pulled
    assert "pdfs/smith2019.pdf: its row isn't in this index (it is on another branch" in check(p, capsys)[1]
    assert run(p, "index") == 0 and names(p) == ["pdfs/smith2019.pdf"]
    assert ids(p) == sorted([("pdfs/smith2019--old-1.pdf", sha(WIDGETS)), ("pdfs/smith2019.pdf", sha(WIDGETS)),
                             ("pdfs/smith2019.pdf", sha(better.read_bytes()))])
    assert check(p, capsys, "smith2019")[1] == "smith2019: pdfs/smith2019.pdf\n"


def test_a_worktree_without_a_paper_reads_the_main_checkouts(p, tmp_path, capsys):
    wt = linked(p)
    code, out = check(wt, capsys)
    assert code == 1 and "no stored copy (3)" in out and "not checked" not in out
    write(wt / "slides" / "new" / "new.tex", "\\cite{branch2024}\\bibliography{../../paper/refs}")
    assert "branch2024" in check(wt, capsys)[1] and "branch2024" not in check(p, capsys)[1]
    complete(wt, tmp_path)
    (wt / "slides" / "new" / "new.tex").unlink()
    assert check(wt, capsys)[0] == 0


def test_a_missing_paper_never_gives_ok(p, tmp_path, capsys):
    complete(p, tmp_path)
    shutil.rmtree(p / "paper")
    wt = linked(p)
    for checkout in (p, wt):
        code, out = check(checkout, capsys)
        assert "not checked: the manuscript's references (paper/ isn't attached)" in out
        assert code == 1 and "ok" not in out


def test_a_project_with_only_reports(tmp_path, capsys):
    p = project(tmp_path, paper=False, config=CONFIG + 'reports: ["reports/*.md"]\n')
    shutil.rmtree(p / "slides")
    write(p / "reports" / "memo.md", "# Memo\n\nAs @act1998 and [@roe2001; @smith2019x] say; mail me @smith2019-ish.\n")
    shutil.copy(project(tmp_path / "other").joinpath("paper", "refs.bib"), p / "reports" / "refs.bib")
    code, out = check(p, capsys)
    assert code == 1 and "not checked: the manuscript's references" in out and "ok" not in out
    assert [x.split()[0] for x in out.splitlines() if x.startswith("  ")] == ["act1998", "roe2001"]


def test_a_manuscript_that_no_glob_matches_is_a_gap(p, capsys):
    set_config(p, '"main.tex", "sections/*.tex"', '"draft.tex"')
    code, out = check(p, capsys)
    assert code == 1 and "no file matches lint.paper.globs" in out


# -- none ------------------------------------------------------------------------------------------------------------

def test_a_reference_with_a_reason_and_then_a_copy(p, tmp_path, capsys):
    assert run(p, "none", "roe2001", "--why", "a book;\n the library's copy was read") == 0
    assert "roe2001 has no copy: a book; the library's copy was read" in capsys.readouterr().out
    row = rows(p)["roe2001"]
    assert (row["file"], row["note"]) == ("", "a book; the library's copy was read")
    assert row["title"] == "Gizmos of the Rural North"
    assert check(p, capsys, "roe2001") == (0, "roe2001: no copy: a book; the library's copy was read\n")
    assert "roe2001" not in check(p, capsys)[1]
    assert run(p, "none", "roe2001", "--why", "another reason") == 0           # both reasons stay
    assert [r[3] for r in reasons(p)] == ["a book; the library's copy was read", "another reason"]
    assert run(p, "add", put(tmp_path / "x.pdf", pdf("Gizmos appendix: Gizmos of the Rural North")), "--key", "roe2001",
               "--part", "appendix") == 0
    assert check(p, capsys, "roe2001")[1].startswith("roe2001: no copy:")   # an appendix isn't a copy of the book
    assert run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--key", "roe2001") == 0
    assert sorted(rows(p)) == ["pdfs/roe2001--appendix.pdf", "pdfs/roe2001.pdf", "roe2001"]     # rows only grow
    assert check(p, capsys, "roe2001") == (0, "roe2001: pdfs/roe2001.pdf\n")
    assert run(p, "none", "roe2001", "--why", "x") == 1 and run(p, "none", "ghost", "--why", "x") == 1
    assert run(p, "none", "smith2019", "--why", "  ") == 2


def test_a_lost_file_that_is_gone_for_good(p, tmp_path, capsys):
    complete(p, tmp_path)
    assert run(p, "add", put(tmp_path / "r.pdf", pdf("A report")), "--name", "r") == 0
    assert run(p, "none", "sources/r.pdf", "--why", "a duplicate") == 1      # it is there
    for name in ("sources/r.pdf", "pdfs/roe2001.pdf"):
        (lit(p) / name).unlink()
    assert run(p, "none", "sources/r.pdf", "--why", "a duplicate, deleted") == 0
    assert run(p, "none", "roe2001", "--why", "a book, withdrawn") == 0
    code, out = check(p, capsys)
    assert code == 0 and "2 lost files settled with `none`" in out and "lost (" not in out
    assert sorted(rows(p)) == ["pdfs/act1998.html", "pdfs/roe2001.pdf", "pdfs/smith2019.pdf", "sources/r.pdf"]
    assert [x[:2] for x in reasons(p)] == [("", "sources/r.pdf"), ("roe2001", "pdfs/roe2001.pdf")]   # beside each
    assert record(p)[-1]["dropped"] == "a book, withdrawn"                    # the record's line comes last
    assert run(p, "add", tmp_path / "g.pdf", "--key", "roe2001") == 0 and check(p, capsys)[0] == 0     # found after all


# -- needs -----------------------------------------------------------------------------------------------------------

def test_needs_writes_the_list_and_removes_it_when_it_would_be_empty(p, tmp_path, capsys):
    path = lit(p) / "inbox" / "needs_download.md"
    assert run(p, "needs") == 0 and f"3 references to download, in {path}" in capsys.readouterr().out
    text = path.read_text()
    assert text.startswith("<!-- generated by") and str(path.parent) in text
    assert "- `smith2019`: Smith, Jane; Poe, Ann (2019). Widgets in Small Towns: A Field Study. " \
        "<https://doi.org/10.1234/w.1>" in text
    assert "- `act1998`: (1998). The Town Widgets Act. No DOI or URL in the .bib." in text
    (lit(p) / "inbox" / "smith paper (2).pdf").write_bytes(WIDGETS)           # the user saved it, under its own name
    assert run(p, "add", lit(p) / "inbox" / "smith paper (2).pdf", "--key", "smith2019", "--origin", "user") == 0
    assert run(p, "needs") == 0 and "smith2019" not in path.read_text()
    complete(p, tmp_path)
    assert run(p, "needs") == 0 and not path.exists() and "nothing to download" in capsys.readouterr().out
    assert (lit(p) / "inbox" / "smith paper (2).pdf").is_file()


def test_needs_keeps_the_list_while_the_manuscript_cant_be_read(p, tmp_path, capsys):
    assert run(p, "needs") == 0
    shutil.rmtree(p / "paper")
    shutil.rmtree(p / "slides")
    assert run(p, "needs") == 1 and (lit(p) / "inbox" / "needs_download.md").is_file()
    assert "as far as could be checked" in capsys.readouterr().out


def test_needs_in_a_worktree_is_in_the_main_checkout(p):
    wt = linked(p)
    assert run(wt, "needs") == 0 and (lit(p) / "inbox" / "needs_download.md").is_file()
    assert not (lit(wt) / "inbox").exists()


# -- check_bib.py's line ---------------------------------------------------------------------------------------------

def bib(p, capsys):
    capsys.readouterr()
    code = check_bib.main(["--project", str(p)])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_check_bib_counts_the_references_without_a_copy_and_writes_nothing(p, tmp_path, capsys):
    code, out = bib(p, capsys)
    assert code == 0 and "no stored copy: 3 cited references (sources.py check lists them)" in out
    assert not (lit(p) / "sources").exists() and not (lit(p) / "sources.csv").exists()
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    assert run(p, "none", "roe2001", "--why", "a book") == 0
    assert "no stored copy: 1 cited reference (" in bib(p, capsys)[1]
    complete_rest = put(tmp_path / "a.html", html("The Town Widgets Act"))
    assert run(p, "add", complete_rest, "--key", "act1998") == 0 and "stored copy" not in bib(p, capsys)[1]


def test_check_bibs_exit_never_changes_for_the_library(p, capsys):
    (lit(p) / "sources.csv").write_text("damaged\nfile\n")
    code, out = bib(p, capsys)
    assert code == 0 and "check_bib: warning: stored copies not checked: " in out
    (p / "paper" / "main.tex").write_text("\\cite{ghost2020}\\bibliography{refs}")
    (lit(p) / "sources.csv").unlink()
    code, out = bib(p, capsys)
    assert code == 1 and "missing from .bib: ghost2020" in out and "no stored copy: 2 cited references" in out


def test_the_index_columns_are_the_specs():
    assert source_library.COLUMNS == ("file", "key", "title", "url", "origin", "saved", "bytes", "sha256", "note")
    assert sha(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


# -- review fixes ----------------------------------------------------------------------------------------------------

def test_a_link_in_the_library_is_no_stored_copy(p, tmp_path, capsys):
    complete(p, tmp_path)
    f = lit(p) / "pdfs" / "smith2019.pdf"
    elsewhere = put(tmp_path / "zotero" / "smith.pdf", WIDGETS)
    f.unlink()
    f.symlink_to(elsewhere)
    code, out = check(p, capsys)
    assert code == 1 and "pdfs/smith2019.pdf: a link, not a stored copy" in out
    assert check(p, capsys, "smith2019")[0] == 1
    elsewhere.unlink()                                                      # the link leads nowhere now
    code, out = check(p, capsys)
    assert code == 1 and "lost (1)" in out and "pdfs/smith2019.pdf: a link that leads to no file" in out
    code, out = check(p, capsys, "smith2019")
    assert code == 1 and "lost" in out
    put(elsewhere, WIDGETS)
    assert run(p, "index") == 0 and not f.is_symlink() and check(p, capsys)[0] == 0


def test_odd_names_in_a_worktrees_own_folder_are_named(p, capsys):
    wt = linked(p)
    put(lit(wt) / "sources" / os.fsdecode(b"M\xfcller 2001.pdf"), WIDGETS)    # a Latin-1 name, from an old zip
    put(lit(wt) / "sources" / "plain.pdf", GIZMOS)
    code, out = check(wt, capsys)
    assert code == 1 and "ller 2001.pdf: in this worktree's own folder" in out
    capsys.readouterr()
    assert run(wt, "index") == 1
    assert "ller 2001.pdf: in this worktree's own folder" in capsys.readouterr().out


@pytest.mark.parametrize("damage", ["cp1252", "nul"])
def test_an_index_in_another_encoding_is_an_error_with_a_message(p, tmp_path, capsys, damage):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--title", "Caf\u00e9 towns") == 0
    good = check_bib.main(["--project", str(p)])
    path = lit(p) / "sources.csv"
    text = path.read_text(encoding="utf-8")
    path.write_bytes(text.replace("\n", "\r\n").encode("cp1252") if damage == "cp1252" else text.encode() + b"\x00\n")
    for args in (("check",), ("index",)):
        capsys.readouterr()
        assert run(p, *args) == 2
        assert str(path) in capsys.readouterr().err
    assert check_bib.main(["--project", str(p)]) == good
    assert "stored copies not checked" in capsys.readouterr().err


def test_a_lost_name_is_told_from_another_file_that_differs_only_by_case(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "r.pdf", pdf("A report")), "--name", "Report") == 0
    (lit(p) / "sources" / "Report.pdf").unlink()
    put(lit(p) / "sources" / "report.pdf", pdf("Another document"))
    if (lit(p) / "sources" / "REPORT.pdf").exists():
        pytest.skip("this disk doesn't tell cases apart")
    code, out = check(p, capsys)
    assert code == 1 and "sources/Report.pdf: gone" in out


def test_index_says_when_it_left_a_file_out(p, capsys):
    put(lit(p) / "pdfs" / "a\nb.pdf", WIDGETS)
    capsys.readouterr()
    assert run(p, "index") == 1 and "left out" in capsys.readouterr().out
