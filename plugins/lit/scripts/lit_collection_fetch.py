"""`lit fetch` looks in lit's collection before it asks an index or downloads (collection wiring spec §3.4). Standard
library only; Python 3.11+.

- **When:** for each selected paper without a file, before the lookups and once more after them, since they can add the
  identifier that the collection knows the paper by. The database is opened once a command, and only when such a paper
  is there (it takes seconds). A paper with a pdfs/<W>.pdf that lit didn't file is left to the user, as before.
- **Candidates** are the PDFs identified as the paper, found by the identifiers of its index records (never by a title,
  a known.csv row or an agent's record: lit_merge.index_records). The view gives no paper's identifiers to a part,
  another version, a file that isn't a paper, isn't identified, or is identified as two papers: none is ever found.
- **Only a file that was never in another place than a paper's** (from_a_paper): a run that has it as the paper's file
  now, or a library's pdfs/ folder. One event of any project, at any time, that puts it in a drafts folder, in a
  library's sources/ or under another name, or says that it is a project's own file (`own`), and it isn't given out:
  the paper is downloaded. The worst mistake here is a draft that reaches another project. The order of the events
  doesn't matter, since a computer that lags behind or a wrong clock can make an old place the latest.
- **Left out:** an excluded file or paper; a file that a person refused for the paper, in this run or in another one;
  and a file that failed the check for the paper before, which this run's log says.
- **The check** is a download's: pages 1 to 3 scored against the paper. The first candidate kept is the paper's file. It
  is in the collection already, so no bytes are stored: an older file under the paper's name is set aside, then come
  the line, the retrieval and the text, in the order of lit_retrieval.placed. One that fails gets one line; no copy of
  it goes to pdfs/rejected/.
- **Arriving:** a paper whose candidates are all not synced here yet waits for them: it isn't looked up for links or
  downloaded, and a line with the outcome `deferred` keeps it off the list of papers to download (lit_library). A
  candidate that is gone from the collection is no reason to wait.
- **A run with a link among its files** is given no file: nothing of such a run goes to the collection, which then
  couldn't say that the run uses the file."""
from __future__ import annotations

import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection_db  # noqa: E402
import lit_collection_runs  # noqa: E402
import lit_http  # noqa: E402
import lit_identity  # noqa: E402
import lit_merge  # noqa: E402
import lit_places  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_runfiles  # noqa: E402
import lit_where  # noqa: E402
from lit_collection_papers import identifiers  # noqa: E402
from lit_store import has_file, moment  # noqa: E402

NAME = "collection"                     # the service and the purpose of the lines written here
WAITS = f"in the collection, {lit_where.AWAY[lit_where.ARRIVING]}"
FAILED = ("wrong-paper", "error")


# -- a paper's place ---------------------------------------------------------------------------------------------------

def runs_now(view) -> set[str]:
    """The SHA-256s of the files that are a paper's file now in each run that filed them: the one on the latest line of
    that run and lit ID, by the time on the line (`from.line`), since a computer can write its events late. A person's
    no is a line too. A project under another name, or a run in another folder, counts as another run, and has all its
    lines. Two files on one time, or a time that can't be read: none of them is. A paper that merged into another one
    has its file only when no other of the papers that merged has one."""
    lines: dict[tuple, list] = defaultdict(list)        # a run's paper -> each line's time and file, "" for a no
    merged: dict[tuple, set] = defaultdict(set)         # a paper that is left after the merges -> those with a line
    papers: dict[str, set] = defaultdict(set)           # a file -> the runs' papers that it was filed for
    for e in view.events:
        where = e.get("from") or {}
        if e["kind"] not in ("file", "not-this-paper") or not (where.get("project") and where.get("run")
                                                               and where.get("lit_id")):
            continue
        paper, into = view.merged(where)
        for w in into or [paper[-1]]:
            merged[(*paper[:-1], w)].add(paper)
        if e["kind"] == "file":
            papers[e["sha256"]].add(paper)
        try:
            when = moment((where.get("line") or "").split(" ")[0])
        except ValueError:
            when = None
        lines[paper].append((when, e["sha256"] if e["kind"] == "file" else ""))

    def file_of(paper: tuple) -> str:
        """The run's file for a paper, "" when it has none or the lines don't tell."""
        times = [when for when, _ in lines[paper]]
        last = {sha for when, sha in lines[paper] if None not in times and when == max(times)}
        return last.pop() if len(last) == 1 else ""

    alone = {p for left, those in merged.items() for p in those if p == left or len(those) == 1}
    return {sha for sha, those in papers.items() if those <= alone and all(file_of(p) == sha for p in those)}


def from_a_paper(view, sha: str, now: set[str]) -> bool:
    """Whether a file can be given to another project, by all its `file` events (View.file_events, those of projects
    that are out too). `now`: runs_now(). Only a project that isn't out can make it a paper's file."""
    good = False
    for e in view.file_events(sha):
        where = e["from"]
        path = where.get("path")
        if e.get("own") or where.get("sources") or path is not None and not lit_places.cited(path):
            return False
        if where.get("project") and not view.hidden(where["project"]):
            good = good or path is not None or bool(where.get("run")) and sha in now
    return good


