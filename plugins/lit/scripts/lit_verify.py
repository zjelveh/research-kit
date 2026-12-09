"""lit verify (lit spec §5.3). Each known.csv row is resolved by its DOI (OpenAlex), else Crossref's
query.bibliographic on its citation, else an OpenAlex search on its title or its citation's first 300 characters.
A row with a title is judged by the kit's judge() (title, first author, year); a row with only a citation by the
citation rule. `verified`, or `partial` through the row's own DOI, resolves the row: its record joins the store with
the row's key, and so does Crossref's record of its DOI (for updated-by). A `partial` from a search (Crossref or
OpenAlex) doesn't join, because generic titles match too much (lit spec §1): its record becomes a paper of its own,
which recall.md names so a person can join the two with `lit link`. Every row also gets a record of source `known`
holding its verdict, flagged `unverified` when nothing resolved it, so every row is a paper, once each step has
answered: a 404 or an empty result is an answer, but a call that failed (an error, a block, a timeout, another 4xx,
a refused key, LIT_NO_NETWORK) is not, so its row writes nothing, isn't settled, and is queued as a failure (exit 2).
A deferred row waits for the queue and writes nothing."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_crossref  # noqa: E402
import lit_merge  # noqa: E402
import lit_openalex  # noqa: E402
import lit_plan  # noqa: E402
from lit_http import Deferred, Stopped  # noqa: E402
from lit_match import RANK, as_work, citation_verdict, judge  # noqa: E402

VERDICTS = ("verified", "partial", "mismatch", "not found", "deferred", "failed")


def judge_row(row: dict, cand: dict, how: str) -> tuple[str | None, list[str]]:
    """(verdict, what differs) for one candidate record, or (None, []) when it isn't the row's paper."""
    if row["title"]:
        ref = {"title": row["title"], "authors": [row["first_author"]] if row["first_author"] else [],
               "first_author": row["first_author"], "year": row["year"], "editors_only": False}
        j = judge(ref, as_work(cand["fields"]), "doi" if how == "doi" else "title")
        if j is None or j["verdict"] == "another work":
            return None, []
        return j["verdict"], j["reasons"] + j["notes"]
    return citation_verdict(row["citation"], cand["fields"]) or (None, [])


def steps(client, row: dict):
    """(how, candidates) for each step in order; lazy, so a verified step ends the row's calls."""
    if row["doi"]:
        rec = lit_openalex.by_doi(client, row["doi"], "verify", strict=True)
        yield "doi", [rec] if rec else []
    yield "crossref", lit_crossref.bibliographic(client, row["citation"] or row["title"], "verify", strict=True)
    yield "openalex", lit_openalex.search_title(client, row["title"] or row["citation"][:300], "verify", strict=True)


def known_record(row: dict, verdict: str, differs: list[str], rec_id: str | None, how, cand,
                 candidate_record: str | None = None) -> dict:
    fields = {"title": row["title"], "citation": row["citation"], "doi": row["doi"], "year": row["year"],
              "type": row["type"], "authors": [row["first_author"]] if row["first_author"] else None}
    return {"source": "known", "source_id": row["key"], "flags": [] if rec_id else ["unverified"],
            "fields": {k: v for k, v in fields.items() if v not in (None, "", [])},
            "verify": {"verdict": verdict, "differs": differs, "record": rec_id, "by": how,
                       "candidate": cand["fields"].get("title") if cand else None,
                       "candidate_record": candidate_record}}


def joins(best) -> bool:
    """`verified`, or `partial` through the row's DOI: the candidate is the row's paper."""
    return best is not None and (best[0] == "verified" or (best[0] == "partial" and best[3] == "doi"))


def verify_row(store, client, row: dict) -> str:
    """Resolve and judge one row, then write its records. Raises Deferred or Stopped (work: this row) before
    writing."""
    try:
        best = None
        for how, cands in steps(client, row):
            for cand in cands:
                verdict, differs = judge_row(row, cand, how)
                if verdict and (best is None or RANK[verdict] > RANK[best[0]]):
                    best = (verdict, differs, cand, how)
            if best and best[0] == "verified":
                break
        found = [best[2]] if joins(best) else []
        doi = found[0]["fields"].get("doi") if found else None
        if doi and found[0]["source"] != "crossref":
            notice = lit_crossref.by_doi(client, doi, "verify", strict=True)      # its updated-by (lit spec §5.4)
            found += [notice] if notice else []
    except (Deferred, Stopped) as d:
        d.work = {"command": "verify", "key": row["key"]}
        raise
    ids = store.add_records(found, known=row["key"]) if found else []
    verdict, differs, cand, how = best or ("not found", [], None, None)
    apart = store.add_records([cand])[0] if verdict == "partial" and not ids else None   # a search's partial
    store.add_records([known_record(row, verdict, differs, ids[0] if ids else None, how, cand, apart)],
                      known=row["key"])
    return verdict


def verify(store, client, plan: dict) -> None:
    counts: Counter = Counter()
    for row in lit_plan.read_known(store.run / "known.csv"):
        try:
            counts[verify_row(store, client, row)] += 1
        except Deferred as d:
            store.defer(d)
            counts["deferred"] += 1
        except Stopped as s:
            store.defer(s)
            counts["failed"] += 1
            print(f"verify: {row['key']}: no answer from {s.service} ({s.reason}); queued for lit resume")
        else:
            store.settle({"command": "verify", "key": row["key"]})
    lit_merge.report(lit_merge.merge(store))
    print("verify: " + ", ".join(f"{counts[v]} {v}" for v in VERDICTS))


def resume(store, client, plan: dict, work: dict) -> None:
    row = next((r for r in lit_plan.read_known(store.run / "known.csv") if r["key"] == work["key"]), None)
    if row is None:
        print(f"lit: the queued verify of {work['key']} was dropped: the key is no longer in known.csv",
              file=sys.stderr)
        return
    print(f"verify: {row['key']}: {verify_row(store, client, row)}")
