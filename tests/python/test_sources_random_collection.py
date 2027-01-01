"""A project's library in any order with lit's collection (the kit plan's Task 4, point 1; collection wiring spec §8,
points 2 and 4, for a library): random sequences of today's steps (test_sources_random.py) and `collect`, `collect
--delete --yes` with the clock moved on, `restore` and `restore --all`, on two computers (two state folders and two
records, one collection folder), with files stored as before the collection, private files, files from a project that
isn't in, a file that isn't synced here yet, a file that goes from the collection, one command while the collection
can't be used, and the project going out and coming back in. Some steps are stopped part-way, in the kit or in lit.

After every step, on both computers:
- no stored bytes are gone, but those that the test deleted itself: each file is in a library's folders, in the
  collection, or on its way there (not synced yet); `sources.py path` gives paths whose bytes are those of the name's
  row or this computer's record, and a path for each name whose file is only in the collection;
- no private file and no file from the project that isn't in is in the collection, nor a file that a record marked
  `stays` while the collection lacked it (§3.3, §4.3: such a file is never put there);
- no file in the collection's files/ folder was changed or removed, but by the test;
- while the project uses the collection, no file that is there is called lost, and no download is asked for a
  reference whose copy (§4.2) is there; while it doesn't, a file that the record puts there is never called lost.
At the end, every file is synced, the project is in, and `restore` brings back each file that is only in the collection.

lit is this checkout's, run in the test's own process (InProcess): the same code that `lit` starts, much sooner. The
seeds are fixed, so a sequence that fails can be run again: the failure names the seed and the steps.
KIT_RANDOM_SEEDS=<n> runs n more seeds, and KIT_RANDOM_SEED=<seed>,... runs those seeds again, on request."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

import check_bib
import source_collect
import source_collection
import source_files
import source_library
import source_refs
import sources
from build_fixture import git, init_repo, write
from kitlib import KitError
from shared_kit import LIT, Collection, clone
from source_library import Library, is_main
from sources_kit import ids, linked, names, pdf, project, put, run, sha, stop_at

SEEDS, PARTS, STEPS = 320, 8, 12
MORE = int(os.environ.get("KIT_RANDOM_SEEDS") or 0)            # a longer run, on request
AGAIN = [int(s) for s in os.environ.get("KIT_RANDOM_SEED", "").split(",") if s.strip()]      # seeds to run again
KEYS = ("smith2019", "roe2001", "act1998")


class InProcess:
    """`lit` for the kit's collection module, run in this process: as a new process would run it, with the folders, the
    host name and the clock that shared_kit.START gives the lit that it starts. `after`: a stop just after lit answered,
    before the kit reads the answer, when it says so for the command's arguments."""

    def __init__(self, coll: Collection, mp):
        mp.syspath_prepend(str(LIT / "scripts"))
        import lit_cli
        import lit_collection
        import lit_paths
        import lit_retrieval
        import lit_store
        self.cli, self.coll_mod, self.paths, self.retrieval, self.store = (lit_cli, lit_collection, lit_paths,
                                                                           lit_retrieval, lit_store)
        self.root, self.ahead, self.after = coll.root, dt.timedelta(0), None
        real = source_collect.now
        mp.setattr(source_collect, "now", lambda: real() + self.ahead)
        mp.setattr(source_collection, "run_lit", self.run_lit)

    def on(self, **by) -> None:
        """The clock of the kit and of lit moved on."""
        self.ahead += dt.timedelta(**by)

    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc) + self.ahead

    def run_lit(self, lit, args: list[str], text: str, wait: float, late: str) -> str:
        """What source_collection.run_lit does with the lit that it starts: lit's output, or KitError with lit's error
        output when it exits with another code than 0."""
        paths, coll_mod, store = self.paths, self.coll_mod, self.store
        was = paths.TEMPORARY, tempfile.gettempdir, coll_mod.hostname, store._now, sys.stdin
        now, ahead = store._now, self.ahead
        paths.TEMPORARY = (str(self.root / "shm"),)
        tempfile.gettempdir = lambda: str(self.root / "tmp")
        coll_mod.hostname = lambda: os.environ["TEST_LIT_HOST"]
        store._now = lambda: now() + ahead
        sys.stdin = io.StringIO(text)
        for kept in (self.retrieval._digests, coll_mod._told, store._warned):      # what lit keeps for one command
            kept.clear()
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = self.cli.main([str(a) for a in args])
        finally:
            paths.TEMPORARY, tempfile.gettempdir, coll_mod.hostname, store._now, sys.stdin = was
        assert "lit: crashed" not in err.getvalue(), f"lit {' '.join(map(str, args[:2]))}: {err.getvalue()}"
        if code:
            raise KitError("; ".join(err.getvalue().split("\n")).strip("; ") or f"lit exited {code}")
        sys.stderr.write(err.getvalue())
        if self.after and self.after(args):
            raise KeyboardInterrupt
        return out.getvalue()


