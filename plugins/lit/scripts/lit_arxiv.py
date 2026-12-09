"""arXiv (lit spec §5.1, §5.4): strand pages from the Atom API; each entry a preprint record whose arxiv:doi (the
published version's DOI) is a version link."""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_http import page_data  # noqa: E402
from lit_match import clean_abstract  # noqa: E402

SERVICE = "arxiv"
API = "https://export.arxiv.org/api/query"
PER_PAGE = 100
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom",
      "os": "http://a9.com/-/spec/opensearch/1.1/"}
VERSION_RE = re.compile(r"v\d+$")


def search_query(strand: dict) -> str:
    """A query with a `:` is arXiv syntax, sent as written; otherwise its words, each as all:<word>, joined by AND.
    filters add `AND <key>:<value>` (cat = "cs.CL")."""
    q = strand["query"]
    q = q if ":" in q else " AND ".join(f"all:{w}" for w in q.split())
    return " AND ".join([q, *(f"{k}:{v}" for k, v in (strand.get("filters") or {}).items())])


def _total(root) -> int | None:
    raw = (root.findtext("os:totalResults", default="", namespaces=NS) or "").strip()
    return int(raw) if raw.isdigit() else None


def fetch_page(client, strand: dict, state: dict | None):
    """(records, next state or None, total). An empty page while `start` is below the reported total is a failed
    page (Stopped), never saved, not the end: arXiv sometimes answers a page with no entries."""
    start = (state or {}).get("start", 0)
    params = {"search_query": search_query(strand), "start": str(start), "max_results": str(PER_PAGE),
              "sortBy": "relevance"}

    def empty_early(root):
        total = _total(root)
        return "an empty page before the end of the results" \
            if not root.findall("a:entry", NS) and total is not None and start < total else None
    reply = client.call(SERVICE, API, params, purpose=strand["id"],
                        parse=ET.fromstring,  # noqa: S314 - a feed from export.arxiv.org over https
                        count=lambda root: len(root.findall("a:entry", NS)), fault=empty_early)
    root = page_data(reply, SERVICE, ET.Element)
    if root is None:
        return [], None, 0
    entries = root.findall("a:entry", NS)
    total = _total(root)
    more = len(entries) == PER_PAGE and (total is None or start + PER_PAGE < total)
    return [r for r in map(parse_entry, entries) if r], ({"start": start + PER_PAGE} if more else None), total


# -- parsing --------------------------------------------------------------------------------------------------------
def _text(e, path: str) -> str:
    return " ".join((e.findtext(path, default="", namespaces=NS) or "").split())


def parse_entry(e) -> dict | None:
    """One Atom entry as a record: None without an id or a title, or with the title `Error` (arXiv's answer to a
    query it can't read). Empty values are left out."""
    if e is None:
        return None
    url, title = _text(e, "a:id"), _text(e, "a:title")
    aid = VERSION_RE.sub("", url.split("/abs/", 1)[1]) if "/abs/" in url else ""
    if not aid or not title or title == "Error":
        return None
    published = _text(e, "a:published")
    doi = _text(e, "arxiv:doi").lower()
    fields = {
        "title": title,
        "authors": [n for n in (" ".join((a.text or "").split()) for a in e.findall("a:author/a:name", NS)) if n],
        "year": int(published[:4]) if published[:4].isdigit() else None,
        "venue": "arXiv",
        "type": "preprint",
        "preprint": True,
        "arxiv": aid,
        "version_dois": [doi] if doi else [],
        "abstract": clean_abstract(_text(e, "a:summary")),
        "url": url,
    }
    return {"source": SERVICE, "source_id": aid,
            "fields": {k: v for k, v in fields.items() if v not in (None, "", [])}}
