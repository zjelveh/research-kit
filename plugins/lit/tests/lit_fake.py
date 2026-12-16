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

    PUBLIC = "93.184.215.14"            # any public address: nothing connects to it

    def __init__(self):
        self.routes, self.requests, self.sleeps = [], [], []
        self.addresses: dict[str, list[str]] = {}      # host -> what resolve() answers (default: PUBLIC)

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

    def hop(self, url, addresses, headers, deadline, body):
        """lit_download.hop, replaced: one request, answered as transport's are, with the addresses it was given; a
        2xx answer's body fed to `body` in chunks, as the real one is, until it wants no more."""
        raw = self("GET", url, headers)
        self.requests[-1]["addresses"] = list(addresses)
        if 200 <= raw.status < 300:
            for i in range(0, len(raw.body), 65536):
                if not body.feed(raw.body[i:i + 65536]):
                    break
        body.close()
        return Raw(raw.status, b"", raw.headers, raw.error)

    def resolve(self, host):
        return self.addresses.get(host, [self.PUBLIC])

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


def _pdf_text(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf(streams: list[str], encoding: str = "") -> bytes:
    """A minimal PDF, one page per content stream, in Helvetica (Latin-1)."""
    n = len(streams)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [" + " ".join(f"{4 + 2 * i} 0 R" for i in range(n)) + f"] /Count {n} >>",
            f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica {encoding}>>"]
    for i, stream in enumerate(streams):
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for k, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{k} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


def pdf_bytes(*pages) -> bytes:
    """A minimal PDF in plain ASCII, one page per list of lines, with a text layer pdftotext reads (Helvetica).
    pdf_bytes([]) is a page without text: a scan, as the identity check sees it."""
    return _pdf(["BT /F1 11 Tf 14 TL 72 720 Td " + " ".join(f"({_pdf_text(t)}) Tj T*" for t in lines) + " ET"
                 for lines in pages])


GLYPHS = {"\ufb01": "\x01", "\ufb02": "\x02", "\u2019": "\x03", "\u201c": "\x04", "\u201d": "\x05", "\u2212": "\x06"}


def placed_pdf(*pages) -> bytes:
    """A PDF laid out by hand: each page is a list of (x, y, text) or (x, y, text, size), the lines of a column 12
    apart. Ligatures (fi, fl), curly quotes, a minus sign and Latin-1's letters are glyphs of their own, as a
    publisher's PDF has them."""
    def stream(page):
        def line(x, y, text, size=10):
            for char, code in GLYPHS.items():
                text = text.replace(char, code)
            return f"BT /F1 {size} Tf {x} {y} Td ({_pdf_text(text)}) Tj ET"
        return "\n".join(line(*item) for item in page)
    return _pdf([stream(p) for p in pages], "/Encoding << /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences "
                "[1 /fi /fl /quoteright /quotedblleft /quotedblright /minus] >> ")


def column(lines, x=60, top=700) -> list[tuple]:
    """Lines set one under another, from `top` down."""
    return [(x, top - 12 * n, line) for n, line in enumerate(lines)]


FILLER = ["This invented text fills a page with plain sentences about nothing in particular at all.",
          "It runs to three pages so that its text layer is long enough to read as text, not as a scan.",
          "Every name, number and place in it was made up for the tests of a reading tool."]


def paper_pdf(title: str, author: str = "Jane Doe", doi: str | None = None, page2: tuple = ()) -> bytes:
    """An invented paper: its title, author and DOI (when given) on page 1, filler after."""
    first = [title, author, *([f"doi:{doi}"] if doi else []), *FILLER]
    return pdf_bytes(first, [*page2, *FILLER], FILLER)


def pdf(data: bytes, code: int = 200, headers=None) -> Raw:
    return Raw(code, data, {"content-type": "application/pdf", **(headers or {})})


def stop_at(monkeypatch, owner, name, when=lambda *a, **k: True):
    """`owner.name` raises KeyboardInterrupt (a person's Ctrl-C, or a crash) whenever `when` holds; returns a function
    that puts the real one back (monkeypatch.undo would also undo the `net` fixture)."""
    real = getattr(owner, name)

    def stop(*a, **k):
        if when(*a, **k):
            raise KeyboardInterrupt
        return real(*a, **k)
    monkeypatch.setattr(owner, name, stop)
    return lambda: monkeypatch.setattr(owner, name, real)
