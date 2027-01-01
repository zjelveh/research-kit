"""The collection's side of projects that use it (collection wiring spec §2, §3.7): `whole` on each `file` event; files
in files/ that no program can save over; a disk without hard links; `lit collection path`, `put` and `extract`, with the
exact shape of the --json answers, which is all the kit reads; and what `status` says of files that are gone, late or
without an event."""
import hashlib
import io
import json
import os
import stat
import sys

import pytest

import lit_collection
import lit_collection_db
import lit_collection_put
import lit_retrieval
import lit_where
from build_fixture import git, write
from collection_kit import coll, computer, events, lit, page1_pdf, project, roots, run_in, set_collection  # noqa: F401
from lit_collection import Collection, CollectionError
from lit_store import Store

DOE, ROE = b"%PDF-1.4 an invented paper on widgets", b"%PDF-1.4 an invented report on gizmos"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ident(p) -> dict:
    return {"name": p.name, "roots": list(roots(p))}


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def at(coll, data: bytes):
    return coll / "files" / f"{sha(data)}.pdf"


def saved(folder, name: str, data: bytes):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def lib(coll, tmp_path):
    """A project that uses the collection."""
    return project(tmp_path / "work")


# -- whole (§2) --------------------------------------------------------------------------------------------------------

def test_whole_is_optional_and_a_boolean():
    e = {"sha256": "0" * 64, "from": {"path": "x.pdf", "sources": False}}
    assert lit_collection.shape_fault("file", e) == ""
    assert lit_collection.shape_fault("file", {**e, "whole": False}) == ""
    assert lit_collection.shape_fault("file", {**e, "whole": "yes"}) == "whole"
    assert lit_collection.shape_fault("file", {**e, "own": True}) == ""             # as `whole` (§3.4)
    assert lit_collection.shape_fault("file", {**e, "own": "yes"}) == "own"


@pytest.mark.needs_poppler
def test_add_and_a_run_say_whether_the_file_was_whole(coll, lib):
    doe, roe = page1_pdf("Widgets in Small Towns: A Field Study"), page1_pdf("Gizmo Pricing in Rural Counties")
    saved(lib, "notes/lit/pdfs/doe2019.pdf", doe)
    saved(lib, "notes/lit/pdfs/roe2018.pdf", roe)
    Collection(coll)
    at(coll, roe).write_bytes(roe[:50])                                 # another computer's, part-written here
    assert lit("collection", "add", lib) == 0
    assert {e["sha256"]: e["whole"] for e in events(coll, "file")} == {sha(doe): True, sha(roe): False}
    run = run_in(lib, n=2)
    import screen_kit
    screen_kit.file(run, 1, data=doe)
    screen_kit.file(run, 2, data=roe)
    made = [e for e in events(coll, "file") if "lit_id" in e["from"]]
    assert {e["from"]["lit_id"]: e["whole"] for e in made} == {"W0001": True, "W0002": False}


def test_a_file_that_is_whole_later_gets_a_new_event_once(coll, lib, tmp_path, monkeypatch):
    c = Collection(coll)
    here = {"project": ident(lib), "path": "notes/lit/pdfs/doe2019.pdf", "sources": False}
    c.append("file", sha256=sha(DOE), bytes=len(DOE), ext="pdf", pages=3, whole=False, **{"from": here})
    empty = tmp_path / "work" / "proj-a" / "empty"
    empty.mkdir()
    assert lit("collection", "add", empty) == 0
    assert len(events(coll, "file")) == 1                               # it isn't whole yet
    at(coll, DOE).write_bytes(DOE)
    for _ in range(2):
        assert lit("collection", "add", empty) == 0
    assert [(e["whole"], e["from"], e["pages"]) for e in events(coll, "file")] == [(False, here, 3), (True, here, 3)]
    assert len(lit_collection_db.current(c).view.files[sha(DOE)].sources) == 1
    at(coll, DOE).unlink()
    assert lit_where.use(lib).answer(sha(DOE)).state == "gone"


# -- files/ is read-only (§2) ------------------------------------------------------------------------------------------

def test_a_stored_file_is_read_only(coll, tmp_path):
    src = saved(tmp_path, "a.pdf", DOE)
    path = Collection(coll).store(src, sha(DOE), "pdf")
    assert mode(path) == 0o444 and mode(src) & 0o200                    # the original's mode stays
    assert Collection(coll).store(src, sha(DOE), "pdf") == path


def test_a_command_that_writes_makes_the_files_that_are_there_read_only(coll, lib, capsys):
    Collection(coll)
    for data in (DOE, ROE):
        at(coll, data).write_bytes(data)
    stray = saved(coll, f"files/{sha(DOE)} (conflicted copy).pdf", DOE)
    assert lit("collection", "path", sha(DOE), "--project-dir", lib) == 0
    assert mode(at(coll, DOE)) & 0o200                                  # it only reads
    assert lit("collection", "status") == 0
    assert mode(at(coll, DOE)) == mode(at(coll, ROE)) == 0o444 and mode(stray) & 0o200


def test_a_folder_that_takes_no_modes_is_said_once(coll, tmp_path, monkeypatch, capsys):
    def no(*a, **k):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(lit_collection.os, "chmod", no)
    monkeypatch.setattr(lit_collection, "_told", set())
    c = Collection(coll)
    for name, data in (("a.pdf", DOE), ("b.pdf", ROE)):
        assert c.store(saved(tmp_path, name, data), sha(data), "pdf") == at(coll, data)
    c.clean_parts()
    assert at(coll, DOE).read_bytes() == DOE
    assert capsys.readouterr().err.count("can't be made read-only") == 1


# -- a disk without hard links (§3.3) ----------------------------------------------------------------------------------

@pytest.fixture
def no_links(monkeypatch):
    def link(*a, **k):
        raise OSError(95, "Operation not supported")
    monkeypatch.setattr(lit_collection.os, "link", link)


