"""A path's project, for lit's collection (collection spec §2.6). Standard library only; Python 3.11+.

- **A project declares it.** `lit.toml` at the top folder of the project's checkout says `collection = "in"` or
  `collection = "out"`. It is committed with the project, so every clone, copy and worktree carries the same answer.
  Inside git, only that one counts: a lit.toml in a subfolder is ignored (nested() finds them, for `project` to say
  so). Outside git, it is the first lit.toml found from the path up, beside a name given with `--project`.
- **Going out is dated.** out_commit() is the commit that declared a project out (the latest that changed its
  lit.toml's `collection` to "out", else HEAD), kept in the `project-out` event for people to read. declared_since()
  is when a checkout's lit.toml was last committed (its file's time outside git): a checkout whose lit.toml was last
  committed before the project went out (an older branch) doesn't bring it back in (lit_where.blocked). A
  commit's time survives an amend, a rebase or a squash as a time after the `project-out`, so the project can come
  back in.
- **No declaration means out.** Nothing of such a project goes to the collection, and nothing is read from it.
- **The name is computed, never typed,** inside git: the folder name of the repository's main checkout, found from
  `git rev-parse --git-common-dir`. So a linked worktree, and a project in a subfolder of its repository, take the
  repository's name. Outside git, the name is the one given with `--project`; inside git, `--project` is refused.
- **What can't be computed is out:** a bare repository, a git folder kept apart from its checkout (a bare
  repository's worktree, a separate git folder, a submodule), a folder with a .git on the way up where git doesn't
  answer (dot_git), a shallow clone, which lacks the first commits, a temporary folder, and a folder outside git with
  no `--project`.
- **No file is read through a link** (lit 0.7.1, the user 2026-12-21): through_link() finds a link on the way to a
  path, the path itself included, so that add, sync and a run's command refuse it (link_said()). The one file that a
  person named to the kit's `add` is the exception (lit_collection_put).
- **lit never writes lit.toml.** Declaring is the project's own change, made in that project's session with the
  user's OK; lit prints the line to add (line())."""
from __future__ import annotations

from datetime import datetime, timezone

import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_paths  # noqa: E402
from lit_paths import LitError  # noqa: E402

FILE = "lit.toml"
GIT_PLACE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE",
             "GIT_PREFIX")          # as source_library's: the folder at hand alone says which repository it is


class Project(NamedTuple):
    """A path's project: its name (None when it can't be computed, and `why`), its root (relative paths start there),
    its repository's root commits, its declaration ("in", "out" or None), whether it is in git, and the folder where
    its lit.toml is or would go."""
    name: str | None
    root: Path | None
    roots: tuple[str, ...]
    declared: str | None
    git: bool
    where: Path
    why: str

    @property
    def ident(self) -> dict:
        """How events name a project: its name and root commits (collection spec §2.6: matched by either)."""
        return {"name": self.name, "roots": list(self.roots)}

    @property
    def in_(self) -> bool:
        return self.declared == "in" and self.name is not None

    def rel(self, path: Path) -> str:
        """A path relative to the project's root, as events store it: never an absolute path."""
        return Path(path).resolve().relative_to(self.root).as_posix()


def _git(folder: Path, *args: str) -> str | None:
    """git's output, stripped; None when git fails, isn't installed, or takes over 60 s."""
    env = {k: v for k, v in os.environ.items() if k not in GIT_PLACE}
    try:
        proc = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, env=env, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def dot_git(folder: Path) -> Path | None:
    """The first folder from a real folder up that has a .git, whatever git says of it. A project is in git there, also
    when git isn't installed, or refuses a folder of another user."""
    return next((f for f in (folder, *folder.parents) if os.path.lexists(f / ".git")), None)


def declaration(start: Path) -> tuple[str | None, Path | None]:
    """Outside git: the first lit.toml from `start` up, its answer and its folder."""
    for folder in (start, *start.parents):
        path = folder / FILE
        if path.is_file():
            return _read(path), folder
    return None, None


