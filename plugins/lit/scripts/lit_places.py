"""Whose a file is: what its real place says, and what the runs near it recorded of it (collection wiring spec §3.3,
§3.4). Standard library only; Python 3.11+.

The files of a project that isn't in lit's collection never go there, and a project's own file, such as a draft, is
never given to another project as a paper's full text. `lit inbox`, `lit collection put` and `lit fetch` ask here:

- **home()** is the folder of the project that a folder is in, as the disk shows it, whether git answers or not. A
  folder in no project is one of downloads: anyone can get what is there.
- **other_project()** says why another project's files aren't taken. A file is this project's own only in the same
  checkout: a clone or another worktree can say otherwise of the collection, so it is asked (lit_where.use).
- **own_place()** says whether a file is in a project's folder and not where downloads and papers go: a run's inbox/,
  pdfs/ and pdfs/rejected/, and the place of a cited paper in a library (cited).
- **marked()** reads the marks that `lit inbox` writes on a file's line in calls.jsonl: `stays` (it came from a project
  that isn't in) and `own`. They are about the bytes, so that a copy of the file has them too: in the run, in the runs
  beside it and in the runs of the project's library (runs_near). The kit writes `stays` too, in its record of the
  files that it stored in a project's library on this computer (logs_near)."""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_project  # noqa: E402
import lit_where  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import CALLS  # noqa: E402

LIBRARY, PDFS, REJECTED, INBOX = ("notes", "lit"), "pdfs", "rejected", "inbox"
KIT_PROJECT = Path(".claude") / "research.yml"          # a research kit project's own file, at its top
RECORD = Path("research-kit") / "sources.jsonl"         # the kit's record of a library, in the common git folder
RECORD_WITHOUT_GIT = Path(*LIBRARY, "sources", ".record.jsonl")


def is_run(folder: Path) -> bool:
    """A lit run folder."""
    return (folder / "plan.md").is_file() and (folder / "records.jsonl").is_file()


def home(folder: Path) -> Path | None:
    """The folder of the project that a real folder is in: the one with the nearest .git; outside git, the one with
    the first lit.toml, else the first research kit project (KIT_PROJECT), else the one whose notes/lit/ it is in, else
    the lit run that it is in. None for a folder in no project."""
    up = (folder, *folder.parents)
    return lit_project.dot_git(folder) or next((f for f in up if (f / lit_project.FILE).is_file()), None) or next(
        (f for f in up if (f / KIT_PROJECT).is_file()), None) or next(
        (f.parent.parent for f in up if f.parts[-2:] == LIBRARY), None) or next((f for f in up if is_run(f)), None)


def other_project(folder: Path, mine: Path | None) -> str:
    """Why the files of a real folder aren't taken for the project in the folder `mine` (its home): they are in another
    project, which isn't in the collection, or in one that lit can't tell. "" when they are taken: this checkout's own,
    those of a project that is in, and those in no project."""
    top = home(folder)
    if top is None or top == mine:
        return ""
    if lit_project.dot_git(folder) is not None:
        use = lit_where.use(folder)                     # the repository's path: which .git decided, such as a home's
        return "" if use.state == lit_where.IN else f"it is in another project: {use.why} (the git repository {top})"
    try:
        declared, at = lit_project.declaration(folder)
    except LitError as e:
        return str(e)
    if declared is None:
        return f"it is in a project outside git ({top}), which has no {lit_project.FILE}"
    return "" if declared == "in" else f"it is in a folder declared out of lit's collection ({at})"


def cited(path: str) -> bool:
    """Whether a path in a project is the place of a cited paper: <key>.pdf in its library's pdfs/. A name with `--` is
    a part's, or that of a file set aside."""
    parts = PurePosixPath(path).parts
    at = next((n for n in range(len(parts) - 1) if parts[n:n + 2] == LIBRARY), None)
    return at is not None and parts[at + 2:-1] == (PDFS,) and "--" not in parts[-1] \
        and parts[-1].endswith(".pdf") and not parts[-1].startswith(".")


def own_place(path: Path, mine: Path | None = None) -> bool:
    """Whether a file's real path is one where a project has its own files. `mine`: the folder of the project at hand
    (its home), since outside git, before a lit.toml is there, a file's folder alone doesn't say that it is in one."""
    folder = path.parent
    top = home(folder) or (mine if mine is not None and path.is_relative_to(mine) else None)
    if top is None or cited(path.relative_to(top).as_posix()):
        return False
    run = folder.parent.parent if folder.parts[-2:] == (PDFS, REJECTED) else folder.parent
    return not (folder.name in (INBOX, PDFS, REJECTED) and is_run(run))


def runs_near(folder: Path) -> list[Path]:
    """The lit runs whose log can say whose a file in a folder is: the run that the folder is in, or is, those beside
    it, and those of a library (notes/lit/searches/) of a folder on the way up. LitError when one of this user's
    folders among them can't be opened (untold); another user's is passed over: this user's lit has no run there."""
    out: dict[Path, None] = {}
    for f in (folder, *folder.parents):
        for near in ([f.parent] if is_run(f) else []) + [f.joinpath(*LIBRARY, "searches")]:
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                for d in sorted(near.iterdir()):
                    try:
                        found = is_run(d)
                    except PermissionError:
                        if d.stat().st_uid == os.geteuid():
                            raise untold(d) from None
                        found = False
                    if found:
                        out[d] = None
    return list(out)


def untold(path: Path) -> LitError:
    """What is said when the marks near a file can't be read: a file that has to stay out can't be taken back."""
    return LitError(f"{path} can't be opened, so lit can't tell whether a line there says that a file came from a "
                    "project that isn't in lit's collection: make it readable, then run this again")


def git_folder(top: Path) -> Path:
    """The git folder that a checkout shares with its repository's worktrees, read from the disk, since the marks count
    also where git doesn't answer. Its .git is that folder, or a file that names the checkout's own (gitdir), where
    `commondir` names the shared one."""
    here = top / ".git"
    with contextlib.suppress(OSError):
        if here.is_file():
            here = top / here.read_text(encoding="utf-8", errors="replace").partition("gitdir:")[2].strip()
        return here / (here / "commondir").read_text(encoding="utf-8", errors="replace").strip()
    return here


def logs_near(folder: Path) -> list[Path]:
    """The files whose lines can say whose a file in a folder is: the logs of the runs near it (runs_near), and the
    kit's record of each repository and library that the folder is in."""
    up = (folder, *folder.parents)
    return [*(run / CALLS for run in runs_near(folder)), *(f / RECORD_WITHOUT_GIT for f in up),
            *(git_folder(f) / RECORD for f in up if os.path.lexists(f / ".git"))]


def marked(folders, mark: str) -> set[str]:
    """The SHA-256s of the files that a line near these folders marks."""
    return marks(dict.fromkeys(log for folder in folders for log in logs_near(folder)), mark)


def marks(logs, mark: str) -> set[str]:
    """The SHA-256s of the files that a line of these logs marks. An unfinished line says nothing."""
    out, word = set(), f'"{mark}"'.encode()
    for path in logs:
        try:
            log = path.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except PermissionError:
            raise untold(path) from None
        for raw in log.split(b"\n"):
            line = None
            if word in raw:
                with contextlib.suppress(ValueError):
                    line = json.loads(raw)
            if isinstance(line, dict) and line.get(mark) and line.get("sha256"):
                out.add(line["sha256"])
    return out
