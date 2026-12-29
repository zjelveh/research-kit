"""The two copies of a project that cleanup.py rerun makes, with the old code and the new, and the sandbox their scripts
run in (cleanup spec §3.4). A copy is mounted at the project's own path, with the rest of the disk read-only (bwrap,
Linux), so a script can change the copy and nothing else."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from code_scan import git_names  # noqa: E402
from kitlib import KitError, git  # noqa: E402
from release_check import SPARE, stop_group  # noqa: E402
from scaffold import require_toplevel  # noqa: E402

LARGE = 5 * 1000 * 1000                                         # literal: bytes; a larger file is a link
SKIPPED = {".git", "node_modules", "__pycache__"}               # folders a copy lacks, wherever they are: compiled
                                                                # Python of the old code could run as the new
LEFT_OUT = {"state/checks", ".claude/worktrees"}                # and those at these paths
OWN = (".venv", "renv/library")                                 # the project's own, read-only
NAMES = "/run/systemd/resolve"                                  # where a host's name is looked up, for --network
LINK, PROGRAM = "120000", "100755"                              # git's modes for a link and an executable file


# --- what changed ----------------------------------------------------------------------------------------------------

CODE = (".R", ".r", ".py", ".sh", ".Rmd", ".qmd", ".ipynb", ".stan", ".cpp", ".c", ".jl", ".do", ".sql")


def changes(project: Path, base: str) -> list[tuple[str | None, str | None]]:
    """(old path, new path) for each file the working tree changes against `base`: None where a side lacks it. A code
    file git doesn't track yet can be the new name of one that is gone."""
    untracked = [f for f in git_names(project, "ls-files", "--others", "--exclude-standard", "-z")
                 if (project / f).is_file()]
    code = [f for f in untracked if f.endswith(CODE)]
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp, "index"))}      # a copy, so the user's isn't touched
        index = Path(git(project, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
        if index.is_file():
            # With its time: git reads a file again when it changed in the second the index was written.
            shutil.copy2(index, env["GIT_INDEX_FILE"])
        if code:
            git(project, "add", "--intent-to-add", "--", *code, env=env)
        listed = git(project, "diff", "--name-status", "--no-ext-diff", "-M", "-z", base, env=env)
    fields, out, i = [f for f in listed.split("\0") if f], [], 0
    while i < len(fields):
        kind = fields[i][0]
        paths = fields[i + 1:i + 3] if kind in "RC" else fields[i + 1:i + 2]
        i += 1 + len(paths)
        out.append((None if kind in "AC" else paths[0], None if kind == "D" else paths[-1]))
    return out + [(None, f) for f in untracked if not f.endswith(CODE)]


def relative(project: Path, names: list[str]) -> list[str]:
    """Paths as the project's files are named: given from the project's top folder, or from the working folder. A link
    in the project counts as in it."""
    out = []
    for name in names:
        path = Path(name)
        here = Path.cwd() / path
        full = here if here.exists() and not (project / path).exists() else project / path
        for one, top in ((Path(os.path.abspath(full)), Path(os.path.abspath(project))),
                         (full.resolve(), project.resolve())):
            if top == one or top in one.parents:
                out.append(PurePosixPath(one.relative_to(top)).as_posix())
                break
        else:
            raise KitError(f"{name} is outside the project")
    return out


@dataclass
class Change:
    """The working tree against the base commit."""
    base: str
    files: list[tuple[str | None, str | None]]                  # (old path, new path)
    in_base: dict[str, str]                                     # the base commit's files -> git's mode

    def touched(self) -> set[str]:
        return {f for pair in self.files for f in pair if f}


def change(project: Path, base: str) -> Change:
    require_toplevel(project)
    in_base = {}
    for entry in git_names(project, "ls-tree", "-r", "-z", base):
        info, f = entry.split("\t", 1)
        mode, kind, _ = info.split(" ")
        if kind == "blob":
            in_base[f] = mode
    return Change(base, [(a, b) for a, b in changes(project, base) if a in in_base or b], in_base)


# --- the two copies --------------------------------------------------------------------------------------------------

def own(f: str) -> bool:
    """A file of the project's environment, which both copies use where it is."""
    return any(f == d or f.startswith(d + "/") for d in OWN)


@dataclass
class Copy:
    """One of the two copies: `before` (the base commit's code) or `after` (the working tree's)."""
    name: str
    root: Path
    sources: dict[str, str] = field(default_factory=dict)       # each file's source: base or disk
    folders: set[str] = field(default_factory=set)
    written: dict[str, Path | None] = field(default_factory=dict)       # what the scripts wrote: file -> its result
    printed: dict[str, bytes] = field(default_factory=dict)     # script -> its output
    wrote: dict[str, set[str]] = field(default_factory=dict)    # script -> the files it wrote or removed

class Copies:
    def __init__(self, project: Path, work: Path, ch: Change, tests: set[str], whole: list[str], written) -> None:
        """tests: scripts that aren't the paper's, to run with the old code and the new; whole: files and folders to
        copy whatever their size, or that are links; written: whether the code map says a script writes a file."""
        self.project, self.work, self.ch = project, work, ch
        self.whole, self.written = whole, written
        self.original = work / "original"                       # where the project is mounted, for the links
        self.before, self.after = (Copy(n, work / n) for n in ("before", "after"))
        self.links: set[str] = set()                            # large files, which are links in the copies
        self.repositories: list[str] = []                       # those inside the project
        self.sizes, self.folders = self._walk()
        for f in tests:
            self.sizes.setdefault(f, (project / f).stat().st_size)
        files, renamed = self.sizes.keys(), {a for a, b in ch.files if a and a != b}
        changed = {b for a, b in ch.files if b}
        new = {f for f in changed | tests if f not in ch.in_base and f in files}
        only_new = {f for f in new if f.endswith(CODE) and f not in tests}
        self.both = sorted(new - only_new)                      # files the base lacks, put in both copies
        for f in ch.in_base:
            if own(f) or SKIPPED & set(f.split("/")) or f in self.linked:
                continue
            self.before.sources[f] = "base"
            if f not in renamed and f not in changed:
                self.after.sources[f] = "base"
        for f in files:
            if f not in ch.in_base and f not in only_new:
                self.before.sources[f] = "disk"
            if f not in ch.in_base or f in changed:
                self.after.sources[f] = "disk"

    def _walk(self) -> tuple[dict[str, int], set[str]]:
        """The project's files with their sizes, and its folders. A link to a folder is a file here, unless it is to be
        copied whole."""
        files, folders, todo = {}, set(), [""]
        self.linked: set[str] = set()
        while todo:
            here = todo.pop()
            for entry in os.scandir(self.project / here):
                f = f"{here}/{entry.name}" if here else entry.name
                if entry.name == ".git" and here:
                    self.repositories.append(here)
                if entry.name in SKIPPED or f in LEFT_OUT or f in OWN:
                    continue
                if entry.is_symlink() and f in self.whole:
                    self.linked.add(f)
                if entry.is_dir(follow_symlinks=f in self.linked):
                    folders.add(f)
                    todo.append(f)
                elif entry.is_symlink() and f not in self.linked:
                    files[f] = 0
                elif entry.is_file():
                    files[f] = entry.stat().st_size
        return files, folders

    def large(self, f: str) -> bool:
        """Whether a file from the disk is a link in the copies."""
        if self.sizes.get(f, 0) <= LARGE:
            return False
        return not any(f == w or f.startswith(w + "/") for w in self.whole) and not self.written(f)

    def build(self) -> None:
        disk = {f for c in (self.before, self.after) for f, s in c.sources.items() if s == "disk"}
        self.links = {f for f in disk if self.large(f)}
        need = 2 * sum(self.sizes[f] for f in disk - self.links) + SPARE
        free = shutil.disk_usage(self.work).free
        if free < need:
            raise KitError(f"{self.work.parent} has {free / 1e9:.1f} GB free, and the two copies need about "
                           f"{need / 1e9:.1f} GB: free space, or set TMPDIR to a folder elsewhere")
        self.original.mkdir()
        index = {**os.environ, "GIT_INDEX_FILE": str(self.work / "index")}
        git(self.project, "read-tree", self.ch.base, env=index)
        for c in (self.before, self.after):
            c.root.mkdir()
            git(self.project, "checkout-index", "-a", "-q", f"--prefix={c.root}/", env=index)
            for f in self.ch.in_base.keys() - c.sources.keys():
                (c.root / f).unlink(missing_ok=True)
            for d in self.folders:
                (c.root / d).mkdir(parents=True, exist_ok=True)
            for f, source in c.sources.items():
                if source == "disk":
                    self.place(c, f)
            for d in OWN:
                if (self.project / d).is_dir():
                    if (c.root / d).is_symlink():
                        (c.root / d).unlink()
                    (c.root / d).mkdir(parents=True, exist_ok=True)
            empty_repository(c.root)
            c.folders = _folders(c.root)

    def place(self, c: Copy, f: str) -> None:
        """Puts a file into a copy as it was before any script ran."""
        target = c.root / f
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        target.unlink(missing_ok=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        if c.sources[f] == "base":
            mode = self.ch.in_base[f]
            if mode == LINK:
                target.symlink_to(git(self.project, "cat-file", "blob", f"{self.ch.base}:{f}"))
                return
            write_blob(self.project, f"{self.ch.base}:{f}", target)
            if mode == PROGRAM:
                target.chmod(target.stat().st_mode | 0o111)
        elif f in self.links:
            target.symlink_to(self.original / f)
        else:
            shutil.copy2(self.project / f, target, follow_symlinks=f in self.linked)

    def reset(self, c: Copy) -> None:
        """Takes the scripts' results out of a copy, for the run that counts."""
        for f in c.written:
            if f in c.sources:
                self.place(c, f)
            else:
                (c.root / f).unlink(missing_ok=True)
        for d in sorted(_folders(c.root) - c.folders, key=len, reverse=True):
            shutil.rmtree(c.root / d, ignore_errors=True)
        for d in c.folders:
            (c.root / d).mkdir(parents=True, exist_ok=True)


def empty_repository(root: Path) -> None:
    """Makes a copy a git repository with one empty commit, the same in both copies, for code that looks for the
    project's top folder or for a commit."""
    git(root, "init", "-q", "--template=")
    when = {**os.environ, "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"}
    git(root, "-c", "user.name=kit", "-c", "user.email=kit@localhost", "-c", "commit.gpgsign=false", "-c",
        "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m", "a copy made by kit cleanup.py", env=when)


def write_blob(repo: Path, name: str, target: Path) -> None:
    """A committed file, as git would check it out."""
    with open(target, "wb") as f:
        proc = subprocess.run(["git", "-C", str(repo), "cat-file", "--filters", name], stdout=f, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise KitError(f"git cat-file {name} failed: {proc.stderr.decode('utf-8', 'replace').strip()}")


def _folders(root: Path) -> set[str]:
    out = set()
    for top, dirs, _ in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIPPED]
        out |= {os.path.relpath(os.path.join(top, d), root) for d in dirs}
    return out


def snapshot(root: Path) -> dict[str, tuple]:
    """What each file of a copy is now, so that a file written again is seen even when its contents are the same."""
    out = {}
    for top, dirs, names in os.walk(root):
        links = [d for d in dirs if os.path.islink(os.path.join(top, d))]
        dirs[:] = [d for d in dirs if d not in SKIPPED and d not in links]
        for n in [*names, *links]:
            full = os.path.join(top, n)
            s = os.lstat(full)
            out[os.path.relpath(full, root)] = (s.st_size, s.st_ino, s.st_mtime_ns, s.st_ctime_ns)
    return {f: s for f, s in out.items() if not own(f)}


# --- running ---------------------------------------------------------------------------------------------------------

def caches(folder: Path) -> dict[str, str]:
    """Cache folders of the run's own, with links to what the user's have: a script can read those and add to its own.
    matplotlib needs a settings folder it can write to."""
    home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "matplotlib"
    own = os.environ.get("MPLCONFIGDIR")
    links(home, folder / "cache", 1)
    links(home / "R", folder / "cache" / "R", 1)                    # one folder for each R package
    for source in [Path(own)] if own else [config, home / "matplotlib"]:
        links(source, folder / "matplotlib", 0)
    return {"XDG_CACHE_HOME": "/tmp/cache", "MPLCONFIGDIR": "/tmp/matplotlib"}


def links(source: Path, target: Path, deep: int) -> None:
    """A folder of links to a folder's files; its own folders are made anew, `deep` levels down, and then linked too."""
    if target.is_symlink():
        target.unlink()
    target.mkdir(parents=True, exist_ok=True)
    if not (source.is_dir() and os.access(source, os.R_OK | os.X_OK)):
        return
    for entry in source.iterdir():
        link = target / entry.name
        if deep and entry.is_dir() and not entry.is_symlink():
            links(entry, link, deep - 1)
        elif not (link.is_symlink() or link.exists()):
            link.symlink_to(entry)


class Sandbox:
    def __init__(self, project: Path, work: Path, network: bool) -> None:
        self.project, self.work, self.network = project, work, network
        if sys.platform != "linux" or not shutil.which("bwrap"):
            raise KitError("rerun needs Linux with bubblewrap (bwrap), which makes the disk read-only for the scripts "
                           "it runs: install the bubblewrap package. list, layout and same work without it")
        self.count = 0
        probe = self.run(project, ["true"], {})
        if probe.returncode != 0:
            raise KitError(f"bwrap can't start here: {probe.stderr.decode('utf-8', 'replace').strip()}")

    def run(self, root: Path, cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
        """Runs a command in the project's folder, with `root` mounted there. It can write to `root`, unless that is
        the project itself, and to a temporary folder of its own."""
        self.count += 1
        own = self.work / f"run-{self.count}"
        (own / "tmp").mkdir(parents=True)
        project, work = str(self.project), str(self.work)
        args = ["bwrap", "--die-with-parent", "--new-session", "--unshare-pid", "--unshare-ipc"]
        args += [] if self.network else ["--unshare-net"]
        args += ["--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev", "--proc", "/proc",
                 "--tmpfs", "/dev/shm", "--tmpfs", "/run"]              # no database or session through a socket
        args += ["--ro-bind-try", NAMES, NAMES] if self.network else []
        args += ["--bind", str(own / "tmp"), "/tmp", "--ro-bind", work, work, "--bind", str(own), str(own)]
        for d in ("libs", "log"):
            (self.work / d).mkdir(exist_ok=True)
            args += ["--bind", str(self.work / d), str(self.work / d)]
        if (self.work / "original").is_dir():
            args += ["--ro-bind", project, str(self.work / "original")]
        args += ["--ro-bind" if root == self.project else "--bind", str(root), project]
        if root != self.project:
            for d in OWN:
                if (self.project / d).is_dir():
                    args += ["--ro-bind", str(self.project / d), f"{project}/{d}"]
        full = {**os.environ, "TMPDIR": "/tmp", "PYTHONDONTWRITEBYTECODE": "1", **caches(own / "tmp"), **env}
        with open(own / "out", "wb") as out, open(own / "err", "wb") as err:
            proc = subprocess.Popen([*args, "--chdir", project, "--", *cmd], env=full, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, start_new_session=True)
            try:
                proc.wait()
            except BaseException:
                stop_group(proc)
                raise
        done = subprocess.CompletedProcess(cmd, proc.returncode, (own / "out").read_bytes(), (own / "err").read_bytes())
        shutil.rmtree(own, ignore_errors=True)
        return done


def remove(folder: Path) -> None:
    """Deletes the work folder, with any folder in it that a script made unreadable."""
    for top, dirs, _ in os.walk(folder):
        for d in dirs:
            if not os.path.islink(os.path.join(top, d)):
                os.chmod(os.path.join(top, d), 0o700)
    shutil.rmtree(folder)