def _read(path: Path) -> str:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise LitError(f"{path}: {e}") from None
    for key in data:
        if key != "collection":
            raise LitError(f"{path}: {key}: not a setting of lit.toml (settings: collection)")
    if data.get("collection") not in ("in", "out"):
        raise LitError(f'{path}: collection: "in" or "out"')
    return data["collection"]


def project_of(path: Path, name: str | None = None) -> Project:
    """A path's project. Trouble with git makes the project out, with `why`; a bad lit.toml, and --project inside
    git, raise LitError."""
    path = Path(path).resolve()
    folder = path if path.is_dir() else path.parent
    if lit_paths.temporary(path):
        return Project(None, None, (), None, False, folder, "it is in a temporary folder")
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None:
        inside = (_git(folder, "rev-parse", "--is-bare-repository", "--is-inside-git-dir") or "").split()
        if inside[:1] == ["true"]:
            return Project(None, None, (), None, True, folder, "it is in a bare repository")
        if inside[1:2] == ["true"]:
            return Project(None, None, (), None, True, folder, "it is inside a git folder, not a checkout")
        if dot_git(folder) is not None:
            return Project(None, None, (), None, True, folder, no_answer(folder))
        if not name:
            return Project(None, None, (), None, False, folder, "it is outside git, and no --project gives its name")
        declared, at = declaration(folder)
        return Project(name, at or folder, (), declared, False, at or folder, "")
    if dot_git(folder) != Path(top).resolve():              # git went past a .git that it can't read
        return Project(None, None, (), None, True, folder, no_answer(folder))
    if name:
        raise LitError(f"--project is for a folder outside git; {path} is in a git repository, whose name lit "
                       "computes")
    raw = _git(folder, "rev-parse", "--git-common-dir") or ""
    common = (Path(raw) if Path(raw).is_absolute() else folder / raw).resolve()
    if not raw or common.name != ".git":
        return Project(None, None, (), None, True, folder,
                       f"its git folder ({common}) is kept apart from the checkout, as in a bare repository's worktree, "
                       "a separate git folder or a submodule")
    shallow = _git(folder, "rev-parse", "--is-shallow-repository")
    if shallow == "true":
        return Project(None, None, (), None, True, Path(top), "it is a shallow clone, without the first commits, which "
                       "tell a project from another: `git fetch --unshallow` gets them")
    if shallow is None:
        return Project(None, None, (), None, True, folder, no_answer(folder))
    roots = tuple(sorted((_git(folder, "rev-list", "--max-parents=0", "HEAD") or "").split()))
    path_toml = Path(top) / FILE
    declared = _read(path_toml) if path_toml.is_file() else None      # only the top folder's counts inside git
    return Project(common.parent.name, Path(top), roots, declared, True, Path(top), "")


def no_answer(folder: Path) -> str:
    return f"there is a .git in {dot_git(folder)}, and git doesn't answer there"


