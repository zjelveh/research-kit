"""lit's collection: its folder, this computer, and its events (collection spec §2.1, §2.2). Standard library only;
Python 3.11+.

The folder is a setting (`collection` in lit's settings.toml), usually in Dropbox, shared by the user's computers:

    files/<sha256>.<ext>              each file once, named by the SHA-256 of its bytes
    text/<sha256>.<computer>.txt      a file's text, as one computer extracted it
    index/<computer>.jsonl            one computer's events, append-only
    review/<computer>.csv             one computer's list for the user

lit never makes the folder itself: an unmounted or unsynced path would be made again locally. A folder that isn't
there can't be reached (CollectionError); lit makes the four folders inside one that is.

The rules the code keeps:
- **This computer** has an ID (`c-` and 8 hex digits, random, made once) and a counter for its events, both in lit's
  state folder (state_dir()/collection-computer). Losing the state folder makes a new ID, and nothing breaks.
- **Each computer writes only its own index file.** Every append holds a lock in lit's state folder
  (state_dir()/collection.lock), and each event is one line written with a single os.write, so two lit processes on
  one computer never interleave or cut each other's lines.
- **A computer cuts only its own unfinished last line,** under the lock.
- **Sequence numbers come from the counter** in the state folder, or one after this computer's last line when that
  is higher (a restored state folder; review fix S13), so neither a Dropbox restore nor a lost counter reuses a number
  another event names. The counter is synced to the disk before the line is written.
- **A copied state folder is refused:** a computer won't write when the last event in its own index file has another
  host name, and says how to make a new ID.
- **A reader takes complete lines only,** up to the last newline. A line that doesn't parse, or isn't an event lit
  writes (its kind's fields missing, or not of their types: shape_fault()), is counted and skipped; it never stops the
  reader. A writer refuses such an event (review fix S6).
- **A file is named by the SHA-256 of its bytes.** It is copied to `files/<sha256>.<ext>.<computer>.<pid>.part`,
  checked against its SHA-256, then linked into place, which never replaces a file. Nothing in files/ is ever
  overwritten or deleted by lit, but this computer's own `.part` files over a day old. A file whose size and SHA-256
  don't match its name (a partial sync) is "not synced here yet": a computer storing those bytes leaves that copy
  alone (it is arriving) and writes its events all the same (review fix S17). The original is never moved or
  deleted. A `file` event says whether the file was whole here when it was written (`whole`; lit 0.8.0): lit_where
  tells a file that is gone from one that is arriving by it. It says too when the file is a project's own, such as a
  draft (`own`; lit 0.8.0), which no other project is given.
- **A link in files/ isn't a file of the collection** (stored), and lit never changes the mode of what it leads to. An
  empty file under a name counts as not there (empty): take_name leaves one when it is stopped on a disk without hard
  links.
- **Files in files/ are read-only,** so that a PDF viewer can't save its notes over the one copy: store() sets the
  mode, and clean_parts() sets it on files that are there already or that another program synced.
- **Texts are per computer** (`text/<sha256>.<computer>.txt`), so two computers' poppler versions never overwrite each
  other's.
- **Names lit didn't write** (Dropbox's conflicted copies, stray files) are listed by strays() and never read. Hidden
  names (a leading dot) are neither read nor listed."""
from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_paths  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_store  # noqa: E402
from lit_paths import LitError  # noqa: E402

COMPUTER_RE = re.compile(r"c-[0-9a-f]{8}")
SHA_RE = re.compile(r"[0-9a-f]{64}")
INDEX_RE = re.compile(r"(c-[0-9a-f]{8})\.jsonl")
REVIEW_RE = re.compile(r"(c-[0-9a-f]{8})\.csv")
EXTENSIONS = ("pdf", "docx", "doc")
FILE_RE = re.compile(rf"([0-9a-f]{{64}})\.({'|'.join(EXTENSIONS)})")
FILE_PART_RE = re.compile(r"[0-9a-f]{64}\.(?:pdf|docx|doc)\.(c-[0-9a-f]{8})\.\d+\.part")
TEXT_RE = re.compile(r"([0-9a-f]{64})\.(c-[0-9a-f]{8})\.txt")
TEXT_PART_RE = re.compile(r"[0-9a-f]{64}\.(c-[0-9a-f]{8})\.txt\.\d+\.part")
DAY = 86400
KINDS = ("file", "text", "id", "part", "claim", "not-this-paper", "paper", "decision", "link", "distinct", "excluded",
         "project-out", "project-in")
