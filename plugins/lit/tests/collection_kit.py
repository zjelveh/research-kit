"""For the collection's tests (collection spec §8): the collection's folder in lit's settings, projects with and
without lit.toml, a second computer, invented PDFs and events. Every name, title, DOI and host here is invented."""
import itertools
import json
import os
from datetime import timedelta
from pathlib import Path

import pytest

import lit_collection
import lit_paths
import lit_store
from build_fixture import git, init_repo, write


@pytest.fixture
def coll(tmp_path, monkeypatch):
    """The collection's folder, set in lit's settings. tmp_path is in /tmp: lit's idea of a temporary folder moves
    elsewhere, as test_lit_rejected.py moves it, so the folder, projects and runs here aren't temporary."""
    monkeypatch.setattr(lit_paths, "TEMPORARY", (str(tmp_path / "shm"),))
    monkeypatch.setattr(lit_paths.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.delenv("CLAUDE_CODE_TMPDIR", raising=False)
    folder = tmp_path / "Dropbox" / "lit-collection"
    folder.mkdir(parents=True)
    set_collection(folder)
    host(monkeypatch, "host-a")
    return folder


def set_collection(value) -> None:
    lit_paths.config_dir().mkdir(parents=True, exist_ok=True)
    (lit_paths.config_dir() / "settings.toml").write_text(f'collection = "{value}"\n', encoding="utf-8")


def project(root: Path, name: str = "proj-a", declared: str | None = "in") -> Path:
    """An invented project: a git repository with one commit, which no project of another name has, and lit.toml at its
    root unless `declared` is None."""
    p = root / name
    if declared:
        write(p / "lit.toml", f'collection = "{declared}"\n')
    write(p / "README.md", f"An invented project: {name}.\n")
    return init_repo(p)


def roots(p: Path) -> tuple[str, ...]:
    return tuple(sorted(git(p, "rev-list", "--max-parents=0", "HEAD").split()))


def host(monkeypatch, name: str) -> None:
    monkeypatch.setattr(lit_collection, "hostname", lambda: name)


def computer(monkeypatch, tmp_path, name: str) -> None:
    """Act as another computer from here on: its own state and cache folders, and its host name."""
    monkeypatch.setenv("LIT_STATE_DIR", str(tmp_path / name / "state"))
    monkeypatch.setenv("LIT_CACHE_DIR", str(tmp_path / name / "cache"))
    host(monkeypatch, name)


def own_id(cid: str, host_name: str = "host-a") -> None:
    """Choose this computer's ID (in the state folder), so that a test knows which computer IDs are lower."""
    path = lit_paths.state_dir() / "collection-computer"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": cid, "next": 1, "host": host_name}) + "\n", encoding="utf-8")


def events(folder: Path, kind: str | None = None) -> list[dict]:
    """Every computer's events, file by file, as written."""
    out = []
    for path in sorted((folder / "index").glob("c-*.jsonl")):
        out += [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [e for e in out if kind is None or e["kind"] == kind]


# -- events made by hand, for the pure view (lit_collection_papers) ---------------------------------------------------

_seq = itertools.count(1)
T0 = "2026-12-21T10:00:00.000+00:00"
A = {"name": "proj-a", "roots": ["a" * 40]}
B = {"name": "proj-b", "roots": ["b" * 40]}


def event(kind, *, by="c-0000000a", at=0, **payload) -> dict:
    """An event as a computer writes it, `at` seconds after T0."""
    t = lit_store.moment(T0) + timedelta(seconds=at)
    return {"id": f"{by}:{next(_seq)}", "time": lit_store.iso_ms(t), "host": "host-a", "kind": kind, **payload}


def rec(source="openalex", sid="W9001", **fields) -> dict:
    """An invented index record; an OpenAlex one carries its openalex field, as parse_work writes it."""
    base = {"title": f"Invented widget study {sid} in small towns", "authors": ["Jane Doe"], "year": 2019}
    if source == "openalex":
        base["openalex"] = sid
    return {"source": source, "source_id": sid, "fields": {**base, **fields}}


def seen(project=A, run="notes/lit/searches/run", lit_id="W0001", records=(), absorbed=(), found_by=("s1",),
         **more) -> dict:
    """A paper event: a run holds a paper."""
    return event("paper", project=project, run=run, lit_id=lit_id, records=list(records), found_by=list(found_by),
                 absorbed=list(absorbed), **more)


def filed(sha, project=A, path="notes/lit/pdfs/x.pdf", *, by="c-0000000a", at=0, **more) -> dict:
    """A file event: a file from a project."""
    where = {"project": project, "path": path, "sources": "notes/lit/sources/" in path}
    return event("file", by=by, at=at, **{"sha256": sha, "bytes": 1000, "ext": "pdf", "pages": 3, "from": where,
                                          **more})


def ided(sha, record, who="auto", replaces=(), *, by="c-0000000a", at=0, **more) -> dict:
    """An id event: a file identified as the paper of an index record, by `who` (auto, agent or user)."""
    from lit_collection_papers import identifiers
    e = event("id", by=by, at=at, sha256=sha, paper=True, identifiers=identifiers(record["fields"]), record=record,
              replaces=list(replaces), **more)
    e["by"] = who                   # `by` above is the computer that writes it
    return e


# -- invented PDFs, and lit in this process ----------------------------------------------------------------------------

def page1_pdf(title, author="Jane Doe", year=2019, doi=None, lines=()) -> bytes:
    """An invented paper whose page 1 prints its title, first author and year (and DOI), with filler after."""
    from lit_fake import FILLER, pdf_bytes
    return pdf_bytes([title, author, str(year), *([f"doi:{doi}"] if doi else []), *lines, *FILLER], FILLER, FILLER)


def lit(*args) -> int:
    import lit_cli
    return lit_cli.main([str(a) for a in args])


# -- lit runs in projects ----------------------------------------------------------------------------------------------

def run_in(p: Path, n: int = 3, **kw) -> Path:
    """A lit run in a project, <p>/notes/lit/searches/run, with papers W0001 to W000n (screen_kit's records)."""
    import lit_fake
    import screen_kit
    run = lit_fake.make_run(p / "notes" / "lit" / "searches", **kw)
    if n:
        screen_kit.add(run, range(1, n + 1))
    return run


def snapshot(folder: Path) -> dict:
    """Every file's relative path, bytes and st_mtime_ns, and every folder's name: what a command that leaves a
    folder unchanged leaves the same."""
    out = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        out[rel] = None if path.is_dir() else (path.read_bytes(), path.stat().st_mtime_ns)
    return out


# -- files with their text, made by hand (no poppler) ------------------------------------------------------------------

def put_text(coll, data: bytes, pages: list, **source) -> str:
    """Invented bytes stored as a file of the collection in `coll` (its folder), `pages` written as this computer's
    text (lit_quotes.paged's format), and its `file` and `text` events, the file's `from` being `source` (by default
    proj-a's notes/lit/pdfs/<sha>.pdf). Its SHA-256."""
    import hashlib

    import lit_collection_text
    c = lit_collection.Collection(Path(coll))
    sha = hashlib.sha256(data).hexdigest()
    path = c.files / f"{sha}.pdf"
    if not path.exists():
        path.write_bytes(data)
    t = lit_collection_text.measured("pdf", "\f".join(pages), sha)
    text_sha = c.write_text(sha, t.paged)
    c.append("text", sha256=sha, text_sha256=text_sha, pages=t.pages, chars=t.chars, first=t.first, thin=t.thin,
             scan=t.scan, cut=t.cut, timeout=t.timeout, unreadable=t.unreadable)
    where = source or {"project": A, "path": f"notes/lit/pdfs/{sha[:12]}.pdf", "sources": False}
    c.append("file", sha256=sha, bytes=len(data), ext="pdf", pages=t.pages, **{"from": where})
    return sha


def db_lock_free() -> bool:
    """Whether this computer's collection database lock (beside the database) is free now: taken and let go at once
    when it is."""
    import fcntl

    import lit_collection_db
    path = lit_collection_db.folder() / "collection.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(fh, fcntl.LOCK_UN)
    return True


def absolute_strings(obj, *roots) -> list[str]:
    """Every string inside obj (dicts, lists) that is an absolute path or holds one of `roots`."""
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in absolute_strings(v, *roots)]
    if isinstance(obj, list):
        return [s for v in obj for s in absolute_strings(v, *roots)]
    if isinstance(obj, str) and (obj.startswith("/") or any(str(r) in obj for r in roots)):
        return [obj]
    return []


# -- the time ----------------------------------------------------------------------------------------------------------

class Clock:
    """The time that lit reads, which a test moves on: for its lines and events, and for a file that it stores in the
    collection."""

    def __init__(self, monkeypatch):
        self.ahead, now, mode = timedelta(0), lit_store._now, lit_collection.read_only

        def stored(path):
            mode(path)
            if path.suffix == ".part":
                set_time(path, lit_store._now())
        monkeypatch.setattr(lit_store, "_now", lambda: now() + self.ahead)
        monkeypatch.setattr(lit_collection, "read_only", stored)

    def on(self, **by) -> None:
        self.ahead += timedelta(**by)


def set_time(path: Path, when) -> None:
    os.utime(path, (when.timestamp(), when.timestamp()))


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)
