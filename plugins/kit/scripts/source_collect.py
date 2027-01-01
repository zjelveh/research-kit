"""Old copies (collection wiring spec §5): the files that a project kept in its own folders before it used lit's
collection. `sources.py collect` puts the library's files and the lit runs' PDFs there when the collection lacks them;
with --delete it counts the old copies in the project that can go, and with --yes it deletes them. `sources.py restore`
copies them back.

- **The library is the kit's, the runs are lit's:** each lit run under notes/lit/searches/ goes through `lit collection
  collect` and `lit collection restore`, which alone read and delete a run's PDFs.
- **A file is deleted only when every condition is true** (CONDITIONS), each checked just before its deletion, with
  both files read again from the first byte to the last. Each gives the reason that a file stays, None when it may go;
  what can't be checked is a reason too. _delete is the one place in the kit that deletes a stored file.
- **What stops it:** only a file whose bytes change while they are read, or before it is deleted (Changed, exit 1).
  Every other reason leaves that one file. Before a file is deleted this computer's record says that it is only in the
  collection (`collected`): a stop in between leaves a file in both places, never one that no line names.
- **The day's wait:** lit can't see whether a synced folder has finished uploading a file, so a file waits until the
  collection has had it for 24 hours, by its first `file` event and by the time of its file there. now() is the clock.
- **What stops the command before it writes:** a linked worktree (the files are the main checkout's), a project that
  doesn't use the collection (restore excepted), a lit that isn't found or is older than 0.8.0, and lit's own trouble.
  The library's old copies wait for the runs: when lit stops on a run, no file of the library is deleted."""
from __future__ import annotations

import datetime as dt
import os
import stat
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source_collection as collection  # noqa: E402
from kitlib import KitError  # noqa: E402
from source_files import sha256  # noqa: E402
from source_library import LIT, Library, Refused, git_env, is_reason, placed  # noqa: E402

DAY = dt.timedelta(hours=24)
SHOWN = 20                                      # names after a reason
BUSY = 77                                       # lit's exit when a run was busy: it names the run
WHERE = f"{LIT.as_posix()}/"
LINK = "a link, and lit's collection reads nothing through a link"
ODD = "the index can't hold its name: rename it"
NO_RECORD = "no row of the index and no line of this computer's record names it"
CHANGED = ("its bytes aren't the ones that its row or this computer's record names: it changed since it was saved "
           "(a PDF with notes, for example)")
MINE_CHANGED = "its bytes changed since it was saved; if that is right, `add` it again"
STAYS = "this computer's record says that it has to stay out of lit's collection"
KIND = "lit's collection takes PDFs and Word files only"
OTHER = ("lit's collection has another file under its name (one that is still arriving from another computer, was "
         "changed or can't be read), so it stays here")
LATE_EVENT = "lit's collection has had it for less than 24 hours, or doesn't say since when"
LATE_FILE = "the collection's copy was stored less than 24 hours ago, or its time can't be read"


class Changed(Refused):
    """A file's bytes changed while the command read them, or between its last look and its deletion (exit 1)."""


def now() -> dt.datetime:
    """The time, for the day that a file waits: the one clock of these commands."""
    return dt.datetime.now(dt.timezone.utc)


def counted(n: int, noun: str = "file") -> str:
    return f"{n} {noun if n == 1 else noun + 's'}"


def size_said(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n} bytes"


# -- one file, and what is read of it ----------------------------------------------------------------------------------

def mark(path: Path) -> tuple:
    """What tells that another file took a name, or that its bytes were written again."""
    s = os.lstat(path)
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


