"""The collection's database (collection spec §2.5): FTS5 checked, one per computer in lit's cache (never in the
collection), read incrementally (a torn last line, a file that shrank or was rewritten, a bad line counted), an event
before its file and text, two processes, a rebuild giving the same answers, a damaged database rebuilt, regrouping
that never re-indexes, files hashed once while they stay the same, and another collection rebuilding it."""
import hashlib
import json
import multiprocessing
from pathlib import Path

import pytest

import lit_collection
import lit_collection_db
import lit_paths
import lit_quotes
import lit_retrieval
from collection_kit import A, coll, event, set_collection  # noqa: F401 - coll is a fixture
from lit_collection import Collection
from lit_collection_db import need_fts5, open_db
from lit_paths import LitError

OTHER = "c-0000000b"
GIZMO = "Gizmo counts rose in every invented town we studied.\fThe second page says nothing about gizmos at all."


def db_file() -> Path:
    return lit_paths.cache_dir() / "collection" / "collection.sqlite"


def other_file(folder: Path) -> Path:
    return folder / "index" / f"{OTHER}.jsonl"


def line(e: dict) -> str:
    return json.dumps(e) + "\n"


def held(c: Collection, n: int, doi: str, abstract: str = "", lit_id: str = "W0001") -> str:
    """A run's paper with an OpenAlex record; its event ID."""
    fields = {"title": f"Invented widget study {n} in small towns", "authors": ["Jane Doe"], "year": 2019,
              "doi": doi, "openalex": f"W90{n:02d}", "abstract": abstract, "venue": "Town Studies"}
    return c.append("paper", project=A, run="notes/lit/searches/run", lit_id=lit_id,
                    records=[{"source": "openalex", "source_id": f"W90{n:02d}", "fields": fields}], found_by=["s1"],
                    absorbed=[])


def stored(c: Collection, tmp_path: Path, data: bytes, text: str | None = None, *, write=True) -> str:
    """A file's event, its bytes in the collection (unless `write` is False), and its text with its event."""
    sha = hashlib.sha256(data).hexdigest()
    c.append("file", sha256=sha, bytes=len(data), ext="pdf", pages=2,
             **{"from": {"project": A, "path": f"notes/lit/pdfs/{sha[:6]}.pdf", "sources": False}})
    if write:
        src = tmp_path / f"{sha[:6]}.pdf"
        src.write_bytes(data)
        c.store(src, sha, "pdf")
    if text is not None:
        paged = lit_quotes.paged(text, sha)
        text_sha = c.write_text(sha, paged) if write else hashlib.sha256(paged.encode("utf-8")).hexdigest()
        c.append("text", sha256=sha, text_sha256=text_sha, pages=text.count("\f") + 1, chars=len(text), first=len(text),
                 thin=0, scan=False, cut=False, timeout=False, unreadable=False)
    return sha


def test_without_fts5_lit_stops_clearly(monkeypatch):
    monkeypatch.setattr(lit_collection_db, "PROBE", "CREATE VIRTUAL TABLE t USING no_such_module(x)")
    with pytest.raises(LitError, match="FTS5"):
        need_fts5()


def test_the_database_is_on_this_computer_not_in_the_collection(coll):
    c = Collection(coll)
    held(c, 1, "10.5555/w.1")
    with open_db(c) as db:
        assert list(db.view.papers) == ["doi:10.5555/w.1"]
    assert db_file().is_file()
    assert not [p for p in coll.rglob("*") if p.name.endswith(".sqlite")]


def test_it_reads_only_what_is_new(coll, monkeypatch):
    c = Collection(coll)
    held(c, 1, "10.5555/w.1")
    with open_db(c):
        pass
    size = (coll / "index" / f"{c.computer()}.jsonl").stat().st_size
    starts = []
    real = lit_collection.read_lines

    def spy(path, start):
        starts.append((Path(path).name, start))
        return real(path, start)
    monkeypatch.setattr(lit_collection, "read_lines", spy)
    held(c, 2, "10.5555/w.2", lit_id="W0002")
    with open_db(c) as db:
        assert sorted(db.view.papers) == ["doi:10.5555/w.1", "doi:10.5555/w.2"]
    assert starts == [(f"{c.computer()}.jsonl", size)]


