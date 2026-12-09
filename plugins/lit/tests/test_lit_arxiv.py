"""The arXiv client (lit spec §5.1, §5.4): Atom parsing with arxiv:doi, and strand pages."""
import xml.etree.ElementTree as ET

import pytest

import lit_arxiv
import lit_paths
from lit_fake import arxiv_feed, make_run, xml
from lit_http import Client
from lit_store import Store

LONG = "  An invented preprint about widgets, with a summary long enough\n to be kept as its abstract here.  "


def test_parse_entry():
    root = ET.fromstring(arxiv_feed(("2101.00007", "Widgets  in\n Towns", ["Jane Doe"], 2021, "10.5555/PUB.7", LONG)))
    rec = lit_arxiv.parse_entry(root.find("{http://www.w3.org/2005/Atom}entry"))
    assert (rec["source"], rec["source_id"]) == ("arxiv", "2101.00007")
    assert rec["fields"] == {"title": "Widgets in Towns", "authors": ["Jane Doe"], "year": 2021, "venue": "arXiv",
                             "type": "preprint", "preprint": True, "arxiv": "2101.00007",
                             "version_dois": ["10.5555/pub.7"], "abstract": " ".join(LONG.split()),
                             "url": "http://arxiv.org/abs/2101.00007v2"}


def test_pages(tmp_path, net):
    net.add("export.arxiv.org", "/api/query",
            lambda req: xml(arxiv_feed(*[(f"2101.{i:05d}", f"T{i}", ["A B"], 2021, None, LONG) for i in range(100)],
                                       total=150)))
    with Store.open(make_run(tmp_path), "search") as s:
        c = Client(s, lit_paths.settings())
        strand = {"id": "s5", "source": "arxiv", "query": "widgets towns", "filters": {"cat": "cs.CL"}, "cap": None}
        recs, nxt, total = lit_arxiv.fetch_page(c, strand, None)
        assert len(recs) == 100 and nxt == {"start": 100} and total == 150
        p = net.requests[0]["params"]
        assert p["search_query"] == "all:widgets AND all:towns AND cat:cs.CL" and p["max_results"] == "100"
        strand["query"] = "ti:widgets AND abs:towns"
        lit_arxiv.fetch_page(c, strand, {"start": 100})
        assert net.requests[-1]["params"]["search_query"] == "ti:widgets AND abs:towns AND cat:cs.CL"
        assert any(2.5 < w <= 3.0 for w in net.sleeps)                      # one call per 3 s


def test_an_empty_page_before_the_end_is_a_failed_page(tmp_path, net):
    import lit_http
    net.add("export.arxiv.org", "/api/query", lambda req: xml(arxiv_feed(total=250)))
    with Store.open(make_run(tmp_path), "search") as s:
        c = Client(s, lit_paths.settings())
        strand = {"id": "s5", "source": "arxiv", "query": "widgets", "filters": {}, "cap": None}
        with pytest.raises(lit_http.Stopped, match="an empty page before the end of the results"):
            lit_arxiv.fetch_page(c, strand, {"start": 100})
        assert lit_arxiv.fetch_page(c, strand, {"start": 300}) == ([], None, 0)     # past the end: the end
        with pytest.raises(lit_http.Stopped):
            lit_arxiv.fetch_page(c, strand, {"start": 100})                         # never saved: asked again
    assert len(net.requests) == 3