class Old:
    """One file in the library's folders, and the collection's copy of its bytes. What the conditions read of the two
    files is read once, from the first byte to the last, and never taken from what the command read before."""

    def __init__(self, lib: Library, name: str, path: Path, held: frozenset[str] = frozenset()):
        self.lib, self.name, self.path, self.held = lib, name, path, held      # held: Library.private_shas()
        self._read: dict[Path, tuple[tuple, str]] = {}

    def read(self, path: Path) -> str:
        """The SHA-256 of a file's bytes now."""
        if path not in self._read:
            was = mark(path)
            sha = sha256(path)
            if mark(path) != was:
                raise self._changed(path)
            self._read[path] = was, sha
        return self._read[path][1]

    def unchanged(self) -> None:
        """Changed when a file that was read isn't the file that it was."""
        for path, (was, _) in self._read.items():
            try:
                now_ = mark(path)
            except FileNotFoundError:
                now_ = None
            if now_ != was:
                raise self._changed(path)

    def _changed(self, path: Path) -> Changed:
        return Changed(f"{path} changed while it was read. {WHERE}{self.name} isn't deleted, and the command stops "
                       "here: run it again")

    @property
    def sha(self) -> str:
        return self.read(self.path)

    @property
    def found(self) -> collection.Stored | None:
        """What lit said of these bytes, when it was asked about them."""
        return self.lib.shared.files.get(self.sha)


# -- why a file stays (§5.2) -------------------------------------------------------------------------------------------
# Each gives the reason, or None when it has none. They are asked in the order of CONDITIONS: a later one counts on what
# an earlier one found.

def no_use(c: Old) -> str | None:
    """The project uses the collection: lit said so when this command asked, and its lit.toml says so now."""
    shared = c.lib.shared
    if shared.state != collection.IN:
        return f"the project doesn't use lit's collection now: {shared.why}"
    return None if collection.says_in(c.lib) else "the project's lit.toml doesn't say now that it is in the collection"


def a_link(c: Old) -> str | None:
    """A file, and not a link, with no link on the way to it from the library's folder."""
    if not stat.S_ISREG(os.lstat(c.path).st_mode):
        return "it is a link" if c.path.is_symlink() else "it isn't a file"
    return None if Path(placed(c.path)) == c.lib.lit.resolve() / c.name else "there is a link on the way to it"


def not_taken(c: Old) -> str | None:
    """A kind of file that the collection takes."""
    return None if collection.takes(c.path) else KIND


def private(c: Old) -> str | None:
    """It isn't private: by its bytes, under any name, or by its own name or key."""
    return "it is private" if c.sha in c.held or c.lib.held_private(c.sha, [c.name]) else None


def stays(c: Old) -> str | None:
    """It isn't one that has to stay out of the collection, such as one from a project that isn't in."""
    return STAYS if c.sha in c.lib.record.stays else None


def no_record(c: Old) -> str | None:
    """The record points to it: a row of the index, or a line of this computer's record, has its name and its bytes, so
    that the file is found in the collection under its name, and restore brings it back. Not a row of another
    computer's, when this computer saved other bytes under that name: the file changed here since then, and is
    this computer's still."""
    lib = c.lib
    if (c.name, c.sha) in lib.record.own:
        return None
    if lib.row(c.name, c.sha):
        return MINE_CHANGED if any(n == c.name for n, _ in lib.record.own) else None
    named = any(r["file"] == c.name for r in lib.rows or () if not is_reason(r)) or \
        any(n == c.name for n, _ in lib.record.own)
    return CHANGED if named else NO_RECORD


