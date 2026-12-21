"""sources.py add (source library spec §4.2, §10.1): where a file goes and what its row says; a file that is in its
place; a source that becomes a cited one; bytes the library has; --replace; names that clash; what is refused."""
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import source_files
import source_library
from build_fixture import git, write
from kitlib import PLUGIN_ROOT
from source_library import Library
from sources_kit import (BIB, GIZMOS, WIDGETS, WORDS, all_rows, check_out, html, ids, names, pdf, project, put, record,
                         rows, run, sha)

needs_poppler = pytest.mark.skipif(not (shutil.which("pdftotext") and shutil.which("pdfinfo")), reason="needs poppler")


@pytest.fixture
def p(tmp_path):
    return project(tmp_path)


def lit(p):
    return p / "notes" / "lit"


# -- where a file goes -----------------------------------------------------------------------------------------------

def test_where_prints_the_folder_and_makes_it(p, capsys):
    assert run(p / "slides", "where") == 0                               # from a folder of the project
    out = capsys.readouterr().out
    assert out == f"{lit(p) / 'sources'}\n"
    for name in ("pdfs", "sources", "inbox"):
        assert (lit(p) / name / ".gitignore").read_text() == "*\n"


def test_a_cited_paper(p, tmp_path, capsys):
    f = put(tmp_path / "down" / "download.PDF", WIDGETS)
    assert run(p, "add", f, "--key", "smith2019", "--url", "https://example.org/w.pdf") == 0
    assert "stored as notes/lit/pdfs/smith2019.pdf; commit notes/lit/sources.csv" in capsys.readouterr().out
    assert (lit(p) / "pdfs" / "smith2019.pdf").read_bytes() == WIDGETS and f.read_bytes() == WIDGETS
    (row,) = rows(p).values()
    assert row == {"file": "pdfs/smith2019.pdf", "key": "smith2019", "title": "Widgets in Small Towns: A Field Study",
                   "url": "https://example.org/w.pdf", "origin": "web", "saved": source_library.today(),
                   "bytes": str(len(WIDGETS)), "sha256": sha(WIDGETS), "note": ""}
    (line,) = record(p)
    assert {k: line[k] for k in row} == row and line["project"] == ""
    assert (lit(p) / ".gitattributes").read_text() == "sources.csv merge=union\n"


def test_a_source_by_name_a_web_page_and_a_part(p, tmp_path):
    assert run(p, "add", put(tmp_path / "x", html()), "--name", "Widget Register (2020).html") == 0
    assert run(p, "add", put(tmp_path / "a.pdf", pdf("Widgets in Small Towns: A Field Study, appendix")), "--key",
               "smith2019", "--part", "online appendix") == 0
    assert names(p) == ["pdfs/smith2019--online-appendix.pdf", "sources/Widget-Register--2020-.html"]
    got = rows(p)
    assert got["sources/Widget-Register--2020-.html"]["title"] == "The Widget Register"
    assert got["sources/Widget-Register--2020-.html"]["key"] == ""
    assert run(p, "check", "smith2019") == 1                             # an appendix isn't the paper


def test_a_key_with_other_characters_and_the_index_keeps_it(tmp_path):
    p = project(tmp_path)
    write(p / "paper" / "refs.bib", "@misc{town:w/1, title = {Gizmos of the Rural North}}\n"
                                    "@misc{.dot, title = {Gizmos}}\n")
    f = put(tmp_path / "g.pdf", GIZMOS)
    assert run(p, "add", f, "--key", "town:w/1") == 0
    assert names(p) == ["pdfs/town-w-1.pdf"] and rows(p)["pdfs/town-w-1.pdf"]["key"] == "town:w/1"
    assert run(p, "add", put(tmp_path / "h.pdf", pdf("Gizmos, other")), "--key", ".dot") == 0
    assert "pdfs/-dot.pdf" in names(p)                                    # never a hidden file


def test_the_origin(p, tmp_path):
    inbox = put(lit(p) / "inbox" / "paper (3).pdf", WIDGETS)
    assert run(p, "add", inbox, "--key", "smith2019") == 0
    given = put(tmp_path / "given.pdf", GIZMOS)
    assert run(p, "add", given, "--key", "roe2001", "--origin", "user") == 0
    filed = put(lit(p) / "searches" / "2026-12-01-widgets" / "pdfs" / "W0012.pdf", pdf("A third paper"))
    assert run(p, "add", filed, "--name", "third") == 0
    got = rows(p)
    assert [got[n]["origin"] for n in ("pdfs/smith2019.pdf", "pdfs/roe2001.pdf", "sources/third.pdf")] == \
        ["user", "user", "lit:2026-12-01-widgets/W0012"]
    assert inbox.is_file() and filed.is_file()
    assert str(tmp_path) not in (lit(p) / "sources.csv").read_text()      # never a path outside the project


