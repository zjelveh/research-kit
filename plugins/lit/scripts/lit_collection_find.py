"""Finding things in lit's collection (collection spec §4): `find`, `text` and `show`. Standard library only;
Python 3.11+.

- **The words** become an FTS5 query (fts_query): words are matched together (AND); a quoted phrase stays a phrase;
  `OR` joins two alternatives; hyphens and other punctuation are read as spaces. Every term is quoted, so no word is
  FTS5 syntax. Stemming (porter) matches word forms. The search matches words, not meaning: two wordings of one idea
  are two searches, and every line that says what was found says so.
- **find** searches the index records' titles, authors, venues and abstracts, and gives each paper in rank order (the
  best BM25 of its records): its key and other identifiers, its best record's authors, year, title and venue, its
  files (here, not synced here yet, gone, or none), its other versions and parts marked as such, and each run it is in
  with its latest state there. A file that isn't here is gone when this computer had it, else still arriving
  (lit_where); --json says which in `missing`, which a file that is here doesn't have.
- **text** searches the papers' text page by page, and gives passages: the paper, the PDF page (counted from the
  file's first page), and the lines around each match.
- **show** gives one paper, by any of its identifiers, a key or a file's SHA-256: everything the collection knows.
- **Left out:** excluded papers and files, and the papers and files that only a project now out holds (the view has
  none of those), are found by nothing; a paper only excluded files hold isn't found either. `show` still shows an
  excluded paper or file, saying why it is out. A scan's text isn't searched.
- **Paths:** the only absolute path printed is a file's in the collection; projects and runs are named by project name
  and run folder. Nothing is written to the collection's folder or to any project, and they work from any folder:
  they read the database, which lives in lit's cache, brought up to date first.
- **The strand** (§4.4) searches both indexes for a run whose project is declared in, and fuses the two rankings by
  rank (their BM25 scores aren't on one scale). It returns only papers with an index record, each as one record of
  source `collection` carrying the paper's best index record's fields (OpenAlex's, else Crossref's, PubMed's,
  Semantic Scholar's, arXiv's), so they merge with the run's records by the usual rules. Papers keyed file: or run:,
  and those the collection knows only from this run, are left out and counted. A record's ID is the paper's key, or
  the ID of the run's collection record that shares an identifier with it, so a key that changes adds no record.
  Each run of the strand logs one line in the run's calls.jsonl, which its records name as their call. No setting, or
  a project not declared in: lit's error (exit 2), before any strand runs. A folder that can't be reached: Stopped
  (queued, exit 2)."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection  # noqa: E402
import lit_collection_db  # noqa: E402
import lit_http  # noqa: E402
import lit_identify  # noqa: E402
import lit_match  # noqa: E402
import lit_paths  # noqa: E402
import lit_project  # noqa: E402
import lit_store  # noqa: E402
import lit_where  # noqa: E402
from lit_collection_papers import SOURCE_ORDER, computer_of, identifiers, same_project  # noqa: E402
from lit_http import Stopped  # noqa: E402
from lit_paths import LitError  # noqa: E402

TOKEN_RE = re.compile(r'"([^"]*)"|(\S+)')
RRF_K = 60
UNREACHABLE = "lit's collection can't be reached (its folder isn't there: not synced or mounted)"
YEAR_RE = re.compile(r"(\d{4})(?:-(\d{4}))?")
LIMIT = 20
AUTHORS = 3
MEANING = "The search matches words, not meaning: try other wordings"
MARK, UNMARK = "\x02", "\x03"
GAP = "..."
KIND = {"pdf": "PDF", "docx": ".docx", "doc": ".doc"}
PART_OF = {"version": "another version", "part": "a part"}
ABSTRACT = {"undecided": "not screened yet", "forward": "forwarded on title and abstract",
            "exclude": "excluded on title and abstract", "review": "a review, set aside on title and abstract",
            "out": "out of scope"}
FULLTEXT = {"undecided": "forwarded, not decided at full text", "include": "included at full text",
            "exclude": "excluded at full text", "review": "a review, set aside at full text"}
HIDDEN = " (its reason hidden until the user judges it)"
STAGE_WORDS = {"abstract": "on title and abstract", "fulltext": "at full text"}


def fts_query(words: str) -> str:
    """The words as an FTS5 query (collection spec §4.1): together (AND); a quoted phrase; OR between two
    alternatives; punctuation read as spaces. Every term is quoted, so no word is FTS5 syntax."""
    groups: list[list[str]] = []
    joining = False
    for m in TOKEN_RE.finditer(words or ""):
        phrase, bare = m.groups()
        if bare == "OR":
            joining = bool(groups)
            continue
        parts = re.findall(r"\w+", phrase if phrase is not None else bare)
        terms = (['"' + " ".join(parts) + '"'] if phrase is not None else [f'"{w}"' for w in parts]) if parts else []
        for n, term in enumerate(terms):
            if joining and n == 0:
                groups[-1].append(term)
            else:
                groups.append([term])
        joining = False
    if not groups:
        raise LitError("no words to search for")
    return " AND ".join(g[0] if len(g) == 1 else "(" + " OR ".join(g) + ")" for g in groups)


def state_words(stage: str, state: dict) -> str:
    """A sighting's state at a stage, in words: what it counts as, then its code, or that its reason is hidden (a
    sample paper the user hasn't judged), and whether it waits for the user."""
    kind = state.get("kind") or ""
    table = ABSTRACT if stage == "abstract" else FULLTEXT
    out = table.get(kind) or f"{kind} {STAGE_WORDS.get(stage, stage)}"
    if state.get("hidden"):
        out += HIDDEN
    elif state.get("code"):
        out += f" ({state['code']})"
    if state.get("waiting"):
        out += ", waiting for the user"
    return out


