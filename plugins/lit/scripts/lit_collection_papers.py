"""lit's collection as papers (collection spec §2.3): a pure function of the events and of which files and texts are
here, so that every computer with the same events has the same papers, keys and owners. Order across computers never
matters: grouping rests on what events name, unions go in a fixed order, and only display orders by time.

- **A paper is a group of identifiers.** Records join only by lit_merge's identifier rules (same_paper_keys): DOI (a
  version's DOI too), OpenAlex ID, PMID, arXiv ID. A notice joins only by its own DOI. A title never joins, and an
  ISBN never joins: a book's chapters share one. Each record is grouped by its own identifiers, so a run's paper whose
  records the run joined by title is a sighting of each paper its records fall in.
- **`link` and `distinct`** are the user's word on two identifiers: the later event of a pair holds.
- **A paper's key** is worked out each time, never stored: the smallest DOI of a non-preprint record; else the
  smallest DOI; else the smallest OpenAlex ID, PMID, then arXiv ID; else `file:<sha256>`; else
  `run:<project>/<run>/<W>`.
- **Sightings.** A run's paper is its latest `paper` event; a lit ID that another of the run's papers absorbed (a merge,
  `lit link`) is followed into it. A sighting's states are its latest `decision` per stage.
- **Files** (§2.2, §3.3). A file is its own paper (`file:<sha256>`) until it is settled. Its live `id` and `part`
  events settle it: one that names another in `replaces` replaces it, but a user's is replaced only by a user's (the
  other is overruled); a `not-this-paper` withdraws what it names; and a live user settlement overrules every
  non-user one that disagrees with it (review fix S7). Live `id`s of one group make it `identified`, joining its
  paper; ids of two papers are a `conflict` (only the user's count when there is one); parts of one target make it a
  `part` of that paper; a user's "not a paper" stays its own paper. Records of an `id` count only while it is live.
- **A part naming identifiers** goes with the paper that holds one of them (by a record, or by an `id` that names it);
  when none does, its file's own paper holds them and the record its event carries (the code review, 2026-12-22).
- **The part chain** (§3.6, lit 0.7.4). A part that names a file follows that file's own part. A loop of parts is one
  paper keyed by its smallest SHA-256, a file whose chain runs into it goes with it, and its members count as
  unidentified, on the list only; when a user's part is in a loop, the non-user parts in it are set aside and the
  user's part stands (aside() names the parts set aside, for writers to replace). A non-user part that names a file
  is cut when its chain ends at a file that is excluded (itself, or its paper), not a paper, or has no `file` event
  left whose project is in, or in a paper that holds one of its own file's refusals: its file counts as unidentified,
  on the list only (`broken` says why).
- **A record that crosses a `distinct` pair** (its own identifiers hold both sides of one, or its group would share
  a key with a paper across one) joins no paper: it is never merged in by its key, its run's sighting is known by
  its run, and `crossing` lists it, for status (review fix S11).
- **Owners** (§3.3). The lowest computer whose `claim` counts; a claim of a computer another claim names in `from` is
  dropped, unless the two name each other. With no claim, the lowest computer that wrote a `file` event for it.
- **Projects** (§2.6). Two projects as events name them are one project (same_project) when their names are equal
  and their root commits share one, or when either has no root commit and their names are equal: a sighting is kept
  per project so, and a repository whose roots grew (unrelated history merged in) keeps its sightings.
- **Projects out** (§2.6). A `project-out` hides every project it matches (matches(): by root commits when both
  sides have them, else by name), until a later `project-in` of that same project (same_project) undoes it. A hidden
  project's sightings and file sources drop before records are gathered, so it joins nothing, and a file left with no
  source is gone from the view.
- **Exclusions.** The latest `excluded` per what it names: a file, or the paper that holds an identifier.
- **Texts.** A file's text is the first text event, by computer ID, whose text is whole here and readable."""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_merge  # noqa: E402
import lit_store  # noqa: E402
from lit_match import arxiv_key, norm_doi  # noqa: E402
from lit_paths import LitError  # noqa: E402

SOURCE_ORDER = ("openalex", "crossref", "pubmed", "s2", "arxiv")
STATES = ("unidentified", "identified", "conflict", "part", "not a paper")
BY_RANK = {"auto": 1, "agent": 2, "user": 3}
TAGS = ("doi:", "openalex:", "pmid:", "arxiv:")
OPENALEX_RE = re.compile(r"(?:https?://(?:www\.)?openalex\.org/|openalex:)[Ww](\d+)/?", re.I)
PMID_RE = re.compile(r"pmid:(\d+)", re.I)
HEX_RE = re.compile(r"(?:sha256:)?([0-9a-fA-F]{64})", re.I)
FILE_KEY_RE = re.compile(r"file:([0-9a-fA-F]{64})", re.I)
RUN_KEY_RE = re.compile(r"run:\S+/W\d{4,}")
NOT_AN_IDENTIFIER = ("not an identifier (a DOI, openalex:W..., pmid:..., arxiv:..., a file's SHA-256, file:<sha256> "
                     "or run:...)")


def order(e: dict) -> tuple:
    """Events by time, then computer, then number: a fixed order on every computer."""
    computer, n = e["id"].rsplit(":", 1)
    return lit_store.moment(e["time"]), computer, int(n)


def computer_of(e: dict) -> str:
    return e["id"].rsplit(":", 1)[0]


def identifiers(fields: dict) -> list[str]:
    """A record's identifiers, as events and commands name them. A notice's only identifier is its own DOI: it joins
    only by that (lit_merge), and is found by it."""
    if fields.get("update_to"):
        return [f"doi:{norm_doi(fields['doi'])}"] if fields.get("doi") else []
    out = [f"doi:{norm_doi(d)}" for d in (fields.get("doi"), *(fields.get("version_dois") or [])) if d]
    if fields.get("openalex"):
        out.append(f"openalex:W{str(fields['openalex']).strip().lstrip('Ww')}")
    if fields.get("pmid"):
        out.append(f"pmid:{str(fields['pmid']).strip()}")
    if arxiv_key(fields.get("arxiv")):
        out.append(f"arxiv:{arxiv_key(fields['arxiv'])}")
    return list(dict.fromkeys(out))