def test_a_disk_without_hard_links(coll, tmp_path, no_links):
    src = saved(tmp_path, "a.pdf", DOE)
    assert Collection(coll).store(src, sha(DOE), "pdf") == at(coll, DOE)
    assert at(coll, DOE).read_bytes() == DOE and mode(at(coll, DOE)) == 0o444
    assert [p.name for p in (coll / "files").iterdir()] == [at(coll, DOE).name] and src.read_bytes() == DOE


def test_a_name_taken_meanwhile_is_never_written_over(coll, tmp_path, no_links, monkeypatch):
    """Between the look and the claim another computer's partial copy arrives under the name."""
    src, real = saved(tmp_path, "a.pdf", DOE), os.open

    def late(path, flags, *a, **k):
        if flags & os.O_EXCL and str(path).endswith(".pdf"):
            at(coll, DOE).write_bytes(DOE[:9])
        return real(path, flags, *a, **k)
    monkeypatch.setattr(lit_collection.os, "open", late)
    assert Collection(coll).store(src, sha(DOE), "pdf") is None
    assert at(coll, DOE).read_bytes() == DOE[:9] and len(list((coll / "files").iterdir())) == 1


def test_an_empty_file_that_a_killed_command_left_is_replaced(coll, tmp_path, no_links):
    """The name was taken, and the command was killed before it was filled: nobody's file."""
    src = saved(tmp_path, "a.pdf", DOE)
    for left in (Collection(coll).files / at(coll, DOE).name, tmp_path / "copy.pdf"):
        left.touch()
    assert Collection(coll).store(src, sha(DOE), "pdf") == at(coll, DOE) and at(coll, DOE).read_bytes() == DOE
    lit_collection.take_name(saved(tmp_path, "part", DOE), tmp_path / "copy.pdf")
    assert (tmp_path / "copy.pdf").read_bytes() == DOE
    with pytest.raises(FileExistsError):
        lit_collection.take_name(saved(tmp_path, "part", ROE), tmp_path / "copy.pdf")
    (tmp_path / "empty").touch()
    (tmp_path / "link.pdf").symlink_to(tmp_path / "empty")
    with pytest.raises(FileExistsError):
        lit_collection.take_name(tmp_path / "part", tmp_path / "link.pdf")


def test_a_name_that_another_process_filled_is_left(coll, tmp_path, no_links, monkeypatch):
    """It saw the empty file just made, and put its own file there; then this one can't."""
    def replaced(part, final):
        final.write_bytes(DOE)
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "replace", replaced)
    with pytest.raises(OSError, match="No space"):
        lit_collection.take_name(saved(tmp_path, "part", DOE), tmp_path / "copy.pdf")
    assert (tmp_path / "copy.pdf").read_bytes() == DOE


def test_an_empty_file_is_replaced_on_a_disk_with_hard_links_too(coll, tmp_path):
    Collection(coll).computer()
    at(coll, DOE).touch()
    assert Collection(coll).store(saved(tmp_path, "a.pdf", DOE), sha(DOE), "pdf") == at(coll, DOE)
    assert [p.name for p in (coll / "files").iterdir()] == [at(coll, DOE).name]


def test_a_name_taken_but_not_filled_is_let_go(coll, tmp_path, no_links, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    c = Collection(coll)
    c.computer()
    monkeypatch.setattr(lit_collection.os, "replace", full)
    with pytest.raises(OSError):
        c.store(saved(tmp_path, "a.pdf", DOE), sha(DOE), "pdf")
    assert list((coll / "files").iterdir()) == []


# -- lit collection path -----------------------------------------------------------------------------------------------

def ask(capsys, *args) -> dict:
    capsys.readouterr()
    assert lit("collection", *args, "--json") == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    return json.loads(out)


def stdin(monkeypatch, *lines) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{x if isinstance(x, str) else json.dumps(x)}\n"
                                                          for x in lines)))


def test_the_shape_of_path_s_answer(coll, lib, tmp_path, monkeypatch, capsys):
    """The kit reads this and nothing else of lit's: a change here is a change of the kit too."""
    c = Collection(coll)
    c.store(saved(tmp_path, "a.pdf", DOE), sha(DOE), "pdf")
    where = {"project": ident(lib), "path": "notes/lit/pdfs/doe2019.pdf", "sources": False}
    c.append("file", sha256=sha(DOE), bytes=len(DOE), ext="pdf", pages=3, whole=True, **{"from": where})
    os.utime(at(coll, DOE), (1_700_000_000, 1_700_000_000))
    stdin(monkeypatch, sha(ROE), "", sha(DOE))
    got = ask(capsys, "path", "--stdin", "f" * 64, "--project-dir", lib)
    assert got == {
        "project": {"state": "in", "name": "proj-a", "why": "", "collection": str(coll)},
        "files": {
            sha(DOE): {"state": "here", "path": str(at(coll, DOE)), "first": events(coll)[0]["time"],
                       "stored": "2023-11-14T22:13:20.000+00:00"},
            sha(ROE): {"state": "no", "path": None, "first": None, "stored": None},
            "f" * 64: {"state": "no", "path": None, "first": None, "stored": None}}}


@pytest.mark.parametrize("declared,state", [("out", "out"), (None, "undeclared")])
def test_a_project_that_doesn_t_use_the_collection_gets_no_answer_about_files(coll, tmp_path, capsys, declared, state):
    p = project(tmp_path / "work", "proj-b", declared)
    got = ask(capsys, "path", sha(DOE), "--project-dir", p)
    assert (got["project"]["state"], got["project"]["name"], got["project"]["collection"]) == (state, "proj-b", None)
    assert "proj-b" in got["project"]["why"] and got["files"] == {}


