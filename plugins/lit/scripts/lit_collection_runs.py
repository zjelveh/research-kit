"""Runs write to lit's collection (collection spec §3.1, §2.6). Standard library only; Python 3.11+.

- **The hook.** After each command that writes a run (Store.open, beside lit_views.rebuild), a run in a project
  declared in writes what the collection lacks: a `paper` event for each paper whose carried records, or their fields,
  are new or changed, and a `decision` event for each paper and stage whose state changed. An event is written when its
  content differs from this checkout's own last write of the same subject (lit_collection_db.subject), kept in a
  local record in lit's state folder (written/<a hash of the checkout's git folder, or of the run folder outside
  git>.json), never synced; a subject it has no record of is compared with the collection's latest. So two copies of
  one run (a main checkout and a worktree on another branch) don't rewrite each other (review fix S9).
- **Papers** carry their index records from records.jsonl (works.csv lacks OpenAlex IDs, PMIDs, arXiv IDs and version
  DOIs), best first; records of source known and web aren't carried, since their DOIs can be wrong. A paper with no
  index record carries its title. `found_by` is the paper's strands in record order, else known or lookup;
  `absorbed`, the retired lit IDs that now resolve to it.
- **Decisions** are each paper's state as the run's views show it (lit_screen's state()): a pilot paper the user hasn't
  judged is undecided, and a sample paper the user hasn't judged (unseen()) is written with `hidden` and no code. No
  decision carries a reason. At full text, only papers that reached it, and a paper that dropped out once the
  collection has a full-text decision for it, so that one doesn't go stale (review fix S8).
- **Kept files** are read from the lines that settle_pdf, the inbox and confirm log in calls.jsonl, each line once
  (its events name it in `from.line`). A kept file is stored with its text and gets a `file` event, then an `id`:
  `auto` only when the automatic test holds on its page 1 with the run's paper as the only candidate (a printed DOI
  alone is never enough: errata print the original's), and never for a file the user has settled already; `user` for
  a person's word (`--as` once settled, `confirm yes`), replacing what isn't a user's; else none, and the file goes to
  identification with the run's paper among its candidates. An id names only the identifiers of the one record it
  matched (a person's word: the record lit_identity's best version matched, else the paper's best index record), so
  a preprint and its article that the run joined by title stay two papers (review fixes S7, S10). A file that
  `lit fetch` found in the collection is identified already: it gets a `file` event, which says that this run uses it,
  and no `auto` id, and a person's yes on it names the version that it is identified as (lit 0.8.0). A person's
  `confirm no` gives a `not-this-paper` withdrawing the file's settlements that name the paper. Bytes no longer in
  the run (and anything in pdfs/rejected/) are never stored.
- **A file that the collection lost** (its bytes aren't whole here) is put back from the run, also when its event was
  written before. It gets a new event only when this computer has none about it, so that the file is told as gone when
  it is deleted later (lit 0.8.0).
- **A line that says `stays`** is about a file of another project that isn't in the collection (lit_inbox.staying):
  its bytes and its events never go there (lit 0.8.0). One that says `own` is about a project's own file: its event
  says so too, and `lit fetch` gives the file to no other project.
- **No run reached through a link** writes anything (lit 0.7.1), nor a run holding a link among its own files (its
  records, its calls, its decisions, its pdfs/ folder and the files directly in it, whose bytes the full-text
  decisions are checked against; inbox/ aside, which the collection never reads): run_link. After a command, the
  hook says so once; sync refuses it (exit 2), like add.
- **A project not declared in** writes nothing. One with no declaration is said once per command, with the line to
  add; one declared out that the collection still shows gets its `project-out`. A checkout made before its project
  went out (its HEAD lacks the commit the `project-out` names) writes nothing either, and says so once.
- **No setting, nothing at all**, and nothing said. A collection that can't be used (its folder can't be reached,
  this computer's database is busy, or any error at all) is said once, and the command goes on with its own exit
  code: the run's own record is complete, and `lit collection sync` writes it later. The hook tries the database's
  lock once, and lets it go before it writes (review fixes S3, S4).
- **sync** reads a run without opening it: no lock, no commands.jsonl line, no views rebuilt. The run folder is left
  as it is, even a run in use."""
