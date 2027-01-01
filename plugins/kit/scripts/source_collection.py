"""lit's collection, as a project's library reads it (collection wiring spec §2, §4): one synced folder of the PDFs of
all the user's projects, each file named by its SHA-256, which the lit plugin manages. Only this module starts lit for
the library, and only this module knows what its JSON looks like.

- **ask()** asks lit once a command where the files are that the rows and this computer's record name and that no file
  in the project's folders has. lit isn't started when there is none, or when it is older than NEEDED.
- **need()** is the question of a command that stores a file: it stops the command before it writes when the project
  uses the collection and it can't be used here now.
- **put()** stores a file there under its name in the library, or gives a file that is there that name, and says in one
  of lit's words why it didn't; **put_many()** does so for many files at once. **extract()** makes a stored file's
  text; **run_file()** finds the PDF of a paper of a lit run.
- **restore()** copies files of the library back out of the collection, and **runs()** has lit collect or restore the
  PDFs of the project's lit runs (collection wiring spec §5).
- **Trouble is an error** in lit's own words: lit's exit 2, no answer in WAIT_S seconds, an answer that can't be read.
  It is never read as "no collection", since the files in it would then be called lost.
- **The kit changes no file of the collection.** inside() tells a path that is in one; Library.own_path refuses it."""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import KitError, find_lit  # noqa: E402
from source_files import kind  # noqa: E402

NEEDED = "0.8.0"                        # the first lit that says where a library's files are
WAIT_S = 60                             # the first use on a computer reads every file that is asked for
EXTRACT_S = 180                         # for a file's text, which lit itself stops after 60 s, and lit's database
MOVE_S = 3600                           # for collect and restore, which read every file of the library or of the runs
IN, UNREACHABLE = "in", "unreachable"   # of lit's words for a project: it uses the collection; its folder isn't there
UNSET = "unset"                         # lit's too: no collection is set
LINKED = "link"                         # lit's too: it is reached through a link, so it doesn't use the collection
NO_LIT, OLD_LIT = "no lit", "old lit"   # the kit's own: as without a collection
HERE, ARRIVING, GONE, NO, UNREADABLE = "here", "arriving", "gone", "no", "unreadable"       # lit's words for a file
PROJECT, STAYS, KIND = "project", "stays", "kind"       # of lit's words for a file not taken: the project stores it
SHA_RE = re.compile(r"[0-9a-f]{64}")
SAYS_IN = re.compile(r"""^\s*collection\s*=\s*["']in["']""", re.M)


class Stored(NamedTuple):
    """Where lit says a file is: its state, its path when it is here, when it was first stored (the time of its first
    `file` event), and the time of the file in the collection's folder."""
    state: str
    path: Path | None = None
    first: str = ""
    stored: str = ""


class Shared(NamedTuple):
    """What lit said of a project and its files. `state`: lit's word for the project, NO_LIT, OLD_LIT, or "" when there
    was no file to ask for; `why` it isn't IN, in words; `folder`: the collection's, when it is IN; `files`: each
    SHA-256 that was asked for; `had`: those that files in the project's own folders have."""
    state: str = ""
    why: str = ""
    folder: Path | None = None
    files: dict[str, Stored] = {}
    had: frozenset = frozenset()


