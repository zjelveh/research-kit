"""A project's library of sources (source library spec §3): where its files, its index and this computer's record are,
and the few ways in which a file gets in or changes its name.

The files are in notes/lit/pdfs/ (cited, by key) and notes/lit/sources/ (the rest), out of git, and always in the main
checkout, so that they outlive a linked worktree. The index, notes/lit/sources.csv, is committed: one row per file, in
the checkout at hand. The record, <git common dir>/research-kit/sources.jsonl, has each row as this computer wrote it,
so a file that was lost is told from one that only a coauthor has.

Every write is made under one lock, in this order: the file (a checked copy, renamed into place and never over another
file), the index, the record. A stop in between leaves a file whose row `index` finds again. Nothing is deleted, and a
file that git tracks is never moved. Nothing that is worked out is written: what a row's file is on this computer
(stored, changed, moved, replaced, lost, settled, or on another computer) is read each time from the rows, the record
and the files.

A project that uses lit's collection (collection wiring spec §4) has files that are only there, under the names of
their rows: files() gives them with the others, each with its path in the collection, which source_collection asks lit
for. The kit renames, replaces and deletes no file of the collection: every such call goes through own_path().

A new file that goes there gets a line in the record that says so first (`storing`), then lit stores it, then come its
row and its line (keep). A stop in between leaves a name that files() has once the bytes are there, so that `check`
names it and `index` writes its row. A file that has to stay out of the collection is marked in the record (`stays`)
before its copy is made in the project's folder, as a private one is, so that no later command puts it there."""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import fcntl
import functools
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source_collection  # noqa: E402
from kitlib import CONFIG_REL, KitError, atomic_write, find_project, git  # noqa: E402
from source_files import sha256  # noqa: E402

LIT = Path("notes") / "lit"
PDFS, SOURCES, INBOX = "pdfs", "sources", "inbox"
INDEX, ATTRIBUTES = "sources.csv", "sources.csv merge=union"
COLUMNS = ("file", "key", "title", "url", "origin", "saved", "bytes", "sha256", "note")
TEMPORARY = ".adding-"                   # a copy that isn't checked yet
NONE = "none"                            # a reason row's origin
LOCK_WAIT_S = 60
NAME_MAX = 120                           # characters of a name that a title or a URL gave


class Refused(KitError):
    """Something for the caller to fix (exit 1), not an error of the project or the computer (exit 2)."""


def today() -> str:
    return dt.date.today().isoformat()


def slug(text: str) -> str:
    """A key or a name as a file's: every other character becomes `-`, and it never starts with a dot (a hidden
    file)."""
    out = re.sub(r"[^A-Za-z0-9._-]", "-", text)
    return re.sub(r"^\.", "-", out)


# -- which checkout (spec §3) ----------------------------------------------------------------------------------------

GIT_PLACE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE",
             "GIT_PREFIX")


def git_env() -> dict[str, str]:
    """The environment for the library's git calls: without the variables that point git at another repository or
    worktree (a git hook sets GIT_DIR), since the folder at hand alone says which checkout it is."""
    return {k: v for k, v in os.environ.items() if k not in GIT_PLACE}


def main_folder(project: Path, common: Path) -> Path:
    """The main checkout of a repository: the one its core.worktree names (a submodule's), else the first of its
    worktrees that git lists (that of a separate git folder too). A bare repository has none: the command stops."""
    named = git(common, "config", "--file", str(common / "config"), "--get", "core.worktree", check=False,
                env=git_env()).strip()
    if named:
        return (common / named).resolve()
    listed = git(project, "worktree", "list", "--porcelain", env=git_env())
    first = listed.split("\n\n", 1)[0].splitlines()
    if "bare" in first or not first or not first[0].startswith("worktree "):
        raise KitError(f"{project} is a worktree of a bare repository ({common}), which has no main checkout to keep "
                       "sources in so that they outlive the worktree; sources.py can't be used there: work in an "
                       "ordinary clone of the repository")
    main = Path(first[0].removeprefix("worktree ")).resolve()
    if main == common.resolve():                   # git names the git folder itself: it is kept apart from the checkout
        raise KitError(f"{project} is a linked worktree of a repository whose git folder ({common}) is kept apart from "
                       "its main checkout, and git doesn't say where that checkout is; sources are kept in the main "
                       "checkout, so that they outlive the worktree: run this there")
    return main


