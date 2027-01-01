"""For the tests of the source library with lit's collection (collection wiring spec §4, §8): a scratch collection, the
lit of this checkout, and what `collect --delete` leaves behind. Invented files only."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import source_collect
import source_collection
from build_fixture import git, write
from source_library import Library
from sources_kit import pdf, put, run, sha

LIT = Path(source_collection.__file__).resolve().parents[2] / "lit"
START = """import os, sys, tempfile
sys.path.insert(0, {scripts!r})
import lit_collection, lit_paths
lit_paths.TEMPORARY = ({root!r} + "/shm",)          # the tests' folders are in /tmp, where lit keeps no collection
tempfile.gettempdir = lambda: {root!r} + "/tmp"
lit_collection.hostname = lambda: os.environ["TEST_LIT_HOST"]
if os.environ.get("TEST_LIT_AHEAD"):                # lit's clock, which a test moves on (Clock)
    import datetime, lit_store
    _now = lit_store._now
    lit_store._now = lambda: _now() + datetime.timedelta(seconds=float(os.environ["TEST_LIT_AHEAD"]))
import lit_cli
raise SystemExit(lit_cli.main(sys.argv[1:]))
"""


RUN = """import json, sys
from pathlib import Path
sys.path[:0] = [{scripts!r}, {tests!r}]
import lit_fake, screen_kit
run = lit_fake.make_run(Path(sys.argv[1]) / "notes" / "lit" / "searches")
screen_kit.add(run, range(1, 3))
screen_kit.file(run, 1, data=Path(sys.argv[2]).read_bytes())
"""
PAPER = pdf("Invented widget study number 1 in small towns", "Jane Doe and Rob Roe1", "Town Studies, 2019",
            "doi:10.5555/w.1")                     # the paper W0001 of the run that Collection.run makes


class Collection:
    """A collection in a scratch folder, set in lit's settings, and a lit that is this checkout's, called 0.8.0. Each
    start of lit is a line in `calls`."""

    def __init__(self, root: Path, monkeypatch, version: str = "0.8.0"):
        self.root, self.patch = root, monkeypatch
        self.folder = root / "Dropbox" / "lit-collection"
        self.folder.mkdir(parents=True)
        self.home, self.log = root / "lit-copy", root / "lit-calls.txt"
        write(self.home / "start.py", START.format(scripts=str(LIT / "scripts"), root=str(root)))
        self.launcher(f'exec "${{LIT_PYTHON:-python3}}" -I "{self.home}/start.py" "$@"')
        self.version(version)
        monkeypatch.setenv("LIT_HOME", str(self.home))
        self.set(self.folder)
        self.computer("host-a")

    def launcher(self, body: str) -> None:
        """What `lit` does: the real lit, or an answer made up by a test."""
        path = write(self.home / "bin" / "lit", f'#!/bin/sh\necho "$@" >> "{self.log}"\n{body}\n')
        path.chmod(0o755)

    def answers(self, text: str, code: int = 0, err: str = "") -> None:
        self.launcher(f"cat > /dev/null\ncat <<'END'\n{text}\nEND\n" + (f"echo '{err}' >&2\n" if err else "")
                      + f"exit {code}")

    def version(self, text: str) -> None:
        write(self.home / ".claude-plugin" / "plugin.json", json.dumps({"name": "lit", "version": text}))

    def set(self, folder: Path | None) -> None:
        settings = Path(os.environ["LIT_CONFIG_DIR"]) / "settings.toml"
        write(settings, f'collection = "{folder}"\n' if folder else "")

    @property
    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.is_file() else []

    def started(self, *command) -> int:
        """How often a command of the kit starts lit, its exit aside. `command`: the project, then the command."""
        before = len(self.calls)
        run(*command)
        return len(self.calls) - before

    def lit(self, *args, text: str = "") -> str:
        done = subprocess.run([str(self.home / "bin" / "lit"), *map(str, args)], input=text, capture_output=True,
                              text=True, env={**os.environ, "LIT_PYTHON": sys.executable})
        assert done.returncode == 0, done.stderr
        return done.stdout

    def path(self, data: bytes, ext: str = "pdf") -> Path:
        return self.folder / "files" / f"{sha(data)}.{ext}"

    def put(self, p: Path, *names: str) -> None:
        """Files of a library stored in the collection, as `lit collection put` stores them; the library's copies
        stay."""
        lit = p / "notes" / "lit"
        lines = [json.dumps({"sha256": sha((lit / n).read_bytes()), "name": f"notes/lit/{n}", "path": str(lit / n)})
                 for n in names]
        out = json.loads(self.lit("collection", "put", "--stdin", "--project-dir", p, "--json", text="\n".join(lines)))
        assert not any(f["refused"] for f in out["files"].values()), out

    def run(self, p: Path, data: bytes, keep: bool = False) -> Path:
        """A lit run of the project, with two papers, whose W0001 has a file: these bytes, only in the collection; with
        `keep`, in the run's pdfs/ too, as before the project used the collection."""
        make = write(self.root / "make-run.py", RUN.format(scripts=str(LIT / "scripts"), tests=str(LIT / "tests")))
        done = subprocess.run([sys.executable, str(make), str(p), str(put(self.root / "w1.pdf", data))],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        [run] = [d.parent for d in (p / "notes" / "lit" / "searches").glob("*/plan.md")]
        self.lit("collection", "sync", run)
        assert self.path(data).is_file()
        for old in (run / "pdfs").glob("W0001*") if not keep else ():
            old.unlink()
        return run

    def events(self) -> list[dict]:
        """The `file` events of every computer, in the order of their files."""
        lines = [json.loads(x) for f in sorted((self.folder / "index").glob("c-*.jsonl")) for x in f.open()]
        return [e for e in lines if e.get("kind") == "file"]

    def move(self, p: Path, *names: str) -> None:
        """Files of a library in the collection only: where `add` stored them, or put there now, the record's lines with
        `collected`, and the copies in the project's folders deleted."""
        lib = Library(p)
        with lib.writing():
            here = [n for n in names if (lib.lit / n).is_file()]
            assert all(lib.apart(n) for n in names if n not in here), names
        self.put(p, *here)
        with lib.writing():
            for n in here:
                lib.log(lib.known(n, sha((lib.lit / n).read_bytes())), collected=True)
                (lib.lit / n).unlink()

    def computer(self, name: str) -> None:
        """Act as another computer from here on: lit's state and its host name are its own."""
        self.patch.setenv("LIT_STATE_DIR", str(self.root / name / "state"))
        self.patch.setenv("LIT_CACHE_DIR", str(self.root / name / "cache"))
        self.patch.setenv("TEST_LIT_HOST", name)

    def later(self, data: bytes, ext: str = "pdf") -> Path:
        """A file of the collection that isn't synced here yet; where it is meanwhile."""
        away = self.root / "not-synced" / self.path(data, ext).name
        away.parent.mkdir(exist_ok=True)
        self.path(data, ext).rename(away)
        return away

    def snapshot(self) -> dict:
        """Every file of the collection: its bytes and its time."""
        return {p.relative_to(self.folder).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in sorted(self.folder.rglob("*")) if p.is_file()}


class Clock:
    """The time of the kit's deletion (source_collect.now) and of lit, which a test moves on."""

    def __init__(self, monkeypatch):
        self.ahead, self.patch, real = timedelta(0), monkeypatch, source_collect.now
        monkeypatch.setattr(source_collect, "now", lambda: real() + self.ahead)

    def on(self, **by) -> None:
        self.ahead += timedelta(**by)
        self.patch.setenv("TEST_LIT_AHEAD", str(self.ahead.total_seconds()))


def declared_out(root: Path, monkeypatch) -> Collection:
    """The switch of collection wiring spec §8.1, which conftest turns on with KIT_TEST_COLLECTION_OUT: a collection set
    in a scratch folder, and a lit that the kit's collection module finds and reads as 0.8.0. build_fixture.init_repo
    then commits a lit.toml that declares each repository out. Only the kit's collection module finds this lit, and
    only this lit has the collection in its settings: a test of how the kit finds lit, or of a lit of its own (the
    lookup's), finds what it finds without the switch, and that lit would refuse a collection in a temporary folder."""
    coll = Collection(root, monkeypatch)
    settings, own = Path(os.environ["LIT_CONFIG_DIR"]) / "settings.toml", root / "lit-config"
    write(own / "settings.toml", settings.read_text())
    settings.unlink()
    coll.launcher(f'LIT_CONFIG_DIR="{own}" exec "${{LIT_PYTHON:-python3}}" -I "{coll.home}/start.py" "$@"')
    monkeypatch.delenv("LIT_HOME")
    monkeypatch.setattr(source_collection, "find_lit", lambda: coll.home)
    return coll


def declare(p: Path, what: str = "in") -> None:
    write(p / "lit.toml", f'collection = "{what}"\n')
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", f"lit.toml: {what}")


def clone(p: Path, to: Path) -> Path:
    """The project on another computer: its commits, and the manuscript, which git doesn't have."""
    git(p, "add", "-A")
    git(p, "commit", "-q", "--allow-empty", "-m", "for the other computer")
    to.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", str(p), str(to)], check=True)
    if (p / "paper").is_dir() and not (to / "paper").exists():
        shutil.copytree(p / "paper", to / "paper")
    return to


def add(p: Path, data: bytes, *args, name: str = "given.pdf") -> int:
    """`sources.py add` of a new file with these bytes."""
    return run(p, "add", put(p.parent / "given" / name, data), *args)


def add_here(p: Path, data: bytes, *args, name: str = "given.pdf") -> int:
    """`add` of a new file as before the project used the collection: its copy is in the project's folder."""
    settings = Path(os.environ["LIT_CONFIG_DIR"]) / "settings.toml"
    was = settings.read_text()
    settings.write_text("")
    try:
        return add(p, data, *args, name=name)
    finally:
        settings.write_text(was)
