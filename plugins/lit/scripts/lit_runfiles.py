"""Where a run's PDFs are (collection wiring spec §3.1, §3.2). Standard library only; Python 3.11+.

A paper's file is known by its SHA-256, which the run's calls.jsonl says (lit_retrieval.file_lines). Its bytes can be in
the run or, in a project that uses lit's collection (lit_where), in the collection only. Every reader finds them here:

- **paper_file()**: pdfs/<W>.pdf, when it is the file that the paper's line names, or no line names one. Else, for a
  paper whose retrieval says that it has a file, the bytes on its line: in a <W>.prev* copy, then in the collection.
- **An old copy** is another file under the paper's name, in a project that uses the collection: this computer has what
  the paper had before another computer replaced or refused it. It isn't read, and is named once a command. In any
  other project pdfs/<W>.pdf is the paper's file, whatever the line says, unless a person refused it for the paper, or
  the paper has its file from another one that merged into it.
- **opened()** is for a reader that opens the file. Two branches of a project can give two papers one lit ID, and the
  line would then name the other paper's PDF: so a file from the collection that passed the identity check on its own
  is checked against the paper again, once a command. One that the check would refuse isn't used.
- **beside()**: the file's text, or a scan's first page as an image, made when it is missing. In the run they are
  <W>.txt and <W>-p1.png. For a file in the collection they are pdfs/<W>-<first 12 of the SHA-256>.txt and -p1.png: a
  text is never read as another file's, and nothing is written beside a file in the collection.
- **takes_name()** says for a merge whether the merged paper's PDF gets the kept paper's name, and **has_own()** whether
  the kept paper has a file, wherever it is.
- **filed()** is every file that a line filed for a paper: what `lit path --all` lists, `lit collection restore` brings
  back, and `lit collection collect --delete` may delete a .prev copy of.
- **to_restore()**: a project that went out of the collection can have papers whose files are only there.
- **`lit path`** prints where each paper's PDF and text are. It takes no lock and logs nothing."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_identity  # noqa: E402
import lit_paths  # noqa: E402
import lit_pdf  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_where  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import BESIDE, Store, carried, has_file  # noqa: E402

RUN, PREV, COLLECTION = "run", "prev", "collection"             # where a file can be opened
NONE, ABSENT, UNREACHABLE, DOUBT = "none", "absent", "unreachable", "doubt"        # why it can't, beside lit_where's
MISSING = (lit_where.GONE, lit_where.ARRIVING, lit_where.NO)    # the bytes can be put back from another copy
PASSED = ("doi", "pass")
AGAIN = "file it again with `lit inbox --as`"


class PaperFile(NamedTuple):
    """A paper's file: its SHA-256 ("" when it has none), its path when it can be opened here, and where it is (RUN,
    PREV, COLLECTION), or why it can't be opened, as a word and as words for the user. `old`: another file under the
    paper's name, which isn't read. `line`: the line in calls.jsonl that names the file."""
    wid: str
    sha: str
    path: Path | None
    where: str
    why: str = ""
    old: Path | None = None
    line: dict | None = None


class Beside(NamedTuple):
    """What goes with a PDF: its text, or a scan's first page. Both None for a file that can't be read."""
    text: Path | None
    image: Path | None


# -- what the run's record says ----------------------------------------------------------------------------------------

def _works(store) -> dict[str, dict]:
    return store.cached("works", store.works)


def line_of(store, wid: str) -> dict | None:
    """The line that names the paper's file."""
    return store.cached("lines", lambda: lit_retrieval.file_lines(store.calls(), store.retired()))(wid)


def sha_on(line: dict | None) -> str:
    return (line or {}).get("sha256") or (line or {}).get("file_sha256") or ""


def _logged(store) -> dict[tuple[str, str], set[str]]:
    """(paper, SHA-256) of each file that a line names for a paper or for one that merged into it: filed, confirmed or
    refused, now or before. With the IDs that the lines have, from before the merges."""
    def read() -> dict[tuple[str, str], set[str]]:
        retired, out = store.retired(), {}
        for c in store.calls():
            if c.get("by") and c.get("paper"):
                out.setdefault((store.resolve(c["paper"], retired), sha_on(c)), set()).add(c["paper"])
        return out
    return store.cached("logged", read)


