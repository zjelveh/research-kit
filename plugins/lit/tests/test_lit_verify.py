"""lit verify (lit spec §5.3): each known row resolved by DOI, Crossref or OpenAlex; titled rows judged by judge(),
citation-only rows by the citation rule; every row a paper; deferred rows wait; a later verify merges."""
import pytest

import lit_cli
import lit_crossref
import lit_merge
import lit_plan
import lit_verify
from lit_fake import Raw, cr_item, html, make_run, oa_work, ok, status
from lit_store import Store

KNOWN = ("key,citation,doi,title,year,first_author,type\n"
         "byid,,10.1234/w.1,Widgets in Small Towns,2019,Doe,article\n"
         'cite,"Roe, R. (2018). Gizmos of the rural north. Rural Review, 3, 1-9.",,,,,\n'
         'gone,"Nobody, N. (1999). A paper no index holds.",,,,,\n'
         "tiled,,,Sprocket Supply in Villages,2020,Poe,\n")


def bibliographic(req):
    q = req["params"].get("query.bibliographic", "").lower()
    items = []
    if "gizmos" in q:
        items = [cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Rob", "Roe")], 2018)]
    if "sprocket" in q:
        items = [cr_item("10.1234/s.3", "Sprocket Supply in Villages", [("Pat", "Smith")], 2020)]
    return ok({"message": {"items": items}})


def test_every_row_becomes_a_paper_with_its_verdict(tmp_path, net, capsys):
    run = make_run(tmp_path, known=KNOWN)
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1",
            ok(oa_work(1, "Widgets in Small Towns", ["Jane Doe"], 2019, "10.1234/w.1")))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.crossref.org", "/works/10.1234/w.1", ok({"message": cr_item(
        "10.1234/w.1", "Widgets in Small Towns", **{"updated-by": [{"type": "retraction", "DOI": "10.1234/n.1"}]})}))
    net.add("api.crossref.org", "/works", bibliographic)
    assert lit_cli.main(["verify", str(run)]) == 0
    assert "verify: 2 verified, 0 partial, 1 mismatch, 1 not found, 0 deferred, 0 failed" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        by_key = {row["known"]: row for row in store.works().values() if row["known"]}
        verdicts = {r["source_id"]: r["verify"]["verdict"] for r in store.records() if r["source"] == "known"}
    assert set(by_key) == {"byid", "cite", "gone", "tiled"}
    assert by_key["byid"]["doi"] == "10.1234/w.1" and by_key["byid"]["retraction"] == "retraction 10.1234/n.1"
    assert by_key["cite"]["title"] == "Gizmos of the Rural North" and by_key["cite"]["flags"] == ""
    assert by_key["gone"]["flags"] == "unverified" and by_key["tiled"]["flags"] == "unverified"
    assert verdicts == {"byid": "verified", "cite": "verified", "gone": "not found", "tiled": "mismatch"}


def test_judge_row_uses_judge_for_a_title_and_the_citation_rule_otherwise():
    cand = {"source": "crossref", "source_id": "10.1/x", "fields": {
        "title": "Widgets in Small Towns: A Field Study", "authors": ["Jane Doe"], "year": 2019, "doi": "10.1/x"}}
    titled = {"key": "k", "citation": "", "doi": "", "title": "Widgets in Small Towns", "year": 2019,
              "first_author": "Doe", "type": ""}
    assert lit_verify.judge_row(titled, cand, "crossref") == ("verified", ["subtitle differs"])
    cited = {**titled, "title": "", "citation": "Doe, J. (2019). Widgets in small towns: a field study."}
    assert lit_verify.judge_row(cited, cand, "crossref") == ("verified", [])
    assert lit_verify.judge_row({**cited, "citation": "Something else entirely (2019)."}, cand, "crossref") == \
        (None, [])


