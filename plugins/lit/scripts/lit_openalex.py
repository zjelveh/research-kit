"""OpenAlex works (lit spec §5.1, §5.3, §5.4): strand pages, a work by DOI, by its OpenAlex id or PMID, a title search,
and works by OpenAlex id or DOI (100 per call, for abstracts); each answer parsed into records."""
from __future__ import annotations

import html
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_http import answered, page_data  # noqa: E402
from lit_match import clean_abstract, inverted_to_text, placeholder  # noqa: E402

SERVICE = "openalex"
WORKS = "https://api.openalex.org/works"
SELECT = ("id,doi,title,display_name,publication_year,type,language,authorships,primary_location,locations,ids,"
          "abstract_inverted_index,is_retracted")
PER_PAGE, PAGE_LIMIT, BATCH = 200, 10_000, 100
TYPES = {"article": "article", "book": "book", "book-chapter": "book-chapter", "report": "report",
         "dissertation": "dissertation", "preprint": "preprint", "dataset": "dataset", "review": "review"}
DOI_URL_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/(10\.\S+)$", re.I)
ARXIV_URL_RE = re.compile(r"arxiv\.org/abs/([^\s?#]+?)(?:v\d+)?$", re.I)
PMID_RE = re.compile(r"(\d+)/?$")


def _count(data) -> int:
    return len(data.get("results") or []) if isinstance(data, dict) else 0


def search_params(strand: dict) -> dict:
    field = strand.get("field") or "title_and_abstract"
    filters = [f"{field}.search:{' '.join(strand['query'].replace(',', ' ').split())}"]
    filters += [f"{k}:{v}" for k, v in (strand.get("filters") or {}).items()]
    return {"filter": ",".join(filters), "select": SELECT, "per-page": str(PER_PAGE)}


def fetch_page(client, strand: dict, state: dict | None):
    """(records, next state or None, total) for one page. Pages by `page` to 10,000 results; a strand with more
    (and no cap under 10,000) restarts with cursor paging after page 1. The end of results is ([], None, 0); a page
    that failed raises Stopped (lit_http.page_data)."""
    state = state or {"page": 1}
    params = search_params(strand)
    params.update({"cursor": state["cursor"]} if "cursor" in state else {"page": str(state["page"])})
    reply = client.call(SERVICE, WORKS, params, purpose=strand["id"], cost="list", count=_count)
    data = page_data(reply, SERVICE)
    if data is None:
        return [], None, 0
    results = [w for w in data.get("results") or [] if isinstance(w, dict)]
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    total = meta.get("count") if isinstance(meta.get("count"), int) else None
    cap = strand.get("cap")
    if len(results) < PER_PAGE:
        nxt = None
    elif "cursor" in state:
        nxt = {"cursor": meta["next_cursor"]} if meta.get("next_cursor") else None
    elif state["page"] == 1 and total and total > PAGE_LIMIT and (cap is None or cap > PAGE_LIMIT):
        nxt = {"cursor": "*"}
    elif state["page"] * PER_PAGE >= PAGE_LIMIT:
        nxt = None
    else:
        nxt = {"page": state["page"] + 1}
    return [r for r in map(parse_work, results) if r], nxt, total


def by_doi(client, doi: str, purpose: str, paper: str | None = None, strict: bool = False) -> dict | None:
    """The work with this DOI, or None. `strict`: a call that didn't answer raises Stopped (lit_http.answered)."""
    reply = client.call(SERVICE, f"{WORKS}/https://doi.org/{urllib.parse.quote(doi, safe='/')}", {"select": SELECT},
                        purpose=purpose, cost="single", paper=paper, count=lambda d: 1)
    if strict:
        answered(reply, SERVICE)
    return parse_work(reply.data) if reply.found and isinstance(reply.data, dict) else None


def by_id(client, value: str, purpose: str, paper: str | None = None, strict: bool = False) -> dict | None:
    """The work with this OpenAlex ID (W...) or PMID (pmid:...), or None. `strict`: a call that didn't answer raises
    Stopped (lit_http.answered)."""
    reply = client.call(SERVICE, f"{WORKS}/{urllib.parse.quote(value, safe=':')}", {"select": SELECT},
                        purpose=purpose, cost="single", paper=paper, count=lambda d: 1)
    if strict:
        answered(reply, SERVICE)
    return parse_work(reply.data) if reply.found and isinstance(reply.data, dict) else None


SEARCH_SYNTAX_RE = re.compile(r'[*?|!()"\[\]{}~^\\]')
LEADING_MINUS_RE = re.compile(r"(^|\s)-+")
OPERATOR_RE = re.compile(r"\b(AND|OR|NOT)\b")