def test_path_says_unset_and_unreachable_and_exits_0(coll, lib, tmp_path, capsys):
    set_collection(tmp_path / "elsewhere")
    got = ask(capsys, "path", sha(DOE), "--project-dir", lib)
    assert got["project"]["state"] == "unreachable" and str(tmp_path / "elsewhere") in got["project"]["why"]
    assert got["files"] == {} and not (tmp_path / "elsewhere").exists()
    set_collection("")
    got = ask(capsys, "path", sha(DOE), "--project-dir", lib)
    assert got == {"project": {"state": "unset", "name": None, "why": "no collection is set", "collection": None},
                   "files": {}}


def test_path_in_words(coll, lib, tmp_path, monkeypatch, capsys):
    c = Collection(coll)
    c.store(saved(tmp_path, "a.pdf", DOE), sha(DOE), "pdf")
    where = {"project": ident(lib), "path": "notes/lit/pdfs/doe2019.pdf", "sources": False}
    c.append("file", sha256=sha(ROE), bytes=1, ext="pdf", pages=3, **{"from": where})
    with monkeypatch.context() as m:
        computer(m, tmp_path, "host-b")
        Collection(coll).append("file", sha256="a" * 64, bytes=1, ext="pdf", pages=3, **{"from": where})
    day = events(coll, "file")[0]["time"][:10]
    capsys.readouterr()
    assert lit("collection", "path", sha(DOE), sha(ROE), "a" * 64, "b" * 64, "--project-dir", lib) == 0
    assert capsys.readouterr().out.splitlines() == [
        "proj-a uses lit's collection", f"{sha(DOE)}: {at(coll, DOE)}",
        f"{sha(ROE)}: gone from the collection, or not synced back yet (first stored {day})",
        f"{'a' * 64}: in the collection, not synced here yet (first stored {day})",
        f"{'b' * 64}: not in the collection"]


def test_path_refuses_what_isn_t_a_sha256_or_a_folder(coll, lib, capsys):
    for bad in ("doe2019", sha(DOE).upper(), sha(DOE)[:12]):
        assert lit("collection", "path", bad, "--project-dir", lib) == 2
        assert "SHA-256" in capsys.readouterr().err
    assert lit("collection", "path", sha(DOE), "--project-dir", lib / "nowhere") == 2


def test_path_writes_nothing(coll, lib, capsys, monkeypatch):
    Collection(coll).computer()
    monkeypatch.setattr(lit_collection_db, "open_db", lambda *a: (_ for _ in ()).throw(AssertionError("opened")))
    before = sorted(p.relative_to(coll).as_posix() for p in coll.rglob("*"))
    assert lit("collection", "path", sha(DOE), "--project-dir", lib) == 0
    assert sorted(p.relative_to(coll).as_posix() for p in coll.rglob("*")) == before


# -- lit collection put ------------------------------------------------------------------------------------------------

def put(capsys, monkeypatch, p, *items) -> dict:
    stdin(monkeypatch, *items)
    return ask(capsys, "put", "--stdin", "--project-dir", p)


def item(data, name="notes/lit/pdfs/doe2019.pdf", path=None) -> dict:
    return {"sha256": sha(data), "name": name, **({"path": str(path)} if path else {})}


def test_the_shape_of_put_s_answer(coll, lib, tmp_path, monkeypatch, capsys):
    src, page = saved(tmp_path, "got.pdf", DOE), saved(tmp_path, "page.pdf", b"<html>an invented page</html>")
    got = put(capsys, monkeypatch, lib, item(DOE, path=src), item(page.read_bytes(), "notes/lit/sources/p.html", page))
    [e] = events(coll, "file")
    assert (e["sha256"], e["bytes"], e["ext"], e["pages"], e["whole"], e["from"]) == (
        sha(DOE), len(DOE), "pdf", None, True,
        {"project": ident(lib), "path": "notes/lit/pdfs/doe2019.pdf", "sources": False})
    stored = got["files"][sha(DOE)].pop("stored")
    assert stored and got == {
        "project": {"state": "in", "name": "proj-a", "why": "", "collection": str(coll)},
        "files": {
            sha(DOE): {"state": "here", "path": str(at(coll, DOE)), "first": e["time"],
                       "names": ["notes/lit/pdfs/doe2019.pdf"], "refused": {}},
            sha(page.read_bytes()): {
                "state": "no", "path": None, "first": None, "stored": None, "names": [],
                "refused": {"notes/lit/sources/p.html": {
                    "code": "kind", "why": "lit's collection takes PDFs and Word files only"}}}}}
    assert src.read_bytes() == DOE and not (lib / "notes").exists()


def test_an_event_is_written_once_for_each_name(coll, lib, tmp_path, monkeypatch, capsys):
    """Each project has its own: another one's event about the file under that name isn't this one's."""
    src = saved(tmp_path, "got.pdf", DOE)
    a, b = "notes/lit/sources/draft.pdf", "notes/lit/pdfs/doe2019.pdf"
    for _ in range(2):                                                  # from the first on, it is in the collection
        put(capsys, monkeypatch, lib, item(DOE, a, src), item(DOE, b), item(DOE, a, src))
        put(capsys, monkeypatch, lib, item(DOE, a))
    assert [(e["from"]["path"], e["from"]["sources"]) for e in events(coll, "file")] == [(a, True), (b, False)]
    other = project(tmp_path / "work", "proj-b")
    got = put(capsys, monkeypatch, other, item(DOE, b, at(coll, DOE)))   # named by its path in the collection
    assert got["files"][sha(DOE)]["names"] == [b]
    assert events(coll, "file")[-1]["from"]["project"] == ident(other) and len(events(coll, "file")) == 3