def test_a_partial_from_a_search_keeps_its_own_paper_and_its_candidate_apart(tmp_path, net):
    run = make_run(tmp_path, known='key,citation\nk1,"Roe, R. (2018). Gizmos of the rural north."\n')
    net.add("api.crossref.org", "/works", ok({"message": {"items": [
        cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Pat", "Smith")], 2018)]}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "status") as store:
        works = store.works()
        known = next(r for r in store.records() if r["source"] == "known")
    seed = next(w for w, row in works.items() if row["known"] == "k1")
    (other,) = [w for w in works if w != seed]
    assert known["verify"]["verdict"] == "partial" and known["flags"] == ["unverified"]
    assert known["verify"]["differs"] == ["first author Pat Smith"]
    assert works[seed]["flags"] == "unverified" and (works[other]["doi"], works[other]["known"]) == ("10.1234/g.2", "")
    assert known["verify"]["candidate_record"] in works[other]["records"].split()


def test_hand_written_files_are_never_written(tmp_path, net):
    run = make_run(tmp_path, known=KNOWN, selected="W0001 1\n")
    (run / "notes.md").write_text("My notes on the search.\n")
    names = ("plan.md", "known.csv", "selected.txt", "notes.md")
    before = {n: (run / n).read_bytes() for n in names}
    net.add("api.openalex.org", "/works", ok({"meta": {"count": 2}, "results": [
        oa_work(1, "Invented widget study one"), oa_work(2, "Invented widget study two")]}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    codes = [lit_cli.main([cmd, str(run), *rest]) for cmd, *rest in
             (["search"], ["verify"], ["merge"], ["link", "W0001", "W0002"])]
    assert codes == [0, 0, 0, 0]
    assert {n: (run / n).read_bytes() for n in names} == before


def test_a_deferred_row_waits_for_the_queue_and_makes_no_paper(tmp_path, net):
    run = make_run(tmp_path, known='key,citation\nk1,"Doe, J. (2019). Widgets in small towns."\n')
    net.add("api.crossref.org", "/works", status(503))
    assert lit_cli.main(["verify", str(run)]) == 76
    with Store.open(run, "status") as store:
        assert store.works() == {} and store.queue()[0]["work"] == {"command": "verify", "key": "k1"}


def test_a_later_verify_merges_the_unverified_paper_keeping_the_lower_id(tmp_path, net):
    run = make_run(tmp_path, known='key,citation\nk1,"Roe, R. (2018). Gizmos of the rural north."\n')
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "search") as store:
        store.add_records([{"source": "openalex", "source_id": "W8", "fields": {
            "openalex": "W8", "doi": "10.1234/g.2", "title": "Gizmos of the Rural North", "year": 2018}}], strand="s1")
        lit_merge.merge(store)
        assert list(store.works()) == ["W0001", "W0002"] and store.works()["W0001"]["flags"] == "unverified"
    (run / "known.csv").write_text('key,citation,doi\nk1,"Roe, R. (2018). Gizmos of the rural north.",10.1234/g.2\n')
    net.routes.clear()                                               # the row changed: a new request
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/g.2",
            ok(oa_work(8, "Gizmos of the Rural North", ["Rob Roe"], 2018, "10.1234/g.2")))
    net.add("api.crossref.org", "/works/10.1234/g.2",
            ok({"message": cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Rob", "Roe")], 2018)}))
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "status") as store:
        assert list(store.works()) == ["W0001"] and store.resolve("W0002") == "W0001"
        assert (store.works()["W0001"]["flags"], store.works()["W0001"]["known"]) == ("", "k1")


ONE = 'key,citation,doi\nk1,"Roe, R. (2018). Gizmos of the rural north.",\n'
GIZMOS = cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Rob", "Roe")], 2018)


@pytest.mark.parametrize("answer", [status(400), status(403), Raw(0, b"", {}, "timeout"), Raw(0, b"", {}, "refused"),
                                    html("<!doctype html><html>Solve this captcha</html>")])
def test_a_step_that_doesnt_answer_writes_nothing_and_queues_the_row(tmp_path, net, capsys, answer):
    run = make_run(tmp_path, known=ONE)
    net.add("api.crossref.org", "/works", answer)
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 2
    assert "verify: 0 verified, 0 partial, 0 mismatch, 0 not found, 0 deferred, 1 failed" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        assert store.records() == [] and store.works() == {}
        (entry,) = store.queue()
        assert entry["work"] == {"command": "verify", "key": "k1"} and entry["attempts"] == 1
    net.routes.clear()                                       # the service answers again: the row is resolved
    net.add("api.crossref.org", "/works/10.1234/g.2", ok({"message": GIZMOS}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": [GIZMOS]}}))
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "status") as store:
        assert store.queue() == [] and [r["known"] for r in store.works().values()] == ["k1"]


def test_no_network_is_no_answer(tmp_path, capsys):
    run = make_run(tmp_path, known=ONE)
    assert lit_cli.main(["verify", str(run)]) == 2
    with Store.open(run, "status") as store:
        assert store.records() == [] and store.queue()[0]["work"] == {"command": "verify", "key": "k1"}


def test_a_failed_doi_or_notice_lookup_writes_nothing(tmp_path, net):
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\nk1,,10.1234/w.1,Widgets in Small Towns,"
                                   "2019,Doe\n")
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1", status(400))
    assert lit_cli.main(["verify", str(run)]) == 2
    with Store.open(run, "status") as store:
        assert store.records() == [] and store.queue()[0]["attempts"] == 1
    net.routes.clear()
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1",
            ok(oa_work(1, "Widgets in Small Towns", ["Jane Doe"], 2019, "10.1234/w.1")))
    net.add("api.crossref.org", "/works/10.1234/w.1", status(400))          # updated-by: no answer
    assert lit_cli.main(["verify", str(run)]) == 2
    with Store.open(run, "status") as store:
        assert store.records() == [] and store.queue()[0]["attempts"] == 2


def test_a_real_404_is_an_answer(tmp_path, net):
    run = make_run(tmp_path, known='key,citation,doi\nk1,"Roe, R. (2018). Gizmos of the rural north.",10.1234/g.2\n')
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/g.2", status(404))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "status") as store:
        (known,) = store.records()
        assert known["verify"]["verdict"] == "not found" and store.queue() == []


def test_a_failed_row_says_why(tmp_path, capsys):
    run = make_run(tmp_path, known=ONE)
    assert lit_cli.main(["verify", str(run)]) == 2
    assert "verify: k1: no answer from crossref (error: no-network); queued for lit resume" in capsys.readouterr().out


# -- lit 0.1.1: a DOI row without a title; the DOI step's verdict stands -----------------------------------------------
PERMITS = {"title": "Peddler Permits and Power", "authors": ["Jane Doe"], "year": 2019, "doi": "10.1234/w.1"}
DESCRIBED = {"key": "k1", "citation": "A survey of how small towns license street sellers.", "doi": "10.1234/w.1",
             "title": "", "year": 2019, "first_author": "Doe", "type": ""}
BY_DOI = "judged by DOI, author and year (the row has no title)"
DOI_ELSEWHERE = "the row's DOI points to another paper"


@pytest.mark.parametrize("change,verdict,differs", [
    ({}, "verified", []),
    ({"year": 2015}, "partial", ["year 2019"]),
    ({"first_author": "Roe"}, "mismatch", ["first author Jane Doe"]),                     # another author's paper
    ({"first_author": "Roe", "year": 2011}, "mismatch", ["first author Jane Doe", "year 2019"]),
    ({"first_author": "", "year": None}, "partial", []),                               # nothing to check
    ({"first_author": "Roe", "year": None}, "mismatch", ["first author Jane Doe"]),     # all that can be checked
    ({"first_author": "", "year": None, "citation": "A 2011 survey of street sellers."}, "mismatch", ["year 2019"]),
    ({"first_author": "", "year": None,                                                 # the citation names both
      "citation": "Jane Doe's 2018 survey of how small towns license street sellers."}, "verified", []),
    ({"first_author": "J. Doe", "year": None, "citation": "A 2011 survey of street sellers."}, "partial",
     ["year 2019"]),
])
def test_a_doi_row_described_without_its_title_is_judged_by_author_and_year(change, verdict, differs):
    cand = {"source": "openalex", "source_id": "W1", "fields": PERMITS}
    assert lit_verify.judge_row({**DESCRIBED, **change}, cand, "doi") == (verdict, differs + [BY_DOI])


HOLDS_TITLE = "the citation holds the record's title"


def record(title, author, year):
    return {"source": "openalex", "source_id": "W9", "fields": {"title": title, "authors": [author], "year": year}}


@pytest.mark.parametrize("change,cand,verdict,differs", [
    # the row's first_author and year come first; the citation counts only where they are empty
    ({"citation": "How small towns license street sellers after the 2005 reform."},
     record("Municipal Bonds and Credit Ratings", "John Small", 2005), "mismatch",
     ["first author John Small", "year 2005"]),
    ({"citation": "Panel data on sellers, 2004-2006."}, record("Bonds and Ratings", "Pat Poe", 2005), "mismatch",
     ["first author Pat Poe", "year 2005"]),
    ({}, record("Municipal Bonds and Credit Ratings", "John Small", 2019), "mismatch", ["first author John Small"]),
    ({"first_author": "", "year": 2019}, record("Bonds and Ratings", "Pat Poe", 2019), "partial", []),  # author unknown
    ({"first_author": "", "year": 2019, "citation": "Doerr's survey of street sellers."},      # Doerr isn't Doe
     record("Peddler Permits and Power", "Jane Doe", 2019), "partial", []),
    # the author compared as the lookup compares it
    ({"first_author": "van der Berg, J."}, record("Peddler Permits and Power", "Jan van der Berg", 2019), "verified",
     []),
    ({"first_author": "Mueller"}, record("Peddler Permits and Power", "Jürgen Müller", 2019), "verified", []),
    ({"first_author": "García Márquez, G."}, record("Peddler Permits and Power", "Gabriel García Márquez", 2019),
     "verified", []),
    ({"first_author": "Doe J"}, record("Peddler Permits and Power", "Jane Doe", 2019), "verified", []),
    # the citation rule doesn't decide the DOI step: a citation that holds the title lifts a mismatch to partial
    ({"citation": "Peddler permits and power."}, record("Peddler Permits and Power", "Jane Doe", 2019), "verified", []),
    ({"citation": "Peddler permits and power.", "first_author": "Roe", "year": 2011},     # the author disagrees:
     record("Peddler Permits and Power", "Jane Doe", 2019), "mismatch",                  # no lift
     ["first author Jane Doe", "year 2019"]),
    ({}, record("Street Sellers in Small Towns", "John Small", 2011), "mismatch",
     ["first author John Small", "year 2011"]),
    ({"citation": "Peddler permits and power.", "first_author": "", "year": 2011},       # the author unknown: lift
     record("Peddler Permits and Power", "Jane Doe", 2019), "partial", ["year 2019", HOLDS_TITLE]),
    ({"citation": "Peddler permits and power in towns.", "first_author": "", "year": 2011},    # 4 of 5: 80%
     record("Peddler Permits, Local Power and Towns", "Jane Doe", 2019), "partial", ["year 2019", HOLDS_TITLE]),
    ({"citation": "Peddler permits and power.", "first_author": "", "year": 2011},       # 3 of 4: 75%
     record("Peddler Permits and Local Power", "Jane Doe", 2019), "mismatch", ["year 2019"]),
    # surname against surname, never a given name
    ({"first_author": "Thomas, K."}, record("Capital", "Thomas Piketty", 2019), "mismatch",
     ["first author Thomas Piketty"]),
    ({"first_author": "Thomas K"}, record("Capital", "Thomas Piketty", 2019), "mismatch",
     ["first author Thomas Piketty"]),
    ({"first_author": "de Chaisemartin, C."}, record("Peddler Permits and Power", "Clément de Chaisemartin", 2019),
     "verified", []),
    ({"first_author": "Doe, Jane"}, record("Peddler Permits and Power", "Doe, J.", 2019), "verified", []),
    ({"citation": "Power.", "first_author": "", "year": 2011},                        # fewer than 3 title words
     record("Power", "Jane Doe", 2019), "mismatch", ["year 2019"]),
])
def test_the_doi_step_for_a_row_without_a_title(change, cand, verdict, differs):
    assert lit_verify.judge_row({**DESCRIBED, **change}, cand, "doi") == (verdict, differs + [BY_DOI])


def test_searches_for_a_row_without_a_title_use_the_citation_rule():
    cand = {"source": "openalex", "source_id": "W1", "fields": PERMITS}
    assert lit_verify.judge_row(DESCRIBED, cand, "crossref") == (None, [])
    cited = {**DESCRIBED, "citation": "Doe, J. (2019). Peddler permits and power. Town Studies."}
    assert lit_verify.judge_row(cited, cand, "crossref") == ("verified", [])


SELLERS = cr_item("10.1234/v.9", "Street Sellers in Small Towns", [("Jane", "Doe")], 2015)    # verified by a search
ANOTHER = cr_item("10.1234/p.7", "Peddler Permits and Power", [("Jane", "Doe")], 2016)        # verified by a search


def doi_routes(net, searches):
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1",
            ok(oa_work(1, "Peddler Permits and Power", ["Jane Doe"], 2019, "10.1234/w.1")))
    net.add("api.crossref.org", "/works/10.1234/w.1",
            ok({"message": cr_item("10.1234/w.1", "Peddler Permits and Power", [("Jane", "Doe")], 2019)}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": searches}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))


def searched(net):
    return [r for r in net.requests if "query.bibliographic" in r["params"] or "search" in r["params"]]


def known_of(run):
    with Store.open(run, "status") as store:
        works = store.works()
        known = next(r for r in store.records() if r["source"] == "known")
    return known, works, next(w for w, row in works.items() if row["known"] == "k1")


@pytest.mark.parametrize("line,verdict", [
    ("k1,,10.1234/w.1,Peddler Permits and Power,2019,Doe", "verified"),
    ("k1,,10.1234/w.1,Peddler Permits and Power,2016,Doe", "partial"),          # the year differs
])
def test_a_search_cannot_overrule_a_titled_rows_doi_verified_or_partial_and_none_is_made(tmp_path, net, line,
                                                                                          verdict):
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n" + line + "\n")
    doi_routes(net, [SELLERS, ANOTHER])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == (verdict, "doi")
    assert (works[w]["doi"], works[w]["flags"], len(works)) == ("10.1234/w.1", "", 1)       # joined: one paper
    assert searched(net) == []


PERMITS_CR = cr_item("10.1234/w.1", "Peddler Permits and Power", [("Jane", "Doe")], 2019)
VERSION = cr_item("10.1234/p.7", "Peddler Permits and Power", [("Jane", "Doe")], 2020)         # verified too


@pytest.mark.parametrize("citation,year,items,verdict,how,doi,differs", [
    # a search verifies another paper: it replaces the DOI's verified or partial
    ("Doe's 2015 survey of street sellers in small towns.", "2019", [SELLERS], "verified", "crossref", "10.1234/v.9",
     [DOI_ELSEWHERE]),
    ("Doe's 2015 survey of street sellers in small towns.", "", [SELLERS], "verified", "crossref", "10.1234/v.9",
     [DOI_ELSEWHERE]),
    # a search verifies the DOI's own record: verified, by the DOI, even beside another verified paper
    ("Doe, J. (2019). Peddler permits and power.", "", [PERMITS_CR], "verified", "doi", "10.1234/w.1", []),
    ("Doe, J. (2019). Peddler permits and power.", "", [VERSION, PERMITS_CR], "verified", "doi", "10.1234/w.1", []),
    # a search's partial or mismatch doesn't: the DOI's result stands
    ("A 2015 survey of how small towns license street sellers.", "", [SELLERS], "partial", "doi", "10.1234/w.1",
     ["year 2019", BY_DOI]),
])
def test_a_rows_doi_result_without_a_title_is_provisional(tmp_path, net, citation, year, items, verdict, how, doi,
                                                          differs):
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   f'k1,"{citation}",10.1234/w.1,,{year},Doe\n')
    doi_routes(net, items)
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], known["verify"]["differs"]) == (verdict, how, differs)
    with Store.open(run, "status") as store:
        indexed = {r["fields"]["doi"] for r in store.records() if r["source"] != "known"}
    assert (works[w]["doi"], works[w]["flags"], len(works), indexed) == (doi, "", 1, {doi})
    assert len(searched(net)) >= 1                                    # the searches ran after the DOI


WRONG_DOI = "key,citation,doi,title,year,first_author\nk1,\"Roe's 2011 survey of street sellers in small towns.\"," \
            "10.1234/w.1,,2011,Roe\n"


def test_a_doi_mismatch_stands_against_a_searchs_partial(tmp_path, net):
    run = make_run(tmp_path, known=WRONG_DOI)
    doi_routes(net, [cr_item("10.1234/s.5", "Street Sellers in Small Towns", [("Pat", "Poe")], 2011)])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == ("mismatch", "doi")
    assert known["verify"]["differs"] == ["first author Jane Doe", "year 2019", BY_DOI]
    assert known["verify"]["candidate_record"] is None and list(works) == [w] and works[w]["flags"] == "unverified"
    assert len(searched(net)) == 2                                    # the DOI may be wrong: both searches ran


def test_a_doi_mismatch_is_replaced_by_a_searchs_verified(tmp_path, net):
    run = make_run(tmp_path, known=WRONG_DOI)
    doi_routes(net, [cr_item("10.1234/s.5", "Street Sellers in Small Towns", [("Rob", "Roe")], 2011)])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == ("verified", "crossref")
    assert known["verify"]["differs"] == [DOI_ELSEWHERE]
    assert (works[w]["doi"], works[w]["flags"], len(works)) == ("10.1234/s.5", "", 1)


def test_the_first_runs_case_a_described_doi_row_is_one_paper_without_a_possible_versions_pair(tmp_path, net):
    """A DOI row whose citation describes the paper, a Crossref hit on an unrelated short-titled paper (another author
    and year), and a strand that found the row's paper, the hit and another paper on small towns."""
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   "k1,Doe on peddler permits in small towns.,10.1234/w.1,,2019,Doe\n")
    with Store.open(run, "search") as store:
        store.add_records([
            {"source": "openalex", "source_id": "W1", "fields": {**PERMITS, "openalex": "W1"}},
            {"source": "openalex", "source_id": "W2", "fields": {
                "openalex": "W2", "title": "Small Towns", "authors": ["Sam Roe"], "year": 2011, "doi": "10.1234/u.2"}},
            {"source": "openalex", "source_id": "W3", "fields": {
                "openalex": "W3", "title": "Small Towns and Their Markets", "authors": ["Pat Poe"], "year": 2015}}],
            strand="s1")
        lit_merge.merge(store)
    doi_routes(net, [cr_item("10.1234/u.2", "Small Towns", [("Sam", "Roe")], 2011)])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == ("verified", "doi")
    assert (w, works[w]["doi"], works[w]["flags"], len(works)) == ("W0001", "10.1234/w.1", "", 3)
    assert [row["possible_versions"] for row in works.values()] == ["", "", ""]


WIDGETS = cr_item("10.1234/x.3", "Widgets in Small Towns", [("Jane", "Doe")], 2019)
OTHER_TITLE = "the DOI's record has another title: “Peddler Permits and Power”"


@pytest.mark.parametrize("author,year", [("Sam Roe", 2011), ("Jane Doe", 2019)])     # another work; her other paper
@pytest.mark.parametrize("items,verdict,how,differs", [
    ([WIDGETS], "verified", "crossref", []),
    ([cr_item("10.1234/x.3", "Widgets in Small Towns", [("Pat", "Poe")], 2019)], "mismatch", "doi", [OTHER_TITLE]),
    ([], "mismatch", "doi", [OTHER_TITLE]),
])
def test_a_doi_record_with_another_title_is_a_mismatch(tmp_path, net, author, year, items, verdict, how, differs):
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   "k1,,10.1234/w.1,Widgets in Small Towns,2019,Doe\n")
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1",
            ok(oa_work(1, "Peddler Permits and Power", [author], year, "10.1234/w.1")))
    net.add("api.crossref.org", "/works", ok({"message": {"items": items}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == (verdict, how)
    assert known["verify"]["differs"] == differs + [DOI_ELSEWHERE]
    assert DOI_ELSEWHERE in (run / "recall.md").read_text()
    with Store.open(run, "status") as store:                     # the DOI's record is never written
        indexed = [r["fields"]["doi"] for r in store.records() if r["source"] != "known"]
    assert len(works) == 1 and indexed == (["10.1234/x.3"] if verdict == "verified" else [])
    assert works[w]["flags"] == ("" if verdict == "verified" else "unverified")


def test_a_doi_record_with_the_rows_title_and_another_author_still_joins(tmp_path, net):
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   "k1,,10.1234/w.1,Peddler Permits and Power,2019,Roe\n")
    doi_routes(net, [WIDGETS])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == ("partial", "doi")
    assert known["verify"]["differs"] == ["the record lists other authors: Jane Doe"]
    assert (works[w]["doi"], works[w]["flags"], len(works)) == ("10.1234/w.1", "", 1) and searched(net) == []


def test_a_rerun_of_a_0_1_0_run_keeps_the_rows_paper_apart_from_its_dois_other_paper(tmp_path, net):
    """0.1.0 let a search verify the row past its DOI's other paper (same author and year, another title); 0.1.1's
    first version let that DOI partial stand on a rerun, and the row's key merged the two papers."""
    known_csv = "key,citation,doi,title,year,first_author\nk1,,10.1234/w.1,Widgets in Small Towns,2019,Doe\n"
    run = make_run(tmp_path, known=known_csv)
    row = lit_plan.read_known(run / "known.csv")[0]
    found = lit_crossref.parse_item(WIDGETS)
    with Store.open(run, "verify") as store:                         # what 0.1.0's verify wrote
        (rid,) = store.add_records([found], known="k1")
        store.add_records([lit_verify.known_record(row, "verified", [], rid, "crossref", found)], known="k1")
        lit_merge.merge(store)
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1",
            ok(oa_work(1, "Gadgets in Big Cities", ["Jane Doe"], 2019, "10.1234/w.1")))
    net.add("api.crossref.org", "/works/10.1234/w.1",
            ok({"message": cr_item("10.1234/w.1", "Gadgets in Big Cities", [("Jane", "Doe")], 2019)}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": [WIDGETS]}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "status") as store:
        works, retired = store.works(), store.retired()
        dois = {r["fields"].get("doi") for r in store.records() if r["source"] != "known"}
    assert list(works) == ["W0001"] and retired == {} and dois == {"10.1234/x.3"}
    assert (works["W0001"]["title"], works["W0001"]["doi"], works["W0001"]["known"]) == \
        ("Widgets in Small Towns", "10.1234/x.3", "k1")


def test_a_doi_to_another_authors_paper_from_the_same_year_is_a_mismatch_and_the_searches_run(tmp_path, net):
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   "k1,A survey of how small towns license street sellers.,10.1234/w.1,,2019,Doe\n")
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/w.1",
            ok(oa_work(1, "Municipal Bonds and Credit Ratings", ["John Small"], 2019, "10.1234/w.1")))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == ("mismatch", "doi")
    assert known["verify"]["differs"] == ["first author John Small", BY_DOI]
    assert works[w]["flags"] == "unverified" and len(searched(net)) == 2


GIZMOS_ROW = ("key,citation,doi,title,year,first_author\n"
              'k1,"Roe, R. (2018). Gizmos of the rural north. Rural Review, 3, 1-9.",10.1234/m.1,,,\n')


def wrong_doi_routes(net):
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/m.1",
            ok(oa_work(7, "Municipal Bonds and Credit Ratings", ["Ann Smith"], 2019, "10.1234/m.1")))
    net.add("api.crossref.org", "/works/10.1234/m.1",
            ok({"message": cr_item("10.1234/m.1", "Municipal Bonds and Credit Ratings", [("Ann", "Smith")], 2019)}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": [GIZMOS]}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))


def test_a_full_reference_citation_catches_a_wrong_doi_through_the_searches(tmp_path, net):
    run = make_run(tmp_path, known=GIZMOS_ROW)
    wrong_doi_routes(net)
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], known["verify"]["differs"]) == \
        ("verified", "crossref", [DOI_ELSEWHERE])
    with Store.open(run, "status") as store:
        indexed = [r["fields"]["doi"] for r in store.records() if r["source"] != "known"]
    assert (list(works), works[w]["title"], indexed) == (["W0001"], "Gizmos of the Rural North", ["10.1234/g.2"])


def test_a_rerun_of_a_0_1_0_run_keeps_a_cited_rows_paper_apart_from_its_wrong_doi(tmp_path, net):
    run = make_run(tmp_path, known=GIZMOS_ROW)
    row = lit_plan.read_known(run / "known.csv")[0]
    found = lit_crossref.parse_item(GIZMOS)
    with Store.open(run, "verify") as store:                         # what 0.1.0's verify wrote
        (rid,) = store.add_records([found], known="k1")
        store.add_records([lit_verify.known_record(row, "verified", [], rid, "crossref", found)], known="k1")
        lit_merge.merge(store)
    wrong_doi_routes(net)
    assert lit_cli.main(["verify", str(run)]) == 0
    with Store.open(run, "status") as store:
        works, retired = store.works(), store.retired()
        dois = {r["fields"].get("doi") for r in store.records() if r["source"] != "known"}
    assert list(works) == ["W0001"] and retired == {} and dois == {"10.1234/g.2"}
    assert (works["W0001"]["title"], works["W0001"]["known"]) == ("Gizmos of the Rural North", "k1")



DOI_MAYBE = "the row's DOI may point to another paper"


def municipal_routes(net, crossref=(), openalex=()):
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/m.1",
            ok(oa_work(7, "Municipal Bonds and Credit Ratings", ["Ann Smith"], 2019, "10.1234/m.1")))
    net.add("api.crossref.org", "/works/10.1234/m.1",
            ok({"message": cr_item("10.1234/m.1", "Municipal Bonds and Credit Ratings", [("Ann", "Smith")], 2019)}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": list(crossref)}}))
    net.add("api.openalex.org", "/works", ok({"results": list(openalex)}))


@pytest.mark.parametrize("citation,item,differs", [
    ("Roe, R. (2018). The politics of widgets. Rural Review, 2, 5-9.",                  # a 2-word title
     cr_item("10.1234/q.4", "The Politics of Widgets", [("Rob", "Roe")], 2018), ["a title of fewer than 3 words"]),
    ("Roe, R. (2018). Gizmos of the rural north. Working paper, Town Institute.",        # published in 2021
     cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Rob", "Roe")], 2021), ["year 2021"]),
])
def test_a_citation_naming_another_paper_and_its_author_keeps_the_dois_record_from_joining(tmp_path, net, citation,
                                                                                           item, differs):
    run = make_run(tmp_path, known=f'key,citation,doi\nk1,"{citation}",10.1234/m.1\n')
    municipal_routes(net, crossref=[item])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"]) == ("partial", "crossref")
    assert known["verify"]["differs"] == differs + [DOI_MAYBE] and known["flags"] == ["unverified"]
    (other,) = [x for x in works if x != w]
    assert (works[w]["flags"], works[other]["doi"], works[other]["known"]) == ("unverified", item["DOI"], "")
    with Store.open(run, "status") as store:
        assert "10.1234/m.1" not in {r["fields"].get("doi") for r in store.records() if r["source"] != "known"}
    recall = (run / "recall.md").read_text()
    assert DOI_MAYBE in recall and f"`lit link <run> {w} {other}`" in recall


def test_a_search_partial_whose_author_the_citation_doesnt_name_doesnt_block_the_dois_join(tmp_path, net):
    run = make_run(tmp_path, known='key,citation,doi\nk1,"A 2018 essay on the politics of widgets.",10.1234/m.1\n')
    municipal_routes(net, crossref=[cr_item("10.1234/q.4", "The Politics of Widgets", [("Rob", "Roe")], 2018)])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], works[w]["doi"], len(works)) == \
        ("partial", "doi", "10.1234/m.1", 1)                 # a descriptive citation can't catch a wrong DOI


GIZMOS_OA = oa_work(4, "Gizmos of the Rural North", ["Rob Roe"], 2018, "10.1234/g.2")


@pytest.mark.parametrize("openalex,verdict,how,doi,differs", [
    ([GIZMOS_OA], "verified", "openalex", "10.1234/g.2", [DOI_ELSEWHERE]),             # another paper
    ([oa_work(7, "Municipal Bonds and Credit Ratings", ["Ann Smith"], 2019)],         # the DOI's own record, by its
     "verified", "doi", "10.1234/m.1", []),                                           # OpenAlex id
])
def test_the_openalex_search_runs_after_crossref_finds_nothing(tmp_path, net, openalex, verdict, how, doi, differs):
    citation = "Roe, R. (2018). Gizmos of the rural north. Rural Review, 3, 1-9."
    if how == "doi":
        citation = "Smith, A. (2019). Municipal bonds and credit ratings. Town Finance, 2, 1-9."
    run = make_run(tmp_path, known=f'key,citation,doi\nk1,"{citation}",10.1234/m.1\n')
    municipal_routes(net, openalex=openalex)
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], known["verify"]["differs"]) == (verdict, how, differs)
    assert (works[w]["doi"], works[w]["flags"], len(works)) == (doi, "", 1) and len(searched(net)) == 2


