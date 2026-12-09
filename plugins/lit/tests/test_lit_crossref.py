"""The Crossref client (lit spec §5.1-§5.4): parsing (relations, update-to, updated-by), pages, DOI, citations."""
import pytest

import lit_crossref
import lit_paths
from lit_fake import cr_item, make_run, ok, status
from lit_http import Client
from lit_store import Store

LONG = "An invented abstract about widgets in small towns, written long enough to be kept as an abstract."


@pytest.fixture
def client(tmp_path):
    with Store.open(make_run(tmp_path), "search") as s:
        yield Client(s, lit_paths.settings())


def test_parse_item_reads_every_field():
    it = cr_item("10.1234/AB.1", "Widgets <i>in</i> Towns", [("Jane", "Doe"), ("Rob", "Roe")], 2018, "book",
                 ISBN=["978-0-00-000000-1"], **{"edition-number": "2", "language": "en",
                                                "abstract": f"<jats:p>{LONG}</jats:p>",
                                                "relation": {"has-preprint": [{"id-type": "doi", "id": "10.5555/PRE.1"}],
                                                             "cites": [{"id-type": "doi", "id": "10.9/x"}]},
                                                "update-to": [{"DOI": "10.1234/OLD.1", "type": "retraction"}],
                                                "updated-by": [{"DOI": "10.1234/N.1", "type": "retraction"}]})
    rec = lit_crossref.parse_item(it)
    assert (rec["source"], rec["source_id"]) == ("crossref", "10.1234/ab.1")
    assert rec["fields"] == {
        "title": "Widgets in Towns", "authors": ["Jane Doe", "Rob Roe"], "year": 2018, "venue": "Town Studies",
        "type": "book", "doi": "10.1234/ab.1", "isbn": "978-0-00-000000-1", "edition": "2", "language": "en",
        "abstract": LONG, "url": "https://doi.org/10.1234/AB.1", "version_dois": ["10.5555/pre.1"],
        "update_to": ["10.1234/old.1"], "updated_by": [{"kind": "retraction", "doi": "10.1234/n.1"}]}
    assert lit_crossref.parse_item(cr_item("10.1/p", "T", kind="posted-content"))["fields"]["preprint"] is True
    assert lit_crossref.parse_item({"title": ["no DOI"]}) is None


def test_pages_by_offset_with_filters(client, net):
    full = ok({"message": {"total-results": 150, "items": [cr_item(f"10.1/{i}", f"T{i}") for i in range(100)]}})
    last = ok({"message": {"total-results": 150, "items": [cr_item(f"10.1/x{i}", f"U{i}") for i in range(50)]}})
    net.add("api.crossref.org", "/works", [full, last])
    strand = {"id": "s2", "source": "crossref", "query": "widgets", "filters": {"from-pub-date": "2015"}, "cap": None}
    recs, nxt, total = lit_crossref.fetch_page(client, strand, None)
    assert len(recs) == 100 and nxt == {"offset": 100} and total == 150
    assert net.requests[0]["params"] == {"query": "widgets", "rows": "100", "offset": "0", "filter": "from-pub-date:2015"}
    recs, nxt, _ = lit_crossref.fetch_page(client, strand, nxt)
    assert len(recs) == 50 and nxt is None


def test_past_ten_thousand_a_fresh_cursor_from_the_start_never_saved(client, net):
    net.add("api.crossref.org", "/works", ok({"message": {
        "total-results": 25000, "next-cursor": "c2", "items": [cr_item(f"10.1/{i}", f"T{i}") for i in range(100)]}}))
    strand = {"id": "s2", "source": "crossref", "query": "widgets", "filters": {}, "cap": None}
    assert lit_crossref.fetch_page(client, strand, {"offset": 9900})[1] == {"cursor": "*"}
    for _ in range(2):
        _, nxt, _ = lit_crossref.fetch_page(client, strand, {"cursor": "*"})
    assert nxt == {"cursor": "c2"} and [r["params"].get("cursor") for r in net.requests] == [None, "*", "*"]
    assert lit_crossref.CURSOR_EXPIRES
    strand["cap"] = 10000                                               # a cap within reach of offsets: no cursor
    assert lit_crossref.fetch_page(client, strand, {"offset": 9900})[1] is None


def test_by_doi_and_bibliographic(client, net):
    net.add("api.crossref.org", "/works/10.1234/a.1", ok({"message": cr_item("10.1234/a.1", "A Paper")}))
    net.add("api.crossref.org", "/works/10.1234/none", status(404))
    net.add("api.crossref.org", "/works", ok({"message": {"items": [cr_item("10.1/c", "Cited Paper")]}}))
    assert lit_crossref.by_doi(client, "10.1234/a.1", "verify")["fields"]["title"] == "A Paper"
    assert lit_crossref.by_doi(client, "10.1234/none", "verify") is None
    recs = lit_crossref.bibliographic(client, "Doe, J. (2019). Cited paper.", "verify")
    assert [r["source_id"] for r in recs] == ["10.1/c"]
    assert net.requests[-1]["params"] == {"query.bibliographic": "Doe, J. (2019). Cited paper.", "rows": "5"}


def test_an_updated_by_entry_without_a_doi_is_kept():
    it = cr_item("10.1234/a.1", "A Paper", **{"updated-by": [{"type": "retraction"}, {"type": "correction",
                                                                                      "DOI": "10.1234/c.1"}]})
    assert lit_crossref.parse_item(it)["fields"]["updated_by"] == [{"kind": "retraction", "doi": ""},
                                                                   {"kind": "correction", "doi": "10.1234/c.1"}]
