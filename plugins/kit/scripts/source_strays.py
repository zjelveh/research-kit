"""Documents that exist only in a temporary folder (source library spec §4.7): this session's scratchpad and its
tool-results/ folder, or with --all those of every session of this project. The scratchpad is under /tmp (or under
CLAUDE_CODE_TMPDIR), which many systems empty at a restart; Claude Code deletes tool-results/ with its session.

No other project's session is opened: a session is looked up under this project's name, as Claude Code writes it, or
that of one of its worktrees; this session by its own id alone, under any name, since it can have been started in
another folder.
No transcript is read. What is certainly no source is left out with its count: small files, bytes the project has,
second copies, a compiled .tex, a plot, anything inside a git checkout. Claude decides which of the rest are sources."""
from __future__ import annotations

import contextlib
import os
import re
import stat
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import KitError, claude_config_dir, git  # noqa: E402
from source_collection import says_in  # noqa: E402
from source_files import have, kind, page, pdf_info, sha256  # noqa: E402
from source_library import Library, git_env  # noqa: E402

DOCUMENT_MIN = 30 * 1024        # bytes of a PDF, an EPUB or a Word file
PAGE_TEXT_MIN = 2000            # characters of text of a saved web page
SHOWN = 20
NAME_CUT = 200                  # Claude Code cuts a longer project name here, and adds a hash
IGNORED = "strays-ignored.txt"
WORKTREES = Path(".claude") / "worktrees"
SKIPPED = {".git", ".venv", "node_modules", "__pycache__"}        # of the project, where no source is kept
LEFT = {"small": "smaller", "have": "in the project", "copy": "with the same bytes as another",
        "tex": "beside a .tex of the same name", "plot": "made by plotting software", "git": "inside a git checkout",
        "ignored": "ignored"}
PLOTTERS = re.compile(r"matplotlib|^R( \d|$)", re.I)
DRAWN = re.compile(r"cairo|quartz", re.I)     # also what a browser or an office program prints through