def filed(store) -> dict[str, dict[str, dict]]:
    """Each paper's files that a line filed for it, or for a paper that merged into it: the SHA-256, and the last such
    line. The last filed comes last."""
    def read() -> dict[str, dict[str, dict]]:
        retired, out = store.retired(), {}
        for c in store.calls():
            if c.get("by") and c["outcome"] == "ok" and c.get("sha256") and c.get("paper"):
                mine = out.setdefault(store.resolve(c["paper"], retired), {})
                mine.pop(c["sha256"], None)
                mine[c["sha256"]] = c
        return out
    return store.cached("filed", read)


def _another(store, wid: str, sha: str, line: dict | None) -> bool:
    """Whether a file under the paper's name, whose bytes its line doesn't name, isn't the paper's in any project: a
    person refused it, or the paper has its file and its retrieval from a paper that merged into it, and this one was
    filed for another."""
    if (wid, sha) in store.cached("refused", lambda: lit_retrieval.refused(store)):
        return True
    papers = _logged(store).get((wid, sha))
    return bool(papers and line) and line["paper"] != wid and line["paper"] not in papers


def _old_copy(store, wid: str, sha: str, line: dict | None) -> bool:
    """Whether pdfs/<W>.pdf, whose bytes the paper's line doesn't name, is an old copy: it isn't the paper's in any
    project (_another), or, in one that uses the collection, the line names another file, or a person's no left the
    paper without a file and it had this one before. A file that no line ever named is the paper's. The project is
    looked at only when it matters."""
    return _another(store, wid, sha, line) \
        or (bool(sha_on(line)) or (wid, sha) in _logged(store)) and lit_where.of(store).uses


def _in_run(store, wid: str, line: dict | None) -> tuple[str, bool]:
    """(the SHA-256 of pdfs/<W>.pdf or "", whether it is an old copy)."""
    pdf = store.run / "pdfs" / f"{wid}.pdf"
    sha = lit_retrieval.digest(pdf) if pdf.is_file() else ""
    return sha, bool(sha) and sha != sha_on(line) and _old_copy(store, wid, sha, line)


def current_sha(store, wid: str) -> str:
    """The SHA-256 of the file of a paper whose retrieval says that it has one, wherever the file is: what a decision
    at full text was made on."""
    line = line_of(store, wid)
    sha, old = _in_run(store, wid, line)
    return sha_on(line) if old or not sha else sha


# -- where the bytes are -----------------------------------------------------------------------------------------------

def aside_of(store, wid: str, sha: str) -> Path | None:
    """The paper's .prev copy with these bytes."""
    return next((p for p in sorted((store.run / "pdfs").glob(f"{wid}.prev*.pdf")) if lit_retrieval.digest(p) == sha),
                None)


def _collected(store, sha: str) -> tuple[Path | None, str, str]:
    """(path, where, why not) of a file that isn't in the run."""
    use = lit_where.of(store)
    if not use.uses:
        return None, ABSENT, "it isn't on this computer"
    if use.state == lit_where.UNREACHABLE:
        return None, UNREACHABLE, f"its file isn't in the run, and lit's collection can't be reached: {use.why}"
    a = use.answer(sha)
    if a.state == lit_where.HERE:
        return a.path, COLLECTION, ""
    return None, a.state, {
        lit_where.GONE: "its file is gone from the collection, or not synced back yet",
        lit_where.ARRIVING: f"its file is in lit's collection, not synced here yet (stored {(a.first or '')[:10]})",
        lit_where.UNREADABLE: "its file is in lit's collection, and can't be read",
        lit_where.NO: "its file isn't on this computer, and lit's collection doesn't have it"}[a.state]


def located(store, wid: str, sha: str) -> tuple[Path | None, str, str]:
    """(path, where, why not) of a file that a line names for the paper, whatever the paper's retrieval says: in
    pdfs/<W>.pdf, in a .prev copy, then in the collection."""
    pdf = store.run / "pdfs" / f"{wid}.pdf"
    if pdf.is_file() and lit_retrieval.digest(pdf) == sha:
        return pdf, RUN, ""
    aside = aside_of(store, wid, sha)
    return (aside, PREV, "") if aside else _collected(store, sha)


