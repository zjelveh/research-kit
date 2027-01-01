#!/usr/bin/env python3
"""PostToolUse hook on WebFetch (source library spec §5): a file that WebFetch saved in the session's tool-results/
folder, which Claude Code deletes with the session, is copied into the project's library at once, and Claude is told
where it is.

Run by `kit post-fetch` with the hook's JSON on stdin. It always exits 0 and never fails a fetch: an error goes to
state/.hook.log and to the one line that Claude gets. An ordinary web page gives no file, and then it says nothing. The
input is read with care, since its shape is Claude Code's to change: the files are found also when the answer, the URL
or the transcript's path isn't there.

Only this fetch's file is stored, in the project of the folder that the fetch ran in (the input's `cwd`), with the
library built from that folder as `sources.py` builds it: the file that the answer names; when it names none, a
webfetch- file saved in the last RECENT_S (15) seconds, whose size no longer changes, and which is this fetch's when it
has the size that the answer gives (the answer of Claude Code's web-fetch agent to a PDF says only that a file was
saved). An older file, such as one of a fetch made while the session was in another folder, is left to `sources.py
strays`, so that it never reaches this project's index; one saved in those 15 seconds by a fetch in another folder can
still be taken."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source_collection  # noqa: E402
from kitlib import PLUGIN_ROOT, KitError, find_project, stable_kit  # noqa: E402
from source_files import clean_url, extension, kind, page, private_link, sha256  # noqa: E402
from source_library import NAME_MAX, SOURCES, Library, new_row, slug, today  # noqa: E402

PREFIX = "webfetch-"             # what Claude Code calls a file that WebFetch saved
TITLE_READ = 64 * 1024           # of a web page, for its title: a page that is slow to read never holds up its copy
LOCK_WAIT_S = 10                 # of the 30 s that hooks.json gives the hook
LIT_WAIT_S = 10                  # of them, for lit to say whether its collection has the file
RECENT_S = 15                    # a file that the answer doesn't name is stored only when it is this new
SETTLING_S = 1                   # a file this new is left when its size is still changing: another fetch is writing it


def text(data: dict, key: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ""


def start_of(data: dict) -> Path | None:
    """The folder that the fetch ran in, when it is in a kit project: the input's cwd alone, when it has one, since the
    session's own project may be another (a folder added with /add-dir); else the folder the hook runs in, or the
    session's. None outside a kit project."""
    cwd = text(data, "cwd")
    for start in [cwd] if cwd else [os.getcwd(), os.environ.get("CLAUDE_PROJECT_DIR")]:
        try:
            if start:
                find_project(Path(start))
                return Path(start)
        except (KitError, OSError):
            continue
    return None


def project_of(data: dict) -> Path | None:
    """The kit project of the folder that the fetch ran in (start_of)."""
    start = start_of(data)
    return find_project(start) if start else None


def result_folders(data: dict) -> list[Path]:
    """The session's tool-results/ folder: beside its transcript, also when that is a subagent's; else by its id, under
    whatever name its project folder has."""
    session, found = text(data, "session_id"), []
    if transcript := text(data, "transcript_path"):
        t = Path(transcript).expanduser()
        found = [t.with_suffix(""),
                 *(p for p in t.parents if p.name == session or t.relative_to(p).parts[0] == "subagents")]
    found = [d / "tool-results" for d in dict.fromkeys(found) if os.path.isdir(d / "tool-results")]
    if not found and session:
        from source_strays import of_session
        found = [d for d in of_session(session) if d.name == "tool-results"]
    return found


def saved_files(folders: list[Path]) -> list[Path]:
    files = [p for d in folders for p in sorted(d.glob(f"{PREFIX}*"))]
    return [p for p in files if p.is_file() and not p.is_symlink() and p.stat().st_size]


def named_in(path: Path, answer: str) -> bool:
    """Whether the answer names a file, its whole name: a path may stand in brackets or quotes, or end a sentence."""
    return re.search(rf"(?<![\w.-]){re.escape(path.name)}(?![\w-]|\.\w)", answer) is not None


