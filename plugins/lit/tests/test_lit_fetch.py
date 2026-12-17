"""lit fetch (lit spec §6.1, §5.4): the order of tries across a paper's versions, landing pages, the identity check
on every download, host pacing and skipping, Europe PMC left out, a deferred lookup, and Crossref's updated-by."""
import hashlib
from datetime import datetime, timedelta, timezone

import pytest

import lit_cli
import lit_fetch
import lit_merge
import lit_retrieval
import lit_store
from lit_fake import cr_item, html, make_run, oa_work, ok, paper_pdf, pdf, s2_paper, status, stop_at
from lit_store import Store

pytestmark = pytest.mark.needs_poppler
TITLE = "Widgets in Small Towns: A Field Study"
RIGHT = paper_pdf(TITLE, "Jane Doe")
WRONG = paper_pdf("Gizmos of the Rural North", "Rob Roe")


def rec(source, sid, **f):
    return {"source": source, "source_id": sid, "fields": f}


def make(tmp_path, *recs, selected="W0001 1\n"):
    run = make_run(tmp_path, selected=selected)
    with Store.open(run, "merge") as store:
        store.add_records(list(recs) or [rec("openalex", "W1", title=TITLE, authors=["Jane Doe"], year=2019,
                                             doi="10.1234/w.1", openalex="W1")])
        lit_merge.merge(store)
    return run


def apis(net, *, oa=None, s2=None):
    """OpenAlex's and S2's answers for fetch's lookups, and Crossref's record of the DOI."""
    net.add("api.openalex.org", "/works", ok({"results": [oa or oa_work(1, TITLE, doi="10.1234/w.1",
                                                                       primary_location={})]}))
    net.add("api.semanticscholar.org", "/graph/v1/paper/batch", ok([s2] if s2 else []))
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.1234/w.1", TITLE)}))


def downloads(net):
    return [r["url"] for r in net.requests if "addresses" in r]


def state(run):
    with Store.open(run, "status") as store:
        return store.works()["W0001"]["retrieval"], store.calls()


def test_the_order_of_tries_and_a_wrong_paper_set_aside(tmp_path, net):
    run = make(tmp_path)
    work = oa_work(1, TITLE, doi="10.1234/w.1",
                   primary_location={"landing_page_url": "https://pub.example.org/article/1", "is_oa": True,
                                     "pdf_url": "https://pub.example.org/w1.pdf"},
                   locations=[{"landing_page_url": "https://repo.example.org/item/1", "is_oa": True,
                               "pdf_url": "https://europepmc.org/articles/x.pdf"}])
    apis(net, oa=work, s2=s2_paper("s1", TITLE, doi="10.1234/w.1",
                                   openAccessPdf={"url": "https://s2.example.org/w1.pdf"}))
    net.add("pub.example.org", "/w1.pdf", pdf(WRONG))
    net.add("s2.example.org", "/w1.pdf", status(403))
    net.add("pub.example.org", "/article/1", html('<html><head><meta name="citation_pdf_url" '
                                                  'content="/files/w1-final.pdf"></head></html>'))
    net.add("pub.example.org", "/files/w1-final.pdf", pdf(RIGHT))
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net) == ["https://pub.example.org/w1.pdf", "https://s2.example.org/w1.pdf",
                              "https://pub.example.org/article/1", "https://pub.example.org/files/w1-final.pdf"]
    value, calls = state(run)
    assert value == "ok (script)"
    tries = [(c["service"], c["outcome"], c.get("identity")) for c in calls if c["service"] in ("download", "page")]
    assert tries == [("download", "wrong-paper", None), ("download", "paywalled", None), ("page", "ok", None),
                     ("download", "ok", "pass")]
    pdfs = run / "pdfs"
    assert sorted(p.name for p in pdfs.iterdir()) == ["W0001.pdf", "W0001.txt", "rejected"]
    assert [p.read_bytes() for p in (pdfs / "rejected").iterdir()] == [WRONG]
    assert TITLE in (pdfs / "W0001.txt").read_text()
    kept = [c for c in calls if c.get("identity")][-1]
    assert kept["by"] == "script" and kept["sha256"] and kept["size"] == len(RIGHT) and kept["paper"] == "W0001"


