"""Papers from records (lit spec §5.4): `lit merge`, also run at the end of search, ingest, verify and abstracts.

Same paper, in this order: the same DOI (a version's DOI too), OpenAlex id, PMID, arXiv id, known.csv key, then the
same normalized title (longer than 25 characters), when its first author's surname agrees with every one in the
paper it would join (where both name one) and its year fits: a published record's within one of every published
record there (of the preprints, when there are only those), a preprint's within one of every record there. A wrong
merge can't be undone and a missed one can be joined with `lit link`, so the title rule doesn't chain. Papers only merge, never
split: a record stays with its paper, and when a record joins two papers they merge, keeping the lower ID (the other
is retired). A pair marked with `lit link --distinct` (through retired IDs) is never merged; the record that would
link it is listed in status.md. A record carrying update-to (a retraction or correction notice) joins only records
with its own DOI. Records of source known or web join only through a known key."""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_match import _venue_key, arxiv_key, norm_title, surname, title_words  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import FIELD_NAMES, WORK_COLUMNS, carried, num  # noqa: E402

NOT_INDEXED = ("known", "web")
TITLE_MIN = 25
RULES = {"doi": (0, "same DOI"), "openalex": (1, "same OpenAlex id"), "pmid": (2, "same PMID"),
         "arxiv": (3, "same arXiv id"), "known": (4, "same known paper")}


def is_notice(r: dict) -> bool:
    return bool(r["fields"].get("update_to"))


def rid_num(rid: str) -> int:
    return int(rid[1:])


def title_mark(r: dict) -> tuple | None:
    """What the title rule compares across a paper's records: (year, first-author surname spellings, preprint), for
    an index record that isn't a notice; None for others."""
    if r["source"] in NOT_INDEXED or is_notice(r):
        return None
    f = r["fields"]
    authors = f.get("authors") if isinstance(f.get("authors"), list) else []
    first = str(authors[0]) if authors else ""
    year = f.get("year") if isinstance(f.get("year"), int) and not isinstance(f.get("year"), bool) else None
    return year, frozenset(s for s in (surname(first), surname(first, umlauts=True)) if s), preprint(r)


def surnames_agree(xs: list, ys: list) -> bool:
    return all(not sa or not sb or bool(sa & sb) for _, sa, _ in xs for _, sb, _ in ys)


def years_fit(joining: list, paper: list) -> bool:
    """Whether records may join a paper by title, by year: a published record within one year of every published
    record in the paper (of its preprints, when it has only those); a preprint within one of every record in it.
    A preprint's year differs from its published version's by nature, so it doesn't hold published records apart.
    Records without a year are skipped."""
    years = [y for y, _, _ in paper if y is not None]
    published = [y for y, _, pre in paper if y is not None and not pre]
    return all(abs(y - other) <= 1 for y, _, pre in joining if y is not None
               for other in (years if pre or not published else published))


class Groups:
    """Union-find over record ids, keeping each group's papers (W ids) and whether it holds a notice."""

    def __init__(self, records: list[dict], owner: dict[str, str], distinct: set):
        self.parent = {r["id"]: r["id"] for r in records}
        self.works = {r["id"]: ({owner[r["id"]]} if r["id"] in owner else set()) for r in records}
        self.notice = {r["id"]: is_notice(r) for r in records}
        self.marks = {r["id"]: [m for m in (title_mark(r),) if m] for r in records}   # each group's title marks
        self.distinct = distinct
        self.joins: list[tuple[set, str]] = []       # (the papers a union merged, why)
        self.blocked: list[dict] = []

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str, why: str, *, same_doi: bool = False, force: bool = False) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        if not force:
            if self.notice[ra] != self.notice[rb] and not same_doi:
                return False
            clash = next((sorted((x, y), key=num) for x in self.works[ra] for y in self.works[rb]
                          if frozenset((x, y)) in self.distinct), None)
            if clash:
                entry = {"record": b, "papers": clash, "why": why}
                if entry not in self.blocked:
                    self.blocked.append(entry)
                return False
        lo, hi = sorted((ra, rb), key=rid_num)
        if not force and self.works[ra] and self.works[rb]:          # two papers merge: why, for retired.csv
            self.joins.append((self.works[ra] | self.works[rb], why))
        self.parent[hi] = lo
        self.works[lo] = self.works[lo] | self.works.pop(hi)
        self.notice[lo] = self.notice[lo] or self.notice.pop(hi)
        self.marks[lo] = self.marks[lo] + self.marks.pop(hi)
        return True

    def title_fits(self, a: str, b: str) -> bool:
        """Whether the groups of records a and b may join by title: the first-author surnames agree wherever both
        records name one, and one group's records fit the other's years (years_fit; no chaining)."""
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return True
        x, y = self.marks[ra], self.marks[rb]
        return surnames_agree(x, y) and (years_fit(x, y) or years_fit(y, x))