# -- files that are here already -------------------------------------------------------------------------------------

def test_a_download_into_the_folder_is_recorded_in_place_and_then_becomes_a_cited_one(p, capsys):
    f = put(lit(p) / "sources" / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w", "--url", "https://example.org/w.pdf") == 0
    assert "recorded notes/lit/sources/w.pdf" in capsys.readouterr().out and names(p) == ["sources/w.pdf"]
    assert run(p, "add", f, "--name", "widget study", "--url", "https://example.org/v2.pdf") == 0      # renamed
    assert names(p) == ["sources/widget-study.pdf"] and rows(p)["sources/widget-study.pdf"]["url"].endswith("v2.pdf")
    assert run(p, "add", lit(p) / "sources" / "widget-study.pdf", "--key", "smith2019") == 0
    assert names(p) == list(rows(p)) == ["pdfs/smith2019.pdf"]
    assert rows(p)["pdfs/smith2019.pdf"]["url"] == "https://example.org/v2.pdf"
    assert run(p, "check", "smith2019") == 0


def test_bytes_the_library_has_add_nothing_and_fill_what_the_row_lacks(p, tmp_path, capsys):
    a, b = put(tmp_path / "a.pdf", GIZMOS), put(tmp_path / "b.pdf", GIZMOS)
    assert run(p, "add", a, "--name", "gizmos") == 0
    assert run(p, "add", b, "--name", "other-name", "--url", "https://example.org/g.pdf", "--title", "Gizmos") == 0
    assert "stored already, as notes/lit/sources/gizmos.pdf" in capsys.readouterr().out
    assert names(p) == list(rows(p)) == ["sources/gizmos.pdf"]
    row = rows(p)["sources/gizmos.pdf"]
    assert (row["url"], row["title"]) == ("https://example.org/g.pdf", "Gizmos")
    assert run(p, "add", b, "--name", "x", "--url", "https://example.org/other.pdf") == 0
    assert rows(p)["sources/gizmos.pdf"]["url"] == "https://example.org/g.pdf"       # only what it lacked
    assert run(p, "add", b, "--key", "roe2001") == 0                       # and with a key it moves
    assert names(p) == list(rows(p)) == ["pdfs/roe2001.pdf"] and rows(p)["pdfs/roe2001.pdf"]["title"] == "Gizmos"


def test_a_name_for_bytes_stored_under_another_name_says_the_command_that_gives_it(p, tmp_path, capsys):
    """The web-fetch agent's note names the copy in tool-results/ of a file that the hook has stored already (live
    test, 2026-12-17): `add` of that copy with --name keeps the stored file's name, as before, and says the command
    that renames it. A key's file is never named so."""
    assert run(p, "add", put(tmp_path / "a.pdf", GIZMOS), "--name", "webfetch-7") == 0
    capsys.readouterr()
    assert run(p, "add", put(tmp_path / "it's b.pdf", GIZMOS), "--name", "gizmo study") == 0
    out = capsys.readouterr().out
    assert names(p) == ["sources/webfetch-7.pdf"] and "stored already, as notes/lit/sources/webfetch-7.pdf" in out
    (hint,) = [line for line in out.splitlines() if "keeps its name" in line]
    command = shlex.split(hint.split("`")[1])
    assert command[:2] == ["sources.py", "add"] and command[2] == str(lit(p) / "sources" / "webfetch-7.pdf")
    assert run(p, *command[1:]) == 0 and names(p) == ["sources/gizmo-study.pdf"]
    capsys.readouterr()
    assert run(p, "add", tmp_path / "it's b.pdf", "--name", "Gizmo-Study.pdf") == 0
    assert "keeps its name" not in capsys.readouterr().out                 # the name it has
    assert run(p, "add", put(tmp_path / "c.pdf", WIDGETS), "--key", "smith2019") == 0
    capsys.readouterr()
    assert run(p, "add", put(tmp_path / "d.pdf", WIDGETS), "--name", "widgets") == 0
    out = capsys.readouterr().out
    assert "stored already, as notes/lit/pdfs/smith2019.pdf" in out and "keeps its name" not in out


def test_no_rename_command_for_a_file_that_has_the_name_already(p, tmp_path, capsys):
    """A coauthor's row holds sources/report.pdf with other bytes, after this computer stored its own report there:
    `add <that file> --name report` would leave it where it is, so no command is said."""
    assert run(p, "add", put(tmp_path / "a.pdf", GIZMOS), "--name", "report") == 0
    index = lit(p) / "sources.csv"
    theirs = index.read_text().splitlines()[1].replace(sha(GIZMOS), sha(WIDGETS))
    index.write_text(index.read_text() + theirs + "\n")
    capsys.readouterr()
    assert run(p, "add", put(tmp_path / "b.pdf", GIZMOS), "--name", "report") == 0
    out = capsys.readouterr().out
    assert "stored already, as notes/lit/sources/report.pdf" in out and "keeps its name" not in out


def test_the_rename_command_runs_for_a_name_that_starts_with_a_dash_and_is_said_once(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "a.pdf", GIZMOS), "--name", "webfetch-7") == 0
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "study") == 0     # other bytes hold the name
    for name, after in (("-gizmos", "sources/-gizmos.pdf"), ("study", "sources/study-2.pdf")):
        capsys.readouterr()
        assert run(p, "add", put(tmp_path / "b.pdf", GIZMOS), f"--name={name}") == 0
        (hint,) = [line for line in capsys.readouterr().out.splitlines() if "keeps its name" in line]
        assert run(p, *shlex.split(hint.split("`")[1])[1:]) == 0 and after in names(p)
    capsys.readouterr()
    assert run(p, "add", put(tmp_path / "b.pdf", GIZMOS), "--name", "study") == 0
    assert "keeps its name" not in capsys.readouterr().out                 # study-2 is the name it can have