def sighting_state(s) -> tuple[str, str]:
    """A sighting's latest state in words, at full text once it has one, else on title and abstract, else `not
    screened`; and the computer whose event says so."""
    for stage in ("fulltext", "abstract"):
        e = s.states.get(stage)
        if e:
            return state_words(stage, e.get("state") or {}), computer_of(e)
    return "not screened", s.computer


# -- one paper, as all three print it ---------------------------------------------------------------------------------

def best(paper) -> dict:
    """The fields of a paper's best record: by source (OpenAlex first, `collection` records after every index's)."""
    recs = sorted(paper.records, key=lit_identify.rank)
    return recs[0]["fields"] if recs else {}


def run_titles(view) -> dict:
    """(project name, run, lit ID) -> the title a run's paper with no index record carries (its latest event's)."""
    out = {}
    for e in view.events:
        if e["kind"] == "paper" and e.get("title"):
            out[(e["project"]["name"], e["run"], e["lit_id"])] = e["title"]
    return out


def how_identified(f) -> str:
    """How a file was identified, and by whom, in words."""
    if f.state == "unidentified":
        return "not identified yet"
    if f.state == "conflict":
        return "two identifications disagree"
    e = max((x for x in f.settled if x.get("by") == f.by), key=lambda x: (lit_store.moment(x["time"]), x["id"]))
    if e.get("by") == "auto":
        who = "by the automatic test"
    elif e.get("by") == "agent":
        ev = e.get("evidence") or {}
        quoted = ", ".join(f'"{ev[k]}"' for k in ("title", "author", "year") if ev.get(k))
        who = f"by an agent ({computer_of(e)})" + (f", quoting {quoted}" if quoted else "")
    else:
        who = "by the user"
    if f.state == "not a paper":
        return f"not a paper, {who}"
    if f.state == "part":
        return f"{'another version' if e.get('relation') == 'version' else 'a part'}, {who}"
    return f"identified {who}"


def where_from(f) -> str:
    """Where a file came from: the project and path, or the project, run and lit ID (never an absolute path)."""
    out = []
    for w in f.sources:
        name = (w.get("project") or {}).get("name") or "an import"
        out.append(", ".join(str(x) for x in (name, w.get("run") or w.get("path"), w.get("lit_id")) if x))
    return "; ".join(dict.fromkeys(out))


def relation(f) -> str | None:
    """A part's relation to its paper, "version" or "part", as how_identified reads it; None for a paper's own file."""
    if f.state != "part":
        return None
    e = max((x for x in f.settled if x.get("by") == f.by), key=lambda x: (lit_store.moment(x["time"]), x["id"]))
    return "version" if e.get("relation") == "version" else "part"


def place(db, f) -> dict:
    """Where a file is: its `path` when it is whole here; else no path, and `missing`, gone or arriving."""
    return {"path": str(db.coll.files / f"{f.sha}.{f.ext}")} if f.here else {
        "path": None, "missing": db.index.missing(f.sha)}