def test_a_subfolder_as_the_project_s_folder(coll, lib, tmp_path, monkeypatch, capsys):
    (lib / "paper").mkdir()
    put(capsys, monkeypatch, lib / "paper", item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    assert events(coll, "file")[0]["from"]["path"] == "paper/notes/lit/pdfs/doe2019.pdf"


def why(got, data, code=None) -> str:
    """What the answer says of the one name that wasn't taken, and that it has the word `code`."""
    [said] = got["files"][sha(data)]["refused"].values()
    assert set(said) == {"code", "why"} and said["code"] in lit_collection_put.CODES and code in (None, said["code"])
    return said["why"]


def test_each_reason_has_a_word_of_its_own(coll, lib, tmp_path, monkeypatch, capsys):
    """The kit reads the word, and stores the file in the project for `kind`, `project`, `stays` and `link` only."""
    out = saved(project(tmp_path / "work", "proj-b", "out"), "x.pdf", DOE)
    other, plain = saved(tmp_path, "other.pdf", ROE), saved(tmp_path, "page.html", b"<html>an invented page</html>")
    (tmp_path / "link.pdf").symlink_to(other)
    for path, data, code in ((out, DOE, "project"), (tmp_path / "link.pdf", ROE, "link"), (other, DOE, "bytes"),
                             (plain, plain.read_bytes(), "kind"), (tmp_path / "no.pdf", DOE, "missing"),
                             (None, DOE, "missing")):
        assert why(put(capsys, monkeypatch, lib, item(data, path=path)), data, code)
    assert events(coll) == []
    apart = project(tmp_path / "work", "proj-c")
    put(capsys, monkeypatch, apart, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    Collection(coll).append("project-out", project=ident(apart), commit=None)
    assert why(put(capsys, monkeypatch, lib, item(DOE)), DOE, "out")
    assert why(put(capsys, monkeypatch, project(tmp_path / "work", "proj-d", None), item(DOE)), DOE, "out")
    assert lit_collection_put.CODES == ("link", "project", "stays", "kind", "bytes", "unreadable", "missing", "out")


def test_a_file_that_changed_while_it_was_copied_isn_t_the_one_named(coll, lib, tmp_path, monkeypatch, capsys):
    src, real = saved(tmp_path, "got.pdf", DOE), lit_collection.shutil.copyfile
    monkeypatch.setattr(lit_collection.shutil, "copyfile", lambda a, b: real(saved(tmp_path, "got.pdf", ROE), b))
    assert "changed while it was copied" in why(put(capsys, monkeypatch, lib, item(DOE, path=src)), DOE, "bytes")


def test_a_file_of_a_project_that_is_out(coll, lib, tmp_path, monkeypatch, capsys):
    """By its real path, whatever project it is put for: a private file never gets into the collection that way."""
    for name, declared, part in (("proj-b", "out", "proj-b is declared out"),
                                 ("proj-c", None, "proj-c hasn't declared")):
        src = saved(project(tmp_path / "work", name, declared), "notes/lit/pdfs/doe2019.pdf", DOE)
        got = put(capsys, monkeypatch, lib, item(DOE, path=src))
        assert part in why(got, DOE) and got["files"][sha(DOE)]["state"] == "no"
    src = saved(project(tmp_path / "work", "proj-d"), "notes/lit/pdfs/doe2019.pdf", DOE)
    assert events(coll) == [] and list((coll / "files").iterdir()) == []
    assert put(capsys, monkeypatch, lib, item(DOE, path=src))["files"][sha(DOE)]["refused"] == {}


def test_a_clone_under_another_name_is_another_project(coll, lib, tmp_path, monkeypatch, capsys):
    """It shares its first commit with a project that is in, and is itself out."""
    fork = tmp_path / "work" / "proj-a-private"
    git(tmp_path, "clone", "-q", str(lib), str(fork))
    write(fork / "lit.toml", 'collection = "out"\n')
    got = put(capsys, monkeypatch, lib, item(DOE, path=saved(fork, "x.pdf", DOE)))
    assert "proj-a-private is declared out" in why(got, DOE) and events(coll) == []


@pytest.mark.parametrize("says", [None, "out"])
def test_a_worktree_of_the_project_is_the_project_whatever_its_branch_says(coll, lib, tmp_path, monkeypatch, capsys,
                                                                            says):
    """A branch made before lit.toml, or one that says out: a checkout that shares the git folder of --project-dir is
    that project, and the main checkout's lit.toml decides (review finding P4)."""
    tree = tmp_path / "tree"
    git(lib, "worktree", "add", "-q", "-b", "side", str(tree))
    (tree / "lit.toml").unlink()
    if says:
        write(tree / "lit.toml", f'collection = "{says}"\n')
    got = put(capsys, monkeypatch, lib, item(DOE, path=saved(tree, "drafts/x.pdf", DOE)))
    assert got["files"][sha(DOE)]["refused"] == {} and at(coll, DOE).read_bytes() == DOE


def test_folders_whose_project_lit_can_t_tell(coll, lib, tmp_path, monkeypatch, capsys):
    plain = saved(tmp_path / "plain", "x.pdf", DOE)
    write(tmp_path / "plain" / "lit.toml", 'collection = "out"\n')
    assert "declared out" in why(put(capsys, monkeypatch, lib, item(DOE, path=plain)), DOE)
    temp = project(tmp_path / "tmp", "proj-t", "out")                    # a clone in the temporary folder
    got = put(capsys, monkeypatch, lib, item(DOE, path=saved(temp, "x.pdf", DOE)))
    assert "can't tell its project" in why(got, DOE) and events(coll) == []
    assert put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path / "tmp", "x.pdf", DOE)))[
        "files"][sha(DOE)]["refused"] == {}                              # a download, in no project


def test_a_checkout_whose_project_went_out_since(coll, lib, tmp_path, monkeypatch, capsys):
    other = project(tmp_path / "work", "proj-b")
    Collection(coll).append("project-out", project=ident(other), commit=None)
    got = put(capsys, monkeypatch, lib, item(DOE, path=saved(other, "x.pdf", DOE)))
    assert "declared out on" in why(got, DOE) and events(coll, "file") == []


