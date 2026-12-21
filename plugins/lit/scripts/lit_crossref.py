"""Crossref works (lit spec §5.1-§5.4): strand pages, a work by DOI (with updated-by), and query.bibliographic for
a citation; each answer parsed into records. Strands page by offset below 10,000 results: an offset never expires,
so a queued strand resumes where it stopped. Past that they page by cursor from the start; a cursor expires after 5
minutes, so cursor pages are never saved and a queued cursor strand starts its walk over (CURSOR_EXPIRES)."""
from __future__ import annotations

import html
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_http import Stopped, answered, page_data  # noqa: E402
from lit_match import clean_abstract  # noqa: E402

SERVICE = "crossref"
WORKS = "https://api.crossref.org/works"
ROWS, OFFSET_LIMIT = 100, 10_000
CURSOR_EXPIRES = True
TYPES = {"journal-article": "article", "book": "book", "monograph": "book", "edited-book": "book",
         "reference-book": "book", "book-chapter": "book-chapter", "book-part": "book-chapter",
         "book-section": "book-chapter", "report": "report", "dissertation": "dissertation",
         "posted-content": "preprint", "proceedings-article": "conference-paper", "dataset": "dataset"}
VERSION_RELATIONS = ("is-preprint-of", "has-preprint", "is-version-of")
DATES = ("issued", "published-print", "published-online", "created")


def _count(data) -> int:
    msg = data.get("message") if isinstance(data, dict) else None
    return len(msg.get("items") or []) if isinstance(msg, dict) and "items" in msg else int(isinstance(msg, dict))


def fetch_page(client, strand: dict, state: dict | None):
    """(records, next state or None, total): by offset below 10,000, then by a fresh cursor from the start."""
    state = state or {"offset": 0}
    by_cursor = "cursor" in state
    params = {"query": strand["query"], "rows": str(ROWS)}
    params.update({"cursor": state["cursor"]} if by_cursor else {"offset": str(state["offset"])})
    if strand.get("filters"):
        params["filter"] = ",".join(f"{k}:{v}" for k, v in strand["filters"].items())
    reply = client.call(SERVICE, WORKS, params, purpose=strand["id"], pause="crossref", count=_count,
                        save=not by_cursor)
    data = page_data(reply, SERVICE)
    if data is None:
        return [], None, 0
    msg = data.get("message")
    if not isinstance(msg, dict):
        raise Stopped(SERVICE, "an answer of an unexpected shape")
    items = [i for i in msg.get("items") or [] if isinstance(i, dict)]
    total = msg.get("total-results") if isinstance(msg.get("total-results"), int) else None
    cap, full = strand.get("cap"), len(items) == ROWS
    if by_cursor:
        nxt = {"cursor": msg["next-cursor"]} if full and msg.get("next-cursor") else None
    elif not full:
        nxt = None
    elif state["offset"] + ROWS < OFFSET_LIMIT:
        nxt = {"offset": state["offset"] + ROWS}
    elif (total is None or total > OFFSET_LIMIT) and (cap is None or cap > OFFSET_LIMIT):
        nxt = {"cursor": "*"}                                   # past 10,000: a fresh cursor, from the start
    else:
        nxt = None
    return [r for r in map(parse_item, items) if r], nxt, total


def by_doi(client, doi: str, purpose: str, paper: str | None = None, strict: bool = False) -> dict | None:
    """The work with this DOI, or None. `strict`: a call that didn't answer raises Stopped (lit_http.answered)."""
    reply = client.call(SERVICE, f"{WORKS}/{urllib.parse.quote(doi, safe='/')}", purpose=purpose,
                        pause="crossref-doi", paper=paper, count=_count)
    if strict:
        answered(reply, SERVICE)
    msg = reply.data.get("message") if reply.found and isinstance(reply.data, dict) else None
    return parse_item(msg) if isinstance(msg, dict) else None


def bibliographic(client, citation: str, purpose: str, rows: int = 5, strict: bool = False,
                  paper: str | None = None) -> list[dict]:
    reply = client.call(SERVICE, WORKS, {"query.bibliographic": citation, "rows": str(rows)}, purpose=purpose,
                        pause="crossref", paper=paper, count=_count)
    if strict:
        answered(reply, SERVICE)
    msg = reply.data.get("message") if reply.found and isinstance(reply.data, dict) else None
    if not isinstance(msg, dict):
        return []
    return [r for r in map(parse_item, msg.get("items") or []) if isinstance(r, dict)]


# -- parsing --------------------------------------------------------------------------------------------------------
def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _str(v) -> str:
    return v.strip() if isinstance(v, str) else str(v) if isinstance(v, int) and not isinstance(v, bool) else ""


def _first(v) -> str:
    """The first entry of one of Crossref's lists (title, container-title, ISBN)."""
    return _str(v[0]) if isinstance(v, list) and v else _str(v)


def _doi(v) -> str:
    return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", _str(v), flags=re.I).lower()


def _year(it: dict) -> int | None:
    for key in DATES:
        parts = _list(_dict(it.get(key)).get("date-parts"))
        first = parts[0] if parts and isinstance(parts[0], list) and parts[0] else [None]
        if isinstance(first[0], int) and not isinstance(first[0], bool):
            return first[0]
    return None


def _author(a) -> str:
    a = _dict(a)
    return " ".join(p for p in (_str(a.get("given")), _str(a.get("family"))) if p) or _str(a.get("name"))


def parse_item(it) -> dict | None:
    """One Crossref work item as a record (None without a string DOI). A field of an unexpected shape reads as
    empty; empty values are left out."""
    if not isinstance(it, dict) or not _doi(it.get("DOI")):
        return None
    doi = _doi(it.get("DOI"))
    relation = _dict(it.get("relation"))
    versions: list[str] = []
    for r in VERSION_RELATIONS:
        for x in _list(relation.get(r)):
            v = _doi(_dict(x).get("id")) if _dict(x).get("id-type") == "doi" else ""
            if v and v != doi and v not in versions:
                versions.append(v)
    kind = _str(it.get("type"))
    fields = {
        "title": " ".join(html.unescape(re.sub(r"<[^>]+>", "", _first(it.get("title")))).split()),
        "authors": [n for n in map(_author, _list(it.get("author"))) if n],
        "year": _year(it),
        "venue": _first(it.get("container-title")),
        "type": TYPES.get(kind, "other"),
        "doi": doi,
        "isbn": _first(it.get("ISBN")),
        "edition": _str(it.get("edition-number")),
        "language": _str(it.get("language")),
        "abstract": clean_abstract(it.get("abstract")),
        "url": _str(it.get("URL")),
        "version_dois": versions,
        "update_to": [d for d in (_doi(_dict(u).get("DOI")) for u in _list(it.get("update-to"))) if d],
        "updated_by": [{"kind": _str(_dict(u).get("type")), "doi": _doi(_dict(u).get("DOI"))}   # a notice without
                       for u in _list(it.get("updated-by"))                                     # a DOI still flags
                       if _str(_dict(u).get("type")) or _doi(_dict(u).get("DOI"))],
        "preprint": kind == "posted-content",
    }
    return {"source": SERVICE, "source_id": doi,
            "fields": {k: v for k, v in fields.items() if v not in (None, "", [], False)}}
