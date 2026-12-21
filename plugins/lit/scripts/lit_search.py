"""lit search and lit resume (lit spec §5.1, §4). Index strands run page by page; each page's records are written
before the next call. A deferral queues the rest of the strand, and so does a failed page (Stopped: exit 2, so a
strand never ends "done" on an error); other strands go on. `resume` runs the queued work
that is due (OpenAlex's only once its sentinel has passed); it never repeats a saved answer, because every call is
answered from responses/ first."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_arxiv  # noqa: E402
import lit_collection_find  # noqa: E402
import lit_crossref  # noqa: E402
import lit_limits  # noqa: E402
import lit_merge  # noqa: E402
import lit_openalex  # noqa: E402
import lit_pubmed  # noqa: E402
import lit_s2  # noqa: E402
import lit_store  # noqa: E402
from lit_http import Deferred, Stopped  # noqa: E402
from lit_paths import LitError  # noqa: E402

SOURCES = {"openalex": lit_openalex, "crossref": lit_crossref, "s2": lit_s2, "pubmed": lit_pubmed,
           "arxiv": lit_arxiv, "collection": lit_collection_find}
RESUMERS = {"verify": "lit_verify", "ingest": "lit_ingest", "abstracts": "lit_abstracts", "fetch": "lit_fetch"}


def run_strand(store, client, strand: dict, state: dict | None = None, found: int = 0) -> int:
    """Page through one index strand from `state` to its end or its cap. Raises Deferred (a limit) or Stopped (a
    failed page) with the rest as its work; a cursor that would expire while queued is queued to start over. A page
    may name its own call (a fourth item, as the collection strand's does); else its records name the client's last
    request."""
    module = SOURCES[strand["source"]]
    cap = strand.get("cap")
    while True:
        try:
            page = module.fetch_page(client, strand, state)
            records, nxt, _total = page[:3]
            call = page[3] if len(page) > 3 else client.last_request
        except (Deferred, Stopped) as d:
            if "cursor" in (state or {}) and getattr(module, "CURSOR_EXPIRES", False):
                state, found = {"cursor": "*"}, 0
            d.work = {"command": "search", "strand": strand["id"], "state": state, "found": found}
            raise
        if cap is not None:
            records = records[:max(0, cap - found)]
        if records:
            store.add_records(records, strand=strand["id"], call=call)
            found += len(records)
        if nxt == {"cursor": "*"}:
            found = 0                     # the walk starts over by cursor: page 1 comes again and counts once
        if nxt is None or (cap is not None and found >= cap):
            return found
        state = nxt


def search(store, client, plan: dict, ids: list[str]) -> None:
    strands = {s["id"]: s for s in plan["strands"]}
    for sid in ids:
        if sid not in strands:
            raise LitError(f"no strand {sid} in plan.md (strands: {', '.join(strands)})")
        if strands[sid]["source"] == "web":
            raise LitError(f"{sid} is a web strand: agents search it, and `lit ingest` records their files")
    todo = [strands[i] for i in ids] if ids else [s for s in plan["strands"] if s["source"] != "web"]
    if any(s["source"] == "collection" for s in todo):
        lit_collection_find.usable(store, reach=False)              # before any strand runs (collection spec §4.4)
        for s in todo:
            if s["source"] == "collection":
                lit_collection_find.query_of(s)
    for strand in todo:
        try:
            n = run_strand(store, client, strand)
        except Deferred as d:
            store.defer(d)
            print(f"{strand['id']}: deferred ({d.reason}) after {d.work['found']} records")
        except Stopped as s:
            store.defer(s)
            print(f"{strand['id']}: stopped by {s.reason} after {s.work['found']} records; queued for lit resume")
        else:
            store.settle({"command": "search", "strand": strand["id"]})      # a rerun that succeeded: queue done
            print(f"{strand['id']}: {n} records ({strand['source']})")
    lit_merge.report(lit_merge.merge(store))


def _resume_search(store, client, plan: dict, work: dict) -> None:
    strands = {s["id"]: s for s in plan["strands"]}
    if work["strand"] not in strands:
        raise LitError(f"queued strand {work['strand']} is no longer in plan.md")
    strand = strands[work["strand"]]
    if strand["source"] == "collection":
        lit_collection_find.usable(store, reach=False)
        lit_collection_find.query_of(strand)
    n = run_strand(store, client, strand, work.get("state"), work.get("found", 0))
    print(f"{strand['id']}: {n} records ({strand['source']})")


def resume(store, client, plan: dict) -> None:
    blocked = {"openalex"} if lit_limits.sentinel(client.openalex_key) else set()
    due = store.due(lit_store._now(), blocked)
    if not due:
        nxt = min((e["due"] for e in store.queue()), default=None)
        print("lit: nothing due" + (f"; the next queued call is due {nxt}" if nxt else ""))
        return
    for entry in due:
        work = entry["work"]
        try:
            if work["command"] == "search":
                _resume_search(store, client, plan, work)
            elif work["command"] in RESUMERS:
                importlib.import_module(RESUMERS[work["command"]]).resume(store, client, plan, work)
            else:
                raise LitError(f"queued work of an unknown kind: {work['command']}")
        except (Deferred, Stopped) as d:
            store.requeue(entry, d)
        except LitError as e:
            print(f"lit: queued {work['command']} failed: {e}", file=sys.stderr)
            store.requeue_failure(entry, str(e))
            store.errors.append(e)                                  # exit 2
        else:
            store.finish(entry)
    lit_merge.report(lit_merge.merge(store))
