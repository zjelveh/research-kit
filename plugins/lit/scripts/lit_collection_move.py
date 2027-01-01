"""`lit collection collect` and `restore` (collection wiring spec §5): the PDFs that a run had in its pdfs/ folder
before its project used lit's collection. Standard library only; Python 3.11+.

- **collect** writes what the run has and the collection lacks (lit_collection_runs.sync), then says which PDFs of
  pdfs/ aren't there, and why. It changes no file of the run.
- **collect --delete** counts the old copies: how many can go, their size, and what stays with the reason. It deletes
  nothing and writes nothing in the run.
- **collect --delete --yes** deletes them. This is the only place in lit that deletes a kept PDF (_delete), and no PDF
  may be lost: each file is looked at again right before its deletion, whatever the count said, with the run's records,
  the project's declaration and the collection's index read again. Each of CONDITIONS gives the reason that a file
  stays, "" when it may go. What can't be checked counts as a reason.
- **What stops it:** only a file whose bytes change while they are read, or before the file is deleted (Changed, exit
  1). Every other reason leaves that one file. A run that another command is using, or with an open full-text batch
  (its agents have the PDFs' paths), is left out and named. A run with a link among its files is refused, as by sync.
- **The text and page image** of a deleted PDF get the names that they have for a file of the collection
  (lit_runfiles.stem), before the PDF goes: after a stop in between, the PDF has no text and gets one again, and no
  text is left that a later file could take for its own.
- **restore** copies a run's PDFs back out of the collection, each copy checked, never over a file: a paper's file as
  pdfs/<W>.pdf, after the second look (lit_runfiles.doubt), its earlier ones as .prev copies. A file that a person
  refused stays out. It works whatever the project says of the collection, and only for the SHA-256s that the run's own
  lines name. `restore --stdin` does the same for the names and SHA-256s that it is given, and can't tell whose they
  are: its caller, the kit, asks only for files that the project's own records name. An empty file under a name counts
  as no file (lit_collection.take_name)."""
from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from datetime import timedelta
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_collection_put  # noqa: E402
import lit_collection_runs  # noqa: E402
import lit_pdf  # noqa: E402
import lit_places  # noqa: E402
import lit_project  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_runfiles  # noqa: E402
import lit_store  # noqa: E402
import lit_where  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import BESIDE, Busy, Store, free_stem, has_file  # noqa: E402

NAME_RE = re.compile(r"(W\d{4,})(\.prev(?:-W\d{4,})?(?:-\d+)?)?\.pdf")       # a paper's file, or an earlier one
DAY = timedelta(hours=24)
SHOWN = 20                                      # names after a reason
OTHER_BYTES = "the collection has its name with other bytes (a copy that is arriving, or was changed), or as a link"
THEIRS = "it came from a project that isn't in lit's collection"
NO_LINE = "no line of the run's log names it"


class Changed(LitError):
    """A file's bytes changed while the command read them, or between its last look and the deletion."""
    exit_code = 1


# -- one PDF, and what is read of it -----------------------------------------------------------------------------------

def _mark(path: Path) -> tuple:
    """What tells that another file took a name, or that its bytes were written again."""
    s = os.lstat(path)
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


class Case:
    """One PDF of a run's pdfs/, with the run's records as `store` reads them. What the conditions read of the file and
    of the collection's is read once, from the first byte to the last, and never from what lit remembers of it."""

    def __init__(self, store, pdf: Path):
        self.store, self.pdf, self.use = store, pdf, lit_where.of(store)
        m = NAME_RE.fullmatch(pdf.name)
        self.wid, self.earlier = (m[1], m[2] is not None) if m else ("", False)
        self._read: dict[Path, tuple[tuple, str]] = {}

    def read(self, path: Path) -> str:
        """The SHA-256 of a file's bytes now."""
        if path not in self._read:
            was = _mark(path)
            sha = lit_retrieval.sha256(path)
            if _mark(path) != was:
                raise self._changed(path)
            self._read[path] = was, sha
        return self._read[path][1]

    def unchanged(self) -> None:
        """Raises Changed when a file isn't the one that was read."""
        for path, (was, _) in self._read.items():
            try:
                now = _mark(path)
            except FileNotFoundError:
                now = None
            if now != was:
                raise self._changed(path)

    def _changed(self, path: Path) -> Changed:
        return Changed(f"{path} changed while lit read it. {self.pdf} isn't deleted, and the command stops here: run "
                       "it again")

    @property
    def sha(self) -> str:
        return self.read(self.pdf)

    @property
    def stored(self) -> Path:
        """Where the collection has a file with these bytes, when it has one."""
        return self.use.coll.files / f"{self.sha}.pdf"


