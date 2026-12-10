"""Semantic Scholar (lit spec §5.1, §5.4): strand pages (search stops at 1,000 results) and batch lookups by
DOI:, PMID: or ARXIV: id (100 per call); each answer parsed into records. S2_API_KEY, when set, goes in the
x-api-key header and lets calls go 1.1 s apart instead of 3 s."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_http import page_data  # noqa: E402
from lit_match import clean_abstract  # noqa: E402

SERVICE = "s2"
SEARCH = "https://api.semanticscholar.org/graph/v1/paper/search"
BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
FIELDS = "paperId,externalIds,title,abstract,year,venue,publicationTypes,authors,url"
FETCH_FIELDS = FIELDS + ",openAccessPdf"         # fetch's batches (lit spec §6.1); abstracts' keep FIELDS
LIMIT, MAX, BATCH = 100, 1000, 100
TYPES = {"JournalArticle": "article", "Review": "review", "Book": "book", "BookSection": "book-chapter",
         "Conference": "conference-paper", "Dataset": "dataset"}


def _total(data) -> int | None:
    """The results a search reports (logged with each page, so status.md can tell the 1,000-result limit from the
    end of the results)."""
    total = data.get("total") if isinstance(data, dict) else None
    return total if isinstance(total, int) and not isinstance(total, bool) else None


def fetch_page(client, strand: dict, state: dict | None):
    offset = (state or {}).get("offset", 0)
    limit = min(LIMIT, MAX - offset)
    if limit <= 0:
        return [], None, None
    params = {"query": strand["query"], "offset": str(offset), "limit": str(limit), "fields": FIELDS,
              **{k: str(v) for k, v in (strand.get("filters") or {}).items()}}
    reply = client.call(SERVICE, SEARCH, params, purpose=strand["id"],
                        count=lambda d: len(d.get("data") or []) if isinstance(d, dict) else 0, total=_total)
    page = page_data(reply, SERVICE)
    if page is None:
        return [], None, 0
    data = [p for p in page.get("data") or [] if isinstance(p, dict)]
    after = page.get("next")
    nxt = {"offset": after} if isinstance(after, int) and after < MAX and len(data) == limit else None
    return [r for r in map(parse_paper, data) if r], nxt, _total(page)


def batch(client, ids: list[str], purpose: str, fields: str = FIELDS) -> list[dict]:
    out = []
    for i in range(0, len(ids), BATCH):
        reply = client.call(SERVICE, BATCH_URL, {"fields": fields}, purpose=purpose, method="POST",
                            body={"ids": ids[i:i + BATCH]}, count=lambda d: sum(1 for p in d if p))
        if reply.found and isinstance(reply.data, list):
            out += [r for r in map(parse_paper, reply.data) if r]
    return out


# -- parsing --------------------------------------------------------------------------------------------------------
def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _str(v) -> str:
    """Text with its spaces collapsed; a number as text; anything else empty."""
    if isinstance(v, int) and not isinstance(v, bool):
        return str(v)
    return " ".join(v.split()) if isinstance(v, str) else ""


def parse_paper(p) -> dict | None:
    """One Semantic Scholar paper as a record (None without a string paperId). A field of an unexpected shape reads
    as empty; empty values are left out."""
    if not isinstance(p, dict) or not isinstance(p.get("paperId"), str) or not p["paperId"].strip():
        return None
    pid = _str(p["paperId"])
    ext = _dict(p.get("externalIds"))
    kinds = [k for k in _list(p.get("publicationTypes")) if isinstance(k, str)]
    year = p.get("year")
    fields = {
        "title": _str(p.get("title")),
        "authors": [n for n in (_str(_dict(a).get("name")) for a in _list(p.get("authors"))) if n],
        "year": year if isinstance(year, int) and not isinstance(year, bool) else None,
        "venue": _str(p.get("venue")),
        "type": TYPES.get(kinds[0], "other") if kinds else None,
        "doi": _str(ext.get("DOI")).lower(),
        "pmid": _str(ext.get("PubMed")),
        "arxiv": _str(ext.get("ArXiv")),
        "s2": pid,
        "abstract": clean_abstract(p.get("abstract")),
        "url": _str(p.get("url")),
        "oa_pdf": _str(_dict(p.get("openAccessPdf")).get("url")),
    }
    return {"source": SERVICE, "source_id": pid, "fields": {k: v for k, v in fields.items() if v not in (None, "", [])}}
