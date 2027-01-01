"""Storing in lit's collection (collection wiring spec §4.3): each form that `sources.py add` can be given, what stays
out of the collection and why, a stop at each write, and what stops the command. The lit is this checkout's, in a
process of its own; the collection is a scratch folder."""
import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

import source_collection
import source_library
from build_fixture import git, write
from shared_kit import PAPER, Collection, add, add_here, clone, declare
from source_library import Library
from sources_kit import (GIZMOS, WIDGETS, all_rows, html, linked, names, pdf, project, put, record, rows, run, sha,
                         stop_at)
from test_sources_collection import away, said

BETTER = pdf("Widgets in Small Towns: A Field Study", "the published version")
REPORT = pdf("The widget report of an invented town")
AS_ROOT = os.geteuid() == 0
WAYS = ("a file", "a link", "a linked folder", "a link to a link")


@pytest.fixture
def coll(tmp_path, monkeypatch):
    return Collection(tmp_path, monkeypatch)


@pytest.fixture
def p(tmp_path, coll):
    out = project(tmp_path / "proj")
    declare(out)
    return out


def lit(p):
    return p / "notes" / "lit"


def named(coll, data):
    """The names, in projects, that the collection has for some bytes, each with whether it is a project's own file."""
    return {(e["from"].get("path"), e.get("own", False)) for e in coll.events() if e["sha256"] == sha(data)}


def only_there(p, coll, name, data, ext="pdf") -> bool:
    """A file is in the collection and in no folder of the project, with its row and this computer's line, and
    opens."""
    line = [x for x in record(p) if x.get("file") == name][-1]
    assert coll.path(data, ext).read_bytes() == data and not coll.path(data, ext).is_symlink()
    assert not os.path.lexists(lit(p) / name) and rows(p)[name]["sha256"] == line["sha256"] == sha(data)
    assert line["collected"] is True and f"notes/lit/{name}" in {n for n, _ in named(coll, data)}
    return True


def stays(p, coll, name, data) -> str:
    """A file is stored in the project's folder, and no byte nor word of it is in the collection; what this computer's
    record says of why it has to stay out."""
    assert (lit(p) / name).read_bytes() == data and not (lit(p) / name).is_symlink()
    assert not list((coll.folder / "files").glob(f"{sha(data)}*")) and named(coll, data) == set()
    return next((x["stays"] for x in record(p) if x["sha256"] == sha(data) and x.get("stays")), "")


def led(way, root, src) -> Path:
    """A path that leads to a file."""
    one, folder, two = root / "one.pdf", root / "via", root / "two.pdf"
    if way != "a file":
        one.symlink_to(src)
        folder.symlink_to(src.parent, target_is_directory=True)
        two.symlink_to(one)
    return {"a file": src, "a link": one, "a linked folder": folder / src.name, "a link to a link": two}[way]


# -- a new file --------------------------------------------------------------------------------------------------------

def test_a_new_paper_goes_into_the_collection_only(p, coll, tmp_path, capsys):
    src = put(tmp_path / "given" / "w.pdf", WIDGETS)
    code, out, err = said(p, capsys, "add", src, "--key", "smith2019", "--url", "https://example.org/w.pdf")
    assert (code, err) == (0, "") and "stored as notes/lit/pdfs/smith2019.pdf (only in lit's collection)" in out
    assert only_there(p, coll, "pdfs/smith2019.pdf", WIDGETS) and names(p) == [] and src.is_file()
    assert [c.split()[:2] for c in coll.calls] == [["collection", x] for x in ("path", "put", "extract")]
    about, stored = record(p)
    assert about["storing"] == "pdfs/smith2019.pdf" and "file" not in about and "storing" not in stored
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(WIDGETS)}\n"
    assert "text: 1 passage in 1 paper" in coll.lit("collection", "text", "invented text")
    row = rows(p)["pdfs/smith2019.pdf"]
    assert (row["origin"], row["url"], row["bytes"]) == ("web", "https://example.org/w.pdf", str(len(WIDGETS)))


def test_the_same_file_again_writes_no_second_row_or_event(p, coll, capsys):
    for _ in range(2):
        assert add(p, WIDGETS, "--key", "smith2019") == 0
    assert "stored already, as notes/lit/pdfs/smith2019.pdf" in capsys.readouterr().out
    assert len(all_rows(p)) == len(coll.events()) == 1 and only_there(p, coll, "pdfs/smith2019.pdf", WIDGETS)


def test_the_library_is_not_locked_while_lit_reads_the_text(p, coll, monkeypatch):
    free = []

    def extract(sha):
        with Library(p).writing(wait=0):
            free.append(sha)
        return ""
    monkeypatch.setattr(source_collection, "extract", extract)
    assert add(p, WIDGETS, "--key", "smith2019") == 0 and free == [sha(WIDGETS)]


def only_for(coll, command: str, then: str) -> None:
    """lit as it is, but for one command of `lit collection`."""
    real = coll.home / "real"
    if not real.exists():
        shutil.copy(coll.home / "bin" / "lit", real)
    coll.launcher(f'if [ "$2" = {command} ]; then cat > /dev/null\n{then}\nfi\nexec "{real}" "$@"')


@pytest.mark.parametrize("then", ["echo 'lit: no pdftotext here' >&2; exit 2", "sleep 5; exit 0"])
def test_a_file_without_a_text_is_stored_all_the_same(p, coll, monkeypatch, capsys, then):
    monkeypatch.setattr(source_collection, "EXTRACT_S", 1)
    only_for(coll, "extract", then)
    code, out, _ = said(p, capsys, "add", put(p.parent / "w.pdf", WIDGETS), "--key", "smith2019")
    assert code == 0 and "lit's collection has no text of it to search: " in out
    assert only_there(p, coll, "pdfs/smith2019.pdf", WIDGETS)


def word(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>An invented memo</w:t></w:r></w:p>"
                                        "</w:body></w:document>")
    return path


def test_a_word_file_goes_there_and_keeps_its_extension(p, coll, tmp_path, capsys):
    src = word(tmp_path / "given" / "memo.docx")
    assert run(p, "add", src, "--name", "memo") == 0
    assert only_there(p, coll, "sources/memo.docx", src.read_bytes(), "docx")
    assert run(p, "add", lit(p) / "sources" / "memo.docx", "--name", "the-memo") == 0
    assert only_there(p, coll, "sources/the-memo.docx", src.read_bytes(), "docx")