def test_a_second_download_of_the_same_bytes_into_the_folder_leaves_one_file(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "a.pdf", WIDGETS), "--key", "smith2019") == 0
    again = put(lit(p) / "sources" / "again.pdf", WIDGETS)
    assert run(p, "add", again, "--name", "again") == 0
    assert names(p) == list(rows(p)) == ["pdfs/smith2019.pdf"] and "had the same bytes" in capsys.readouterr().out
    again.write_bytes(WIDGETS)
    assert run(p, "add", again, "--key", "smith2019") == 0 and names(p) == ["pdfs/smith2019.pdf"]


def test_a_download_under_the_keys_own_name_beside_the_same_bytes_under_another(p, tmp_path):
    assert run(p, "add", put(tmp_path / "a.pdf", WIDGETS), "--name", "a") == 0
    own = put(lit(p) / "pdfs" / "smith2019.pdf", WIDGETS)
    assert run(p, "add", own, "--key", "smith2019") == 0 and own.is_file()
    assert list(rows(p)) == names(p) == ["pdfs/smith2019.pdf", "sources/a.pdf"]


def test_one_file_for_two_references_is_stored_for_each(p, tmp_path):
    both = pdf("Widgets in Small Towns: A Field Study", "Gizmos of the Rural North")
    f = put(tmp_path / "volume.pdf", both)
    assert run(p, "add", f, "--key", "smith2019") == 0 and run(p, "add", f, "--key", "roe2001") == 0
    assert names(p) == ["pdfs/roe2001.pdf", "pdfs/smith2019.pdf"]
    assert run(p, "check", "smith2019", "roe2001") == 0
    assert [r["title"] for r in rows(p).values()] == ["Gizmos of the Rural North",
                                                      "Widgets in Small Towns: A Field Study"]
    assert run(p, "add", lit(p) / "pdfs" / "roe2001.pdf", "--key", "act1998", "--anyway") == 0   # put right
    assert rows(p)["pdfs/act1998.pdf"]["title"] == "The Town Widgets Act" and "pdfs/roe2001.pdf" not in rows(p)


def test_a_key_that_was_renamed_in_the_bib_takes_its_file_along(p, tmp_path):
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--key", "smith2019") == 0
    (p / "paper" / "refs.bib").write_text(BIB.replace("smith2019", "smith2019widgets"))
    assert run(p, "add", f, "--key", "smith2019widgets") == 0
    assert names(p) == list(rows(p)) == ["pdfs/smith2019widgets.pdf"]


def test_a_symlink_is_copied_as_its_file(p, tmp_path):
    real = put(tmp_path / "real.pdf", WIDGETS)
    for where in (tmp_path / "link.pdf", lit(p) / "sources" / "link.pdf"):
        where.parent.mkdir(parents=True, exist_ok=True)
        where.symlink_to(real)
    assert run(p, "add", lit(p) / "sources" / "link.pdf", "--name", "link") == 0
    kept = lit(p) / "sources" / "link.pdf"
    assert not kept.is_symlink() and kept.read_bytes() == WIDGETS
    assert run(p, "add", tmp_path / "link.pdf", "--key", "smith2019") == 0
    kept = lit(p) / "pdfs" / "smith2019.pdf"
    assert not kept.is_symlink() and kept.read_bytes() == WIDGETS and real.read_bytes() == WIDGETS
    (tmp_path / "dead.pdf").symlink_to(tmp_path / "nowhere")
    assert run(p, "add", tmp_path / "dead.pdf", "--name", "dead") == 2


