"""The Semantic Scholar client (lit spec §5.1, §5.4): parsing, pages to 1,000, the key's pace, batches."""
import pytest

import lit_paths
import lit_s2
from lit_fake import make_run, ok, s2_paper
from lit_http import Client
from lit_store import Store


@pytest.fixture
def store(tmp_path):
    with Store.open(make_run(tmp_path), "search") as s:
        yield s


def test_parse_paper():
    rec = lit_s2.parse_paper(s2_paper("p1", "Widgets", ["Jane Doe"], 2020, "10.1/AB", externalIds={
        "DOI": "10.1/AB", "PubMed": "77", "ArXiv": "2101.00001"}, publicationTypes=["Review"], abstract="x" * 90))
    assert (rec["source"], rec["source_id"]) == ("s2", "p1")
    assert rec["fields"] == {"title": "Widgets", "authors": ["Jane Doe"], "year": 2020, "venue": "Town Studies",
                             "type": "review", "doi": "10.1/ab", "pmid": "77", "arxiv": "2101.00001", "s2": "p1",
                             "abstract": "x" * 90, "url": "https://example.org/p1"}
    assert lit_s2.parse_paper(None) is None


def test_search_stops_at_one_thousand(store, net):
    net.add("api.semanticscholar.org", "/graph/v1/paper/search",
            lambda req: ok({"total": 5000, "next": int(req["params"]["offset"]) + int(req["params"]["limit"]),
                            "data": [s2_paper(f"p{i}", f"T{i}") for i in range(int(req["params"]["limit"]))]}))
    c = Client(store, lit_paths.settings())
    strand = {"id": "s3", "source": "s2", "query": "widgets", "filters": {"year": "2015-"}, "cap": None}
    recs, nxt, total = lit_s2.fetch_page(c, strand, None)
    assert len(recs) == 100 and nxt == {"offset": 100} and total == 5000
    assert net.requests[0]["params"]["year"] == "2015-" and net.requests[0]["params"]["fields"] == lit_s2.FIELDS
    _, nxt, _ = lit_s2.fetch_page(c, strand, {"offset": 950})
    assert net.requests[-1]["params"]["limit"] == "50" and nxt is None


def test_a_key_is_sent_as_a_header_and_paces_at_1_1_seconds(store, net, monkeypatch):
    monkeypatch.setenv("S2_API_KEY", "s2-secret-key")
    net.add("api.semanticscholar.org", "/graph", ok({"total": 0, "data": []}))
    c = Client(store, lit_paths.settings())
    for q in ("a", "b"):
        lit_s2.fetch_page(c, {"id": "s3", "source": "s2", "query": q, "filters": {}, "cap": None}, None)
    assert net.requests[0]["headers"]["x-api-key"] == "s2-secret-key"
    assert any(0.6 < w <= 1.1 for w in net.sleeps) and not any(w > 1.1 for w in net.sleeps)


def test_batch_posts_ids_100_at_a_time(store, net):
    net.add("api.semanticscholar.org", "/graph/v1/paper/batch",
            lambda req: ok([s2_paper("p1", "Found", doi="10.1/a") if i == "DOI:10.1/a" else None
                            for i in req["body"]["ids"]]))
    recs = lit_s2.batch(Client(store, lit_paths.settings()), ["DOI:10.1/a"] + [f"PMID:{i}" for i in range(150)],
                        "abstracts")
    assert [r["source_id"] for r in recs] == ["p1"]
    assert [r["method"] for r in net.requests] == ["POST", "POST"] and len(net.requests[0]["body"]["ids"]) == 100


def test_fetch_asks_for_open_access_pdfs(store, net):
    net.add("api.semanticscholar.org", "/graph/v1/paper/batch",
            ok([s2_paper("p1", "Widgets", openAccessPdf={"url": "https://s2.example.org/p1.pdf", "status": "GREEN"})]))
    (r,) = lit_s2.batch(Client(store, lit_paths.settings()), ["DOI:10.1/a"], "fetch", fields=lit_s2.FETCH_FIELDS)
    assert r["fields"]["oa_pdf"] == "https://s2.example.org/p1.pdf"
    assert net.requests[0]["params"]["fields"] == lit_s2.FIELDS + ",openAccessPdf"