def test_record_urls_arxiv_and_doi_org_landing_pages(tmp_path, net):
    run = make(tmp_path, rec("openalex", "W1", title=TITLE, authors=["Jane Doe"], year=2019, doi="10.1234/w.1",
                             openalex="W1", url="https://town.example.gov/w.pdf"),
               rec("arxiv", "2101.00001", title=TITLE, authors=["Jane Doe"], year=2018, arxiv="2101.00001",
                   version_dois=["10.1234/w.1"], url="https://arxiv.org/abs/2101.00001v2"),
               rec("web", "abc", citation="Roe, R. (2020). Gizmos of the Rural North. Town Press.",
                   url="https://rural.example.org/gizmos.pdf"), selected="W0001\nW0002 3\n")
    apis(net)
    net.add("town.example.gov", "/w.pdf", status(404))
    net.add("arxiv.org", "/pdf/2101.00001", status(404))
    net.add("doi.org", "/10.1234/w.1", status(302, headers={"location": "https://pub.example.org/a/1"}))
    net.add("pub.example.org", "/a/1/full.pdf", pdf(RIGHT))
    net.add("pub.example.org", "/a/1", html('<a href="/a/1/full.pdf">PDF</a> <a href="https://cdn.example.net/x.pdf">'
                                            'elsewhere</a>'))
    net.add("rural.example.org", "/gizmos.pdf", pdf(WRONG))
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net) == ["https://town.example.gov/w.pdf", "https://arxiv.org/pdf/2101.00001",
                              "https://doi.org/10.1234/w.1", "https://pub.example.org/a/1",
                              "https://pub.example.org/a/1/full.pdf",        # not the link on another host
                              "https://rural.example.org/gizmos.pdf"]       # an agent's find, its paper unverified
    with Store.open(run, "status") as store:
        works = store.works()
    assert works["W0001"]["retrieval"] == "ok (script)"
    assert works["W0002"]["retrieval"] == "check"             # its title is a citation: a person confirms it


def test_a_paper_with_a_file_is_skipped_and_a_rerun_skips_lasting_answers(tmp_path, net):
    run = make(tmp_path)
    apis(net)
    net.add("doi.org", "/", status(403))
    assert lit_cli.main(["fetch", str(run)]) == 0
    value, _ = state(run)
    assert value == "missing: paywalled" and downloads(net) == ["https://doi.org/10.1234/w.1"]
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net) == ["https://doi.org/10.1234/w.1"] and state(run)[0] == "missing: paywalled"
    with Store.open(run, "status") as store:
        store.set_retrieval("W0001", "ok (library)")
    net.requests.clear()
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net) == []


def test_host_pacing_and_skipping(tmp_path, net):
    titles = [f"{t} Widget Repair Practices in Small Towns" for t in ("Early", "Later", "Rural", "Urban")]
    recs = [rec("openalex", f"W{i}", title=t, authors=["Jane Doe"], year=2019, doi=f"10.1234/w.{i}", openalex=f"W{i}")
            for i, t in enumerate(titles, 1)]
    run = make(tmp_path, *recs, selected="".join(f"W000{i}\n" for i in range(1, 5)))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.semanticscholar.org", "/", ok([]))
    net.add("api.crossref.org", "/", status(404))
    net.add("doi.org", "/", lambda req: status(302, headers={"location": "https://pub.example.org" + req["path"]}))
    net.add("pub.example.org", "/", status(403))
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert net.count("pub.example.org") == 3                             # the fourth paper's hop is skipped
    with Store.open(run, "status") as store:
        last = [c for c in store.calls() if c["service"] == "page"][-1]
        assert store.works()["W0004"]["retrieval"] == "missing: blocked"
    assert last["outcome"] == "blocked" and "skipped" in last["note"]
    assert any(1.4 < s <= 1.5 for s in net.sleeps)                      # doi.org asked again within 1.5 s


def test_a_deferred_lookup_lets_downloads_go_on_and_resume_runs_fetch_again(tmp_path, net, monkeypatch):
    run = make(tmp_path, rec("crossref", "10.1234/w.1", title=TITLE, authors=["Jane Doe"], year=2019,
                             doi="10.1234/w.1", url="https://files.example.org/w1.pdf"))
    net.add("api.openalex.org", "/works", [status(503)] * 4 + [ok({"results": []})])     # 3 retries, then deferred
    net.add("api.semanticscholar.org", "/", ok([]))
    net.add("files.example.org", "/w1.pdf", pdf(RIGHT))
    assert lit_cli.main(["fetch", str(run)]) == 75
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "ok (script)"
        assert store.queue()[0]["work"] == {"command": "fetch"}
    later = datetime.now(timezone.utc) + timedelta(minutes=11)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    assert lit_cli.main(["resume", str(run)]) == 0
    with Store.open(run, "status") as store:
        assert store.queue() == [] and net.count("files.example.org") == 1