# -- why a PDF stays (§5.2) --------------------------------------------------------------------------------------------
# Each gives the reason, or "" when it has none. They are asked in the order of CONDITIONS: a later one counts on what
# an earlier one found.

def no_use(c: Case) -> str:
    """The run's project uses the collection."""
    return "" if c.use.state == lit_where.IN else f"the run doesn't use lit's collection now: {c.use.why}"


def a_link(c: Case) -> str:
    """No link among the run's files, the PDF included."""
    if lit_collection_runs.run_link(c.store.run) is not None:
        return "there is a link among the run's files, and lit's collection reads nothing through a link"
    return "" if stat.S_ISREG(os.lstat(c.pdf).st_mode) else "it isn't a file"


def odd_name(c: Case) -> str:
    """The name is one that lit gives, for a paper of the run."""
    if not c.wid:
        return "lit gives no file a name like this one"
    return "" if c.wid in c.store.cached("works", c.store.works) else "works.csv has no paper with this ID"


def no_record(c: Case) -> str:
    """The run's lines lead to the file: pdfs/<W>.pdf is the file that the paper has now, and a .prev copy was filed for
    the paper, so that `restore` brings it back."""
    mine = lit_runfiles.filed(c.store).get(c.wid, {})
    if c.earlier:
        if (c.wid, c.sha) in c.store.cached("refused", lambda: lit_retrieval.refused(c.store)):
            return "a person said that it isn't the paper"
        return "" if c.sha in mine else NO_LINE
    now = lit_runfiles.sha_on(lit_runfiles.line_of(c.store, c.wid))
    if c.sha != now:
        return "it isn't the paper's current file" if c.sha in mine else \
            "its bytes aren't the ones that the run's log names (a PDF that was changed since, such as one with " \
            "notes)" if now else NO_LINE
    return "" if has_file(c.store.cached("works", c.store.works)[c.wid]["retrieval"]) else \
        "the paper's retrieval doesn't say that it has a file (`lit merge` finishes a command that stopped)"


def it_stays(c: Case) -> str:
    """It isn't a file of a project that is out, which its line says."""
    stay = c.store.cached("staying", lambda: lit_collection_runs.staying(lit_collection_runs.kept_lines(c.store)))
    return THEIRS if c.sha in stay else ""


def in_git(c: Case) -> str:
    """git doesn't track it. A run outside git has no .git on the way up; where there is one, git has to answer."""
    folder = c.pdf.resolve().parent
    if not any(_there(f / ".git") for f in (folder, *folder.parents)):
        return ""
    tracked = lit_project._git(folder, "ls-files", "-z", "--", f":(literal){c.pdf.name}")
    return "git can't say whether it tracks it" if tracked is None else "git tracks it" if tracked else ""


def _there(path: Path) -> bool:
    """Whether a name is there, a broken link too. A folder that can't be read raises OSError."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def not_collected(c: Case) -> str:
    """The collection's file is here, a file and not a link, and its bytes, read now, are the same."""
    try:
        whole = stat.S_ISREG(os.lstat(c.stored).st_mode) and c.read(c.stored) == c.sha
    except FileNotFoundError:
        return {lit_where.GONE: "it is gone from the collection, or not synced back yet",
                lit_where.ARRIVING: "it is in the collection, not synced here yet",
                lit_where.NO: "the collection doesn't have it"}[c.use.index.missing(c.sha)]
    return "" if whole else OTHER_BYTES


def one_file(c: Case) -> str:
    """The two are two files on the disk, not two names of one."""
    return "it and the collection's file are one file on the disk" if os.path.samefile(c.pdf, c.stored) else ""


def new_there(c: Case) -> str:
    """The collection has had it for a day by its first `file` event, from any computer."""
    first = c.use.index.files.get(c.sha)
    try:
        old = bool(first) and lit_store._now() - lit_store.moment(first[0]["time"]) >= DAY
    except (ValueError, OverflowError):
        old = False
    return "" if old else "the collection has had it for less than 24 hours, or doesn't say since when"


