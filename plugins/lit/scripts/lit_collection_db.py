"""lit's collection database (collection spec §2.5): SQLite with FTS5. Standard library only; Python 3.11+.

- **One per computer,** at <lit cache>/collection/collection.sqlite, never in the collection's folder (Dropbox).
- **Brought up to date before every use,** under a lock beside it (collection.lock): each computer's index
  file read from where it was left (read again from the start when it shrank, or the 4 KB before that point changed:
  a Dropbox restore, a conflict, a cut line); each name in files/ and text/ hashed only when its size or time changed;
  the view (lit_collection_papers.View) worked out in full from every event.
- **The lock is held only while the database is read or brought up to date** (review fix S4): find, text, show and
  status wait for it, and hold it while they read; a run's hook tries it once (busy: the run says so, and `lit
  collection sync` writes the run later); identify, resume, apply, add and sync take a brought-up-to-date copy of the
  view (current()) and let it go before their calls and text extraction, so no one waits behind those.
- **Rebuilt when missing or damaged** (SQLite says the file is malformed or not a database, or its integrity check
  fails), or made for another collection: it costs time and loses nothing. Any other error (a full disk, say) is
  raised, and the database left as it is (review fix S3).
- **Tables:** what was read (reads), the events, the files and texts checked, the index records, papers with their
  identifiers, files and sightings (rewritten from the view each time, as JSON), and two full-text indexes (tokenizer
  porter unicode61, accents removed): one over each record's title, authors, venue and abstract, one over each file's
  text page by page.
- **Indexes are kept per record and per file, never per key,** so regrouping never re-indexes: a record's row is
  replaced only when its fields change, a file's pages only when the text it reads changes."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_paths  # noqa: E402
import lit_project  # noqa: E402
import lit_quotes  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_store  # noqa: E402
from lit_collection_papers import Here, View, computer_of, order  # noqa: E402
from lit_paths import LitError  # noqa: E402

SCHEMA = "1"
PROBE = "CREATE VIRTUAL TABLE t USING fts5(x)"
TOKENS = "porter unicode61 remove_diacritics 2"
TAIL = 4096
TABLES = f"""
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE reads(computer TEXT PRIMARY KEY, offset INTEGER, size INTEGER, tail TEXT, bad INTEGER);
CREATE TABLE events(id TEXT PRIMARY KEY, computer TEXT, kind TEXT, digest TEXT, body TEXT);
CREATE TABLE checked(name TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, sha256 TEXT);
CREATE TABLE records(rid INTEGER PRIMARY KEY, source TEXT, source_id TEXT, digest TEXT, UNIQUE(source, source_id));
CREATE VIRTUAL TABLE record_fts USING fts5(title, authors, venue, abstract, tokenize='{TOKENS}');
CREATE TABLE pages(pid INTEGER PRIMARY KEY, sha256 TEXT, page INTEGER);
CREATE VIRTUAL TABLE page_fts USING fts5(body, tokenize='{TOKENS}');
CREATE TABLE indexed(sha256 TEXT PRIMARY KEY, text_sha256 TEXT);
CREATE TABLE papers(key TEXT PRIMARY KEY, body TEXT);
CREATE TABLE identifiers(identifier TEXT, key TEXT);
CREATE TABLE files(sha256 TEXT PRIMARY KEY, key TEXT, body TEXT);
CREATE TABLE sightings(project TEXT, run TEXT, lit_id TEXT, key TEXT, body TEXT);
"""
DAMAGED = "lit: collection: the database was damaged; rebuilt from the folder"


def need_fts5() -> None:
    try:
        with contextlib.closing(sqlite3.connect(":memory:")) as c:
            c.execute(PROBE)
    except sqlite3.OperationalError:
        raise LitError("lit's collection needs SQLite's full-text search (FTS5), which this Python's sqlite3 lacks; "
                       "point LIT_PYTHON at a Python built with it") from None


def folder() -> Path:
    return lit_paths.cache_dir() / "collection"


BUSY = ("lit's collection database on this computer is busy (another lit collection command is bringing it up to "
        "date)")


@contextlib.contextmanager
def open_db(coll, wait: bool = True):
    """The database, brought up to date, under cache_dir()/collection/collection.lock: waited for, or with `wait`
    False tried once (CollectionError when it is busy)."""
    need_fts5()
    here = folder()
    here.mkdir(parents=True, exist_ok=True)
    with (here / "collection.lock").open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise lit_collection.CollectionError(BUSY) from None
        db = Database(coll, here / "collection.sqlite")
        try:
            db.update()
            yield db
        finally:
            db.close()


def current(coll, wait: bool = True) -> "Database":
    """The database brought up to date under its lock, then let go: its view, events and digests stay, for a command
    that calls OpenAlex or Crossref or extracts text without holding the lock (review fix S4). Its connection is
    closed."""
    with open_db(coll, wait) as db:
        return db


def mark(coll, db, p) -> str | None:
    """A project's declaration, told to every computer (§2.6): `project-out` for a project declared out that the view
    still shows (a source or a sighting of it), with the commit that declared it out (lit_project.out_commit);
    `project-in` for one declared in whose own latest `project-out` or `project-in` is a `project-out`, from a
    checkout whose lit.toml was last committed after it (blocked). Another project's `project-out` (a clone sharing a root commit) is
    never undone from here: status shows it. The kind written, or None. A project with no declaration writes nothing
    (plan settled point 4)."""
    if p.name is None or p.declared is None:
        return None
    if p.declared == "out":
        if not db.view.hidden(p.ident) and db.view.names(p.ident):
            coll.append("project-out", project=p.ident, commit=lit_project.out_commit(p))
            return "project-out"
        return None
    last = db.view.last_marked(p.ident)
    if last is not None and last["kind"] == "project-out" and blocked(db, p) is None:
        coll.append("project-in", project=p.ident)
        return "project-in"
    return None


def blocked(db, p) -> str | None:
    """Why a checkout of a project declared in writes nothing of it (review fix S2, as the re-check changed it): the
    project's own latest `project-out` or `project-in` is a `project-out`, and this checkout's lit.toml was last
    committed before that event (lit_project.declared_since): an older branch, or an `in` not committed since the
    project went out. None when it may write."""
    if not p.in_:
        return None
    last = db.view.last_marked(p.ident)
    if last is None or last["kind"] != "project-out":
        return None
    since = lit_project.declared_since(p)
    went_out = lit_store.moment(last["time"])
    if since is not None and since > went_out.replace(microsecond=0):   # a commit's time has whole seconds: a later
        return None                                                       # second, so a tie stays out (fail closed)
    return (f"declared out on {went_out.date().isoformat()} (by {last['id'].split(':')[0]}), and this checkout's "
            f"{lit_project.FILE} was last committed before that (an older branch, or an `in` not committed since); "
            f"to bring the project back in, commit a change to its {lit_project.FILE} here")


def seen(p) -> None:
    """A project met that hasn't declared, kept on this computer for status (state_dir()/collection/seen.json): its
    name and when. Nothing of it goes to the collection."""
    if p.name is None or p.declared is not None:
        return
    data = read_seen()
    data[p.name] = lit_store.iso_ms(lit_store._now())
    lit_store.atomic(seen_path(), json.dumps(data, sort_keys=True) + "\n")


def seen_path() -> Path:
    return lit_paths.state_dir() / "collection" / "seen.json"


def read_seen() -> dict[str, str]:
    """The projects met on this computer that hadn't declared: name -> when last met."""
    path = seen_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(data)
    except FileNotFoundError:
        return {}
    except (UnicodeDecodeError, ValueError):
        raise LitError(f"{path} isn't lit's list of projects that haven't declared; delete it") from None
    return data