# -- a key's file, names that clash ----------------------------------------------------------------------------------

def test_a_new_file_for_a_key_that_has_one_is_refused_and_replace_sets_the_old_one_aside(p, tmp_path, capsys):
    files = [pdf("Widgets in Small Towns: A Field Study", f"version {n}") for n in range(3)]
    for n, data in enumerate(files):
        put(tmp_path / f"{n}.pdf", data)
    assert run(p, "add", tmp_path / "0.pdf", "--key", "smith2019") == 0
    assert run(p, "add", tmp_path / "1.pdf", "--key", "smith2019") == 1
    assert "smith2019 has a file already, notes/lit/pdfs/smith2019.pdf" in capsys.readouterr().err
    assert (lit(p) / "pdfs" / "smith2019.pdf").read_bytes() == files[0]
    for n in (1, 2):
        assert run(p, "add", tmp_path / f"{n}.pdf", "--key", "smith2019", "--replace") == 0
    assert names(p) == list(rows(p)) == ["pdfs/smith2019--old-1.pdf", "pdfs/smith2019--old-2.pdf", "pdfs/smith2019.pdf"]
    assert [(lit(p) / n).read_bytes() for n in names(p)] == files
    old = rows(p)["pdfs/smith2019--old-1.pdf"]
    assert old["key"] == "smith2019" and "set aside" in old["note"] and old["sha256"] == sha(files[0])
    assert run(p, "add", put(tmp_path / "page.html", html()), "--key", "smith2019") == 1        # another kind, same key


def test_a_name_that_other_bytes_have_gets_a_number_also_by_case(p, tmp_path):
    for n, name in enumerate(("report", "Report", "REPORT.pdf")):
        assert run(p, "add", put(tmp_path / f"{n}.pdf", pdf(f"Report {n}")), "--name", name) == 0
    assert names(p) == ["sources/REPORT-3.pdf", "sources/Report-2.pdf", "sources/report.pdf"]
    assert len(rows(p)) == 3


def test_two_keys_that_give_one_name_are_refused(tmp_path, capsys):
    p = project(tmp_path)
    write(p / "paper" / "refs.bib", "@misc{a:b, title = {Gizmos}}\n@misc{A-B, title = {Widgets}}\n")
    assert run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--key", "a:b") == 0
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "A-B") == 1
    assert "the keys a:b and A-B give one file name" in capsys.readouterr().err and names(p) == ["pdfs/a-b.pdf"]


def test_private_keeps_the_row_out_of_the_index(p, tmp_path, capsys):
    f = put(tmp_path / "d.pdf", pdf("A draft that isn't public"))
    assert run(p, "add", f, "--name", "draft", "--private") == 0
    assert "--private: not in the index" in capsys.readouterr().out
    assert rows(p) == {} and names(p) == ["sources/draft.pdf"] and record(p)[0]["private"] is True
    assert run(p, "index") == 0 and rows(p) == {}
    assert run(p, "add", f, "--name", "draft") == 0 and rows(p) == {}        # it stays private
    (lit(p) / "sources" / "draft.pdf").unlink()
    assert run(p, "add", f, "--name", "back") == 0 and rows(p) == {}


# -- what is refused -------------------------------------------------------------------------------------------------

REFUSED = {
    "empty": (b"", "d.pdf", "it is empty"),
    "not a pdf": (b"GIF89a....", "d.pdf", "doesn't start with %PDF"),
    "a login page as a pdf": (html(), "d.pdf", "it is a web page, perhaps a login"),
    "a short page": (html(text="Please turn on JavaScript."), "d.html", "characters of visible text"),
    "a robot check": (html("Just a moment..."), "d.html", "a robot check"),
    "an error": (html("404 - Not Found"), "d.html", "an error page"),
}


@pytest.mark.parametrize("case", REFUSED)
def test_what_is_refused_and_its_anyway(p, tmp_path, capsys, case):
    data, name, why = REFUSED[case]
    f = put(tmp_path / name, data)
    assert run(p, "add", f, "--name", "x") == 1
    err = capsys.readouterr().err
    assert why in err and "--anyway" in err and names(p) == [] and f.read_bytes() == data
    assert run(p, "add", f, "--name", "x", "--anyway") == 0
    (row,) = rows(p).values()
    assert "stored with --anyway, though" in row["note"] and (lit(p) / row["file"]).read_bytes() == data


