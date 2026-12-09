"""lit verify (lit spec §5.3): each known row resolved by DOI, Crossref or OpenAlex; titled rows judged by judge(),
citation-only rows by the citation rule; every row a paper; deferred rows wait; a later verify merges."""
import pytest

import lit_cli
import lit_merge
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