def paper_file(store, wid: str) -> PaperFile:
    """The paper's file and where it is. Its bytes are read once a command (lit_retrieval.digest)."""
    line = line_of(store, wid)
    named, pdf = sha_on(line), store.run / "pdfs" / f"{wid}.pdf"
    sha, is_old = _in_run(store, wid, line)
    if sha and not is_old:
        return PaperFile(wid, sha, pdf, RUN, line=line if sha == named else None)
    old, value = pdf if is_old else None, (_works(store).get(wid) or {}).get("retrieval") or ""
    if not has_file(value):
        return PaperFile(wid, "", None, NONE, f"it has no file (retrieval: {value or 'not tried'})", old)
    path, where, why = located(store, wid, named) if named else (None, ABSENT, "")
    return PaperFile(wid, named, path, where, f"pdfs/{wid}.pdf isn't on this computer" if where == ABSENT else why, old,
                     line)


def unfiled(store, wid: str) -> bool:
    """Whether pdfs/<W>.pdf of a paper without a file is one that lit didn't file, and not an old copy: fetch leaves it
    to the user, and gets the paper no other file."""
    return (store.run / "pdfs" / f"{wid}.pdf").exists() and paper_file(store, wid).old is None


def has_been(store, wid: str, sha: str) -> bool:
    """Whether a file that a line names for the paper did come: it is in the run, or the collection knows it (also when
    it isn't here now, or the collection can't be asked). A command that stopped between its line and the move leaves a
    line whose file never came."""
    return located(store, wid, sha)[1] not in (ABSENT, lit_where.NO)


def to_restore(store, wid: str) -> str:
    """What to do for a paper whose file is only in lit's collection, in a project that doesn't use it (it went out, or
    this checkout is from before it came in); "" for every other paper. Of the collection it looks at one name, which
    the run's own line gives: whether that file is there."""
    use = lit_where.of(store)
    if use.uses or use.state == lit_where.UNSET:
        return ""
    f = paper_file(store, wid)
    if f.path is not None or not lit_collection.SHA_RE.fullmatch(f.sha) \
            or not lit_collection.stored(lit_paths.collection_dir() / "files" / f"{f.sha}.pdf"):
        return ""
    return (f"its file is in lit's collection, which this run doesn't use now ({use.why}): `lit collection restore "
            f"{store.run}` copies it back")


# -- before a reader opens it ------------------------------------------------------------------------------------------

def opened(store, wid: str) -> PaperFile:
    """paper_file(), for a reader that opens the file: an old copy is named, and a file from the collection is looked
    at again, each once a command."""
    f = paper_file(store, wid)
    if f.old is not None and (wid, "old") not in store.looked:
        store.looked[wid, "old"] = ""
        sha, logged = lit_retrieval.digest(f.old), _logged(store)
        what = ", but one that it had before: it isn't read. If it is the right one, file a copy of it with `lit " \
            "inbox --as`" if (wid, sha) in logged else \
            ": it isn't read" if any(sha == named for _, named in logged) else \
            ": it was changed since it was filed (notes in it, for example), so it isn't read. To use it, file a " \
            "copy of it with `lit inbox --as`"
        print(f"lit: {wid}: pdfs/{wid}.pdf isn't the file that the run's log names for the paper{what}",
              file=sys.stderr)
    if f.where != COLLECTION:
        return f
    if (wid, f.sha) not in store.looked:
        store.looked[wid, f.sha] = doubt(store, f)
    why = store.looked[wid, f.sha]
    return f._replace(path=None, where=DOUBT, why=why) if why else f


def doubt(store, f: PaperFile) -> str:
    """Why a file from the collection isn't used for the paper, "" when it is: its pages 1 to 3 scored against the
    paper, as when it was filed. Only a file that the check would refuse today isn't used: one that it would leave to a
    person was accepted when it was filed, perhaps by a check that was looser. A file whose line doesn't say `doi` or
    `pass` isn't looked at."""
    if (f.line or {}).get("identity") not in PASSED:
        return ""
    lit_pdf.need()
    text = lit_pdf.text(f.path)
    if text is None:
        return f"poppler can't read {f.path}"
    paper = lit_identity.paper_of(f.wid, _works(store), store.cached(
        "records", lambda: {r["id"]: r for r in store.records()}))
    score = lit_identity.score(lit_identity.read(text), paper)
    return "" if score.kept else (
        f"the file that the run's log names for it doesn't look like this paper ({score.line()}): {AGAIN}")