@pytest.mark.parametrize("name, data, words", [
    ("a.html", html(), "web pages"), ("a.png", b"\x89PNG\r\n\x1a\n" + b"x" * 40, "images"),
    ("a.rtf", b"{\\rtf1 An invented memo on widgets}", "this kind of")])
def test_another_kind_is_stored_in_the_project_only(p, coll, tmp_path, capsys, name, data, words):
    code, out, _ = said(p, capsys, "add", put(tmp_path / "given" / name, data), "--name", "a", "--anyway")
    assert code == 0 and f"the collection doesn't take {words}" in out and "stored in the project only" in out
    assert [Path(n).stem for n in names(p)] == ["a"] and coll.events() == [] and len(coll.calls) == 1
    assert "not in the collection" not in said(p, capsys, "check")[1]


# -- where a file really is (spec §4.3, §10 question 1) ----------------------------------------------------------------

def neighbor(tmp_path) -> Path:
    """Another project. lit tells projects by their name and first commit, so this one has its own."""
    q = project(tmp_path / "other").rename(tmp_path / "other" / "gizmo-study")
    git(q, "commit", "-q", "--amend", "-m", "the gizmo study's first commit")
    return q


def other(tmp_path, place, data, name="x.pdf") -> Path:
    """A file in a folder outside this project: in a project that is in, out, undeclared, or in and has it as private;
    or in no project."""
    if place == "no project":
        return put(tmp_path / "given" / name, data)
    q = neighbor(tmp_path)
    if place != "undeclared":
        declare(q, "out" if place == "out" else "in")
    if place == "private":
        assert run(q, "add", put(tmp_path / "secret.pdf", data), "--name", "secret", "--private") == 0
    return put(q / "drafts" / name, data)


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("place", ["in", "out", "undeclared", "private", "no project"])
def test_the_place_that_a_file_is_really_in_decides(p, coll, tmp_path, capsys, place, way):
    src = other(tmp_path, place, REPORT)
    path = led(way, tmp_path, src)
    code, out, _ = said(p, capsys, "add", path, "--name", "report")
    assert code == 0 and src.read_bytes() == REPORT and path.is_file()
    if place in ("in", "no project"):
        assert only_there(p, coll, "sources/report.pdf", REPORT) and names(p) == []
        assert named(coll, REPORT) == {("notes/lit/sources/report.pdf", place == "in")}         # a draft of the other's
        return
    why = stays(p, coll, "sources/report.pdf", REPORT)
    assert why and f"stays out of lit's collection, stored in the project only: {why}" in out
    assert ("has it as private" if place == "private" else "in another project") in why
    code, out, _ = said(p, capsys, "check")
    assert "not in the collection" not in out and "not in the index" not in out
    assert sha(REPORT) in said(p, capsys, "private")[1]
    assert run(p, "add", lit(p) / "sources" / "report.pdf", "--name", "report-b") == 0        # a file of its own by now
    assert stays(p, coll, "sources/report-b.pdf", REPORT) == why


@pytest.mark.parametrize("place", ["in", "out", "undeclared", "private"])
def test_a_file_in_a_worktree_of_another_project(p, coll, tmp_path, capsys, place):
    src = other(tmp_path, place, REPORT)
    tree = put(linked(src.parents[1]) / "x.pdf", REPORT)
    src.unlink()
    assert run(p, "add", tree, "--name", "report") == 0
    assert only_there(p, coll, "sources/report.pdf", REPORT) if place == "in" else \
        stays(p, coll, "sources/report.pdf", REPORT)


@pytest.mark.parametrize("where", ["paper", "drafts"])
def test_a_draft_of_a_kit_project_outside_git_that_has_not_declared_itself_stays_out(p, coll, tmp_path, capsys, where):
    """lit counts a folder with .claude/research.yml as a project where no .git is above it: one that hasn't declared
    itself, whose files aren't taken (review finding P1)."""
    q = project(tmp_path / "other" / "gizmo-study", repo=False)
    src = put(q / where / "draft.pdf", WIDGETS)
    code, out, err = said(p, capsys, "add", src, "--key", "smith2019")
    assert code == 0 and "no lit.toml" in stays(p, coll, "pdfs/smith2019.pdf", WIDGETS)


@pytest.mark.parametrize("damage", ["the index", "the record"])
def test_a_project_whose_private_files_cannot_be_told_has_them_all(p, coll, tmp_path, capsys, damage):
    src = other(tmp_path, "in", REPORT)
    if damage == "the index":
        put(lit(src.parents[1]) / "sources.csv", b"damaged\nfile\n")
    elif AS_ROOT:
        pytest.skip("root reads any file")
    else:
        put(src.parents[1] / ".git" / "research-kit" / "sources.jsonl", b"{}\n").chmod(0)
    assert run(p, "add", src, "--name", "report") == 0
    assert "can't be told" in stays(p, coll, "sources/report.pdf", REPORT)


def test_bytes_that_this_project_has_as_private_under_another_name_are_said_to_be_so(p, coll, capsys):
    """Another computer's row gives roe2001's appendix these bytes, and roe2001 is private here: a copy elsewhere in
    this project stays out, and the reason says that this project has them as private, without naming it as another
    (review finding R1)."""
    assert add_here(p, WIDGETS, "--key", "roe2001", "--private", "--anyway") == 0
    index = lit(p) / "sources.csv"
    head = "" if index.is_file() else "file,key,title,url,origin,saved,bytes,sha256,note\n"
    with index.open("a") as fh:
        fh.write(f"{head}pdfs/roe2001--appendix.pdf,roe2001,,,user,2026-12-31,{len(GIZMOS)},{sha(GIZMOS)},\n")
    assert run(p, "add", put(p / "drafts" / "g.pdf", GIZMOS), "--name", "gizmos") == 0
    why = stays(p, coll, "sources/gizmos.pdf", GIZMOS)
    assert why == "this project has the same bytes as private, under another name"


def test_a_path_that_is_no_text_stays_out(p, coll, tmp_path, capsys):
    """lit's input is JSON in UTF-8, which can't say it."""
    try:
        src = put(tmp_path / os.fsdecode(b"m\xfcller.pdf"), REPORT)
    except OSError:
        pytest.skip("this disk takes no such name")
    assert run(p, "add", src, "--name", "report") == 0
    assert "no text" in stays(p, coll, "sources/report.pdf", REPORT)