def test_same_record_by_doi_or_openalex_id():
    assert lit_verify.same_record({"openalex": "W7"}, {"openalex": "W7", "doi": "10.1234/m.1"})
    assert lit_verify.same_record({"doi": "10.1234/M.1"}, {"doi": "10.1234/m.1"})
    assert not lit_verify.same_record({"openalex": "W7", "doi": "10.1234/x"}, {"openalex": "W8", "doi": "10.1234/y"})
    assert not lit_verify.same_record({}, {})


def test_a_search_partial_doesnt_block_a_doi_whose_author_agrees(tmp_path, net):
    """The block is for a DOI partial whose author couldn't be checked; here first_author agrees, the year differs."""
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   'k1,"Doe, J. (2015). Gizmos of the rural north.",10.1234/w.1,,,Doe\n')
    doi_routes(net, [cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Jane", "Doe")], 2018)])
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], works[w]["doi"], len(works)) == \
        ("partial", "doi", "10.1234/w.1", 1)


# -- OpenAlex answers a row's DOI with another DOI (a book merged with a review of it) ----------------------------------
BOOK_ROW = ("key,citation,doi,title,year,first_author,type\n"
            "k1,,10.1234/b.1,The Invented Theory of Widgets,1967,Doe,book\n")
REVIEW = oa_work(3, "The Invented Theory of Widgets: Strategies for Town Research", ["Jane Doe", "Rob Roe", "Sam Poe"],
                 1968, "10.1234/r.2")                                    # a review, typed article, one more author