def folder_name(path: Path) -> str:
    """A folder as Claude Code names it: every character but ASCII letters and digits becomes `-`."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


class Names:
    """The names this project's sessions can have: its own folder's, the main checkout's, and its worktrees' (a removed
    one's too, from where Claude Code makes them, but only for a project that is its whole repository). In a project in
    a subfolder of its repository, a worktree's name is exactly that of the project's folder in it."""

    def __init__(self, lib: Library):
        self.roots = dict.fromkeys((lib.home, lib.project))
        self.made = ""                                 # what the names of Claude Code's own worktrees start with
        self.prefix = folder_name(Path(lib.prefix)) if lib.prefix else ""
        self.shared: dict[str, Path] = {}              # a cut name -> the other folder that has it too
        if lib.home == lib.project and not (lib.home / ".git").exists() and not lib.prefix:
            return
        try:
            listed = git(lib.home, "worktree", "list", "--porcelain", env=git_env())
            top = Path(git(lib.home, "rev-parse", "--show-toplevel", env=git_env()).strip()).resolve()
        except (KitError, OSError):
            return
        for text in listed.splitlines():
            if text.startswith("worktree ") and (root := Path(text.removeprefix("worktree "))).resolve() != top:
                self.roots[root / lib.prefix if lib.prefix else root] = None
        self.made = folder_name(top / WORKTREES) + "-"

    def match(self, name: str) -> bool:
        for root in self.roots:
            mine = folder_name(root)
            if name == mine:
                return True
            if len(mine) > NAME_CUT and name.startswith(mine[:NAME_CUT] + "-"):
                other = sharer(root)
                if other is None:
                    return True
                self.shared[name] = other
                return False
        # A removed worktree's sessions, from where Claude Code makes worktrees: only for a project that is its whole
        # repository. With several projects in one repository, a name can't tell whose folder of it a session was in.
        return bool(self.made) and not self.prefix and name.startswith(self.made)


def sharer(root: Path) -> Path | None:
    """Another folder whose name, as Claude Code writes it, starts with the same NAME_CUT characters as root's, so that
    a cut name can be either's; None when there is none. Only the folder in which the cut falls, and those beside it,
    can be one (two paths that differ only in punctuation aside)."""
    cut = folder_name(root)[:NAME_CUT]
    at = next(p for p in (*reversed(root.parents), root) if len(folder_name(p)) >= NAME_CUT)
    for entry in listing(at.parent):
        other = at.parent / entry
        name = folder_name(other)
        if entry != at.name and other.is_dir() and (name[:NAME_CUT] == cut if len(name) >= NAME_CUT
                                                       else cut.startswith(name + "-")):
            return other
    return None


def temporary_root() -> Path:
    return Path(os.environ.get("CLAUDE_CODE_TMPDIR") or "/tmp").expanduser() / f"claude-{os.getuid()}"


def listing(folder: Path) -> list[str]:
    try:
        return sorted(os.listdir(folder))
    except OSError:
        return []


def of_session(session: str) -> list[Path]:
    """One session's scratchpad and tool-results/ folders, by its id, under whatever name its project's folder has: the
    id is unique, so no other session's folder is opened. An id that could lead out of those folders gives none."""
    if not safe_id(session):
        return []
    return [root / name / session / last for root, last in roots() for name in listing(root)
            if os.path.isdir(root / name / session / last)]


def safe_id(session: str) -> bool:
    """Whether a session's id names one folder: not empty, no separator, not . or .."""
    return bool(session) and session not in (".", "..") and not any(c in session for c in "/\\\0")


def roots() -> tuple[tuple[Path, str], ...]:
    """Where Claude Code keeps its sessions' folders, and the name of the one in each session's folder."""
    return (temporary_root(), "scratchpad"), (claude_config_dir() / "projects", "tool-results")


def session_folders(lib: Library, session: str | None) -> tuple[list[Path], list[Path], dict[str, Path]]:
    """(the folders to look through, those of the images pasted in the sessions, the session folders that weren't
    opened since another folder's cut name is the same) of one session, or of all of this project's."""
    found, sessions, shared = [], set(), {}
    if session:
        found, sessions = of_session(session), {session}
    else:
        names = Names(lib)
        for root, last in roots():
            for name in (n for n in listing(root) if names.match(n)):
                for sid in listing(root / name):
                    if os.path.isdir(root / name / sid / last):             # False where it can't be read
                        found.append(root / name / sid / last)
                    sessions.add(sid.removesuffix(".jsonl"))
        shared = names.shared
    images = [claude_config_dir() / "image-cache" / sid for sid in sorted(sessions) if safe_id(sid)]
    return found, [d for d in images if any(not n.startswith(".") for n in listing(d))], shared


# -- what is left out ------------------------------------------------------------------------------------------------

def project_files(lib: Library) -> dict[int, list[Path]]:
    """The project's files by size, in the checkout that holds the sources, and those that are only in lit's collection.
    Its linked worktrees are passed over, since what is only there goes with them; so are links, and Claude Code's own
    folders when they are in the project."""
    out: dict[int, list[Path]] = {}
    apart = {temporary_root().resolve(), claude_config_dir().resolve()}
    for folder, dirs, files in os.walk(lib.home):
        here = Path(folder)
        dirs[:] = [d for d in dirs
                   if d not in SKIPPED and not is_worktree(here / d) and (here / d).resolve() not in apart]
        for name in files:
            with contextlib.suppress(OSError):
                at = (here / name).lstat()
                if stat.S_ISREG(at.st_mode):
                    out.setdefault(at.st_size, []).append(here / name)
    for path in {*lib.collected().values()}:
        with contextlib.suppress(OSError):
            out.setdefault(path.stat().st_size, []).append(path)
    return out


def is_worktree(folder: Path) -> bool:
    link = folder / ".git"
    try:
        return link.is_file() and "/worktrees/" in link.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def is_plot(path: Path) -> bool:
    """Whether plotting software made a PDF: matplotlib or R by their names; cairo and Quartz only for a single page
    that names no other program, since browsers and office programs print documents through them too."""
    info = (pdf_info(path) if have("pdfinfo") else raw_info(path)) or {}
    creator, producer = info.get("Creator", ""), info.get("Producer", "")
    if PLOTTERS.search(creator) or PLOTTERS.search(producer):
        return True
    return bool(DRAWN.search(producer)) and info.get("Pages") == "1" and (not creator or bool(DRAWN.search(creator)))


def raw_info(path: Path) -> dict[str, str]:
    """A PDF's Creator and Producer where they stand in plain bytes, for a computer without poppler."""
    data = path.read_bytes()
    found = re.findall(rb"/(Creator|Producer)\s*\(((?:[^()\\]|\\.)*)\)", data[:65536] + b"\n" + data[-65536:])
    pages = len(re.findall(rb"/Type\s*/Page\b", data))
    return {"Pages": str(pages), **{k.decode(): v.decode("latin-1") for k, v in found}}


def in_checkout(folder: Path, top: Path) -> bool:
    return any((d / ".git").exists() for d in (folder, *folder.parents) if d.is_relative_to(top))


class Ignored:
    """The files and folders that the user or Claude said hold no source: a folder by its path, a file by its bytes."""

    def __init__(self, lib: Library):
        self.path = lib.record_file.with_name(f".{IGNORED}" if lib.record_file == lib.bare_record else IGNORED)
        lines = self.path.read_text(encoding="utf-8").splitlines() if self.path.is_file() else []
        self.said = {tuple(x.split("\t", 2)[:2]) for x in lines if "\t" in x}

    def holds(self, path: Path) -> bool:
        return any(("folder", str(d)) in self.said for d in path.parents)

    def add(self, path: Path) -> None:
        path = Path(os.path.abspath(path.expanduser())).resolve()
        if not path.exists():
            raise KitError(f"{path}: no such file or folder")
        said = ("folder", str(path)) if path.is_dir() else ("sha256", sha256(path))
        if said not in self.said:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write("\t".join((*said, path.name)) + "\n")


# -- the list --------------------------------------------------------------------------------------------------------

def documents(top: Path, left: Counter, unread: list[str]):
    """The documents under a folder that are large enough, each resolved once; the rest are counted."""
    for folder, dirs, files in os.walk(top, onerror=lambda e: unread.append(str(e.filename))):
        dirs[:] = sorted(d for d in dirs if d != ".git")
        checkout = None
        for name in sorted(files):
            path = Path(folder) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                what, size = kind(path), path.stat().st_size
                if what not in ("pdf", "epub", "word", "html"):
                    continue
                checkout = in_checkout(Path(folder), top) if checkout is None else checkout
                if checkout:
                    left["git"] += 1
                elif (len(page(path)[1]) < PAGE_TEXT_MIN) if what == "html" else size < DOCUMENT_MIN:
                    left["small"] += 1
                else:
                    yield path, what
            except OSError:
                unread.append(str(path))


def find(lib: Library, folders: list[Path]) -> tuple[list[Path], Counter, list[str], set[Path]]:
    """(the documents to look at, what was left out by reason, what couldn't be read, those whose bytes this computer
    settled as lost with `none`: listed all the same, and said so)."""
    left, unread, out, seen, settled = Counter(), [], [], set(), set()
    ignored, ours = Ignored(lib), None
    gone = {s for _, s in lib.record.dropped}
    for top in folders:
        for path, what in documents(top, left, unread):
            try:
                size, sha = path.stat().st_size, sha256(path)
                ours = project_files(lib) if ours is None else ours
                why = "ignored" if ignored.holds(path) or ("sha256", sha) in ignored.said \
                    else "copy" if sha in seen else "have" if any(sha256(p) == sha for p in ours.get(size, ())) \
                    else "tex" if what == "pdf" and path.with_suffix(".tex").exists() \
                    else "plot" if what == "pdf" and is_plot(path) else ""
            except OSError:
                unread.append(str(path))
                continue
            seen.add(sha)
            if why:
                left[why] += 1
            else:
                out.append(path)
                settled |= {path} if sha in gone else set()
    return out, left, unread, settled


def strays(lib: Library, every: bool = False, names: bool = False, ignore: str | None = None) -> int:
    lib.read_record()
    if ignore:
        Ignored(lib).add(Path(ignore))
        print(f"sources: ignored from now on: {ignore}")
        return 0
    try:
        lib.read_index(save=False)                      # what is only in lit's collection is found by its rows
    except KitError:
        if says_in(lib):
            raise
    session = None if every else os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if session == "":
        raise KitError("this session's id isn't known (CLAUDE_CODE_SESSION_ID isn't set): use strays --all")
    folders, images, shared = session_folders(lib, session)
    out, left, unread, settled = find(lib, folders)
    by_folder: dict[Path, list[Path]] = {}
    for path in out:
        by_folder.setdefault(path.parent, []).append(path)
    if out:
        print(f"only in a temporary folder ({len(out)}): `add` the sources among them; `strays --ignore <path>` for a "
              "file or a folder that holds none")
    for folder, paths in by_folder.items():
        print(f"{folder}:")
        for path in paths if names else paths[:SHOWN]:
            print(f"  {path.name} ({path.stat().st_size / 1024:.0f} KB)" + (
                ": a copy of a file whose loss was settled with `none`" if path in settled else ""))
        if len(paths) > SHOWN and not names:
            print(f"  and {len(paths) - SHOWN} more (--names)")
    for folder in images:
        n = sum(not x.startswith(".") for x in listing(folder))
        print(f"{n} pasted {'image' if n == 1 else 'images'} (one can be a photographed document): {folder}")
    if left:
        print("left out: " + ", ".join(f"{left[k]} {text}" for k, text in LEFT.items() if left[k]))
    for path in unread:
        print(f"not read: {path}")
    for name, other in sorted(shared.items()):
        print(f"not looked through: {name}, a session folder whose cut name can also be that of {other}")
    if not out and not unread and not shared:
        where = f"{len(folders)} {'folder' if len(folders) == 1 else 'folders'} of " \
            + ("this project's sessions" if every else "this session")
        print(f"no document only in a temporary folder ({where} looked through)")
    return 1 if out or unread or shared else 0