from __future__ import annotations

import contextlib
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_collection_db  # noqa: E402
import lit_collection_papers  # noqa: E402
import lit_collection_text  # noqa: E402
import lit_merge  # noqa: E402
import lit_paths  # noqa: E402
import lit_places  # noqa: E402
import lit_project  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_store  # noqa: E402
import lit_where  # noqa: E402
from lit_paths import LitError  # noqa: E402

STAGES = ("abstract", "fulltext")
WRITTEN = (("paper", "paper"), ("decision", "decision"), ("file", "file"), ("id", "identification"),
           ("not-this-paper", "withdrawal"), ("project-in", "project-in"), ("project-out", "project-out"))


def said_of(p: lit_project.Project) -> str:
    """Why nothing of a run goes to the collection, and what to do about it."""
    if p.name is None:
        return f"lit can't tell this run's project ({p.why}), so nothing of it goes to lit's collection"
    if p.declared == "out":
        return f"{p.name} is declared out, so nothing of this run goes to lit's collection"
    return (f"{p.name} hasn't declared whether it is in lit's collection, so nothing of this run goes there; to put "
            f"it in, {lit_project.line(p)}")


def said_of_blocked(p: lit_project.Project, why: str) -> str:
    """Why nothing of a run goes to the collection from a checkout whose declaration is older than the project's
    going out (review fix S2)."""
    return f"{p.name} is declared in here, but {why}, so nothing of this run goes to lit's collection from here"


def after_command(store, command: str) -> None:
    """After a run's command (collection spec §3.1): what the run holds that the collection lacks, when a collection
    is set and the run's project is declared in. A collection that can't be used is said once, and the command goes
    on: the run's own record is complete, and `lit collection sync` writes it later. No setting: nothing at all."""
    if command in lit_store.NOT_TIMED:
        return
    try:
        folder = lit_paths.collection_dir()
    except LitError:
        return              # a bad setting is said by the commands that read it; a run says nothing (§2.1)
    if folder is None:
        return
    try:
        link = lit_project.through_link(store.run)
        if link is not None:
            print(f"lit: collection: {lit_project.link_said(store.run, link)}, so nothing of this run goes there; "
                  f"{lit_project.USERS_CALL}", file=sys.stderr)
            return
        p = lit_project.project_of(store.run)
        if not p.in_:
            if p.declared is None:
                print(f"lit: collection: {said_of(p)}", file=sys.stderr)
                lit_collection_db.seen(p)                  # for status; nothing goes to the collection
            elif p.declared == "out":
                with contextlib.suppress(lit_collection.CollectionError):      # the next command marks it
                    db = lit_collection_db.current(lit_collection.open_collection(), wait=False)
                    lit_where.mark(db.coll, db.index, p)
            return
        link = run_link(store.run)
        if link is not None:
            print(f"lit: collection: {lit_project.link_said(link, link)}, so nothing of this run goes there; "
                  f"{lit_project.USERS_CALL}", file=sys.stderr)
            return
        lit_collection_db.need_fts5()
        db = lit_collection_db.current(lit_collection.open_collection(), wait=False)
        why = lit_where.blocked(p, db.index)
        if why:
            print(f"lit: collection: {said_of_blocked(p, why)}", file=sys.stderr)
            return
        write_run(db.coll, db, store, p)
    except Exception as e:                  # never the command's exit code (review fix S3)
        what = str(e) if isinstance(e, (LitError, OSError)) else f"{type(e).__name__}: {e}"
        print(f"lit: collection: {what}; the run's own record is complete: lit collection sync {store.run} writes it "
              "there later", file=sys.stderr)