def same_paper_keys(records: list[dict]) -> list[tuple[str, list[tuple[str, bool]]]]:
    """(why, [(record id, by its own DOI)]) for each shared key, in the rules' order."""
    keys: dict[tuple[str, str], list[tuple[str, bool]]] = defaultdict(list)
    for r in records:
        f, rid = r["fields"], r["id"]
        for k in r.get("known", []):
            keys[("known", k)].append((rid, False))
        if r["source"] in NOT_INDEXED:
            continue
        if f.get("doi"):
            keys[("doi", str(f["doi"]).lower())].append((rid, True))
        if is_notice(r):
            continue
        if f.get("openalex"):
            keys[("openalex", str(f["openalex"]))].append((rid, False))
        if f.get("pmid"):
            keys[("pmid", str(f["pmid"]))].append((rid, False))
        if arxiv_key(f.get("arxiv")):
            keys[("arxiv", arxiv_key(f["arxiv"]))].append((rid, False))
        for d in f.get("version_dois") or []:
            keys[("doi", str(d).lower())].append((rid, False))
    ordered = sorted(keys.items(), key=lambda kv: (RULES[kv[0][0]][0], kv[0][1]))
    return [(f"{RULES[kind][1]} {value}", ids) for (kind, value), ids in ordered if len(ids) > 1]


def group(store) -> Groups:
    """Group the run's records into papers without writing anything. A paper retired.csv names (a crash between
    `lit link`'s two writes can leave it in works.csv) folds into the paper it merged into."""
    records, works, retired = store.records(), store.works(), store.retired()

    def final(w: str) -> str:
        seen = set()
        while w in retired and w not in seen:
            seen.add(w)
            w = retired[w]["merged_into"]
        return w

    owner = {rid: final(w) for w, row in works.items() for rid in row["records"].split()}
    g = Groups(records, owner, store.distinct())
    kept: dict[str, list[str]] = defaultdict(list)
    for rid, w in owner.items():
        if rid in g.parent:
            kept[w].append(rid)
    for rids in kept.values():                                   # papers only merge, never split
        for other in rids[1:]:
            g.union(rids[0], other, "kept", force=True)
    return join(g, records)


def join(g: Groups, records: list[dict]) -> Groups:
    """The identifier and title rules, applied to a Groups: group() and the collection's candidates share them."""
    for why, ids in same_paper_keys(records):
        first, first_own = ids[0]
        for other, own in ids[1:]:
            g.union(first, other, why, same_doi=first_own and own)
    by_title: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        t = norm_title(r["fields"].get("title") or "")
        if r["source"] not in NOT_INDEXED and not is_notice(r) and len(t) > TITLE_MIN and r["fields"].get("year"):
            by_title[t].append(r)
    for t, rs in sorted(by_title.items()):
        for a, b in combinations(sorted(rs, key=lambda r: (int(r["fields"]["year"]), rid_num(r["id"]))), 2):
            ya, yb = int(a["fields"]["year"]), int(b["fields"]["year"])
            if g.title_fits(a["id"], b["id"]):
                g.union(a["id"], b["id"], f"same title, {min(ya, yb)} and {max(ya, yb)}")
    return g