def places(project: Path) -> tuple[Path, Path | None, str]:
    """(the project folder that holds the files, the common git folder or None, the project's path in its repository).
    Only a linked worktree keeps its files elsewhere: in the main checkout, which must be a kit project too. A git error
    stops the command, and is never read as "no git": in a worktree the files would then be lost with it."""
    if not any((p / ".git").exists() for p in (project, *project.parents)):
        return project, None, ""
    try:
        env = git_env()
        own = Path(git(project, "rev-parse", "--absolute-git-dir", env=env).strip()).resolve()
        common = Path(git(project, "rev-parse", "--git-common-dir", env=env).strip())
        common = (common if common.is_absolute() else project / common).resolve()
        prefix = git(project, "rev-parse", "--show-prefix", env=env).strip().rstrip("/")
        if own == common:
            return project, common, prefix
        home = main_folder(project, common) / prefix
    except FileNotFoundError:
        raise KitError(f"git isn't installed, so the main checkout of {project} can't be told") from None
    if not (home / CONFIG_REL).is_file():
        raise KitError(f"{project} is a linked worktree, and its main checkout has no {CONFIG_REL} in {home}; sources "
                       "are kept there, so that they outlive the worktree: check the project's branch out there first")
    return home, common, prefix


def linked_below(start: Path, project: Path) -> Path | None:
    """A linked worktree between `start` and the project found above it: its branch has no .claude/research.yml, and its
    rows must never go to the main checkout's index."""
    for folder in (start, *start.parents):
        if folder == project or not folder.is_relative_to(project):
            return None
        link = folder / ".git"
        with contextlib.suppress(OSError):
            if link.is_file() and "/worktrees/" in link.read_text(encoding="utf-8", errors="replace"):
                return folder
    return None


# -- the index and the record ----------------------------------------------------------------------------------------

def line(row: dict) -> str:
    """A row as it stands in the index."""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow([row[c] for c in COLUMNS])
    return buf.getvalue()


def order(rows: list[dict]) -> list[dict]:
    """The rows in the index's order: by file, then reason or not, then every column, so that the same rows are the same
    text on every computer."""
    return sorted(rows, key=lambda r: (r["file"].lower(), r["file"], is_reason(r), r["sha256"],
                                       *(r[c] for c in COLUMNS)))


def dump(rows: list[dict]) -> str:
    return "\n".join([",".join(COLUMNS), *map(line, order(rows))]) + "\n"


def new_row(**fields) -> dict:
    """A row with every column, each value on one line; the file's name as it is."""
    return {c: str(fields.get(c) or "") if c == "file" else " ".join(str(fields.get(c) or "").split()) for c in COLUMNS}


def odd(name: str) -> bool:
    """Whether a file's name can't stand in the index: a line break in it, or bytes that are no text."""
    return re.search("[\x00-\x1f\x7f\ud800-\udfff]", name) is not None


def read_text(path: Path) -> str:
    """The index's text; one that isn't UTF-8 (a spreadsheet program saved it in its own encoding) is an error."""
    try:
        return path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    except UnicodeDecodeError as e:
        raise KitError(f"{path}: not UTF-8 (byte {e.start}): a spreadsheet program saved it in another encoding? Save "
                       "it again as CSV in UTF-8, and run this again") from None


def parse_index(text: str, path: Path) -> list[dict]:
    try:
        return _parse(text, path)
    except csv.Error as e:
        raise KitError(f"{path}: {e}; put the file right") from None


def _parse(text: str, path: Path) -> list[dict]:
    rows = []
    for n, cells in enumerate(csv.reader(io.StringIO(text, newline="")), 1):
        if not cells or tuple(cells) == COLUMNS:                        # two branches' files can have two headers
            continue
        if cells[0].startswith(("<<<<<<<", "=======", ">>>>>>>", "|||||||")):
            raise KitError(f"{path}:{n}: a merge conflict; keep the rows of both sides, delete the marker lines, and "
                           "run this again")
        if len(cells) != len(COLUMNS):
            raise KitError(f"{path}:{n}: {len(cells)} columns; a row has {len(COLUMNS)}: {', '.join(COLUMNS)}")
        top, *rest = cells[0].split("/")
        if cells[0] and (top not in (PDFS, SOURCES) or not rest or ".." in rest or "" in rest):
            raise KitError(f"{path}:{n}: {cells[0]!r} isn't a file of {PDFS}/ or {SOURCES}/; put the row right")
        rows.append(dict(zip(COLUMNS, cells)))
    return rows


def is_reason(row: dict) -> bool:
    """Whether a row is a reason (`none`): why a reference has no copy (no file), or why a file is gone for good (the
    lost file's name and bytes, origin `none`)."""
    return not row["file"] or row["origin"] == NONE


def tidy(rows: list[dict]) -> list[dict]:
    """The rows after a merge of two branches, in the index's order, less exact copies: nothing else goes, and nothing
    is joined or chosen. Rows of one (file, sha256) are read as one (merged)."""
    return order(list({line(r): r for r in rows}.values()))


def merged(rows: list[dict]) -> dict:
    """Rows of one (file, sha256), read as one, the same on every computer: each column the first that isn't empty, in
    the index's order."""
    rows = order(rows)
    return {c: next((r[c] for r in rows if r[c]), "") for c in COLUMNS}


def is_main(name: str, key: str) -> bool:
    """Whether a key's file is the reference itself, and not a part of it (--appendix) or a copy set aside (--old-1)."""
    stem = Path(name).stem.lower()
    return not stem.startswith(f"{slug(key).lower()}--")