def run_events(store, p: lit_project.Project) -> list[tuple[str, dict]]:
    """(subject, payload) for each paper of works.csv and, once the run has decisions, each paper and stage. A payload
    holds its kind: lit_collection.digest() of it is the digest of the event it would be."""
    run = p.rel(store.run)
    records = {r["id"]: r for r in store.records()}
    works, retired = store.works(), store.retired()
    absorbed: dict[str, list] = defaultdict(list)
    for old in retired:
        absorbed[store.resolve(old, retired)].append(old)
    out = []
    papers = sorted((w for w in works if w not in retired), key=lit_store.num)
    for w in papers:
        recs = [records[r] for r in works[w]["records"].split() if r in records]
        index = sorted((r for r in recs if r["source"] not in lit_merge.NOT_INDEXED), key=lit_merge.rank)
        strands = list(dict.fromkeys(s for r in recs for s in r.get("strands") or []))
        payload = {"kind": "paper", "project": p.ident, "run": run, "lit_id": w,
                   "records": [{"source": r["source"], "source_id": r["source_id"], "fields": r["fields"]}
                               for r in index],
                   "found_by": strands or (["known"] if works[w]["known"] else ["lookup"]),
                   "absorbed": sorted(absorbed.get(w, []), key=lit_store.num)}
        if not index:
            payload["title"] = works[w]["title"]
        out.append((lit_collection_db.subject(payload), payload))
    if (store.run / lit_store.DECISIONS).exists():
        import lit_screen
        scr = lit_screen.load(store)
        for stage in STAGES:
            unseen = scr.unseen(stage)
            for w in scr.papers():
                s = scr.state(w, stage)
                hidden = w in unseen
                payload = {"kind": "decision", "project": p.ident, "run": run, "lit_id": w, "stage": stage,
                           "state": {"kind": s.kind, "by": s.by, "code": "" if hidden else s.code,
                                     "waiting": s.waiting, "hidden": hidden}}
                out.append((lit_collection_db.subject(payload), payload))
    return out


def kept_lines(store) -> list[dict]:
    """The lines of the run's calls.jsonl that settle a file for a paper (plan settled point 11), each with `how` and
    `line` (`<time> <request>`, what events made from it name): a kept download or filing (`kept`: outcome ok, a
    sha256), a person's yes (`yes`: outcome ok, a file_sha256 and no sha256), a person's no (`no`: wrong-paper, a
    file_sha256)."""
    out = []
    for c in store.calls():
        if not c.get("paper") or c.get("by") not in ("script", "person"):
            continue
        if c["outcome"] == "ok" and c.get("sha256"):
            how = "kept"
        elif c["outcome"] == "ok" and c["by"] == "person" and c.get("file_sha256"):
            how = "yes"
        elif c["outcome"] == "wrong-paper" and c["by"] == "person" and c.get("file_sha256"):
            how = "no"
        else:
            continue
        out.append({**c, "how": how, "line": f"{c['time']} {c.get('request') or ''}"})
    return out


def staying(lines: list[dict]) -> set[str]:
    """The SHA-256s of the files that stay in the run, from kept_lines(): the last line that filed them says so."""
    return {sha for sha, c in {c["sha256"]: c for c in lines if c["how"] == "kept"}.items() if c.get("stays")}


def index_records(row: dict | None, records: dict) -> list[dict]:
    """A paper's index records, as lit_identity.paper_of chooses them (not known, web or a notice), as events carry
    them: source, record ID and fields."""
    if row is None:
        return []
    recs = [records[r] for r in row["records"].split() if r in records]
    return [{"source": r["source"], "source_id": r["source_id"], "fields": r["fields"]} for r in recs
            if r["source"] not in lit_merge.NOT_INDEXED and not lit_merge.is_notice(r)]


def kept_path(store, w: str, sha: str, coll=None) -> Path | None:
    """The bytes a kept line names: in the run, pdfs/<w>.pdf when they are its, else a .prev copy that has them; and
    last in the collection itself, for a run whose PDFs are only there. Never pdfs/rejected/, and never a link (run_link
    refuses such a run first; this holds if one appears meanwhile)."""
    pdfs = store.run / "pdfs"
    if pdfs.is_symlink():
        return None
    for path in [pdfs / f"{w}.pdf", *sorted(pdfs.glob("W*.prev*.pdf"))]:
        if not path.is_symlink() and path.is_file() and lit_retrieval.digest(path) == sha:
            return path
    return coll.file_path(sha) if coll is not None else None


def text_here(coll, view, sha: str) -> tuple[Path, dict] | None:
    """A file's text that is whole here: the first text event, by computer ID, whose text file matches it."""
    latest: dict[str, dict] = {}
    for e in view.text_events(sha):
        if e.get("text_sha256"):
            latest[lit_collection_papers.computer_of(e)] = e
    for computer in sorted(latest):
        path = coll.text_path(sha, computer)
        if path.is_file() and lit_retrieval.sha256(path) == latest[computer]["text_sha256"]:
            return path, latest[computer]
    return None


