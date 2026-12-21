"""Files and texts in the collection (collection spec §2.1, §2.4): each file once, named by its SHA-256, whatever its
name or extension; a checked link into place that never overwrites; a file that doesn't match its name not synced here
yet; this computer's old partial files removed and no one else's; two processes storing the same bytes; texts kept per
computer; names lit didn't write listed, hidden files left out."""
import hashlib
import multiprocessing
import os
import time

import pytest

import lit_collection
from collection_kit import coll, computer  # noqa: F401 - coll is a fixture
from lit_collection import Collection, CollectionError
from lit_fake import FILLER, pdf_bytes

DATA = pdf_bytes(["An invented widget study in small towns", "Jane Doe", *FILLER])
SHA = hashlib.sha256(DATA).hexdigest()
DAY = 86400


def originals(tmp_path):
    folder = tmp_path / "originals"
    folder.mkdir()
    for name in ("a.pdf", "B.PDF"):
        (folder / name).write_bytes(DATA)
    return folder


def test_a_file_is_stored_once_whatever_its_name_or_extension(coll, tmp_path):
    folder = originals(tmp_path)
    c = Collection(coll)
    got = [c.store(folder / n, SHA, "pdf") for n in ("a.pdf", "B.PDF", "a.pdf")]
    assert got == [coll / "files" / f"{SHA}.pdf"] * 3
    assert sorted(p.name for p in (coll / "files").iterdir()) == [f"{SHA}.pdf"]
    assert (coll / "files" / f"{SHA}.pdf").read_bytes() == DATA
    assert sorted(p.name for p in folder.iterdir()) == ["B.PDF", "a.pdf"]                 # never moved or deleted
    assert c.file_path(SHA) == got[0] and c.file_ok(got[0])


def test_a_file_that_doesn_t_match_its_name_is_not_synced_here_yet(coll, tmp_path):
    """S17: a copy still arriving from another computer is left alone, never overwritten; store says it isn't whole
    here (None) and raises nothing."""
    folder = originals(tmp_path)
    c = Collection(coll)
    final = coll / "files" / f"{SHA}.pdf"
    final.write_bytes(DATA[:100])                                       # a partial sync
    assert c.file_path(SHA) is None and not c.file_ok(final)
    assert c.store(folder / "a.pdf", SHA, "pdf") is None
    assert final.read_bytes() == DATA[:100]
    assert sorted(p.name for p in (coll / "files").iterdir()) == [final.name]           # no .part left


def test_a_source_that_changes_while_it_is_copied_is_refused(coll, tmp_path):
    folder = originals(tmp_path)
    with pytest.raises(CollectionError, match="changed while it was copied"):
        Collection(coll).store(folder / "a.pdf", "0" * 64, "pdf")
    assert list((coll / "files").iterdir()) == []


def test_this_computer_s_old_partial_files_go(coll):
    c = Collection(coll)
    me = c.computer()
    old, new = time.time() - 2 * DAY, time.time() - 3600
    names = {"files": (f"{SHA}.pdf.{me}.11.part", f"{SHA}.pdf.{me}.12.part", f"{SHA}.pdf.c-0000000f.13.part"),
             "text": (f"{SHA}.{me}.txt.11.part", f"{SHA}.{me}.txt.12.part", f"{SHA}.c-0000000f.txt.13.part")}
    for folder, (mine_old, mine_new, theirs_old) in names.items():
        for name, when in ((mine_old, old), (mine_new, new), (theirs_old, old)):
            path = coll / folder / name
            path.write_bytes(b"part")
            os.utime(path, (when, when))
    c.clean_parts()
    for folder, (mine_old, mine_new, theirs_old) in names.items():
        assert sorted(p.name for p in (coll / folder).iterdir()) == sorted([mine_new, theirs_old])


def _store_many(folder: str, src: str, n: int) -> None:
    c = Collection(lit_collection.Path(folder))
    for _ in range(n):
        c.store(lit_collection.Path(src), SHA, "pdf")


def test_two_processes_store_the_same_bytes(coll, tmp_path):
    folder = originals(tmp_path)
    Collection(coll).computer()                                         # made before the fork, as one computer's
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_store_many, args=(str(coll), str(folder / "a.pdf"), 20)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    assert sorted(p.name for p in (coll / "files").iterdir()) == [f"{SHA}.pdf"]
    assert Collection(coll).file_ok(coll / "files" / f"{SHA}.pdf")


def test_nothing_is_overwritten(coll, tmp_path):
    folder = originals(tmp_path)
    c = Collection(coll)
    final = c.store(folder / "a.pdf", SHA, "pdf")
    inode = os.stat(final).st_ino
    assert c.store(folder / "B.PDF", SHA, "pdf") == final and os.stat(final).st_ino == inode


def test_names_lit_didn_t_write_are_listed(coll):
    c = Collection(coll)
    me = c.computer()
    lit_wrote = [f"files/{SHA}.pdf", f"files/{SHA}.docx.{me}.4.part", f"text/{SHA}.{me}.txt",
                 f"text/{SHA}.{me}.txt.4.part", f"index/{me}.jsonl", f"review/{me}.csv"]
    strays = [f"files/{SHA} (host-b's conflicted copy).pdf", "index/c-1a2b3c4d (conflicted copy).jsonl", "notes.txt"]
    for name in [*lit_wrote, *strays, "files/.DS_Store", ".dropbox"]:
        (coll / name).write_bytes(b"x")
    assert c.strays() == sorted(strays)


def test_texts_are_per_computer(coll, tmp_path, monkeypatch):
    first = Collection(coll)
    c1 = first.computer()
    one = first.write_text(SHA, "x")
    computer(monkeypatch, tmp_path, "host-b")
    second = Collection(coll)
    c2 = second.computer()
    two = second.write_text(SHA, "x")
    assert c1 != c2
    assert sorted(p.name for p in (coll / "text").iterdir()) == sorted([f"{SHA}.{c1}.txt", f"{SHA}.{c2}.txt"])
    for cid, got in ((c1, one), (c2, two)):
        path = second.text_path(SHA, cid)
        assert path == coll / "text" / f"{SHA}.{cid}.txt"
        assert got == hashlib.sha256(path.read_bytes()).hexdigest()