class Record:
    """What this computer wrote, read from the record's lines (spec §3). `own`: every (file, sha256) it stored, less
    those that a later line settled (`none`) or replaced explicitly (an `add` that renamed the file, `was`, or recorded
    other bytes in its place, `replaces`), each with the last line that stored it. `names`: every (file, sha256) it
    ever stored, with that line; `by_sha`: the last line of some bytes. `dropped`: the (file, sha256) whose loss it
    settled, with why; `replaced`: those an explicit command replaced. `shas`, `keys`: what it holds as private;
    `reasons`: its private `none` reasons, by key. `written`: every row as it wrote it. `stays`: the bytes that have to
    stay out of lit's collection, such as those from a project that isn't in it. A line with `collected` is of a file
    that is only in the collection. `storing`: the (file, sha256) that an `add` was about to store there, with its line
    (`was`: the link in the folders that it was given as), until the next line that names a file and has those bytes or
    that name, or whose `storing` is empty."""

    def __init__(self, lines: list[dict]):
        self.own: dict[tuple[str, str], dict] = {}
        self.names: dict[tuple[str, str], dict] = {}
        self.by_sha: dict[str, dict] = {}
        self.dropped: dict[tuple[str, str], str] = {}
        self.replaced: set[tuple[str, str]] = set()
        self.shas: set[str] = set()
        self.keys: set[str] = set()
        self.reasons: dict[str, str] = {}
        self.written: set[str] = set()
        self.stays: set[str] = set()
        self.storing: dict[tuple[str, str], dict] = {}
        for x in lines:
            name, sha = str(x.get("file") or ""), str(x.get("sha256") or "")
            row = {c: str(x.get(c) or "") for c in COLUMNS}
            if name or "storing" in x:
                self.storing = {it: r for it, r in self.storing.items() if it[1] != sha and it[0] != name}
            if x.get("storing"):
                row["file"] = str(x["storing"])
                self.storing[row["file"], sha] = {**x, **row}
            if not x.get("dropped"):                                    # a settled loss's line is no row
                self.written.add(line(row))
            if x.get("stays"):
                self.stays.add(sha)
            if x.get("private"):
                self.shas |= {sha} - {""}
                self.keys |= {row["key"]} - {""}
            if not name or x.get("origin") == NONE:          # a reason's line, or a private marker: no file stored
                if x.get("private") and row["key"] and not name:
                    self.reasons[row["key"]] = row["note"]
                continue
            if x.get("dropped"):
                self.own.pop((name, sha), None)
                self.dropped[name, sha] = str(x["dropped"])
                continue
            gone = [(str(x["was"]), sha)] if x.get("was") else []
            gone += [(str(p[0]), str(p[1])) for p in x.get("replaces") or () if isinstance(p, list) and len(p) == 2]
            for it in gone:
                if it != (name, sha):
                    self.own.pop(it, None)
                    self.replaced.add(it)
            self.own[name, sha] = self.names[name, sha] = self.by_sha[sha] = x
            self.dropped.pop((name, sha), None)
            self.replaced.discard((name, sha))

    def private(self, row: dict) -> bool:
        """Whether this computer holds a row's bytes or its key as private: then it never reaches the index. The key is
        the row's, or the one its pdfs/ name gives: <key>, <key>--<part>, and <key> without a trailing -<digits>."""
        if row.get("sha256", "") in self.shas:
            return True
        keys = {slug(k).lower() for k in self.keys}
        stem = Path(row.get("file", "")).stem.lower() if row.get("file", "").startswith(f"{PDFS}/") else ""
        base = stem.split("--")[0]
        given = (slug(row.get("key") or "").lower(), stem, base, re.sub(r"-\d+$", "", base))
        return any(k and k in keys for k in given)


# -- the library -----------------------------------------------------------------------------------------------------