def just_stored(c: Case) -> str:
    """The same by the time of the file in files/: an old event can name a file that was stored a moment ago."""
    age = lit_store._now().timestamp() - (when := os.lstat(c.stored).st_mtime)
    return "" if when > 0 and age >= DAY.total_seconds() else \
        "the collection's copy was stored less than 24 hours ago, or its time can't be read"


def not_used(c: Case) -> str:
    """From the collection the paper's current file would still be used, and `restore` would copy it: it passes the
    second look (§3.1), which a file in the run isn't given. That file can be a .prev copy too."""
    line = lit_runfiles.line_of(c.store, c.wid)
    if c.sha != lit_runfiles.sha_on(line):
        return ""
    f = lit_runfiles.PaperFile(c.wid, c.sha, c.stored, lit_runfiles.COLLECTION, line=line)
    why = lit_runfiles.doubt(c.store, f)
    return f"from the collection it wouldn't be used: {why}" if why else ""


CONDITIONS = (no_use, a_link, odd_name, no_record, it_stays, in_git, not_collected, one_file, new_there, just_stored,
              not_used)


def why_it_stays(c: Case) -> str:
    """The first reason that a PDF stays, "" when every condition holds. One that can't be checked is a reason too."""
    for condition in CONDITIONS:
        try:
            why = condition(c)
        except OSError as e:
            why = f"lit can't check it ({e.strerror or e})"
        if why:
            return why
    return ""


# -- the deletion ------------------------------------------------------------------------------------------------------

def _delete(c: Case) -> None:
    """Deletes a PDF that why_it_stays() let go, when it and the collection's file are still the files that were read.
    No other function of lit deletes a kept PDF, and only _let_go() calls this one."""
    c.unchanged()
    os.unlink(c.pdf)


def _let_go(c: Case) -> str:
    """A PDF deleted, its text and page image first given the names for a file of the collection, which say its SHA-256:
    a stop in between leaves a PDF without a text, never a text without its PDF. "" or why it stays after all."""
    try:
        for ext in BESIDE:
            have, to = (c.pdf.with_name(f"{stem}{ext}") for stem in (c.pdf.stem, lit_runfiles.stem(c.wid, c.sha)))
            if have.is_file():
                if to.exists():
                    have.unlink()
                else:
                    os.replace(have, to)
        _delete(c)
    except OSError as e:
        return f"it can't be deleted ({e.strerror or e})"
    return ""


# -- lit collection collect --------------------------------------------------------------------------------------------

def pdfs_of(run: Path) -> list[Path]:
    """The PDFs directly in a run's pdfs/, in order. rejected/ and lit's temporary copies aside."""
    folder = run / "pdfs"
    return sorted(p for p in folder.iterdir() if p.suffix.lower() == ".pdf" and not p.name.startswith(".")
                  and not p.is_dir()) if folder.is_dir() else []


def counted(n: int) -> str:
    return f"{n} {'PDF' if n == 1 else 'PDFs'}"