class GitAnswers:
    """The answers of the kit's and lit's git calls, kept until the test changes a repository (clear). sources.py and
    lit's collection commands only read what git says (rev-parse, worktree list, check-ignore, the first commits, the
    time of lit.toml's last commit), and change no repository: each command gets the answers that git would give it
    then. Only for the time that git's processes take."""

    def __init__(self, mp):
        import lit_project
        self.kept: dict[tuple, str | None] = {}
        kit, lit = source_library.git, lit_project._git

        def kit_git(repo, *args, timeout=None, check=True, env=None):
            key = ("kit", str(repo), args, check)
            if key not in self.kept:
                self.kept[key] = kit(repo, *args, timeout=timeout, check=check, env=env)
            return self.kept[key]

        def lit_git(folder, *args):
            key = ("lit", str(folder), args)
            if key not in self.kept:
                self.kept[key] = lit(folder, *args)
            return self.kept[key]
        for owner in (source_library, sources):
            mp.setattr(owner, "git", kit_git)
        mp.setattr(lit_project, "_git", lit_git)

    def clear(self) -> None:
        self.kept.clear()


def shas_in(folder: Path) -> dict[Path, str]:
    return {f: sha(f.read_bytes()) for f in sorted(folder.rglob("*")) if f.is_file() and not f.is_symlink()}