# -- the text and the page image ---------------------------------------------------------------------------------------

def stem(wid: str, sha: str) -> str:
    """What the text and page image of a paper's file in the collection are called in the run, before .txt or
    -p1.png."""
    return f"{wid}-{sha[:12]}"


def _names(store, f: PaperFile) -> Beside:
    """Where the file's text and its page image are, made or not."""
    name = {RUN: f.wid, PREV: f.path.stem, COLLECTION: stem(f.wid, f.sha)}[f.where]
    pdfs = store.run / "pdfs"
    return Beside(pdfs / f"{name}.txt", pdfs / f"{name}-p1.png")


def beside(store, wid: str) -> Beside:
    """The text of the paper's file, or a scan's first page, made when neither is there. pdfs/<W>.txt only by a command
    that holds the run's lock: a filing could put another file under that name meanwhile."""
    f = opened(store, wid)
    if f.path is None:
        return Beside(None, None)
    text, image = _names(store, f)
    if not text.is_file() and not image.is_file() and (f.where != RUN or store.held):
        lit_retrieval.write_beside(f.path, text, image)
    return Beside(text if text.is_file() else None, image if image.is_file() else None)


def is_scan(store, wid: str) -> bool:
    """Whether the paper's file is a scan (a confirmed one is `ok` too): its line says so, else its page image does.
    The image is made for a file outside pdfs/<W>.pdf whose line says nothing of what it is."""
    f = paper_file(store, wid)
    said = (f.line or {}).get("identity")
    if said == "scan":
        return True
    if f.path is None:
        return False
    if _names(store, f).image.is_file():
        return True
    return f.where != RUN and not said and beside(store, wid).image is not None


# -- merges ------------------------------------------------------------------------------------------------------------

def takes_name(store, kept: str, old: str) -> bool:
    """Whether pdfs/<old>.pdf of a paper that merged becomes pdfs/<kept>.pdf (§3.5): the kept paper has no file of its
    own, and no other file has the name. First, in every project, a file under either name that a person refused for the
    paper goes to pdfs/rejected/: another computer's no left it here. So does an earlier file of the kept paper as a
    .prev copy, when the paper gets its file and its retrieval from this merge."""
    pdfs = store.run / "pdfs"
    there, its = pdfs / f"{kept}.pdf", pdfs / f"{old}.pdf"
    if not there.is_file() and not its.is_file():
        return False
    line, was = line_of(store, kept), line_of(store, old)
    for pdf, named in ((there, {sha_on(line)}), (its, {sha_on(line), sha_on(was)})):
        if pdf.is_file() and (sha := lit_retrieval.digest(pdf)) not in named \
                and (kept, sha) in store.cached("refused", lambda: lit_retrieval.refused(store)):
            to = lit_retrieval.reject(store, kept, pdf)
            for ext in BESIDE:
                pdf.with_name(f"{pdf.stem}{ext}").unlink(missing_ok=True)
            print(f"lit: {kept}: pdfs/{pdf.name} is a file that a person refused for the paper: it is kept as {to}",
                  file=sys.stderr)
    if there.is_file() and line is was and (sha := lit_retrieval.digest(there)) != sha_on(line) \
            and _another(store, kept, sha, line):
        lit_retrieval.free_name(store, kept)
    return not there.exists() and not has_own(store, kept, old)