def file_entry(db, f) -> dict:
    """A file as find and show give it: its place, kind, pages, how it was identified, its relation to the paper (a
    part's: review fix I-I5), where it came from, and why it is excluded."""
    return {"sha256": f.sha, **place(db, f), "kind": f.ext,
            "pages": f.pages, "state": f.state, "identified": how_identified(f), "relation": relation(f),
            "from": where_from(f), "excluded": f.excluded}


def ordered(view, shas) -> list:
    """Files here first, then the others; by SHA-256 within each."""
    return sorted((view.files[s] for s in shas if s in view.files), key=lambda f: (not f.here, f.sha))


def summary(db, paper, titles: dict | None = None) -> dict:
    """What find, text and show print of a paper: its key, identifiers, title, authors, year and venue from its best
    record (a paper with no index record: the title its run carries), its records and the first abstract among them
    (best first), its files and parts, its sightings with their states, and why it is excluded."""
    view = db.view
    f = best(paper)
    title = f.get("title")
    if not paper.records and paper.sightings:
        titles = run_titles(view) if titles is None else titles
        title = next((titles[k] for s in paper.sightings if (k := (s.project["name"], s.run, s.lit_id)) in titles),
                     None)
    sightings = []
    for s in paper.sightings:
        words, computer = sighting_state(s)
        sightings.append({"project": s.project["name"], "run": s.run, "lit_id": s.lit_id, "state": words,
                          "computer": computer})
    authors = f.get("authors") if isinstance(f.get("authors"), list) else ([f["authors"]] if f.get("authors") else [])
    records = sorted(paper.records, key=lit_identify.rank)
    return {"key": paper.key, "identifiers": list(paper.identifiers), "title": title or None,
            "authors": [str(a) for a in authors], "year": f.get("year") or None, "venue": f.get("venue") or None,
            "files": [file_entry(db, x) for x in ordered(view, paper.files)],
            "in": sightings, "records": records,
            "abstract": next((r["fields"]["abstract"] for r in records if r["fields"].get("abstract")), None),
            "parts": [file_entry(db, x) for x in ordered(view, paper.parts)], "excluded": paper.excluded}


def findable(view, paper) -> bool:
    """Whether search may give a paper: it isn't excluded, and a run holds it or a file of it isn't excluded."""
    if paper.excluded is not None:
        return False
    return bool(paper.sightings) or any(
        sha in view.files and not lit_identify.excluded(view, view.files[sha]) for sha in (*paper.files, *paper.parts))


def ended(text: str) -> str:
    text = str(text).strip()
    return text if text.endswith((".", "?", "!")) else text + "."


def citation(s: dict) -> str:
    """Authors (three, then et al.), (year). Title. Venue. A missing piece is left out."""
    who = ", ".join(s["authors"][:AUTHORS]) + (" et al." if len(s["authors"]) > AUTHORS else "")
    head = " ".join(x for x in (who, f"({s['year']})" if s["year"] else "") if x)
    return " ".join(ended(x) for x in (head, s["title"] or "", s["venue"] or "") if x)


def brief(x: dict) -> str:
    """A file in find's files line: its path, then its pages (a PDF) or its kind."""
    what = f"{x['pages']} page{'' if x['pages'] == 1 else 's'}" if x["kind"] == "pdf" and x["pages"] else \
        KIND.get(x["kind"], x["kind"])
    return f"{x['path']} ({what})"


def counted(n: int, noun: str) -> str:
    return f"{n} {noun if n == 1 else noun + 's'}"