def test_a_link_isn_t_followed(coll, lib, tmp_path, monkeypatch, capsys):
    src = saved(project(tmp_path / "work", "proj-b", "out"), "x.pdf", DOE)
    (tmp_path / "x.pdf").symlink_to(src)
    (tmp_path / "via").symlink_to(src.parent, target_is_directory=True)
    for path in (tmp_path / "x.pdf", tmp_path / "via" / "x.pdf"):
        assert "link" in why(put(capsys, monkeypatch, lib, item(DOE, path=path)), DOE)
    assert events(coll) == []


def by(way, tmp_path, src):
    """A path that leads to a file: a link to it, a file in a linked folder, a link to a link."""
    one, folder, two = tmp_path / "one.pdf", tmp_path / "via", tmp_path / "two.pdf"
    one.symlink_to(src)
    folder.symlink_to(src.parent, target_is_directory=True)
    two.symlink_to(one)
    return {"a link": one, "a linked folder": folder / src.name, "a link to a link": two}[way]


WAYS = ["a link", "a linked folder", "a link to a link"]


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("place, code", [("in", ""), ("out", "project"), (None, "project"), ("no project", "")])
def test_a_link_that_a_person_named_is_followed_to_the_place_of_its_file(coll, lib, tmp_path, monkeypatch, capsys, way,
                                                                         place, code):
    """The user, 2026-12-31: the one file named to the kit's `add` can be a link. What counts is where the file is."""
    folder = tmp_path / "given" if place == "no project" else project(tmp_path / "work", "proj-b", place) / "x"
    path = by(way, tmp_path, saved(folder, "x.pdf", DOE))
    got = put(capsys, monkeypatch, lib, {**item(DOE, path=path), "named": True})
    if code:
        assert why(got, DOE, code) and events(coll) == [] and list((coll / "files").iterdir()) == []
        return
    assert got["files"][sha(DOE)]["refused"] == {} and at(coll, DOE).read_bytes() == DOE
    assert not at(coll, DOE).is_symlink() and events(coll, "file")[0].get("own", False) == (place == "in")
    assert path.is_file()


def test_a_named_link_has_the_marks_of_the_place_of_its_file(coll, lib, tmp_path, monkeypatch, capsys):
    """A run there says that the file has to stay; and one line of put's input names no other line's link."""
    path = by("a link", tmp_path, marked_run(project(tmp_path / "work", "proj-b"), stays="from proj-z, out"))
    assert why(put(capsys, monkeypatch, lib, {**item(DOE, path=path), "named": True}), DOE, "stays")
    other = saved(tmp_path, "y.pdf", ROE)
    (tmp_path / "walked.pdf").symlink_to(other)
    got = put(capsys, monkeypatch, lib, {**item(ROE, path=other), "named": True},
              item(ROE, "notes/lit/sources/y.pdf", tmp_path / "walked.pdf"),
              {**item(ROE, "notes/lit/sources/z.pdf", tmp_path / "walked.pdf"), "named": False})
    assert {n: x["code"] for n, x in got["files"][sha(ROE)]["refused"].items()} == {
        "notes/lit/sources/y.pdf": "link", "notes/lit/sources/z.pdf": "link"}


def test_a_named_link_that_leads_nowhere_or_into_the_collection(coll, lib, tmp_path, monkeypatch, capsys):
    for name, to, code in (("gone.pdf", "nowhere.pdf", "missing"), ("round.pdf", "round.pdf", "link")):
        (tmp_path / name).symlink_to(tmp_path / to)
        assert why(put(capsys, monkeypatch, lib, {**item(DOE, path=tmp_path / name), "named": True}), DOE, code)
        assert why(put(capsys, monkeypatch, lib, item(DOE, path=tmp_path / name)), DOE, "link")
    put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "x.pdf", DOE)))
    (tmp_path / "it.pdf").symlink_to(at(coll, DOE))
    named = {**item(DOE, "notes/lit/sources/doe.pdf", tmp_path / "it.pdf"), "named": True}
    assert put(capsys, monkeypatch, lib, named)["files"][sha(DOE)]["refused"] == {}
    assert [e["from"]["path"] for e in events(coll, "file")] == ["notes/lit/pdfs/doe2019.pdf",
                                                                "notes/lit/sources/doe.pdf"]


def test_other_bytes_and_a_file_that_isn_t_there(coll, lib, tmp_path, monkeypatch, capsys):
    src = saved(tmp_path, "x.pdf", ROE)
    assert "aren't the ones named" in why(put(capsys, monkeypatch, lib, item(DOE, path=src)), DOE)
    assert "no such file" in why(put(capsys, monkeypatch, lib, item(DOE, path=tmp_path / "y.pdf")), DOE)
    assert "isn't in the collection" in why(put(capsys, monkeypatch, lib, item(DOE)), DOE)
    assert events(coll) == [] and list((coll / "files").iterdir()) == []