def parse_identifier(text: str) -> str:
    """What a command was given, as the collection names it: an identifier (doi:, openalex:W, pmid:, arxiv:),
    `sha256:<hex>` for a file, or a key (`file:<hex>`, `run:...`). LitError for anything else."""
    raw = " ".join(str(text or "").split())
    low = raw.lower()
    if m := HEX_RE.fullmatch(raw):
        return f"sha256:{m.group(1).lower()}"
    if m := FILE_KEY_RE.fullmatch(raw):
        return f"file:{m.group(1).lower()}"
    if RUN_KEY_RE.fullmatch(raw):
        return raw
    if m := OPENALEX_RE.fullmatch(raw):
        return f"openalex:W{m.group(1)}"
    if m := PMID_RE.fullmatch(raw):
        return f"pmid:{m.group(1)}"
    if low.startswith("arxiv:") and arxiv_key(raw):
        return f"arxiv:{arxiv_key(raw)}"
    doi = norm_doi(raw)
    if (low.startswith(("doi:", "10.", "https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi.org/"))
            and re.fullmatch(r"10\.\d{4,9}/\S+", doi)):
        return f"doi:{doi}"
    raise LitError(f"{raw}: {NOT_AN_IDENTIFIER}")


class Here(NamedTuple):
    """What is here on this computer: the SHA-256s of whole files, and the (sha256, computer) of whole texts."""
    files: frozenset = frozenset()
    texts: frozenset = frozenset()


class Sighting(NamedTuple):
    """A run's paper: its project ({name, roots}), run folder, lit ID, the computer and time of its latest event, the
    key of the paper its first record is in (or its own run: key), and its latest decision event per stage."""
    project: dict
    run: str
    lit_id: str
    computer: str
    time: str
    paper: str
    states: dict

    @property
    def run_key(self) -> str:
        return f"run:{self.project['name']}/{self.run}/{self.lit_id}"


class Paper(NamedTuple):
    key: str
    identifiers: list
    records: list               # {"source", "source_id", "fields"}, sorted by (source, source_id)
    files: list                 # SHA-256s of the files that are this paper
    parts: list                 # SHA-256s of its parts and other versions
    sightings: list
    excluded: str | None


class Union:
    """Union-find over records, (source, source_id): lit_merge's notice rule (a notice joins only by its own DOI),
    and no union that would put the two identifiers of a `distinct` pair in one paper. A link forces a union."""

    def __init__(self, nodes, notice: dict, ids: dict, distinct: set):
        self.parent = {n: n for n in nodes}
        self.notice, self.ids, self.distinct = dict(notice), {n: set(ids[n]) for n in nodes}, distinct

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b, *, own=False, force=False) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if not force:
            if self.notice[ra] != self.notice[rb] and not own:
                return False
            if any((x in self.ids[ra] and y in self.ids[rb]) or (y in self.ids[ra] and x in self.ids[rb])
                   for x, y in map(tuple, self.distinct)):
                return False
        lo, hi = sorted((ra, rb))
        self.parent[hi] = lo
        self.notice[lo] = self.notice[lo] or self.notice.pop(hi)
        self.ids[lo] |= self.ids.pop(hi)
        return True


def group(records: dict[tuple, dict], links: list[tuple[str, str]], distinct: set,
          unite: list[tuple[str, ...]] = ()) -> dict[tuple, tuple]:
    """Each record -> its group's root. Unions in a fixed order: same_paper_keys's (by rule, then by sorted
    identifier), over the records sorted by (source, source_id); then the identifiers each `id` event names together
    (`unite`), sorted; then each link, sorted."""
    nodes = sorted(records)
    as_records = [{"id": f"R{n:05d}", "source": s, "source_id": sid, "fields": records[(s, sid)], "known": []}
                  for n, (s, sid) in enumerate(nodes, 1)]
    node_of = {r["id"]: (r["source"], r["source_id"]) for r in as_records}
    ids = {n: set(identifiers(records[n])) for n in nodes}
    u = Union(nodes, {n: bool(records[n].get("update_to")) for n in nodes}, ids, distinct)
    for _, members in lit_merge.same_paper_keys(as_records):
        (first, first_own), rest = members[0], members[1:]
        for other, own in rest:
            u.union(node_of[first], node_of[other], own=first_own and own)
    holder: dict[str, tuple] = {}
    for n in nodes:
        for i in sorted(ids[n]):
            holder.setdefault(i, n)
    for names in sorted(unite):
        held = sorted({holder[i] for i in names if i in holder})
        for other in held[1:]:
            u.union(held[0], other)
    for a, b in sorted(links):
        if a in holder and b in holder:
            u.union(holder[a], holder[b], force=True)
    return {n: u.find(n) for n in nodes}


def key_of(recs: list[dict], files: list[str], runs: list[str], extra: list[str] = ()) -> str:
    """A paper's key (§2.3), from its records (and the identifiers `id` events add), else its files, else its
    sightings."""
    own = sorted(norm_doi(r["fields"]["doi"]) for r in recs if r["fields"].get("doi") and not lit_merge.preprint(r))
    if own:
        return f"doi:{own[0]}"
    every = sorted({i for r in recs for i in identifiers(r["fields"])} | set(extra))
    for tag in TAGS:
        found = [i for i in every if i.startswith(tag)]
        if found:
            return found[0]
    return f"file:{min(files)}" if files else f"run:{min(runs)}"


def _project_key(project: dict) -> tuple:
    return project["name"], tuple(sorted(project.get("roots") or []))


def project_groups(projects) -> dict[tuple, tuple]:
    """Each project (name, sorted roots) -> its group's smallest member, the groups joined by same_project: so a
    repository whose roots grew is still one project. A pure function of the set of projects."""
    keys = sorted({_project_key(p) for p in projects})
    parent = {k: k for k in keys}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = sorted((find(a), find(b)))
        parent[rb] = ra

    by_name: dict[str, list] = defaultdict(list)
    for k in keys:
        by_name[k[0]].append(k)
    for same in by_name.values():
        bare = [k for k in same if not k[1]]                 # projects with no root commit join only each other
        holder: dict[str, tuple] = {}
        for k in bare[1:]:
            union(bare[0], k)
        for k in same:
            for root in k[1]:
                if root in holder:
                    union(holder[root], k)
                holder.setdefault(root, k)
    return {k: find(k) for k in keys}