def emit(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


# -- find (§4.1) ------------------------------------------------------------------------------------------------------

def years(text: str | None) -> tuple[int, int] | None:
    if text is None:
        return None
    m = YEAR_RE.fullmatch(text.strip())
    if not m:
        raise LitError(f"--year {text}: a year or a range of years, as 2019 or 2015-2020")
    lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
    return (lo, hi) if lo <= hi else (hi, lo)


def year_of(fields: dict) -> int:
    """A record's year as a number; 0 when it has none."""
    m = re.match(r"\d{4}", str(fields.get("year") or ""))
    return int(m.group(0)) if m else 0


def by_author(paper, name: str) -> bool:
    """Whether one of the paper's records has an author with that surname, whole and accents folded ("Doe" finds
    Jane Doe, not Doerr; a surname of several words, as van der Berg, too)."""
    want = lit_match.fold(name)
    for r in paper.records:
        authors = r["fields"].get("authors")
        for a in authors if isinstance(authors, list) else [authors] if authors else []:
            folded = lit_match.fold(str(a))
            last = folded.split(",")[0].strip() if "," in folded else folded
            if lit_match.surname(str(a)) == want or last == want or last.endswith(" " + want):
                return True
    return False


def in_project(view, paper, project: str) -> bool:
    """Whether a run of the project holds the paper, or a file of it came from that project."""
    if any(s.project["name"] == project for s in paper.sightings):
        return True
    return any((w.get("project") or {}).get("name") == project
               for sha in (*paper.files, *paper.parts) if sha in view.files for w in view.files[sha].sources)


def find(db, words: str, *, year: str | None = None, author: str | None = None, project: str | None = None,
         limit: int = LIMIT, as_json: bool = False) -> int:
    """`lit collection find` (§4.1)."""
    q, span = fts_query(words), years(year)
    if author is not None and not lit_match.fold(author):
        raise LitError("--author NAME: a surname")
    view, found, seen = db.view, [], set()
    for node, _ in db.records_ranked(q):
        paper = view.paper_of_record(node)
        if paper is None or paper.key in seen:
            continue
        seen.add(paper.key)
        if not findable(view, paper):
            continue
        if span and not span[0] <= year_of(best(paper)) <= span[1]:
            continue
        if author and not by_author(paper, author):
            continue
        if project and not in_project(view, paper, project):
            continue
        found.append(paper)
        if len(found) >= limit:
            break
    titles = run_titles(view)
    shown = [summary(db, p, titles) for p in found]
    for s in shown:                     # its other versions and parts too, marked (review fix I-I5)
        s["files"] = [x for x in (*s["files"], *s["parts"]) if x["excluded"] is None]
    if as_json:
        emit([{k: s[k] for k in ("key", "identifiers", "title", "authors", "year", "venue", "files", "in")}
              for s in shown])
        return 0
    if not shown:
        print(f"find: no paper matches. {MEANING}.")
        return 0
    for n, s in enumerate(shown, 1):
        others = [i for i in s["identifiers"] if i != s["key"]]
        print(f"{n}. {s['key']}" + (f" (also {', '.join(others)})" if others else ""))
        print(f"   {citation(s)}")
        bits = []
        for rel in (None, "version", "part"):
            mark = f" ({PART_OF[rel]})" if rel else ""
            mine = [x for x in s["files"] if x["relation"] == rel]
            away = Counter(x["missing"] for x in mine if not x["path"])
            bits += [brief(x) + mark for x in mine if x["path"]] + [
                f"{away[why]} {lit_where.AWAY[why]}{mark}" for why in (lit_where.ARRIVING, lit_where.GONE) if away[why]]
        print(f"   files: {'; '.join(bits) if bits else 'none'}")
        for x in s["in"]:
            print(f"   {x['project']}, {x['run']}, {x['lit_id']}: {x['state']} ({x['computer']})")
    print(f"find: {counted(len(shown), 'paper')}. {MEANING} too.")
    return 0


# -- text (§4.2) ------------------------------------------------------------------------------------------------------

def windows(passage: str) -> list[list[str]]:
    """The lines around each match of a highlighted page: each line that holds a match (between MARK and UNMARK, which
    may span lines), with one line before and after; windows that touch are merged; the marks removed. Blank lines
    aside."""
    lines = [x for x in passage.split("\n") if x.strip()]
    marked, inside = [], False
    for n, line in enumerate(lines):
        if inside or MARK in line or UNMARK in line:
            marked.append(n)
        for ch in line:
            if ch == MARK:
                inside = True
            elif ch == UNMARK:
                inside = False
    spans: list[list[int]] = []
    for n in marked:
        lo, hi = max(0, n - 1), min(len(lines) - 1, n + 1)
        if spans and lo <= spans[-1][1] + 1:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    clean = [x.replace(MARK, "").replace(UNMARK, "") for x in lines]
    return [clean[lo:hi + 1] for lo, hi in spans]


def text(db, words: str, *, paper: str | None = None, limit: int = LIMIT, as_json: bool = False) -> int:
    """`lit collection text` (§4.2)."""
    q, view = fts_query(words), db.view
    shas = None
    if paper is not None:
        p = view.paper_of(paper)
        if p is None:
            raise LitError(f"no paper or file in the collection has {paper}")
        shas = set(p.files) | set(p.parts)
    out, papers = [], []
    for sha, page, pid, _ in db.pages_ranked(q, shas=shas):
        f = view.files.get(sha)
        if f is None or lit_identify.excluded(view, f) or (f.text or {}).get("scan"):
            continue
        holder = view.papers.get(f.key)
        if holder is None or not findable(view, holder):
            continue
        lines = []
        for n, w in enumerate(windows(db.passage(pid, q))):
            lines += ([GAP] if n else []) + w
        out.append({"key": f.key, "sha256": sha, "page": page, **place(db, f), "lines": lines})
        papers.append(f.key)
        if len(out) >= limit:
            break
    if as_json:
        emit(out)
        return 0
    if not out:
        print(f"text: no passage matches. {MEANING}.")
        return 0
    for x in out:
        print(f"{x['key']}, PDF page {x['page']} ({x['path'] or lit_where.AWAY[x['missing']]})")
        for line in x["lines"]:
            print(f"  {line}")
    print(f"text: {counted(len(out), 'passage')} in {counted(len(set(papers)), 'paper')}. {MEANING} too.")
    return 0


# -- show (§4.3) ------------------------------------------------------------------------------------------------------

def file_line(x: dict) -> str:
    what = ", ".join(str(v) for v in (KIND.get(x["kind"], x["kind"]),
                                      f"{x['pages']} page{'' if x['pages'] == 1 else 's'}"
                                      if x["kind"] == "pdf" and x["pages"] else "") if v)
    bits = [x["path"] or lit_where.AWAY[x["missing"]], what, x["identified"]]
    if x["from"]:
        bits.append(f"from {x['from']}")
    if x["excluded"] is not None:
        bits.append(f"excluded: {x['excluded']}")
    return "  " + ", ".join(b for b in bits if b)


def show(db, identifier: str, *, as_json: bool = False) -> int:
    """`lit collection show` (§4.3): one paper, by any identifier, a key or a file's SHA-256."""
    p = db.view.paper_of(identifier)
    if p is None:
        raise LitError(f"no paper or file in the collection has {' '.join(identifier.split())}")
    s = summary(db, p)
    if as_json:
        emit(s)
        return 0
    none = "none"
    print(s["key"])
    print(f"identifiers: {', '.join(s['identifiers']) or none}")
    print(f"title: {s['title'] or none}")
    print(f"authors: {', '.join(s['authors']) or none}")
    print(f"year: {s['year'] or none}")
    print(f"venue: {s['venue'] or none}")
    print(f"abstract: {' '.join(str(s['abstract']).split()) if s['abstract'] else none}")
    for name, rows in (("records", [f"  {r['source']} {r['source_id']}" for r in s["records"]]),
                       ("files", [file_line(x) for x in s["files"]]), ("parts", [file_line(x) for x in s["parts"]]),
                       ("in", [f"  {x['project']}, {x['run']}, {x['lit_id']}: {x['state']} ({x['computer']})"
                               for x in s["in"]])):
        print(f"{name}:" if rows else f"{name}: {none}")
        for row in rows:
            print(row)
    if s["excluded"] is not None:
        print(f"excluded: {s['excluded']}")
    return 0


def run(action: str, a) -> int:
    """find, text or show, from `lit collection`: the collection opened and its database brought up to date, nothing
    written to the collection's folder."""
    coll = lit_collection.open_collection()
    lit_collection_db.need_fts5()
    with lit_collection_db.open_db(coll) as db:
        if action == "find":
            return find(db, " ".join(a.words), year=a.year, author=a.author, project=a.project, limit=a.limit,
                        as_json=a.json)
        if action == "text":
            return text(db, " ".join(a.words), paper=a.paper, limit=a.limit, as_json=a.json)
        return show(db, a.identifier, as_json=a.json)


# -- the strand (§4.4) ------------------------------------------------------------------------------------------------

def usable(store, reach: bool = True):
    """(the collection, the run's project) for a collection strand (§4.4). No setting, or a project not declared in:
    LitError, exit 2, not queued, since nothing will change. `reach`: open the folder, whose CollectionError the
    strand turns into Stopped (queued)."""
    import lit_collection_runs
    if lit_paths.collection_dir() is None:
        raise LitError("a collection strand needs lit's collection, and none is set: see lit's README, /lit:collection")
    p = lit_project.project_of(store.run)
    if not p.in_:
        raise LitError(f"a collection strand searches lit's collection only in a project declared in: "
                       f"{lit_collection_runs.said_of(p) if p.declared is None else p.name + ' is declared out'}")
    lit_collection_db.need_fts5()
    return (lit_collection.open_collection() if reach else None), p


def query_of(strand: dict) -> str:
    """A collection strand's query as FTS5 reads it; LitError naming the strand when it has no words."""
    try:
        return fts_query(strand["query"])
    except LitError as e:
        raise LitError(f"{strand['id']}: {e}") from None


def fused(*rankings: list[str]) -> list[str]:
    """Reciprocal rank fusion: BM25 scores of the two indexes aren't on one scale, so papers go by their ranks."""
    score: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for n, key in enumerate(ranking, 1):
            score[key] += 1 / (RRF_K + n)
    return sorted(score, key=lambda k: (-score[k], k))


def index_record(paper) -> dict | None:
    """A paper's best index record (SOURCE_ORDER: OpenAlex, Crossref, PubMed, Semantic Scholar, arXiv), never a
    `collection` one; None when it has none."""
    recs = sorted((r for r in paper.records if r["source"] in SOURCE_ORDER), key=lit_identify.rank)
    return recs[0] if recs else None


def only_this_run(view, paper, p, run: str) -> bool:
    """Whether every sighting and every file source of a paper is this run's: the collection knows it only from here."""
    where = [(s.project, s.run) for s in paper.sightings] + [
        (w.get("project"), w.get("run")) for sha in (*paper.files, *paper.parts) if sha in view.files
        for w in view.files[sha].sources]
    return bool(where) and all(isinstance(proj, dict) and same_project(proj, p.ident) and r == run
                               for proj, r in where)


def fetch_page(client, strand: dict, state: dict | None):
    """(records, None, papers held, the call) for a collection strand: the whole search is one page (§4.4)."""
    store = client.store
    try:
        coll, p = usable(store)
    except lit_collection.CollectionError:
        raise Stopped("collection", UNREACHABLE) from None
    q, run = query_of(strand), p.rel(store.run)
    try:
        with lit_collection_db.open_db(coll) as db:
            view = db.view
            by_record, by_page = [], []
            for node, _ in db.records_ranked(q):
                paper = view.paper_of_record(node)
                if paper is not None and paper.key not in by_record:
                    by_record.append(paper.key)
            for sha, *_ in db.pages_ranked(q):
                f = view.files.get(sha)
                if f is None or lit_identify.excluded(view, f) or (f.text or {}).get("scan"):
                    continue
                if f.key in view.papers and f.key not in by_page:
                    by_page.append(f.key)
            mine = [r for r in store.records() if r["source"] == "collection"]
            kept, no_record, this_run, used = [], 0, 0, set()
            cap = strand.get("cap")
            for key in fused(by_record, by_page):
                paper = view.papers[key]
                if not findable(view, paper):
                    continue
                best_record = index_record(paper)
                if key.startswith(("file:", "run:")) or best_record is None:
                    no_record += 1
                    continue
                if only_this_run(view, paper, p, run):
                    this_run += 1
                    continue
                if cap is not None and len(kept) >= cap:
                    continue
                names = set(paper.identifiers)
                sid = next((r["source_id"] for r in mine if r["source_id"] not in used and
                            names & ({r["source_id"]} | set(identifiers(r["fields"])))), None) or key
                if sid in used:
                    sid = key
                used.add(sid)
                kept.append({"source": "collection", "source_id": sid, "fields": dict(best_record["fields"])})
            held = db.held()
    except lit_collection.CollectionError:
        raise Stopped("collection", UNREACHABLE) from None
    now = lit_store.iso_ms(lit_store._now())
    request = lit_http.request_hash("COLLECTION", f"{strand['id']} {strand['query']} {cap} {now}")
    store.log_call(service="collection", purpose=strand["id"], outcome="ok" if kept else "not-found", request=request,
                   count=len(kept), held=held, left_out={"no_index_record": no_record, "only_this_run": this_run})
    if no_record or this_run:
        said = [f"{no_record} with no index record" if no_record else "",
                f"{this_run} known to the collection only from this run" if this_run else ""]
        print(f"{strand['id']}: left out {counted(no_record + this_run, 'paper')}: {', '.join(x for x in said if x)}")
    return kept, None, held, request