def test_a_file_known_only_from_a_project_that_is_out(coll, lib, tmp_path, monkeypatch, capsys):
    other = project(tmp_path / "work", "proj-b")
    put(capsys, monkeypatch, other, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    Collection(coll).append("project-out", project=ident(other), commit=None)
    for path in (None, at(coll, DOE)):
        got = put(capsys, monkeypatch, lib, item(DOE, path=path))
        assert "only from projects that are out" in why(got, DOE)
    assert len(events(coll, "file")) == 1


def test_a_path_in_the_collection_s_folder_is_the_file_that_was_named(coll, lib, tmp_path, monkeypatch, capsys):
    """Not another file there, though the one that was named is in the collection too."""
    for data in (DOE, ROE):
        put(capsys, monkeypatch, lib, item(data, f"{sha(data)[:4]}.pdf", saved(tmp_path, "got.pdf", data)))
    got = put(capsys, monkeypatch, lib, item(DOE, "x.pdf", at(coll, ROE)))
    assert why(got, DOE) == "its bytes aren't the ones named" and len(events(coll, "file")) == 2


def marked_run(p, **mark):
    """A lit run in a project, with a line that marks DOE's file; the file in its pdfs/."""
    run = run_in(p, n=1)
    Store(run).log_call(service="inbox", purpose="inbox", outcome="ok", paper="W0001", by="person", sha256=sha(DOE),
                        **mark)
    return saved(run, "pdfs/W0001.pdf", DOE)


@pytest.mark.parametrize("where", ["the run", "a copy", "another project's run"])
def test_a_file_that_stays_in_a_run_isn_t_taken(coll, lib, tmp_path, monkeypatch, capsys, where):
    """A line of a run says that it came from a project that isn't in, also of a copy of it in this project."""
    src = marked_run(project(tmp_path / "work", "proj-b") if where == "another project's run" else lib, stays="why")
    if where == "a copy":
        src = saved(tmp_path / "downloads", "x.pdf", DOE)
    got = put(capsys, monkeypatch, lib, item(DOE, path=src), item(ROE, path=saved(tmp_path, "got.pdf", ROE)))
    assert "has to stay out of lit's collection" in why(got, DOE, "stays")
    assert [e["sha256"] for e in events(coll, "file")] == [sha(ROE)]
    Collection(coll).store(src, sha(DOE), "pdf")                        # it came there another way, as a download
    Collection(coll).append("file", sha256=sha(DOE), **{"from": {"project": ident(lib), "run": "r"}})
    assert put(capsys, monkeypatch, lib, item(DOE))["files"][sha(DOE)]["refused"] == {}


@pytest.mark.parametrize("tree", [False, True])
def test_a_file_that_the_kit_s_record_says_stays_isn_t_taken(coll, lib, tmp_path, monkeypatch, capsys, tree):
    """The kit stored it in this project's library, from one that isn't in the collection. The record is in the git
    folder that the repository's worktrees share."""
    write(lib / ".git" / "research-kit" / "sources.jsonl", json.dumps({"sha256": sha(DOE), "stays": "why"}) + "\n")
    src = saved(lib, "notes/lit/sources/x.pdf", DOE)
    if tree:
        git(lib, "worktree", "add", "-q", "-b", "side", str(tmp_path / "tree"))
        lib = tmp_path / "tree"
        src = saved(lib, "notes/lit/sources/x.pdf", DOE)
    for path in (src, saved(tmp_path, "download.pdf", DOE)):
        assert why(put(capsys, monkeypatch, lib, item(DOE, path=path)), DOE, "stays")
    assert events(coll) == []


@pytest.mark.parametrize("place, mine", [
    ("proj-a/drafts/x.pdf", True), ("proj-a/notes/lit/sources/x.pdf", True), ("proj-b/x.pdf", True),
    ("proj-a/notes/lit/pdfs/doe2019.pdf", False), ("proj-a/notes/lit/inbox/x.pdf", False), ("downloads/x.pdf", False)])
def test_a_project_s_own_file_put_as_a_paper_is_marked(coll, lib, tmp_path, monkeypatch, capsys, place, mine):
    """So that no other project is given it: its name in the library is the one of a cited paper."""
    project(tmp_path / "work", "proj-b")
    download = saved(tmp_path, "got.pdf", DOE)
    src = saved(tmp_path / "work", place, DOE)
    for path in (src, src, download):
        assert put(capsys, monkeypatch, lib, item(DOE, path=path))["files"][sha(DOE)]["refused"] == {}
    assert [e.get("own", False) for e in events(coll, "file")] == [mine]


def test_a_project_s_own_file_is_marked_also_after_an_event_that_doesn_t_say_so(coll, lib, tmp_path, monkeypatch,
                                                                                capsys):
    put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    for _ in range(2):
        put(capsys, monkeypatch, lib, item(DOE, path=marked_run(lib, own=True)) if _ == 0 else item(DOE))
    assert [e.get("own", False) for e in events(coll, "file")] == [False, True]


def test_put_says_first_that_a_file_arrived(coll, lib, tmp_path, monkeypatch, capsys):
    """A file whose events of this computer say that it wasn't whole, and that is whole now (whole_now)."""
    Collection(coll)
    at(coll, DOE).write_bytes(DOE[:9])
    put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    at(coll, DOE).unlink()
    at(coll, DOE).write_bytes(DOE)
    put(capsys, monkeypatch, lib)
    assert [e["whole"] for e in events(coll, "file")] == [False, True]


unreadable = pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")


@unreadable
def test_a_file_that_can_t_be_read_and_the_rest(coll, lib, tmp_path, monkeypatch, capsys):
    src, closed = saved(tmp_path, "x.pdf", DOE), saved(tmp_path, "closed/y.pdf", ROE)
    src.chmod(0)
    closed.parent.chmod(0)
    try:
        third = b"%PDF-1.4 an invented third paper"
        got = put(capsys, monkeypatch, lib, item(DOE, path=src), item(ROE, path=closed),
                  item(third, path=saved(tmp_path, "got.pdf", third)))
    finally:
        closed.parent.chmod(0o755)
    for data in (DOE, ROE):
        assert why(got, data, "unreadable") == "it can't be read (Permission denied)"
    assert got["files"][sha(third)]["state"] == "here" and [e["sha256"] for e in events(coll)] == [sha(third)]


@unreadable
def test_a_file_of_the_collection_that_can_t_be_read(coll, lib, tmp_path, monkeypatch, capsys):
    src = saved(tmp_path, "got.pdf", DOE)
    put(capsys, monkeypatch, lib, item(DOE, path=src))
    at(coll, DOE).chmod(0)
    monkeypatch.setattr(lit_retrieval, "_digests", {})                  # as in the kit's next command
    got = ask(capsys, "path", sha(DOE), sha(ROE), "--project-dir", lib)["files"]
    assert got[sha(DOE)] == {"state": "unreadable", "path": None, "first": events(coll)[0]["time"], "stored": None}
    assert got[sha(ROE)]["state"] == "no"
    assert lit("collection", "path", sha(DOE), "--project-dir", lib) == 0
    assert f"{sha(DOE)}: in the collection, and can't be read here" in capsys.readouterr().out
    for path in (None, src, at(coll, DOE)):
        got = put(capsys, monkeypatch, lib, item(DOE, "x.pdf", path), item(ROE, path=saved(tmp_path, "r.pdf", ROE)))
        assert "can't be read here" in why(got, DOE, "unreadable") and got["files"][sha(ROE)]["state"] == "here"


@pytest.mark.parametrize("order", [1, -1])
def test_a_name_that_was_taken_isn_t_refused_too(coll, lib, tmp_path, monkeypatch, capsys, order):
    good, bad = item(DOE, path=saved(tmp_path, "g.pdf", DOE)), item(DOE, path=saved(tmp_path, "b.pdf", ROE))
    got = put(capsys, monkeypatch, lib, *[good, bad][::order])["files"][sha(DOE)]
    assert (got["names"], got["refused"]) == (["notes/lit/pdfs/doe2019.pdf"], {})


def test_the_answers_are_in_ascii(coll, lib, tmp_path, monkeypatch, capsys):
    name = "notes/lit/pdfs/m\u00fcller2019.pdf"
    stdin(monkeypatch, item(DOE, name, saved(tmp_path, "got.pdf", DOE)))
    capsys.readouterr()
    assert lit("collection", "put", "--stdin", "--project-dir", lib, "--json") == 0
    out = capsys.readouterr().out
    assert out.isascii() and json.loads(out)["files"][sha(DOE)]["names"] == [name]
    assert events(coll)[0]["from"]["path"] == name


def test_input_that_isn_t_utf_8(coll, lib, tmp_path, monkeypatch, capsys):
    said = json.dumps(item(DOE, path=saved(tmp_path, "got.pdf", DOE))).encode() + b'\n{"name": "m\xfcller.pdf"}\n'
    for command in ("put", "path"):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(said), "utf-8"))
        assert lit("collection", command, "--stdin", "--project-dir", lib) == 2
        err = capsys.readouterr().err
        assert f"{command}: the input isn't UTF-8" in err and "crashed" not in err and list(coll.iterdir()) == []