def test_a_link_that_leads_to_no_file_stores_nothing(p, coll, tmp_path, capsys):
    (tmp_path / "gone.pdf").symlink_to(tmp_path / "nowhere.pdf")
    code, _, err = said(p, capsys, "add", tmp_path / "gone.pdf", "--name", "report")
    assert code == 2 and "a link that leads to no file" in err
    assert names(p) == [] and all_rows(p) == [] and coll.events() == []


@pytest.mark.parametrize("place", ["no project", "out"])
def test_a_link_in_the_library_s_folder_that_add_names(p, coll, tmp_path, capsys, place):
    """Its file goes into the collection, and the link goes: a copy in its place would count as the project's own."""
    src = other(tmp_path, place, REPORT)
    link = lit(p) / "sources" / "it.pdf"
    link.parent.mkdir(parents=True)
    link.symlink_to(src)
    code, out, _ = said(p, capsys, "add", link, "--name", "report")
    assert code == 0 and src.read_bytes() == REPORT and not os.path.lexists(link)
    if place == "out":
        assert stays(p, coll, "sources/report.pdf", REPORT)
        return
    assert "the link notes/lit/sources/it.pdf was removed" in out
    assert only_there(p, coll, "sources/report.pdf", REPORT) and names(p) == []
    assert named(coll, REPORT) == {("notes/lit/sources/report.pdf", False)}


def test_index_puts_no_file_in_the_collection_that_a_link_in_the_folder_leads_to(p, coll, tmp_path, capsys):
    """No one named it: a link met while walking a folder is never followed there, now or by a later command."""
    src = other(tmp_path, "no project", REPORT)
    link = lit(p) / "sources" / "it.pdf"
    link.parent.mkdir(parents=True)
    link.symlink_to(src)
    assert "sources/it.pdf: a link, not a stored copy; `add` it by this name" in said(p, capsys, "check")[1]
    assert run(p, "index") == 0 and rows(p)["sources/it.pdf"]["sha256"] == sha(REPORT)
    assert "through a link" in stays(p, coll, "sources/it.pdf", REPORT)
    assert "not in the collection" not in said(p, capsys, "check")[1]
    coll.lit("collection", "add", p)
    assert stays(p, coll, "sources/it.pdf", REPORT)


@pytest.mark.parametrize("name", ["sources/it.pdf", "pdfs/smith2019.pdf"])
def test_a_link_that_index_meets_stays_out_also_when_it_leads_into_the_project(p, coll, capsys, name):
    """A draft elsewhere in the project, reached through a link in the library's folder: no one named it, so it stays
    out, and a link at a cited paper's place never puts a draft there (review finding P2)."""
    src = put(p / "drafts" / "mine.pdf", REPORT)
    link = lit(p) / name
    link.parent.mkdir(parents=True)
    link.symlink_to(src)
    assert "puts a copy in its place that stays out of the collection" in said(p, capsys, "check")[1]
    run(p, "index")
    run(p, "collect")
    assert f"it came through a link, from {src}" == stays(p, coll, name, REPORT)


@pytest.mark.parametrize("to", ["a paper of the library", "a paper of a lit run"])
def test_a_link_that_index_meets_to_a_file_of_the_library_or_of_a_run_marks_no_bytes(p, coll, capsys, to):
    """The file that the link leads to is judged by its own place, as the library's or the run's: index marks no bytes
    to stay out, and collect puts the library's paper in (re-check of P2)."""
    if to == "a paper of the library":
        assert add_here(p, WIDGETS, "--key", "smith2019") == 0
        data, src = WIDGETS, lit(p) / "pdfs" / "smith2019.pdf"
    else:
        data, src = PAPER, coll.run(p, PAPER, keep=True) / "pdfs" / "W0001.pdf"
    (lit(p) / "sources").mkdir(exist_ok=True)
    (lit(p) / "sources" / "alias.pdf").symlink_to(src)
    run(p, "index")
    assert not any(x.get("stays") for x in record(p)), record(p)
    assert said(p, capsys, "collect")[0] == 0 and coll.path(data).read_bytes() == data

@pytest.mark.parametrize("how", ["out", "undeclared"])
def test_a_named_link_added_before_the_project_joins_goes_in_once_it_does(p, coll, tmp_path, monkeypatch, capsys,
                                                                          how):
    """The user's answer to spec §10 question 1 lets in the file of a link that a person named: its real place decides,
    whether or not the project is in yet (review finding P5)."""
    away(coll, how, p, monkeypatch)
    path = led("a link", tmp_path, other(tmp_path, "no project", REPORT))
    assert run(p, "add", path, "--name", "report") == 0 and names(p) == ["sources/report.pdf"]
    assert not any(x.get("stays") for x in record(p))
    declare(p)
    assert run(p, "collect") == 0 and coll.path(REPORT).read_bytes() == REPORT


@pytest.mark.parametrize("how", ["out", "undeclared", "unset", "no lit"])
def test_a_file_from_elsewhere_stays_out_also_once_this_project_joins(p, coll, tmp_path, monkeypatch, capsys, how):
    """Later no command can tell where the copy in the folder came from, so the record says it from the start."""
    home = os.environ["LIT_HOME"]
    away(coll, how, p, monkeypatch)
    src = other(tmp_path, "out", REPORT)
    assert run(p, "add", src, "--name", "report") == 0 and add(p, WIDGETS, "--key", "smith2019") == 0
    tree = put(linked(p) / "x.pdf", GIZMOS)
    assert run(p, "add", tree, "--name", "gizmos") == 0                     # its own worktree is no other project
    assert {x["sha256"] for x in record(p) if x.get("stays")} == {sha(REPORT)}
    monkeypatch.setenv("LIT_HOME", home)
    coll.set(coll.folder)
    declare(p)
    out = said(p, capsys, "check")[1]
    assert "not in the collection (2)" in out and "  sources/report.pdf\n" not in out
    assert run(p, "add", lit(p) / "sources" / "report.pdf", "--name", "report") == 0
    assert "another project" in stays(p, coll, "sources/report.pdf", REPORT)


# -- private -----------------------------------------------------------------------------------------------------------

def test_a_private_file_is_stored_in_the_project(p, coll, tmp_path, capsys):
    src = put(tmp_path / "given" / "r.pdf", REPORT)
    code, out, _ = said(p, capsys, "add", src, "--name", "report", "--private")
    assert code == 0 and "lit's collection" not in out and names(p) == ["sources/report.pdf"] and coll.events() == []
    assert run(p, "add", src, "--name", "report") == 0                      # it stays private
    assert names(p) == ["sources/report.pdf"] and coll.events() == [] and all_rows(p) == []


