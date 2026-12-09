"""lit abstracts (lit spec §5.4): fill missing abstracts from OpenAlex (100 ids per call), PubMed efetch (100 per
call), Crossref, then S2 (batched), each for the papers still without one. A source's answers come in as records
(a record seen again gains its abstract), so the merged paper takes the abstract and names its source. The parsers
keep only texts of 80 characters or more, without tags or a leading "Abstract". A deferral moves on to the next
source; the command is queued and reruns cheaply from the saved answers."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_crossref  # noqa: E402
import lit_merge  # noqa: E402
import lit_openalex  # noqa: E402
import lit_pubmed  # noqa: E402
import lit_s2  # noqa: E402
from lit_http import Deferred  # noqa: E402

STEPS = ("openalex", "pubmed", "crossref", "s2")


def missing(store) -> list[dict]:
    """The papers without an abstract, each as the ids its index records carry. An unverified paper is skipped, and a
    known.csv row's or an agent's ids are never used: a seed's wrong DOI must not bring in another paper."""
    recs = {r["id"]: r for r in store.records()}
    out = []
    for row in store.works().values():
        if row["abstract"] or "unverified" in row["flags"]:
            continue
        ids = {"openalex": None, "doi": None, "pmid": None, "arxiv": None}
        for rid in row["records"].split():
            rec = recs.get(rid)
            if rec is None or rec["source"] in lit_merge.NOT_INDEXED:
                continue
            for k in ids:
                ids[k] = ids[k] or rec["fields"].get(k)
        if any(ids.values()):
            out.append(ids)
    return out


def step(name: str, store, client, todo: list[dict]) -> None:
    if name == "openalex":
        found = lit_openalex.by_ids(client, [t["openalex"] for t in todo if t["openalex"]], "abstracts")
        found += lit_openalex.by_dois(client, [t["doi"] for t in todo if not t["openalex"] and t["doi"]], "abstracts")
    elif name == "pubmed":
        found = lit_pubmed.efetch(client, [str(t["pmid"]) for t in todo if t["pmid"]], "abstracts")
    elif name == "crossref":
        found = [r for r in (lit_crossref.by_doi(client, t["doi"], "abstracts") for t in todo if t["doi"]) if r]
    else:
        ids = [f"DOI:{t['doi']}" if t["doi"] else f"PMID:{t['pmid']}" if t["pmid"] else f"ARXIV:{t['arxiv']}"
               for t in todo if t["doi"] or t["pmid"] or t["arxiv"]]
        found = lit_s2.batch(client, ids, "abstracts")
    if found:
        store.add_records(found)


def fill(store, client) -> None:
    """Each source in turn for the papers still missing one; the first deferral is raised at the end."""
    first = None
    for name in STEPS:
        lit_merge.merge(store)
        todo = missing(store)
        if not todo:
            break
        try:
            step(name, store, client, todo)
        except Deferred as d:
            d.work = {"command": "abstracts"}
            first = first or d
    result = lit_merge.merge(store)
    print(f"abstracts: {len(missing(store))} of {result['papers']} papers still without one")
    if first:
        raise first


def abstracts(store, client) -> None:
    try:
        fill(store, client)
    except Deferred as d:
        store.defer(d)
    else:
        store.settle({"command": "abstracts"})


def resume(store, client, plan: dict, work: dict) -> None:
    fill(store, client)