def test_a_torn_last_line_a_file_that_shrank_and_one_rewritten(coll):
    c = Collection(coll)
    path = other_file(coll)
    one, two, three = (event("link", by=OTHER, a=f"doi:10.5555/w.{n}", b=f"doi:10.5555/x.{n}") for n in (1, 2, 3))

    def read() -> list[str]:
        with open_db(c) as db:
            return [e["a"] for e in db.view.events]

    path.write_text(line(one) + line(two)[:25])
    assert read() == ["doi:10.5555/w.1"]
    path.write_text(line(one) + line(two))
    assert read() == ["doi:10.5555/w.1", "doi:10.5555/w.2"]
    path.write_text(line(one))
    assert read() == ["doi:10.5555/w.1"]
    path.write_text(line(one) + line(two) + line(three))
    assert read() == ["doi:10.5555/w.1", "doi:10.5555/w.2", "doi:10.5555/w.3"]
    changed = line(two).replace("doi:10.5555/w.2", "doi:10.5555/w.9")
    assert len(changed) == len(line(two))
    path.write_text(line(one) + changed + line(three))
    assert read() == ["doi:10.5555/w.1", "doi:10.5555/w.9", "doi:10.5555/w.3"]


def test_a_bad_line_is_counted_and_skipped(coll):
    c = Collection(coll)
    one, two = (event("link", by=OTHER, a=f"doi:10.5555/w.{n}", b=f"doi:10.5555/x.{n}") for n in (1, 2))
    other_file(coll).write_text(line(one) + "not an event\n" + line(two))
    with open_db(c) as db:
        assert db.bad_lines() == {OTHER: 1}
        assert [e["a"] for e in db.view.events] == ["doi:10.5555/w.1", "doi:10.5555/w.2"]


def test_an_event_before_its_file_and_its_text(coll, tmp_path):
    c = Collection(coll)
    data = b"%PDF-1.4 an invented file"
    sha = stored(c, tmp_path, data, GIZMO, write=False)
    with open_db(c) as db:
        f = db.view.files[sha]
        assert f.here is False and f.text is None
        assert db.pages_ranked("gizmo") == []
    src = tmp_path / "late.pdf"
    src.write_bytes(data)
    c.store(src, sha, "pdf")
    c.write_text(sha, lit_quotes.paged(GIZMO, sha))
    with open_db(c) as db:
        f = db.view.files[sha]
        assert f.here is True and f.text is not None
        assert sorted((s, page) for s, page, _, _ in db.pages_ranked("gizmo")) == [(sha, 1), (sha, 2)]
        pid = db.pages_ranked("rose")[0][2]
        assert "\x02rose\x03" in db.passage(pid, "rose")


def _open_many(folder: str, n: int) -> None:
    c = Collection(Path(folder))
    for _ in range(n):
        with open_db(c):
            pass


def _append_links(folder: str, n: int) -> None:
    c = Collection(Path(folder))
    for k in range(n):
        c.append("link", a=f"doi:10.5555/w.{k}", b=f"doi:10.5555/x.{k}")


def test_two_processes_bring_it_up_to_date(coll):
    Collection(coll).computer()
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_open_many, args=(str(coll), 5)) for _ in range(2)]
    procs.append(ctx.Process(target=_append_links, args=(str(coll), 50)))
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
        assert p.exitcode == 0
    with open_db(Collection(coll)) as db:
        assert len(db.view.events) == 50


def answers(c: Collection) -> tuple:
    with open_db(c) as db:
        return (sorted(db.view.papers), db.records_ranked("widget"),
                [(sha, page, rank) for sha, page, _, rank in db.pages_ranked("gizmo")], db.held())


def test_a_rebuild_from_nothing_gives_the_same_answers(coll, tmp_path):
    c = Collection(coll)
    held(c, 1, "10.5555/w.1", "Widgets helped one town.")
    held(c, 2, "10.5555/w.2", "Widgets and gizmos in two towns.", lit_id="W0002")
    stored(c, tmp_path, b"%PDF-1.4 the first invented file", GIZMO)
    stored(c, tmp_path, b"%PDF-1.4 the second invented file", "Nothing but gizmo after gizmo here.")
    before = answers(c)
    assert len(before[1]) == 2 and len(before[2]) == 3
    db_file().unlink()
    assert answers(c) == before