def plain_search(text: str) -> str:
    """Text for OpenAlex's `search` as plain words (lit 0.7.2): the characters it can read as search syntax (* and,
    inside a word, ? as wildcards, | as OR, ! as NOT, parentheses, quotes, ~, and brackets, braces, ^ and a backslash,
    which mean nothing in a title) become spaces, a minus that opens a word goes, and AND, OR and NOT in capitals,
    which it reads as operators, go to lower case. Six of the first collection import's page 1 searches got an HTTP 400, each
    with an operator in capitals or nested parentheses beside a star or brackets; a stray | gets one too ("an empty OR
    operand"). Sent as plain words, all six were answered."""
    text = LEADING_MINUS_RE.sub(r"\1", SEARCH_SYNTAX_RE.sub(" ", text))
    return " ".join(OPERATOR_RE.sub(lambda m: m.group(1).lower(), text).split())


def search_title(client, text: str, purpose: str, n: int = 10, strict: bool = False,
                 paper: str | None = None) -> list[dict]:
    words = plain_search(text)[:300]
    if not words:                       # nothing left to search for: no call
        return []
    reply = client.call(SERVICE, WORKS, {"search": words, "select": SELECT, "per-page": str(n)},
                        purpose=purpose, cost="list", paper=paper, count=_count)
    if strict:
        answered(reply, SERVICE)
    if not reply.found or not isinstance(reply.data, dict):
        return []
    return [r for r in map(parse_work, reply.data.get("results") or []) if r]


def _batched(client, key: str, values: list[str], purpose: str) -> list[dict]:
    out = []
    for i in range(0, len(values), BATCH):
        reply = client.call(SERVICE, WORKS, {"filter": f"{key}:" + "|".join(values[i:i + BATCH]), "select": SELECT,
                                             "per-page": str(BATCH)}, purpose=purpose, cost="list", count=_count)
        if reply.found and isinstance(reply.data, dict):
            out += [r for r in map(parse_work, reply.data.get("results") or []) if r]
    return out


def by_ids(client, ids: list[str], purpose: str) -> list[dict]:
    return _batched(client, "openalex", ids, purpose)


def by_dois(client, dois: list[str], purpose: str) -> list[dict]:
    return _batched(client, "doi", [d for d in dois if "," not in d and "|" not in d], purpose)


# -- parsing --------------------------------------------------------------------------------------------------------
def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _str(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def clean_title(text) -> str:
    """A title without its HTML markup or entities, its spaces collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", _str(text))).split())


def _doi(v) -> str:
    return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", _str(v), flags=re.I).lower()


def parse_work(w) -> dict | None:
    """One OpenAlex work as a record (None without a string `id`). A field of an unexpected shape reads as empty;
    empty values are left out."""
    if not isinstance(w, dict) or not isinstance(w.get("id"), str) or not w["id"].strip():
        return None
    wid = w["id"].strip().rstrip("/").rsplit("/", 1)[-1]
    loc = _dict(w.get("primary_location"))
    doi = _doi(w.get("doi"))
    pmid = PMID_RE.search(_str(_dict(w.get("ids")).get("pmid")))
    year = w.get("publication_year")
    urls = [_str(_dict(x).get("landing_page_url")) for x in _list(w.get("locations"))]
    versions: list[str] = []
    arxiv = ""
    for u in urls:
        m = DOI_URL_RE.match(u)
        if m and m.group(1).lower() != doi and m.group(1).lower() not in versions:
            versions.append(m.group(1).lower())
        m = ARXIV_URL_RE.search(u)
        if m and not arxiv:
            arxiv = m.group(1)
    locs = [loc] + [_dict(x) for x in _list(w.get("locations"))]
    web = ("http://", "https://")
    pdf_urls = [u for u in dict.fromkeys(_str(x.get("pdf_url")) for x in locs) if u.startswith(web)]
    oa_landing = [u for u in dict.fromkeys(_str(x.get("landing_page_url")) for x in locs if x.get("is_oa") is True)
                  if u.startswith(web)]
    kind = _str(w.get("type"))
    fields = {
        "title": clean_title(w.get("title") or w.get("display_name")),
        "authors": [n for n in (_str(_dict(_dict(a).get("author")).get("display_name"))
                                for a in _list(w.get("authorships"))) if n and not placeholder(n)],
        "year": year if isinstance(year, int) and not isinstance(year, bool) else None,
        "venue": _str(_dict(loc.get("source")).get("display_name")),
        "type": TYPES.get(kind, "other"),
        "doi": doi,
        "language": _str(w.get("language")),
        "abstract": clean_abstract(inverted_to_text(w.get("abstract_inverted_index"))),
        "openalex": wid,
        "pmid": pmid.group(1) if pmid else "",
        "url": _str(loc.get("landing_page_url")),
        "is_retracted": w.get("is_retracted") is True,
        "version_dois": versions,
        "arxiv": arxiv,
        "preprint": kind == "preprint",
        "pdf_urls": pdf_urls,
        "oa_landing": oa_landing,
    }
    return {"source": SERVICE, "source_id": wid,
            "fields": {k: v for k, v in fields.items() if v not in (None, "", [], False)}}