class FileView(NamedTuple):
    """A file as the view has it: its sources (`file` events' `from`, those of projects that went out left out), whether
    any `file` event ever written for it is from a kit project's notes/lit/sources/ (its project in or out now: lit
    0.7.3), its live settlements (`id` and `part` events), its state, who settled
    it (the strongest live one's), its owner and the computers whose claims count, why it is excluded, the text event
    read here, whether it is whole here, and the key of its paper."""
    sha: str
    ext: str
    bytes: int | None
    pages: int | None
    sources: list
    sources_dir: bool
    settled: list
    state: str
    by: str
    owner: str
    claimed_by: list
    excluded: str | None
    text: dict | None
    here: bool
    key: str
    broken: str | None = None           # in a loop of versions, or its version link cut: on the list only (§3.6)


def same_project(a: dict, b: dict) -> bool:
    """Two projects as events name them are one project when their names are equal and either their root commits
    share one, or neither has a root commit (review fix S12; after the re-check, a folder outside git and a repository
    of the same name are two projects, so neither undoes the other's `project-out`)."""
    ra, rb = set(a.get("roots") or []), set(b.get("roots") or [])
    return a.get("name") == b.get("name") and (bool(ra & rb) if ra and rb else not ra and not rb)


def matches(out: dict, project: dict) -> bool:
    """Whether a `project-out` naming `out` hides `project`: by root commits when both have them (a clone under
    another folder name too), by name when either has none (review fix S1)."""
    ra, rb = set(out.get("roots") or []), set(project.get("roots") or [])
    return bool(ra & rb) if ra and rb else out.get("name") == project.get("name")


def hiding(marks: list[dict], project: dict) -> list[dict]:
    """The `project-out` events that hide a project, among all `project-out` and `project-in` events by time: each one
    that matches it (matches()) and that no later `project-in` of the same project as the `project-out`'s
    (same_project) undoes."""
    return [e for n, e in enumerate(marks) if e["kind"] == "project-out" and matches(e["project"], project) and not any(
        later["kind"] == "project-in" and same_project(later["project"], e["project"]) for later in marks[n + 1:])]