BOOK_CR = cr_item("10.1234/b.1", "The Invented Theory of Widgets", [("Jane", "Doe"), ("Rob", "Roe")], 1967,
                  kind="book")
ANSWERED = "OpenAlex answered the row's DOI with another DOI (10.1234/r.2)"


def book_routes(net, crossref_book, openalex_search=()):
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/b.1", ok(REVIEW))
    net.add("api.crossref.org", "/works/10.1234/b.1", ok({"message": BOOK_CR}) if crossref_book else status(404))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    net.add("api.openalex.org", "/works", ok({"results": list(openalex_search)}))


def indexed_dois(run):
    with Store.open(run, "status") as store:
        return {r["fields"].get("doi") for r in store.records() if r["source"] != "known"}


def test_a_doi_answered_with_another_doi_is_judged_by_crossrefs_record(tmp_path, net):
    run = make_run(tmp_path, known=BOOK_ROW)
    book_routes(net, crossref_book=True)
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], known["verify"]["differs"]) == \
        ("verified", "doi", [ANSWERED])
    assert (works[w]["doi"], works[w]["type"], len(works), indexed_dois(run)) == \
        ("10.1234/b.1", "book", 1, {"10.1234/b.1"})                       # the review never joins
    status_md = (run / "status.md").read_text()
    assert "k1: OpenAlex answered the row's DOI 10.1234/b.1 with another DOI, 10.1234/r.2" in status_md