def test_crossref_updated_by_marks_a_retraction(tmp_path, net):
    run = make(tmp_path)
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.semanticscholar.org", "/", ok([]))
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.1234/w.1", TITLE, **{
        "updated-by": [{"type": "retraction", "DOI": "10.1234/notice.1"}]})}))
    net.add("doi.org", "/", status(404))
    assert lit_cli.main(["fetch", str(run)]) == 0
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retraction"] == "retraction 10.1234/notice.1"


def test_a_scan_is_kept_with_its_first_page_and_a_check_is_listed(tmp_path, net):
    run = make(tmp_path)
    apis(net, oa=oa_work(1, TITLE, doi="10.1234/w.1",
                         primary_location={"pdf_url": "https://files.example.org/scan.pdf"}))
    from lit_fake import pdf_bytes
    net.add("files.example.org", "/scan.pdf", pdf(pdf_bytes([])))
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert state(run)[0] == "scan" and (run / "pdfs" / "W0001-p1.png").is_file()
    assert "- W0001: scan: look at pdfs/W0001-p1.png" in (run / "status.md").read_text()


def test_one_url_reached_three_ways_is_asked_once_and_counts_once(tmp_path, net):
    titles = ["Widgets in Small Towns: A Field Study", "Gizmos and Sprockets of the Rural North"]
    recs = [rec("openalex", f"W{i}", title=t, authors=["Jane Doe"], year=2019, doi=f"10.1234/W.{i}", openalex=f"W{i}")
            for i, t in enumerate(titles, 1)]
    run = make(tmp_path, *recs, selected="W0001\nW0002\n")

    def work(req):
        ids = req["params"]["filter"].removeprefix("openalex:").split("|")
        return ok({"results": [oa_work(int(i[1:]), titles[int(i[1:]) - 1], doi=f"10.1234/W.{i[1:]}",
                                       primary_location={}, locations=[
            {"landing_page_url": f"https://pub.example.org/article/{i}", "is_oa": True,
             "pdf_url": f"https://pub.example.org/{i}.pdf"},
            {"landing_page_url": f"https://doi.org/10.1234/W.{i[1:]}", "is_oa": True},
            {"landing_page_url": f"https://europepmc.org/abstract/{i}", "is_oa": True}]) for i in ids]})
    net.add("api.openalex.org", "/works", work)
    net.add("api.semanticscholar.org", "/", ok([]))
    net.add("api.crossref.org", "/", status(404))
    net.add("pub.example.org", "/article/", lambda req: html(
        f'<meta name="citation_pdf_url" content="/{req["path"].rsplit("/", 1)[1]}.pdf">'
        '<meta name="citation_pdf_url" content="https://europepmc.org/articles/x.pdf">'))
    net.add("pub.example.org", "/", status(403))
    net.add("doi.org", "/", lambda req: status(302, headers={
        "location": "https://pub.example.org/W" + req["path"].rsplit(".", 1)[1] + ".pdf"}))
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net) == ["https://pub.example.org/W1.pdf", "https://pub.example.org/article/W1",
                              "https://doi.org/10.1234/w.1",                  # OpenAlex's doi.org page left out
                              "https://pub.example.org/W2.pdf", "https://pub.example.org/article/W2",
                              "https://doi.org/10.1234/w.2"]
    with Store.open(run, "status") as store:
        works = store.works()
    assert works["W0001"]["retrieval"] == works["W0002"]["retrieval"] == "missing: paywalled"   # host not skipped


def test_leftover_temporary_files_are_removed(tmp_path, net):
    run = make(tmp_path)
    (run / "pdfs").mkdir()
    for name in (".download-abc.part", ".download-abc.png", ".inbox-xyz.part", "W0007.pdf"):
        (run / "pdfs" / name).write_text("x")
    net.add("api.openalex.org", "/works", ok({"results": []}))
    net.add("api.semanticscholar.org", "/", ok([]))
    net.add("doi.org", "/", status(404))
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert sorted(p.name for p in (run / "pdfs").iterdir()) == ["W0007.pdf"]