NEEDS = {"file": ("sha256", "from"), "text": ("sha256",), "id": ("sha256", "by"), "part": ("sha256", "of", "by"),
         "claim": ("sha256s",), "not-this-paper": ("sha256", "withdraws"), "paper": ("project", "run", "lit_id"),
         "decision": ("project", "run", "lit_id", "stage", "state"), "link": ("a", "b"), "distinct": ("a", "b"),
         "excluded": ("what",), "project-out": ("project",), "project-in": ("project",)}
FOLDERS = ("files", "text", "index", "review")
READ_ONLY = 0o444
ASIDE = ("id", "time", "host")             # what digest() leaves out: where and when, not what
TAIL_CHUNK = 65536


# -- what each kind's fields are (review fix S6): a reader skips a line that breaks them, a writer refuses it --------

def _str(v) -> bool:
    return isinstance(v, str)


def _filled(v) -> bool:
    return isinstance(v, str) and bool(v)


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _bool(v) -> bool:
    return isinstance(v, bool)


def _dict(v) -> bool:
    return isinstance(v, dict)


def _sha(v) -> bool:
    return isinstance(v, str) and SHA_RE.fullmatch(v) is not None


def _strs(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _shas(v) -> bool:
    return isinstance(v, list) and all(_sha(x) for x in v)


def _maybe(check):
    return lambda v: v is None or check(v)


def _project(v) -> bool:
    return isinstance(v, dict) and _filled(v.get("name")) and _strs(v.get("roots", []))


def _fields(v) -> bool:
    return isinstance(v, dict) and _maybe(_strs)(v.get("version_dois"))


def _record(v, named: bool = False) -> bool:
    """An index record as events carry it: source, record ID (both filled when `named`) and fields."""
    if not (isinstance(v, dict) and _str(v.get("source")) and _fields(v.get("fields"))):
        return False
    sid = v.get("source_id")
    if not (_str(sid) or _int(sid)):
        return False
    return not named or (bool(v["source"]) and str(sid) != "")


def _records(v) -> bool:
    return isinstance(v, list) and all(_record(r) for r in v)


def _where(v) -> bool:
    """A file's source or a run line's place: its project (when named), path, run, lit ID and line as strings."""
    return isinstance(v, dict) and ("project" not in v or _project(v["project"])) and all(
        k not in v or _str(v[k]) for k in ("path", "run", "lit_id", "line")) and ("sources" not in v or
                                                                              _bool(v["sources"]))


def _of(v) -> bool:
    return isinstance(v, dict) and (_sha(v.get("sha256")) or (_strs(v.get("identifiers")) and bool(v["identifiers"])))


def _state(v) -> bool:
    return isinstance(v, dict) and _str(v.get("kind"))


SHAPES = {
    "file": {"sha256": _sha, "from": _where, "bytes": _maybe(_int), "ext": _str, "pages": _maybe(_int),
             "whole": _bool, "own": _bool},
    "text": {"sha256": _sha, "text_sha256": _maybe(_sha), "pages": _maybe(_int), "chars": _maybe(_int),
             "first": _maybe(_int), "thin": _maybe(_int), "scan": _bool, "cut": _bool, "timeout": _bool,
             "unreadable": _bool},
    "id": {"sha256": _sha, "by": _str, "paper": _bool, "identifiers": _strs, "record": _maybe(_dict),
           "replaces": _strs, "rule": _str, "evidence": _dict, "answer": _str, "from": _where},
    "part": {"sha256": _sha, "of": _of, "by": _str, "relation": _str, "replaces": _strs, "evidence": _dict,
             "answer": _str, "from": _where, "rule": _str, "record": _maybe(lambda v: _record(v, named=True))},
    "claim": {"sha256s": _shas, "from": _maybe(_str)},
    "not-this-paper": {"sha256": _sha, "withdraws": _strs, "from": _where},
    "paper": {"project": _project, "run": _str, "lit_id": _str, "records": _records, "found_by": _strs,
              "absorbed": _strs, "title": _maybe(_str)},
    "decision": {"project": _project, "run": _str, "lit_id": _str, "stage": _str, "state": _state},
    "link": {"a": _str, "b": _str},
    "distinct": {"a": _str, "b": _str},
    "excluded": {"what": _str, "why": _maybe(_str)},
    "project-out": {"project": _project, "commit": _maybe(_str)},
    "project-in": {"project": _project},
}


def shape_fault(kind: str, payload: dict) -> str:
    """The first field of an event that isn't of its kind's type, "" when none: what a reader skips and a writer
    refuses. An `id` that names a paper carries the index record it matched, with its source and record ID."""
    for name, check in SHAPES[kind].items():
        if name in payload and not check(payload[name]):
            return name
    if kind == "id" and payload.get("paper", True) is not False and not _record(payload.get("record"), named=True):
        return "record"
    return ""


class CollectionError(LitError):
    """The collection can't be used here now: its folder can't be reached, or this computer's state was copied. A
    run says so once and goes on (collection spec §3.1); a `lit collection` command exits 2."""


def hostname() -> str:
    return socket.gethostname()


_told: set = set()                    # what was said once per process


def read_only(path: Path) -> None:
    """A file of files/ that no program can save over. A disk or a file of another user that takes no mode is said once:
    the file is stored all the same."""
    try:
        os.chmod(path, READ_ONLY)
    except PermissionError as e:
        if "mode" not in _told:
            _told.add("mode")
            print(f"lit: collection: files in {path.parent} can't be made read-only ({e.strerror}): don't save a PDF "
                  "there from a viewer", file=sys.stderr)


def stored(path: Path) -> bool:
    """Whether a name in files/ is a file, and not a link to one."""
    return path.is_file() and not path.is_symlink()


def empty(path: Path) -> bool:
    """Whether a name has an empty file, which counts as no file (take_name). A link never does."""
    return stored(path) and path.stat().st_size == 0


def take_name(part: Path, final: Path) -> None:
    """A finished copy under its own name, never over a file: FileExistsError when the name is taken. It is linked
    there, and `part` is the caller's to remove. Where the disk has no hard links the name is taken with an empty file,
    which fails when it is there, then filled. An empty file that a stop left in between is replaced."""
    try:
        os.link(part, final)
        return
    except FileExistsError:
        pass
    except OSError:
        with contextlib.suppress(FileExistsError):
            os.close(os.open(final, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    if not empty(final):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(final))
    try:
        os.replace(part, final)
    except BaseException:
        if empty(final):                        # not a file that another process put there just now
            final.unlink(missing_ok=True)
        raise


def open_collection() -> "Collection":
    folder = lit_paths.collection_dir()
    if folder is None:
        raise LitError(f'no collection is set: add the line collection = "<folder>" to '
                       f"{lit_paths.config_dir() / 'settings.toml'}, with the folder's absolute path (lit's README, "
                       "/lit:collection)")
    return Collection(folder)


def digest(payload: dict) -> str:
    """The SHA-256 of an event's content: its JSON without its ID, time and host, keys sorted. Two events that say
    the same thing have one digest, whichever computer wrote them and when."""
    body = {k: v for k, v in payload.items() if k not in ASIDE}
    text = lit_paths.utf8_safe(json.dumps(body, sort_keys=True, ensure_ascii=False))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _bad_event(event, computer: str) -> bool:
    """Whether a parsed line isn't an event lit writes in this computer's file."""
    if not isinstance(event, dict):
        return True
    cid, _, n = str(event.get("id", "")).rpartition(":")
    if cid != computer or not n.isdigit():
        return True
    if not isinstance(event.get("time"), str) or not isinstance(event.get("host"), str):
        return True
    try:
        lit_store.moment(event["time"])
    except ValueError:
        return True
    kind = event.get("kind")
    return kind not in KINDS or any(k not in event for k in NEEDS[kind]) or bool(shape_fault(kind, event))


def read_lines(path: Path, start: int) -> tuple[list[dict], int, int]:
    """A computer's index file from `start` (a byte offset) to its last newline: its events, the count of bad lines
    skipped, and the offset after the last complete line. An unfinished last line is left for a later read."""
    computer = Path(path).name.removesuffix(".jsonl")
    with Path(path).open("rb") as fh:
        fh.seek(start)
        data = fh.read()
    cut = data.rfind(b"\n") + 1
    events, bad = [], 0
    for raw in data[:cut].split(b"\n")[:-1]:
        try:
            event = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            bad += 1
            continue
        if _bad_event(event, computer):
            bad += 1
            continue
        events.append(event)
    return events, bad, start + cut


def _after_last_newline(fh, before: int) -> int:
    """The offset just after the last newline before `before`; 0 when there is none."""
    end = before
    while end > 0:
        begin = max(0, end - TAIL_CHUNK)
        fh.seek(begin)
        found = fh.read(end - begin).rfind(b"\n")
        if found >= 0:
            return begin + found + 1
        end = begin
    return 0


class Collection:
    """The collection's folder, as this computer uses it."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        if not self.folder.is_dir():
            raise CollectionError(f"the collection's folder {self.folder} can't be reached: it isn't there (not synced "
                                  "or mounted, or not made yet)")
        for name in FOLDERS:
            (self.folder / name).mkdir(exist_ok=True)
        self.files, self.text, self.index, self.review = (self.folder / n for n in FOLDERS)

    @contextlib.contextmanager
    def locked(self):
        """state_dir()/collection.lock: every append on this computer, and the counter with it."""
        path = lit_paths.state_dir() / "collection.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            yield

    def _state(self) -> Path:
        return lit_paths.state_dir() / "collection-computer"

    def _me(self) -> dict:
        """This computer's {id, next, host}, made once (under the lock)."""
        path = self._state()
        if path.is_file():
            try:
                me = json.loads(path.read_text(encoding="utf-8"))
                if not (COMPUTER_RE.fullmatch(me["id"]) and isinstance(me["next"], int) and me["next"] >= 1):
                    raise ValueError(me)
            except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError):
                raise LitError(f"{path} isn't lit's record of this computer's collection ID; delete it, and lit makes "
                               "a new ID") from None
            return me
        me = {"id": f"c-{secrets.token_hex(4)}", "next": 1, "host": hostname()}
        self._save_me(me)
        return me

    def _save_me(self, me: dict) -> None:
        """This computer's record written whole through a temporary name, synced to the disk, then renamed (review
        fix S13: a crash must not bring back an older counter)."""
        path = self._state()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        data = (json.dumps(me) + "\n").encode("utf-8")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    def computer(self) -> str:
        """This computer's ID, made once."""
        with self.locked():
            return self._me()["id"]

    def append(self, kind: str, **payload) -> str:
        """One event, as one line of this computer's index file; its ID."""
        if kind not in KINDS:
            raise LitError(f"collection: {kind} is not a kind of event ({', '.join(KINDS)})")
        missing = [k for k in NEEDS[kind] if k not in payload]
        if missing:
            raise LitError(f"collection: an event of kind {kind} needs {', '.join(missing)}")
        wrong = shape_fault(kind, payload)
        if wrong:
            raise LitError(f"collection: an event of kind {kind} has its {wrong} of the wrong type")
        with self.locked():
            me = self._me()
            path = self.index / f"{me['id']}.jsonl"
            n = max(me["next"], self._own_tail(path, me["id"]) + 1)
            self._save_me({**me, "next": n + 1})
            event = {"id": f"{me['id']}:{n}", "time": lit_store.iso_ms(lit_store._now()), "host": hostname(),
                     "kind": kind, **payload}
            line = lit_paths.utf8_safe(json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                if os.write(fd, line) != len(line):
                    raise CollectionError(f"{path.name}: an event was written in part; the disk may be full")
            finally:
                os.close(fd)
        return event["id"]

    def _own_tail(self, path: Path, me: str) -> int:
        """Under the lock: this computer's unfinished last line cut, and a copied state folder refused. The sequence
        number of the last line, when it is this computer's event; else 0."""
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return 0
        with path.open("r+b") as fh:
            end = _after_last_newline(fh, size)
            if end < size:
                fh.truncate(end)
                print("lit: collection: an unfinished last line of this computer's index was cut", file=sys.stderr)
            if end == 0:
                return 0
            start = _after_last_newline(fh, end - 1)
            fh.seek(start)
            raw = fh.read(end - start)
        try:
            last = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return 0
        host = last.get("host") if isinstance(last, dict) else None
        if isinstance(host, str) and host != hostname():
            raise CollectionError(f"this computer's collection ID {me} was last used on {host}: lit's state folder "
                                  f"was copied from there, or this computer was renamed. Delete "
                                  f"{self._state()} on this computer, and lit makes a new ID")
        cid, _, n = str(last.get("id", "") if isinstance(last, dict) else "").rpartition(":")
        return int(n) if cid == me and n.isdigit() else 0

    # -- files and texts ------------------------------------------------------------------------------------------

    def file_ok(self, path: Path) -> bool:
        """Whether a file in files/ is whole: its SHA-256 is its name (lit_retrieval.sha256)."""
        m = FILE_RE.fullmatch(path.name)
        return bool(m) and stored(path) and lit_retrieval.sha256(path) == m.group(1)

    def file_path(self, sha: str) -> Path | None:
        """The file with this SHA-256, whatever its extension, when it is whole here."""
        return next((p for p in sorted(self.files.glob(f"{sha}.*")) if FILE_RE.fullmatch(p.name) and self.file_ok(p)),
                    None)

    def store(self, src: Path, sha: str, ext: str) -> Path | None:
        """A file into files/<sha>.<ext>: copied to a .part of this computer and process, checked, made read-only, then
        linked into place, which never replaces a file. Its path once it is whole there; None when a copy under its
        name doesn't match it yet (arriving from another computer: left alone, never overwritten; review fix S17). The
        original is never moved or deleted."""
        found = self.file_path(sha)
        if found:
            return found
        final = self.files / f"{sha}.{ext}"
        if final.exists() and not empty(final):     # stored just now by another process, or still arriving: left
            return final if self.file_ok(final) else None
        part = self.files / f"{final.name}.{self.computer()}.{os.getpid()}.part"
        try:
            part.unlink(missing_ok=True)    # left by a killed process that had this number: it can't be written over
            shutil.copyfile(src, part)
            if lit_retrieval.sha256(part) != sha:
                raise CollectionError(f"{src} changed while it was copied; add it again")
            read_only(part)
            with contextlib.suppress(FileExistsError):      # another process stored the same bytes first
                take_name(part, final)
        finally:
            part.unlink(missing_ok=True)
        return final if self.file_ok(final) else None

    def text_path(self, sha: str, computer: str) -> Path:
        return self.text / f"{sha}.{computer}.txt"

    def write_text(self, sha: str, text: str) -> str:
        """This computer's text of a file, written whole through a .part, then renamed; the SHA-256 of its bytes."""
        final = self.text_path(sha, self.computer())
        data = lit_paths.utf8_safe(text).encode("utf-8")
        part = final.with_name(f"{final.name}.{os.getpid()}.part")
        try:
            part.write_bytes(data)
            os.replace(part, final)
        finally:
            part.unlink(missing_ok=True)
        return hashlib.sha256(data).hexdigest()

    def clean_parts(self) -> None:
        """This computer's .part files over a day old, left by a process that stopped: removed. No one else's. The
        files of files/ that can still be written over are made read-only. Every command that writes to the collection
        runs this first."""
        me = self.computer()
        now = lit_store._now().timestamp()
        for folder, pattern in ((self.files, FILE_PART_RE), (self.text, TEXT_PART_RE)):
            for path in folder.iterdir():
                m = pattern.fullmatch(path.name)
                if not m or m.group(1) != me:
                    continue
                with contextlib.suppress(FileNotFoundError):
                    if now - path.stat().st_mtime > DAY:
                        path.unlink()
        for path in self.files.iterdir():
            if FILE_RE.fullmatch(path.name) and stored(path):
                with contextlib.suppress(FileNotFoundError):
                    if path.stat().st_mode & 0o222:
                        read_only(path)

    def strays(self) -> list[str]:
        """Names in the folder that lit didn't write (conflicted copies, stray files, links in files/), relative to it,
        sorted. They are never read. Hidden names are left out."""
        allowed = {"files": (FILE_RE, FILE_PART_RE), "text": (TEXT_RE, TEXT_PART_RE), "index": (INDEX_RE,),
                   "review": (REVIEW_RE,)}
        out = []
        for top in self.folder.iterdir():
            if top.name.startswith("."):
                continue
            if top.name not in allowed or not top.is_dir():
                out.append(top.name)
                continue
            out += [f"{top.name}/{p.name}" for p in top.iterdir()
                    if not p.name.startswith(".") and (not any(r.fullmatch(p.name) for r in allowed[top.name])
                                                       or top.name == "files" and p.is_symlink())]
        return sorted(out)
