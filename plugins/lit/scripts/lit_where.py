"""Whether a project uses lit's collection, and where a file of the collection is (collection wiring spec §2). Standard
library only; Python 3.11+.

- **A project uses the collection** when one is set, the project is declared in, this checkout isn't blocked by a later
  `project-out`, and the folder isn't reached through a link. use() says so for a folder, or why not. Otherwise lit
  works in the project's folders alone.
- **A project that went out** is out in every checkout that shares a root commit with it, a clone or a copy under
  another name too: what is hidden of it (lit_collection_papers.hiding) isn't written again from there (blocked), until
  that checkout's own declaration is newer. mark() tells the other computers that a project went out, or came back in.
- **A file's place** is told by its SHA-256, from the folder and the index files: `here` (the file is there, and its
  bytes match its name), `gone` (one of this computer's own events says that it was whole here: it was deleted or
  changed since, or isn't synced back yet), `arriving` (another computer's, not synced here yet), `no` (no event names
  it) or `unreadable` (it is there, and can't be read). A link in files/ is no file of the collection.
- **`whole`** on a `file` event says whether the file was whole here when the event was written. An event of this
  computer from before lit 0.8.0 lacks it, and counts as whole.
- **The database is never opened:** the index files are read line by line, which takes a fraction of the time.
- **A folder that can't be reached** (or settings or a lit.toml that can't be read: then lit can't tell) stops a command
  that would store a file (need), before it downloads or changes one. A file stored in the project instead would make
  two places again. Commands that only read go on, and name what they can't open."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_paths  # noqa: E402
import lit_project  # noqa: E402
import lit_retrieval  # noqa: E402
from lit_collection_papers import computer_of, hiding, order, same_project  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import iso_ms, moment  # noqa: E402

IN, OUT, UNDECLARED, BLOCKED, LINK, UNSET, UNREACHABLE = STATES = (
    "in", "out", "undeclared", "blocked", "link", "unset", "unreachable")
HERE, GONE, ARRIVING, NO, UNREADABLE = ("here", "gone", "arriving", "no", "unreadable")
AWAY = {GONE: "gone from the collection, or not synced back yet", ARRIVING: "not synced here yet"}      # in words
READ = ("file", "paper", "project-out", "project-in")       # the kinds of event that these answers are made from


class Answer(NamedTuple):
    """Where a file of the collection is: its path when it is here, the time of the first `file` event about it (from
    any computer), and the time of the file in files/."""
    state: str
    path: Path | None = None
    first: str | None = None
    stored: str | None = None


class Index:
    """The collection's `file` events by SHA-256, and what its projects declared, each by time: read from the index
    files, or taken from `events`, which a command that opened the database has already."""

    def __init__(self, coll, events: list[dict] | None = None):
        self.me = coll.computer()
        if events is None:
            events = read_index(coll)
        self.files: dict[str, list[dict]] = {}
        self.marks: list[dict] = []
        self.named: list[dict] = []             # the projects that a file's or a paper's event names, each once
        for e in sorted((e for e in events if e["kind"] in READ), key=order):
            if e["kind"] == "file":
                self.files.setdefault(e["sha256"], []).append(e)
            if e["kind"] in ("file", "paper"):
                project = e.get("project") or e["from"].get("project")
                if project and project not in self.named:
                    self.named.append(project)
            else:
                self.marks.append(e)

    def hidden(self, project: dict) -> bool:
        """Whether a project is out: a `project-out` hides it."""
        return bool(hiding(self.marks, project))

    def own(self, sha: str) -> list[dict]:
        """This computer's `file` events about a file."""
        return [e for e in self.files.get(sha, ()) if computer_of(e) == self.me]

    def missing(self, sha: str) -> str:
        """Why a file that isn't whole here isn't: gone, arriving or no."""
        if any(e.get("whole", True) for e in self.own(sha)):
            return GONE
        return ARRIVING if sha in self.files else NO


def read_index(coll) -> list[dict]:
    """Every computer's events of the kinds READ, bad and unfinished lines skipped as the database skips them."""
    out = []
    for path in sorted(coll.index.iterdir()):
        if lit_collection.INDEX_RE.fullmatch(path.name):
            try:
                out += [e for e in lit_collection.read_lines(path, 0)[0] if e["kind"] in READ]
            except FileNotFoundError:           # a synced file replaced just now
                continue
    return out


def whole_now(coll, index: Index) -> int:
    """A new `file` event for each file that all of this computer's events call not whole (it was arriving when they
    were written) and that is whole here now, so that it is `gone`, not `arriving`, if it is ever deleted. It says what
    the latest of them says, but none about a project that is out. How many were written."""
    done = 0
    for sha in index.files:
        own = index.own(sha)
        if any(e.get("whole", True) for e in own):
            continue
        last = next((e for e in reversed(own) if not index.hidden(e["from"].get("project") or {})), None)
        try:
            if last is None or coll.file_path(sha) is None:
                continue
        except OSError:                         # it can't be read: the next command looks again
            continue
        coll.append("file", **{k: last[k] for k in ("sha256", "bytes", "ext", "pages", "own", "from") if k in last},
                    whole=True)
        done += 1
    return done