def merge(store) -> dict:
    """Group, assign paper IDs (the lower kept, new ones after the highest ever used), retire, and write works.csv.
    A paper's row is built from every row now its own: the papers it keeps and retires, and any that retired.csv
    already folds into them (a crash between `lit link`'s two writes leaves one in works.csv), so their retrieval,
    which goes with the file retire() moved, isn't lost. The rows are in the order in which lit_retrieval.file_lines()
    asks the papers for the file, since the first one with a file gives the retrieval. Files a retire() that stopped
    left behind move on first."""
    store.finish_retires()
    g = group(store)
    records = {r["id"]: r for r in store.records()}
    works = store.works()
    into: dict[str, list[str]] = defaultdict(list)                      # the papers that merged into each one
    for old, row in store.retired().items():
        into[row["merged_into"]].append(old)

    def folded(w: str) -> list[str]:
        """The rows that are now a paper's: its own, then those of each paper that merged into it."""
        return [w] * (w in works) + [x for old in into.get(w, ()) for x in folded(old)]

    members: dict[str, list[str]] = defaultdict(list)
    for rid in records:
        members[g.find(rid)].append(rid)
    rows, retired, n = {}, [], store.next_work_number()
    for root in sorted(members, key=rid_num):
        ws = sorted(g.works.get(root, set()), key=num)
        if ws:
            wid = ws[0]
        else:
            wid, n = f"W{n:04d}", n + 1
        for old in ws[1:]:
            store.retire(old, wid, next((why for papers, why in g.joins if old in papers), "merged"))
            retired.append((old, wid))
        rids = sorted(members[root], key=rid_num)
        prev = [w for kept in ws for w in folded(kept)]
        rows[wid] = paper_row(wid, [records[r] for r in rids], [works[w] for w in prev])
    possible_versions(rows, set(store.selected(warn=False)) | {w for w, row in rows.items() if row["known"]},
                      store.distinct())
    store.write_works(rows)
    return {"records": len(records), "papers": len(rows), "retired": retired, "blocked": g.blocked}


RETRACTION_KINDS = ("retraction", "partial_retraction", "withdrawal", "removal", "expression_of_concern",
                    "correction", "corrigendum", "erratum")


def preprint(r: dict) -> bool:
    return bool(r["fields"].get("preprint")) or r["fields"].get("type") == "preprint" or r["source"] == "arxiv"


def completeness(r: dict) -> int:
    return sum(1 for n in FIELD_NAMES if r["fields"].get(n) not in (None, "", []))


def rank(r: dict) -> tuple:
    """The published version first, then the most complete record; known and web records last."""
    return preprint(r), r["source"] in NOT_INDEXED, -completeness(r), rid_num(r["id"])


def index_records(row: dict, records: dict) -> list[dict]:
    """A paper's index records, the best first: not known.csv's or an agent's, whose IDs may be wrong, and no notice."""
    recs = [records[r] for r in row["records"].split() if r in records]
    return sorted((r for r in recs if r["source"] not in NOT_INDEXED and not is_notice(r)), key=rank)


def shown(v) -> str:
    return "; ".join(map(str, v)) if isinstance(v, list) else str(v)


def disagreements(recs: list[dict]) -> list[str]:
    """Each field the records disagree on, with each source's value: year and venue among published versions
    (a preprint's differ by nature), first author, author count and title (after folding) among all."""
    rs = [r for r in recs if r["source"] not in NOT_INDEXED]
    published = [r for r in rs if not preprint(r)] or rs
    checks = (("year", published, lambda f: f.get("year"), lambda f: f.get("year")),
              ("venue", published, lambda f: _venue_key(f["venue"]) if f.get("venue") else None,
               lambda f: f.get("venue")),
              ("first author", rs, lambda f: surname(f["authors"][0]) if f.get("authors") else None,
               lambda f: (f.get("authors") or [None])[0]),
              ("author count", rs, lambda f: len(f["authors"]) if f.get("authors") else None,
               lambda f: len(f.get("authors") or [])),
              ("title", rs, lambda f: norm_title(f["title"]) if f.get("title") else None, lambda f: f.get("title")))
    out = []
    for name, group_, key, raw in checks:
        have = [r for r in group_ if key(r["fields"]) is not None]
        if len({key(r["fields"]) for r in have}) > 1:
            out.append(f"{name}: " + ", ".join(f"{r['source']} {r['id']} {raw(r['fields'])}" for r in have))
    return out


def retractions(recs: list[dict]) -> list[str]:
    out = []
    for r in recs:
        for u in r["fields"].get("updated_by") or []:
            kind = str(u.get("kind", "")).lower().replace("-", "_").replace(" ", "_")
            if kind in RETRACTION_KINDS:
                out.append(f"{kind} {u.get('doi', '')}".strip())
        if r["fields"].get("is_retracted"):
            out.append(f"retraction ({r['source']})")
    return list(dict.fromkeys(out))


