"""The OpenAlex client (lit spec §5.1, §5.3, §5.4): parsing, strand pages, by DOI, by ids."""
import pytest

import lit_openalex
import lit_paths
from lit_fake import inverted, make_run, oa_work, ok, status
from lit_http import Client, Stopped
from lit_store import Store

LONG = "Widgets grow in small towns, and this invented abstract is long enough to keep for the record."


@pytest.fixture
def client(tmp_path):
    with Store.open(make_run(tmp_path), "search") as s:
        yield Client(s, lit_paths.settings())


def test_parse_work_reads_every_field():
    w = oa_work(7, "Widgets <i>in</i> Towns", ["Jane Doe", "Editors"], 2019, "10.1234/AB.7", type="preprint",
                is_retracted=True, ids={"pmid": "https://pubmed.ncbi.nlm.nih.gov/123456"},
                abstract_inverted_index=inverted(LONG),
                locations=[{"landing_page_url": "https://doi.org/10.1234/ab.7"},
                           {"landing_page_url": "https://doi.org/10.5555/PUB.7"},
                           {"landing_page_url": "https://arxiv.org/abs/2101.00007v2"}])
    rec = lit_openalex.parse_work(w)
    assert (rec["source"], rec["source_id"]) == ("openalex", "W7")
    assert rec["fields"] == {
        "title": "Widgets in Towns", "authors": ["Jane Doe"], "year": 2019, "venue": "Town Studies",
        "type": "preprint", "doi": "10.1234/ab.7", "language": "en", "abstract": LONG, "openalex": "W7",
        "pmid": "123456", "url": "https://example.org/w7", "is_retracted": True, "version_dois": ["10.5555/pub.7"],
        "arxiv": "2101.00007", "preprint": True}
    assert lit_openalex.parse_work({"title": "no id"}) is None
    assert lit_openalex.parse_work(oa_work(8, "T", type="paratext"))["fields"]["type"] == "other"


def page(start, k, total, cursor=None):
    meta = {"count": total, **({"next_cursor": cursor} if cursor else {})}
    return ok({"meta": meta, "results": [oa_work(start + i, f"Invented widget study {start + i}") for i in range(k)]})


def test_pages_until_a_short_page(client, net):
    net.add("api.openalex.org", "/works",
            lambda req: page(int(req["params"]["page"]) * 1000, 200 if req["params"]["page"] == "1" else 5, 205))
    strand = {"id": "s1", "source": "openalex", "query": "widgets, towns", "filters": {"type": "article"},
              "cap": None, "field": None}
    recs, nxt, total = lit_openalex.fetch_page(client, strand, None)
    assert len(recs) == 200 and nxt == {"page": 2} and total == 205
    p = net.requests[0]["params"]
    assert p["filter"] == "title_and_abstract.search:widgets towns,type:article" and p["per-page"] == "200"
    recs, nxt, _ = lit_openalex.fetch_page(client, strand, nxt)
    assert len(recs) == 5 and nxt is None
    assert [c["count"] for c in client.store.calls()] == [200, 5]


def test_past_ten_thousand_results_it_pages_by_cursor(client, net):
    net.add("api.openalex.org", "/works", lambda req: page(0, 200, 25000, "c2"))
    strand = {"id": "s1", "source": "openalex", "query": "w", "filters": {}, "cap": None, "field": "fulltext"}
    _, nxt, _ = lit_openalex.fetch_page(client, strand, None)
    assert nxt == {"cursor": "*"} and net.requests[0]["params"]["filter"] == "fulltext.search:w"
    _, nxt, _ = lit_openalex.fetch_page(client, strand, nxt)
    assert nxt == {"cursor": "c2"} and net.requests[-1]["params"]["cursor"] == "*"
    strand["cap"] = 500                                                 # a cap under 10,000: plain pages
    assert lit_openalex.fetch_page(client, strand, {"page": 1})[1] == {"page": 2}


def test_a_failed_page_stops_the_strand_and_an_empty_one_ends_it(client, net):
    net.add("api.openalex.org", "/works", [status(400), ok({"meta": {"count": 0}, "results": []})])
    strand = {"id": "s1", "source": "openalex", "query": "widgets", "filters": {}, "cap": None, "field": None}
    with pytest.raises(Stopped, match="error"):
        lit_openalex.fetch_page(client, strand, None)
    strand["query"] = "gizmos"
    assert lit_openalex.fetch_page(client, strand, None) == ([], None, 0)


def test_by_doi_and_a_404(client, net):
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/a.1", ok(oa_work(1, "A Paper", doi="10.1234/a.1")))
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/none", status(404))
    assert lit_openalex.by_doi(client, "10.1234/a.1", "verify")["fields"]["doi"] == "10.1234/a.1"
    assert lit_openalex.by_doi(client, "10.1234/none", "verify") is None