def blocked(p: lit_project.Project, index: Index) -> str | None:
    """Why a checkout of a project declared in writes nothing of it (collection spec §2.6): a `project-out` hides it,
    its own or that of a project with the same root commit, and this checkout's lit.toml was last committed before
    that event (lit_project.declared_since): an older branch, or an `in` not committed since. None when it may
    write."""
    outs = hiding(index.marks, p.ident) if p.in_ else []
    if not outs:
        return None
    since, last = lit_project.declared_since(p), outs[-1]
    went_out = moment(last["time"])
    if since is not None and since > went_out.replace(microsecond=0):   # a commit's time has whole seconds: a later
        return None                                                       # second, so a tie stays out (fail closed)
    other = last["project"]["name"]
    who = "" if other == p.name else f"a project with the same first commit, {other}, "
    return (f"{who}was declared out on {went_out.date().isoformat()} (by {last['id'].split(':')[0]}), and this "
            f"checkout's {lit_project.FILE} was last committed before that (an older branch, or an `in` not committed "
            f"since); to bring the project back in, commit a change to its {lit_project.FILE} here")


def mark(coll, index: Index, p: lit_project.Project) -> str | None:
    """A project's declaration, told to every computer (collection spec §2.6): `project-out` for a project declared out
    that the index still shows, with the commit that declared it out (lit_project.out_commit); `project-in` for one
    declared in whose own latest `project-out` or `project-in` is a `project-out`, from a checkout that isn't blocked.
    Another project's `project-out` is never undone from here: status shows it. An `out` on a branch from before the
    project joined takes nobody out (lit_project.outdated_out). The kind written, or None. A project with no
    declaration writes nothing."""
    if p.name is None or p.declared is None:
        return None
    if p.declared == "out":
        if index.hidden(p.ident) or not any(same_project(x, p.ident) for x in index.named) \
                or lit_project.outdated_out(p):
            return None
        coll.append("project-out", project=p.ident, commit=lit_project.out_commit(p))
        return "project-out"
    last = next((e for e in reversed(index.marks) if same_project(e["project"], p.ident)), None)
    if last is None or last["kind"] == "project-in" or blocked(p, index) is not None:
        return None
    coll.append("project-in", project=p.ident)
    return "project-in"


class Use(NamedTuple):
    """Whether a folder's project uses the collection: one of STATES, why it doesn't in words ("" for `in`), its
    project when lit could tell, and for `in` the collection and its index."""
    state: str
    why: str
    project: lit_project.Project | None = None
    coll: lit_collection.Collection | None = None
    index: Index | None = None

    @property
    def uses(self) -> bool:
        """Whether the project's files are in the collection, also while its folder can't be reached: what its run's
        log names is then the paper's file, wherever that is."""
        return self.state in (IN, UNREACHABLE)

    def answer(self, sha: str) -> Answer:
        """Where the file with this SHA-256 is, in the collection of a project that is `in`. Its bytes are read once a
        command (lit_retrieval.digest)."""
        if not lit_collection.SHA_RE.fullmatch(sha):        # a run's log is a file: what it says is checked
            return Answer(NO)
        events = self.index.files.get(sha)
        first, unread = events[0]["time"] if events else None, False
        for path in (self.coll.files / f"{sha}.{ext}" for ext in lit_collection.EXTENSIONS):
            try:
                if lit_collection.stored(path) and lit_retrieval.digest(path) == sha:
                    stored = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
                    return Answer(HERE, path, first, iso_ms(stored))
            except FileNotFoundError:           # it went just now
                continue
            except OSError:
                unread = True
        return Answer(UNREADABLE if unread else self.index.missing(sha), None, first)


def use(path: Path) -> Use:
    """Whether the project of a folder (a run, a library, a project's own folder) uses the collection. It never raises:
    settings or a lit.toml that can't be read give `unreachable`, since lit can't tell then."""
    try:
        folder = lit_paths.collection_dir()
    except LitError as e:
        return Use(UNREACHABLE, f"lit's settings can't be read ({e})")
    if folder is None:
        return Use(UNSET, "no collection is set")
    link = lit_project.through_link(path)
    if link is not None:
        return Use(LINK, lit_project.link_said(path, link))
    try:
        p = lit_project.project_of(path)
    except LitError as e:
        return Use(UNREACHABLE, f"the project's declaration can't be read ({e})")
    if p.name is None:
        return Use(UNDECLARED, f"lit can't tell its project ({p.why})", p)
    if p.declared is None:
        return Use(UNDECLARED, f"{p.name} hasn't declared whether it is in lit's collection", p)
    if p.declared == "out":
        return Use(OUT, f"{p.name} is declared out of lit's collection", p)
    try:
        coll = lit_collection.Collection(folder)
        index = Index(coll)
    except (LitError, OSError) as e:
        return Use(UNREACHABLE, str(e), p)
    why = blocked(p, index)
    if why:
        return Use(BLOCKED, f"{p.name} is declared in here, but {why}", p)
    return Use(IN, "", p, coll, index)


def of(store) -> Use:
    """use() of a run's folder, asked once a command."""
    if store.use is None:
        store.use = use(store.run)
    return store.use


def need(store) -> Use:
    """What a command that stores a run's files asks before it downloads or changes one: LitError (exit 2) while the
    run's project uses a collection that can't be used here now."""
    u = of(store)
    if u.state == UNREACHABLE:
        raise LitError(f"{u.why}. This run's PDFs go to lit's collection, so no file was downloaded or changed: mount "
                       "or sync its folder, or correct the setting named here, then run this again")
    return u