@pytest.mark.parametrize("command", ["path", "put"])
def test_a_library_whose_project_went_out_is_told_to_the_collection(coll, lib, tmp_path, monkeypatch, capsys, command):
    """The kit can be the only one that runs lit there. Once, and only for a project that the index shows."""
    put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    never = project(tmp_path / "work", "proj-b", "out")
    write(lib / "lit.toml", 'collection = "out"\n')
    git(lib, "commit", "-qam", "out")
    for p in (never, lib, lib):
        if command == "path":
            ask(capsys, "path", sha(DOE), "--project-dir", p)
        else:
            assert "declared out" in why(put(capsys, monkeypatch, p, item(DOE)), DOE)
    [e] = events(coll, "project-out")
    assert e["project"] == ident(lib) and e["commit"] == git(lib, "rev-parse", "HEAD").strip()
    assert sha(DOE) not in lit_collection_db.current(Collection(coll)).view.files


def test_trouble_with_telling_that_a_project_is_out_stops_nothing(coll, lib, tmp_path, monkeypatch, capsys):
    put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    write(lib / "lit.toml", 'collection = "out"\n')
    with monkeypatch.context() as m:
        m.setattr(Collection, "append", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")))
        assert lit("collection", "path", sha(DOE), "--project-dir", lib) == 0
    assert "aren't told yet that proj-a is out" in capsys.readouterr().err


def test_a_copy_that_is_arriving_is_left_alone_and_its_event_says_so(coll, lib, tmp_path, monkeypatch, capsys):
    Collection(coll)
    at(coll, DOE).write_bytes(DOE[:9])
    got = put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))["files"][sha(DOE)]
    assert (got["state"], got["path"], got["names"]) == ("arriving", None, ["notes/lit/pdfs/doe2019.pdf"])
    assert events(coll, "file")[0]["whole"] is False and at(coll, DOE).read_bytes() == DOE[:9]


