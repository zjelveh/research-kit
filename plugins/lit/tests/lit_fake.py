"""lit's test helpers: a replayed network (lit_http.transport replaced), answer builders, invented records for each
source, and run folders. Every name, title and DOI here is invented."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import lit_plan
from lit_http import Raw

PLAN = '''# Invented search

```toml
[settings]
{settings}
{strands}
```
'''
STRANDS = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets in towns"
cap = 1000
'''


def ok(data, headers=None) -> Raw:
    return Raw(200, json.dumps(data).encode(), {"content-type": "application/json", **(headers or {})})


def status(code, body="", headers=None) -> Raw:
    return Raw(code, body.encode(), dict(headers or {}))


def html(text, code=200) -> Raw:
    return Raw(code, text.encode(), {"content-type": "text/html"})


def xml(text) -> Raw:
    return Raw(200, text.encode(), {"content-type": "application/xml"})


class FakeNet:
    """Answers by host and path prefix: the first route that matches (and whose `when` accepts the request). A list
    of answers is served in order and repeats its last; an answer may be a function of the request. Records every
    request, and every wait instead of sleeping."""

    def __init__(self):
        self.routes, self.requests, self.sleeps = [], [], []

    def add(self, host, path="", answer=None, when=None):
        self.routes.append((host, path, when, answer if isinstance(answer, list) else [answer]))
        return self

    def __call__(self, method, url, headers, body=None):
        u = urlsplit(url)
        req = {"method": method, "url": url, "host": u.hostname, "path": u.path, "params": dict(parse_qsl(u.query)),
               "headers": dict(headers), "body": json.loads(body) if body else None}
        self.requests.append(req)
        for host, path, when, answers in self.routes:
            if u.hostname == host and u.path.startswith(path) and (when is None or when(req)):
                answer = answers.pop(0) if len(answers) > 1 else answers[0]
                return answer(req) if callable(answer) else answer
        return status(404)

    def count(self, host=None):
        return sum(1 for r in self.requests if host is None or r["host"] == host)


def make_run(tmp_path, strands=STRANDS, settings="", known=None, selected=None) -> Path:
    """A run folder made by lit init, with an invented plan."""
    run = tmp_path / "run"
    lit_plan.init_run(run)
    (run / "plan.md").write_text(PLAN.replace("{settings}", settings).replace("{strands}", strands))
    if known is not None:
        (run / "known.csv").write_text(known)
    if selected is not None:
        (run / "selected.txt").write_text(selected)
    return run


def inverted(text) -> dict:
    """An abstract as OpenAlex's abstract_inverted_index."""
    out: dict = {}
    for i, w in enumerate(text.split()):
        out.setdefault(w, []).append(i)
    return out


def oa_work(n, title, authors=("Jane Doe",), year=2019, doi=None, **extra) -> dict:
    """An invented OpenAlex work, as the API returns it."""
    w = {"id": f"https://openalex.org/W{n}", "doi": f"https://doi.org/{doi}" if doi else None, "title": title,
         "display_name": title, "publication_year": year, "type": "article", "language": "en",
         "authorships": [{"author": {"display_name": a}} for a in authors],
         "primary_location": {"source": {"display_name": "Town Studies"}, "landing_page_url": f"https://example.org/w{n}"},
         "locations": [], "ids": {}, "abstract_inverted_index": None, "is_retracted": False}
    w.update(extra)
    return w


def cr_item(doi, title, authors=(("Jane", "Doe"),), year=2019, kind="journal-article", **extra) -> dict:
    """An invented Crossref work item."""
    it = {"DOI": doi, "title": [title], "author": [{"given": g, "family": f} for g, f in authors],
          "issued": {"date-parts": [[year]]}, "container-title": ["Town Studies"], "type": kind,
          "URL": f"https://doi.org/{doi}"}
    it.update(extra)
    return it


def s2_paper(pid, title, authors=("Jane Doe",), year=2019, doi=None, **extra) -> dict:
    """An invented Semantic Scholar paper."""
    p = {"paperId": pid, "title": title, "authors": [{"name": a} for a in authors], "year": year,
         "venue": "Town Studies", "externalIds": {"DOI": doi} if doi else {}, "publicationTypes": ["JournalArticle"],
         "abstract": None, "url": f"https://example.org/{pid}"}
    p.update(extra)
    return p


def pubmed_set(*articles) -> str:
    """An invented efetch answer: articles as (pmid, title, [(fore, last)], year, doi, abstract)."""
    cit = "Med" + "lineCitation"                    # built from parts, like lit_pubmed.CITATION (plan, Task 20)
    out = []
    for pmid, title, authors, year, doi, abstract in articles:
        names = "".join(f"<Author><LastName>{last}</LastName><ForeName>{fore}</ForeName></Author>"
                        for fore, last in authors)
        out.append(
            f"<PubmedArticle><{cit}><PMID>{pmid}</PMID><Article><Journal><JournalIssue><PubDate>"
            f"<Year>{year}</Year></PubDate></JournalIssue><Title>Town Health</Title></Journal>"
            f"<ArticleTitle>{title}</ArticleTitle><Abstract><AbstractText Label=\"BACKGROUND\">{abstract}"
            f"</AbstractText></Abstract><AuthorList>{names}</AuthorList><Language>eng</Language>"
            f"<PublicationTypeList><PublicationType>Journal Article</PublicationType></PublicationTypeList>"
            f"</Article></{cit}><PubmedData><ArticleIdList><ArticleId IdType=\"doi\">{doi}</ArticleId>"
            f"</ArticleIdList></PubmedData></PubmedArticle>")
    return '<?xml version="1.0"?><PubmedArticleSet>' + "".join(out) + "</PubmedArticleSet>"


def arxiv_feed(*entries, total=None) -> str:
    """An invented arXiv Atom feed: entries as (id, title, [authors], year, published DOI or None, summary)."""
    body = "".join(
        f"<entry><id>http://arxiv.org/abs/{aid}v2</id><title>{title}</title>"
        f"<published>{year}-03-01T00:00:00Z</published><summary>{summary}</summary>"
        + "".join(f"<author><name>{a}</name></author>" for a in authors)
        + (f"<arxiv:doi>{doi}</arxiv:doi>" if doi else "") + "</entry>"
        for aid, title, authors, year, doi, summary in entries)
    return ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom" '
            'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
            f"<opensearch:totalResults>{total if total is not None else len(entries)}</opensearch:totalResults>"
            f"{body}</feed>")