class Sequence:
    """One seed's sequence. Computer a has the project's main checkout and a linked worktree, computer b a clone; both
    use one collection folder. `kept` has the SHA-256 of what the libraries have had, less what the test deleted."""

    def __init__(self, root: Path, seed: int, mp):
        self.r, self.mp, self.root = random.Random(seed), mp, root
        self.coll = Collection(root, mp)
        self.lit = InProcess(self.coll, mp)
        self.git = GitAnswers(mp)
        self.files, self.away = self.coll.folder / "files", root / "not-synced"
        self.away.mkdir()
        self.a = project(root / "a")
        write(self.a / "notes" / "lit" / ".gitattributes", "sources.csv merge=union\n")
        self.declared = "in"
        self.commit_toml(self.a, "in")
        self.docs = [put(root / "down" / f"{n}.pdf", pdf(f"Document {n}")) for n in range(6)]
        self.done: list[str] = []
        self.steps, self.stop, self.at = 0, "", "a"
        for doc, key in zip(self.r.sample(self.docs, 2), self.r.sample(KEYS, 2)):        # as before the collection
            self.as_before(self.a, doc, "--key", key)
        self.wt = linked(self.a)
        self.b = clone(self.a, root / "b" / "proj")
        self.other = root / "other"                                  # a project that isn't in the collection
        write(self.other / "lit.toml", 'collection = "out"\n')
        self.privates = [put(root / "mine" / f"{n}.pdf", pdf(f"Private notes {n}")) for n in range(2)]
        self.foreign = [put(self.other / "papers" / f"{n}.pdf", pdf(f"A paper of another project {n}"))
                        for n in range(2)]
        init_repo(self.other)
        self.never_in = {sha(f.read_bytes()) for f in (*self.privates, *self.foreign)}
        self.kept: set[str] = set()
        self.marked: set[str] = set()             # bytes that a record marked `stays` while the collection lacked them
        self.snap = self.collection_files()

    # -- where things are --------------------------------------------------------------------------------------------
    def main(self, computer: str | None = None) -> Path:
        return self.a if (computer or self.at) == "a" else self.b

    def checkouts(self) -> tuple[Path, ...]:
        return (self.a, self.wt) if self.at == "a" else (self.b,)

    def computer(self, name: str) -> None:
        self.at = name
        self.coll.computer(f"host-{name}")

    def collection_files(self) -> dict[str, tuple[bytes, int]]:
        return {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in sorted(self.files.glob("*")) if f.is_file()} \
            if self.files.is_dir() else {}

    def present(self) -> set[str]:
        """The SHA-256 of every stored file: in the libraries' folders, the worktree's own, the collection, or on its
        way there."""
        out = set(self.away_files().values())
        for p in (self.a, self.wt, self.b):
            out |= set(shas_in(p / "notes" / "lit" / "pdfs").values()) | set(shas_in(p / "notes" / "lit" /
                                                                                       "sources").values())
        return out | {sha(b) for b, _ in self.collection_files().values()}

    def away_files(self) -> dict[Path, str]:
        return {f: f.name.split(".")[0] for f in sorted(self.away.iterdir())}

    def say(self, text: str) -> None:
        """A step, numbered, with the computer that it is on; a stop that waits for it goes on its line."""
        self.steps += 1
        self.done.append(f"{self.steps:2}. [{self.at}] {text}{self.stop}")
        self.stop = ""

    def rel(self, path: Path) -> str:
        return str(path.relative_to(self.root)) if path.is_relative_to(self.root) else str(path)

    def sources(self, checkout: Path, *args) -> int:
        """A command of sources.py; its exit and the first line of its errors go in the steps."""
        self.say(f"{self.rel(checkout)}: sources.py " + " ".join(self.rel(a) if isinstance(a, Path) else a
                                                                  for a in args))
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = run(checkout, *args)
        finally:
            first = next(iter(err.getvalue().splitlines()), "")
            if "code" in locals():
                self.done.append(f"    -> {code}" + (f": {first[:150]}" if first else ""))
        return code

    # -- the steps ---------------------------------------------------------------------------------------------------
    def target(self) -> list[str]:
        return self.r.choice((["--key", self.r.choice(KEYS)], ["--key", self.r.choice(KEYS), "--part", "appendix"],
                              ["--name", self.r.choice(("report", "Report", "law"))]))

    def add(self, checkout: Path) -> None:
        """Today's add, also of a name whose file is only in the collection, or of a file in the collection's folder."""
        lit = self.main() / "notes" / "lit"
        stored = [lit / n for n in names(self.main())] + [lit / n for n, _ in ids(checkout)]
        there = sorted(self.files.glob("*")) if self.r.random() < 0.15 and self.files.is_dir() else []
        target = self.target()
        extra = ["--replace"] if target[0] == "--key" and self.r.random() < 0.5 else []
        self.sources(checkout, "add", self.r.choice([*self.docs, *stored, *there]), *target, *extra)

    def as_before(self, checkout: Path, *args) -> int:
        """An add as before the project used the collection: its file is in the project's folder."""
        self.coll.set(None)
        self.stop = "   [as before the collection]" + self.stop
        try:
            return self.sources(checkout, "add", *args)
        finally:
            self.coll.set(self.coll.folder)

    def add_here(self, checkout: Path) -> None:
        self.as_before(checkout, self.r.choice(self.docs), *self.target())

    def private(self, checkout: Path) -> None:
        target = self.r.choice((["--name", "notes"], ["--key", self.r.choice(KEYS)]))
        self.sources(checkout, "add", self.r.choice(self.privates), "--private", *target)

    def from_other(self, checkout: Path) -> None:
        """A file whose real path is in a project that isn't in the collection."""
        self.sources(checkout, "add", self.r.choice(self.foreign), *self.target())

    def download(self, checkout: Path) -> None:
        """A file saved straight into a library folder, sometimes a worktree's own."""
        base = checkout / "notes" / "lit" / self.r.choice(("sources", "pdfs"))
        doc, to = self.r.choice(self.docs), base / f"new{self.r.randint(1, 3)}.pdf"
        if not to.exists():
            self.say(f"saved {self.rel(doc)} as {self.rel(to)}")
            put(to, doc.read_bytes())

    def by_hand(self, checkout: Path) -> None:
        """The user renames a file of the main checkout's folders, or deletes it."""
        lit = self.main() / "notes" / "lit"
        mine = names(self.main())
        if not mine:
            return
        one = self.r.choice(mine)
        if self.r.random() < 0.5:
            to = one.replace(".pdf", f"-{self.r.randint(1, 99)}x.pdf")
            self.say(f"renamed {one} to {to}")
            os.rename(lit / one, lit / to)
            return
        self.say(f"deleted {self.rel(lit / one)}")
        gone = sha((lit / one).read_bytes())
        (lit / one).unlink()
        self.forget(gone)

    def main_mostly(self, checkout: Path) -> Path:
        """collect and restore work in the main checkout: there mostly, in the worktree now and then."""
        return checkout if self.r.random() < 0.15 else self.main()

    def collect(self, checkout: Path) -> None:
        self.sources(self.main_mostly(checkout), "collect")

    def delete(self, checkout: Path) -> None:
        if self.r.random() < 0.8:
            days = self.r.choice((1, 2, 3))
            self.say(f"the clock moved on {days} days")
            self.lit.on(days=days)
        self.sources(self.main_mostly(checkout), "collect", "--delete", "--yes")

    def restore(self, checkout: Path) -> None:
        self.sources(self.main_mostly(checkout), "restore", *(["--all"] if self.r.random() < 0.4 else []))

    def late(self, checkout: Path) -> None:
        """A file of the collection isn't synced to this folder (yet): it is somewhere else meanwhile."""
        here = sorted(self.files.glob("*"), key=lambda f: f.stat().st_mtime_ns) if self.files.is_dir() else []
        if here:
            one = here[-1] if self.r.random() < 0.5 else self.r.choice(here)              # the newest, often
            self.say(f"{one.name[:12]} not synced here yet")
            shutil.move(one, self.away / one.name)
            self.snap.pop(one.name, None)

    def arrive(self, checkout: Path | None = None) -> None:
        """Files that weren't synced here arrive. One whose name is taken now has the same bytes there."""
        for f in self.away_files():
            if checkout is not None and self.r.random() < 0.5:
                continue
            self.say(f"{f.name[:12]} synced here")
            if (self.files / f.name).exists():
                f.unlink()
            else:
                shutil.move(f, self.files / f.name)

    def gone(self, checkout: Path) -> None:
        """A file goes from the collection: someone deleted it there."""
        here = sorted(self.files.glob("*")) if self.files.is_dir() else []
        if here:
            one = self.r.choice(here)
            self.say(f"{one.name[:12]} deleted from the collection")
            one.unlink()
            self.snap.pop(one.name, None)
            self.forget(one.name.split(".")[0])

    def forget(self, gone: str) -> None:
        """Bytes that the test deleted, unless they are somewhere still."""
        if gone not in self.present():
            self.kept.discard(gone)

    def sync(self, checkout: Path) -> None:
        """One computer's commits merged into the other's: the index's rows, and lit.toml."""
        here, there = (self.a, self.b) if self.r.random() < 0.5 else (self.b, self.a)
        self.say(f"{self.rel(here)}'s commits merged into {self.rel(there)}")
        self.merge(here, there)

    def merge(self, here: Path, there: Path) -> None:
        self.git.clear()
        for p in (here, there):
            git(p, "add", "-A")
            git(p, "commit", "-q", "--allow-empty", "-m", "sync")
        git(there, "pull", "-q", "--no-rebase", "--no-edit", str(here), "main")

    def switch(self, checkout: Path) -> None:
        self.say("now on computer " + ("b" if self.at == "a" else "a"))
        self.computer("b" if self.at == "a" else "a")

    def trouble(self, checkout: Path) -> None:
        """One command while the collection can't be used here: its folder isn't there, lit is too old or isn't found,
        or no collection is set."""
        how = self.r.choice(("unreachable", "old lit", "no lit", "unset"))
        self.say(f"for one command: {how}")
        folder, home = self.coll.folder, os.environ["LIT_HOME"]
        if how == "unreachable":
            folder.rename(folder.with_name("unmounted"))
        elif how == "old lit":
            self.coll.version("0.7.4")
        elif how == "no lit":
            self.mp.setenv("LIT_HOME", str(self.root / "nowhere"))
        else:
            self.coll.set(None)
        try:
            self.r.choice((self.add, self.add_here, self.private, self.collect, self.delete, self.restore,
                           lambda c: self.sources(c, "index"), lambda c: self.sources(c, "check"),
                           lambda c: self.sources(c, "path")))(checkout)
        finally:
            if how == "unreachable":
                folder.with_name("unmounted").rename(folder)
            self.coll.version("0.8.0")
            self.mp.setenv("LIT_HOME", home)
            self.coll.set(folder)

    def out_in(self, checkout: Path) -> None:
        """The project goes out of the collection, or comes back in: lit.toml committed on computer a."""
        self.declared = "out" if self.declared == "in" else "in"
        self.say(f"lit.toml committed: {self.declared}")
        self.commit_toml(self.a, self.declared)

    def commit_toml(self, p: Path, what: str) -> None:
        """lit.toml committed at lit's time, a moment after its last event."""
        write(p / "lit.toml", f'collection = "{what}"\n')
        when = (self.lit.now() + dt.timedelta(seconds=2)).isoformat(timespec="seconds")
        for var in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
            self.mp.setenv(var, when)
        self.git.clear()
        git(p, "add", "lit.toml")
        git(p, "commit", "-q", "-m", f"lit.toml: {what}")
        for var in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
            self.mp.delenv(var)

    STEPS = (("add", 5), ("add_here", 2), ("download", 2), ("by_hand", 2), ("index", 2), ("check", 1), ("none", 1),
             ("collect", 2), ("delete", 3), ("restore", 1), ("private", 1), ("from_other", 1), ("late", 1),
             ("arrive", 1), ("gone", 1), ("sync", 2), ("switch", 2), ("out_in", 1), ("trouble", 1), ("needs", 1),
             ("check_collection", 1))

    def stops(self) -> list:
        import lit_collection
        return [(Library, "put"), (Library, "_claim"), (Library, "log"), (Library, "set_row"), (Library, "keep"),
                (source_library, "atomic_write"), (source_collect, "_delete"), (source_collection, "put_many"),
                (source_collection, "restore"), (lit_collection.Collection, "store"),
                (lit_collection.Collection, "append"), "after lit"]

    def step(self) -> None:
        name = self.r.choice([n for n, w in self.STEPS for _ in range(w)])
        checkout = self.r.choice(self.checkouts())
        what = {"index": lambda c: self.sources(c, "index"), "check": lambda c: self.sources(c, "check"),
                "none": lambda c: self.sources(c, "none", self.r.choice(KEYS), "--why", "x"),
                "needs": lambda c: self.sources(c, "needs"),
                "check_collection": lambda c: self.sources(c, "check", "--collection")}.get(name) or \
            getattr(self, name)
        restore, stop = None, None
        if name not in ("late", "arrive", "gone", "sync", "switch", "out_in", "download", "by_hand") \
                and self.r.random() < 0.3:
            calls, nth = [], self.r.randint(1, 3)
            stop = self.r.choice(self.stops())
            when = lambda *a, **k: calls.append(1) or len(calls) == nth  # noqa: E731
            if stop == "after lit":
                self.lit.after = when
            else:
                restore = stop_at(self.mp, *stop, when=when)
            self.stop = f"   [a stop at {stop if isinstance(stop, str) else stop[1]}, call {nth}]"
        try:
            what(checkout)
        except KeyboardInterrupt:
            self.done.append("    -> stopped there")
        finally:
            self.lit.after, self.stop = None, ""
            if restore:
                restore()

    # -- the checks --------------------------------------------------------------------------------------------------
    def check(self) -> None:
        now = self.present()
        assert self.kept <= now, f"stored bytes are gone: {sorted(s[:12] for s in self.kept - now)}"
        self.kept |= now
        for doc in (*self.docs, *self.privates, *self.foreign):
            assert doc.is_file(), f"an original is gone: {doc}"
        files = self.collection_files()
        changed = sorted(n[:12] for n, v in self.snap.items() if files.get(n) != v)
        assert not changed, f"files of the collection changed or removed: {changed}"
        self.snap = files
        inside = {n.split(".")[0] for n in files} | set(self.away_files().values())
        assert not inside & self.never_in, f"a private file, or one from a project that isn't in, is in the " \
                                           f"collection: {sorted(s[:12] for s in inside & self.never_in)}"
        for p in (self.a, self.b):                                      # marked while the collection lacked it
            lib = Library(p)
            lib.read_record()
            self.marked |= lib.record.stays - inside
            assert not inside & self.marked, f"a file that {self.rel(p)}'s record marked `stays` is in the " \
                                             f"collection since: {sorted(s[:12] for s in inside & self.marked)}"
        for name, data in files.items():
            assert sha(data[0]) == name.split(".")[0], f"{name}: bytes that aren't its name's"
        was = self.at
        try:
            for computer in ("a", "b"):
                self.computer(computer)
                try:
                    self.reads(self.main(computer))
                except AssertionError as e:
                    raise AssertionError(f"on computer {computer}: {e}") from None
        finally:
            self.computer(was)

    def reads(self, p: Path) -> None:
        """What a computer's main checkout reads: `path`, and the lost files and the references to download. The
        reading is `path`'s own (sources.paths), with lit's answer that it asked for: lit is asked only when a file of
        the rows or the record isn't in the folders, so without an answer no file can be lost or wanted."""
        lib, out = Library(p), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            assert sources.paths(lib, []) == 0, "path failed"
        shelf = source_refs.Shelf(lib)
        uses = lib.shared.state == source_collection.IN
        here = {n.split(".")[0] for n in self.collection_files()}
        named: dict[str, set[str]] = {}
        for n, s in (*ids(p), *lib.record.own, *lib.record.storing):
            named.setdefault(n, set()).add(s)
        given = [tuple(line.split(": ", 1)) for line in out.getvalue().splitlines()]
        for name, said in given:
            if not said.startswith("/"):
                continue
            at = Path(said)
            assert at.is_file(), f"path gives {name} as {said}, which is no file"
            got = sha(at.read_bytes())
            if at.is_relative_to(self.files):
                assert got in named.get(name, ()), f"path gives {name} as a file of the collection with other bytes " \
                                                   f"({got[:12]}) than its rows and record ({named.get(name)})"
            else:
                assert at == lib.lit / name or got in named.get(name, ()), f"path gives {name} as {said}"
        storing = {n for n, _ in lib.record.storing}
        folders = set(shas_in(lib.lit / "pdfs").values()) | set(shas_in(lib.lit / "sources").values())
        for name, shas in named.items() if uses else ():                # a file only in the collection (§4.2)
            if len(shas) == 1 and shas <= here - folders and not (lib.lit / name).exists() and name not in storing:
                said = [w for n, w in given if n == name] or [self.path_of(p, name)]     # one whose bytes are in the
                at = next((Path(w) for w in said if w.startswith("/")), None)            # folders under another name
                assert at and sha(at.read_bytes()) in shas, f"{name} is in the collection, and path says {said}"
        if not uses:                                                    # unchecked, never lost (§4.2)
            lost = sorted(n for it in shelf.lost if (n := it[0]) and (lib.record.own.get(it) or {}).get("collected"))
            assert not lost, f"check calls files lost that are only in the collection, while the project is " \
                             f"{lib.shared.state or 'not asked about'}: {lost}"
            return
        lost = sorted(n for n, s in shelf.lost if s in here)
        assert not lost, f"check calls files lost that are in the collection: {lost}"
        for key in KEYS:                                                # the key's copy by §4.2: of its files,
            if shelf.copy(key).wanted:                                  # the one whose highest --old-<n> is lowest,
                have = sorted(n for n, s in lib.pairs() if s in here and lib.known(n, s).get("key") == key  # and not a
                              and is_main(n, key) and shelf.current(s, key)     # row whose file this computer renamed
                              and (n, s) not in lib.record.replaced)            # or replaced (a worktree's, say)
                assert not have, f"needs asks for {key}, whose file is in the collection: {have}"

    @staticmethod
    def path_of(p: Path, name: str) -> str:
        """What `sources.py path <name>` says of one name."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            run(p, "path", name)
        return out.getvalue().strip().split(": ", 1)[-1]

    def settle(self) -> None:
        """Every file synced, the project in again on both computers, then `restore` on each: each file of a
        computer's record that is only in the collection is in its folder again, with the same bytes."""
        self.arrive()
        self.computer("a")
        if self.declared == "out":
            self.out_in(self.a)
        self.say("a's commits merged into b")
        self.merge(self.a, self.b)
        self.check()
        for computer in ("a", "b"):
            self.computer(computer)
            p = self.main()
            lib = Library(p)
            lib.read_record()
            here = {f.name.split(".")[0] for f in self.files.glob("*")} if self.files.is_dir() else set()
            back: dict[str, set[str]] = {}
            for (n, s), x in lib.record.own.items():
                if x.get("collected") and s in here and not (lib.lit / n).exists():
                    back.setdefault(n, set()).add(s)
            self.sources(p, "restore")
            for name, shas in back.items():
                path = lib.lit / name
                assert len(shas) > 1 or path.is_file() and sha(path.read_bytes()) in shas, \
                    f"{computer}: restore didn't bring {name} back"
            self.check()