@pytest.mark.parametrize("given", ["the file", "its name in the library", "the collection's file"])
def test_private_for_a_file_that_the_collection_has(p, coll, tmp_path, capsys, given):
    assert add(p, REPORT, "--name", "report") == 0
    before = coll.snapshot()
    path = {"the file": p.parent / "given" / "given.pdf", "its name in the library": lit(p) / "sources" / "report.pdf",
            "the collection's file": coll.path(REPORT)}[given]
    code, out, _ = said(p, capsys, "add", path, "--name", "report", "--private")
    assert code == 0 and f"lit collection exclude {sha(REPORT)} --why" in out and "deletes no file" in out
    assert (lit(p) / "sources" / "report.pdf").read_bytes() == REPORT and coll.snapshot() == before
    last = record(p)[-1]
    assert last["private"] is True and "collected" not in last


# -- what add can be given ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("tree", [False, True])
def test_a_source_becomes_a_cited_paper_by_its_name_in_the_library(p, coll, capsys, tree):
    assert add(p, GIZMOS, "--name", "report", "--url", "https://example.org/g.pdf") == 0
    at = linked(p) if tree else p
    code, out, _ = said(at, capsys, "add", lit(at) / "sources" / "report.pdf", "--key", "roe2001")
    assert code == 0 and "sources/report.pdf is now notes/lit/pdfs/roe2001.pdf (only in lit's collection)" in out
    assert names(p) == [] and coll.path(GIZMOS).read_bytes() == GIZMOS
    row = rows(at)["pdfs/roe2001.pdf"]
    assert (row["key"], row["url"], row["sha256"]) == ("roe2001", "https://example.org/g.pdf", sha(GIZMOS))
    last = record(p)[-1]
    assert (last["was"], last["file"], last["collected"]) == ("sources/report.pdf", "pdfs/roe2001.pdf", True)
    assert {n for n, _ in named(coll, GIZMOS)} == {"notes/lit/sources/report.pdf", "notes/lit/pdfs/roe2001.pdf"}
    if not tree:
        assert len(all_rows(p)) == 1 and "report" not in said(p, capsys, "check")[1]


def test_a_name_that_the_library_does_not_have(p, coll, capsys):
    code, _, err = said(p, capsys, "add", lit(p) / "sources" / "no.pdf", "--name", "x")
    assert code == 2 and "no such file" in err and all_rows(p) == [] and record(p) == []


@pytest.mark.parametrize("command", [["--key", "roe2001", "--anyway"], ["--name", "other"]])
def test_the_same_bytes_with_another_key_or_name(p, coll, capsys, command):
    assert add(p, REPORT, "--name", "report") == 0
    code, out, _ = said(p, capsys, "add", p.parent / "given" / "given.pdf", *command)
    assert code == 0 and names(p) == [] and len(all_rows(p)) == 1
    if command[0] == "--key":
        assert only_there(p, coll, "pdfs/roe2001.pdf", REPORT)
    else:                                                                   # as for a file in the folders
        assert "sources/report.pdf keeps its name" in out and only_there(p, coll, "sources/report.pdf", REPORT)
        assert run(p, "add", lit(p) / "sources" / "report.pdf", "--name", "other") == 0
        assert only_there(p, coll, "sources/other.pdf", REPORT)


def test_a_paper_of_a_lit_run_that_is_only_in_the_collection(p, coll, capsys):
    paper = coll.run(p, WIDGETS) / "pdfs" / "W0001.pdf"
    assert not paper.exists()
    code, out, err = said(p, capsys, "add", paper, "--key", "smith2019")
    assert code == 0 and only_there(p, coll, "pdfs/smith2019.pdf", WIDGETS), err
    assert rows(p)["pdfs/smith2019.pdf"]["origin"] == f"lit:{paper.parents[1].name}/W0001"
    code, _, err = said(p, capsys, "add", paper.with_name("W0002.pdf"), "--key", "roe2001")
    assert code == 1 and "W0002 of the run" in err and "Nothing was stored" in err


def test_a_paper_of_a_lit_run_can_be_private_in_the_library(p, coll, capsys):
    paper = coll.run(p, WIDGETS) / "pdfs" / "W0001.pdf"
    code, out, _ = said(p, capsys, "add", paper, "--key", "smith2019", "--private")
    assert code == 0 and f"lit collection exclude {sha(WIDGETS)}" in out and names(p) == ["pdfs/smith2019.pdf"]
    assert named(coll, WIDGETS) == {(None, False)} and all_rows(p) == []


DOE = "@article{doe2019, title = {Invented widget study number 1 in small towns}, author = {Doe, Jane}, year = 2019}\n"


def test_a_run_s_file_that_the_paper_s_line_refused_is_not_stored(p, coll, tmp_path, capsys):
    """Another computer said that W0001's file isn't the paper; this computer still has it in the run's pdfs/. `add`
    of that path asks `lit path`, which doesn't give it, and stores nothing (review finding F1)."""
    with (p / "paper" / "refs.bib").open("a") as fh:
        fh.write(DOE)
    r = coll.run(p, PAPER, keep=True)
    pdfs, kept = r / "pdfs", tmp_path / "kept.pdf"
    (pdfs / "W0001.pdf").rename(kept)
    coll.computer("host-b")
    coll.lit("confirm", r, "W0001", "no")
    coll.computer("host-a")
    kept.rename(pdfs / "W0001.pdf")
    before = coll.events()
    code, out, err = said(p, capsys, "add", pdfs / "W0001.pdf", "--key", "doe2019")
    assert code == 1 and "W0001 of the run" in err and "can't be opened here" in err and "Nothing was stored" in err
    assert names(p) == [] and all_rows(p) == [] and coll.events() == before


def test_a_paper_that_another_project_stored_is_cited_from_the_collection_s_folder(p, coll, tmp_path, capsys):
    q = neighbor(tmp_path)
    declare(q)
    assert add(q, WIDGETS, "--key", "smith2019") == 0
    before = {n: x for n, x in coll.snapshot().items() if n.startswith("files/")}
    assert run(p, "add", coll.path(WIDGETS), "--key", "smith2019") == 0
    assert only_there(p, coll, "pdfs/smith2019.pdf", WIDGETS) and names(p) == []
    assert rows(p)["pdfs/smith2019.pdf"]["origin"] == "collection"
    assert {n: x for n, x in coll.snapshot().items() if n.startswith("files/")} == before
    assert len(coll.events()) == 2