def tracked(c: Old) -> str | None:
    """git doesn't track it. A project outside git has none; in one inside git, git has to answer."""
    if c.lib.common is None:
        return None
    try:
        done = subprocess.run(["git", "-C", str(c.lib.home), "ls-files", "-z", "--",
                               f":(literal){(LIT / c.name).as_posix()}"],
                              capture_output=True, env=git_env(), timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return "git can't say whether it tracks it"
    return "git can't say whether it tracks it" if done.returncode else "git tracks it" if done.stdout else None


def not_there(c: Old) -> str | None:
    """The collection's file is here: lit found it, in its files/ folder, and it is a file there, not a link."""
    found, folder = c.found, c.lib.shared.folder
    if found is None:
        return "lit wasn't asked about these bytes: the file changed while this command ran"
    if found.state != collection.HERE or found.path is None:
        return {collection.ARRIVING: "it is in lit's collection, not synced here yet",
                collection.GONE: "it is gone from lit's collection, or not synced back yet",
                collection.UNREADABLE: "lit's collection has it, and it can't be read here"}.get(
            found.state, "lit's collection doesn't have it")
    if folder is None or found.path.parent.resolve() != (folder / "files").resolve():
        return "lit named a copy outside its collection's files/ folder"
    return None if stat.S_ISREG(os.lstat(found.path).st_mode) else "the collection's copy is a link, or isn't a file"


def one_file(c: Old) -> str | None:
    """The two are two files on the disk, not two names of one."""
    return "it and the collection's copy are one file on the disk" if os.path.samefile(c.path, c.found.path) else None


def other_bytes(c: Old) -> str | None:
    """Both files' SHA-256s, read now, are the same."""
    return None if c.read(c.found.path) == c.sha else "the collection's copy has other bytes"


def moment(text: str | None) -> dt.datetime | None:
    """A time that lit wrote; one without a zone is UTC. None for one that can't be read."""
    try:
        t = dt.datetime.fromisoformat(text or "")
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def a_day_ago(t: dt.datetime | None) -> bool:
    """Whether a time is 24 hours or more before now: a time ahead of the clock never is."""
    return t is not None and now() - t >= DAY


def new_there(c: Old) -> str | None:
    """The collection has had it for 24 hours by its first `file` event, from any computer."""
    return None if a_day_ago(moment(c.found.first)) else LATE_EVENT


def just_stored(c: Old) -> str | None:
    """The same by the time of the collection's file, as lit said it and as it is now: an old event can name a file
    that was stored a moment ago."""
    try:
        at = os.lstat(c.found.path).st_mtime
        now_ = dt.datetime.fromtimestamp(at, dt.timezone.utc)
    except (OverflowError, ValueError):
        return LATE_FILE
    return None if at > 0 and a_day_ago(now_) and a_day_ago(moment(c.found.stored)) else LATE_FILE


CONDITIONS = (no_use, a_link, not_taken, private, stays, no_record, tracked, not_there, one_file, other_bytes,
              new_there, just_stored)


def why_it_stays(c: Old) -> str | None:
    """The first reason that a file stays, None when every condition holds. One that can't be checked is a reason
    too."""
    for condition in CONDITIONS:
        try:
            why = condition(c)
        except OSError as e:
            why = f"it can't be checked ({e.strerror or e})"
        if why:
            return why
    return None


# -- the deletion ------------------------------------------------------------------------------------------------------

def _delete(c: Old) -> None:
    """Deletes a file of the library that why_it_stays() let go, when it and the collection's copy are still the files
    that were read. No other function of the kit deletes a stored file, and only let_go() calls this one."""
    c.unchanged()
    c.lib.own_path(c.path).unlink()


def let_go(c: Old) -> str | None:
    """A file deleted, once this computer's record says that it is only in the collection. None, or why it stays after
    all."""
    lib = c.lib
    if not (lib.record.own.get((c.name, c.sha)) or {}).get("collected"):
        lib.log(lib.known(c.name, c.sha), collected=True)
    try:
        _delete(c)
    except OSError as e:
        return f"it can't be deleted ({e.strerror or e})"
    return None


# -- sources.py collect ------------------------------------------------------------------------------------------------

class Tally:
    """What becomes of the library's files: how many go, their bytes, and those that stay by reason."""

    def __init__(self):
        self.gone, self.bytes, self.stay = 0, 0, {}

    def add(self, name: str, size: int, why: str | None) -> None:
        if why:
            self.stay.setdefault(why, []).append(name)
        else:
            self.gone, self.bytes = self.gone + 1, self.bytes + size

    def reasons(self) -> list[str]:
        return [f"  {counted(len(names))}: {why}: {', '.join(names[:SHOWN])}"
                + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")
                for why, names in sorted(self.stay.items(), key=lambda x: (-len(x[1]), x[0]))]

    def said(self, yes: bool) -> str:
        left = sum(map(len, self.stay.values()))
        return ("deleted " if yes else "") + f"{counted(self.gone)} ({size_said(self.bytes)})" \
            + ("" if yes else " can be deleted") + (f"; {left} {'stays' if left == 1 else 'stay'}:" if left else "")


def main_only(lib: Library, command: str) -> None:
    """These commands work in the main checkout, where the files are."""
    if lib.linked:
        raise KitError(f"{lib.project} is a linked worktree, and the library's files and the lit runs' PDFs are the "
                       f"main checkout's: run `sources.py {command}` there, in {lib.home}")


def lit_needed(command: str) -> None:
    """Stops a command whose lit can't say where files are in the collection."""
    _, state, why = collection.which_lit()
    if state:
        raise KitError(f"{command} can't run: {why}; it needs lit {collection.NEEDED} or later")


def in_use(lib: Library, command: str) -> None:
    """lit's answer for the files in the library's folders and those that its rows and record name, asked now. The
    command stops when the project doesn't use the collection."""
    lib.shared = collection.ask(lib, "all", given=set())
    if lib.shared.state != collection.IN:
        raise KitError(f"{command} can't run: " + (lib.shared.why or "this project doesn't use lit's collection"))


def runs_of(lib: Library) -> tuple[list[Path], list[str]]:
    """The lit runs under notes/lit/searches/, and the links met there, which are left out: a walk follows no link."""
    top, runs, links = lib.lit / "searches", [], []
    if top.is_symlink():
        return [], [top.relative_to(lib.lit).as_posix()]
    for folder, dirs, _ in os.walk(top):
        here = Path(folder)
        links += [(here / d).relative_to(lib.lit).as_posix() for d in sorted(dirs) if (here / d).is_symlink()]
        dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink() and not d.startswith("."))
        if (here / "plan.md").is_file() and (here / "records.jsonl").is_file():
            runs.append(here)
            dirs[:] = []                                        # a run's own folders hold no run
    return runs, links