def play(tmp_path: Path, monkeypatch, seed: int) -> int:
    """One seed's sequence; the number of its steps, the test's own among them."""
    root = tmp_path / str(seed)
    root.mkdir()
    with monkeypatch.context() as mp:
        mp.setattr(source_files, "have", lambda tool: False)           # no title check: any document is any key's
        mp.setattr(check_bib, "kpsewhich", lambda name: None)          # only for the time they take
        mp.setattr(source_library.os, "fsync", lambda fd: None)
        mp.setattr(source_collection, "extract", lambda sha: "")       # a stored file's text: no file changes
        mp.setenv("LANGUAGE", "C")                                     # argparse's messages: no translation looked for
        s = Sequence(root, seed, mp)
        try:
            for _ in range(STEPS):
                s.step()
                s.check()
            s.settle()
        except Exception as e:
            steps = "\n".join(s.done)
            raise AssertionError(f"seed {seed} (in {root}): {type(e).__name__}: {e}\nsteps:\n{steps}") from e
    shutil.rmtree(root, ignore_errors=True)                          # a failed seed's folder stays, to look at
    return s.steps


@pytest.mark.parametrize("part", range(PARTS))
def test_any_sequence_with_a_collection_keeps_every_file(tmp_path, monkeypatch, part):
    for seed in range(part * SEEDS // PARTS, (part + 1) * SEEDS // PARTS):
        play(tmp_path, monkeypatch, seed)


@pytest.mark.skipif(not MORE and not AGAIN, reason="on request: KIT_RANDOM_SEEDS=<n> runs n more seeds, and "
                                                   "KIT_RANDOM_SEED=<seed>,... runs those seeds again")
def test_more_sequences_on_request(tmp_path, monkeypatch):
    """Every seed is run, and each one that fails is named at the end."""
    failed = []
    for seed in [*AGAIN, *range(100_000, 100_000 + MORE)]:
        try:
            play(tmp_path, monkeypatch, seed)
        except AssertionError as e:
            failed.append(str(e))
    assert not failed, f"{len(failed)} seeds failed:\n\n" + "\n\n".join(failed)