def paper_row(wid: str, recs: list[dict], prev: list[dict]) -> dict:
    """One works.csv row: the merged fields, each with its source; versions; disagreements; retractions; the known
    keys; `unverified` when no index record is among its records; the retrieval that goes with the file the kept paper
    now has (lit_store.carried)."""
    row = {c: "" for c in WORK_COLUMNS}
    ranked = sorted(recs, key=rank)
    for name in FIELD_NAMES:
        for r in ranked:
            v = r["fields"].get(name)
            if v not in (None, "", []):
                row[name], row[f"{name}_source"] = shown(v), r["source"]
                break
    if not row["title"]:
        cited = next((r for r in ranked if r["fields"].get("citation")), None)
        if cited:
            row["title"], row["title_source"] = cited["fields"]["citation"][:300], f"{cited['source']} citation"
    indexed = [r for r in recs if r["source"] not in NOT_INDEXED]
    if any(not preprint(r) for r in indexed):
        row["versions"] = " ".join(f"{r['id']} {r['source']}" for r in indexed if preprint(r))
    row.update(id=wid, records=" ".join(r["id"] for r in recs), disagree="; ".join(disagreements(recs)),
               retraction="; ".join(retractions(recs)), flags="" if indexed else "unverified",
               known=" ".join(sorted({k for r in recs for k in r.get("known", [])})),
               retrieval=carried([p.get("retrieval", "") for p in prev]))
    return row


def possible_versions(rows: dict[str, dict], focus: set[str], distinct: set) -> None:
    """Suggest pairs, by the conservative rule of lit spec §5.4, where one paper is selected or known: the same first-author
    surname, years within 8, and a Jaccard of at least 0.5 on distinctive title words with at least 2 shared.
    Distinctive: three or more letters, not a stopword, in no more than 5% of the run's titles (never fewer than
    2, so a shared word can count). A paper whose title is a citation standing in for one (paper_row) isn't
    compared: a citation isn't a title, and recall.md matches an unresolved known row by the citation rule."""
    words = {w: set() if row["title_source"].endswith(" citation") else title_words(row["title"])
             for w, row in rows.items()}
    df = Counter(x for ws in words.values() for x in ws)
    limit = max(2, 0.05 * len(rows))
    dist = {w: {x for x in ws if df[x] <= limit} for w, ws in words.items()}
    first = {w: surname(row["authors"].split("; ")[0]) if row["authors"] else "" for w, row in rows.items()}
    years = {w: int(row["year"]) if row["year"].isdigit() else None for w, row in rows.items()}
    namesakes: dict[str, list[str]] = defaultdict(list)                # a screening can bring thousands into focus
    for w, name in first.items():
        if name:
            namesakes[name].append(w)
    pairs = set()
    for a in sorted(focus & rows.keys(), key=num):
        for b in namesakes.get(first[a], ()):
            pair = frozenset((a, b))
            if a == b or pair in distinct:
                continue
            if years[a] is None or years[b] is None or abs(years[a] - years[b]) > 8:
                continue
            shared = dist[a] & dist[b]
            if len(shared) >= 2 and len(shared) / len(dist[a] | dist[b]) >= 0.5:
                pairs.add(pair)
    for pair in pairs:
        a, b = sorted(pair, key=num)
        for x, y in ((a, b), (b, a)):
            rows[x]["possible_versions"] = " ".join(sorted(set(rows[x]["possible_versions"].split()) | {y}, key=num))


def link(store, a: str, b: str, distinct: bool = False) -> None:
    """`lit link`: merge two papers (the lower ID kept), or with --distinct mark them as different for good."""
    ids = []
    for w in (a, b):
        final = store.resolve(w)
        if final != w:
            print(f"lit: {w} merged into {final}; using {final}", file=sys.stderr)
        ids.append(final)
    works = store.works()
    for w in ids:
        if w not in works:
            raise LitError(f"{w}: no such paper in works.csv")
    if ids[0] == ids[1]:
        raise LitError(f"{a} and {b} are one paper already ({ids[0]})" + ("; papers never split" if distinct else ""))
    if distinct:
        store.add_distinct(*ids)
        merge(store)
        print(f"lit: {ids[0]} and {ids[1]} are marked as different papers")
        return
    if frozenset(ids) in store.distinct():
        raise LitError(f"{ids[0]} and {ids[1]} were marked as different papers with --distinct")
    kept, gone = sorted(ids, key=num)
    works[kept]["records"] = " ".join(works[kept]["records"].split() + works[gone]["records"].split())
    works[kept]["retrieval"] = carried([works[kept]["retrieval"], works[gone]["retrieval"]])
    del works[gone]
    store.retire(gone, kept, "lit link")
    store.write_works(works)
    merge(store)
    print(f"lit: {gone} merged into {kept}")


def report(result: dict) -> None:
    print(f"papers: {result['papers']} from {result['records']} records"
          + (f"; {len(result['retired'])} merged" if result["retired"] else "")
          + (f"; {len(result['blocked'])} links refused by --distinct" if result["blocked"] else ""))
