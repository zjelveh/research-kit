"""`lit collection path`, `put` and `extract` (collection wiring spec §3.7): what the kit asks of lit's collection for a
project's library. Standard library only; Python 3.11+.

- **path** says for many SHA-256s at once where each file is, and whether the project uses the collection (lit_where).
  It reads the folder and the index files, never the database.
- **put** stores files under the names that they have in the project's library, and writes a `file` event when the
  project has none for the file under that name. Each line of its input is a JSON object: `sha256`, `name` (relative to
  --project-dir) and, unless the file is in the collection already, `path`, the absolute path of its bytes, which stay
  where they are.
- **A link is followed for one file only:** the one that a person named to the kit's `add`, whose line says `named`
  (the user, 2026-12-31). Its path becomes that of the file it leads to before put looks at it, so that the place the
  file really is in decides, as for any other file. A command that walks a folder never says `named`.
- **What put doesn't take**, each with the reason in words and as one of CODES: a file reached through a link; one
  whose real path is in another project that isn't in the collection (a worktree of the project's own repository is the
  project, whatever its branch says), or that a line of a run or of the kit's record near it or near --project-dir
  says came from one (lit_places), so that a private file never gets there by way of another project; a kind that lit
  doesn't keep; other bytes than the SHA-256 says; one that can't be read, or isn't there; a file of the collection that
  it knows only from projects that went out; and any file, for a project that isn't in.
- **A project's own file** (lit_places.own_place, or a line that says `own`) is stored, and its event says `own`, so
  that no other project is given it. What the user downloaded into a library's inbox/ isn't one.
- **A project that is declared out** gets its `project-out` from `path`, `put` and `restore --stdin` too, when the
  index still shows it (went_out): the kit can be the only one that runs lit there.
- **extract** makes the texts of stored files that have none.
- **--json** gives one object on one line, in ASCII, with `project` and `files`: the kit reads this shape (as_json,
  answers). A name in it is the one that was given; one that isn't UTF-8 is a bad line (name_of)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_collection_db  # noqa: E402
import lit_collection_papers  # noqa: E402
import lit_collection_text  # noqa: E402
import lit_paths  # noqa: E402
import lit_pdf  # noqa: E402
import lit_places  # noqa: E402
import lit_project  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_where  # noqa: E402
from lit_paths import LitError  # noqa: E402


CODES = (LINK, PROJECT, STAYS, KIND, BYTES, UNREADABLE, MISSING, OUT) = (
    "link", "project", "stays", "kind", "bytes", "unreadable", "missing", "out")       # why a file isn't taken


def checked(sha) -> str:
    if not isinstance(sha, str) or not lit_collection.SHA_RE.fullmatch(sha):
        raise LitError(f"{sha}: not a SHA-256 (64 digits and letters a to f, in lower case)")
    return sha


def folder_of(project_dir: Path) -> Path:
    if not project_dir.is_dir():
        raise LitError(f"--project-dir {project_dir}: no such folder")
    return project_dir


def went_out(use: lit_where.Use) -> None:
    """Tells the other computers that a project is out (lit_where.mark). It makes no folder in the collection, and
    trouble is said and stops no command."""
    if use.state != lit_where.OUT:
        return
    try:
        folder = lit_paths.collection_dir()
        if all((folder / name).is_dir() for name in lit_collection.FOLDERS):
            coll = lit_collection.Collection(folder)
            lit_where.mark(coll, lit_where.Index(coll), use.project)
    except (LitError, OSError) as e:
        print(f"lit: collection: {e}: the other computers aren't told yet that {use.project.name} is out",
              file=sys.stderr)


# -- the answers -------------------------------------------------------------------------------------------------------

def answers(use: lit_where.Use, shas) -> dict[str, dict]:
    """Each file's state, its path here, the time of its first event and the stored file's own time; {} for a project
    that isn't in."""
    out = {}
    for sha in dict.fromkeys(shas) if use.state == lit_where.IN else ():
        a = use.answer(sha)
        out[sha] = {"state": a.state, "path": str(a.path) if a.path else None, "first": a.first, "stored": a.stored}
    return out