def linked_folders(lib: Library) -> list[str]:
    """The folders in pdfs/ and sources/ that are links: the library's walk doesn't go into them."""
    out = []
    for top in ("pdfs", "sources"):
        for folder, dirs, _ in os.walk(lib.lit / top):
            here = Path(folder)
            out += [(here / d).relative_to(lib.lit).as_posix() for d in sorted(dirs) if (here / d).is_symlink()]
            dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink() and not d.startswith("."))
    return out


def put_library(lib: Library) -> None:
    """Each file of the library's folders that the collection takes, put there under its name by one call of lit, when
    its bytes are missing there or no event names it for this project under this name (lit tells). Files that git
    tracks are put too. A private file (by its bytes, under any name: Library.private_shas), one that has to stay out,
    a link and a kind that the collection doesn't take are left out; one that lit says has to stay out is marked so in
    the record. What was put and what was left out are printed."""
    files, left, items, held = lib.in_folders(), {}, [], lib.private_shas()
    for name, path in sorted(files.items()):
        if path.is_symlink():
            left[name] = LINK
        elif not path.is_file():
            left[name] = "it isn't a file"
        elif (sha := lib.sha_of(path)) in held:
            left[name] = "it is private"
        elif sha in lib.record.stays:
            left[name] = STAYS
        elif not collection.takes(path):
            left[name] = KIND
        else:
            items.append((sha, name, path))
    left |= {n: ODD for n in lib.odd_names} | {n: LINK for n in linked_folders(lib)}
    before = dict(lib.shared.files)
    why = collection.put_many(lib, items, wait=collection.MOVE_S) if items else {}
    there = added = 0
    for sha, name, _ in items:
        code, text = why[name]
        if code in (collection.PROJECT, collection.STAYS):
            lib.mark(sha, stays=text)
        found = lib.shared.files.get(sha)
        if code:
            left[name] = text
        elif found is None or found.path is None:
            left[name] = OTHER
        else:
            there += 1
            added += before.get(sha, collection.Stored("")).state != collection.HERE
    print(f"collect: {WHERE}: {counted(len(files) + len(lib.odd_names))}, {there} of them in lit's collection "
          f"({added} added now)" + ("; left out:" if left else ""))
    print("".join(f"  {name}: {text}\n" for name, text in sorted(left.items())), end="")