def has_own(store, kept: str, old: str) -> bool:
    """Whether the paper that `old` merged into has a file of its own when pdfs/<kept>.pdf isn't there (§3.5): its
    retrieval says so and a line names the file, wherever that file is now: in the collection, or on another computer.
    The merged paper keeps that retrieval (carried), so its file has to stay the same. It is so in every project: one
    that went out of the collection has such papers too.

    The merges can be older than this command, on a computer that has the file of `old` still under that name: then
    `old` can have merged into a paper that had a file and merged later, and a person can have refused the kept paper's
    file since. The line of the file that the paper has now tells both."""
    line, was = line_of(store, kept), line_of(store, old)
    if line is was or line is None:
        return line is not was
    before: dict[str, dict] = {}
    for wid, row in store.retired().items():
        if wid == old:
            break
        before[wid] = row
    works = store.works()
    papers = [kept, *(w for w in before if store.resolve(w, before) == kept)]
    return has_file(carried([works[w]["retrieval"] for w in papers if w in works]))


# -- lit path ----------------------------------------------------------------------------------------------------------

def absolute(store, path: Path) -> Path:
    """A path in the run with the run's whole path; one in the collection as it is."""
    return store.run.resolve() / path.relative_to(store.run) if path.is_relative_to(store.run) else path


def _find(store, wid: str, sha: str) -> str:
    """Where a file that the paper has or had is, or why it can't be opened here: also one set aside as refused."""
    pdfs = store.run / "pdfs"
    pdf = pdfs / f"{wid}.pdf"
    path = pdf if pdf.is_file() and lit_retrieval.digest(pdf) == sha else aside_of(store, wid, sha) or next(
        (p for p in sorted((pdfs / lit_retrieval.REJECTED).glob(f"*-{sha[:12]}*.pdf"))
         if lit_retrieval.digest(p) == sha), None)
    why = ""
    if path is None:
        path, _, why = _collected(store, sha)
    return f"can't be opened here: {why}" if path is None else str(absolute(store, path))


def history(store, wid: str) -> list[str]:
    """Every file that the paper has had, one line each: the one it has now, the earlier ones (the last filed first),
    the ones that a person refused, and the copies set aside that the log doesn't name."""
    now, days = paper_file(store, wid), {sha: c["time"][:10] for sha, c in filed(store).get(wid, {}).items()}
    if now.path is not None:
        days.setdefault(now.sha, "")
    no = {sha for w, sha in lit_retrieval.refused(store) if w == wid}
    kinds = {sha: "now" if sha == now.sha else "refused" if sha in no else "before" for sha in days}
    out = [f"  {kind}: {sha}, " + (f"filed {days[sha]}" if days[sha] else "not in the log")
           + f": {_find(store, wid, sha)}"
           for kind in ("now", "before", "refused") for sha in reversed(days) if kinds[sha] == kind]
    for p in sorted((store.run / "pdfs").glob(f"{wid}*.pdf")):
        if p.name.startswith((f"{wid}.prev", f"{wid}.pdf")) and (sha := lit_retrieval.digest(p)) not in days:
            days[sha] = ""
            out.append(f"  before: {sha}, not in the log: {absolute(store, p)}")
    return out


def said(store, wid: str) -> list[str]:
    """Where a paper's PDF and its text can be opened here, or why not."""
    f = opened(store, wid)
    if f.path is None:
        return [f"{wid}: can't be opened here: {f.why}"]
    out, got = [f"{wid}: {absolute(store, f.path)}"], beside(store, wid)
    if got.text:
        out.append(f"  text: {absolute(store, got.text)}")
    if got.image:
        out.append(f"  page image: {absolute(store, got.image)}")
    if got == (None, None):
        out.append(f"  text: none yet: `lit merge {store.run}` makes it" if f.where == RUN else
                   "  text: none: poppler can't read the PDF")
    return out


def path(run: Path, wids: list[str], every: bool = False) -> int:
    """`lit path <run> <W>... [--all]`: where each paper's PDF and text can be opened here, or why not; with --all,
    every file that the paper has had too. The run is read without its lock, so also while another command has it."""
    run = Path(run)
    if not run.is_dir():
        raise LitError(f"no run folder at {run}")
    store, retired, papers = Store(run), Store(run).retired(), []
    for wid in wids:
        final = store.resolve(wid, retired)
        if final not in _works(store):
            raise LitError(f"{final}: no such paper in {run}/works.csv")
        if final != wid:
            print(f"lit: {wid} merged into {final}; using {final}", file=sys.stderr)
        papers.append(final)
    for wid in dict.fromkeys(papers):
        print("\n".join(said(store, wid) + (history(store, wid) if every else [])))
    return 0