def still_written(path: Path) -> bool:
    """Whether a file that was modified just now is still growing (read twice, a moment apart)."""
    before = path.stat()
    if time.time() - before.st_mtime > SETTLING_S:
        return False
    time.sleep(0.25)
    after = path.stat()
    return (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns)


def size_of(data: dict) -> int | None:
    """The size that the answer gives of what was fetched, when it gives one."""
    response = data.get("tool_response")
    size = response.get("bytes") if isinstance(response, dict) else None
    return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None


def this_fetch(folders: list[Path], answer: str, size: int | None) -> tuple[list[Path], set[Path]]:
    """(the files to store, those of them that are this fetch's): the files that the answer names; when it names none,
    those saved just now, of which this fetch's are those of the size that the answer gives, when they have one set of
    bytes (two documents of that size: none is known to be this fetch's)."""
    files = saved_files(folders)
    named = [p for p in files if named_in(p, answer)]
    if named:
        return named, set(named)
    now = time.time()
    recent = [p for p in files if now - p.stat().st_mtime <= RECENT_S and not still_written(p)]
    sized = {p for p in recent if size is not None and p.stat().st_size == size}
    shas = {digest(p) for p in sized}
    return recent, sized if len(shas) == 1 and None not in shas else set()


def digest(path: Path) -> str | None:
    """A file's sha256; None for one that went meanwhile, which store() then says of, storing the others."""
    try:
        return sha256(path)
    except OSError:
        return None


def stem_of(url: str, path: Path) -> str:
    """A file's name until Claude gives it one: the URL's host and last part and the date, else the one it has."""
    if not url:
        return slug(path.stem)
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.").replace(".", "-")
    last = next((x for x in reversed(urllib.parse.unquote(parts.path).split("/")) if x not in ("", ".", "..")), "")
    stem, _, ext = last.rpartition(".")
    if stem and re.fullmatch(r"(?=.*[A-Za-z])[A-Za-z0-9]{1,5}", ext):    # an extension: .pdf, not arXiv's .03385
        last = stem
    last = last.replace(".", "-")
    return slug("-".join(x for x in (host, last) if x))[:NAME_MAX - 11] + f"-{today()}"


def catch(start: Path, data: dict) -> tuple[str, bool]:
    """Store this fetch's file when the library lacks it; (the line for Claude, or "" when there was no file, whether a
    new file was stored, which Claude is told to name). The library is built from the folder the fetch ran in, as
    `sources.py` builds it, so the hook stores nothing where that stops (a worktree whose branch has no
    .claude/research.yml). An index that can't be read is said only when this fetch wrote something."""
    answer = json.dumps({k: v for k, v in data.items() if k not in ("tool_input", "transcript_path")},
                        ensure_ascii=False)
    files, mine = this_fetch(result_folders(data), answer, size_of(data))
    if not files:
        return "", False
    asked = data.get("tool_input")
    given = text(asked, "url") if isinstance(asked, dict) else ""
    url = clean_url(given)
    lib, said, problems, unread = Library(start), [], [], ""
    files_said = 0
    with lib.writing(wait=LOCK_WAIT_S, index=False):
        try:
            lib.read_index()
        except (KitError, OSError) as e:                        # the files are stored all the same, with their record
            unread = f"the index wasn't written: {e}"
        ask(lib, {digest(p) for p in files} - {None})
        before = len(lib.lines)
        for path in files:
            try:
                line, stored = store(lib, path, url if path in mine else None)
                said += [line] if line else []
                files_said += stored
            except (KitError, OSError) as e:
                problems.append(f"{path} wasn't stored: {e}")
        wrote = len(lib.lines) > before
    if mine and given and not url and private_link(given):
        said.append("a private share link: no link stored")
    if unread and wrote:
        problems.insert(0, unread)
    if problems:
        raise KitError("; ".join([*said, *problems]))
    return "; ".join(said), files_said > 0