def sort_out(lib: Library, yes: bool) -> Tally:
    """Counts the library's old copies, or with `yes` deletes those that may go, and prints what became of them, also
    when a file that changed stops the command."""
    tally = Tally()
    try:
        for name in lib.odd_names:
            tally.add(name, 0, ODD)
        for name in linked_folders(lib):
            tally.add(name, 0, LINK)
        held = frozenset(lib.private_shas())
        for name, path in sorted(lib.in_folders().items()):
            try:
                size = os.lstat(path).st_size
            except FileNotFoundError:
                continue                                        # it went meanwhile, not by this command
            c = Old(lib, name, path, held)
            tally.add(name, size, why_it_stays(c) or (let_go(c) if yes else None))
    finally:
        print(f"collect: {WHERE}: {tally.said(yes)}")
        print("".join(f"{line}\n" for line in tally.reasons()), end="")
    return tally


def in_dropbox(path: Path) -> Path | None:
    """The Dropbox folder that a path is in, as lit tells one: a folder on the way whose name starts with Dropbox, or
    that has the program's own files (.dropbox, .dropbox.cache). None when there is none."""
    path = path.resolve()
    return next((f for f in (path, *path.parents) if f.name.startswith("Dropbox") or (f / ".dropbox").is_file()
                 or (f / ".dropbox.cache").is_dir()), None)


def collect(lib: Library, delete: bool, yes: bool) -> int:
    """`sources.py collect [--delete [--yes]]`: the library's files put in the collection, then the runs through lit,
    then the library's old copies counted or deleted. Exit 1 when a file changed while it was read."""
    command = "collect" + (" --delete" if delete else "")
    main_only(lib, command)
    lit_needed(command)
    runs, links = runs_of(lib)
    with lib.writing():
        in_use(lib, command)
        put_library(lib)
    for name in links:
        print(f"collect: {WHERE}{name}: left as it is: {LINK}")
    code = collection.runs("collect", runs, *(("--delete",) if delete else ()), *(("--yes",) if yes else ())) \
        if runs else 0
    if code == 1:
        raise Changed("lit stopped on a run: a file changed while it was read (above); run this again"
                      + ("; no file of the library was looked at for deletion" if delete else ""))
    if code:
        raise KitError(f"lit's `collection collect` of the runs exited {code} (above)"
                       + ("; no file of the library was looked at for deletion" if delete else ""))
    if not delete:
        return 0
    with lib.writing():
        in_use(lib, command)
        tally = sort_out(lib, yes)
    if not yes:
        box = in_dropbox(lib.home)
        if box and tally.gone:
            print(f"  The project is in a Dropbox folder ({box}): what is deleted here goes on every computer, and for "
                  "everyone who shares the folder")
        print("Nothing was deleted: `sources.py collect --delete --yes` deletes what can go")
    return 0


# -- sources.py restore ------------------------------------------------------------------------------------------------