def test_a_persons_no_holds_for_later_fetches(tmp_path, net):
    run = make(tmp_path, rec("openalex", "W1", title=TITLE, authors=["Jane Doe"], year=2019, openalex="W1"))
    apis(net, oa=oa_work(1, TITLE, primary_location={"pdf_url": "https://files.example.org/w1.pdf"}))
    net.add("files.example.org", "/w1.pdf", pdf(paper_pdf("Widgets in Small Towns", "Rob Roe")))   # 3 of 5 words
    assert lit_cli.main(["fetch", str(run)]) == 0 and state(run)[0] == "check"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net).count("https://files.example.org/w1.pdf") == 1
    assert state(run)[0] == "missing: wrong-paper"


def test_the_bytes_that_a_person_refused_are_not_kept_from_another_url(tmp_path, net):
    run = make(tmp_path, rec("openalex", "W1", title=TITLE, authors=["Jane Doe"], year=2019, openalex="W1"))
    first = {"pdf_url": "https://files.example.org/w1.pdf"}
    apis(net, oa=oa_work(1, TITLE, primary_location=first))
    net.add("files.example.org", "/w1.pdf", pdf(RIGHT))
    net.add("copies.example.org", "/w1.pdf", pdf(RIGHT))
    assert lit_cli.main(["fetch", str(run)]) == 0 and state(run)[0] == "ok (script)"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0                  # a wrong document, found by reading
    with Store.open(run, "search") as store:
        store.add_records([rec("crossref", "x", openalex="W1", title=TITLE, url="https://copies.example.org/w1.pdf")])
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert downloads(net)[-1] == "https://copies.example.org/w1.pdf"
    value, calls = state(run)
    assert value == "missing: wrong-paper" and not list((run / "pdfs").glob("*.pdf"))
    last = [c for c in calls if c["service"] == "download"][-1]
    assert last["outcome"] == "wrong-paper" and "a person said" in last["note"]


def test_index_pages_and_doi_org_with_a_trailing_dot_are_not_landing_pages():
    recs = [rec("openalex", "W1", title=TITLE, url="https://openalex.org./W1", doi="10.1234/w.1",
                oa_landing=["https://doi.org./10.1234/w.1", "https://repo.example.org/item/1"])]
    assert lit_fetch.tries({}, recs, [])[1] == ["https://repo.example.org/item/1", "https://doi.org/10.1234/w.1"]


@pytest.mark.parametrize("point", ["before-move", "before-text", "before-retrieval"])
def test_a_fetch_stopped_while_keeping_a_file_is_finished_by_the_next(tmp_path, net, monkeypatch, point):
    run = make(tmp_path)
    apis(net, oa=oa_work(1, TITLE, doi="10.1234/w.1", primary_location={"pdf_url": "https://files.example.org/w1.pdf"}))
    net.add("files.example.org", "/w1.pdf", pdf(RIGHT))
    owner, name = {"before-move": (lit_retrieval, "keep"), "before-text": (lit_retrieval, "atomic"),
                   "before-retrieval": (lit_store.Store, "set_retrieval")}[point]
    restore = stop_at(monkeypatch, owner, name)
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["fetch", str(run)])
    restore()
    value, calls = state(run)
    (line,) = [c for c in calls if c.get("identity")]                # logged before the file moved in
    assert value == "" and line["sha256"] == hashlib.sha256(RIGHT).hexdigest()
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert state(run)[0] == "ok (script)"
    pdfs = run / "pdfs"
    assert sorted(p.name for p in pdfs.iterdir()) == ["W0001.pdf", "W0001.txt"]
    assert (pdfs / "W0001.pdf").read_bytes() == RIGHT and TITLE in (pdfs / "W0001.txt").read_text()
    assert net.count("files.example.org") == (2 if point == "before-move" else 1)   # a file that never came: again


def test_a_lone_surrogate_in_an_answer_is_replaced_not_a_crash(tmp_path, net, capsys):
    run = make(tmp_path)
    apis(net, oa=oa_work(1, TITLE + " \ud800", doi="10.1234/w.1",
                         primary_location={"pdf_url": "https://files.example.org/w\ud800.pdf"}))
    net.add("files.example.org", "/", status(404))
    net.add("doi.org", "/", status(404))
    assert lit_cli.main(["fetch", str(run)]) == 0, capsys.readouterr().err
    assert "�" in (run / "records.jsonl").read_text(encoding="utf-8")
    value, calls = state(run)
    (line,) = [c for c in calls if c["service"] == "download"]
    assert line["url"] == "https://files.example.org/w�.pdf" and line["outcome"] == "not-found"