def nested(path: Path) -> list[Path]:
    """The lit.toml files inside git that don't count: in a folder from `path` up to the checkout's top (that top's
    own aside), and under `path` when it is a folder (git's tracked and untracked files, its ignored ones aside).
    Sorted; [] outside git."""
    path = Path(path).resolve()
    folder = path if path.is_dir() else path.parent
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top is None:
        return []
    top = Path(top).resolve()
    found = {f / FILE for f in (folder, *folder.parents) if f != top and top in f.parents and (f / FILE).is_file()}
    if path.is_dir():
        listed = _git(path, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--full-name", "--", ".")
        for rel in (listed or "").split("\0"):
            if rel and Path(rel).name == FILE and Path(rel).parent != Path("."):
                if (top / rel).is_file():
                    found.add(top / rel)
    return sorted(found)


def _declared_at(root: Path, commit: str) -> str | None:
    """What lit.toml at the top says in a commit; None when it isn't there or can't be read."""
    text = _git(root, "show", f"{commit}:{FILE}")
    if text is None:
        return None
    try:
        return tomllib.loads(text).get("collection")
    except tomllib.TOMLDecodeError:
        return None


def out_commit(p: Project) -> str | None:
    """The commit that declared a project out: the latest commit that changed its lit.toml's `collection` to "out"
    (among the commits that changed lit.toml, newest first, the last of the run that says "out"), else HEAD (an out
    not committed yet). None outside git or with no commit."""
    if not p.git or p.root is None:
        return None
    found = None
    for commit in (_git(p.root, "log", "--format=%H", "--", FILE) or "").split():
        if _declared_at(p.root, commit) != "out":
            break
        found = commit
    return found or _git(p.root, "rev-parse", "HEAD")


def outdated_out(p: Project) -> bool:
    """Whether a checkout's `out` is an older declaration than the repository's newest, on any branch, and that one
    says `in`: a worktree on a branch from before the project joined. False for an `out` that isn't committed yet, or
    that is on top of the `in`, whatever the commits' times say."""
    if not p.git or p.root is None or _git(p.root, "status", "--porcelain", "--ignored", "--", FILE) != "":
        return False
    newest = _git(p.root, "log", "--all", "-1", "--format=%H", "--", FILE)
    return bool(newest) and _declared_at(p.root, newest) == "in" \
        and _git(p.root, "merge-base", "--is-ancestor", newest, "HEAD") is None


def git_dir(path: Path) -> Path | None:
    """The git folder of the checkout a path is in (a linked worktree's own, under the repository's .git); None
    outside git."""
    path = Path(path).resolve()
    out = _git(path if path.is_dir() else path.parent, "rev-parse", "--absolute-git-dir")
    return Path(out) if out else None


def declared_since(p: Project) -> datetime | None:
    """When a checkout's declaration was last set: the committer time of the last commit that changed its lit.toml
    (git log -1 -- lit.toml), or, outside git, the file's modification time. None when there is none."""
    if p.git:
        if p.root is None:
            return None
        out = _git(p.root, "log", "-1", "--format=%cI", "--", FILE)
        return datetime.fromisoformat(out) if out else None
    try:
        return datetime.fromtimestamp((p.where / FILE).stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def absolute(path) -> Path:
    """A path made absolute, never resolved. A relative one is taken from $PWD when it names the current folder (the
    shell's path, which keeps a link it went through, where the system's gives the real folder), else from that."""
    path = Path(path)
    if path.is_absolute():
        return path
    pwd = os.environ.get("PWD")
    if pwd and Path(pwd).is_absolute():
        try:
            if os.path.samefile(pwd, os.getcwd()):
                return Path(pwd) / path
        except OSError:
            pass
    return path.absolute()


def through_link(path) -> Path | None:
    """The first link on the way to a path, the path itself included, its parts as given (made absolute, never
    resolved, so a `..` after a link still counts it); None when there is none. lit's collection reads nothing through
    a link: a linked file or folder may lead anywhere, such as a folder that must never be copied."""
    parts = absolute(path).parts
    for n in range(2, len(parts) + 1):
        here = Path(*parts[:n])
        if here.is_symlink():
            return here
    return None


def link_said(path, link: Path) -> str:
    """What a refusal says of a path that is, or goes through, a link."""
    if absolute(path) == link:
        return f"{path} is a link, and lit's collection reads nothing through a link"
    return f"{path} goes through a link ({link}), and lit's collection reads nothing through a link"


USERS_CALL = "whether what it leads to belongs in the collection is the user's call"


def line(p: Project) -> str:
    """What to do to put a project in: lit prints it and never writes lit.toml itself."""
    return (f'add the line collection = "in" to {p.where / FILE}, and commit it, in that project\'s own session with '
            "the user's OK")


class Projects:
    """project_of, cached per folder and name, for a command that meets many files."""

    def __init__(self):
        self._seen: dict[tuple[Path, str | None], Project] = {}

    def of(self, path: Path, name: str | None = None) -> Project:
        path = Path(path).resolve()
        folder = path if path.is_dir() else path.parent
        if (folder, name) not in self._seen:
            self._seen[(folder, name)] = project_of(folder, name)
        return self._seen[(folder, name)]
