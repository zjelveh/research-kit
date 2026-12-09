"""The PubMed client (lit spec §5.1, §5.4): esearch then efetch pages, efetch by PMID, XML parsing."""
import xml.etree.ElementTree as ET

import pytest

import lit_paths
import lit_pubmed
from lit_fake import make_run, ok, pubmed_set, xml
from lit_http import Client
from lit_store import Store

LONG = "Widgets were counted in invented small towns over ten years, and the counts rose in each of them."


@pytest.fixture
def client(tmp_path):
    with Store.open(make_run(tmp_path), "search") as s:
        yield Client(s, lit_paths.settings())


def test_parse_article():
    root = ET.fromstring(pubmed_set(("77", "Widgets in <i>Towns</i>", [("Jane", "Doe")], 2019, "10.1/AB", LONG)))
    rec = lit_pubmed.parse_article(root.find("PubmedArticle"))
    assert (rec["source"], rec["source_id"]) == ("pubmed", "77")
    assert rec["fields"] == {"title": "Widgets in Towns", "authors": ["Jane Doe"], "year": 2019,
                             "venue": "Town Health", "type": "article", "doi": "10.1/ab", "language": "en",
                             "abstract": f"BACKGROUND: {LONG}", "pmid": "77",
                             "url": "https://pubmed.ncbi.nlm.nih.gov/77/"}


def test_a_page_is_an_esearch_then_an_efetch(client, net):
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez/eutils/esearch.fcgi",
            ok({"esearchresult": {"count": "2", "idlist": ["77", "78"]}}))
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez/eutils/efetch.fcgi",
            xml(pubmed_set(("77", "A", [("Jane", "Doe")], 2019, "10.1/a", LONG),
                           ("78", "B", [("Rob", "Roe")], 2020, "10.1/b", LONG))))
    strand = {"id": "s4", "source": "pubmed", "query": "widgets[tiab]", "filters": {"mindate": "2015"}, "cap": None}
    recs, nxt, total = lit_pubmed.fetch_page(client, strand, None)
    assert [r["source_id"] for r in recs] == ["77", "78"] and nxt is None and total == 2
    assert net.requests[0]["params"]["term"] == "widgets[tiab]" and net.requests[0]["params"]["mindate"] == "2015"
    assert net.requests[1]["params"]["id"] == "77,78"
    assert {c["purpose"] for c in client.store.calls()} == {"s4"}


def test_paging_stops_at_pubmeds_limit_and_status_says_so(tmp_path, net):
    import lit_cli
    run = make_run(tmp_path, '[[strand]]\nid = "p1"\nsource = "pubmed"\nquery = "widgets"\n')

    def esearch(req):
        start, n = int(req["params"]["retstart"]), int(req["params"]["retmax"])
        return ok({"esearchresult": {"count": "25000", "idlist": [str(100000 + start + i) for i in range(n)]}})

    def efetch(req):
        pmid = req["params"]["id"].split(",")[0]
        return xml(pubmed_set((pmid, f"Widget study {pmid}", [("Jane", "Doe")], 2019, "", LONG)))
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez/eutils/esearch.fcgi", esearch)
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez/eutils/efetch.fcgi", efetch)
    assert lit_cli.main(["search", str(run)]) == 0
    pages = [r["params"] for r in net.requests if r["path"].endswith("esearch.fcgi")]
    assert len(pages) == 50 and (pages[-1]["retstart"], pages[-1]["retmax"]) == ("9800", "199")
    assert all(int(p["retstart"]) + int(p["retmax"]) <= 9999 for p in pages)
    assert ("- p1 (pubmed): done, 100 records, 150 requests; stopped at PubMed's limit of 9,999 results "
            "(25,000 reported), not at the end of the results") in (run / "status.md").read_text().splitlines()


def test_an_esearch_error_is_a_failed_page_not_the_end(tmp_path, net):
    import lit_cli
    run = make_run(tmp_path, '[[strand]]\nid = "p1"\nsource = "pubmed"\nquery = "widgets"\n')
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez/eutils/esearch.fcgi",
            ok({"esearchresult": {"ERROR": "Search Backend failed: an invented failure", "count": "0", "idlist": []}}))
    for _ in range(2):                                     # never saved, so asked again
        assert lit_cli.main(["search", str(run)]) == 2
    with Store.open(run, "status") as store:
        (entry,) = store.queue()
        assert "Search Backend failed" in entry["reason"] and entry["attempts"] == 2
    assert len(net.requests) == 2 and not (run / "responses").exists()