def test_a_damaged_database_is_rebuilt(coll, capsys):
    c = Collection(coll)
    held(c, 1, "10.5555/w.1")
    with open_db(c):
        pass
    capsys.readouterr()
    db_file().write_bytes(b"this is not a database" * 100)
    with open_db(c) as db:
        assert list(db.view.papers) == ["doi:10.5555/w.1"]
    assert capsys.readouterr().err.count("rebuilt from the folder") == 1
    with open_db(c):
        pass
    assert "rebuilt" not in capsys.readouterr().err


def test_regrouping_never_reindexes(coll):
    c = Collection(coll)
    held(c, 1, "10.5555/w.1", "Widgets helped one town.")
    held(c, 2, "10.5555/w.2", "Widgets helped another town.", lit_id="W0002")

    def rows() -> tuple:
        with open_db(c) as db:
            return len(db.view.papers), db.conn.execute("SELECT rowid FROM record_fts ORDER BY rowid").fetchall()
    before = rows()
    c.append("link", a="doi:10.5555/w.1", b="doi:10.5555/w.2")
    after = rows()
    assert before[0] == 2 and after[0] == 1
    assert after[1] == before[1] and len(before[1]) == 2


def test_a_file_is_checked_once_while_its_size_and_time_stay(coll, tmp_path, monkeypatch):
    c = Collection(coll)
    stored(c, tmp_path, b"%PDF-1.4 an invented file", GIZMO)
    hashed = []
    real = lit_retrieval.sha256
    monkeypatch.setattr(lit_retrieval, "sha256", lambda p: (hashed.append(Path(p).name), real(p))[1])
    with open_db(c) as db:
        assert len(hashed) == 2 and all(f.here for f in db.view.files.values())
    hashed.clear()
    with open_db(c):
        pass
    assert hashed == []


def test_another_collection_rebuilds(coll, tmp_path):
    c = Collection(coll)
    held(c, 1, "10.5555/w.1")
    with open_db(c) as db:
        assert list(db.view.papers) == ["doi:10.5555/w.1"]
    elsewhere = tmp_path / "Dropbox" / "another-collection"
    elsewhere.mkdir()
    set_collection(elsewhere)
    with open_db(Collection(elsewhere)) as db:
        assert db.view.papers == {} and db.view.events == []


def test_only_damage_rebuilds_the_database(coll, monkeypatch, capsys):
    """S3: an error that isn't damage (a full disk) is raised, and the database is left as it is; damage is a file
    SQLite calls malformed or not a database, or one whose integrity check fails."""
    import sqlite3
    c = Collection(coll)
    held(c, 1, "10.5555/w.1")
    with open_db(c):
        pass
    before = db_file().read_bytes()

    def full(self):
        raise sqlite3.OperationalError("database or disk is full")
    capsys.readouterr()
    with monkeypatch.context() as m:
        m.setattr(lit_collection_db.Database, "_read_index", full)
        with pytest.raises(sqlite3.OperationalError, match="disk is full"):
            with open_db(c):
                pass
    assert db_file().read_bytes() == before and "rebuilt" not in capsys.readouterr().err
    assert not lit_collection_db.damaged(db_file(), sqlite3.OperationalError("database is locked"))
    db_file().write_bytes(b"\0" * 4096)
    assert lit_collection_db.damaged(db_file(), sqlite3.DatabaseError("an invented error"))
    assert lit_collection_db.damaged(db_file(), sqlite3.DatabaseError("database disk image is malformed"))


def test_current_lets_the_lock_go(coll):
    """S4: current() brings the database up to date under its lock, lets it go, and keeps the view."""
    from collection_kit import db_lock_free
    c = Collection(coll)
    held(c, 1, "10.5555/w.1")
    db = lit_collection_db.current(c)
    assert db_lock_free() and list(db.view.papers) == ["doi:10.5555/w.1"] and db.conn is None
    with open_db(c):
        assert not db_lock_free()
        with pytest.raises(lit_collection.CollectionError, match="busy"):
            lit_collection_db.current(c, wait=False)