class View:
    """The events as papers, files and sightings. `here` says which files and texts are whole on this computer."""

    def __init__(self, events, here: Here = Here()):
        self.here = here
        self.events = sorted(events, key=order)
        self._by_id = {e["id"]: e for e in self.events}
        self._kinds: dict[str, list[dict]] = defaultdict(list)
        for e in self.events:
            self._kinds[e["kind"]].append(e)
        self._texts_of: dict[str, list[dict]] = defaultdict(list)      # by file, once per view (review fix S5)
        for e in self._kinds["text"]:
            self._texts_of[e["sha256"]].append(e)
        self._claims_of: dict[str, list[dict]] = defaultdict(list)
        for e in self._kinds["claim"]:
            for sha in dict.fromkeys(e.get("sha256s") or []):
                self._claims_of[sha].append(e)
        self._project_events = self._kinds["project-out"] + self._kinds["project-in"]
        self._project_events.sort(key=order)
        self._hiding: dict[tuple, list] = {}
        self._pgroup = project_groups([e["project"] for e in self._kinds["paper"] + self._kinds["decision"]])
        self._excl = self._latest_exclusions()
        self._settle()
        self._gather_sources()
        self._gather_sightings()
        self._gather_records()
        self._group()
        self._build_papers()
        self._exclude()

    # -- projects that went out ------------------------------------------------------------------------------------
    def hidden_by(self, project: dict) -> list[dict]:
        """The `project-out` events that hide a project (hiding)."""
        key = _project_key(project)
        if key not in self._hiding:
            self._hiding[key] = hiding(self._project_events, project)
        return self._hiding[key]

    def hidden(self, project: dict) -> bool:
        """Whether a project is out: a `project-out` hides it (hidden_by)."""
        return bool(self.hidden_by(project))

    def last_marked(self, project: dict) -> dict | None:
        """The latest `project-out` or `project-in` event of this same project (same_project); None when none."""
        return next((e for e in reversed(self._project_events) if same_project(e["project"], project)), None)

    def projects(self) -> dict[str, str]:
        """Each name a project event names -> "out" when the latest event of a project of that name is a
        `project-out`, else "in" (for status)."""
        states: dict[str, set] = defaultdict(set)
        for e in self._project_events:
            last = self.last_marked(e["project"])
            states[e["project"]["name"]].add(last["kind"])
        return {name: "out" if "project-out" in kinds else "in" for name, kinds in sorted(states.items())}

    def hidden_by_others(self) -> dict[str, list[str]]:
        """Each project the events name that a `project-out` of another project hides (one that matched only by a
        shared root commit) -> the names of those projects (for status)."""
        named = [e["project"] for e in self._kinds["paper"] + self._kinds["decision"]] + [
            e["from"]["project"] for e in self._kinds["file"] if isinstance((e.get("from") or {}).get("project"), dict)]
        out: dict[str, set] = defaultdict(set)
        for key, project in sorted({_project_key(p): p for p in named}.items()):
            for e in self.hidden_by(project):
                if not same_project(e["project"], project):
                    out[project["name"]].add(e["project"]["name"])
        return {name: sorted(by) for name, by in sorted(out.items())}

    # -- settlements -----------------------------------------------------------------------------------------------
    def _settle(self) -> None:
        """Each file's live `id` and `part` events. One that names another in `replaces` replaces it, unless the named
        one is a user's and the naming one isn't: then the user's holds, and the other is overruled. A
        `not-this-paper` withdraws the events it names."""
        each: dict[str, list[dict]] = defaultdict(list)
        for e in self.events:
            if e["kind"] in ("id", "part"):
                each[e["sha256"]].append(e)
        withdrawn = {i for e in self._kinds["not-this-paper"] for i in e.get("withdraws") or []}
        refused = self._refusals = self._refused()
        self._settled = {sha: settle(settlements, withdrawn, refused.get(sha, set()))
                         for sha, settlements in each.items()}

    def _refused(self) -> dict[str, set]:
        """Each file -> the identifiers of the papers a person said it is not (a `not-this-paper`'s run paper, its
        `paper` event's records, followed into the paper that absorbed it). A non-user settlement that names one of
        them is dropped, whenever it was written (after the re-check: an identify running beside a `confirm no`)."""
        runs: dict[str, list[dict]] = defaultdict(list)
        for e in self._kinds["paper"]:
            runs[e["run"]].append(e)
        out: dict[str, set] = defaultdict(set)
        for e in self._kinds["not-this-paper"]:
            where = e.get("from")
            if not isinstance(where, dict) or not isinstance(where.get("project"), dict):
                continue
            mine = [p for p in runs.get(where.get("run"), []) if same_project(p["project"], where["project"])]
            w = where.get("lit_id")
            paper = next((p for p in mine if w in (p.get("absorbed") or []) and p["lit_id"] != w), None) or \
                next((p for p in mine if p["lit_id"] == w), None)
            for r in (paper or {}).get("records") or []:
                out[e["sha256"]] |= set(identifiers(r.get("fields") or {}))
        return out

    # -- sources ---------------------------------------------------------------------------------------------------
    def _gather_sources(self) -> None:
        """Files and their sources; a file whose every source is of a project that went out is hidden."""
        self._file_events: dict[str, list[dict]] = defaultdict(list)
        for e in self._kinds["file"]:
            self._file_events[e["sha256"]].append(e)
        self._sources: dict[str, list[dict]] = {}
        for sha in self._file_events:
            shown = []
            for e in self.file_events(sha):
                where = e.get("from") or {}
                out = isinstance(where.get("project"), dict) and self.hidden(where["project"])
                if where not in shown and not out:
                    shown.append(where)
            if shown:
                self._sources[sha] = shown

    # -- sightings -------------------------------------------------------------------------------------------------
    def _pkey(self, project: dict) -> tuple:
        """A project as sightings are kept: its group's (name, roots) (project_groups)."""
        return self._pgroup[_project_key(project)]

    def _gather_sightings(self) -> None:
        latest: dict[tuple, dict] = {}
        for e in self._kinds["paper"]:
            if not self.hidden(e["project"]):
                latest[(*self._pkey(e["project"]), e["run"], e["lit_id"])] = e
        self._absorbers = absorbers = defaultdict(set)              # (project, run, lit ID) -> who absorbed it
        for (name, roots, run, w), e in latest.items():
            for gone in e.get("absorbed") or []:
                if gone != w:
                    absorbers[(name, roots, run, gone)].add(w)
        self._live = {k: e for k, e in latest.items() if not absorbers.get(k)}
        self._states: dict[tuple, dict] = defaultdict(dict)
        for e in self._kinds["decision"]:
            self._states[(*self._pkey(e["project"]), e["run"], e["lit_id"])][e["stage"]] = e

    # -- records ---------------------------------------------------------------------------------------------------
    def _live_ids(self) -> list[dict]:
        """The live `id` events of files that aren't hidden, that name a paper."""
        return [e for sha in sorted(self._sources) for e in self._settled.get(sha, [])
                if e["kind"] == "id" and e.get("paper", True)]

    def _gather_records(self) -> None:
        carriers = {e["id"] for e in self._live.values()} | {e["id"] for e in self._live_ids()}
        self.records: dict[tuple, dict] = {}
        for e in self.events:
            if e["id"] not in carriers:
                continue
            for r in ([e.get("record")] if e["kind"] == "id" else e.get("records") or []):
                node = _node(r)
                if node:
                    merged = self.records.setdefault(node, {})
                    merged.update({k: v for k, v in (r.get("fields") or {}).items() if v not in (None, "", [], {})})

    # -- groups ----------------------------------------------------------------------------------------------------
    def _pairs(self) -> tuple[list, set]:
        """The user's links and distinct pairs: the later event of a pair holds."""
        said: dict[frozenset, str] = {}
        for e in self.events:
            if e["kind"] in ("link", "distinct") and e["a"] != e["b"]:
                said[frozenset((e["a"], e["b"]))] = e["kind"]
        links = sorted(tuple(sorted(p)) for p, k in said.items() if k == "link")
        return links, {p for p, k in said.items() if k == "distinct"}

    def _named(self, e: dict) -> list[str]:
        """What an `id` event names: its identifiers and its record's."""
        node = _node(e.get("record"))
        return sorted(set(e.get("identifiers") or []) | set(identifiers(self.records[node]) if node else []))

    def _group(self) -> None:
        links, distinct = self._pairs()
        self._distinct = sorted(tuple(sorted(pair)) for pair in distinct)
        unite = [tuple(self._named(e)) for e in self._live_ids()]
        self.root = group(self.records, links, distinct, [u for u in unite if len(u) > 1])
        self._holder: dict[str, tuple] = {}
        for node in sorted(self.root):
            for i in identifiers(self.records[node]):
                self._holder.setdefault(i, self.root[node])

    def _root_of(self, e: dict):
        """The group an `id` event puts its file in: its record's, else the one holding an identifier it names; else
        the event itself (a file of its own, with those identifiers)."""
        node = _node(e.get("record"))
        if node in self.root:
            return self.root[node]
        held = sorted({self._holder[i] for i in e.get("identifiers") or [] if i in self._holder})
        return held[0] if held else ("event", e["id"])

    # -- files -----------------------------------------------------------------------------------------------------
    def _state(self, sha: str) -> tuple[str, object]:
        """A file's state, and where it goes: a group's root (identified), a part's target, or None (its own)."""
        settled = self._settled.get(sha, [])
        if not settled:
            return "unidentified", None
        settled = [e for e in settled if e.get("by") == "user"] or settled     # the user's word alone, when given
        if all(e["kind"] == "id" and e.get("paper") is False for e in settled):
            return "not a paper", None
        if all(e["kind"] == "part" for e in settled):
            targets = {json.dumps(e["of"], sort_keys=True) for e in settled}
            return ("part", settled[0]["of"]) if len(targets) == 1 else ("conflict", None)
        if all(e["kind"] == "id" and e.get("paper", True) for e in settled):
            roots = {self._root_of(e) for e in settled}
            return ("identified", roots.pop()) if len(roots) == 1 else ("conflict", None)
        return "conflict", None

    def _file_members(self) -> tuple[dict, dict]:
        grouped: dict[tuple, list] = defaultdict(list)
        own: dict[str, list] = {}
        self._extra: dict[str, list] = {}
        self._parts: dict[str, dict] = {}
        self._file_state: dict[str, str] = {}
        self._broken: dict[str, str] = {}
        self._crossed: set = set()
        self._aside: dict[str, list[str]] = defaultdict(list)
        states = self._set_aside({sha: self._state(sha) for sha in sorted(self._sources)})
        self._targets = {sha: str(where["sha256"]) for sha, (state, where) in states.items()
                         if state == "part" and where.get("sha256")}
        for sha in sorted(self._sources):
            state, where = states[sha]
            self._file_state[sha] = state
            if state == "identified":
                names = sorted({i for e in self._settled[sha] for i in self._named(e)})
                self._extra[sha] = [i for i in names if i not in self._holder]
                if isinstance(where, tuple) and where[:1] == ("event",):
                    own[sha] = self._extra[sha]
                else:
                    grouped[where].append(sha)
            elif state == "part":
                self._parts[sha] = where
            else:
                own[sha] = []
        return grouped, own

    def _by_user(self, sha: str) -> bool:
        """Whether a file's state rests on the user's word (_state takes the user's settlements alone when given)."""
        return any(e.get("by") == "user" for e in self._settled.get(sha, []))

    def _set_aside(self, states: dict) -> dict:
        """§3.6: in a loop of parts that holds a user's part, the non-user parts are set aside (dropped from their
        files' live settlements, and kept in `_aside` for the writers to replace: aside()) and the user's part stands;
        their files' states are worked out again."""
        while True:
            edges = {sha: str(w["sha256"]) for sha, (state, w) in states.items() if state == "part" and w.get("sha256")}
            changed = False
            for loop in cycles(edges):
                users = [m for m in loop if self._by_user(m)]
                if not users or len(users) == len(loop):
                    continue
                for m in loop:
                    if not self._by_user(m):
                        self._aside[m] += [e["id"] for e in self._settled[m] if e["kind"] == "part"]
                        self._settled[m] = [e for e in self._settled[m] if e["kind"] != "part"]
                        states[m] = self._state(m)
                        changed = True
            if not changed:
                return states

    def _place_parts(self, papers: dict) -> None:
        """Each part goes with the paper it names (a file's, or the one holding one of its identifiers, by a record or
        by an `id` that names it); a part naming identifiers no paper holds gives them, and the record its event
        carries, to its file's own paper, one paper for such parts that share an identifier (the code review, I1).
        First (§3.6): a loop of parts is one paper keyed by its smallest SHA-256, its members on the list only; a
        non-user part whose chain ends at a file that is excluded (itself, or its paper), not a paper or has no copy
        left in a project that is in, or in a paper that holds one of its file's refusals, is cut: its file is a paper
        of its own, on the list only."""
        file_key = {sha: k for k, p in papers.items() for sha in p["files"]}
        named_by: dict[str, str] = {}                   # an identifier an `id` names, beyond its records -> the paper
        for k in sorted(papers):
            for i in papers[k]["extra"]:
                named_by.setdefault(i, k)

        def paper_ids(key: str | None) -> set:
            p = papers.get(key) if key else None
            return set() if p is None else {i for r in p["records"] for i in identifiers(r["fields"])} | set(p["extra"])

        def held_by(of: dict) -> str | None:
            roots = sorted({self._holder[i] for i in of.get("identifiers") or [] if i in self._holder})
            key = next((self._key_of_root[r] for r in roots if r in self._key_of_root), None)
            return key or next((named_by[i] for i in sorted(of.get("identifiers") or []) if i in named_by), None)

        def excluded_paper(key: str | None) -> bool:
            if not key:
                return False
            files = (papers.get(key) or {}).get("files") or []
            return (key in self._excl or any(i in self._excl for i in paper_ids(key))
                    or any(f"file:{x}" in self._excl or f"sha256:{x}" in self._excl for x in files))

        loop_of: dict[str, str] = {}
        for loop in cycles({sha: str(of["sha256"]) for sha, of in self._parts.items() if of.get("sha256")}):
            key = f"file:{min(loop)}"
            papers[key] = {"records": [], "files": sorted(loop), "sightings": [], "extra": [], "parts": []}
            for m in loop:
                loop_of[m] = key
                self._broken[m] = "in a loop of versions with " + ", ".join(o[:12] for o in sorted(loop) if o != m)
                self._file_state[m] = "unidentified"
        for m in loop_of:
            del self._parts[m]
        own_of = self._unheld(papers, held_by)
        ends: dict[str, tuple] = {}

        def end(sha: str) -> tuple:
            """Where a part's chain ends: ("loop", key, sha), ("file", sha, sha) or ("paper", key or None, the file
            whose part names it); the last is the last file on the chain before its end."""
            path, out = [], None
            while out is None:
                if sha in ends:
                    out = ends[sha]
                    break
                path.append(sha)
                of = self._parts[sha]
                t = str(of["sha256"]) if of.get("sha256") else None
                if t is None:
                    out = ("paper", held_by(of) or own_of.get(sha), sha)
                elif t in loop_of:
                    out = ("loop", loop_of[t], sha)
                elif t in self._parts:
                    sha = t
                else:
                    out = ("file", t, sha)
            for x in path:
                ends[x] = out
            return out

        cut: dict[str, str] = {}
        for sha in sorted(self._parts):
            if self._by_user(sha):
                continue
            if not self._parts[sha].get("sha256"):
                if sha in self._crossed:
                    cut[sha] = "the record it names crosses two papers the user said are different"
                continue
            kind, at, last = end(sha)
            why = None
            if kind == "file":
                key = file_key.get(at)
                if f"sha256:{at}" in self._excl or excluded_paper(key):      # the file, or its paper (file:, an id)
                    why = f"the file it leads to ({at[:12]}) is excluded"
                elif at not in self._sources:
                    why = f"the file it leads to ({at[:12]}) has no copy left in a project that is in"
                elif self._file_state.get(at) == "not a paper":
                    why = f"the file it leads to ({at[:12]}) is not a paper"
            else:
                key = at
                if kind == "paper" and excluded_paper(key):
                    why = f"the file it leads to ({last[:12]}) is excluded"
            if why is None and paper_ids(key) & self._refusals.get(sha, set()):
                why = "it leads to a paper the user said this file isn't"
            if why:
                cut[sha] = why
        for sha, why in cut.items():
            del self._parts[sha]
            self._broken[sha] = f"its version link is cut: {why}"
            self._file_state[sha] = "unidentified"
            papers[f"file:{sha}"] = {"records": [], "files": [sha], "sightings": [], "extra": [], "parts": []}
            file_key[sha] = f"file:{sha}"
        placed: dict[str, str | None] = {}

        def target(sha: str) -> str | None:
            if sha in placed:
                return placed[sha]
            of = self._parts[sha]
            key = None
            if of.get("sha256"):
                t = str(of["sha256"])
                key = loop_of.get(t) or (target(t) if t in self._parts else file_key.get(t))
            else:
                key = held_by(of) or own_of.get(sha)
            placed[sha] = key
            return key

        for sha in sorted(self._parts):
            key = target(sha)
            if key is None:
                papers[f"file:{sha}"] = {"records": [], "files": [sha], "sightings": [], "extra": [], "parts": []}
            else:
                papers[key].setdefault("parts", []).append(sha)

    def _unheld(self, papers: dict, held_by) -> dict[str, str]:
        """The parts naming identifiers that no paper holds (the code review, I1): such parts that share an identifier
        are one paper, holding their identifiers and the records their events carry (which join the view's records,
        so the paper is found by them too), keyed as any paper is; a later record or `id` that holds one of those
        identifiers takes the parts with it. Each such part's file -> that paper's key."""
        crossing = set(self.crossing)

        def crosses(names) -> bool:
            return any(a in names and b in names for a, b in self._distinct)

        def record_node(sha: str, of: dict):
            e = next((e for e in self._settled.get(sha, []) if e["kind"] == "part" and e.get("of") == of), None)
            return _node((e or {}).get("record"))

        unheld = {sha: of for sha, of in sorted(self._parts.items())
                  if not of.get("sha256") and of.get("identifiers") and held_by(of) is None}
        self._crossed = {sha for sha, of in unheld.items()                # its record crosses a distinct pair
                         if record_node(sha, of) in crossing or crosses(set(of["identifiers"]))}
        free = {sha: of for sha, of in unheld.items() if sha not in self._crossed}
        parent = {sha: sha for sha in free}
        held = {sha: set(of["identifiers"]) for sha, of in free.items()}   # each group's identifiers, by its root

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        first: dict[str, str] = {}
        for sha, of in free.items():
            for i in sorted(of["identifiers"]):
                if i in first:
                    a, b = sorted((find(sha), find(first[i])))
                    if a != b and not crosses(held[a] | held[b]):     # never across a distinct pair (re-check)
                        parent[b] = a
                        held[a] |= held.pop(b)
                else:
                    first[i] = sha
        groups: dict[str, list] = defaultdict(list)
        for sha in free:
            groups[find(sha)].append(sha)
        out: dict[str, str] = {}
        for members in groups.values():
            recs: dict[tuple, dict] = {}
            for sha in members:
                e = next((e for e in self._settled.get(sha, []) if e["kind"] == "part" and e.get("of") == free[sha]),
                         None)
                node = _node((e or {}).get("record"))
                if node and node not in recs:
                    merged = self.records.setdefault(node, {})
                    merged.update({k: v for k, v in (e["record"].get("fields") or {}).items()
                                   if v not in (None, "", [], {})})
                    recs[node] = self._record(node)
            names = sorted({i for sha in members for i in free[sha]["identifiers"]})
            records = [recs[n] for n in sorted(recs)]
            key = key_of(records, [], [], names)
            p = papers.setdefault(key, {"records": [], "files": [], "sightings": [], "extra": [], "parts": []})
            p["records"] = p["records"] + [r for r in records if r not in p["records"]]
            p["extra"] = sorted(set(p["extra"]) | set(names))
            for sha in members:
                out[sha] = key
        return out

    def _owners(self, sha: str) -> tuple[str, list]:
        """The owner (§3.3): the lowest computer whose claim on the file counts, else the lowest that wrote a `file`
        event for it. A claim of a computer that another claim names in `from` doesn't count, unless the two name each
        other."""
        claims: dict[str, set] = defaultdict(set)
        for e in self._claims_of.get(sha, ()):
            claims[computer_of(e)].add(e.get("from"))
        left = sorted(c for c in claims
                      if not any(c in names and d not in claims[c] for d, names in claims.items() if d != c))
        if left:
            return left[0], left
        if claims:
            return min(claims), []
        return min(computer_of(e) for e in self._file_events[sha]), []

    def _text(self, sha: str) -> dict | None:
        latest: dict[str, dict] = {}
        for e in self._texts_of.get(sha, ()):
            latest[computer_of(e)] = e
        return next((latest[c] for c in sorted(latest)
                     if (sha, c) in self.here.texts and not latest[c].get("unreadable")), None)

    # -- papers ----------------------------------------------------------------------------------------------------
    def _record(self, node: tuple) -> dict:
        return {"source": node[0], "source_id": node[1], "fields": self.records[node]}

    def _sighting_roots(self, e: dict) -> list[tuple]:
        """The groups a run's paper is in, its first record's first."""
        nodes = [n for n in map(_node, e.get("records") or []) if n]
        return list(dict.fromkeys(self.root[n] for n in nodes if n in self.root))

    def _build_papers(self) -> None:
        members: dict[tuple, list] = defaultdict(list)
        for node, root in self.root.items():
            members[root].append(node)
        on: dict[tuple, list] = defaultdict(list)                   # root -> the sightings it holds
        first: dict[tuple, tuple | None] = {}
        for k, e in self._live.items():
            roots = self._sighting_roots(e)
            first[k] = roots[0] if roots else None
            for root in roots:
                on[root].append(k)
        grouped, own = self._file_members()
        papers: dict[str, dict] = {}
        named: dict[str, set] = {}                  # a paper's key -> its identifiers so far
        apart: set = set()
        self._key_of_root: dict[tuple, str] = {}

        def crosses(ids: set) -> bool:
            return any(a in ids and b in ids for a, b in self._distinct)

        for root in sorted(members):
            files = sorted(grouped.get(root, ()))
            if not on[root] and not files:
                continue                    # records no run and no file holds (a conflict's): no paper
            recs = [self._record(n) for n in sorted(members[root])]
            extra = sorted({i for sha in files for i in self._extra.get(sha, ())})
            ids = {i for r in recs for i in identifiers(r["fields"])} | set(extra)
            key = key_of(recs, files, [_run_key(k).removeprefix("run:") for k in on[root]], extra)
            if crosses(ids) or (key in papers and crosses(named[key] | ids)):
                apart.add(root)             # never merged into a paper across a `distinct` pair (review fix S11)
                for sha in files:
                    own[sha] = []
                continue
            self._key_of_root[root] = key
            if key in papers:               # two groups that share their key, no `distinct` pair between: one paper
                for name, more in (("records", recs), ("files", files), ("sightings", on[root]), ("extra", extra)):
                    papers[key][name] = papers[key][name] + list(more)
                named[key] |= ids
                continue
            papers[key] = {"records": recs, "files": files, "sightings": list(on[root]), "extra": extra}
            named[key] = ids
        self.crossing = sorted(node for root in apart for node in members[root])
        if apart:
            self._holder = {i: r for i, r in self._holder.items() if r not in apart}
            for node in sorted(self.root):
                if self.root[node] not in apart:
                    for i in identifiers(self.records[node]):
                        self._holder.setdefault(i, self.root[node])
        for k, e in self._live.items():
            first[k] = next((r for r in self._sighting_roots(e) if r in self._key_of_root), None)
        for k, root in first.items():
            if root is None:
                papers[_run_key(k)] = {"records": [], "files": [], "sightings": [k], "extra": []}
        for sha, extra in sorted(own.items()):
            papers[key_of([], [sha], [], extra)] = {"records": [], "files": [sha], "sightings": [],
                                                    "extra": sorted(extra)}
        self._place_parts(papers)
        self.sightings: list[Sighting] = []
        sighting_of: dict[tuple, Sighting] = {}
        for k, e in sorted(self._live.items(), key=lambda kv: order(kv[1])):
            paper = self._key_of_root[first[k]] if first[k] is not None else _run_key(k)
            sighting_of[k] = Sighting(e["project"], e["run"], e["lit_id"], computer_of(e), e["time"], paper,
                                      dict(self._states.get(k, {})))
            self.sightings.append(sighting_of[k])
        self.papers: dict[str, Paper] = {}
        for key in sorted(papers):
            p = papers[key]
            ids = sorted({i for r in p["records"] for i in identifiers(r["fields"])} | set(p["extra"]))
            sightings = sorted((sighting_of[k] for k in p["sightings"]),
                               key=lambda s: (lit_store.moment(s.time), s.computer))
            self.papers[key] = Paper(key, ids, p["records"], sorted(p["files"]), sorted(p.get("parts", [])), sightings,
                                     None)
        self._index()
        self.files: dict[str, FileView] = {}
        for sha in sorted(self._sources):
            files = self._file_events[sha]
            pages = next((e["pages"] for e in reversed(files) if e.get("pages") is not None), None)
            settled = self._settled.get(sha, [])
            owner, claimed = self._owners(sha)
            self.files[sha] = FileView(
                sha, files[-1].get("ext", ""), files[-1].get("bytes"), pages, self._sources[sha],
                any((e.get("from") or {}).get("sources") is True for e in files), settled, self._file_state[sha],
                max((e.get("by", "") for e in settled), key=lambda b: BY_RANK.get(b, 0), default=""), owner, claimed,
                None, self._text(sha), sha in self.here.files, self._by_file[sha], self._broken.get(sha))

    def _index(self) -> None:
        self._by_identifier: dict[str, str] = {}
        for key in sorted(self.papers, reverse=True):               # the smallest key wins a shared identifier
            for i in self.papers[key].identifiers:
                self._by_identifier[i] = key
        self._by_run = {s.run_key: s.paper for s in self.sightings}
        self._by_file = {sha: key for key, p in self.papers.items() for sha in (*p.files, *p.parts)}
        self._by_record = {(r["source"], r["source_id"]): key for key, p in self.papers.items() for r in p.records}

    # -- exclusions ------------------------------------------------------------------------------------------------
    def _latest_exclusions(self) -> dict[str, str]:
        """The latest `excluded` per what it names, as parse_identifier names it -> why."""
        latest: dict[str, str] = {}
        for e in self._kinds["excluded"]:
            try:
                latest[parse_identifier(e["what"])] = e.get("why") or ""
            except LitError:
                continue
        return latest

    def _exclude(self) -> None:
        """The latest `excluded` per what it names: a file (sha256:), or the paper holding an identifier."""
        for name, why in self._excl.items():
            if name.startswith("sha256:") and name[7:] in self.files:
                self.files[name[7:]] = self.files[name[7:]]._replace(excluded=why)
            elif not name.startswith("sha256:") and (p := self.paper_of(name)):
                self.papers[p.key] = p._replace(excluded=why)

    # -- counts ----------------------------------------------------------------------------------------------------
    def not_counted(self, sha: str) -> str | None:
        """Why a file holds no paper of its own for the counts (review fix I-M5): "not a paper" (the user said so), or
        "excluded" (excluded before it was identified); None when it counts."""
        f = self.files[sha]
        if f.state == "not a paper":
            return "not a paper"
        if f.excluded is not None and f.state in ("unidentified", "conflict"):
            return "excluded"
        return None

    def counted(self) -> list[Paper]:
        """The papers status counts: all but a paper that only files not counted hold (not_counted: a file the user
        said is not a paper, or one excluded before it was identified), with no record and no run's sighting (review
        fix I-M5)."""
        return [p for p in self.papers.values() if p.records or p.sightings or any(
            sha in self.files and self.not_counted(sha) is None for sha in (*p.files, *p.parts))]

    def held(self) -> list[Paper]:
        """The papers the collection holds, as a collection strand counts them for PRISMA's methods: the counted ones,
        excluded papers aside."""
        return [p for p in self.counted() if p.excluded is None]

    # -- lookups ---------------------------------------------------------------------------------------------------
    def paper_of(self, text: str) -> Paper | None:
        """The paper that holds an identifier, a file (sha256: or file:) or a key; None when none does."""
        name = parse_identifier(text)
        if name in self.papers:
            return self.papers[name]
        if name.startswith(("sha256:", "file:")):
            key = self._by_file.get(name.split(":", 1)[1])
        elif name.startswith("run:"):
            key = self._by_run.get(name)
        else:
            key = self._by_identifier.get(name)
        return self.papers.get(key) if key else None

    def paper_of_record(self, node: tuple) -> Paper | None:
        """The paper an index record (source, source_id) is in; None for a record no paper holds (a conflict's)."""
        key = self._by_record.get(tuple(node))
        return self.papers.get(key) if key else None

    def holding(self, names: list[str]) -> list[Paper]:
        """The papers that have one of these identifiers, each once, in the order of the identifiers. A record's
        identifiers (identifiers()) are taken as they are: one that is no identifier finds no paper."""
        keys = dict.fromkeys(self._by_identifier[i] for i in names if i in self._by_identifier)
        return [self.papers[k] for k in keys]

    def refused(self, sha: str) -> set[str]:
        """The identifiers of the papers that a person said this file is not, in any run (_refused)."""
        return set(self._refusals.get(sha, ()))

    def file_events(self, sha: str) -> list[dict]:
        """A file's `file` events by time, then ID, those of projects that went out too. FileView.sources has the places
        of the other projects only."""
        return self._file_events.get(sha, [])

    def merged(self, where: dict) -> tuple[tuple, set]:
        """(the paper of a run that an event's `from` names, as (project, run, lit ID); the lit IDs of the run's papers
        that it merged into and that didn't merge themselves)."""
        project = _project_key(where["project"])
        of_run = (*self._pgroup.get(project, project), where["run"])
        into = {w for w in self._absorbers.get((*of_run, where["lit_id"]), ()) if (*of_run, w) not in self._absorbers}
        return (*of_run, where["lit_id"]), into

    def text_events(self, sha: str) -> list[dict]:
        """A file's text events, from every computer, by time, then ID."""
        return list(self._texts_of.get(sha, ()))

    def text_event(self, sha: str) -> dict | None:
        """The latest text event of a file, from any computer (by time, then ID)."""
        texts = self._texts_of.get(sha)
        return texts[-1] if texts else None

    def has_text(self, sha: str) -> bool:
        """Whether a computer has read a file's text (§2.4: then no other reads it): a text event that isn't a
        timeout. A file whose only text events are timeouts is read again (review fix S14)."""
        return any(not e.get("timeout") for e in self._texts_of.get(sha, ()))

    def timed_out(self, sha: str) -> bool:
        """Whether a file has text events and every one is a timeout (for status)."""
        texts = self._texts_of.get(sha, ())
        return bool(texts) and all(e.get("timeout") for e in texts)

    def owner(self, sha: str) -> str | None:
        """The computer that identifies a file; None for a file the view doesn't have."""
        return self.files[sha].owner if sha in self.files else None

    def aside(self, sha: str) -> list[str]:
        """The IDs of a file's non-user parts set aside in a loop with a user's part (§3.6): a writer that settles the
        file replaces them too, or they would come back as a conflict once the loop is gone (the code review, M1)."""
        return list(self._aside.get(sha, ()))

    def part_target(self, sha: str) -> str | None:
        """The file a file's live part names (§3.6), a loop member's and a cut part's too; None when it names none."""
        return self._targets.get(sha)

    def followers(self, sha: str) -> list[str]:
        """The files whose live part names this file directly, by SHA-256."""
        if not hasattr(self, "_followers"):
            self._followers: dict[str, list[str]] = defaultdict(list)
            for x, t in sorted(self._targets.items()):
                self._followers[t].append(x)
        return list(self._followers.get(sha, ()))

    def chain_reaches(self, start: str, sha: str, written: dict | None = None) -> bool:
        """Whether the chain of parts from `start` (start itself included) reaches `sha` (§3.6), through the view's
        parts and those a command has written (`written`: file -> the file its part names)."""
        written = written or {}
        seen: set = set()
        at: str | None = start
        while at is not None and at not in seen:
            if at == sha:
                return True
            seen.add(at)
            at = written.get(at) or self._targets.get(at)
        return False