def test_what_the_collection_s_folder_does_not_give(p, coll, tmp_path, capsys):
    q = neighbor(tmp_path)
    declare(q)
    assert add(q, WIDGETS, "--key", "smith2019") == 0
    wrong = put(coll.folder / "files" / f"{'0' * 64}.pdf", GIZMOS)
    for path in (wrong, next((coll.folder / "index").glob("c-*.jsonl"))):
        code, _, err = said(p, capsys, "add", path, "--name", "x", "--anyway")
        assert code == 1 and "isn't one of its documents" in err
    declare(q, "out")
    assert run(q, "check") in (0, 1)                                       # lit tells the collection that it is out
    code, _, err = said(p, capsys, "add", coll.path(WIDGETS), "--key", "smith2019")
    assert code == 1 and "only from projects that are out" in err
    assert names(p) == [] and all_rows(p) == [] and "not stored" not in said(p, capsys, "check")[1]


def test_a_file_in_the_library_s_folder_is_recorded_there_and_stored_in_the_collection_too(p, coll, capsys):
    mine = put(lit(p) / "sources" / "draft.pdf", REPORT)
    code, out, _ = said(p, capsys, "add", mine, "--name", "report")
    assert code == 0 and "lit's collection has it too" in out
    assert names(p) == ["sources/report.pdf"] and coll.path(REPORT).read_bytes() == REPORT
    assert named(coll, REPORT) == {("notes/lit/sources/report.pdf", True)}          # a project's own file
    assert "collected" not in record(p)[-1] and "storing" not in record(p)[-1]


def test_a_file_in_the_folder_with_another_reference_s_bytes_is_this_key_s_file_in_the_collection(p, coll, capsys):
    """Another cited reference's file in the folder has the same bytes: the key gets its own file, in the collection,
    and the given copy goes, as without a collection (found by the random sequences, seed 100801)."""
    assert add_here(p, GIZMOS, "--key", "roe2001") == 0
    given = put(lit(p) / "sources" / "copy.pdf", GIZMOS)
    code, out, err = said(p, capsys, "add", given, "--key", "smith2019", "--anyway")
    assert (code, err) == (0, "") and f"{given} had the same bytes and was removed" in out
    assert names(p) == ["pdfs/roe2001.pdf"] and coll.path(GIZMOS).read_bytes() == GIZMOS
    assert rows(p)["pdfs/smith2019.pdf"]["sha256"] == rows(p)["pdfs/roe2001.pdf"]["sha256"] == sha(GIZMOS)


def test_a_second_place_of_the_bytes_makes_them_the_project_s_own(p, coll, tmp_path):
    """The user's copy of a draft that is in the library: no other project is given it as a paper."""
    assert add_here(p, REPORT, "--name", "report") == 0
    assert run(p, "add", put(tmp_path / "Downloads" / "r.pdf", REPORT), "--name", "report") == 0
    assert ("notes/lit/sources/report.pdf", True) in named(coll, REPORT) and names(p) == ["sources/report.pdf"]


def test_a_file_that_git_tracks_is_refused_before_lit_has_it(p, coll, capsys):
    put(lit(p) / "sources" / "old.pdf", REPORT)
    git(p, "add", "-f", "notes/lit/sources/old.pdf")
    code, _, err = said(p, capsys, "add", lit(p) / "sources" / "old.pdf", "--name", "report")
    assert code == 1 and "git tracks" in err and stays(p, coll, "sources/old.pdf", REPORT) == ""


def test_a_download_goes_once_the_collection_has_it(p, coll, capsys):
    download = put(lit(p) / "inbox" / ".web-w.pdf", WIDGETS)
    assert run(p, "add", download, "--key", "smith2019") == 0
    assert only_there(p, coll, "pdfs/smith2019.pdf", WIDGETS) and not download.exists()
    assert named(coll, WIDGETS) == {("notes/lit/pdfs/smith2019.pdf", False)}
    given = put(lit(p) / "inbox" / "by hand.pdf", GIZMOS)
    assert run(p, "add", given, "--key", "roe2001") == 0
    assert given.is_file() and rows(p)["pdfs/roe2001.pdf"]["origin"] == "user"


def test_a_file_in_a_worktree_s_own_folder_moves_into_the_collection(p, coll):
    wt = linked(p)
    mine = put(lit(wt) / "sources" / "r.pdf", REPORT)
    assert run(wt, "add", mine, "--name", "report") == 0
    assert not mine.exists() and names(p) == [] and rows(wt)["sources/report.pdf"]["sha256"] == sha(REPORT)
    assert coll.path(REPORT).read_bytes() == REPORT and record(p)[-1]["collected"] is True


def test_the_file_that_the_webfetch_hook_saved_goes_there_when_add_names_it(p, coll, tmp_path, monkeypatch):
    from sources_kit import Claude
    from test_sources_collection import fetched
    fetched(p, coll, Claude(tmp_path, monkeypatch), REPORT)
    [name] = names(p)
    assert coll.events() == []
    assert run(p, "add", lit(p) / name, "--name", "report") == 0
    assert coll.path(REPORT).read_bytes() == REPORT and names(p) == ["sources/report.pdf"]


# -- another file for a key --------------------------------------------------------------------------------------------

def test_replace_sets_a_file_in_the_collection_aside_by_its_name(p, coll, tmp_path, capsys):
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    before = (record(p), all_rows(p), coll.snapshot())
    better = put(tmp_path / "b.pdf", BETTER)
    code, _, err = said(p, capsys, "add", better, "--key", "smith2019")
    assert code == 1 and "smith2019 has a file already" in err and "--replace sets it aside" in err
    assert (record(p), all_rows(p), coll.snapshot()) == before
    code, out, _ = said(p, capsys, "add", better, "--key", "smith2019", "--replace")
    assert code == 0 and "pdfs/smith2019.pdf is now pdfs/smith2019--old-1.pdf" in out
    assert only_there(p, coll, "pdfs/smith2019.pdf", BETTER)
    assert only_there(p, coll, "pdfs/smith2019--old-1.pdf", WIDGETS)
    assert names(p) == [] and len(all_rows(p)) == 2
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(BETTER)}\n"