def test_put_for_a_project_that_isn_t_in(coll, tmp_path, monkeypatch, capsys):
    p = project(tmp_path / "work", "proj-b", "out")
    got = put(capsys, monkeypatch, p, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    assert got["project"]["state"] == "out" and "proj-b is declared out" in why(got, DOE)
    assert list(coll.iterdir()) == []


def test_put_stops_when_the_folder_can_t_be_reached(coll, lib, tmp_path, monkeypatch, capsys):
    set_collection(tmp_path / "elsewhere")
    stdin(monkeypatch, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    assert lit("collection", "put", "--stdin", "--project-dir", lib, "--json") == 2
    out, err = capsys.readouterr()
    assert out == "" and str(tmp_path / "elsewhere") in err and "no file was stored" in err


@pytest.mark.parametrize("bad", [
    "not json", '["a"]', {"sha256": sha(ROE)}, {"sha256": "x", "name": "a.pdf"}, {"sha256": sha(ROE), "name": "/a.pdf"},
    {"sha256": sha(ROE), "name": "../a.pdf"}, {"sha256": sha(ROE), "name": ""}, {"sha256": sha(ROE), "name": "."},
    {"sha256": sha(ROE), "name": "a\0.pdf"}, {"sha256": sha(ROE), "name": "m\udcfcller.pdf"},
    {"sha256": sha(ROE), "name": "m\ud800.pdf"}, {"sha256": sha(ROE), "name": "a.pdf", "path": "/m\udcfcller.pdf"},
    {"sha256": sha(ROE), "name": "a.pdf", "path": "/a\0.pdf"},
    {"sha256": sha(ROE), "name": "a.pdf", "path": "/a.pdf", "named": "yes"},
    {"sha256": sha(ROE), "name": "a.pdf", "path": 3}, {"sha256": sha(ROE), "name": "a.pdf", "path": "a.pdf"}])
def test_a_bad_line_stops_put_before_a_file_is_stored(coll, lib, tmp_path, monkeypatch, capsys, bad):
    stdin(monkeypatch, item(DOE, path=saved(tmp_path, "got.pdf", DOE)), bad)
    assert lit("collection", "put", "--stdin", "--project-dir", lib) == 2
    assert "line 2" in capsys.readouterr().err
    assert list(coll.iterdir()) == [] or list((coll / "files").iterdir()) == []


def test_a_stop_before_the_event(coll, lib, tmp_path, monkeypatch, capsys):
    src = saved(tmp_path, "got.pdf", DOE)
    with monkeypatch.context() as m:
        m.setattr(Collection, "append", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
        stdin(m, item(DOE, path=src))
        with pytest.raises(KeyboardInterrupt):
            lit("collection", "put", "--stdin", "--project-dir", lib)
    assert at(coll, DOE).read_bytes() == DOE and events(coll) == []
    assert put(capsys, monkeypatch, lib, item(DOE, path=src))["files"][sha(DOE)]["refused"] == {}
    assert len(events(coll, "file")) == 1


def test_a_project_that_came_back_is_marked_in(coll, lib, tmp_path, monkeypatch, capsys):
    import time
    Collection(coll).append("project-out", project=ident(lib), commit=None)
    time.sleep(1.1)                                                     # a commit's time has whole seconds
    write(lib / "lit.toml", '# back in\ncollection = "in"\n')
    git(lib, "commit", "-qam", "back in")
    put(capsys, monkeypatch, lib, item(DOE, path=saved(tmp_path, "got.pdf", DOE)))
    assert [e["kind"] for e in events(coll)] == ["project-out", "project-in", "file"]
    assert sha(DOE) in lit_collection_db.current(Collection(coll)).view.files


def test_put_in_words(coll, lib, tmp_path, monkeypatch, capsys):
    page = saved(tmp_path, "page.html", b"<html>an invented page</html>")
    stdin(monkeypatch, item(DOE, path=saved(tmp_path, "got.pdf", DOE)), item(page.read_bytes(), "p.html", page))
    assert lit("collection", "put", "--stdin", "--project-dir", lib) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"put: notes/lit/pdfs/doe2019.pdf: {at(coll, DOE)}",
        "put: p.html: not taken: lit's collection takes PDFs and Word files only"]


# -- lit collection extract --------------------------------------------------------------------------------------------

@pytest.mark.needs_poppler
def test_extract_makes_the_texts_that_are_missing(coll, lib, tmp_path, monkeypatch, capsys):
    paper = page1_pdf("Widgets in Small Towns: A Field Study", lines=["A sentence on marmalade widgets."])
    put(capsys, monkeypatch, lib, item(paper, path=saved(tmp_path, "got.pdf", paper)))
    assert events(coll, "text") == []
    capsys.readouterr()
    assert lit("collection", "extract", sha(paper), "e" * 64) == 0
    assert capsys.readouterr().out.splitlines() == [
        "extract: 1 text read", f"extract: {'e' * 64}: no file here with this SHA-256"]
    [t] = events(coll, "text")
    assert (t["sha256"], t["pages"]) == (sha(paper), 3)
    assert lit("collection", "extract", sha(paper)) == 0
    assert capsys.readouterr().out.splitlines() == ["extract: 0 texts read; 1 had one already"]
    assert len(events(coll, "text")) == 1
    assert lit("collection", "text", "marmalade widgets") == 0 and "marmalade" in capsys.readouterr().out
    assert lit("collection", "extract", "doe2019") == 2


# -- status ------------------------------------------------------------------------------------------------------------

def test_status_says_gone_late_and_unnamed_files(coll, lib, tmp_path, monkeypatch, capsys):
    where = {"project": ident(lib), "path": "notes/lit/pdfs/doe2019.pdf", "sources": False}
    c = Collection(coll)
    c.append("file", sha256=sha(DOE), bytes=1, ext="pdf", pages=3, whole=True, **{"from": where})
    at(coll, ROE).write_bytes(ROE)
    import lit_store
    real = lit_store._now
    with monkeypatch.context() as m:
        computer(m, tmp_path, "host-b")
        m.setattr(lit_store, "_now", lambda: real() - lit_store.timedelta(days=8))
        Collection(coll).append("file", sha256="a" * 64, bytes=1, ext="pdf", pages=3, whole=True, **{"from": where})
        m.setattr(lit_store, "_now", real)
        Collection(coll).append("file", sha256="b" * 64, bytes=1, ext="pdf", pages=3, whole=True, **{"from": where})
    late = next(e["time"] for e in events(coll, "file") if e["sha256"] == "a" * 64)[:10]
    capsys.readouterr()
    assert lit("collection", "status") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1:5] == [
        "files: 3 (0 synced here, 2 not synced here yet, 1 gone from the collection, or not synced back yet)",
        f"gone from the collection, or not synced back yet: 1 file: {sha(DOE)} (proj-a, notes/lit/pdfs/doe2019.pdf)",
        f"not synced here for over 7 days: 1 file: {'a' * 64} (stored {late})",
        f"files that no event names (a command stopped before it wrote one: run it again): 1 file: {at(coll, ROE).name}"
    ]
    assert not any("b" * 64 in x for x in out)


def test_an_unreachable_folder_stops_extract(coll, tmp_path, capsys):
    set_collection(tmp_path / "elsewhere")
    assert lit("collection", "extract", sha(DOE)) == 2
    with pytest.raises(CollectionError):
        lit_collection.open_collection()