def subject(e: dict) -> str | None:
    """What a run's event is about, so that it is written again only when what it says changed (plan settled point
    21): a paper per lit ID, a decision per lit ID and stage, an event made from a line of a run's calls.jsonl once
    per line and kind. None for events of other kinds."""
    kind = e.get("kind")
    if kind in ("paper", "decision"):
        p = e["project"]
        out = f"{kind}|{p['name']}|{','.join(sorted(p.get('roots') or []))}|{e['run']}|{e['lit_id']}"
        return out + (f"|{e['stage']}" if kind == "decision" else "")
    where = e.get("from")
    if isinstance(where, dict) and where.get("line") and isinstance(where.get("project"), dict):
        p = where["project"]
        return f"line|{p['name']}|{','.join(sorted(p.get('roots') or []))}|{where.get('run')}|{where['line']}|{kind}"
    return None


CORRUPT = ("malformed", "not a database")


def damaged(path: Path, e: sqlite3.DatabaseError) -> bool:
    """Whether an error means the database file is damaged: SQLite says it is malformed or not a database, or its
    integrity check fails. A full disk, a lock or a missing table is not damage."""
    if any(word in str(e).lower() for word in CORRUPT):
        return True
    if not Path(path).exists():
        return False
    try:
        with contextlib.closing(sqlite3.connect(path)) as c:
            rows = c.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as check:
        return any(word in str(check).lower() for word in CORRUPT)
    return rows != [("ok",)]