def test_replace_sets_each_file_of_the_key_aside_wherever_it_is(p, coll, tmp_path, capsys):
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    put(lit(p) / "pdfs" / "smith2019-2.pdf", GIZMOS)
    assert run(p, "index") == 0
    assert run(p, "add", put(tmp_path / "b.pdf", BETTER), "--key", "smith2019", "--replace") == 0
    aside = sorted(n for n in rows(p) if "--old-" in n)
    assert aside == ["pdfs/smith2019--old-1.pdf", "pdfs/smith2019--old-2.pdf"] and len(names(p)) == 1
    assert only_there(p, coll, "pdfs/smith2019.pdf", BETTER)
    assert {rows(p)[n]["sha256"] for n in aside} == {sha(WIDGETS), sha(GIZMOS)}


def test_replace_sets_another_computer_s_file_aside(p, coll, tmp_path, capsys):
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    b = clone(p, tmp_path / "b" / "proj")
    coll.computer("host-b")
    away_ = coll.later(WIDGETS)
    code, _, err = said(b, capsys, "add", put(tmp_path / "b.pdf", BETTER), "--key", "smith2019", "--replace")
    assert code == 1 and "not synced here yet" in err and "can't set aside" in err and names(b) == []
    away_.rename(coll.path(WIDGETS))
    assert run(b, "add", tmp_path / "b.pdf", "--key", "smith2019", "--replace") == 0
    assert said(b, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(BETTER)}\n"
    assert {(r["file"], r["sha256"]) for r in all_rows(b)} == {
        ("pdfs/smith2019.pdf", sha(WIDGETS)), ("pdfs/smith2019-2.pdf", sha(BETTER)),     # another computer's row stays
        ("pdfs/smith2019--old-1.pdf", sha(WIDGETS))} and names(b) == []


# -- a stop at each write ----------------------------------------------------------------------------------------------

class Stop(BaseException):
    """The command is killed."""


def stopping(monkeypatch, at: int) -> list[str]:
    """Kill the command before its write number `at`; the writes that it made."""
    done: list[str] = []

    def before(owner, name, counts=lambda *a: True):
        real = getattr(owner, name)

        def write_(*args, **kwargs):
            if counts(*args):
                if len(done) + 1 == at:
                    raise Stop
                done.append(name)
            return real(*args, **kwargs)
        monkeypatch.setattr(owner, name, write_)
    for name in ("log", "put", "_claim", "put_over"):
        before(Library, name)
    before(source_collection, "put")
    before(source_library, "atomic_write")
    before(Path, "unlink", lambda path, *a, **k: os.path.lexists(path))
    return done


def link_in(p, src):
    link = lit(p) / "sources" / "it.pdf"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(src)
    return link


SCENES = {
    "a new file": lambda p: (["add", put(p.parent / "given" / "w.pdf", WIDGETS), "--key", "smith2019"], [WIDGETS]),
    "a download": lambda p: (["add", put(lit(p) / "inbox" / ".web-w.pdf", WIDGETS), "--key", "smith2019"], [WIDGETS]),
    "a link in the folder": lambda p: (
        ["add", link_in(p, put(p.parent / "given" / "w.pdf", WIDGETS)), "--key", "smith2019"], [WIDGETS]),
    "a file in the folder": lambda p: (["add", put(lit(p) / "sources" / "w.pdf", WIDGETS), "--key", "smith2019"],
                                       [WIDGETS]),
    "a source that is cited now": lambda p: (
        ["add", lit(p) / "sources" / "report.pdf", "--key", "roe2001"], [GIZMOS] * (
            1 - add(p, GIZMOS, "--name", "report"))),
    "another file for a key": lambda p: (
        ["add", put(p.parent / "given" / "b.pdf", BETTER), "--key", "smith2019", "--replace"],
        [WIDGETS, BETTER] * (1 - add(p, WIDGETS, "--key", "smith2019"))),
    "a file from a project that is out": lambda p: (
        ["add", other(p.parent, "out", REPORT), "--name", "report"], [REPORT])}


def end_of(p, coll):
    """What an `add` leaves: the rows, the files in the folders, and those in the collection by their names."""
    lib = Library(p)
    lib.read_record()
    lib.read_index(save=False)
    return ([{k: v for k, v in r.items() if k != "note"} for r in all_rows(p)], names(p), sorted(lib.collected()),
            sorted(lib.record.storing), sorted(lib.record.stays))


def sound(p, coll, given):
    """No given bytes are gone, and no row names bytes that are nowhere."""
    found = {sha(f.read_bytes()) for top in (p.parent, coll.folder / "files")
             for f in top.rglob("*") if f.is_file() and ".git" not in f.parts}
    assert {sha(d) for d in given} <= found
    lib = Library(p)
    lib.read_record()
    lib.read_index(save=False)
    here = {(n, lib.sha_of(f)) for n, f in lib.in_folders().items() if f.is_file()} | {*lib.collected()}
    assert {(r["file"], r["sha256"]) for r in all_rows(p)} | {*lib.record.own} <= here
    return here


@pytest.mark.parametrize("scene", SCENES)
def test_a_stop_at_each_write_loses_no_file_and_the_next_command_goes_on(p, coll, tmp_path, monkeypatch, capsys, scene):
    keep = tmp_path.with_name(tmp_path.name + "-kept")

    def save(to):
        shutil.copytree(tmp_path, keep / to, symlinks=True)

    def back(to):
        for d in tmp_path.iterdir():
            shutil.rmtree(d) if d.is_dir() and not d.is_symlink() else d.unlink()
        shutil.copytree(keep / to, tmp_path, symlinks=True, dirs_exist_ok=True)
    command, given = SCENES[scene](p)
    save("start")
    assert run(p, *command) == 0
    end, at = end_of(p, coll), 0
    sound(p, coll, given)
    while True:
        at += 1
        back("start")
        with monkeypatch.context() as m:
            done = stopping(m, at)
            try:
                run(p, *command)
                break
            except Stop:
                pass
        when = f"{scene}, stopped after {done}"
        save(f"stop-{at}")
        for following in (["add"], ["check"], ["index"]):
            back(f"stop-{at}")
            if following == ["check"]:
                was = (record(p), all_rows(p))
                out = said(p, capsys, "check")[1]
                assert (record(p), all_rows(p)) == was, when
                lib = Library(p)
                lib.read_record()
                for name, _ in lib.record.storing:                          # it is named, with what to do
                    assert name in out and ("not stored (" in out or "not in the index (" in out), when
            elif following == ["index"]:
                assert run(p, "index") == 0, when
                out = said(p, capsys, "check")[1]                           # and each file that is stored has its row
                assert "not in the index" not in out and "lost" not in out, when
            sound(p, coll, given)
            if following == ["index"] and "in the folder" in scene:         # it has its row by now, as one found there
                continue
            if run(p, *command) == 0:
                assert end_of(p, coll) == end, when
                continue
            assert not os.path.lexists(command[1]), when                    # it has its new name, and `index` goes on
            assert run(p, "index") == 0 and end_of(p, coll)[1:] == end[1:], when
            sound(p, coll, given)
    assert at > 3
    shutil.rmtree(keep)