def test_by_id_asks_for_a_work_by_its_id_or_pmid(client, net):
    net.add("api.openalex.org", "/works/W9001", ok(oa_work(9001, "A Paper")))
    net.add("api.openalex.org", "/works/pmid:77", ok(oa_work(9077, "Another Paper")))
    net.add("api.openalex.org", "/works/W400", status(400))
    assert lit_openalex.by_id(client, "W9001", "apply")["source_id"] == "W9001"
    assert lit_openalex.by_id(client, "pmid:77", "apply", paper="abc")["source_id"] == "W9077"
    assert [r["path"] for r in net.requests] == ["/works/W9001", "/works/pmid:77"]
    assert all(r["params"]["select"] == lit_openalex.SELECT for r in net.requests)
    assert lit_openalex.by_id(client, "W400", "apply") is None
    with pytest.raises(Stopped, match="error"):
        lit_openalex.by_id(client, "W400", "apply", strict=True)


def test_search_title_and_by_ids_in_batches_of_100(client, net):
    net.add("api.openalex.org", "/works", lambda req: ok({"results": [oa_work(1, "A Paper")]}))
    assert [r["source_id"] for r in lit_openalex.search_title(client, "A paper, revisited", "verify")] == ["W1"]
    assert net.requests[-1]["params"]["search"] == "A paper, revisited"
    lit_openalex.by_ids(client, [f"W{i}" for i in range(250)], "abstracts")
    filters = [r["params"]["filter"] for r in net.requests if r["params"].get("filter", "").startswith("openalex:")]
    assert len(filters) == 3 and filters[0].count("|") == 99
    lit_openalex.by_dois(client, ["10.1/a", "10.1/b,c"], "abstracts")
    assert net.requests[-1]["params"]["filter"] == "doi:10.1/a"            # a DOI with a comma can't be filtered


def test_parse_work_keeps_pdf_urls_and_open_landing_pages():
    w = oa_work(9, "Widgets", primary_location={"landing_page_url": "https://pub.example.org/a/9",
                                                "pdf_url": "https://pub.example.org/a/9.pdf", "is_oa": True},
                locations=[{"landing_page_url": "https://pub.example.org/a/9", "pdf_url": "https://pub.example.org/a/9.pdf",
                            "is_oa": True},
                           {"landing_page_url": "https://repo.example.org/item/9", "pdf_url": None, "is_oa": True},
                           {"landing_page_url": "https://closed.example.org/9", "is_oa": False},
                           {"pdf_url": "ftp://old.example.org/9.pdf"}])
    f = lit_openalex.parse_work(w)["fields"]
    assert f["pdf_urls"] == ["https://pub.example.org/a/9.pdf"]
    assert f["oa_landing"] == ["https://pub.example.org/a/9", "https://repo.example.org/item/9"]


# -- plain words for OpenAlex's search (lit 0.7.2) ---------------------------------------------------------------------

def test_plain_search_takes_out_what_openalex_reads_as_search_syntax():
    """Six page 1 searches got an HTTP 400, each with an operator in capitals or nested parentheses beside a star or
    brackets; sent as plain words, all six were answered."""
    assert lit_openalex.plain_search("A paper, revisited") == "A paper, revisited"
    assert lit_openalex.plain_search("VISUAL INFERENCE AND GRAPHICAL REPRESENTATION IN arXiv:2112.03096v2 [econ.EM] "
                                     "REGRESSION DISCONTINUITY DESIGNS* Christina Korting") == (
        "VISUAL INFERENCE and GRAPHICAL REPRESENTATION IN arXiv:2112.03096v2 econ.EM REGRESSION DISCONTINUITY DESIGNS "
        "Christina Korting")
    assert lit_openalex.plain_search('Journal (2018) 63:513 (0123456789().,-volV) "Shelters" NOT OR {x} ~y ^z \\w'
                                     ) == "Journal 2018 63:513 0123456789 .,-volV Shelters not or x y z w"
    assert lit_openalex.plain_search("-Leading minus and a mid-word hyphen, ANDROID ORBIT NOTE") == (
        "Leading minus and a mid-word hyphen, ANDROID ORBIT NOTE")


def test_search_title_sends_plain_words(client, net):
    net.add("api.openalex.org", "/works", lambda req: ok({"results": [oa_work(1, "A Paper")]}))
    lit_openalex.search_title(client, "THE EFFECT OF CAMERAS AND COMPLAINTS: A TRIAL Barak Ariel† Alex Sutherland*",
                              "identify")
    assert net.requests[-1]["params"]["search"] == ("THE EFFECT OF CAMERAS and COMPLAINTS: A TRIAL Barak Ariel† Alex "
                                                    "Sutherland")


def test_plain_search_takes_out_or_and_not_signs_and_wildcards():
    """Review fix: OpenAlex reads | as OR (a stray one gets an HTTP 400, "an empty OR operand", and one between words
    widens the search) and ! as NOT; its documentation calls ? a wildcard inside a word. Wiley's page 1 prints its
    dates with pipes."""
    assert lit_openalex.plain_search("Received: 18 March 2019 | Revised: 2 July 2019 | Accepted: 5 July 2019") == (
        "Received: 18 March 2019 Revised: 2 July 2019 Accepted: 5 July 2019")
    assert lit_openalex.plain_search("Crime deterrence punishment |") == "Crime deterrence punishment"
    assert lit_openalex.plain_search("Crime || deterrence") == "Crime deterrence"
    assert lit_openalex.plain_search("Mind the Gap! Women?s Work") == "Mind the Gap Women s Work"


def test_search_title_with_nothing_left_makes_no_call(client, net):
    assert lit_openalex.search_title(client, "(*) | !", "verify") == []
    assert net.requests == []
