"""lit fetch (lit spec §6.1, §5.4). For each selected paper, by priority, across all its versions:
1. a file that the paper has already (the paper is skipped);
2. OpenAlex's pdf_urls, then S2's openAccessPdf (asked in batches first, with OpenAlex's locations);
3. a record's URL that ends in .pdf;
4. arXiv;
5. up to 3 landing pages: the records' URLs, then OpenAlex's open-access landing pages (neither the indexes' own
   record pages nor doi.org), then doi.org, each read for its citation_pdf_url, else up to 3 .pdf links on its host.
Every try is logged; a file that fails the identity check goes to pdfs/rejected/. Europe PMC isn't tried. Each (paper,
URL) is asked once a command, and one a past run answered for good (paywalled, not-found, wrong-paper) isn't asked
again. Crossref's updated-by is read for every selected paper with a DOI (retractions). Only index records' ids are
used: a known.csv row's or an agent's may be wrong. A deferral of a lookup lets the downloads go on; the command is then
queued. In a project that uses lit's collection a download goes there and not into pdfs/, and nothing is asked while the
collection can't be reached. There a paper without a file gets the collection's, when it has one, before the lookups or
right after them (lit_collection_fetch); one whose file is still arriving is asked about at Crossref only; and a paper
whose own file can't be opened here is named, and not downloaded again."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_collection_fetch  # noqa: E402
import lit_crossref  # noqa: E402
import lit_identity  # noqa: E402
import lit_merge  # noqa: E402
import lit_openalex  # noqa: E402
import lit_pdf  # noqa: E402
import lit_runfiles  # noqa: E402
import lit_s2  # noqa: E402
import lit_where  # noqa: E402
from lit_download import NOT_TRIED, Downloader, doi_url, on_host  # noqa: E402
from lit_http import Deferred  # noqa: E402
from lit_merge import arxiv_key, index_records  # noqa: E402
from lit_retrieval import is_pdf_url, recover, tried_before, try_url  # noqa: E402
from lit_store import has_file, num  # noqa: E402

LANDINGS = 3
INDEX_PAGES = ("openalex.org", "semanticscholar.org", "pubmed.ncbi.nlm.nih.gov", "arxiv.org")


def paper_ids(row: dict, records: dict) -> dict:
    """A paper's ids from its index records, and whether one of them is Crossref's record of its DOI."""
    recs = index_records(row, records)
    ids = {k: next((r["fields"][k] for r in recs if r["fields"].get(k)), None)
           for k in ("openalex", "doi", "pmid", "arxiv")}
    ids["crossref"] = any(r["source"] == "crossref" and r["source_id"] == ids["doi"] for r in recs)
    return ids


def lookups(store, client, selected: list[str], works: dict, records: dict,
            arriving=frozenset()) -> Deferred | None:
    """OpenAlex's locations and S2's openAccessPdf for the selected papers without a file, and Crossref's updated-by
    (retractions, lit spec §5.4) for every selected paper with a DOI but no Crossref record of it; the answers added
    as records. Papers whose file is `arriving` in lit's collection need no link. A deferral moves on to the next
    source; the first is returned."""
    ids = {w: paper_ids(works[w], records) for w in selected}
    todo = [t for w, t in ids.items() if not has_file(works[w]["retrieval"]) and w not in arriving]
    first = None
    steps = [lambda: lit_openalex.by_ids(client, [t["openalex"] for t in todo if t["openalex"]], "fetch")
             + lit_openalex.by_dois(client, [t["doi"] for t in todo if t["doi"] and not t["openalex"]], "fetch"),
             lambda: lit_s2.batch(client, [f"DOI:{t['doi']}" if t["doi"] else f"PMID:{t['pmid']}" if t["pmid"]
                                           else f"ARXIV:{t['arxiv']}" for t in todo
                                           if t["doi"] or t["pmid"] or t["arxiv"]], "fetch",
                                  fields=lit_s2.FETCH_FIELDS)]
    steps += [lambda w=w, t=t: [r for r in [lit_crossref.by_doi(client, t["doi"], "fetch", paper=w)] if r]
              for w, t in ids.items() if t["doi"] and not t["crossref"]]
    for step in steps:
        try:
            found = step()
        except Deferred as d:
            first = first or d
            continue
        if found:
            store.add_records(found)
    return first


def tries(row: dict, recs: list[dict], web: list[dict]) -> tuple[list[tuple[str, str]], list[str]]:
    """((step, URL) PDF tries in order, landing pages), each URL once, Europe PMC left out. A DOI's doi.org page is
    built from the DOI in lower case, once."""
    not_landing = ("doi.org", *INDEX_PAGES)
    urls = [r["fields"]["url"] for r in recs + web if r["fields"].get("url")]
    pdfs = [("openalex", u) for r in recs if r["source"] == "openalex" for u in r["fields"].get("pdf_urls") or []]
    pdfs += [("s2", r["fields"]["oa_pdf"]) for r in recs if r["source"] == "s2" and r["fields"].get("oa_pdf")]
    pdfs += [("record", u) for u in urls if is_pdf_url(u)]
    pdfs += [("arxiv", f"https://arxiv.org/pdf/{a}") for a in dict.fromkeys(arxiv_key(r["fields"].get("arxiv"))
                                                                              for r in recs) if a]
    pages = [u for u in urls if not is_pdf_url(u)]
    pages += [u for r in recs if r["source"] == "openalex" for u in r["fields"].get("oa_landing") or []]
    pages = [u for u in pages if not on_host(u, not_landing)]
    dois = [str(d).lower() for r in recs for d in (r["fields"].get("doi"), *(r["fields"].get("version_dois") or []))
            if d]
    pages += [doi_url(d) for d in dict.fromkeys(dois)]
    seen: set = set()

    def once(u):
        fresh = u not in seen and not on_host(u, NOT_TRIED)
        seen.add(u)
        return fresh
    pdfs = [(s, u) for s, u in pdfs if once(u)]
    return pdfs, [u for u in pages if once(u)][:LANDINGS]


def fetch_paper(store, dl, wid: str, row: dict, records: dict) -> str:
    """One paper's tries, in order, until a file is kept; its retrieval value."""
    recs = index_records(row, records)
    web = [records[r] for r in row["records"].split() if r in records and records[r]["source"] == "web"]
    paper = lit_identity.paper_of(wid, {wid: row}, records)
    pdfs, pages = tries(row, recs, web)
    last = None
    for step, url in pdfs + [("landing", u) for u in pages]:
        value, last = try_url(store, dl, url, paper, page_ok=step == "landing", step=step)
        if value:
            return value
    value = f"missing: {last or 'not-found'}"
    store.set_retrieval(wid, value)
    return value