def test_an_add_that_stopped_is_named_and_can_be_given_up(p, coll, tmp_path, monkeypatch, capsys):
    only_for(coll, "put", "echo 'lit: the disk is full' >&2; exit 2")
    code, _, err = said(p, capsys, "add", put(tmp_path / "given" / "w.pdf", WIDGETS), "--key", "smith2019")
    assert code == 2 and "the disk is full" in err and names(p) == [] and all_rows(p) == []
    out = said(p, capsys, "check")[1]
    assert "not stored (1): an `add` stopped" in out and "  pdfs/smith2019.pdf\n" in out and "again" in out
    assert run(p, "none", "pdfs/smith2019.pdf", "--why", "not wanted") == 0
    assert "not stored" not in said(p, capsys, "check")[1] and all_rows(p) == []


def test_another_file_under_that_name_ends_a_stopped_add(p, coll, tmp_path, monkeypatch, capsys):
    launcher = (coll.home / "bin" / "lit").read_text()
    only_for(coll, "put", "exit 2")
    assert add(p, WIDGETS, "--key", "smith2019") == 2
    (coll.home / "bin" / "lit").write_text(launcher)
    assert add(p, BETTER, "--key", "smith2019") == 0
    assert "not stored" not in said(p, capsys, "check")[1]
    assert only_there(p, coll, "pdfs/smith2019.pdf", BETTER)


def test_a_stopped_add_s_file_has_its_name_beside_an_older_row_of_this_computer(p, coll, tmp_path, monkeypatch,
                                                                              capsys):
    """A replacement in a worktree stopped once lit had stored the new file, before its row. The main checkout's index
    has the row of the file that the worktree set aside, which this computer replaced: the name is the new file's, and
    no download is asked for (found by the random sequences, seed 224)."""
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    wt = linked(p)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        stop_at(m, Library, "keep")
        run(wt, "add", put(tmp_path / "b.pdf", BETTER), "--key", "smith2019", "--replace")
    lib = Library(p)
    lib.read_record()
    assert sorted(lib.record.storing) == [("pdfs/smith2019.pdf", sha(BETTER))]
    assert coll.path(BETTER).read_bytes() == BETTER and rows(p)["pdfs/smith2019.pdf"]["sha256"] == sha(WIDGETS)
    assert said(p, capsys, "check", "smith2019")[:2] == (0, "smith2019: pdfs/smith2019.pdf, in lit's collection\n")
    assert said(p, capsys, "path", "smith2019")[1] == f"smith2019: {coll.path(BETTER)}\n"
    out = said(p, capsys, "check")[1]
    assert "smith2019 (cited)" not in out and "  pdfs/smith2019.pdf: an `add` stopped before it had written" in out
    assert run(p, "needs") == 0 and "smith2019" not in (lit(p) / "inbox" / "needs_download.md").read_text()


def test_index_tells_the_collection_no_name_of_a_stopped_add_that_is_private_by_now(p, coll, tmp_path, monkeypatch):
    """Another project stored the same bytes."""
    q = neighbor(tmp_path)
    declare(q)
    assert add(q, WIDGETS, "--key", "smith2019") == 0
    with monkeypatch.context() as m, pytest.raises(Stop):
        stopping(m, 2)
        run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019")
    lib = Library(p)
    with lib.writing():
        lib.mark(sha(WIDGETS), private=True)
    before = coll.snapshot()
    assert run(p, "index") == 0 and all_rows(p) == [] and coll.snapshot() == before


def test_index_tells_the_collection_no_name_of_a_stopped_add_whose_bytes_stay_out(p, coll, tmp_path, monkeypatch):
    """lit refused the file for the project that it is in, and the add stopped before its copy was made; another
    project then stored the same bytes. index gives this project no name for them there (review finding P8)."""
    src = other(tmp_path, "out", WIDGETS)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        stop_at(m, Library, "put")
        run(p, "add", src, "--key", "smith2019")
    lib = Library(p)
    lib.read_record()
    assert sorted(lib.record.storing) == [("pdfs/smith2019.pdf", sha(WIDGETS))] and sha(WIDGETS) in lib.record.stays
    q = project(tmp_path / "third").rename(tmp_path / "third" / "widget-survey")
    git(q, "commit", "-q", "--amend", "-m", "the widget survey's first commit")
    declare(q)
    assert add(q, WIDGETS, "--key", "smith2019") == 0
    before = coll.snapshot()
    run(p, "index")
    assert coll.snapshot() == before and all_rows(p) == []



def stopped_out(p, tmp_path, monkeypatch) -> Path:
    """An add of an out project's file that stopped after lit refused it for that project, before its copy was made;
    a third project then stored the same bytes. The file given."""
    src = other(tmp_path, "out", WIDGETS)
    with monkeypatch.context() as m, pytest.raises(KeyboardInterrupt):
        stop_at(m, Library, "put")
        run(p, "add", src, "--key", "smith2019")
    q = project(tmp_path / "third").rename(tmp_path / "third" / "widget-survey")
    git(q, "commit", "-q", "--amend", "-m", "the widget survey's first commit")
    declare(q)
    assert add(q, WIDGETS, "--key", "smith2019") == 0
    return src


def test_check_sends_a_stopped_add_whose_bytes_stay_out_back_to_add(p, coll, tmp_path, monkeypatch, capsys):
    """index gives such an add no row, so check lists it once, as not stored, to be added again, and not as one that
    `index` finishes; the key has no copy, not the third project's (review finding P8, G1)."""
    stopped_out(p, tmp_path, monkeypatch)
    out = said(p, capsys, "check")[1]
    assert "not stored (1): an `add` stopped before it had stored the file" in out and "  pdfs/smith2019.pdf\n" in out
    assert "not in the index" not in out
    assert said(p, capsys, "path", "smith2019")[0] == 1