def matched_record(recs: list[dict], text: Path | None) -> dict:
    """The index record a person's word on a run's file names (review fix S10): the one whose version (its title and
    first author, its DOIs) lit_identity scores best on the file's first three pages; on a tie, or with no text, the
    paper's best index record (lit_identify.rank)."""
    import lit_identify
    import lit_identity
    import lit_quotes
    ranked = sorted(recs, key=lit_identify.rank)
    pages = lit_quotes.pages(text)[:3] if text is not None else []
    if not pages:
        return ranked[0]
    page = lit_identity.read("\f".join(pages))

    def score(r: dict) -> tuple:
        f = r["fields"]
        authors = f.get("authors") or [""]
        dois = [str(d).lower() for d in (f.get("doi"), *(f.get("version_dois") or [])) if d]
        s = lit_identity.score(page, lit_identity.Paper("", [lit_identity.Version(f.get("title") or "",
                                                                                   str(authors[0]))], dois))
        return lit_identity.RANK[s.identity], s.tm, s.matched, s.am is not False

    return max(ranked, key=score)               # the first of the best: ties go to the best index record


def kept_files(coll, db, store, p: lit_project.Project, subjects: dict) -> Counter:
    """The run's kept files and a person's word on them (collection spec §3.1), each log line once: a kept file is
    stored with its text and gets its `file` event, then an `id`: `user` for a person's filing that isn't a scan
    waiting for confirm; none for a file that lit fetch found in the collection; `auto` for a script's, only when the
    automatic test (lit_identify.automatic) holds on page 1 with the run's paper as the only candidate; else none, and
    the file goes to identification. A person's yes gives a `user` id; a no, a `not-this-paper` that withdraws the
    file's live settlements naming the paper. A `user` id replaces the file's live settlements that aren't a user's. A
    paper with no index record gives no id. A line whose event exists is read again only for bytes that the collection
    lacks here, or that this command stored. The bytes of a file that stays in the run, by the last line that filed it,
    are never taken from the run, and nothing is written of it unless the collection has it from elsewhere."""
    import lit_identify
    done: Counter = Counter()
    lines = kept_lines(store)
    if not lines:
        return done
    run = p.rel(store.run)
    works, retired = store.works(), store.retired()
    records = {r["id"]: r for r in store.records()}
    settlements: dict[str, list[dict]] = defaultdict(list)          # a file's id and part events, those written here
    withdrawn: set = set()
    for e in db.events:
        if e["kind"] in ("id", "part"):
            settlements[e["sha256"]].append(e)
        elif e["kind"] == "not-this-paper":
            withdrawn.update(e.get("withdraws") or [])
    texted: dict[str, Path] = {}                # a file -> its text read here by this command

    def put(kind: str, where: dict, **payload) -> None:
        eid = coll.append(kind, **payload, **{"from": where})
        e = {"id": eid, "kind": kind, **payload, "from": where}
        subjects[lit_collection_db.subject(e)] = lit_collection.digest(e)
        if kind in ("id", "part"):
            settlements[payload["sha256"]].append(e)
        elif kind == "not-this-paper":
            withdrawn.update(payload["withdraws"])
        done[kind] += 1

    def live(sha: str) -> list[dict]:
        return lit_collection_papers.settle(settlements[sha], withdrawn)

    def user(sha: str, where: dict, recs: list[dict], given: bool = False) -> None:
        if not recs:
            return                      # no identifier to give: the file goes to identification (settled point 30)
        if given:                       # the version that the file is identified as, when the paper has that record
            named = {i for e in live(sha) for i in lit_collection_papers.settled_identifiers(e)}
            recs = [r for r in recs if named & set(lit_collection_papers.identifiers(r["fields"]))] or recs
        here = texted.get(sha) or (text_here(coll, db.view, sha) or (None,))[0]
        record = matched_record(recs, here)
        put("id", where, sha256=sha, paper=True, identifiers=lit_collection_papers.identifiers(record["fields"]),
            record=record, by="user", replaces=[e["id"] for e in live(sha) if e.get("by") != "user"])

    index = lit_where.Index(coll, db.events)
    stay = staying(lines)
    for c in lines:
        if c.get("stays") or c["how"] != "kept" and c["file_sha256"] in stay and c["file_sha256"] not in db.view.files:
            continue
        w = store.resolve(c["paper"], retired)
        where = {"project": p.ident, "run": run, "lit_id": w, "line": c["line"]}
        first = {"kept": "file", "yes": "id", "no": "not-this-paper"}[c["how"]]
        known = lit_collection_db.subject({"kind": first, "from": where}) in subjects
        if known and (c["how"] != "kept" or c["sha256"] in db.view.here.files and c["sha256"] not in store.stored):
            continue
        recs = index_records(works.get(w), records)
        given = c["service"] == "collection"            # lit fetch found the file in the collection
        if c["how"] == "yes":
            user(c["file_sha256"], where, recs, given)
            continue
        if c["how"] == "no":
            paper = {i for r in recs for i in lit_collection_papers.identifiers(r["fields"])}
            sha = c["file_sha256"]
            put("not-this-paper", where, sha256=sha, withdraws=[e["id"] for e in live(sha)
                                                                if lit_collection_papers.settled_identifiers(e) & paper])
            continue
        sha = c["sha256"]
        path = coll.file_path(sha) if sha in stay else kept_path(store, w, sha, coll)
        kind = lit_collection_text.kind_of(path) if path else None
        if kind is None:
            continue                    # its bytes are in neither: nothing to store
        whole = coll.store(path, sha, kind) is not None
        done["back"] += known and whole and sha not in store.stored
        if known and (not whole or index.own(sha)):
            continue                    # put back, or another computer's copy is arriving: its event says it already
        t = None
        if sha not in texted:
            texted[sha] = None
            t = lit_collection_text.ensure(coll, db.view, sha, path, kind)
        if t is not None:
            text = (coll.text_path(sha, coll.computer()), {"pages": t.pages, "scan": t.scan}) \
                if t.paged is not None else None
            if text:
                texted[sha] = text[0]
            pages = t.pages
        else:
            text = text_here(coll, db.view, sha)
            pages = text[1].get("pages") if text else (db.view.text_event(sha) or {}).get("pages")
        put("file", where, sha256=sha, bytes=path.stat().st_size, ext=kind, pages=pages, whole=whole,
            **({"own": True} if c.get("own") else {}))
        if known or given:
            continue                    # who the paper is was settled when its first event was written, or before
        if c["by"] == "person":
            if c.get("identity") != "scan":             # a scan is settled only at its confirm yes
                user(sha, where, recs)
        elif recs and text is not None and not text[1].get("scan") and not any(
                e.get("by") == "user" for e in live(sha)):         # the user's word stands (review fix S7)
            got = lit_identify.automatic(lit_identify.joined(recs), lit_identify.page_one(text[0]))
            if got is not None:
                put("id", where, sha256=sha, paper=True, identifiers=lit_collection_papers.identifiers(got["fields"]),
                    record=got, by="auto", rule=lit_identify.AUTO_RULE, replaces=[])
    return done