@needs_poppler
def test_a_damaged_pdf_is_refused(p, tmp_path, capsys):
    f = put(tmp_path / "cut.pdf", b"%PDF-1.4\nnot really a pdf\n")
    assert run(p, "add", f, "--key", "smith2019") == 1 and "pdfinfo can't read it" in capsys.readouterr().err
    assert run(p, "add", f, "--key", "smith2019", "--anyway") == 0


@needs_poppler
def test_a_pdf_without_the_references_title_is_refused(p, tmp_path, capsys):
    f = put(tmp_path / "wrong.pdf", GIZMOS)
    assert run(p, "add", f, "--key", "smith2019") == 1
    err = capsys.readouterr().err
    assert '"Widgets in Small Towns: A Field Study", isn\'t in its first 3 pages as one piece' in err and names(p) == []
    assert run(p, "add", f, "--key", "smith2019", "--anyway") == 0


@needs_poppler
def test_a_scan_is_stored_with_a_line_to_look_at_it(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "s.pdf", pdf(scan=True)), "--key", "smith2019") == 0
    assert "not checked: look at its first page (no text in its first 3 pages: a scan?)" in capsys.readouterr().out


@needs_poppler
def test_a_title_and_subtitle_set_apart_on_the_page_pass_the_check(p, tmp_path, capsys):
    apart = pdf("Widgets in Small Towns", "Journal of Field Notes, Volume 3", "A Field Study", "Jane Smith")
    assert run(p, "add", put(tmp_path / "apart.pdf", apart), "--key", "smith2019") == 0
    half = pdf("Widgets in Small Towns", "Jane Smith")
    assert run(p, "add", put(tmp_path / "half.pdf", half), "--key", "smith2019", "--replace") == 1
    assert "isn't in its first 3 pages as one piece" in capsys.readouterr().err


