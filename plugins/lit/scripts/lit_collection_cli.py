"""`lit collection <action>` (collection spec §3, §4): lit's collection, one store of the papers across projects.
Standard library only; Python 3.11+.

- **project** says which project each path belongs to, and whether it is declared in (§2.6), and names each lit.toml
  in a subfolder that it ignores (only the checkout's top folder's counts). It needs no collection.
- **add** stores each PDF and Word file of the projects declared in, with its `file` event and its text (§3.2), and
  counts per project. It refuses a folder whose files belong to more than one project: each project's folder goes on
  its own, with its own skip list. It never moves, changes or deletes an original, and never writes a project's
  lit.toml: for a project not declared it prints the line to add. Files of projects not in, those that a run near them
  or the kit got from a project not in (lit_places.marked), lit run folders (for `sync`), the skip list's files and
  kinds lit doesn't keep are left out and listed. A project declared out that the collection still shows gets its
  `project-out`; one declared in again, its `project-in`.
- **sync** writes what a lit run holds that the collection lacks, reading the run without opening it (§3.1); a run
  whose project isn't in is refused.
- **identify** finds each unidentified file's candidates and settles what the automatic test can (§3.3 steps 1 and
  2); the rest go to agents or to the user's list. **resume** runs the calls a limit queued. Their calls go through
  lit's client, with a call store in lit's state folder (§2.5).
- **batch** writes the files that wait for an agent, with their first pages and candidates, and claims them;
  `batch --reopen <id>` gives up a batch whose agent stopped, so its files without an answer wait again; **ingest**
  records the agents' answers, accepting only quotes that check (§3.3 step 3), and makes a file whose agent read its
  own title, first author and year wait for identify's search of them (§3.5). For answers given before lit 0.7.3,
  `ingest --again` judges again the refused ones under the current rules, and `batch --retry-none` sends back to
  agents, once, the files they answered none under the first brief. **claim** takes over files whose owner no longer
  runs.
- **review** writes this computer's list for the user; **apply** records the answers filled in there (§3.3 step 4).
  **link** and **exclude** are the user's word on two identifiers, and on a paper or a file out of every search.
- **status** counts the files and papers, how each file was identified, what waits for an agent, a search of an
  agent's reading or the user (and the files identify hasn't looked at yet), the open batches with their age, the
  texts' troubles, exclusions, projects in, out, seen without a declaration and hidden by another project's
  project-out, the papers known only by a run, the records that cross a distinct pair, each computer's last event,
  unreadable lines, names lit didn't write and queued calls (§3.3). It lists the files that are gone from the
  collection, those not synced here for over 7 days, and those that no event names. It writes nothing.

- **find**, **text** and **show** search the collection's records and the papers' text, from any folder (§4). They
  print no absolute path but a file's in the collection, and write nothing to the collection or to any project.

- **path** and **put** answer the kit's questions about a project's library, and **extract** makes missing texts
  (lit_collection_put; collection wiring spec §3.7).
- **collect** checks a run's PDFs against the collection, adds what is missing, and with `--delete --yes` deletes the
  old copies; **restore** copies them back (lit_collection_move; collection wiring spec §5).

Every action but `project`, `path` and `put` opens the collection (its folder must be there: lit never makes it) and
all of those but `restore` check that sqlite3 has FTS5; every action but `project`, `path`, `restore`, `find`, `text`
and `show` removes this computer's `.part` files over a day old, and makes files that can still be written over
read-only."""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_collection_db  # noqa: E402
import lit_collection_find  # noqa: E402
import lit_collection_move  # noqa: E402
import lit_collection_papers  # noqa: E402
import lit_collection_put  # noqa: E402
import lit_collection_runs  # noqa: E402
import lit_collection_text  # noqa: E402
import lit_identify  # noqa: E402
import lit_places  # noqa: E402
import lit_project  # noqa: E402
import lit_versions  # noqa: E402
import lit_retrieval  # noqa: E402
import lit_where  # noqa: E402
from lit_paths import LitError  # noqa: E402

STORABLE = (".pdf", ".docx", ".doc")