def checkout_key(run: Path, collection: Path) -> str:
    """Which copy of a run this is, and for which collection, for its local record (review fix S9): a hash of its
    checkout's git folder (or the run folder's absolute path outside git) and of the collection's folder. Never
    written to the collection."""
    where = lit_project.git_dir(run) or Path(run).resolve()
    return hashlib.sha256(f"{where}\0{Path(collection).resolve()}".encode("utf-8")).hexdigest()[:32]


def written_path(key: str) -> Path:
    return lit_paths.state_dir() / "collection" / "written" / f"{key}.json"


def read_written(key: str) -> dict[str, str]:
    """A copy's own last write of each subject: subject -> the digest of its payload."""
    path = written_path(key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(data)
    except FileNotFoundError:
        return {}
    except (UnicodeDecodeError, ValueError):
        raise LitError(f"{path} isn't lit's record of what this copy of a run wrote to the collection; delete it, "
                       "and lit compares with the collection's latest again") from None
    return data


def stale_out(subject: str, payload: dict, have: dict) -> bool:
    """A full-text "out" (the paper isn't at full text) that the collection needs no word of: no full-text decision
    for that paper was ever written (review fix S8)."""
    return payload["kind"] == "decision" and payload["stage"] == "fulltext" and payload["state"]["kind"] == "out" \
        and subject not in have


def write_run(coll, db, store, p: lit_project.Project) -> Counter:
    """What the run holds that the collection lacks, appended: its papers and decisions, then its kept files; then the
    project's declaration (mark). A paper or a decision is written when it differs from this copy's own last write of
    it (its local record), or from the collection's latest when the record has none (review fix S9), and always when
    the collection has no event of it (a new collection folder, an index file restored to an older copy). What it
    wrote, by kind."""
    coll.clean_parts()
    lit_where.whole_now(coll, lit_where.Index(coll, db.events))
    done: Counter = Counter()
    have = db.subjects()
    key = checkout_key(store.run, coll.folder)
    mine = read_written(key)
    now = dict(mine)
    for subject, payload in run_events(store, p):
        if stale_out(subject, payload, have):
            continue
        digest = lit_collection.digest(payload)
        now[subject] = digest
        if subject in have and mine.get(subject, have[subject]) == digest:
            continue
        body = {k: v for k, v in payload.items() if k != "kind"}
        coll.append(payload["kind"], **body)
        have[subject] = digest
        done[payload["kind"]] += 1
    if now != mine:
        with coll.locked():
            lit_store.atomic(written_path(key), json.dumps({**read_written(key), **now}, sort_keys=True) + "\n")
    done.update(kept_files(coll, db, store, p, have))
    marked = lit_where.mark(coll, db.index, p)
    if marked:
        done[marked] += 1
    return done


def run_link(run: Path) -> Path | None:
    """A link on the way to a run, among the files and folders directly in it, or directly in its pdfs/ folder, whose
    files the kept lines and the full-text decisions are read against; inbox/ aside, which the collection never reads.
    None when there is none."""
    link = lit_project.through_link(run)
    if link is not None:
        return link
    for entry in sorted(Path(run).iterdir()):
        if entry.name == "inbox":
            continue
        if entry.is_symlink():
            return entry
        if entry.name == "pdfs" and entry.is_dir():
            for f in sorted(entry.iterdir()):
                if f.is_symlink():
                    return f
    return None


def written(done: Counter) -> str:
    parts = [f"{n} {noun if n == 1 else noun + 's'}" for kind, noun in WRITTEN if (n := done.get(kind))]
    said = [f"{', '.join(parts)} written"] if parts else []
    if n := done.get("back"):
        said.append(f"{n} {'file' if n == 1 else 'files'} put back that the collection had lost")
    return "; ".join(said) or "nothing new"


def sync(coll, paths: list[Path], name: str | None) -> int:
    """`lit collection sync <run>...`: each run read through lit_store.Store, never Store.open. A run whose project
    isn't in is refused (exit 2), the others written. A run path that is, or goes through, a link is refused before
    anything is read, and so is a run holding a link among its own files (run_link; lit 0.7.1)."""
    for path in paths:
        link = lit_project.through_link(path)
        if link is not None:
            raise LitError(f"{lit_project.link_said(path, link)}; {lit_project.USERS_CALL}")
        if not lit_places.is_run(path):
            raise LitError(f"{path}: not a lit run folder (no plan.md and records.jsonl)")
        link = run_link(path)
        if link is not None:
            raise LitError(f"{lit_project.link_said(link, link)}, so nothing of {path} goes there; "
                           f"{lit_project.USERS_CALL}")
    code = 0
    db = lit_collection_db.current(coll)            # the lock let go before files are stored and texts read (S4)
    for run in paths:
        p = lit_project.project_of(run, name)
        if not p.in_:
            if p.declared == "out":
                lit_where.mark(coll, db.index, p)
            lit_collection_db.seen(p)
            print(f"sync: {run}: {said_of(p)}")
            code = 2
            continue
        why = lit_where.blocked(p, db.index)
        if why:
            print(f"sync: {run}: {said_of_blocked(p, why)}")
            code = 2
            continue
        done = write_run(coll, db, lit_store.Store(run), p)
        print(f"sync: {p.name}, {p.rel(run)}: {written(done)}")
    return code