@pytest.mark.parametrize("then", ["add again", "none"])
def test_a_stopped_add_whose_bytes_stay_out_ends_as_check_says(p, coll, tmp_path, monkeypatch, capsys, then):
    """Run again with the same file, it is stored in the project, and the collection gets no name of this project's
    for it; or `none` says that it isn't wanted. Either way check lists it no more."""
    src = stopped_out(p, tmp_path, monkeypatch)
    before = coll.snapshot()
    if then == "add again":
        assert run(p, "add", src, "--key", "smith2019") == 0
        assert (lit(p) / "pdfs" / "smith2019.pdf").read_bytes() == WIDGETS
    else:
        assert run(p, "none", "pdfs/smith2019.pdf", "--why", "not wanted") == 0
    assert coll.snapshot() == before and "not stored" not in said(p, capsys, "check")[1]

# -- what stops the command, before it writes --------------------------------------------------------------------------

def test_an_unreachable_collection_stops_add_before_it_writes(p, coll, tmp_path, capsys):
    coll.folder.rename(coll.folder.with_name("unmounted"))
    for name, data in (("w.pdf", WIDGETS), ("w.html", html())):
        code, _, err = said(p, capsys, "add", put(tmp_path / "given" / name, data), "--name", "w")
        assert code == 2 and "nothing was stored" in err and "mount" in err
    assert names(p) == [] and all_rows(p) == [] and record(p) == [] and not coll.folder.exists()


@pytest.mark.parametrize("how", ["no lit", "old lit"])
def test_without_lit_add_stops_when_files_are_only_in_the_collection(p, coll, tmp_path, monkeypatch, capsys, how):
    b = clone(p, tmp_path / "b" / "proj")
    assert add(p, WIDGETS, "--key", "smith2019") == 0
    before = (record(p), all_rows(p))
    away(coll, how, p, monkeypatch)
    code, _, err = said(p, capsys, "add", put(tmp_path / "given" / "g.pdf", GIZMOS), "--key", "roe2001")
    assert code == 2 and "nothing was stored" in err and "lit 0.8.0" in err
    assert (record(p), all_rows(p)) == before and names(p) == []
    code, _, err = said(b, capsys, "add", tmp_path / "given" / "g.pdf", "--key", "roe2001")      # a coauthor without it
    assert code == 0 and names(b) == ["pdfs/roe2001.pdf"] and err.count("lit 0.8.0 is needed") == 1


@pytest.mark.parametrize("command", ["path", "put"])
@pytest.mark.parametrize("then", ["echo 'lit: it is broken' >&2; exit 2", "echo '[]'; exit 0", "sleep 5; exit 0"])
def test_trouble_with_lit_stops_add_and_stores_no_copy(p, coll, tmp_path, monkeypatch, capsys, command, then):
    monkeypatch.setattr(source_collection, "WAIT_S", 2)
    only_for(coll, command, then)
    src = put(tmp_path / "given" / "w.pdf", WIDGETS)
    code, _, err = said(p, capsys, "add", src, "--key", "smith2019")
    assert code == 2 and "lit" in err and names(p) == [] and all_rows(p) == [] and src.is_file()
    assert (record(p) == []) == (command == "path")


@pytest.mark.parametrize("code", ["link", "project", "stays", "kind", "bytes", "unreadable", "missing", "out"])
def test_each_of_lit_s_words_for_a_file_not_taken(p, coll, tmp_path, capsys, code):
    """The words are lit's: the kit reads the code. For three the project stores the file; any other stops the
    command."""
    answer = {"project": {"state": "in", "name": "proj", "why": "", "collection": str(coll.folder)}, "files": {
        sha(REPORT): {"state": "no", "path": None, "first": None, "stored": None, "names": [], "refused": {
            "notes/lit/sources/report.pdf": {"code": code, "why": "an invented reason"}}}}}
    only_for(coll, "put", f"cat <<'END'\n{json.dumps(answer)}\nEND\nexit 0")
    done, out, err = said(p, capsys, "add", put(tmp_path / "given" / "r.pdf", REPORT), "--name", "report")
    if code in ("project", "stays", "kind"):
        why = stays(p, coll, "sources/report.pdf", REPORT)
        assert done == 0 and "an invented reason" in out and why == ("" if code == "kind" else "an invented reason")
    else:
        assert done == 1 and "wasn't stored: an invented reason" in err and names(p) == [] and all_rows(p) == []
        assert "not stored (" not in said(p, capsys, "check")[1]


@pytest.mark.parametrize("how", ["arriving", "changed", "unreadable"])
def test_a_file_whose_copy_in_the_collection_is_not_whole_here_is_in_the_project_too(p, coll, tmp_path, capsys, how):
    q = neighbor(tmp_path)
    declare(q)
    coll.computer("host-b")
    assert add(q, REPORT, "--name", "report") == 0
    coll.computer("host-a")
    path = coll.path(REPORT)
    path.chmod(0o644)
    if how == "unreadable":
        if AS_ROOT:
            pytest.skip("root reads any file")
        path.chmod(0)
    else:
        path.write_bytes(REPORT[:50] if how == "arriving" else REPORT + b"changed")
    code, out, err = said(p, capsys, "add", put(tmp_path / "given" / "r.pdf", REPORT), "--name", "report")
    assert code == 0 and "a copy is stored in the project too" in out, err
    assert (lit(p) / "sources" / "report.pdf").read_bytes() == REPORT and "collected" not in record(p)[-1]
    path.chmod(0o644)
    assert path.read_bytes() != REPORT or how == "unreadable"                       # left as it is


def test_a_library_that_is_reached_through_a_link_does_not_use_the_collection(p, coll, tmp_path, capsys):
    (tmp_path / "synced").mkdir()
    lit(p).mkdir(exist_ok=True)
    (lit(p) / "sources").symlink_to(tmp_path / "synced", target_is_directory=True)
    code, out, _ = said(p, capsys, "add", put(tmp_path / "given" / "r.pdf", REPORT), "--name", "report")
    assert code == 0 and "is a link, and lit's collection reads nothing through a link: stored in the project" in out
    assert (tmp_path / "synced" / "report.pdf").read_bytes() == REPORT and coll.events() == []


def test_a_project_that_does_not_use_the_collection_stores_as_before(p, coll, monkeypatch, capsys):
    for how in ("undeclared", "out", "unset"):
        away(coll, how, p, monkeypatch)
        assert add(p, WIDGETS, "--key", "smith2019") == 0
        assert names(p) == ["pdfs/smith2019.pdf"] and coll.events() == []
        assert "lit's collection" not in capsys.readouterr().out
        write(p / "lit.toml", 'collection = "in"\n')