# -- the look ----------------------------------------------------------------------------------------------------------

def candidates(view, now: set[str], recs: list[dict], left_out: set[str]) -> list[str]:
    """The SHA-256s of the files that can be a paper's, in the order of its index records (`recs`, the best first).
    `now`: runs_now()."""
    mine, out = {i for r in recs for i in identifiers(r["fields"])}, {}
    for paper in view.holding([i for r in recs for i in identifiers(r["fields"])]):
        if paper.excluded is not None:
            continue
        for sha in sorted(set(paper.files) - left_out):
            f = view.files[sha]
            if f.ext == "pdf" and f.excluded is None and not view.refused(sha) & (mine | set(paper.identifiers)) \
                    and from_a_paper(view, sha, now):
                out[sha] = None
    return list(out)


def left_out(store) -> dict[str, set[str]]:
    """Each paper's files that this run's lines refused, by a person's no or a failed check, whatever brought them."""
    retired, out = store.retired(), {}
    for wid, sha in lit_retrieval.refused(store):
        out.setdefault(wid, set()).add(sha)
    for c in store.calls():
        if c.get("paper") and c.get("sha256") and c["outcome"] in FAILED:
            out.setdefault(store.resolve(c["paper"], retired), set()).add(c["sha256"])
    return out


class Look:
    """What one `lit fetch` finds in the collection. `arriving`: the papers that wait for a file, by the last look, each
    with that file's SHA-256."""

    def __init__(self, store):
        self.store, self.use, self.view, self.now = store, lit_where.of(store), None, set()
        self.arriving: dict[str, str] = {}
        self.looks = self.use.state == lit_where.IN and lit_collection_runs.run_link(store.run) is None

    def _open(self):
        """The database's view, and an index of its events: they are later than the ones read when the command began."""
        if self.view is None:
            db = lit_collection_db.current(self.use.coll)
            self.view, self.use, self.now = db.view, self.use._replace(index=db.index), runs_now(db.view)
        return self.view

    def look(self, wids: list[str], records: dict[str, dict]) -> None:
        """Gives each of these papers that has no file the first candidate that passes the check. `records`: the run's
        records by ID."""
        self.arriving = {}
        works = self.store.works()
        todo = [w for w in wids if not has_file(works[w]["retrieval"]) and not lit_runfiles.unfiled(self.store, w)] \
            if self.looks else []
        if not todo:
            return
        view, no = self._open(), left_out(self.store)
        for wid in todo:
            waits, paper = "", lit_identity.paper_of(wid, works, records)
            for sha in candidates(view, self.now, lit_merge.index_records(works[wid], records), no.get(wid, set())):
                a = self.use.answer(sha)
                waits = waits or (sha if a.state == lit_where.ARRIVING else "")
                value = self._check(paper, sha, a.path) if a.state == lit_where.HERE else None
                if value:
                    print(f"fetch: {wid}: {value}")
                    break
            else:                                                       # no candidate was kept
                if waits:
                    self.arriving[wid] = waits

    def wait(self, wid: str) -> None:
        """The line that a paper waits for a file which is arriving, once for each file."""
        line = self._line(wid, self.arriving[wid])
        if not any(c.get("request") == line["request"] and c["outcome"] == "deferred" for c in self.store.calls()):
            self.store.log_call(outcome="deferred", **line)

    @staticmethod
    def _line(wid: str, sha: str) -> dict:
        return {"service": NAME, "purpose": NAME, "request": lit_http.request_hash("COLLECTION", f"{wid} {sha}"),
                "paper": wid, "sha256": sha}

    def _check(self, paper: lit_identity.Paper, sha: str, path: Path) -> str | None:
        """One candidate that is here, checked as a download is: the paper's retrieval when it is kept, else None. A
        file that went or changed while it was read hasn't failed, and gets no line."""
        store, wid, pdfs = self.store, paper.wid, self.store.run / "pdfs"
        pdfs.mkdir(parents=True, exist_ok=True)
        image = pdfs / f".keep-{os.getpid()}-{sha[:12]}.png"            # a scan's first page: made again by make_text
        try:
            t = lit_retrieval.examine(path, image)
        finally:
            image.unlink(missing_ok=True)
        score = lit_identity.score(t, paper) if t is not None else None
        line = {**self._line(wid, sha), "note": score.line() if score else "unreadable PDF"}
        if score is None or not score.kept:
            if self.use.answer(sha).state == lit_where.HERE:
                store.log_call(outcome="wrong-paper" if score else "error", **line)
            return None
        lit_retrieval.free_name(store, wid)
        store.log_call(outcome="ok", identity=score.identity, by="script", size=path.stat().st_size, **line)
        value = lit_retrieval.value_of(score, NAME)
        store.set_retrieval(wid, value)
        lit_retrieval.make_text(store, wid, sha)
        return value