class Library:
    """A project's library. `project` is the checkout at hand, `home` the one that holds the files: the same, but in a
    linked worktree. Writes go inside `with lib.writing():`, which takes the lock and reads the index and the record."""

    def __init__(self, start: Path):
        start = Path(start).resolve()
        self.project = find_project(start)
        if below := linked_below(start, self.project):
            raise KitError(f"{below} is a linked worktree whose branch has no {CONFIG_REL}, so its sources can't be "
                           f"told from {self.project}'s: check out a branch of the project there, or run this in "
                           f"{self.project}")
        self.home, self.common, self.prefix = places(self.project)
        self.lit, self.own = self.home / LIT, self.project / LIT       # own: what a worktree holds, the index aside
        self.index = self.own / INDEX
        self.bare_record = self.lit / SOURCES / ".record.jsonl"         # a project without git, or before it had one
        self.record_file = self.common / "research-kit" / "sources.jsonl" if self.common else self.bare_record
        self.rows: list[dict] | None = None                              # None until the index is read
        self.lines: list[dict] = []
        self.record = Record([])
        self.odd: dict[Path, list[str]] = {}                             # names the index can't hold, by folder
        self._tracked: set[str] | None = None
        self._shas: dict[tuple, str] = {}

    @property
    def linked(self) -> bool:
        return self.home != self.project

    @property
    def odd_names(self) -> list[str]:
        return self.odd.get(self.lit, [])

    def guard(self) -> None:
        """A linked worktree's own library folders must be its own: one that is a link (to the main checkout's, or to a
        synced folder) would have its files taken for the worktree's, and moved away or removed."""
        if not self.linked:
            return
        top = self.project.resolve()
        for folder in (self.project / "notes", self.own, *(self.own / n for n in (PDFS, SOURCES, INBOX))):
            if folder.is_symlink() or (folder.exists() and not folder.resolve().is_relative_to(top)):
                raise KitError(f"{folder} is a link, or leads out of the worktree; a worktree's own library folders "
                               f"are its own, and the sources are kept in the main checkout ({self.home}): remove the "
                               "link (the files it leads to stay), and run this again")

    @property
    def caseless(self) -> bool:
        """Whether the library's disk takes names that differ only by case for one."""
        try:
            return (self.lit / PDFS.upper()).exists() and os.path.samefile(self.lit / PDFS, self.lit / PDFS.upper())
        except OSError:
            return False

    def tracked(self, path: Path) -> bool:
        """Whether git tracks a file of the library (an older project committed its PDFs): it is never moved, nor
        removed."""
        if self._tracked is None:
            self._tracked = set()
            for base in dict.fromkeys((self.home, self.project)) if self.common else ():
                self._tracked |= self.tracked_in(base)
        return placed(path) in self._tracked

    @staticmethod
    def tracked_in(base: Path) -> set[str]:
        """The library's files that git tracks in a checkout (base is the project's folder in it)."""
        try:
            proc = subprocess.run(["git", "-C", str(base), "ls-files", "-z", "--",
                                   *(str(LIT / top) for top in (PDFS, SOURCES))],
                                  capture_output=True, env=git_env(), timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise KitError(f"git ls-files failed in {base}: {e}") from None
        if proc.returncode:
            raise KitError(f"git ls-files failed in {base}: {proc.stderr.decode(errors='replace').strip()}")
        return {placed(base / os.fsdecode(x)) for x in proc.stdout.split(b"\0") if x}

    # -- folders -----------------------------------------------------------------------------------------------------
    def prepare(self) -> None:
        """The three folders, each with a .gitignore that keeps all of it out of git, so that a project set up before
        kit 0.20.0 needs no change of its own. A worktree's own folders get one only where they exist."""
        self.guard()
        for base in dict.fromkeys((self.lit, self.own)):
            for name in (PDFS, SOURCES, INBOX):
                folder = base / name
                if base == self.lit:
                    folder.mkdir(parents=True, exist_ok=True)
                if folder.is_dir():
                    with contextlib.suppress(FileExistsError), self.own_path(folder / ".gitignore").open("x") as fh:
                        fh.write("*\n")

    def outside(self, path: Path) -> bool:
        """Whether a real path is in another project than this library's, as far as the folders say it: the first one up
        with a repository, a kit project or a lit.toml isn't one of its own, nor a worktree of its repository. A clone
        is another one."""
        marks, up = (".git", CONFIG_REL, "lit.toml"), len(Path(self.prefix).parts)
        near = next((d for d in path.parents if any(os.path.lexists(d / m) for m in marks)), None)
        if near is None or near in {d for p in (self.home, self.project) for d in (p, (p, *p.parents)[up])}:
            return False
        try:
            its = git(near, "rev-parse", "--git-common-dir", check=False, env=git_env()).strip()
        except (KitError, OSError):
            return True
        return not its or self.common is None or (near / its).resolve() != self.common

    def own_path(self, path: Path) -> Path:
        """A path that the library is about to write, rename, replace or delete: the path itself. One that is in lit's
        collection, whatever link leads there, stops the command."""
        shared = vars(self).get("shared")                  # when lit was asked: a guard doesn't ask it
        if source_collection.inside(Path(placed(path)), shared.folder if shared else None):
            raise KitError(f"{path} is in lit's collection, where the kit never changes a file: nothing was changed")
        return path

    @functools.cached_property
    def shared(self) -> source_collection.Shared:
        """What lit says of the files that aren't in the folders: asked once, the first time that it is needed after
        the index and the record were read."""
        return source_collection.ask(self)

    def pairs(self) -> set[tuple[str, str]]:
        """Every (file, sha256) that the library has or had, by the index's rows and this computer's record, one that an
        `add` was about to store too, unless its bytes have to stay out: what can be in lit's collection."""
        return {*self.record.own, *(it for it in self.record.storing if it[1] not in self.record.stays),
                *((r["file"], r["sha256"]) for r in self.rows or () if not is_reason(r))}

    def collected(self) -> dict[tuple[str, str], Path]:
        """The (file, sha256) of the library that are only in lit's collection, each with its path there."""
        if self.shared.state != source_collection.IN:
            return {}
        here = {s: f.path for s, f in self.shared.files.items()
                if f.state == source_collection.HERE and s not in self.shared.had}
        return {(n, s): here[s] for n, s in sorted(self.pairs()) if s in here}

    def files(self) -> dict[str, Path]:
        """The library's files by their names from notes/lit/: those in the folders, and those that are only in lit's
        collection, with their path there. A name in the folders wins. A name that two computers gave to two files is
        this computer's own file, one that an `add` of its own was about to store too; without one of its own it is left
        out (Shelf.collected has both)."""
        here, only = self.in_folders(), self.collected()
        if not only:
            return here
        fold = str.lower if self.caseless else str
        taken = {fold(n) for n, p in here.items() if p.exists()}               # a link to nothing is no file
        mine = {*self.record.own, *self.record.storing}
        own, found = {n for n, _ in mine}, {}
        for (name, sha), path in only.items():
            if name not in own or (name, sha) in mine:
                found.setdefault(name, []).append(path)
        return {**here, **{n: at[0] for n, at in found.items() if len(at) == 1 and fold(n) not in taken}}

    def apart(self, name: str) -> bool:
        """Whether a file of the library is only in lit's collection."""
        return self.files().get(name) in {*self.collected().values()}

    def only_there(self, name: str, sha: str) -> Path | None:
        """Where a (file, sha256) is when it is only in lit's collection; None also when a link in the folders that has
        its name leads to those bytes."""
        here = self.lit / name
        return None if here.is_file() and self.sha_of(here) == sha else self.collected().get((name, sha))

    def in_folders(self, base: Path | None = None) -> dict[str, Path]:
        """The files of pdfs/ and sources/ by their names from notes/lit/, those in subfolders too. Hidden files (the
        .gitignore, a copy that isn't checked yet) are left out, and so are names that can't stand in the index, which
        `odd_names` keeps for `index` and `check` to name."""
        base, out = base or self.lit, {}
        self.odd[base] = []
        for top in (PDFS, SOURCES):
            for folder, dirs, names in os.walk(base / top):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for name in sorted(n for n in names if not n.startswith(".")):
                    path = Path(folder) / name
                    if odd(rel := path.relative_to(base).as_posix()):
                        self.odd[base].append(ascii(rel)[1:-1])
                    else:
                        out[rel] = path
        return out

    def name_of(self, path: Path, base: Path | None = None) -> str:
        """A path's name from notes/lit/ when it is a file in the library's folders, else "": a file in
        a hidden folder there is no file of the library, and on a disk that doesn't tell cases apart the name is the
        one the file has, whatever case it was typed in."""
        base = base or self.lit
        there = path.parent.resolve() / path.name                 # a link in the folder is the link, not its target
        for top in (PDFS, SOURCES):
            root = (base / top).resolve()
            if there.is_relative_to(root):
                rel = there.relative_to(root)
                if any(part.startswith(".") for part in rel.parts):
                    return ""
                name = (Path(top) / rel).as_posix()
                files = self.in_folders(base)
                if name in files:
                    return name
                return next((n for n, p in files.items() if n.lower() == name.lower() and same_file(p, path)), "")
        return ""

    def same_bytes(self, path: Path, sha: str) -> list[str]:
        """The library's files with these bytes. Only those of the same size are read; one that can't be is left out."""
        size, out = path.stat().st_size, []
        for name, p in self.files().items():
            with contextlib.suppress(OSError):
                if p.is_file() and p.stat().st_size == size and sha256(p) == sha:
                    out.append(name)
        return out

    # -- reading and writing -----------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def writing(self, wait: float = LOCK_WAIT_S, index: bool = True):
        """Hold the lock, with the folders made and the index and the record read; `index=False` leaves the index out
        (the hook stores a file also when the index can't be read). Copies that a stopped command left unchecked go:
        each one's original is still where it was."""
        self.prepare()
        self.record_file.parent.mkdir(parents=True, exist_ok=True)
        lock = self.record_file.with_name(f".{self.record_file.name.lstrip('.')}.lock")
        with lock.open("a") as fh:
            end = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > end:
                        raise KitError(f"another command has been writing the library for {wait:g} s ({lock}); try "
                                       "again") from None
                    time.sleep(0.05)
            for top in (PDFS, SOURCES):
                for p in (self.lit / top).rglob(f"{TEMPORARY}*"):
                    self.own_path(p).unlink(missing_ok=True)
            self.read_record(copy=True)
            if index:
                self.read_index()
            yield self

    def read_record(self, copy: bool = False) -> None:
        """This computer's record. The record from before the project had git (sources/.record.jsonl, which a `git
        clean -fdx` removes with the files) is this project's whatever project its lines name; with `copy`, its lines
        that the git record lacks are put at the head of the git record, once, so that a loss is still told after
        that."""
        git_lines = self.read_lines(self.record_file)
        bare = self.read_lines(self.bare_record) if self.bare_record != self.record_file else []
        have = {same_line(x) for x in git_lines}
        missing = [x for x in bare if same_line(x) not in have]
        if copy and missing:
            raw = self.record_file.read_bytes() if self.record_file.is_file() else b""
            head = "".join(json.dumps({**x, "project": self.prefix}, ensure_ascii=False) + "\n" for x in missing)
            tmp = self.record_file.with_name(f".{self.record_file.name}.{os.getpid()}")
            with tmp.open("wb") as fh:
                fh.write(head.encode("utf-8", "replace") + raw)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(self.own_path(tmp), self.own_path(self.record_file))
        self.lines = [*missing, *(x for x in git_lines if x.get("project", "") == self.prefix)]
        self.record = Record(self.lines)

    @staticmethod
    def read_lines(path: Path) -> list[dict]:
        out = []
        text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        for n, raw in enumerate(text.split("\n"), 1):
            try:
                x = json.loads(raw) if raw.strip() else None
            except ValueError:
                print(f"sources: warning: {path}:{n} is cut off (a stop while it was written?); skipped",
                      file=sys.stderr)
                continue
            if isinstance(x, dict):
                out.append(x)
        return out

    def read_index(self, save: bool = True) -> None:
        """The index's rows, as tidy() has them. `save` writes the index back when that changed it."""
        text = read_text(self.index)
        self.rows = tidy(parse_index(text, self.index))
        vars(self).pop("shared", None)                     # an answer from before the rows and the record were read
        if save and text and dump(self.rows) != text:
            self.write_index()

    def write_index(self) -> None:
        """The .gitattributes line that lets git merge two branches' rows, then the index: a stop in between never
        leaves an index that git would merge without it."""
        path = self.index.with_name(".gitattributes")
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if ATTRIBUTES not in text.splitlines():
            atomic_write(path, text + ("" if not text or text.endswith("\n") else "\n") + ATTRIBUTES + "\n")
        atomic_write(self.index, dump(self.rows))

    def log(self, row: dict, **more) -> None:
        """A row in this computer's record, written last, after the file and the index: with the name it had before
        (`was`), the (file, sha256) of its own that it replaces (`replaces`), whether it is `private` or only in lit's
        collection (`collected`), why it `stays` out of that, or why its loss is settled (`dropped`). A line without a
        file is written before one: private bytes, bytes that stay, or what is about to be stored (Record)."""
        x = {"time": dt.datetime.now().isoformat(timespec="seconds"), "project": self.prefix, **row,
             **{k: v for k, v in more.items() if v}}
        with self.record_file.open("a+b") as fh:
            if fh.seek(0, 2):
                fh.seek(-1, 2)
                if fh.read(1) != b"\n":
                    fh.write(b"\n")                                      # a line cut off by a stop stays alone
            fh.write((json.dumps(x, ensure_ascii=False) + "\n").encode("utf-8", "replace"))
            fh.flush()
            os.fsync(fh.fileno())
        self.lines.append(x)
        self.record = Record(self.lines)

    def row(self, name: str, sha: str) -> dict | None:
        """The index's rows of a file, by its name and bytes, read as one (merged); never a row of other bytes."""
        found = [r for r in self.rows or () if r["file"] == name and r["sha256"] == sha and not is_reason(r)]
        return merged(found) if found else None

    def held_private(self, sha: str, names) -> bool:
        """Whether this computer holds some bytes as private: by the record, or by the name or key of a file of the
        library that has them."""
        return sha in self.record.shas or any(
            self.record.private({"file": n, "sha256": sha, "key": self.known(n, sha).get("key", "")}) for n in names)

    def private_shas(self) -> set[str]:
        """The SHA-256s that this computer holds as private: its record's, and those of each file in the folders, or
        name that a row or the record gives some bytes, that is private by its name or its key (held_private), as
        `add` reads them. A file with any of these bytes is private, whatever its own name."""
        out = set(self.record.shas)
        for name, path in self.in_folders().items():
            if path.is_file() and self.held_private(sha := self.sha_of(path), [name]):
                out.add(sha)
        out |= {sha for name, sha in self.pairs() if self.held_private(sha, [name])}
        return out

    def mine(self, row: dict) -> bool:
        """Whether this computer wrote a row, as its record has it."""
        return line(row) in self.record.written

    def set_row(self, row: dict, *gone: tuple[str, str], private: bool = False) -> None:
        """The one way a row reaches the index. A private row (here, or by its bytes, its key or the key its pdfs/ name
        gives, in this computer's record) changes nothing: it isn't added, and the rows that are there stay. Else this
        computer's own rows of each (file, sha256) of `gone` go first (an explicit command's, once its file is in
        place); a row that another computer wrote never changes or goes. Then the row is added, unless the rows of its
        (file, sha256) (of its reason) say all that it says already. An index that couldn't be read is left alone:
        `index` adds the row later."""
        if self.rows is None or private or self.record.private(row):
            return
        out = set(gone)
        rows = [r for r in self.rows if is_reason(r) or (r["file"], r["sha256"]) not in out or not self.mine(r)]
        if says_more(rows, row):
            rows.append(row)
        if rows != self.rows:
            self.rows = order(rows)
            self.write_index()

    def known(self, name: str, sha: str) -> dict:
        """What is written of a file, by its name and bytes: its rows, else this computer's record of (name, sha256),
        also of one that it was about to store, else {}."""
        if row := self.row(name, sha):
            return row
        mine = self.record.names.get((name, sha)) or self.record.storing.get((name, sha))
        return {c: str(mine.get(c) or "") for c in COLUMNS} if mine else {}

    def sha_of(self, path: Path) -> str:
        """A file's sha256, read once a command while its size and time stay."""
        if (it := as_it_is(path)) not in self._shas:
            self._shas[it] = sha256(path)
        return self._shas[it]

    def read_already(self, path: Path, sha: str) -> None:
        """The sha256 of a file that lit read just now, which sha_of then doesn't read again."""
        with contextlib.suppress(OSError):
            self._shas[as_it_is(path)] = sha

    # -- files in, and from one name to another ----------------------------------------------------------------------
    def free_name(self, top: str, stem: str, ext: str, sha: str = "", but: str = "",
                  freed: frozenset = frozenset()) -> str:
        """The first of stem.ext, stem-2.ext, ... that is free: no file of this computer has it (compared without case;
        `but` is the file that is to be renamed), and no row of the index, nor a (file, sha256) of this computer's
        record that it didn't replace, has it with other bytes; a name whose row has these very bytes is this file's.
        `freed`: the (file, sha256) of this computer's that the command replaces, which hold no name for it, nor do
        their rows that this computer wrote. A stem that is a numbered name already (report-2, when report is taken)
        goes on from its base: report-3; one whose number is its own (budget-2019) grows: budget-2019-2."""
        here = {n.lower() for n in self.files() if n != but}
        others = {r["file"].lower() for r in self.rows or () if r["file"] and r["sha256"] != sha
                  and not ((r["file"], r["sha256"]) in freed and self.mine(r))}
        others |= {n.lower() for n, s in self.record.names if s != sha and (n, s) not in self.record.replaced
                   and (n, s) not in freed}
        taken = here | others

        def name(s: str, n: int) -> str:
            return f"{top}/{s}{'' if n == 1 else f'-{n}'}{ext}"
        base, number = (m.group(1), int(m.group(2))) if (m := re.fullmatch(r"(.+)-(\d+)", stem)) else (stem, 0)
        if number >= 2 and name(base, 1).lower() in taken:
            return next(x for n in itertools.count(number) if (x := name(base, n)).lower() not in taken)
        return next(x for n in itertools.count(1) if (x := name(stem, n)).lower() not in taken)

    def _claim(self, src: Path, name: str) -> None:
        """src (a file in notes/lit/) under a name that is free, never over another file."""
        to = self.own_path(self.lit / name)
        to.parent.mkdir(parents=True, exist_ok=True)
        if to.exists() and not os.path.samefile(src, to):
            raise KitError(f"{to} is there already; nothing was changed")
        try:
            os.link(self.own_path(src), self.own_path(to))     # fails when the name was taken just now, by a download
        except FileExistsError:
            if not os.path.samefile(src, to):
                raise KitError(f"{to} is there already; nothing was changed") from None
            os.rename(self.own_path(src), self.own_path(to))    # one file on a disk that doesn't tell cases apart
        except OSError:                            # a disk without hard links: the name is taken first, then filled
            try:
                os.close(os.open(to, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            except FileExistsError:
                raise KitError(f"{to} is there already; nothing was changed") from None
            os.replace(self.own_path(src), self.own_path(to))
        else:
            self.own_path(src).unlink()

    def put(self, src: Path, name: str, sha: str) -> None:
        """A copy of src, its links followed, as notes/lit/<name>: made under a temporary name, read again, and only
        then given its own."""
        tmp = self.own_path(self.lit / Path(name).parts[0] / f"{TEMPORARY}{os.getpid()}")
        try:
            with src.open("rb") as a, tmp.open("wb") as b:
                shutil.copyfileobj(a, b, 1 << 20)
                b.flush()
                os.fsync(b.fileno())
            if sha256(tmp) != sha:
                raise KitError(f"{src} changed while it was copied, or the disk lost part of it; nothing was stored: "
                               "try again")
            self._claim(tmp, name)
        finally:
            self.own_path(tmp).unlink(missing_ok=True)

    def mark(self, sha: str, private: bool = False, stays: str = "") -> None:
        """What new bytes are, in the record before their copy is made or their file moves, so that a stop in between
        never lets `index` or the hook give private ones a row, nor a later command put in lit's collection what has to
        stay out."""
        if private and sha not in self.record.shas:
            self.log({"sha256": sha}, private=True)                    # a marker: no file stored
        if stays and sha not in self.record.stays:
            self.log({"sha256": sha}, stays=stays)

    def store(self, src: Path, name: str, row: dict, private: bool = False, *gone: tuple[str, str],
              stays: str = "") -> None:
        """A new file in the project's folder: its mark, its copy, its row, its line in the record. `gone`: the (file,
        sha256) of this computer's that it replaces (`add --replace`): their own rows give way to this one. `stays`: why
        it stays out of lit's collection."""
        self.mark(row["sha256"], private, stays)
        self.put(src, name, row["sha256"])
        self.set_row(row, *gone, private=private)
        self.log(row, replaces=[list(g) for g in gone], private=private, stays=stays)

    def keep(self, row: dict, *gone: tuple[str, str], link: str = "") -> None:
        """A new file that lit's collection has now, and no folder of the project: its row, its line in the record.
        `link`: the name of the link in the folders that led to it, which goes: a copy in its place would count as the
        project's own file."""
        if link:
            self.own_path(self.lit / link).unlink()
        self.set_row(row, *gone)
        self.log(row, was=link if link != row["file"] else "", replaces=[list(g) for g in gone], collected=True)

    def movable(self, old: str, new: str) -> None:
        """Refuse a file in the folders that can't get a name, or be put in the place of a link, before it is
        touched."""
        path = self.own_path(self.lit / old)
        if (path.is_symlink() or old != new) and self.tracked(path):
            raise Refused(f"git tracks {LIT.as_posix()}/{old}, so it is neither moved nor replaced: keep the files out "
                          f"of git with `git rm --cached {LIT.as_posix()}/{old}` (the file stays), and run this again")

    def rename(self, old: str, row: dict, private: bool = False, *gone: tuple[str, str], stays: str = "") -> None:
        """This computer's file under the name that its row has now, which can be the one it had: an explicit command's
        (add). Once the file is in place, its own rows of (old, sha256), of the new (file, sha256), and of `gone` (the
        (file, sha256) of its own that this replaces: the bytes it stored there before) give way to this row; a row that
        another computer wrote stays. The record's line comes last. No file moves for one that is only in lit's
        collection: lit gives it the name there. A private one is copied from there into the project's folder."""
        sha, path = row["sha256"], self.lit / old
        there = self.only_there(old, sha)
        if there is None:
            self.movable(old, row["file"])
        self.mark(sha, private, stays)
        if there and private:
            self.put(there, row["file"], sha)
        elif there:
            _, why = source_collection.put(self, sha, row["file"])
            if why:
                raise KitError(f"{LIT.as_posix()}/{old} keeps its name: {why}")
        else:
            if path.is_symlink():                  # a link in the folder becomes the file it points to
                self.put_over(path, sha)
            if old != row["file"]:
                self._claim(path, row["file"])
        self.set_row(row, (old, sha), (row["file"], sha), *gone, private=private)
        self.log(row, was=old if old != row["file"] else "", replaces=[list(g) for g in gone], private=private,
                 collected=bool(there) and not private, stays=stays)

    def put_over(self, link: Path, sha: str) -> None:
        """The file that a link points to, in the link's place."""
        tmp = link.with_name(f"{TEMPORARY}{os.getpid()}")
        shutil.copyfile(link, tmp)
        if sha256(tmp) != sha:
            self.own_path(tmp).unlink()
            raise KitError(f"{link} changed while it was copied; nothing was changed: try again")
        os.replace(self.own_path(tmp), self.own_path(link))


def says_more(rows: list[dict], row: dict) -> bool:
    """Whether a row says what the rows of its (file, sha256), or of its reason's (key, file, sha256), don't: a key, a
    title, a link or a note that none of them has. None of them, and it says all."""
    if is_reason(row):
        same = [r for r in rows if is_reason(r) and (r["key"], r["file"], r["sha256"]) ==
                (row["key"], row["file"], row["sha256"])]
        return not same or row["note"] not in {r["note"] for r in same}
    same = [r for r in rows if not is_reason(r) and (r["file"], r["sha256"]) == (row["file"], row["sha256"])]
    return not same or any(row[c] and row[c] not in {r[c] for r in same} for c in ("key", "title", "url", "note"))


def placed(path: Path) -> str:
    """A path with its folders' links followed, but not a link of its own: the file as git and a folder list it."""
    return os.path.join(os.path.realpath(path.parent), path.name)


def as_it_is(path: Path) -> tuple[str, int, int]:
    """A file by its path, size and time."""
    at = path.stat()
    return str(path), at.st_size, at.st_mtime_ns


def same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def same_line(x: dict) -> str:
    """A record's line, whatever project it names: the same line in the record from before git and in the git one."""
    return json.dumps({k: v for k, v in x.items() if k != "project"}, sort_keys=True, ensure_ascii=False)