def _tail(path: Path, end: int) -> str:
    """The SHA-256 of the TAIL bytes before `end`."""
    with path.open("rb") as fh:
        fh.seek(max(0, end - TAIL))
        return hashlib.sha256(fh.read(end - max(0, end - TAIL))).hexdigest()


def _text(value) -> str:
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    return "" if value is None else str(value)


class Database:
    """The collection's database on this computer, opened for one command by open_db."""

    def __init__(self, coll, path: Path):
        self.coll, self.path = coll, Path(path)
        self.conn: sqlite3.Connection | None = None
        self.view: View | None = None
        self.events: list[dict] = []
        self._digests: dict[str, str] = {}

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    # -- bringing it up to date ------------------------------------------------------------------------------------
    def update(self) -> None:
        """Brought up to date; rebuilt from the folder only when the file is damaged (damaged()). Any other error is
        raised, and the file left as it is."""
        try:
            self._update()
        except sqlite3.DatabaseError as e:
            self.close()
            if not damaged(self.path, e):
                raise
            self.path.unlink(missing_ok=True)
            print(DAMAGED, file=sys.stderr)
            self._update()

    def _update(self) -> None:
        self._connect()
        with self.conn:
            self._read_index()
            self._load_events()
            here = self._check_names()
            self.view = View(self.events, here)
            self._index_records()
            self._index_pages()
            self._write_view()

    def _connect(self) -> None:
        """The database for this collection, made when it is missing or was made for another (or an older schema)."""
        if self.conn is not None:
            return
        fresh = not self.path.exists()
        self.conn = sqlite3.connect(self.path)
        if not fresh:
            meta = dict(self.conn.execute("SELECT k, v FROM meta").fetchall())
            if meta.get("schema") == SCHEMA and meta.get("collection") == str(self.coll.folder):
                return
            self.close()
            self.path.unlink()
            self.conn = sqlite3.connect(self.path)
        with self.conn:
            self.conn.executescript(TABLES)
            self.conn.executemany("INSERT INTO meta VALUES (?, ?)",
                                  [("schema", SCHEMA), ("collection", str(self.coll.folder))])

    def _read_index(self) -> None:
        """Each computer's index file, from where it was left; again from the start when it shrank or its tail
        changed. A computer whose file is gone loses its events."""
        c, seen = self.conn, set()
        for path in sorted(self.coll.index.iterdir()):
            m = lit_collection.INDEX_RE.fullmatch(path.name)
            if not m:
                continue
            computer = m.group(1)
            seen.add(computer)
            try:
                size = path.stat().st_size
            except FileNotFoundError:
                continue
            row = c.execute("SELECT offset, tail, bad FROM reads WHERE computer = ?", (computer,)).fetchone()
            start, bad = 0, 0
            if row is not None:
                offset, tail, bad = row
                if size >= offset and _tail(path, offset) == tail:
                    if size == offset:
                        continue
                    start = offset
                else:
                    c.execute("DELETE FROM events WHERE computer = ?", (computer,))
                    bad = 0
            events, more, end = lit_collection.read_lines(path, start)
            c.executemany("INSERT OR REPLACE INTO events VALUES (?, ?, ?, ?, ?)",
                          [(e["id"], computer, e["kind"], lit_collection.digest(e), json.dumps(e, ensure_ascii=False))
                           for e in events])
            c.execute("INSERT OR REPLACE INTO reads VALUES (?, ?, ?, ?, ?)",
                      (computer, end, size, _tail(path, end), bad + more))
        for (computer,) in c.execute("SELECT computer FROM reads").fetchall():
            if computer not in seen:
                c.execute("DELETE FROM events WHERE computer = ?", (computer,))
                c.execute("DELETE FROM reads WHERE computer = ?", (computer,))

    def _load_events(self) -> None:
        rows = [(json.loads(body), digest) for body, digest in self.conn.execute("SELECT body, digest FROM events")]
        self.events = sorted((e for e, _ in rows), key=order)
        self._digests = {e["id"]: digest for e, digest in rows}

    def _check_names(self) -> Here:
        """Which files and texts are whole here: each name lit writes in files/ and text/, hashed when its size or
        time changed. A file is whole when its SHA-256 is its name; a text when its SHA-256 is its text event's."""
        c = self.conn
        old = {name: (size, mtime, sha) for name, size, mtime, sha in c.execute("SELECT * FROM checked")}
        now: dict[str, str] = {}
        for top, pattern in (("files", lit_collection.FILE_RE), ("text", lit_collection.TEXT_RE)):
            for path in sorted((self.coll.folder / top).iterdir()):
                if not pattern.fullmatch(path.name):
                    continue
                name = f"{top}/{path.name}"
                try:
                    st = path.stat()
                    if name in old and old[name][:2] == (st.st_size, st.st_mtime_ns):
                        now[name] = old[name][2]
                        continue
                    now[name] = lit_retrieval.sha256(path)
                except FileNotFoundError:
                    continue
                c.execute("INSERT OR REPLACE INTO checked VALUES (?, ?, ?, ?)", (name, st.st_size, st.st_mtime_ns,
                                                                                  now[name]))
        for name in old.keys() - now.keys():
            c.execute("DELETE FROM checked WHERE name = ?", (name,))
        files = frozenset(m.group(1) for name, sha in now.items()
                          if (m := lit_collection.FILE_RE.fullmatch(name.removeprefix("files/"))) and m.group(1) == sha)
        wanted: dict[tuple, str] = {}
        for e in self.events:
            if e["kind"] == "text" and e.get("text_sha256"):
                wanted[(e["sha256"], computer_of(e))] = e["text_sha256"]
        texts = frozenset((sha, computer) for (sha, computer), want in wanted.items()
                          if now.get(f"text/{sha}.{computer}.txt") == want)
        return Here(files, texts)

    def _index_records(self) -> None:
        """Each live record's row in record_fts, replaced when its fields change; a record no longer live loses it."""
        c = self.conn
        old = {(s, sid): (rid, digest) for rid, s, sid, digest in c.execute("SELECT * FROM records")}
        live = self.view.records
        for node, fields in live.items():
            digest = hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            if node in old and old[node][1] == digest:
                continue
            if node in old:
                rid = old[node][0]
                c.execute("DELETE FROM record_fts WHERE rowid = ?", (rid,))
                c.execute("UPDATE records SET digest = ? WHERE rid = ?", (digest, rid))
            else:
                rid = c.execute("INSERT INTO records(source, source_id, digest) VALUES (?, ?, ?)",
                                (*node, digest)).lastrowid
            c.execute("INSERT INTO record_fts(rowid, title, authors, venue, abstract) VALUES (?, ?, ?, ?, ?)",
                      (rid, _text(fields.get("title")), _text(fields.get("authors")), _text(fields.get("venue")),
                       _text(fields.get("abstract"))))
        for node in old.keys() - live.keys():
            c.execute("DELETE FROM record_fts WHERE rowid = ?", (old[node][0],))
            c.execute("DELETE FROM records WHERE rid = ?", (old[node][0],))

    def _index_pages(self) -> None:
        """Each file's pages in page_fts, from the text the view chose for it (Task 7's rule), replaced when that text
        changes; a scan's text isn't indexed, and a file with no text here loses its pages."""
        c = self.conn
        old = dict(c.execute("SELECT sha256, text_sha256 FROM indexed").fetchall())
        want = {sha: f.text for sha, f in self.view.files.items() if f.text and not f.text.get("scan")}
        for sha in old.keys() - want.keys():
            self._drop_pages(sha)
        for sha, t in sorted(want.items()):
            if old.get(sha) == t["text_sha256"]:
                continue
            self._drop_pages(sha)
            for n, body in enumerate(lit_quotes.pages(self.coll.text_path(sha, computer_of(t))), 1):
                pid = c.execute("INSERT INTO pages(sha256, page) VALUES (?, ?)", (sha, n)).lastrowid
                c.execute("INSERT INTO page_fts(rowid, body) VALUES (?, ?)", (pid, body))
            c.execute("INSERT OR REPLACE INTO indexed VALUES (?, ?)", (sha, t["text_sha256"]))

    def _drop_pages(self, sha: str) -> None:
        c = self.conn
        c.execute("DELETE FROM page_fts WHERE rowid IN (SELECT pid FROM pages WHERE sha256 = ?)", (sha,))
        c.execute("DELETE FROM pages WHERE sha256 = ?", (sha,))
        c.execute("DELETE FROM indexed WHERE sha256 = ?", (sha,))

    def _write_view(self) -> None:
        """papers, identifiers, files and sightings, rewritten from the view."""
        c, view = self.conn, self.view
        for table in ("papers", "identifiers", "files", "sightings"):
            c.execute(f"DELETE FROM {table}")
        c.executemany("INSERT INTO papers VALUES (?, ?)",
                      [(k, json.dumps(paper_body(p), ensure_ascii=False)) for k, p in view.papers.items()])
        c.executemany("INSERT INTO identifiers VALUES (?, ?)",
                      [(i, k) for k, p in view.papers.items() for i in p.identifiers])
        c.executemany("INSERT INTO files VALUES (?, ?, ?)",
                      [(sha, f.key, json.dumps(f._asdict(), ensure_ascii=False)) for sha, f in view.files.items()])
        c.executemany("INSERT INTO sightings VALUES (?, ?, ?, ?, ?)",
                      [(s.project["name"], s.run, s.lit_id, k, json.dumps(s._asdict(), ensure_ascii=False))
                       for k, p in view.papers.items() for s in p.sightings])

    # -- reading ---------------------------------------------------------------------------------------------------
    def subjects(self) -> dict[str, str]:
        """Each run event's subject -> the digest of its latest event (by time, then ID), from any computer."""
        out: dict[str, str] = {}
        for e in self.events:
            s = subject(e)
            if s:
                out[s] = self._digests[e["id"]]
        return out

    def records_ranked(self, q: str, limit: int | None = None) -> list[tuple[tuple, float]]:
        """((source, source_id), rank) for each record that matches, best (lowest BM25) first."""
        rows = self.conn.execute(
            "SELECT r.source, r.source_id, bm25(record_fts) AS rank FROM record_fts JOIN records r "
            "ON r.rid = record_fts.rowid WHERE record_fts MATCH ? ORDER BY rank, r.source, r.source_id LIMIT ?",
            (q, -1 if limit is None else limit)).fetchall()
        return [((s, sid), rank) for s, sid, rank in rows]

    def pages_ranked(self, q: str, limit: int | None = None, shas=None,
                     page: int | None = None) -> list[tuple[str, int, int, float]]:
        """(sha256, page, pid, rank) for each page that matches, best first; of the files `shas` names, when given; of
        that PDF page only, when `page` is given (the file join and file candidates search page 1: §3.6)."""
        where, args = "", [q]
        if shas is not None:
            shas = sorted(shas)
            where = f" AND p.sha256 IN ({', '.join('?' * len(shas))})"
            args += shas
        if page is not None:
            where += " AND p.page = ?"
            args.append(page)
        rows = self.conn.execute(
            "SELECT p.sha256, p.page, p.pid, bm25(page_fts) AS rank FROM page_fts JOIN pages p "
            f"ON p.pid = page_fts.rowid WHERE page_fts MATCH ?{where} ORDER BY rank, p.sha256, p.page LIMIT ?",
            (*args, -1 if limit is None else limit)).fetchall()
        return [tuple(r) for r in rows]

    def passage(self, pid: int, q: str) -> str:
        """A page's text with each match between \\x02 and \\x03."""
        row = self.conn.execute("SELECT highlight(page_fts, 0, char(2), char(3)) FROM page_fts "
                                "WHERE page_fts MATCH ? AND rowid = ?", (q, pid)).fetchone()
        return row[0] if row else ""

    def held(self) -> int:
        """The papers the collection holds (View.held): excluded papers, files not a paper and files excluded before
        they were identified aside (review fix I-M5)."""
        return len(self.view.held())

    def bad_lines(self) -> dict[str, int]:
        """Each computer whose index file has lines that couldn't be read -> how many."""
        return dict(self.conn.execute("SELECT computer, bad FROM reads WHERE bad > 0 ORDER BY computer").fetchall())


def paper_body(p) -> dict:
    """A paper as the papers table holds it: its sightings as dicts."""
    return {**p._asdict(), "sightings": [s._asdict() for s in p.sightings]}