def as_json(use: lit_where.Use, files: dict) -> str:
    return json.dumps({"project": {"state": use.state, "name": use.project.name if use.project else None,
                                   "why": use.why, "collection": str(use.coll.folder) if use.coll else None},
                       "files": files})


def said_of(a: dict) -> str:
    """A file's answer in words."""
    if a["state"] == lit_where.HERE:
        return a["path"]
    since = f" (first stored {a['first'][:10]})" if a["first"] else ""
    return {lit_where.GONE: "gone from the collection, or not synced back yet",
            lit_where.ARRIVING: "in the collection, not synced here yet",
            lit_where.UNREADABLE: "in the collection, and can't be read here",
            lit_where.NO: "not in the collection"}[a["state"]] + since


def in_utf8(lines, command: str) -> list[str]:
    """The lines of a command's input. LitError when they aren't UTF-8."""
    try:
        return list(lines)
    except UnicodeDecodeError as e:
        raise LitError(f"{command}: the input isn't UTF-8 ({e.reason})") from None


def path(shas: list[str], stdin: bool, project_dir: Path, as_object: bool) -> int:
    """`lit collection path`: exit 0 whatever the answers are."""
    asked = [checked(s) for s in shas]
    asked += [checked(line.strip()) for line in in_utf8(sys.stdin, "path") if line.strip()] if stdin else []
    use = lit_where.use(folder_of(project_dir))
    went_out(use)
    got = answers(use, asked)
    if as_object:
        print(as_json(use, got))
        return 0
    print(f"{use.project.name} uses lit's collection" if use.state == lit_where.IN else
          f"{project_dir} doesn't use lit's collection now: {use.why}")
    for sha, a in got.items():
        print(f"{sha}: {said_of(a)}")
    return 0


# -- put ---------------------------------------------------------------------------------------------------------------