@pytest.mark.parametrize("openalex_search", [[], [REVIEW]])              # the review again, by its title
def test_a_doi_answered_with_another_doi_that_crossref_doesnt_know_is_left_to_the_searches(tmp_path, net,
                                                                                         openalex_search):
    run = make_run(tmp_path, known=BOOK_ROW)
    book_routes(net, crossref_book=False, openalex_search=openalex_search)
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["differs"]) == ("not found", [ANSWERED])
    assert (works[w]["flags"], len(works), indexed_dois(run), len(searched(net))) == ("unverified", 1, set(), 2)
    assert "10.1234/r.2" in (run / "status.md").read_text()


def test_a_doi_answered_through_one_of_its_version_dois_is_accepted(tmp_path, net):
    run = make_run(tmp_path, known=BOOK_ROW)
    net.add("api.openalex.org", "/works/https://doi.org/10.1234/b.1", ok(oa_work(
        5, "The Invented Theory of Widgets", ["Jane Doe"], 1967, "10.1234/p.9", type="book",
        locations=[{"landing_page_url": "https://doi.org/10.1234/b.1"}])))
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    assert (known["verify"]["verdict"], known["verify"]["by"], known["verify"]["differs"]) == ("verified", "doi", [])
    assert works[w]["doi"] == "10.1234/p.9"
    assert not any(r["path"] == "/works/10.1234/b.1" for r in net.requests)       # Crossref not asked for the DOI