def version(lit: Path) -> str:
    """The version in lit's plugin.json; "" when it can't be read."""
    try:
        return str(json.loads((lit / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def number(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def says_in(lib) -> bool:
    """Whether lit.toml, at the top of the main checkout's repository, says that the project is in the collection. lit
    itself is what reads it; this is for the commands that don't ask lit, or can't."""
    top = lib.home.parents[len(Path(lib.prefix).parts) - 1] if lib.prefix else lib.home
    try:
        return SAYS_IN.search((top / "lit.toml").read_text(encoding="utf-8", errors="replace")) is not None
    except OSError:
        return False


def has_collected(lib) -> bool:
    """Whether this computer's record has a file that is only in the collection."""
    return any(x.get("collected") for x in lib.record.own.values())


def which_lit() -> tuple[Path | None, str, str]:
    """(lit, NO_LIT or OLD_LIT, why) when the lit found can't say where a project's files are in the collection: it
    isn't found, or is older than NEEDED; (lit, "", "") when it can."""
    lit = find_lit()
    found = version(lit) if lit else ""
    if number(found) >= number(NEEDED):
        return lit, "", ""
    return lit, OLD_LIT if lit else NO_LIT, f"lit {found or 'of unknown version'} is too old" if lit else \
        "lit isn't found"


def ask(lib, which: str = "away", only: set[str] | None = None, wait: float | None = None,
        given: set[str] | None = None) -> Shared:
    """lit's answer for the library's files that no file in its folders has (`away`), for those that are in its folders
    (`here`), or for `all`. With `only`, for the ones of these SHA-256s that the rows or the record name: no file in the
    folders is read then. With `given`, for these too, and lit is asked about the project also when they are none."""
    lit, state, why = which_lit()
    if state:
        if says_in(lib) or has_collected(lib):
            print(f"sources: {why}: lit {NEEDED} is needed to find this project's files in lit's collection",
                  file=sys.stderr)
        return Shared(state, why)
    folders = (lib.home / "notes", lib.lit, lib.lit / "pdfs", lib.lit / "sources")
    if link := next((d for d in folders if d.is_symlink()), None):              # as lit says of a run
        return Shared(LINKED, f"{link} is a link, and lit's collection reads nothing through a link")
    named = {sha for _, sha in lib.pairs()}
    had = frozenset(lib.sha_of(p) for p in lib.in_folders().values() if p.is_file() and not p.is_symlink()) \
        if only is None else frozenset()
    wanted = named & only if only is not None else {"away": named - had, "here": had, "all": named | had}[which]
    asked = sorted(sha for sha in wanted | (given or set()) if SHA_RE.fullmatch(sha))
    if not asked and given is None:
        return Shared(had=had)
    out = run_lit(lit, ["collection", "path", "--stdin", "--project-dir", str(lib.home), "--json"],
                  "".join(f"{sha}\n" for sha in asked), WAIT_S if wait is None else wait,
                  "didn't say where this project's files are in its collection")
    return remember(lib, answer(out, asked)._replace(had=had))


def remember(lib, shared: Shared) -> Shared:
    """The answer, whose files the library doesn't read again: lit read them just now."""
    for sha, f in shared.files.items():
        if f.path:
            lib.read_already(f.path, sha)
    return shared


def need(lib, given: set[str]) -> Shared:
    """lit's answer for a command that is about to store the `given` file. It stops the command (exit 2) while the
    project's files go to a collection that can't be used here now: a file stored in the project instead would make two
    places again. A project without such a file goes on without lit, so that a coauthor's lit.toml stops no one."""
    shared = ask(lib, given=given)
    if shared.state == UNREACHABLE:
        raise KitError(f"{shared.why}. This project's new files go to lit's collection, so nothing was stored: mount "
                       "or sync its folder, or correct the setting or the lit.toml named here, then run this again")
    if shared.state in (NO_LIT, OLD_LIT) and has_collected(lib):
        raise KitError(f"{shared.why}, and files of this project are only in lit's collection, so nothing was stored: "
                       f"install lit {NEEDED} or later, then run this again")
    return shared


def put(lib, sha: str, name: str, src: Path | None = None, named: bool = False) -> tuple[str, str]:
    """The library's file `name`, whose bytes `src` has, stored in the collection; without `src`, the file that is there
    already gets that name too. ("", "") when lit took it, else lit's word for why not, and the reason for the user.
    lib.shared then has where the file is.

    `named`: the user gave this very file to `add`. Only then does lit follow a link to it, and the place that the file
    really is in decides (collection wiring spec §10, question 1). A path that a command met in a folder never is."""
    return put_many(lib, [(sha, name, src)], named)[name]


def put_many(lib, items: list[tuple[str, str, Path | None]], named: bool = False,
             wait: float | None = None) -> dict[str, tuple[str, str]]:
    """Files of the library, each (sha256, name, where its bytes are), stored in the collection by one call of lit, as
    put() stores one. For each name ("", "") when lit took it, else lit's word for why not, and the reason."""
    rel = lib.lit.relative_to(lib.home)
    lines = [{"sha256": sha, "name": (rel / name).as_posix(), **({"path": str(src)} if src else {}),
              **({"named": True} if named else {})} for sha, name, src in items]
    out = run_lit(find_lit(), ["collection", "put", "--stdin", "--project-dir", str(lib.home), "--json"],
                  "".join(json.dumps(x) + "\n" for x in lines), WAIT_S if wait is None else wait,
                  "didn't finish storing the file in its collection" if len(items) == 1 else
                  "didn't finish storing the library's files in its collection")
    got = answer(out, list(dict.fromkeys(sha for sha, _, _ in items)))
    why = {}
    try:
        files = json.loads(out)["files"]
        for (sha, name, _), x in zip(items, lines):
            refused = files[sha]["refused"].get(x["name"])
            why[name] = (str(refused["code"]), str(refused["why"])) if refused else ("", "")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise unread(e) from None
    if got.state != IN:                                                 # since the first question
        raise KitError(f"nothing was stored: {got.why}; run this again")
    lib.shared = remember(lib, lib.shared._replace(files={**lib.shared.files, **got.files}))
    return why


def restore(lib, items: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Files of the library, each (sha256, name), copied back out of the collection by lit, each copy checked and never
    over another file, whatever the project says of the collection now. For each (sha256, name) "" when the file is
    there now, else why not, in lit's words: one name can be given to two files, of which lit copies one."""
    rel = lib.lit.relative_to(lib.home)
    lines = [{"sha256": sha, "name": (rel / name).as_posix()} for sha, name in items]
    out = run_lit(find_lit(), ["collection", "restore", "--stdin", "--project-dir", str(lib.home), "--json"],
                  "".join(json.dumps(x) + "\n" for x in lines), MOVE_S,
                  "didn't finish copying the library's files back out of its collection")
    why = {}
    try:
        files = json.loads(out)["files"]
        for (sha, name), x in zip(items, lines):
            done, refused = files[sha]["restored"], files[sha]["refused"]
            why[sha, name] = "" if x["name"] in done else str(refused[x["name"]])
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise unread(e) from None
    return why


def runs(action: str, folders: list[Path], *flags: str) -> int:
    """`lit collection <action> <run>... <flags>` for the project's lit runs: what lit prints is passed on as it is, and
    its exit is the caller's to read. Only lit reads and deletes a run's PDFs (collection wiring spec §5.2)."""
    lit = find_lit()
    if lit is None:
        raise KitError("lit isn't found")
    try:
        done = subprocess.run([str(lit / "bin" / "lit"), "collection", action, *map(str, folders), *flags], input="",
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=MOVE_S,
                              env={**os.environ, "LIT_PYTHON": sys.executable})
    except subprocess.TimeoutExpired:
        raise KitError(f"lit didn't finish `collection {action}` of the runs in {MOVE_S:g} s; run this again") from None
    except OSError as e:
        raise KitError(f"lit couldn't be started: {e}") from None
    print(done.stdout, end="")
    sys.stderr.write(done.stderr)
    return done.returncode


def extract(sha: str) -> str:
    """The text of a stored file made, so that it can be searched; "" or why there is none. The file is stored whatever
    comes of it, so trouble is no error."""
    start = f"extract: {sha}: "
    try:
        out = run_lit(find_lit(), ["collection", "extract", sha], "", EXTRACT_S, "didn't finish reading its text")
    except KitError as e:
        return str(e)
    return next((x.removeprefix(start) for x in out.splitlines() if x.startswith(start)), "")


def run_file(run: Path, wid: str) -> tuple[Path | None, str, str]:
    """(where the PDF of a lit run's paper can be opened, the paper's ID now, why it can't be), as `lit path` says."""
    out = run_lit(find_lit(), ["path", str(run), wid], "", WAIT_S, f"didn't say where {wid}'s PDF is")
    first = re.match(r"(W\d+): (.*)", out)
    if not first:
        raise unread(ValueError("no paper in it"))
    now, said = first.groups()
    return (Path(said), now, "") if Path(said).is_absolute() else (None, now, said)


def run_lit(lit: Path, args: list[str], text: str, wait: float, late: str) -> str:
    """What `lit <args>` prints, with `text` on its input. What it says on its error output is passed on. `late`: what
    it didn't do in time."""
    try:
        done = subprocess.run([str(lit / "bin" / "lit"), *args], input=text, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=wait,
                              env={**os.environ, "LIT_PYTHON": sys.executable})
    except subprocess.TimeoutExpired:
        raise KitError(f"lit {late} in {wait:g} s; run this again") from None
    except OSError as e:
        raise KitError(f"lit couldn't be started: {e}") from None
    if done.returncode:
        raise KitError("; ".join(done.stderr.split("\n")).strip("; ") or f"lit exited {done.returncode}")
    sys.stderr.write(done.stderr)
    return done.stdout


def answer(text: str, asked: list[str]) -> Shared:
    """lit's JSON, read: every file that was asked for has its answer when the project is IN."""
    try:
        got = json.loads(text)
        project, files = got["project"], got["files"]
        state, folder = str(project["state"]), project.get("collection")
        found = {sha: Stored(str(files[sha]["state"]), Path(files[sha]["path"]) if files[sha]["path"] else None,
                             files[sha].get("first") or "", files[sha].get("stored") or "")
                 for sha in (asked if state == IN else ())}
        return Shared(state, str(project.get("why") or ""), Path(folder) if folder else None, found)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise unread(e) from None


def unread(e: Exception) -> KitError:
    return KitError(f"lit's answer about its collection can't be read ({type(e).__name__}: {e})")


def takes(path: Path) -> bool:
    """Whether the collection takes a file: a PDF, or a Word file that lit can read (lit_collection_text.kind_of)."""
    what = kind(path)
    if what != "word":
        return what == "pdf"
    with contextlib.suppress(zipfile.BadZipFile, ValueError):
        with zipfile.ZipFile(path) as z:
            return "word/document.xml" in z.namelist()
    return path.suffix.lower() == ".doc"


def inside(real: Path, folder: Path | None) -> bool:
    """Whether a path, its folders' links followed, is in lit's collection: in the folder that lit named, or in one
    that looks like a collection, since lit isn't asked in every command and doesn't always name the folder."""
    return folder is not None and real.is_relative_to(folder.resolve()) or any(
        (d / "files").is_dir() and any((d / "index").glob("c-*.jsonl")) for d in real.parents)