def test_a_word_file_saved_under_another_extension_is_stored_as_docx(p, tmp_path):
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    assert run(p, "add", put(tmp_path / "download.bin", buf.getvalue()), "--name", "widget-ledger") == 0
    assert "sources/widget-ledger.docx" in names(p)
    ole = put(tmp_path / "old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600)
    assert source_files.extension(ole, source_files.kind(ole)) == ".doc"
    zipped_doc = put(tmp_path / "new.doc", buf.getvalue())
    assert source_files.extension(zipped_doc, "word") == ".docx"
    assert source_files.extension(put(tmp_path / "m.docm", buf.getvalue()), "word") == ".docm"


@needs_poppler
@pytest.mark.parametrize("title", ["Do Widgets Matter? Evidence from Towns", "Do Widgets Matter -- Evidence from Towns",
                                   "Do Widgets Matter---Evidence from Towns"])
def test_a_subtitle_after_a_question_mark_or_a_tex_dash_is_split(tmp_path, title):
    f = put(tmp_path / "q.pdf", pdf("Do Widgets Matter", "Town Studies 12 (2020) 1-20", "Evidence from Towns"))
    assert source_files.title_check(f, title)[0] is True


@needs_poppler
def test_title_parts_in_body_sentences_dont_pass(tmp_path):
    f = put(tmp_path / "body.pdf", pdf("Gizmos of the Rural North", "We study widgets in small towns and report",
                                       "what a field study of them finds."))
    assert source_files.title_check(f, "Widgets in Small Towns: A Field Study")[0] is False
    short = put(tmp_path / "short.pdf", pdf("Gizmos of the Rural North", "Policing small towns is hard.",
                                            "A review of gizmos follows."))
    assert source_files.title_check(short, "Policing: A Review")[0] is False
    rev = put(tmp_path / "rev.pdf", pdf("Evidence from Towns", "Town Studies 12 (2020) 1-20", "Do Widgets Matter"))
    assert source_files.title_check(rev, "Do Widgets Matter: Evidence from Towns")[0] is False
    far = put(tmp_path / "far.pdf", pdf("Do Widgets Matter", *["Town Studies twelve, two thousand and twenty"] * 9,
                                        "Evidence from Towns"))
    assert source_files.title_check(far, "Do Widgets Matter: Evidence from Towns")[0] is False


@needs_poppler
def test_a_running_head_with_the_short_title_doesnt_hide_the_real_one(tmp_path):
    f = put(tmp_path / "head.pdf", pdf("Do Widgets Matter", *["filler line of the cover sheet text"] * 12,
                                       "Do Widgets Matter", "Town Studies 12 (2020) 1-20", "Evidence from Towns"))
    assert source_files.title_check(f, "Do Widgets Matter: Evidence from Towns")[0] is True


def test_without_poppler_the_title_is_not_checked(p, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(source_files, "have", lambda tool: False)
    assert run(p, "add", put(tmp_path / "s.pdf", GIZMOS), "--key", "smith2019") == 0
    assert "not checked: look at its first page (poppler isn't installed)" in capsys.readouterr().out


def test_a_key_must_be_in_a_bib(p, tmp_path, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--key", "ghost2020") == 1 and "ghost2020 is in no .bib" in capsys.readouterr().err
    shutil.rmtree(p / "paper")
    assert run(p, "add", f, "--key", "smith2019") == 2
    assert "paper/ isn't attached" in capsys.readouterr().err and names(p) == []


def test_a_reports_bib_counts(tmp_path):
    from build_fixture import CONFIG
    p = project(tmp_path, paper=False, config=CONFIG + 'reports: ["reports/*.md"]\n')
    (p / "slides" / "talk" / "talk.tex").unlink()
    write(p / "reports" / "memo.md", "---\ntitle: x\nbibliography: [cites/memo.bib]\n---\n\nAs @act1998 says.\n")
    write(p / "reports" / "cites" / "memo.bib", BIB)
    assert run(p, "add", put(tmp_path / "a.html", html("The Town Widgets Act")), "--key", "act1998") == 0
    assert names(p) == ["pdfs/act1998.html"]


# -- links -----------------------------------------------------------------------------------------------------------

def test_add_cleans_its_url_and_says_so(p, tmp_path, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w", "--url", "https://u:pw@example.org/w.pdf?token=abc123") == 0
    assert "part of the link was left out" in capsys.readouterr().out
    for text in ((lit(p) / "sources.csv").read_text(), Library(p).record_file.read_text()):
        assert "https://example.org/w.pdf" in text and "abc123" not in text and "pw" not in text
    assert run(p, "add", f, "--name", "w", "--url", "file:///srv/w.pdf") == 2


# -- the command -----------------------------------------------------------------------------------------------------

def test_usage_errors(p, tmp_path, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    for args in (("add", f), ("add", f, "--key", "a", "--name", "b"), ("add", f, "--name", "b", "--part", "x"),
                 ("add", f, "--name", "b", "--replace")):
        with pytest.raises(SystemExit) as e:
            run(p, *args)
        assert e.value.code == 2
    assert run(p, "add", tmp_path / "none.pdf", "--name", "b") == 2 and run(p, "add", tmp_path, "--name", "b") == 2
    assert run(p, "add", f, "--name", "///") == 2
    assert run(tmp_path, "where") == 2 and "no .claude/research.yml found" in capsys.readouterr().err


def test_two_processes_adding_at_once_lose_no_row(p, tmp_path):
    kit = str(PLUGIN_ROOT / "bin" / "kit")
    jobs = []
    for n in range(8):
        f = put(tmp_path / f"{n}.pdf", pdf(f"Report number {n}"))
        jobs.append(subprocess.Popen([kit, "sources.py", "add", str(f), "--name", "report", "--project", str(p)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=os.environ))
    assert [(j.wait(timeout=120), j.stderr.read()) for j in jobs] == [(0, b"")] * 8
    assert len(names(p)) == len(rows(p)) == len(record(p)) == 8
    assert {r["sha256"] for r in rows(p).values()} == {sha((lit(p) / n).read_bytes()) for n in names(p)}


def test_a_held_lock_is_an_error_not_a_lost_write(p, tmp_path):
    with Library(p).writing():
        code = ("import sys; from source_library import Library\n"
                "try:\n    with Library(sys.argv[1]).writing(wait=0.2): pass\n"
                "except Exception as e: print(type(e).__name__, e)")
        r = subprocess.run([sys.executable, "-c", code, str(p)], cwd=PLUGIN_ROOT / "scripts", capture_output=True,
                           text=True, timeout=60)
    assert "KitError another command has been writing the library" in r.stdout


def test_a_long_page_is_stored_whatever_its_words_say(p, tmp_path):
    f = put(tmp_path / "e.html", html("Error Correction in Town Surveys", WORDS + " Access denied. Error."))
    assert run(p, "add", f, "--name", "errors") == 0


# -- review fixes ----------------------------------------------------------------------------------------------------

def where_inbox(p, capsys, name):
    capsys.readouterr()
    assert run(p, "where", "--inbox", name) == 0
    return Path(capsys.readouterr().out.strip())


def test_where_inbox_gives_a_fresh_name_for_a_download_and_never_one_of_the_library(p, capsys):
    first = where_inbox(p, capsys, "report.pdf")
    assert first == lit(p) / "inbox" / ".web-report.pdf" and first.is_file() and first.stat().st_size == 0
    assert where_inbox(p, capsys, "report.pdf") == lit(p) / "inbox" / ".web-report-2.pdf"
    assert where_inbox(p, capsys, "../../x y.pdf").parent == lit(p) / "inbox"
    assert run(p, "where", "--inbox") == 0 and capsys.readouterr().out == f"{lit(p) / 'inbox'}\n"


def test_a_download_in_the_inbox_is_copied_in_and_then_goes(p, tmp_path, capsys):
    f = where_inbox(p, capsys, "w.pdf")
    f.write_bytes(WIDGETS)                                                  # as curl -o writes it
    assert run(p, "add", f, "--key", "smith2019", "--url", "https://example.org/w.pdf") == 0
    out = capsys.readouterr().out
    assert names(p) == ["pdfs/smith2019.pdf"] and not f.exists() and "the download" in out
    assert rows(p)["pdfs/smith2019.pdf"]["origin"] == "web"
    g = where_inbox(p, capsys, "page.html")
    g.write_bytes(html("Just a moment..."))
    assert run(p, "add", g, "--name", "page") == 1 and g.is_file()        # refused: kept, for Claude to look at
    capsys.readouterr()
    run(p, "check")
    assert str(g) in capsys.readouterr().out


def test_a_download_never_overwrites_a_stored_file(p, tmp_path, capsys):
    """The old recipe, curl -o into sources/, replaced a stored file of that name: now nothing names a stored file."""
    assert run(p, "add", put(tmp_path / "r.pdf", pdf("The stored report")), "--name", "report") == 0
    f = where_inbox(p, capsys, "report.pdf")
    f.write_bytes(pdf("Another document"))
    assert run(p, "add", f, "--name", "report") == 0
    assert (lit(p) / "sources" / "report.pdf").read_bytes() == pdf("The stored report")
    assert names(p) == ["sources/report-2.pdf", "sources/report.pdf"]


def test_private_on_bytes_that_the_index_has_writes_no_row_and_keeps_theirs(p, tmp_path, capsys):
    """--private is never dropped: the add writes no row, and the row that is there stays as it is."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    before = (lit(p) / "sources.csv").read_text()
    capsys.readouterr()
    assert run(p, "add", put(tmp_path / "copy.pdf", WIDGETS), "--name", "my notes copy", "--private") == 0
    out = capsys.readouterr().out
    assert "--private: not in the index" in out and "no stored copy now" not in out
    assert (lit(p) / "sources.csv").read_text() == before and record(p)[-1]["private"] is True


def test_a_file_in_a_hidden_folder_of_the_library_is_copied_in(p):
    f = put(lit(p) / "sources" / ".old" / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w") == 0
    assert "sources/w.pdf" in rows(p) and (lit(p) / "sources" / "w.pdf").is_file() and f.is_file()


def test_replace_sets_aside_the_bytes_that_are_there(p, tmp_path):
    """Its row has the sha256 of the file that is set aside: not a coauthor's row's, nor the one it had before it was
    annotated."""
    new = pdf("Widgets in Small Towns: A Field Study", "published version")
    theirs = pdf("Widgets in Small Towns: A Field Study", "a coauthor's print")
    assert run(p, "add", put(tmp_path / "t.pdf", theirs), "--key", "smith2019") == 0
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "x")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(p), str(clone)], check=True)
    shutil.copytree(p / "paper", clone / "paper")
    put(lit(clone) / "pdfs" / "smith2019.pdf", WIDGETS)                     # saved by hand under the usual name
    assert run(clone, "add", put(tmp_path / "n.pdf", new), "--key", "smith2019", "--replace") == 0
    assert rows(clone)["pdfs/smith2019--old-1.pdf"]["sha256"] == sha(WIDGETS)
    path = lit(p) / "pdfs" / "smith2019.pdf"
    path.write_bytes(theirs + b"% a note")                                  # annotated since it was stored
    assert run(p, "add", put(tmp_path / "n.pdf", new), "--key", "smith2019", "--replace") == 0
    assert rows(p)["pdfs/smith2019--old-1.pdf"]["sha256"] == sha(theirs + b"% a note")


def test_a_lost_files_name_is_never_taken_and_the_same_key_replaces_it(p, tmp_path, capsys):
    """A new file never takes the name of this computer's lost one (its row holds the name). When it has the lost one's
    key, `check` reads the lost one as replaced by it; a file without a key stays lost, with a hint for a stored file of
    the same link. The add settles nothing."""
    assert run(p, "add", put(tmp_path / "a.html", html("County codebook 1990")), "--name", "codebook",
               "--url", "https://example.org/county-1990") == 0
    (lit(p) / "sources" / "codebook.html").unlink()
    other = html("State codebook 2004", "Other words of an invented codebook. " * 40)
    assert run(p, "add", put(tmp_path / "b.html", other), "--name", "codebook",
               "--url", "https://example.org/state-2004") == 0
    capsys.readouterr()
    run(p, "check")
    out = capsys.readouterr().out
    assert "lost (1)" in out and "sources/codebook.html: gone" in out and "sources/codebook-2.html" in rows(p)
    again = html("County codebook 1990", "Printed again, with other words. " * 40)
    assert run(p, "add", put(tmp_path / "c.html", again), "--name", "codebook",
               "--url", "https://example.org/county-1990") == 0
    out = capsys.readouterr().out
    assert "replaces" not in out and "sources/codebook-3.html" in out and not record_drops(p)
    run(p, "check")
    out = capsys.readouterr().out
    assert "sources/codebook.html: gone" in out and "replaced by another version" not in out
    assert "sources/codebook-3.html came from the same link: if it is a version of this document, `sources.py none " \
        "sources/codebook.html --why 'replaced by sources/codebook-3.html'` settles the loss" in out
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    capsys.readouterr()
    assert run(p, "add", put(tmp_path / "n.pdf", pdf("Widgets in Small Towns: A Field Study", "again")),
               "--key", "smith2019") == 0
    assert "replaces" not in capsys.readouterr().out and not record_drops(p)
    assert "pdfs/smith2019-2.pdf" in names(p) and run(p, "check", "smith2019") == 0
    (lit(p) / "pdfs" / "smith2019-2.pdf").unlink()                          # the replacing file goes too: both lost
    out = check_out(p)
    assert "pdfs/smith2019.pdf: gone" in out and "pdfs/smith2019-2.pdf: gone" in out


def record_drops(p):
    return [x for x in record(p) if x.get("dropped")]


def test_renaming_a_cited_file_with_name_says_that_its_reference_has_no_copy_now(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    capsys.readouterr()
    assert run(p, "add", lit(p) / "pdfs" / "smith2019.pdf", "--name", "widgets") == 0
    assert "smith2019 has no stored copy now" in capsys.readouterr().out


def test_a_private_share_link_is_stored_without_its_link_and_said(p, tmp_path, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w", "--url", "https://univ-my.sharepoint.com/:b:/g/personal/jdoe/Eab?e=1") == 0
    assert "a private share link: no link stored" in capsys.readouterr().out
    assert rows(p)["sources/w.pdf"]["url"] == "" and "sharepoint" not in Library(p).record_file.read_text()



def test_a_second_copy_of_this_computers_file_uses_its_own_row_never_another_computers(tmp_path, capsys):
    """b's index has a's row and b's own at one name: an add of the same bytes as b's file finds b's row by its bytes,
    and a's title and link go to no row of b's."""
    from sources_kit import two_reports
    a, b, mine_a, mine_b = two_reports(tmp_path)
    assert run(b, "add", put(tmp_path / "again.pdf", mine_b), "--name", "report") == 0
    got = {(r["file"], r["sha256"]): r for r in all_rows(b)}
    assert got["sources/report.pdf", sha(mine_b)]["title"] == "" and got["sources/report.pdf", sha(mine_b)]["url"] == ""
    assert got["sources/report.pdf", sha(mine_a)]["title"] == "a's title"


def test_renaming_this_computers_file_keeps_another_computers_row_of_that_name(tmp_path, capsys):
    from sources_kit import two_reports
    a, b, mine_a, mine_b = two_reports(tmp_path)
    assert run(b, "add", lit(b) / "sources" / "report.pdf", "--name", "b report") == 0
    assert names(b) == ["sources/b-report.pdf"]
    assert ids(b) == sorted([("sources/b-report.pdf", sha(mine_b)), ("sources/report.pdf", sha(mine_a))])


# -- private: what lit's collection leaves out (collection spec §3.2) --------------------------------------------------

def tree(p: Path) -> dict:
    """Every file under notes/lit/ and the record, with its bytes."""
    found = {f: f.read_bytes() for f in lit(p).rglob("*") if f.is_file()}
    path = Library(p).record_file
    return {**found, path: path.read_bytes()} if path.is_file() else found


def test_private_lists_this_computer_s_private_files(p, tmp_path, capsys):
    draft = pdf("A draft that isn't public")
    assert run(p, "add", put(tmp_path / "d.pdf", draft), "--name", "draft", "--private") == 0
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    before = tree(p)
    capsys.readouterr()
    assert run(p, "private") == 0
    assert capsys.readouterr().out == f"{sha(draft)}\n"
    assert tree(p) == before


def test_private_holds_a_private_key_s_file(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--private") == 0
    capsys.readouterr()
    assert run(p, "private") == 0
    assert capsys.readouterr().out == f"{sha(WIDGETS)}\n"


def test_private_with_none(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    capsys.readouterr()
    assert run(p, "private") == 0
    assert capsys.readouterr().out == ""