def cycles(edges: dict[str, str]) -> list[list[str]]:
    """The loops of a graph in which each node names at most one other (a file's part): each as its members, sorted;
    in a fixed order."""
    state: dict[str, int] = {}
    out = []
    for start in sorted(edges):
        path, at = [], start
        while at in edges and at not in state:
            state[at] = 1
            path.append(at)
            at = edges[at]
        if at in state and state[at] == 1 and at in path:
            out.append(sorted(path[path.index(at):]))
        for x in path:
            state[x] = 2
    return sorted(out)


def settle(settlements: list[dict], withdrawn: set, refused: set = frozenset()) -> list[dict]:
    """One file's live `id` and `part` events, from all of them: one that names another in `replaces` replaces it,
    unless the named one is a user's and the naming one isn't (then the user's holds, and the other is overruled);
    those a `not-this-paper` withdraws (`withdrawn`, event IDs) are gone. A live user settlement overrules every
    non-user one that disagrees with it (agrees()), whatever that one names (review fix S7). A non-user settlement
    that names a paper a person refused for this file (`refused`, identifiers) is gone too, whenever it was written."""
    mine = {e["id"]: e for e in settlements}
    gone = set(withdrawn)
    for e in settlements:
        for old in e.get("replaces") or []:
            if old not in mine:
                continue
            if e.get("by") == "user" or mine[old].get("by") != "user":
                gone.add(old)
            else:
                gone.add(e["id"])
    live = [e for e in settlements if e["id"] not in gone
            and not (e.get("by") != "user" and refused and settled_identifiers(e) & refused)]
    users = [e for e in live if e.get("by") == "user"]
    return [e for e in live if not users or e.get("by") == "user" or any(agrees(e, u) for u in users)]


