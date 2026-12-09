"""lit abstracts (lit spec §5.4): OpenAlex, then PubMed, Crossref and S2, for papers without an abstract; only texts
of 80 characters or more; a deferral moves on to the next source and queues the command."""
import lit_cli
import lit_merge
from lit_fake import cr_item, inverted, make_run, oa_work, ok, pubmed_set, s2_paper, status, xml
from lit_store import Store

LONG = "An invented abstract about widgets, long enough to keep: " + "w" * 40
ORDER = ["api.openalex.org", "eutils.ncbi.nlm.nih.gov", "api.crossref.org", "api.semanticscholar.org"]


def rec(source, sid, **f):
    return {"source": source, "source_id": sid, "fields": f}


def test_abstracts_fill_in_order_and_keep_only_long_ones(tmp_path, net):
    run = make_run(tmp_path)
    with Store.open(run, "search") as store:
        store.add_records([rec("openalex", "W1", openalex="W1", title="One"),
                           rec("crossref", "10.1/b", doi="10.1/b", pmid="77", title="Two"),
                           rec("crossref", "10.1/c", doi="10.1/c", title="Three"),
                           rec("crossref", "10.1/d", doi="10.1/d", title="Four"),
                           rec("crossref", "10.1/e", doi="10.1/e", title="Five", abstract="z" * 90)])
        lit_merge.merge(store)
    net.add("api.openalex.org", "/works", lambda req: ok({"results": [
        oa_work(1, "One", abstract_inverted_index=inverted(LONG))] if "openalex:" in req["params"]["filter"] else []}))
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez/eutils/efetch.fcgi",
            xml(pubmed_set(("77", "Two", [("Jane", "Doe")], 2019, "10.1/b", LONG))))
    net.add("api.crossref.org", "/works/10.1/c", ok({"message": cr_item("10.1/c", "Three", abstract=f"<jats:p>{LONG}</jats:p>")}))
    net.add("api.crossref.org", "/works/10.1/d", ok({"message": cr_item("10.1/d", "Four", abstract="<jats:p>Too short.</jats:p>")}))
    net.add("api.semanticscholar.org", "/graph/v1/paper/batch", lambda req: ok(
        [s2_paper("p4", "Four", doi="10.1/d", abstract=LONG) if i == "DOI:10.1/d" else None for i in req["body"]["ids"]]))
    assert lit_cli.main(["abstracts", str(run)]) == 0
    with Store.open(run, "status") as store:
        got = {row["title"]: (row["abstract"][:12], row["abstract_source"]) for row in store.works().values()}
    assert got == {"One": ("An invented ", "openalex"), "Two": ("BACKGROUND: ", "pubmed"),
                   "Three": ("An invented ", "crossref"), "Four": ("An invented ", "s2"),
                   "Five": ("zzzzzzzzzzzz", "crossref")}
    hosts = [r["host"] for r in net.requests]
    assert hosts == sorted(hosts, key=ORDER.index)
    assert [r["params"]["filter"] for r in net.requests if r["host"] == "api.openalex.org"] == \
        ["openalex:W1", "doi:10.1/b|10.1/c|10.1/d"]


def test_known_and_unverified_papers_bring_no_ids(tmp_path, net):
    run = make_run(tmp_path)
    with Store.open(run, "verify") as store:
        store.add_records([{**rec("known", "seed", doi="10.9/wrong", citation="Seed, S. (2001). A seed."),
                            "flags": ["unverified"]}], known="seed")
        store.add_records([rec("crossref", "10.1/c", doi="10.1/c", title="Three"),
                           {**rec("known", "seed2", doi="10.9/also-wrong", citation="Two, T. (2002). Another."),
                            "flags": []}], known=None)
        store.add_records([rec("crossref", "10.1/c", doi="10.1/c")], known="seed2")
        lit_merge.merge(store)
    net.add("api.openalex.org", "/works", ok({"results": []}))
    lit_cli.main(["abstracts", str(run)])
    filters = [r["params"].get("filter") for r in net.requests if r["host"] == "api.openalex.org"]
    assert filters == ["doi:10.1/c"]                       # not the unverified seed's DOI, nor a known row's
    assert not any("10.9/" in r["url"] for r in net.requests)


def test_a_deferral_moves_on_to_the_next_source_and_queues_the_command(tmp_path, net):
    run = make_run(tmp_path)
    with Store.open(run, "search") as store:
        store.add_records([rec("crossref", "10.1/c", doi="10.1/c", title="Three")])
        lit_merge.merge(store)
    net.add("api.openalex.org", "/works", status(429, "Insufficient budget"))
    net.add("api.crossref.org", "/works/10.1/c", ok({"message": cr_item("10.1/c", "Three", abstract=LONG)}))
    assert lit_cli.main(["abstracts", str(run)]) == 75
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["abstract"].startswith("An invented")
        assert store.queue()[0]["work"] == {"command": "abstracts"}