def wanted(lib: Library, every: bool) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """The (file, sha256) to copy back: this computer's own; with `every`, also those that only other computers' rows
    name, but for a loss that a computer settled (`none`). And the names left out, with why: one that this computer's
    own file has, or that two other computers gave to two files (collection wiring spec §4.2)."""
    own = sorted(lib.record.own)
    left: dict[str, str] = {}
    theirs: dict[str, set[str]] = {}
    settled = {*lib.record.dropped, *((r["file"], r["sha256"]) for r in lib.rows or () if is_reason(r) and r["file"])}
    for r in lib.rows or () if every else ():
        if not is_reason(r) and (r["file"], r["sha256"]) not in {*lib.record.own, *settled}:
            theirs.setdefault(r["file"], set()).add(r["sha256"])
    mine = {n for n, _ in lib.record.own}
    for name, shas in sorted(theirs.items()):
        if name in mine:
            left[name] = "this computer's own file has that name"
        elif len(shas) > 1:
            left[name] = "the name of two files of two computers: " + "; ".join(sorted(shas))
        else:
            own.append((name, next(iter(shas))))
    return own, left


def in_place(lib: Library, name: str, sha: str) -> bool:
    """Whether the library's folder has a file of that name with those bytes, and not a link."""
    path = lib.lit / name
    return path.is_file() and not path.is_symlink() and lib.sha_of(path) == sha


def restore_library(lib: Library, every: bool) -> bool:
    """The library's files copied back by lit, never over another file, and printed. A file of this computer's own
    that is in the folders again gets a line without `collected`. Without `every`, the files that only other computers'
    rows name and that --all would copy, as lit's collection has them, are counted: a clone's record is empty. Whether
    each one is there now, and no file was left out so."""
    items, left = wanted(lib, every)
    send, there = [], 0
    for name, sha in items:
        if in_place(lib, name, sha):
            there += 1
        else:
            send.append((sha, name))
    others = [] if every else [it for it in wanted(lib, True)[0] if it not in items and not in_place(lib, *it)]
    if others:
        found = collection.ask(lib, only={sha for _, sha in others}).files
        others = [it for it in others if found.get(it[1], collection.Stored("")).state == collection.HERE]
    why = collection.restore(lib, send) if send else {}
    twice = {name for name, n in Counter(name for _, name in send).items() if n > 1}
    left |= {f"{name} ({sha})" if name in twice else name: why[sha, name] for sha, name in send if why[sha, name]}
    for name, sha in sorted(lib.record.own):
        path = lib.lit / name
        if lib.record.own[name, sha].get("collected") and path.is_file() and not path.is_symlink() \
                and lib.sha_of(path) == sha:
            lib.log(lib.known(name, sha))
    copied = len(send) - sum(1 for it in send if why[it])
    print(f"restore: {WHERE}: {counted(copied)} copied back" + (f", {there} there already" if there else "")
          + ("; not copied:" if left else ""))
    print("".join(f"  {name}: {text}\n" for name, text in sorted(left.items())), end="")
    if others:
        print(f"restore: {WHERE}: {counted(len(others))} that only other computers' rows name "
              f"{'was' if len(others) == 1 else 'were'} left out: `sources.py restore --all` copies "
              + ('it' if len(others) == 1 else 'them'))
    return not left and not others


def restore(lib: Library, every: bool) -> int:
    """`sources.py restore [--all]`: whatever the project says of the collection now, also when it went out. Exit 1
    when a file wasn't copied back, or a run was busy."""
    main_only(lib, "restore")
    lit_needed("restore")
    runs, links = runs_of(lib)
    with lib.writing():
        lib.shared = collection.ask(lib, "here", given=set())
        if lib.shared.state in (collection.UNSET, collection.UNREACHABLE, collection.LINKED):
            raise KitError(f"restore can't run: {lib.shared.why}")
        whole = restore_library(lib, every)
    for name in links:
        print(f"restore: {WHERE}{name}: left as it is: {LINK}")
    code = collection.runs("restore", runs) if runs else 0
    if code not in (0, BUSY):
        raise KitError(f"lit's `collection restore` of the runs exited {code} (above)")
    return 0 if whole and code == 0 else 1