def ask(lib: Library, shas: set[str]) -> None:
    """Ask lit for these files alone, when the library's rows name them: whether they are in its collection. Without an
    answer the hook goes on with the project's folders, since it stores a file that it already has: a second copy, and
    never a lost one."""
    try:
        lib.shared = source_collection.ask(lib, only=shas, wait=LIT_WAIT_S)
    except (KitError, OSError) as e:
        lib.shared = source_collection.Shared()
        log(lib.project, f"lit wasn't asked for {len(shas)} fetched files: {e}")


def store(lib: Library, path: Path, url: str | None) -> tuple[str, bool]:
    """One file: (what Claude is told of it, whether a new file was stored). The hook only adds rows, and edits none: a
    new file goes under a fresh name; bytes this computer has already are said to be stored here, and get a row of
    their own beside the others only when it says what they don't (the link this fetch came from). `url` is None when
    the file isn't this fetch's (this_fetch): then it is another fetch's, running at the same time, or one from just
    before, and nothing is said or written of it once the library has it."""
    sha = sha256(path)
    there = lib.same_bytes(path, sha)
    what = kind(path)
    title = page(path, TITLE_READ)[0] if what == "html" else ""
    if there:
        if lib.held_private(sha, there):
            if sha not in lib.record.shas:            # private by a file's name only: marked, so a lost copy fetched
                lib.log({"sha256": sha}, private=True)  # again later stays out of the index (as index's first pass)
        elif url:
            row = new_row(file=there[0], title=title, url=url, origin="fetch", saved=today(),
                          bytes=path.stat().st_size, sha256=sha)
            before = lib.rows
            lib.set_row(row)
            if lib.rows != before:
                lib.log(row, collected=lib.apart(there[0]))
        where = "in lit's collection" if lib.apart(there[0]) else "stored here"
        return (f"the fetched file is {where} already: {lib.files()[there[0]]}" if url is not None else ""), False
    if url is None and any(s == sha for _, s in lib.record.dropped):     # said to be no source: not fetched again
        return "", False
    name = lib.free_name(SOURCES, stem_of(url or "", path), extension(path, what), sha)
    row = new_row(file=name, title=title, url=url, origin="fetch", saved=today(), bytes=path.stat().st_size, sha256=sha)
    lib.store(path, name, row, private=lib.record.private(row))
    return (f"the fetched file is stored as {lib.lit / name}" if url is not None else
            f"another file of WebFetch's is stored as {lib.lit / name}"), True


def log(project: Path | None, line: str) -> None:
    try:
        if project and (project / "state").is_dir():
            with (project / "state" / ".hook.log").open("a", encoding="utf-8") as fh:
                fh.write(f"--- {dt.datetime.now().isoformat(timespec='seconds')} post-fetch\n{line}\n")
    except OSError:
        pass


def main() -> int:
    project, line = None, ""
    try:
        raw = "" if sys.stdin.isatty() else sys.stdin.buffer.read().decode("utf-8", "replace")
        data = json.loads(raw) if raw.strip() else {}
        data = data if isinstance(data, dict) else {}
        start = start_of(data)
        if start is None:
            return 0
        project = find_project(start)
        line, advise = catch(start, data)
        if line and advise:
            kit = stable_kit() if stable_kit().is_file() else PLUGIN_ROOT / "bin" / "kit"
            line = (f"research-kit: {line}. Name it once you know what it is: \"{kit}\" sources.py add <that path> "
                    "--key <its .bib key>, or --name <a descriptive name>")
        elif line:                                               # no file to name: stored here already
            line = f"research-kit: {line}"
    except Exception as e:  # noqa: BLE001 - whatever it is, the fetch goes on, and Claude and the log are told
        line = (f"research-kit: a file that WebFetch saved may not be stored ({type(e).__name__}: {e}). `sources.py "
                "strays` lists what is only in a temporary folder")
        log(project, line)
    if line:
        line = " ".join(line.split())
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": line}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