def agrees(e: dict, u: dict) -> bool:
    """Whether two settlements of a file say the same: both "not a paper"; two ids that name an identifier in common;
    two parts of one target, or of targets that name an identifier in common."""
    if e["kind"] != u["kind"]:
        return False
    if e["kind"] == "id":
        if (e.get("paper") is False) != (u.get("paper") is False):
            return False
        return e.get("paper") is False or bool(settled_identifiers(e) & settled_identifiers(u))
    return e.get("of") == u.get("of") or bool(settled_identifiers(e) & settled_identifiers(u))


def settled_identifiers(e: dict) -> set:
    """What a settlement names: an `id` event's identifiers and its record's; a `part` event's paper's identifiers."""
    record = e.get("record")
    if e["kind"] == "part":
        return set((e.get("of") or {}).get("identifiers") or []) | (set(identifiers(record.get("fields") or {}))
                                                                   if isinstance(record, dict) else set())
    return set(e.get("identifiers") or []) | (set(identifiers(record.get("fields") or {}))
                                             if isinstance(record, dict) else set())


def _node(r) -> tuple | None:
    """A record's (source, source_id); None for anything else."""
    if isinstance(r, dict) and r.get("source") and r.get("source_id"):
        return r["source"], str(r["source_id"])
    return None


def _run_key(k: tuple) -> str:
    return f"run:{k[0]}/{k[2]}/{k[3]}"