def read_lines(lines, command: str):
    """(its number, the JSON object, its SHA-256) of each line of a command's input. A bad line raises LitError."""
    for n, line in enumerate(in_utf8(lines, command), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            item = None
        if not isinstance(item, dict):
            raise LitError(f"{command}: line {n}: not a JSON object")
        sha = item.get("sha256")
        if not isinstance(sha, str) or not lit_collection.SHA_RE.fullmatch(sha):
            raise LitError(f"{command}: line {n}: no SHA-256 in `sha256`")
        yield n, item, sha


def text_of(value) -> str:
    """A name or a path of the input, "" for one that can't be a file's or that isn't UTF-8: JSON has a byte of such a
    name as half a character, which no output of lit can say."""
    try:
        return value if isinstance(value, str) and b"\0" not in value.encode("utf-8") else ""
    except UnicodeEncodeError:
        return ""


def name_of(item: dict, command: str, n: int) -> str:
    """The `name` on a line of a command's input. LitError when it is no name in UTF-8."""
    name = text_of(item.get("name"))
    if not name:
        raise LitError(f"{command}: line {n}: `name` is the file's name in the project, in UTF-8 and relative to "
                       "--project-dir")
    return name


def read_items(lines) -> list[tuple[str, str, Path | None]]:
    """(SHA-256, name, path or None) per line of put's input, the path of a file that a person `named` with its links
    followed. A bad line stops the command before a file is stored."""
    out = []
    for n, item, sha in read_lines(lines, "put"):
        name, src = name_of(item, "put", n), item.get("path")
        inside = PurePosixPath(name)
        if inside.is_absolute() or ".." in inside.parts or not inside.parts:
            raise LitError(f"put: line {n}: `name` is the file's name in the project, relative to --project-dir")
        if src is not None and not Path(text_of(src)).is_absolute():
            raise LitError(f"put: line {n}: `path` is the absolute path of the file, in UTF-8")
        if not isinstance(named := item.get("named", False), bool):
            raise LitError(f"put: line {n}: `named` is true or false")
        out.append((sha, name, Path(os.path.realpath(src) if named else src) if src else None))
    return out


def sort_in(names: list, refused: dict, name: str, why) -> None:
    """A name with the file's others: taken, or refused with the reason. One that two lines give and one of them took
    is taken."""
    if why and name not in names:
        refused[name] = why
    elif not why:
        refused.pop(name, None)
        if name not in names:
            names.append(name)


def no(code: str, why: str) -> dict:
    """Why a file isn't taken: one of CODES, for a program, and the words, for a person."""
    return {"code": code, "why": why}


class Put:
    """What put does with each line, for one project that is in."""

    def __init__(self, use: lit_where.Use, project_dir: Path):
        self.use, self.coll, self.index, self.project = use, use.coll, use.index, use.project
        self.top, self.dir = PurePosixPath(self.project.rel(project_dir)), project_dir.resolve()
        self.folders: dict[Path, str] = {}
        self.marks: dict[tuple, set] = {}
        self.named = {sha: {(e["from"].get("path"), e.get("own", False)) for e in events
                            if lit_collection_papers.same_project(e["from"].get("project") or {}, self.project.ident)}
                      for sha, events in self.index.files.items()}
        self.marked = False

    def _says(self, sha: str, src: Path, mark: str) -> bool:
        """Whether a line near the file, or near the project's folder, marks these bytes (lit_places.marked)."""
        folder = src.resolve().parent
        if (folder, mark) not in self.marks:
            self.marks[folder, mark] = lit_places.marked([self.dir, folder], mark)
        return sha in self.marks[folder, mark]

    def _own(self, sha: str, src: Path) -> bool:
        """Whether a file that comes from outside the collection is a project's own."""
        real = src.resolve()
        downloads = real.parent.parts[-3:] == (*lit_places.LIBRARY, lit_places.INBOX)
        return lit_places.own_place(real) and not downloads or self._says(sha, src, "own")

    def _same_repository(self, folder: Path) -> bool:
        """Whether a folder is in a checkout that shares the git folder of --project-dir's checkout: a worktree of the
        project is the project, and the main checkout's lit.toml decides for it, also when the worktree's branch says
        otherwise or has none, since the library's files go to the main checkout (collection wiring spec §4.3)."""
        top, mine = lit_project.dot_git(folder), lit_project.dot_git(self.dir)
        return top is not None and mine is not None and \
            lit_places.git_folder(top).resolve() == lit_places.git_folder(mine).resolve()

    def _collected(self, sha: str, src: Path | None) -> bool:
        """Whether a line means the file that is in the collection already."""
        return src is None or Path(os.path.realpath(src)).parent == self.coll.files.resolve()   # a link can lead round

    def refusal(self, sha: str, src: Path | None) -> dict | None:
        """Why a file isn't taken (no); None when it is."""
        a = self.use.answer(sha)
        if a.state == lit_where.UNREADABLE:
            return no(UNREADABLE, f"it is {said_of(a._asdict())}")
        if self._collected(sha, src):
            if a.state != lit_where.HERE:
                return no(MISSING, f"it isn't in the collection here: {said_of(a._asdict())}")
            if src is not None and Path(src).resolve() != a.path.resolve():
                return no(BYTES, "its bytes aren't the ones named")
            view = lit_collection_papers.View([*self.index.marks, *self.index.files.get(sha, [])],
                                              lit_collection_papers.Here())
            return None if sha in view.files else no(OUT, "the collection has it only from projects that are out")
        link = lit_project.through_link(src)
        if link is not None:
            return no(LINK, lit_project.link_said(src, link))
        if not src.is_file():
            return no(MISSING, f"no such file: {src}")
        folder = src.resolve().parent
        if folder not in self.folders:
            self.folders[folder] = "" if self._same_repository(folder) else \
                lit_places.other_project(folder, lit_places.home(self.dir))
        if self.folders[folder]:
            return no(PROJECT, self.folders[folder])
        if self._says(sha, src, "stays"):
            return no(STAYS, "a run's log or the kit's record says that it has to stay out of lit's collection")
        same = lit_retrieval.digest(src) == sha                 # first: it says when the file can't be read
        if lit_collection_text.kind_of(src) is None:
            return no(KIND, "lit's collection takes PDFs and Word files only")
        return None if same else no(BYTES, "its bytes aren't the ones named")

    def take(self, sha: str, name: str, src: Path | None) -> dict | None:
        """Stores one file and writes its event when the project has none for it under that name, or none that says it
        is the project's own; None, or why it isn't taken (no)."""
        try:
            why = self.refusal(sha, src)
        except OSError as e:
            why = no(UNREADABLE, f"it can't be read ({e.strerror or e})")
        if why:
            return why
        collected = self._collected(sha, src)
        here = self.use.answer(sha).path if collected else src
        kind = here.suffix[1:] if collected else lit_collection_text.kind_of(src)
        try:
            whole = self.coll.store(here, sha, kind) is not None         # stored before its event is written
        except lit_collection.CollectionError as e:             # it changed since it was read just now
            return no(BYTES, str(e))
        self._mark()
        rel, own = (self.top / name).as_posix(), not collected and self._own(sha, src)
        had = self.named.setdefault(sha, set())
        if (rel, own) not in had and (rel, True) not in had:
            from lit_collection_cli import in_sources
            pages = next((e["pages"] for e in self.index.files.get(sha, ()) if e.get("pages") is not None), None)
            self.coll.append("file", sha256=sha, bytes=here.stat().st_size, ext=kind, pages=pages, whole=whole,
                             **({"own": True} if own else {}),
                             **{"from": {"project": self.project.ident, "path": rel, "sources": in_sources(rel)}})
            had.add((rel, own))
        return None

    def _mark(self) -> None:
        """A project that came back in is said to be in again, before its first event."""
        if not self.marked:
            lit_where.mark(self.coll, self.index, self.project)
        self.marked = True


def put(project_dir: Path, as_object: bool) -> int:
    """`lit collection put --stdin`: exit 0 also when a file isn't taken, which the answer says; exit 2, before a file
    is stored, for a bad line or a collection that can't be reached."""
    items, use = read_items(sys.stdin), lit_where.use(folder_of(project_dir))
    if use.state == lit_where.UNREACHABLE:
        raise LitError(f"{use.why}; no file was stored: mount or sync the collection's folder, or correct the setting "
                       "named here, then run this again")
    went_out(use)
    names: dict[str, list] = {sha: [] for sha, *_ in items}
    refused: dict[str, dict] = {sha: {} for sha, *_ in items}
    if use.state == lit_where.IN:
        use.coll.clean_parts()
        lit_where.whole_now(use.coll, use.index)
        work = Put(use, project_dir)
    for sha, name, src in items:
        why = work.take(sha, name, src) if use.state == lit_where.IN else no(OUT, use.why)
        sort_in(names[sha], refused[sha], name, why)
    if use.state == lit_where.IN:
        use = use._replace(index=lit_where.Index(use.coll))              # with the events written just now
    got = answers(use, names)
    none = dict.fromkeys(("state", "path", "first", "stored"))
    files = {sha: {**got.get(sha, none), "names": names[sha], "refused": refused[sha]} for sha in names}
    if as_object:
        print(as_json(use, files))
        return 0
    for f in files.values():
        for name in f["names"]:
            print(f"put: {name}: {said_of(f)}")
        for name, not_taken in f["refused"].items():
            print(f"put: {name}: not taken: {not_taken['why']}")
    return 0


# -- extract -----------------------------------------------------------------------------------------------------------

def extract(coll, shas: list[str]) -> int:
    """`lit collection extract`: the texts of stored files that have none, so that they can be searched. The database's
    lock is let go before a file is read."""
    shas = [checked(s) for s in dict.fromkeys(shas)]
    lit_pdf.need()
    view = lit_collection_db.current(coll).view
    read, had, left = 0, 0, []
    for sha in shas:
        stored = coll.file_path(sha)
        if stored is None:
            left.append(f"{sha}: no file here with this SHA-256")
        elif view.has_text(sha):
            had += 1
        else:
            t = lit_collection_text.ensure(coll, view, sha, stored, stored.suffix[1:])
            if t is not None and t.paged is not None:
                read += 1
            else:
                left.append(f"{sha}: " + ("a .doc file: lit doesn't read its text" if t is None else
                                          "reading it took too long" if t.timeout else "its text can't be read"))
    print(f"extract: {read} {'text' if read == 1 else 'texts'} read" + (f"; {had} had one already" if had else ""))
    for line in left:
        print(f"extract: {line}")
    return 0