def size_said(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{n} bytes"


def in_dropbox(path: Path) -> Path | None:
    """The Dropbox folder that a path is in, None when lit sees none: a folder on the way whose name starts with
    Dropbox, as its program names it, or that contains one of the program's own files (.dropbox, .dropbox.cache). The
    account's settings are in a folder .dropbox, which isn't one."""
    path = path.resolve()
    return next((f for f in (path, *path.parents) if f.name.startswith("Dropbox") or (f / ".dropbox").is_file()
                 or (f / ".dropbox.cache").is_dir()), None)


class Tally:
    """What becomes of a run's PDFs: how many go, their bytes, and those that stay by reason."""

    def __init__(self):
        self.gone, self.bytes, self.stay = 0, 0, {}

    def add(self, pdf: Path, size: int, why: str) -> None:
        if why:
            self.stay.setdefault(why, []).append(pdf.name)
        else:
            self.gone, self.bytes = self.gone + 1, self.bytes + size

    def reasons(self) -> list[str]:
        return [f"  {counted(len(names))}: {why}: {', '.join(names[:SHOWN])}"
                + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")
                for why, names in sorted(self.stay.items(), key=lambda x: -len(x[1]))]

    def said(self, yes: bool) -> str:
        left = sum(map(len, self.stay.values()))
        return ("deleted " if yes else "") + f"{counted(self.gone)} ({size_said(self.bytes)})" \
            + ("" if yes else " can be deleted") + (f"; {left} {'stays' if left == 1 else 'stay'}:" if left else "")


def missing(run: Path, use: lit_where.Use) -> Tally:
    """The PDFs of a run that aren't in the collection after a sync, by reason; the others count as gone there."""
    tally, lines = Tally(), lit_collection_runs.kept_lines(Store(run))
    named = {c["sha256"] for c in lines if c["how"] == "kept"}
    stay = lit_collection_runs.staying(lines)
    for pdf in pdfs_of(run):
        try:
            sha = lit_retrieval.digest(pdf)
        except OSError as e:
            tally.add(pdf, 0, f"it can't be read ({e.strerror or e})")
            continue
        a = use.answer(sha)
        tally.add(pdf, 0, "" if a.state == lit_where.HERE else THEIRS if sha in stay else NO_LINE if sha not in named
                  else f"it is {lit_collection_put.said_of(a._asdict())}" if a.state == lit_where.UNREADABLE else
                  OTHER_BYTES)
    return tally


def left_out(store) -> str:
    """Why a run's PDFs aren't touched now, "" when they can be: an open batch at full text."""
    open_ = [bid for bid, b in store.batches().items() if b["stage"] == "fulltext" and not b["closed"]]
    return f"{', '.join(open_)} {'is' if len(open_) == 1 else 'are'} open at full text, and the agents have the " \
           "PDFs' paths: run this again once they are ingested or closed" if open_ else ""


def sort_out(run: Path, shared, yes: bool) -> None:
    """Counts a run's PDFs, or with `yes` deletes those that may go, and prints what became of them, also when a file
    that changed stops it. The records are read once for the count (`shared`), and for each file before a deletion."""
    tally = Tally()
    try:
        for pdf in pdfs_of(run):
            try:
                size = os.lstat(pdf).st_size
            except FileNotFoundError:
                continue                                        # it went meanwhile, not by this command
            c = Case(Store(run) if yes else shared, pdf)
            tally.add(pdf, size, why_it_stays(c) or (_let_go(c) if yes else ""))
    finally:
        print(f"collect: {run}: {tally.said(yes)}")
        print("".join(f"{line}\n" for line in tally.reasons()), end="")
    refused = len(list((run / "pdfs" / lit_retrieval.REJECTED).glob("*.pdf")))
    if refused:
        print(f"  pdfs/{lit_retrieval.REJECTED}/ isn't touched ({counted(refused)})")
    box = in_dropbox(run)
    if box and tally.gone and not yes:
        print(f"  The run is in a Dropbox folder ({box}): what is deleted here goes on every computer, and for "
              "everyone who shares the folder")


def runs_of(paths: list[Path]) -> list[Path]:
    """The run folders given, each once. LitError for a path that isn't one."""
    for path in paths:
        if not lit_places.is_run(path):
            raise LitError(f"{path}: not a lit run folder (no plan.md and records.jsonl)")
    return list(dict.fromkeys(paths))


def collect(coll, paths: list[Path], delete: bool, yes: bool) -> int:
    """`lit collection collect <run>... [--delete [--yes]]`. Exit 2 when a run is refused (its project isn't in, or
    there is a link among its files), 1 when a file changed while it was read, else 0, also when files or a run are
    left out. The others go on."""
    links = {run: lit_collection_runs.run_link(run) for run in runs_of(paths)}
    for run, link in links.items():
        if link is not None:
            print(f"collect: {run}: left as it is: {lit_project.link_said(link, link)}; {lit_project.USERS_CALL}")
    runs = [run for run, link in links.items() if link is None]
    code = 0 if len(runs) == len(links) else 2
    if delete and runs:
        lit_pdf.need()                          # the second look at a file, and what recover() finishes
    if runs:
        code = max(code, lit_collection_runs.sync(coll, runs, None))
    for run in runs:
        use = lit_where.use(run)
        if use.state != lit_where.IN:
            print(f"collect: {run}: left as it is: {use.why}")          # and sync returned 2
            continue
        away = missing(run, use)
        print(f"collect: {run}: {counted(len(pdfs_of(run)))} in pdfs/, {away.gone} of them in the collection"
              + ("; not there:" if away.stay else ""))
        print("".join(f"{line}\n" for line in away.reasons()), end="")
        if not delete:
            continue
        try:
            if yes:
                with Store.open(run, "collect") as store:
                    why = left_out(store)
                    if not why:
                        lit_retrieval.recover(store)        # first: what a stopped command left is told by its line
                        sort_out(run, store, True)
            elif lit_store.busy(run):
                why = "another command is using the run: run this again once it is done"
            else:
                store = Store(run)
                why = left_out(store)
                if not why:
                    sort_out(run, store, False)
        except Busy as e:
            why = f"{e}: run this again once it is done"
        if why:
            print(f"collect: {run}: no PDF {'was deleted' if yes else 'can be deleted now'}: {why}")
    return code


# -- lit collection restore --------------------------------------------------------------------------------------------

TAKEN = "there is another file with that name, and lit writes over none"


class Out:
    """The collection as a source of copies, for a project whatever it says of the collection."""

    def __init__(self, coll):
        self.use = lit_where.Use(lit_where.IN, "", None, coll, lit_where.Index(coll))

    def path(self, sha: str) -> tuple[Path | None, str]:
        """(the collection's file, or None and why it can't be copied)."""
        a = self.use.answer(sha)
        return a.path, "" if a.path else lit_collection_put.said_of(a._asdict())

    @staticmethod
    def copy(src: Path, sha: str, to: Path) -> str:
        """A checked copy of a file of the collection under a name that no file has, with the ordinary mode; "" or why
        there is none."""
        tmp = to.with_name(f".keep-{os.getpid()}-{sha[:12]}.pdf")
        try:
            shutil.copyfile(src, tmp)
            if lit_retrieval.sha256(tmp) != sha:
                return "it changed while it was copied: run this again"
            lit_collection.take_name(tmp, to)
        except FileExistsError:
            return TAKEN
        except OSError as e:
            return f"it can't be copied ({e.strerror or e})"
        finally:
            tmp.unlink(missing_ok=True)
        return ""


class Back:
    """What restore does in one run, whose lock it holds."""

    def __init__(self, store, out: Out):
        self.store, self.out, self.pdfs = store, out, store.run / "pdfs"
        self.copied, self.bytes, self.there, self.lines = 0, 0, 0, []

    def all(self) -> None:
        """Each paper's file, then its earlier ones, the first filed first."""
        store, filed, no = self.store, lit_runfiles.filed(self.store), lit_retrieval.refused(self.store)
        for wid in store.works():
            line = lit_runfiles.line_of(store, wid)
            now = lit_runfiles.sha_on(line)
            if now:
                self._current(wid, now, line, filed.get(wid, {}))
            for sha in filed.get(wid, {}):
                if sha != now and (wid, sha) not in no:
                    self._earlier(wid, sha)

    def _current(self, wid: str, sha: str, line: dict, mine: dict) -> None:
        """The paper's file under its name. An earlier file of the paper that has the name is set aside first, as when a
        file is replaced. Bytes that no line names stay where they are, and the paper's file comes back beside them. An
        open batch at full text keeps every PDF where it is."""
        pdf = self.pdfs / f"{wid}.pdf"
        held = lit_retrieval.digest(pdf) if pdf.is_file() else ""
        if held == sha:
            self.there += 1
            return
        src, why = self.out.path(sha)
        if src is None:
            if lit_runfiles.aside_of(self.store, wid, sha):
                self.there += 1
            else:
                self.lines.append(f"  {wid}: not copied: {why}")
            return
        why = lit_runfiles.doubt(self.store, lit_runfiles.PaperFile(wid, sha, src, lit_runfiles.COLLECTION, line=line))
        if why:
            self.lines.append(f"  {wid}: not copied: {why}")
            return
        if held in mine and not left_out(self.store):
            lit_retrieval.free_name(self.store, wid)
        if os.path.lexists(pdf) and not lit_collection.empty(pdf):
            if not self._earlier(wid, sha):
                self.lines.append(f"  {wid}: pdfs/{wid}.pdf is another file, and stays: the paper's is beside it, as "
                                  f"{getattr(lit_runfiles.aside_of(self.store, wid, sha), 'name', 'no copy')}")
            return
        for ext in BESIDE:                                  # of no file now: made again below
            (self.pdfs / f"{wid}{ext}").unlink(missing_ok=True)
        if self._copy(wid, src, sha, wid):
            lit_runfiles.beside(self.store, wid)

    def _earlier(self, wid: str, sha: str) -> str:
        """A file as a .prev copy, unless the run has it already; "" or why not."""
        pdf = self.pdfs / f"{wid}.pdf"
        if lit_runfiles.aside_of(self.store, wid, sha) or pdf.is_file() and lit_retrieval.digest(pdf) == sha:
            self.there += 1
            return ""
        src, why = self.out.path(sha)
        if src is None:
            self.lines.append(f"  {wid}: an earlier file ({sha[:12]}): not copied: {why}")
            return why
        return "" if self._copy(wid, src, sha, free_stem(self.pdfs, wid)) else "not copied"

    def _copy(self, wid: str, src: Path, sha: str, stem: str) -> bool:
        """A file under pdfs/<stem>.pdf, with the text or page image that the run has of it."""
        self.pdfs.mkdir(exist_ok=True)
        why = self.out.copy(src, sha, self.pdfs / f"{stem}.pdf")
        if why:
            self.lines.append(f"  {wid}: not copied as pdfs/{stem}.pdf: {why}")
            return False
        for ext in BESIDE:
            made = self.pdfs / f"{lit_runfiles.stem(wid, sha)}{ext}"
            if made.is_file():
                os.replace(made, self.pdfs / f"{stem}{ext}")
        self.copied, self.bytes = self.copied + 1, self.bytes + src.stat().st_size
        return True


def restore(coll, paths: list[Path]) -> int:
    """`lit collection restore <run>...`: exit 0 also when a file isn't copied, which is said; 77 when a run was busy.
    A run whose pdfs/ is a link is refused, since the copies would go where it leads."""
    runs = runs_of(paths)
    for run in runs:
        if (run / "pdfs").is_symlink():
            raise LitError(f"{run / 'pdfs'} is a link, and lit writes no copy through a link")
    lit_pdf.need()
    out, code = Out(coll), 0
    for run in runs:
        try:
            with Store.open(run, "restore") as store:
                lit_retrieval.recover(store)
                back = Back(store, out)
                try:
                    back.all()
                finally:
                    print(f"restore: {run}: {counted(back.copied)} copied back ({size_said(back.bytes)})"
                          + (f", {back.there} there already" if back.there else ""))
                    print("".join(f"{line}\n" for line in back.lines), end="")
        except Busy as e:
            print(f"restore: {e}: run this again once it is done")
            code = e.exit_code
    return code


def outside(folder: Path, name: str) -> str:
    """Why a name isn't one in a folder, "" when it is: it would leave the folder, or there is a link on the way."""
    parts = PurePosixPath(name).parts
    if PurePosixPath(name).is_absolute() or ".." in parts or not parts:
        return "it isn't a name in the project's folder"
    for n in range(1, len(parts) + 1):
        if (here := folder.joinpath(*parts[:n])).is_symlink():
            return f"{here.relative_to(folder)} is a link, and lit writes no copy through a link"
    return ""


def give(out: Out, folder: Path, name: str, sha: str) -> str:
    """A file of the collection under a name in a project's folder; "" when it is there now, or why not."""
    to = folder / name
    try:
        why = outside(folder, name)
        if why:
            return why
        if to.exists() and not lit_collection.empty(to):
            return "" if to.is_file() and lit_retrieval.sha256(to) == sha else TAKEN
        src, why = out.path(sha)
        if src is None:
            return why
        to.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"it can't be copied ({e.strerror or e})"
    return out.copy(src, sha, to)


def read_items(lines) -> list[tuple[str, str]]:
    """(SHA-256, name) per line of `restore --stdin`. A bad line stops the command before a file is written."""
    return [(sha, lit_collection_put.name_of(item, "restore", n))
            for n, item, sha in lit_collection_put.read_lines(lines, "restore")]


def restore_named(coll, project_dir: Path, as_object: bool) -> int:
    """`lit collection restore --stdin --project-dir D`: exit 0 also when a file isn't restored, which the answer says.
    The answer has the form of put's, with `restored`: the names under which the file is in the project now."""
    items, folder = read_items(sys.stdin), lit_collection_put.folder_of(project_dir)
    out = Out(coll)
    got = {sha: {**a, "restored": [], "refused": {}}
           for sha, a in lit_collection_put.answers(out.use, [sha for sha, _ in items]).items()}
    for sha, name in items:
        lit_collection_put.sort_in(got[sha]["restored"], got[sha]["refused"], name, give(out, folder, name, sha))
    use = lit_where.use(folder)
    lit_collection_put.went_out(use)
    if as_object:
        print(lit_collection_put.as_json(use, got))
        return 0
    for f in got.values():
        for name in f["restored"]:
            print(f"restore: {name}: restored")
        for name, why in f["refused"].items():
            print(f"restore: {name}: not restored: {why}")
    return 0