@pytest.mark.parametrize("arxiv_location,accepted", [
    ("https://arxiv.org/abs/2210.12345v2", True),                    # the requested preprint, any version
    ("https://arxiv.org/abs/2210.99999", False),                     # another preprint: still another DOI
    (None, False),
])
def test_an_arxiv_doi_answered_with_its_published_version_is_accepted(tmp_path, net, arxiv_location, accepted):
    """OpenAlex answers a preprint's arXiv DOI (10.48550/arxiv.<id>) with its published version's DOI. Crossref holds
    no arXiv DOIs, so the record's arXiv id, read from its locations, is what shows it answers for the row's DOI."""
    run = make_run(tmp_path, known="key,citation,doi,title,year,first_author\n"
                                   "k1,,10.48550/arxiv.2210.12345,Widgets in Small Towns,2022,Doe\n")
    locations = [{"landing_page_url": arxiv_location}] if arxiv_location else []
    net.add("api.openalex.org", "/works/https://doi.org/10.48550/arxiv.2210.12345", ok(oa_work(
        6, "Widgets in Small Towns", ["Jane Doe"], 2022, "10.1234/pub.6", locations=locations)))
    net.add("api.crossref.org", "/works/10.48550/arxiv.2210.12345", status(404))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["verify", str(run)]) == 0
    known, works, w = known_of(run)
    if accepted:
        assert (known["verify"]["verdict"], known["verify"]["by"], known["verify"]["differs"]) == ("verified", "doi", [])
        assert works[w]["doi"] == "10.1234/pub.6"
        assert not any(r["path"] == "/works/10.48550/arxiv.2210.12345" for r in net.requests)   # Crossref not asked
    else:
        assert known["verify"]["differs"] == ["OpenAlex answered the row's DOI with another DOI (10.1234/pub.6)"]
        assert indexed_dois(run) == set()


