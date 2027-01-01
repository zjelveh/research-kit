"""`lit collection add` and `project` (collection spec §3.2, §3.4, §2.6): each file stored once with its event and
text, nothing new the second time, projects not declared in skipped and listed (lit.toml never written), a folder
holding several projects refused and counts per project (review fix I-I1), project-out and project-in written once,
lit run folders left for sync, the skip list, a folder outside git with --project, kinds lit doesn't keep, no
collection set, and where each folder belongs."""
import hashlib
import json

import pytest

import lit_paths
from build_fixture import git
from collection_kit import coll, events, lit, page1_pdf, project, roots, run_in, set_collection  # noqa: F401
from lit_fake import pdf_bytes
from lit_store import Store

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100
NOT_DECLARED = ('not declared: add the line collection = "in" to {}, and commit it, in that project\'s own session '
                "with the user's OK")


def put(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ident(p) -> dict:
    return {"name": p.name, "roots": list(roots(p))}


def declare(p, answer: str) -> None:
    (p / "lit.toml").write_text(f'collection = "{answer}"\n', encoding="utf-8")
    git(p, "commit", "-qam", f"lit.toml: {answer}")


@pytest.mark.needs_poppler
def test_add_stores_each_file_with_its_event_and_text(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    doe = put(p / "notes" / "lit" / "pdfs" / "doe2019.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    draft = put(p / "notes" / "lit" / "sources" / "draft.pdf", page1_pdf("A Draft on Gizmos in Counties", "Rob Roe"))
    before = {x: x.read_bytes() for x in (doe, draft)}
    assert lit("collection", "add", p) == 0
    assert sorted(f.name for f in (coll / "files").iterdir()) == sorted(f"{sha(b)}.pdf" for b in before.values())
    got = {e["from"]["path"]: e for e in events(coll, "file")}
    assert got["notes/lit/pdfs/doe2019.pdf"]["from"] == {"project": ident(p), "path": "notes/lit/pdfs/doe2019.pdf",
                                                         "sources": False}
    assert got["notes/lit/sources/draft.pdf"]["from"] == {"project": ident(p), "path": "notes/lit/sources/draft.pdf",
                                                          "sources": True}
    texts = {e["sha256"]: e for e in events(coll, "text")}
    for e in got.values():
        t = texts[e["sha256"]]
        written = coll / "text" / f"{e['sha256']}.{t['id'].rsplit(':', 1)[0]}.txt"
        assert sha(written.read_bytes()) == t["text_sha256"]
        assert e["pages"] == t["pages"] == 3 and t["scan"] is False
    assert {x: x.read_bytes() for x in before} == before
    raw = "".join(f.read_text(encoding="utf-8") for f in (coll / "index").iterdir())
    assert str(tmp_path) not in raw
    assert not [v for e in events(coll) for v in json.dumps(e).split('"') if v.startswith("/")]
    assert capsys.readouterr().out.splitlines() == ["add: proj-a: 2 files stored; 2 texts read"]


@pytest.mark.needs_poppler
def test_adding_again_writes_nothing_new(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    put(p / "notes" / "lit" / "pdfs" / "doe2019.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    assert lit("collection", "add", p) == 0
    first = events(coll)
    capsys.readouterr()
    assert lit("collection", "add", p) == 0
    assert events(coll) == first
    assert capsys.readouterr().out.splitlines() == [
        "add: proj-a: 1 file stored (1 was in the collection already); 0 texts read"]


@pytest.mark.needs_poppler
def test_add_skips_projects_not_declared_in(coll, tmp_path, capsys):
    work = tmp_path / "work"
    a, b, c = project(work, "proj-a"), project(work, "proj-b", "out"), project(work, "proj-c", None)
    for p in (a, b, c):
        put(p / "notes" / "lit" / "pdfs" / f"{p.name}.pdf", page1_pdf(f"Widgets studied in {p.name} towns"))
    assert lit("collection", "add", a, b, c) == 0
    assert [e["from"]["project"]["name"] for e in events(coll, "file")] == ["proj-a"]
    out = capsys.readouterr().out.splitlines()
    where = c.resolve() / "lit.toml"
    assert out[1:] == ["add: skipped files of projects not in the collection:",
                       "  proj-b (declared out): 1 file",
                       f"  proj-c ({NOT_DECLARED.format(where)}): 1 file"]
    assert out[0] == "add: proj-a: 1 file stored; 1 text read"
    assert not (c / "lit.toml").exists()
    assert list(json.loads((lit_paths.state_dir() / "collection" / "seen.json").read_text())) == ["proj-c"]


@pytest.mark.needs_poppler
def test_add_refuses_a_folder_holding_several_projects(coll, tmp_path, capsys):
    """I-I1: a parent folder holding several projects is refused before anything is stored (one project's private
    sources would go in without its skip list); each project's folder on its own goes in, counted per project."""
    parent = tmp_path / "projects"
    a = project(parent, "kit-a")
    put(a / ".claude" / "research.yml", b"x: 1\n")
    put(a / "notes" / "lit" / "sources" / "draft.pdf", page1_pdf("A Draft Under Review Nobody May See", "Jane Doe"))
    b = project(parent, "kit-b", "out")
    put(b / "notes" / "lit" / "pdfs" / "x.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    put(parent / "loose.pdf", page1_pdf("A Loose Invented File on Widgets"))
    capsys.readouterr()
    assert lit("collection", "add", parent) == 2
    assert capsys.readouterr().err.strip() == (f"lit: {parent} holds files of several projects (kit-a, kit-b): add "
                                               "each project's folder on its own")
    assert events(coll) == [] and list(coll.rglob("*.pdf")) == []
    assert not (lit_paths.state_dir() / "collection" / "seen.json").exists()
    two = project(tmp_path / "work", "proj-two")
    put(two / "notes" / "a.pdf", page1_pdf("Gizmo Effects in Rural Counties", "Ann Poe", 2021))
    put(two / "notes" / "b.pdf", page1_pdf("Town Councils and Their Widget Budgets", "Ann Poe", 2020))
    assert lit("collection", "add", a / "notes", two) == 0
    assert capsys.readouterr().out.splitlines() == ["add: kit-a: 1 file stored; 1 text read",
                                                    "add: proj-two: 2 files stored; 2 texts read"]
    assert lit("collection", "add", parent / "loose.pdf", b / "notes" / "lit" / "pdfs" / "x.pdf") == 0


@pytest.mark.needs_poppler
def test_a_project_with_events_that_declares_out_gets_project_out_once(coll, tmp_path, monkeypatch):
    p = project(tmp_path / "work")
    put(p / "notes" / "lit" / "pdfs" / "doe2019.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    assert lit("collection", "add", p) == 0
    declare(p, "out")
    assert lit("collection", "add", p) == 0
    assert [e["project"] for e in events(coll, "project-out")] == [ident(p)]
    assert lit("collection", "add", p) == 0
    assert len(events(coll, "project-out")) == 1 and events(coll, "project-in") == []
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2090-01-01 00:00:00 +0000")  # in again, committed after the project-out
    declare(p, "in")
    assert lit("collection", "add", p) == 0
    assert lit("collection", "add", p) == 0
    assert [e["project"] for e in events(coll, "project-in")] == [ident(p)]


def test_run_folders_are_left_for_sync(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    run = p / "notes" / "lit" / "searches" / "run"
    put(run / "plan.md", b"# An invented plan\n")
    put(run / "records.jsonl", b"")
    put(run / "pdfs" / "W0001.pdf", pdf_bytes(["An invented paper"]))
    assert lit("collection", "add", p) == 0
    assert list((coll / "files").iterdir()) == [] and events(coll) == []
    out = capsys.readouterr().out.splitlines()
    assert out == ["add: 0 files stored; 0 texts read", "add: lit run folders, for lit collection sync:", f"  {run}"]


@pytest.mark.needs_poppler
def test_a_skip_list_by_sha256_and_by_path(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    pdfs = p / "notes" / "lit" / "pdfs"
    one = put(pdfs / "one.pdf", page1_pdf("Widgets in one small town"))
    two = put(pdfs / "two.pdf", page1_pdf("Widgets in two small towns"))
    put(pdfs / "three.pdf", page1_pdf("Widgets in three small towns"))
    skip = put(tmp_path / "private.txt", f"{sha(one.read_bytes())}\n{two}\n\n".encode())
    assert lit("collection", "add", p, "--skip-list", skip) == 0
    assert [e["from"]["path"] for e in events(coll, "file")] == ["notes/lit/pdfs/three.pdf"]
    assert "add: left out by --skip-list: 2" in capsys.readouterr().out.splitlines()


@pytest.mark.needs_poppler
def test_project_outside_git_and_refused_inside(coll, tmp_path, capsys):
    plain = tmp_path / "plain"
    put(plain / "lit.toml", b'collection = "in"\n')
    put(plain / "papers" / "x.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    assert lit("collection", "add", plain) == 0
    assert events(coll) == []
    assert (f"  {plain.resolve()} (can't tell its project: it is outside git, and no --project gives its name): 1 file"
            in capsys.readouterr().out.splitlines())
    assert lit("collection", "add", plain, "--project", "proj-d") == 0
    [e] = events(coll, "file")
    assert e["from"] == {"project": {"name": "proj-d", "roots": []}, "path": "papers/x.pdf", "sources": False}
    p = project(tmp_path / "work")
    capsys.readouterr()
    assert lit("collection", "add", p, "--project", "proj-d") == 2
    assert "--project is for a folder outside git" in capsys.readouterr().err


@pytest.mark.needs_poppler
def test_kinds_lit_doesn_t_keep_are_listed(coll, tmp_path, capsys):
    p = project(tmp_path / "work")
    pdfs = p / "notes" / "lit" / "pdfs"
    put(pdfs / "a.html", b"<html><body>An invented page</body></html>")
    put(pdfs / "b.epub", b"an invented book")
    put(pdfs / "c.png", b"\x89PNG an invented picture")
    put(pdfs / "notes.txt", b"not a paper, and not listed")
    doc = put(pdfs / "d.doc", OLE)
    scan = put(pdfs / "scan.pdf", pdf_bytes([], [], []))
    assert lit("collection", "add", p) == 0
    out = capsys.readouterr().out.splitlines()
    assert "add: not stored, of kinds lit doesn't keep: 1 .epub, 1 .html, 1 .png" in out
    assert out[-1] == "add: 1 .doc file stored without its text; 1 scan, whose text isn't searched"
    assert (coll / "files" / f"{sha(doc.read_bytes())}.doc").is_file()
    texts = {e["sha256"]: e for e in events(coll, "text")}
    assert sha(doc.read_bytes()) not in texts
    assert texts[sha(scan.read_bytes())]["scan"] is True


def test_no_collection_set(tmp_path, capsys):
    assert lit("collection", "add", tmp_path) == 2
    assert "no collection is set" in capsys.readouterr().err


def test_project_says_where_each_folder_belongs(coll, tmp_path, capsys):
    work = tmp_path / "work"
    a, b, c = project(work, "proj-a"), project(work, "proj-b", "out"), project(work, "proj-c", None)
    plain = tmp_path / "plain"
    plain.mkdir()
    assert lit("collection", "project", a, b, c, plain) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{a}: proj-a, declared in", f"{b}: proj-b, declared out",
        f"{c}: proj-c, {NOT_DECLARED.format(c.resolve() / 'lit.toml')}",
        f"{plain}: can't tell its project: it is outside git, and no --project gives its name"]
    assert list(coll.rglob("*")) == []
    set_collection("")
    assert lit("collection", "project", a) == 0


def test_add_lets_the_database_go_before_it_reads_texts(coll, tmp_path, monkeypatch):
    """S4: add holds this computer's database lock only while it reads the database, never through text extraction."""
    import lit_collection_text
    from collection_kit import db_lock_free
    p = project(tmp_path / "work")
    (p / "notes").mkdir()
    (p / "notes" / "a.pdf").write_bytes(b"%PDF-1.4 an invented file")
    free = []

    def read(path, kind, sha):
        free.append(db_lock_free())
        return lit_collection_text.measured(kind, "Invented widget text on one page.", sha)
    monkeypatch.setattr(lit_collection_text, "read", read)
    assert lit("collection", "add", p / "notes") == 0
    assert free == [True] and [e["kind"] for e in events(coll)] == ["text", "file"]


# -- review fixes S14, S15, S17 (2026-12-21) ---------------------------------------------------------------------------

def test_a_copy_still_arriving_is_left_alone_and_its_events_written(coll, tmp_path, monkeypatch, capsys):
    """S17: files/<sha>.pdf is there but doesn't match yet (arriving from another computer): add writes its file event
    and its text from the original, leaves the copy alone, and says so; status has it not synced here yet."""
    import lit_collection_text
    p = project(tmp_path / "work")
    data = b"%PDF-1.4 an invented file arriving"
    (p / "notes").mkdir()
    (p / "notes" / "a.pdf").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (coll / "files").mkdir(exist_ok=True)
    (coll / "files" / f"{digest}.pdf").write_bytes(data[:10])
    monkeypatch.setattr(lit_collection_text, "read",
                        lambda path, kind, sha: lit_collection_text.measured(kind, "Invented widget text. " * 20, sha))
    capsys.readouterr()
    assert lit("collection", "add", p / "notes") == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["add: proj-a: 0 files stored; 1 text read",
                   f"add: still arriving from another computer (not synced here yet), left alone, their file events "
                   f"written: files/{digest}.pdf"]
    assert [e["kind"] for e in events(coll)] == ["text", "file"]
    assert (coll / "files" / f"{digest}.pdf").read_bytes() == data[:10]
    assert lit("collection", "status") == 0
    assert "files: 1 (0 synced here, 1 not synced here yet)" in capsys.readouterr().out.splitlines()


def test_a_copy_that_was_whole_here_and_has_other_bytes_now_is_said_to_be_gone(coll, tmp_path, monkeypatch, capsys):
    """files/<sha>.pdf was whole on this computer and was changed since: it isn't another computer's copy, still
    arriving (collection wiring spec §2)."""
    import lit_collection_text
    p = project(tmp_path / "work")
    data = b"%PDF-1.4 an invented file, changed later"
    (p / "notes").mkdir()
    (p / "notes" / "a.pdf").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(lit_collection_text, "read",
                        lambda path, kind, sha: lit_collection_text.measured(kind, "Invented widget text. " * 20, sha))
    assert lit("collection", "add", p / "notes") == 0
    stored = coll / "files" / f"{digest}.pdf"
    stored.unlink()
    stored.write_bytes(data[:10])
    capsys.readouterr()
    assert lit("collection", "add", p / "notes") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1:] == [f"add: gone from the collection, or not synced back yet: a copy with other bytes has the name, "
                       f"and is left alone: files/{digest}.pdf"]
    assert stored.read_bytes() == data[:10]


def test_a_file_whose_text_timed_out_is_read_again(coll, tmp_path, monkeypatch):
    """S14: a file whose only text events are timeouts is read again by the next add (once per command), and no more
    once it has its text."""
    import lit_collection
    import lit_collection_text
    p = project(tmp_path / "work")
    data = b"%PDF-1.4 an invented slow file"
    (p / "notes").mkdir()
    (p / "notes" / "a.pdf").write_bytes(data)
    (p / "notes" / "b.pdf").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    lit_collection.open_collection().append("text", sha256=digest, text_sha256=None, pages=None, chars=0, first=0,
                                            thin=0, scan=False, cut=False, timeout=True, unreadable=False)
    reads = []

    def read(path, kind, sha):
        reads.append(sha)
        return lit_collection_text.measured(kind, "Invented widget text at last.", sha)
    monkeypatch.setattr(lit_collection_text, "read", read)
    assert lit("collection", "add", p / "notes") == 0
    assert reads == [digest]
    texts = events(coll, "text")
    assert [t["timeout"] for t in texts] == [True, False]
    assert lit("collection", "add", p / "notes") == 0
    assert reads == [digest]


def test_events_carry_no_absolute_path(coll, tmp_path, monkeypatch):
    """S15: nothing absolute goes into an event: a file's place is its project and a path relative to its root."""
    import lit_collection_text
    from collection_kit import absolute_strings
    p = project(tmp_path / "work")
    (p / "notes" / "deep").mkdir(parents=True)
    (p / "notes" / "deep" / "a.pdf").write_bytes(b"%PDF-1.4 an invented file")
    monkeypatch.setattr(lit_collection_text, "read",
                        lambda path, kind, sha: lit_collection_text.measured(kind, "Invented widget text.", sha))
    assert lit("collection", "add", p / "notes") == 0
    [f] = events(coll, "file")
    assert f["from"]["path"] == "notes/deep/a.pdf"
    assert absolute_strings(events(coll), tmp_path) == []


def test_add_refuses_a_folder_above_one_project_s_own(coll, tmp_path, capsys):
    """After the re-check: a folder that holds one project lower down is refused too, so the skill's skip list for
    that project (made from the project's own folder) always applies."""
    parent = tmp_path / "above"
    a = project(parent, "kit-a")
    put(a / ".claude" / "research.yml", b"x: 1\n")
    put(a / "notes" / "lit" / "sources" / "draft.pdf", b"%PDF-1.4 an invented draft\n")
    capsys.readouterr()
    assert lit("collection", "add", parent) == 2
    assert capsys.readouterr().err.strip() == (f"lit: {parent} is above project kit-a's own folder: add {a} itself, so "
                                               "that its skip list applies")
    assert events(coll) == []


# -- links are never followed (lit 0.7.1, the user 2026-12-21) ---------------------------------------------------------

LINK_RULE = ("and lit's collection reads nothing through a link; whether what it leads to belongs in the collection "
             "is the user's call")


@pytest.mark.needs_poppler
def test_links_in_a_folder_are_skipped_and_listed(coll, tmp_path, capsys):
    """A linked file and a linked folder under an added folder are never read, nor is a broken link; add lists each."""
    box = tmp_path / "box"
    secret = put(box / "report.pdf", page1_pdf("An Invented Monitoring Report by Arm", "Jane Doe"))
    put(box / "inner" / "data.pdf", page1_pdf("Invented Outcomes by Arm for Nobody", "Rob Roe"))
    p = project(tmp_path / "work")
    pdfs = p / "notes" / "lit" / "pdfs"
    real = put(pdfs / "doe2019.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    (pdfs / "linked.pdf").symlink_to(secret)
    (p / "notes" / "lit" / "box").symlink_to(box, target_is_directory=True)
    (pdfs / "gone.pdf").symlink_to(tmp_path / "nowhere.pdf")
    capsys.readouterr()
    assert lit("collection", "add", p) == 0
    assert [f.name for f in (coll / "files").iterdir()] == [f"{sha(real.read_bytes())}.pdf"]
    assert [e["from"]["path"] for e in events(coll, "file")] == ["notes/lit/pdfs/doe2019.pdf"]
    assert len(events(coll, "text")) == 1
    assert capsys.readouterr().out.splitlines() == [
        "add: proj-a: 1 file stored; 1 text read",
        "add: links not followed (lit's collection reads nothing through a link):",
        f"  {p / 'notes' / 'lit' / 'box'}", f"  {pdfs / 'gone.pdf'}", f"  {pdfs / 'linked.pdf'}"]


def test_a_path_that_is_or_goes_through_a_link_is_refused(coll, tmp_path, capsys):
    """A path given to add that is a link, or has one on its way, is refused before anything is read or stored."""
    box = tmp_path / "box"
    put(box / "sub" / "report.pdf", page1_pdf("An Invented Monitoring Report by Arm", "Jane Doe"))
    p = project(tmp_path / "work")
    link = p / "notes" / "box"
    link.parent.mkdir(parents=True)
    link.symlink_to(box, target_is_directory=True)
    one = p / "notes" / "one.pdf"
    one.symlink_to(box / "sub" / "report.pdf")
    capsys.readouterr()
    for given, said in ((link, f"{link} is a link"), (one, f"{one} is a link"),
                        (link / "sub", f"{link / 'sub'} goes through a link ({link})"),
                        (link / "sub" / ".." / "sub", f"{link / 'sub' / '..' / 'sub'} goes through a link ({link})")):
        assert lit("collection", "add", given) == 2
        assert capsys.readouterr().err.strip() == f"lit: {said}, {LINK_RULE}"
    assert events(coll) == [] and list((coll / "files").iterdir()) == []


def test_a_relative_path_after_cd_through_a_link_is_refused(coll, tmp_path, monkeypatch, capsys):
    """Review fix: the shell's $PWD keeps the link it went through, where the system's current folder is the real one;
    a relative path is checked from $PWD when both name one folder."""
    box = tmp_path / "box"
    put(box / "report.pdf", page1_pdf("An Invented Monitoring Report by Arm", "Jane Doe"))
    p = project(tmp_path / "work")
    link = p / "docs" / "box"
    link.parent.mkdir(parents=True)
    link.symlink_to(box, target_is_directory=True)
    monkeypatch.chdir(link)
    monkeypatch.setenv("PWD", str(link))
    capsys.readouterr()
    assert lit("collection", "add", ".") == 2
    assert capsys.readouterr().err.strip() == f"lit: . is a link, {LINK_RULE}"
    assert lit("collection", "project", ".") == 0
    assert capsys.readouterr().out.strip() == f". is a link, {LINK_RULE}"
    monkeypatch.setenv("PWD", str(tmp_path))           # a $PWD that names another folder is ignored
    assert lit("collection", "add", ".") == 0   # box's real folder: outside git with no --project, so nothing is read
    said = capsys.readouterr()
    assert "is a link" not in said.out + said.err and "can't tell its project" in said.out
    assert events(coll) == [] and list((coll / "files").iterdir()) == []


def test_project_says_a_path_is_a_link_before_describing_anything(coll, tmp_path, capsys):
    """Review fix: `project` says that a path is, or goes through, a link, as add would refuse it, and never describes
    what it leads to."""
    box = tmp_path / "box"
    box.mkdir()
    p = project(tmp_path / "work")
    link = p / "docs" / "box"
    link.parent.mkdir(parents=True)
    link.symlink_to(box, target_is_directory=True)
    broken = p / "docs" / "gone"
    broken.symlink_to(tmp_path / "nowhere")
    capsys.readouterr()
    assert lit("collection", "project", link, p, broken) == 0       # re-check fix: a broken link is a link too
    assert capsys.readouterr().out.splitlines() == [f"{link} is a link, {LINK_RULE}", f"{p}: proj-a, declared in",
                                                    f"{broken} is a link, {LINK_RULE}"]


@pytest.mark.needs_poppler
def test_a_folder_of_many_links_is_one_line(coll, tmp_path, capsys):
    """Review fix: a folder holding more than three links (as renv's package folders) is one line with their count."""
    cache = tmp_path / "cache"
    p = project(tmp_path / "work")
    lib = p / "renv" / "library"
    lib.mkdir(parents=True)
    for n in range(5):
        (cache / f"pkg{n}").mkdir(parents=True)
        (lib / f"pkg{n}").symlink_to(cache / f"pkg{n}", target_is_directory=True)
    put(p / "notes" / "a.pdf", page1_pdf("Widgets in Small Towns: A Field Study"))
    (p / "notes" / "b.pdf").symlink_to(cache / "pkg0")
    capsys.readouterr()
    assert lit("collection", "add", p) == 0
    assert capsys.readouterr().out.splitlines() == [
        "add: proj-a: 1 file stored; 1 text read",
        "add: links not followed (lit's collection reads nothing through a link):",
        f"  {p / 'notes' / 'b.pdf'}", f"  {lib}: 5 links: pkg0, pkg1, pkg2 and 2 more"]


@pytest.mark.needs_poppler
def test_a_file_that_a_run_got_from_a_project_that_is_out_is_left_out(coll, tmp_path, capsys):
    """A line of the run says so, and the file in the library is a copy of it (collection wiring spec §3.3)."""
    p = project(tmp_path / "work")
    run, theirs, mine = run_in(p, n=1), page1_pdf("Widgets in Small Towns"), page1_pdf("Gizmos in Counties")
    Store(run).log_call(service="inbox", purpose="inbox", outcome="ok", paper="W0001", by="person", sha256=sha(theirs),
                        stays="why")
    copy = put(p / "notes" / "lit" / "pdfs" / "doe2019.pdf", theirs)
    put(p / "report" / "roe2020.pdf", mine)
    capsys.readouterr()
    assert lit("collection", "add", p) == 0
    assert [e["sha256"] for e in events(coll, "file")] == [sha(mine)] and events(coll, "text")[0]["sha256"] == sha(mine)
    assert [x.name for x in (coll / "files").iterdir()] == [f"{sha(mine)}.pdf"]
    out = capsys.readouterr().out
    assert "add: left out, since a run's log or the kit's record says that they came from a project that isn't in " \
           f"the collection:\n  {copy}\n" in out and "add: proj-a: 1 file stored; 1 text read" in out


def test_a_file_that_the_kit_s_record_says_stays_is_left_out(coll, tmp_path, capsys):
    """`sources.py add` stored it in the library from a project that isn't in, and lit wasn't given its skip list."""
    p = project(tmp_path / "work")
    copy = put(p / "notes" / "lit" / "sources" / "theirs.pdf", b"%PDF-1.4 an invented paper")
    record = p / ".git" / "research-kit" / "sources.jsonl"
    record.parent.mkdir()
    record.write_text(json.dumps({"sha256": sha(copy.read_bytes()), "stays": "why"}) + "\n")
    assert lit("collection", "add", p) == 0
    assert events(coll, "file") == [] and list((coll / "files").iterdir()) == []
    assert f"  {copy}\n" in capsys.readouterr().out


@pytest.mark.needs_poppler
def test_a_draft_that_a_run_marks_is_marked_also_as_a_cited_paper(coll, tmp_path):
    """The library has a copy of a draft as pdfs/<key>.pdf, and `add` comes before any command on the run (collection
    wiring spec §3.4)."""
    p, draft, paper = project(tmp_path / "work"), page1_pdf("Widgets in Small Towns"), page1_pdf("Gizmos in Counties")
    put(p / "notes" / "lit" / "pdfs" / "doe2019.pdf", draft)
    put(p / "notes" / "lit" / "pdfs" / "roe2020.pdf", paper)
    assert lit("collection", "add", p) == 0
    assert [e.get("own") for e in events(coll, "file")] == [None, None]
    run = run_in(p, n=1)
    Store(run).log_call(service="inbox", purpose="inbox", outcome="ok", paper="W0001", by="person", sha256=sha(draft),
                        own=True)
    for _ in range(2):                                                  # once, also after an event that doesn't say so
        assert lit("collection", "add", p / "notes" / "lit" / "pdfs") == 0
        assert [(e["sha256"], e.get("own")) for e in events(coll, "file")][2:] == [(sha(draft), True)]
