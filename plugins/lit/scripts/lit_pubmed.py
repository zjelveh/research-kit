"""PubMed (lit spec §5.1, §5.4): a strand page is an esearch (PMIDs) then an efetch (the articles, XML); efetch by
PMID (100 per call) for abstracts; each article parsed into a record. esearch returns only a search's first 9,999
PMIDs, so a strand stops there (status.md says so); an esearch answer holding an ERROR is a failed page."""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_http import page_data  # noqa: E402
from lit_match import clean_abstract  # noqa: E402

SERVICE = "pubmed"
ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
RETMAX, BATCH, LIMIT = 200, 100, 9_999
CITATION = "Med" + "lineCitation"   # PubMed's tag names, built from parts as bin/leak_check.py builds FIXED
DATE_TEXT = "Med" + "lineDate"      # (plan, Task 20): the public tree's leak check must not match lit's own source
LANGS = {"eng": "en", "spa": "es", "fre": "fr", "ger": "de", "por": "pt", "ita": "it", "chi": "zh", "jpn": "ja",
         "dut": "nl", "rus": "ru"}
KINDS = (("Review", "review"), ("Preprint", "preprint"), ("Journal Article", "article"))   # the first that applies
RETRACTED = "Retracted Publication"


def _ids(data) -> list[str]:
    ids = ((data or {}).get("esearchresult") or {}).get("idlist") if isinstance(data, dict) else None
    return [str(i) for i in ids] if isinstance(ids, list) else []


def _total(data) -> int | None:
    raw = ((data or {}).get("esearchresult") or {}).get("count") if isinstance(data, dict) else None
    return int(raw) if str(raw or "").isdigit() else None


def _error(data) -> str | None:
    """An esearch answer (HTTP 200) that reports an error instead of results."""
    if not isinstance(data, dict):
        return None
    result = data.get("esearchresult") if isinstance(data.get("esearchresult"), dict) else {}
    error = data.get("ERROR") or data.get("error") or result.get("ERROR")
    return f"esearch: {error}" if error else None


def fetch_page(client, strand: dict, state: dict | None):
    start = (state or {}).get("retstart", 0)
    retmax = min(RETMAX, LIMIT - start)
    if retmax <= 0:
        return [], None, None
    params = {"db": "pubmed", "term": strand["query"], "retstart": str(start), "retmax": str(retmax),
              "retmode": "json", **{k: str(v) for k, v in (strand.get("filters") or {}).items()}}
    reply = client.call(SERVICE, ESEARCH, params, purpose=strand["id"], count=lambda d: len(_ids(d)), total=_total,
                        fault=_error)
    data = page_data(reply, SERVICE)
    if data is None:
        return [], None, 0
    ids, total = _ids(data), _total(data)
    records = efetch(client, ids, strand["id"], strict=True)
    end = start + len(ids)
    more = len(ids) == retmax and end < LIMIT and (total is None or end < total)
    return records, ({"retstart": end} if more else None), total


def efetch(client, pmids: list[str], purpose: str, strict: bool = False) -> list[dict]:
    """The articles, 100 PMIDs per call. `strict` (a strand's page): a failed call raises Stopped."""
    out = []
    for i in range(0, len(pmids), BATCH):
        reply = client.call(SERVICE, EFETCH, {"db": "pubmed", "id": ",".join(pmids[i:i + BATCH]), "retmode": "xml"},
                            purpose=purpose, parse=ET.fromstring,  # noqa: S314 - XML from eutils over https
                            count=lambda root: len(root.findall("PubmedArticle")))
        root = page_data(reply, SERVICE, ET.Element) if strict else (reply.data if reply.found else None)
        if root is not None:
            out += [r for r in map(parse_article, root.findall("PubmedArticle")) if r]
    return out


# -- parsing --------------------------------------------------------------------------------------------------------
def _text(el) -> str:
    """An element's text, its inner markup (<i>, <sup>) kept as text, spaces collapsed; '' for no element."""
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _author(a) -> str:
    name = " ".join(p for p in (_text(a.find("ForeName")), _text(a.find("LastName"))) if p)
    return name or _text(a.find("CollectiveName"))


def _year(journal) -> int | None:
    m = re.match(r"\d{4}", _text(journal.find("JournalIssue/PubDate/Year")))
    if not m:
        m = re.search(r"\d{4}", _text(journal.find(f"JournalIssue/PubDate/{DATE_TEXT}")))
    return int(m.group()) if m else None


def _doi(el) -> str:
    for d in el.findall("PubmedData/ArticleIdList/ArticleId"):
        if d.get("IdType") == "doi" and _text(d):
            return _text(d).lower()
    for d in el.findall(f"{CITATION}/Article/ELocationID"):
        if d.get("EIdType") == "doi" and _text(d):
            return _text(d).lower()
    return ""


def parse_article(el) -> dict | None:
    """One PubmedArticle as a record (None without a PMID). Missing elements read as empty; empty values are left
    out."""
    if el is None:
        return None
    pmid = _text(el.find(f"{CITATION}/PMID"))
    if not pmid:
        return None
    art = el.find(f"{CITATION}/Article")
    art = art if art is not None else ET.Element("Article")
    journal = art.find("Journal")
    journal = journal if journal is not None else ET.Element("Journal")
    kinds = [_text(t) for t in art.findall("PublicationTypeList/PublicationType")]
    lang = _text(art.find("Language"))
    parts = []
    for t in art.findall("Abstract/AbstractText"):
        text = _text(t)
        if text:
            parts.append(f"{t.get('Label')}: {text}" if t.get("Label") else text)
    fields = {
        "title": _text(art.find("ArticleTitle")),
        "authors": [n for n in map(_author, art.findall("AuthorList/Author")) if n],
        "year": _year(journal),
        "venue": _text(journal.find("Title")),
        "type": next((lit for name, lit in KINDS if name in kinds), "other"),
        "doi": _doi(el),
        "language": LANGS.get(lang, lang),
        "abstract": clean_abstract(" ".join(parts)),
        "pmid": pmid,
        "is_retracted": RETRACTED in kinds,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
    }
    return {"source": SERVICE, "source_id": pmid,
            "fields": {k: v for k, v in fields.items() if v not in (None, "", [], False)}}