def label(value: str) -> str:
    """ok, check, scan or missing."""
    return value.split(" ", 1)[0].rstrip(":")


def in_order(selected: dict[str, int], papers) -> list[str]:
    """The selected ones of these papers, by priority, then by ID."""
    return sorted((w for w in selected if w in papers), key=lambda w: (selected[w], num(w)))


def run(store, client) -> None:
    lit_pdf.need()
    lit_where.need(store)
    recover(store)
    lit_merge.merge(store)
    works, records = store.works(), {r["id"]: r for r in store.records()}
    look, chosen = lit_collection_fetch.Look(store), store.selected()
    papers = [w for w in chosen if w in works]
    look.look(in_order(chosen, papers), records)
    first = lookups(store, client, papers, store.works(), records, look.arriving)
    lit_merge.merge(store)
    selected, works, records = store.selected(warn=False), store.works(), {r["id"]: r for r in store.records()}
    look.look(in_order(selected, works), records)
    works = store.works()
    dl, counts = Downloader(store, "fetch"), Counter()
    dl.answered.update(tried_before(store))
    for wid in in_order(selected, selected):
        if wid not in works:
            print(f"fetch: {wid} is in selected.txt but not in works.csv; skipped", file=sys.stderr)
            continue
        if has_file(works[wid]["retrieval"]):
            value = works[wid]["retrieval"]
            if lit_where.of(store).uses and (f := lit_runfiles.paper_file(store, wid)).path is None:
                print(f"fetch: {wid}: {f.why}; not downloaded again")
            elif said := lit_runfiles.to_restore(store, wid):
                print(f"fetch: {wid}: {said}; not downloaded again")
        elif lit_runfiles.unfiled(store, wid):
            print(f"fetch: {wid}: pdfs/{wid}.pdf is there but lit didn't file it; file it with lit inbox --as")
            continue                                     # an old copy isn't the paper's file: it gets another one
        elif wid in look.arriving:
            look.wait(wid)
            print(f"fetch: {wid}: {lit_collection_fetch.WAITS}")
            continue                                     # its retrieval stays
        else:
            value = fetch_paper(store, dl, wid, works[wid], records)
            print(f"fetch: {wid}: {value}")
        counts[label(value)] += 1
    print("fetch: " + ", ".join(f"{counts[k]} {k}" for k in ("ok", "check", "scan", "missing"))
          + f" of {len(selected)} selected"
          + (f"; {len(look.arriving)} {lit_collection_fetch.WAITS}" if look.arriving else ""))
    if first:
        raise first


def fetch(store, client) -> None:
    try:
        run(store, client)
    except Deferred as d:
        d.work = {"command": "fetch"}
        store.defer(d)
    else:
        store.settle({"command": "fetch"})


def resume(store, client, plan: dict, work: dict) -> None:
    run(store, client)