def counted(n: int, noun: str, plural: str | None = None) -> str:
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def main(args: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lit collection")
    actions = ap.add_subparsers(dest="action", required=True, metavar="action")
    where = actions.add_parser("project", help="the project each path belongs to, and whether it is declared in")
    where.add_argument("paths", nargs="+", type=Path)
    where.add_argument("--project", metavar="NAME")
    add_ = actions.add_parser("add", help="store PDFs and Word files, with their text")
    add_.add_argument("paths", nargs="+", type=Path)
    add_.add_argument("--project", metavar="NAME")
    add_.add_argument("--skip-list", type=Path, metavar="FILE")
    sync = actions.add_parser("sync", help="write what a run holds that the collection lacks; the run is left as it is")
    sync.add_argument("paths", nargs="+", type=Path, metavar="run")
    sync.add_argument("--project", metavar="NAME")
    actions.add_parser("identify", help="find candidates, settle what the automatic test can, search the agents' "
                                         "readings, get the other version's text for a comparison, and join two "
                                         "files of one paper")
    actions.add_parser("resume", help="run the queued calls that are due")
    batch_ = actions.add_parser("batch", help="write the next batch of files for an agent to identify, or to "
                                               "compare with another version")
    batch_.add_argument("--count", action="store_true")
    batch_.add_argument("--all", action="store_true")
    batch_.add_argument("--reopen", metavar="ID", help="close an open batch whose agent stopped without finishing")
    batch_.add_argument("--retry-none", action="store_true",
                        help="send back to agents the files they answered none under the first brief")
    ingest_ = actions.add_parser("ingest", help="record agents' answers")
    ingest_.add_argument("files", nargs="*", type=Path, metavar="file")
    ingest_.add_argument("--again", action="store_true", help="judge again the answers refused before")
    claim_ = actions.add_parser("claim", help="take over files whose owner no longer runs")
    whose = claim_.add_mutually_exclusive_group(required=True)
    whose.add_argument("sha256", nargs="?")
    whose.add_argument("--from", dest="frm", metavar="COMPUTER")
    actions.add_parser("review", help="write this computer's list for the user")
    actions.add_parser("apply", help="record the answers the user filled in there")
    link_ = actions.add_parser("link", help="two identifiers are one paper, or are not")
    link_.add_argument("--distinct", action="store_true")
    link_.add_argument("a")
    link_.add_argument("b")
    out_ = actions.add_parser("exclude", help="take a paper or a file out of every search")
    out_.add_argument("what", metavar="identifier|sha256")
    out_.add_argument("--why", required=True, metavar="TEXT")
    path_ = actions.add_parser("path", help="where files are, by SHA-256, and whether a project uses the collection")
    path_.add_argument("sha256s", nargs="*", metavar="sha256")
    path_.add_argument("--stdin", action="store_true", help="read SHA-256s from standard input too, one per line")
    put_ = actions.add_parser("put", help="store files of a project's library, each under its name there")
    put_.add_argument("--stdin", action="store_true", required=True,
                      help="read one JSON object per line: sha256, name (relative to the project's folder) and, unless "
                           "the file is in the collection already, path; `named`: true when a person named this one "
                           "file, so that a link to it is followed")
    for sub in (path_, put_):
        sub.add_argument("--project-dir", type=Path, required=True, metavar="DIR")
    extract_ = actions.add_parser("extract", help="make the text of stored files that have none")
    extract_.add_argument("sha256s", nargs="+", metavar="sha256")
    collect_ = actions.add_parser("collect", help="add what a run's pdfs/ has and the collection lacks, and say what "
                                                  "isn't there; the run is left as it is")
    collect_.add_argument("paths", nargs="+", type=Path, metavar="run")
    collect_.add_argument("--delete", action="store_true",
                          help="count the PDFs in pdfs/ that can be deleted, and say what stays and why")
    collect_.add_argument("--yes", action="store_true", help="with --delete: delete them")
    restore_ = actions.add_parser("restore", help="copy a run's PDFs back out of the collection, never over a file")
    restore_.add_argument("paths", nargs="*", type=Path, metavar="run")
    restore_.add_argument("--stdin", action="store_true",
                          help="instead of runs, read one JSON object per line: name (relative to the project's "
                               "folder) and sha256")
    restore_.add_argument("--project-dir", type=Path, metavar="DIR")
    actions.add_parser("status", help="files, papers, identification, what waits, and each computer's last event")
    find_ = actions.add_parser("find", help="search the papers' titles, authors, venues and abstracts")
    find_.add_argument("words", nargs="+")
    find_.add_argument("--year", metavar="Y[-Y]")
    find_.add_argument("--author", metavar="NAME")
    find_.add_argument("--project", metavar="NAME")
    text_ = actions.add_parser("text", help="search the papers' text, and give passages with their PDF page")
    text_.add_argument("words", nargs="+")
    text_.add_argument("--paper", metavar="ID")
    show_ = actions.add_parser("show", help="one paper in full")
    show_.add_argument("identifier", metavar="identifier|sha256")
    for sub in (find_, text_):
        sub.add_argument("--limit", type=positive, default=lit_collection_find.LIMIT, metavar="N")
    for sub in (find_, text_, show_, path_, put_, restore_):
        sub.add_argument("--json", action="store_true")
    a = ap.parse_args(args)
    if a.action == "ingest" and a.again and a.files:
        raise LitError("ingest --again takes no file: it judges again the refused answers this computer holds")
    if a.action == "ingest" and not a.again and not a.files:
        raise LitError("ingest: name the answers file of a batch, or give --again")
    if a.action == "collect" and a.yes and not a.delete:
        raise LitError("collect: --yes goes with --delete")
    if a.action == "restore":
        if bool(a.paths) == a.stdin or a.stdin != (a.project_dir is not None) or a.json and not a.stdin:
            raise LitError("restore: name run folders, or give --stdin with --project-dir (and --json)")
        coll = lit_collection.open_collection()
        return lit_collection_move.restore_named(coll, a.project_dir, a.json) if a.stdin else \
            lit_collection_move.restore(coll, a.paths)
    if a.action in ("find", "text", "show"):
        return lit_collection_find.run(a.action, a)
    if a.action == "path":
        return lit_collection_put.path(a.sha256s, a.stdin, a.project_dir, a.json)
    if a.action == "put":
        return lit_collection_put.put(a.project_dir, a.json)
    name = project_name(getattr(a, "project", None))
    if a.action == "project":
        return project(a.paths, name)
    coll = lit_collection.open_collection()
    coll.clean_parts()
    lit_collection_db.need_fts5()
    if a.action == "sync":
        return lit_collection_runs.sync(coll, a.paths, name)
    if a.action == "collect":
        return lit_collection_move.collect(coll, a.paths, a.delete, a.yes)
    if a.action in ("identify", "resume", "apply"):
        with lit_identify.open_calls() as (_, client):
            db = lit_collection_db.current(coll)        # the database's lock let go before any call (review fix S4)
            act = {"identify": lit_identify.identify, "resume": lit_identify.resume, "apply": lit_identify.apply}
            return act[a.action](coll, db, client)
    if a.action in ("batch", "ingest", "claim", "review", "status"):
        with lit_collection_db.open_db(coll) as db:
            if a.action == "status":
                return status(coll, db)
            if a.action == "batch":
                return lit_identify.batch(coll, db, a.count, a.all, a.reopen, a.retry_none)
            if a.action == "ingest":
                return lit_identify.ingest_again(coll, db) if a.again else lit_identify.ingest(coll, db, a.files)
            if a.action == "review":
                return lit_identify.review(coll, db)
            return lit_identify.claim(coll, db, a.sha256, a.frm)
    if a.action == "extract":
        return lit_collection_put.extract(coll, a.sha256s)
    if a.action == "link":
        return link(coll, a.a, a.b, a.distinct)
    if a.action == "exclude":
        return exclude(coll, a.what, a.why)
    return add(coll, a.paths, name, a.skip_list)


def positive(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"{text}: a whole number, 1 or more")
    return int(text)


def identifier(text: str, files: bool) -> str:
    """An identifier as events name it; with `files`, a file's SHA-256 too (as sha256:<hex>). LitError for a key
    (file:, run:) or anything else."""
    name = lit_collection_papers.parse_identifier(text)
    if name.startswith(lit_collection_papers.TAGS) or (files and name.startswith("sha256:")):
        return name
    raise LitError(f"{text}: " + ("an identifier (doi:, openalex:, pmid:, arxiv:) or a file's SHA-256" if files else
                                  "an identifier (doi:, openalex:, pmid:, arxiv:), not a file or a key"))


def link(coll, a: str, b: str, distinct: bool) -> int:
    """`lit collection link [--distinct] <a> <b>`: on the user's word, two identifiers are one paper, or are not (a
    `link` or a `distinct` event; the later one of a pair holds)."""
    x, y = identifier(a, False), identifier(b, False)
    if x == y:
        raise LitError(f"link: {x} twice")
    coll.append("distinct" if distinct else "link", a=x, b=y)
    print(f"link: {x} and {y} " + ("are two papers" if distinct else "are one paper"))
    return 0


def exclude(coll, what: str, why: str) -> int:
    """`lit collection exclude <identifier|sha256> --why <text>`: a paper or a file out of every search; its events
    stay."""
    name, why = identifier(what, True), " ".join(why.split())
    if not why:
        raise LitError("exclude: --why needs the reason")
    coll.append("excluded", what=name, why=why)
    print(f"exclude: {name} is out of every search: {why}")
    return 0


# -- status ----------------------------------------------------------------------------------------------------------

RUNS_SHOWN = 20


def utc(when) -> str:
    """An ISO time as status prints it: 2026-12-21 10:00 UTC."""
    import lit_store
    return f"{lit_store.moment(str(when)).astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"


def ago(when) -> str:
    """How long ago an ISO time was, as status says it: under a minute, minutes, hours, then days."""
    import lit_store
    minutes = int((lit_store._now() - lit_store.moment(str(when))).total_seconds() // 60)
    if minutes < 1:
        return "under a minute ago"
    if minutes < 120:
        return f"{minutes} min ago"
    return f"{minutes // 60} h ago" if minutes < 48 * 60 else f"{minutes // (24 * 60)} days ago"


def counts_line(label: str, counts: list[int], text: str) -> str:
    """A status line, or `<label>: none` when every count in it is 0."""
    return f"{label}: {text}" if any(counts) else f"{label}: none"


LATE = 7                                        # days until a file that is arriving is listed


def odd_files(coll, index: lit_where.Index, files: dict, missing: dict) -> list[str]:
    """The files that someone has to look at (collection wiring spec §2, §3.7), a line for each kind that there is: gone
    ones, those arriving for over LATE days, and files in files/ that no event names."""
    import lit_store

    def few(names: list[str]) -> str:
        return "; ".join(names[:RUNS_SHOWN]) + (f"; and {len(names) - RUNS_SHOWN} more" if len(names) > RUNS_SHOWN
                                                else "")

    def source(sha: str) -> str:
        where = next((w for w in files[sha].sources if isinstance(w.get("project"), dict)), None)
        if where is None:
            return sha
        place = where.get("path") or f"{where.get('run')}, {where.get('lit_id')}"
        return f"{sha} ({where['project']['name']}, {place})"
    old = lit_store._now() - lit_store.timedelta(days=LATE)
    first = {sha: index.files[sha][0]["time"] for sha in missing}
    late = [sha for sha, why in missing.items() if why == lit_where.ARRIVING and lit_store.moment(first[sha]) < old]
    unnamed = sorted(p.name for p in coll.files.iterdir() if (m := lit_collection.FILE_RE.fullmatch(p.name))
                     and m.group(1) not in index.files)
    kinds = (("gone from the collection, or not synced back yet",
              [source(sha) for sha, why in missing.items() if why == lit_where.GONE]),
             (f"not synced here for over {LATE} days", [f"{sha} (stored {first[sha][:10]})" for sha in late]),
             ("files that no event names (a command stopped before it wrote one: run it again)", unnamed))
    return [f"{label}: {counted(len(names), 'file')}: {few(names)}" for label, names in kinds if names]


def status(coll, db) -> int:
    """`lit collection status` (§3.3): one line each for the files, papers, identification, what waits, the texts'
    troubles, exclusions, projects, the papers known only by a run, the computers, unreadable lines, names lit didn't
    write and queued calls. It reads the database, the folder's names and identification's own files on this computer
    (the queue without its lock), and writes nothing."""
    import lit_store
    view, me = db.view, coll.computer()
    files, papers = view.files, view.papers
    out = [f"collection: {coll.folder}"]
    here = sum(f.here for f in files.values())
    index = lit_where.Index(coll, db.events)
    missing = {sha: index.missing(sha) for sha, f in files.items() if not f.here}
    lost = [sha for sha, why in missing.items() if why == lit_where.GONE]
    out.append(f"files: {len(files)}" + (f" ({here} synced here, {len(missing) - len(lost)} not synced here yet"
                                         + (f", {len(lost)} gone from the collection, or not synced back yet" if lost
                                            else "") + ")" if files else ""))
    out += odd_files(coll, index, files, missing)
    shown = view.counted()                              # files not a paper, or excluded unidentified, aside (I-M5)
    by_file = sum(p.key.startswith("file:") for p in shown)
    by_run = sum(p.key.startswith("run:") for p in shown)
    out.append(f"papers: {len(shown)}" + (f", of which {by_file} known only by a file (file:) and {by_run} only by a "
                                          "run, with no identifier (run:)" if shown else ""))
    left = Counter(view.not_counted(sha) for sha in files)
    out.append("not a paper (not counted among the papers): "
               + (counted(left["not a paper"], "file") if left["not a paper"] else "none"))
    out.append("excluded before identification (not counted among the papers): "
               + (counted(left["excluded"], "file") if left["excluded"] else "none"))
    states = Counter(f.state for f in files.values())
    by = Counter(f.by for f in files.values() if f.state == "identified")
    ids = [by["auto"], by["agent"], by["user"], states["not a paper"], states["part"]]
    out.append(counts_line("identified", ids, f"{ids[0]} by the automatic test, {ids[1]} by an agent, {ids[2]} by the "
                                              f"user; {ids[3]} not a paper; {ids[4]} part or version"))
    agents = lit_identify.waiting_for_agents(view, me)
    busy = {sha for b in lit_identify.open_batches().values() for sha in b["files"]}
    routed, said = lit_identify.latest(lit_identify.CANDIDATES), lit_identify.latest(lit_identify.SAID)
    fresh = sum(1 for sha, f in files.items() if f.owner == me and f.state == "unidentified" and f.broken is None
                and not lit_identify.excluded(view, f) and (lit_identify.last_word(sha, routed, said) is None or
                                                            lit_identify.accepted_last(sha, routed, said)))
    reads = len(lit_identify.waiting_for_search(view, me))     # an agent's reading, to search (lit 0.7.3)
    texts = len(lit_versions.waiting_for_text(view, me, busy))           # the other version's text (lit 0.7.4)
    compare = len(lit_versions.waiting_for_comparison(view, me, busy))   # routed to compare, not in a batch yet
    held = [sha for sha in busy if sha not in agents and sha in files and files[sha].owner == me      # Q6's re-check:
            and files[sha].state == "unidentified" and not lit_identify.excluded(view, files[sha])    # a late reading
            and (said.get(sha) or {}).get("verdict") in (lit_identify.READ, lit_identify.TO_COMPARE)  # for a file in
            and lit_identify.last_word(sha, routed, said) is said.get(sha)]                           # an open batch
    agents = [*agents, *held]
    waits = [len(agents), sum(sha in busy for sha in agents), len(lit_identify.for_user(view, me)),
             sum(1 for f in files.values()
                 if f.state == "unidentified" and f.owner != me and not lit_identify.excluded(view, f)), fresh, reads,
             texts, compare]
    out.append(counts_line("waiting", waits, f"{waits[0]} for an agent ({waits[1]} in an open batch), {reads} for a "
                                             "search of an agent's reading (lit collection identify), "
                                             f"{texts} for the other version's text (lit collection identify), "
                                             f"{compare} for a comparison (lit collection batch), "
                                             f"{waits[2]} on the user's list, {waits[3]} owned by another computer"
                                             + (f"; {fresh} not looked at yet (lit collection identify)" if fresh
                                                else "")))
    opened = lit_identify.open_batches()                # with their age and the command (review fix I-I2)
    out.append("open batches: " + (", ".join(f"{bid} ({lit_identify.files(len(b['files']))}, opened {ago(b['time'])})"
                                             for bid, b in sorted(opened.items()))
                                   + "; for one whose agent stopped without finishing: lit collection batch --reopen "
                                     "<id>" if opened else "none"))
    texts = [f.text or view.text_event(sha) or {} for sha, f in files.items()]
    docs = sum(f.ext == "doc" for f in files.values())
    trouble = [sum(bool(t.get(k)) for t in texts) for k in ("scan", "cut", "timeout", "unreadable")] + [docs, sum(
        1 for t in texts if not t.get("scan") and t.get("pages") and (t.get("thin") or 0) * 2 > t["pages"])]
    trouble[2] = sum(view.timed_out(sha) for sha in files)     # files whose every text event timed out (S14)
    out.append(counts_line("text", trouble, f"{counted(trouble[0], 'scan')}, {trouble[1]} cut, {trouble[2]} timed "
                                            f"out, {trouble[3]} unreadable, "
                                            + ("1 .doc without its text" if docs == 1 else
                                               f"{docs} .doc files without their text")
                                            + f", {trouble[5]} with most pages nearly empty"))
    gone = [sum(f.excluded is not None for f in files.values()), sum(p.excluded is not None for p in papers.values())]
    out.append(counts_line("excluded", gone, f"{counted(gone[0], 'file')}, {counted(gone[1], 'paper')}"))
    named = {s.project["name"] for s in view.sightings} | {
        w["project"]["name"] for f in files.values() for w in f.sources if isinstance(w.get("project"), dict)}
    marked = view.projects()
    ins = sorted(named | {n for n, v in marked.items() if v == "in"})
    outs = sorted(n for n, v in marked.items() if v == "out" and n not in named)
    unseen = sorted(n for n in lit_collection_db.read_seen() if n not in ins and n not in outs)
    others = [f"{n} (by {', '.join(by)})" for n, by in view.hidden_by_others().items()]
    groups = [("in", ins), ("out (hidden)", outs), ("seen here without a declaration", unseen)]
    out.append("projects: " + ("; ".join(f"{label}: {', '.join(names) or 'none'}" for label, names in groups)
                               + (f"; hidden by another project's project-out (a shared root commit): "
                                  f"{', '.join(others)}" if others else "")
                               if ins or outs or unseen or others else "none"))
    runs = [f"{s.project['name']}, {s.run}, {s.lit_id}" for k in sorted(papers) if k.startswith("run:")
            for s in papers[k].sightings[:1]]
    more = f"; and {len(runs) - RUNS_SHOWN} more" if len(runs) > RUNS_SHOWN else ""
    out.append(f"papers known only by a run, with no identifier: {'; '.join(runs[:RUNS_SHOWN]) + more or 'none'}")
    out.append("records that cross a distinct pair, kept apart from every paper: "
               + ("; ".join(f"{source} {sid}" for source, sid in view.crossing) or "none"))
    last: dict[str, dict] = {}
    for e in db.events:                     # in order: by time, then computer and number
        last[lit_collection_papers.computer_of(e)] = e
    out.append("computers: " + ("; ".join(f"{c} ({e['host']}), last event {utc(e['time'])}"
                                          for c, e in sorted(last.items())) or "none"))
    bad = db.bad_lines()
    out.append("unreadable lines: " + (f"{sum(bad.values())} (" + ", ".join(
        c if len(bad) == 1 else f"{c}: {n}" for c, n in bad.items()) + ")" if bad else "none"))
    out.append(f"names lit didn't write: {'; '.join(coll.strays()) or 'none'}")
    queue = lit_store.read_jsonl(lit_identify.folder() / lit_store.QUEUE)
    nxt = min((e["due"] for e in queue), key=lit_store.moment, default=None)
    out.append(f"queued calls: {len(queue)}, the next due {utc(nxt)}" if queue else "queued calls: none")
    for line in out:
        print(line)
    return 0


def project_name(name: str | None) -> str | None:
    if name is None:
        return None
    if not name.strip() or "/" in name:
        raise LitError("--project NAME: a project's name, without a slash")
    return name.strip()


def described(p: lit_project.Project) -> str:
    """Where a path belongs, as `project` prints it."""
    if p.name is None:
        return f"can't tell its project: {p.why}"
    if p.declared is None:
        return f"{p.name}, not declared: {lit_project.line(p)}"
    return f"{p.name}, declared {p.declared}"


def project(paths: list[Path], name: str | None) -> int:
    """`lit collection project`: one line per path. Nothing is written anywhere."""
    for path in paths:
        if lit_project.through_link(path) is None and not path.exists():
            raise LitError(f"{path}: no such file or folder")
    for path in paths:
        link = lit_project.through_link(path)
        if link is not None:                    # add would refuse it: said before its target is described (0.7.1)
            print(f"{lit_project.link_said(path, link)}; {lit_project.USERS_CALL}")
            continue
        got = lit_project.project_of(path, name)
        print(f"{path}: {described(got)}")
        for other in lit_project.nested(path) if got.git and got.root else []:
            print(f"{path}: {other}: ignored: only the lit.toml at the checkout's top folder ({got.root / 'lit.toml'}) "
                  "counts")
    return 0


# -- add -------------------------------------------------------------------------------------------------------------

def in_sources(rel: str) -> bool:
    """Whether a path is in a kit project's notes/lit/sources/ (drafts, coauthors' papers: no title search)."""
    parts = PurePosixPath(rel).parts
    return any(parts[i:i + 3] == ("notes", "lit", "sources") for i in range(len(parts)))


def read_skip_list(path: Path) -> tuple[set, set]:
    """--skip-list: one SHA-256 or path per line; blank lines aside."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        raise LitError(f"--skip-list {path}: {e}") from None
    shas, paths = set(), set()
    for raw in (x.strip() for x in lines):
        if lit_collection.SHA_RE.fullmatch(raw.lower()):
            shas.add(raw.lower())
        elif raw:
            paths.add(Path(raw).expanduser().resolve())
    return shas, paths


def walk(top: Path, collection: Path, runs: list[Path], links: list[Path] | None = None):
    """The files under a path, in order: hidden folders, the collection's own folder and lit run folders pruned (run
    folders listed in `runs`: `sync` stores their kept files, knowing each one's paper; plan settled point 26). A file
    given inside a run folder is left for sync too. A linked file or folder is
    never followed, a broken one included, and is listed in `links` (lit 0.7.1)."""
    if not top.is_dir():
        run = next((d for d in top.parents if lit_places.is_run(d)), None)
        if run is not None:
            runs.append(run)
        else:
            yield top
        return
    for folder, dirs, names in os.walk(top):
        here = Path(folder)
        if lit_places.is_run(here):
            runs.append(here)
            dirs[:] = []
            continue
        if os.path.realpath(here) == collection:
            dirs[:] = []
            continue
        kept = []
        for d in sorted(d for d in dirs if not d.startswith(".")):
            if (here / d).is_symlink():
                if links is not None:
                    links.append(here / d)
            else:
                kept.append(d)
        dirs[:] = kept
        for n in sorted(names):
            if n.startswith("."):
                continue
            if (here / n).is_symlink():
                if links is not None:
                    links.append(here / n)
                continue
            yield here / n


def link_lines(links: list[Path]) -> list[str]:
    """The links add didn't follow, one line each; a folder holding more than three (as renv's package folders) gets
    one line with their count and the first three names."""
    by_folder: dict[Path, list[Path]] = {}
    for link in dict.fromkeys(links):
        by_folder.setdefault(link.parent, []).append(link)
    out = []
    for folder, these in by_folder.items():
        out += ([f"  {folder}: {len(these)} links: {', '.join(x.name for x in these[:3])} and {len(these) - 3} more"]
                if len(these) > 3 else [f"  {link}" for link in these])
    return out


class Added:
    """What `add` did, for its lines: its counts per project (review fix I-I1)."""

    def __init__(self):
        self.stored: Counter = Counter()        # a project's name -> files stored
        self.already: Counter = Counter()       # -> of those, files in the collection already
        self.texts: Counter = Counter()         # -> texts read
        self.met: set = set()                   # the projects whose files add stored or met in the collection
        self.listed = 0
        self.stay: list[Path] = []              # files that came from a project not in, by the line of a run near them
        self.out: Counter = Counter()           # a project not in -> its files
        self.runs: list[Path] = []
        self.links: list[Path] = []             # linked files and folders, never followed (lit 0.7.1)
        self.not_kept: Counter = Counter()      # an extension -> files
        self.unsynced: list[str] = []
        self.gone: list[str] = []               # as unsynced, but this computer had them whole before
        self.docs: set = set()
        self.scans: set = set()

    def lines(self) -> list[str]:
        out = [f"add: {name}: {counted(self.stored[name], 'file')} stored"
               + (f" ({counted(self.already[name], 'was', 'were')} in the collection already)"
                  if self.already[name] else "")
               + f"; {counted(self.texts[name], 'text')} read" for name in sorted(self.met)] or [
            "add: 0 files stored; 0 texts read"]
        if self.out:
            out.append("add: skipped files of projects not in the collection:")
            out += [f"  {what}: {counted(n, 'file')}" for what, n in self.out.items()]
        if self.links:
            out.append("add: links not followed (lit's collection reads nothing through a link):")
            out += link_lines(self.links)
        if self.runs:
            out.append("add: lit run folders, for lit collection sync:")
            out += [f"  {run}" for run in dict.fromkeys(self.runs)]
        if self.not_kept:
            out.append("add: not stored, of kinds lit doesn't keep: "
                       + ", ".join(f"{n} {ext}" for ext, n in sorted(self.not_kept.items())))
        if self.listed:
            out.append(f"add: left out by --skip-list: {self.listed}")
        if self.stay:
            out.append("add: left out, since a run's log or the kit's record says that they came from a project that "
                       "isn't in the collection:")
            out += [f"  {path}" for path in self.stay]
        if self.unsynced:
            out.append(f"add: still arriving from another computer (not synced here yet), left alone, their file "
                       f"events written: {', '.join(self.unsynced)}")
        if self.gone:
            out.append(f"add: {lit_where.AWAY[lit_where.GONE]}: a copy with other bytes has the name, and is left "
                       f"alone: {', '.join(self.gone)}")
        last = []
        if self.docs:
            last.append(f"{counted(len(self.docs), '.doc file')} stored without "
                        + ("its text" if len(self.docs) == 1 else "their text"))
        if self.scans:
            last.append(f"{counted(len(self.scans), 'scan')}, whose text isn't searched")
        if last:
            out.append(f"add: {'; '.join(last)}")
        return out


def project_for(projects: lit_project.Projects, path: Path, name: str | None) -> lit_project.Project:
    """A walked file's project: inside git its own, whatever --project says (plan settled point 2); outside git, the
    one --project names."""
    p = projects.of(path)
    return p if p.git or not name else projects.of(path, name)


def out_label(p: lit_project.Project, top: Path, why: str | None = None) -> str:
    if why:
        return f"{p.name} (declared in here, but {why})"
    if p.name is None:
        return f"{top.resolve()} (can't tell its project: {p.why})"
    if p.declared is None:
        return f"{p.name} (not declared: {lit_project.line(p)})"
    return f"{p.name} (declared {p.declared})"


def one_project(top: Path, collection: str, projects: lit_project.Projects, name: str | None) -> None:
    """A folder whose PDF and Word files belong to more than one project is refused (review fix I-I1): each project's
    folder is added on its own, so a project's private sources are skipped by its own skip list."""
    found: dict[tuple, lit_project.Project] = {}
    for path in walk(top, collection, []):
        if path.suffix.lower() in STORABLE:
            p = project_for(projects, path, name)
            if p.name is not None:
                found.setdefault((p.name, p.roots), p)
    if len(found) > 1:
        raise LitError(f"{top} holds files of several projects ({', '.join(sorted(p.name for p in found.values()))}): "
                       "add each project's folder on its own")
    for p in found.values():                        # a folder above the project's own (after the re-check)
        where, here = Path(os.path.realpath(p.where)), Path(os.path.realpath(top))
        if where != here and here in where.parents:
            raise LitError(f"{top} is above project {p.name}'s own folder: add {p.where} itself, so that its skip "
                           "list applies")


def add(coll, paths: list[Path], name: str | None, skip_list: Path | None) -> int:
    """`lit collection add` (§3.2). A path that is, or goes through, a link is refused (lit 0.7.1). A file that a run
    near it calls a project's own (lit_places.marked) gets an event that says so, also after one that doesn't."""
    for path in paths:
        link = lit_project.through_link(path)
        if link is not None:
            raise LitError(f"{lit_project.link_said(path, link)}; {lit_project.USERS_CALL}")
        if not path.exists():
            raise LitError(f"{path}: no such file or folder")
        if name:
            lit_project.project_of(path, name)          # --project inside git: refused before anything is stored
    skip_shas, skip_paths = read_skip_list(skip_list) if skip_list else (set(), set())
    projects, did = lit_project.Projects(), Added()
    collection = os.path.realpath(coll.folder)
    for top in paths:
        if top.is_dir():
            one_project(top, collection, projects, name)
    db = lit_collection_db.current(coll)            # the database's lock let go before files are read (review fix S4)
    view = db.view
    index = lit_where.Index(coll, view.events)
    lit_where.whole_now(coll, index)
    have = {(e["sha256"], json.dumps(e.get("from"), sort_keys=True), e.get("own", False)) for e in view.events
            if e["kind"] == "file"}
    met, texted = set(), set()
    nearby: dict[Path, tuple] = {}              # a folder -> the logs near it
    marked: dict[tuple, tuple[set, set]] = {}   # these logs -> the files that they mark: stays, own
    blocked: dict[tuple, str | None] = {}       # a checkout -> why it writes nothing of its project (S2)
    for top in paths:
        for path in walk(top, collection, did.runs, did.links):
            if path.resolve() in skip_paths:
                did.listed += 1
                continue
            p = project_for(projects, path, name)
            if (p.name, p.roots, p.root) not in blocked:
                blocked[(p.name, p.roots, p.root)] = lit_where.blocked(p, db.index)
            if p.name is not None and (p.name, p.roots) not in met:
                met.add((p.name, p.roots))
                lit_where.mark(coll, db.index, p)
                lit_collection_db.seen(p)
            why = blocked[(p.name, p.roots, p.root)]
            if not p.in_ or why:
                if path.suffix.lower() in STORABLE:         # counted by name: a file of a project out isn't read
                    did.out[out_label(p, top, why)] += 1
                continue
            kind = lit_collection_text.kind_of(path)
            if kind is None:
                ext = path.suffix.lower()
                if ext in lit_collection_text.OTHER or ext in STORABLE:
                    did.not_kept[ext] += 1
                continue
            sha = lit_retrieval.sha256(path)
            if sha in skip_shas:
                did.listed += 1
                continue
            folder = path.resolve().parent
            if folder not in nearby:
                nearby[folder] = tuple(lit_places.logs_near(folder))
            near = nearby[folder]
            if near not in marked:
                marked[near] = lit_places.marks(near, "stays"), lit_places.marks(near, "own")
            stays, owned = marked[near]
            if sha in stays:
                did.stay.append(path)
                continue
            was = sha in view.here.files
            did.met.add(p.name)
            whole = was or coll.store(path, sha, kind) is not None
            if whole:
                did.stored[p.name] += 1
                did.already[p.name] += was
            else:                       # a copy still arriving from another computer: left alone, events written
                (did.gone if index.missing(sha) == lit_where.GONE else did.unsynced).append(f"files/{sha}.{kind}")
            text = None
            if sha not in texted:
                texted.add(sha)
                text = lit_collection_text.ensure(coll, view, sha, path, kind)
                did.texts[p.name] += bool(text and text.paged is not None)
            known = view.text_event(sha)
            pages = text.pages if text else (known or {}).get("pages")
            if kind == "doc":
                did.docs.add(sha)
            if (text.scan if text else bool((known or {}).get("scan"))):
                did.scans.add(sha)
            rel = (PurePosixPath(p.rel(path.parent)) / path.name).as_posix()
            where = {"project": p.ident, "path": rel, "sources": in_sources(rel)}
            own, said = sha in owned, (sha, json.dumps(where, sort_keys=True))
            if (*said, own) not in have and (*said, True) not in have:
                coll.append("file", sha256=sha, bytes=path.stat().st_size, ext=kind, pages=pages, whole=whole,
                            **({"own": True} if own else {}), **{"from": where})
                have.add((*said, own))
    for line in did.lines():
        print(line)
    return 0