@pytest.mark.parametrize("row_type,record_type,note", [
    ("book", "article", ["type differs (book vs article)"]),
    ("book-chapter", "article", ["type differs (book-chapter vs article)"]),
    ("book", "book", []),
    ("article", "article", []),
])
def test_a_book_judged_against_an_article_is_noted(row_type, record_type, note):
    fields = {"title": "The Invented Theory of Widgets", "authors": ["Jane Doe"], "year": 1967, "type": record_type}
    cand = {"source": "openalex", "source_id": "W3", "fields": fields}
    titled = {"key": "k1", "citation": "", "doi": "10.1234/b.1", "title": "The Invented Theory of Widgets",
              "year": 1967, "first_author": "Doe", "type": row_type}
    assert lit_verify.judge_row(titled, cand, "doi") == ("verified", note)
    cited = {**titled, "title": "", "citation": "Doe, J. (1967). The invented theory of widgets. Town Press."}
    assert lit_verify.judge_row(cited, cand, "crossref") == ("verified", note)


def test_a_title_with_nothing_to_search_for_searches_the_citation(tmp_path, net):
    """lit 0.7.2 re-check fix: a known row whose title has no words left once OpenAlex's search syntax is out searches
    its citation in OpenAlex, as a row with no title does."""
    run = make_run(tmp_path, known='key,citation,doi,title,year,first_author,type\n'
                                   'odd,"Roe, R. (2018). Gizmos of the rural north.",,?!,2018,Roe,\n')
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    assert lit_cli.main(["verify", str(run)]) == 0
    searched = [r["params"]["search"] for r in net.requests if r["params"].get("search")]
    assert searched == ["Roe, R. 2018 . Gizmos of the rural north."]
