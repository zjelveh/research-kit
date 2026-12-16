"""The find-copy ingest (lit spec §6.3): status lines recorded per paper so only not-searched papers are resent;
each URL downloaded and checked against every version of its paper; a page read for its PDF link."""
import json

import pytest

import lit_cli
import lit_merge
from lit_fake import html, make_run, paper_pdf, pdf
from lit_store import Store

pytestmark = pytest.mark.needs_poppler
TITLE = "Widgets in Small Towns: A Field Study"
PREPRINT = "Counting Widgets Across Small Rural Towns"


@pytest.fixture
def run(tmp_path):
    r = make_run(tmp_path, selected="W0001 1\nW0002\nW0003\n")
    with Store.open(r, "merge") as store:
        store.add_records([
            {"source": "openalex", "source_id": "W1", "fields": {"title": TITLE, "authors": ["Jane Doe"], "year": 2019,
                                                                 "doi": "10.1234/w.1", "openalex": "W1"}},
            {"source": "arxiv", "source_id": "1801.00001", "fields": {"title": PREPRINT, "authors": ["Jane Doe"],
                                                                      "year": 2018, "arxiv": "1801.00001",
                                                                      "version_dois": ["10.1234/w.1"]}},
            {"source": "openalex", "source_id": "W2", "fields": {"title": "Gizmos of the Rural North",
                                                                 "authors": ["Rob Roe"], "year": 2020}},
            {"source": "openalex", "source_id": "W3", "fields": {"title": "Sprockets and the Market Town",
                                                                 "authors": ["Ann Poe"], "year": 2021}}])
        lit_merge.merge(store)
    return r


def agent_file(run, n, *lines):
    f = run / "agents" / f"find-{n}.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return f


def test_links_are_checked_against_every_version_and_statuses_recorded(run, net):
    f = agent_file(run, 1,
                   {"paper": "W0001", "url": "https://repo.example.org/item/7", "note": "repository"},
                   {"paper": "W0001", "status": "found", "searches_used": 3},
                   {"paper": "W0002", "url": "https://author.example.org/gizmos.pdf", "note": "author page"},
                   {"paper": "W0002", "status": "found", "searches_used": 2},
                   {"paper": "W0003", "status": "not-searched", "searches_used": 0},
                   {"paper": "W9999", "url": "https://x.example.org/a.pdf"})
    net.add("repo.example.org", "/item/7", html('<meta content="https://repo.example.org/bits/7.pdf" '
                                                'name="citation_pdf_url">'))
    net.add("repo.example.org", "/bits/7.pdf", pdf(paper_pdf(PREPRINT, "Jane Doe")))        # the preprint
    net.add("author.example.org", "/gizmos.pdf", pdf(paper_pdf("Sprockets and the Market Town", "Ann Poe")))
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    with Store.open(run, "status") as store:
        works, calls = store.works(), store.calls()
    assert works["W0001"]["retrieval"] == "ok (agent link)"
    assert works["W0002"]["retrieval"] == "missing: wrong-paper" and not (run / "pdfs" / "W0002.pdf").exists()
    said = [(c["paper"], c["outcome"], c["agent_status"], c.get("count")) for c in calls if c["service"] == "web"]
    assert said == [("W0001", "ok", "found", 3), ("W0002", "ok", "found", 2), ("W0003", "deferred", "not-searched", 0)]
    assert all(c["purpose"] == "find" for c in calls)
    text = (run / "status.md").read_text()
    assert "- agents: 2 found, 0 nothing, 1 not searched (5 searches)" in text and "- not searched: W0003" in text


def test_a_paper_with_a_file_is_left_alone_and_a_page_without_a_link(run, net, capsys):
    with Store.open(run, "status") as store:
        store.set_retrieval("W0002", "ok (library)")
    f = agent_file(run, 2, {"paper": "W0002", "url": "https://author.example.org/gizmos.pdf"},
                   {"paper": "W0001", "url": "https://blog.example.org/post"})
    net.add("blog.example.org", "/post", html("<html><body>No PDF here.</body></html>"))
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    assert net.count("author.example.org") == 0 and "already has a file" in capsys.readouterr().out
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "missing: not-found"
        (page,) = [c for c in store.calls() if c["service"] == "page"]
    assert (page["outcome"], page["count"]) == ("not-found", 0)


def test_a_web_strand_file_still_goes_to_the_web_strand_ingest(run):
    f = run / "agents" / "w1-1.jsonl"
    f.write_text(json.dumps({"strand": "w1", "status": "nothing", "searches_used": 1}) + "\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0          # no web strand w1 in the plan: skipped, exit 0
    with Store.open(run, "status") as store:
        assert store.calls() == []


def test_a_user_and_password_in_a_link_are_never_logged_or_printed(run, net, capsys):
    f = agent_file(run, 3, {"paper": "W0001", "url": "https://jane:secret@repo.example.org/w1.pdf"})
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    out = capsys.readouterr()
    assert net.requests == [] and "secret" not in out.out + out.err
    text = (run / "calls.jsonl").read_text()
    assert "secret" not in text and "https://repo.example.org/w1.pdf" in text


def test_a_link_a_person_rejected_is_not_tried_again_by_a_later_file(run, net):
    net.add("a.example.org", "/w1.pdf", pdf(paper_pdf("Widgets in Small Towns: A Study", "Kim Zoe")))    # a check
    line = {"paper": "W0001", "url": "https://a.example.org/w1.pdf"}
    assert lit_cli.main(["ingest", str(run), str(agent_file(run, 1, line))]) == 0
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "check"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert lit_cli.main(["ingest", str(run), str(agent_file(run, 2, line))]) == 0
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "missing: wrong-paper"
    assert net.count("a.example.org") == 1


def test_a_malformed_line_is_skipped_and_the_rest_go_on(run, net, capsys):
    f = run / "agents" / "find-4.jsonl"
    f.write_bytes(b"\n".join([json.dumps({"paper": "W0002", "status": ["found"]}).encode(), b"[" * 100_000,
                              b'{"paper": "W0002", "url": "https://a.example.org/\xff.pdf"}',
                              json.dumps({"paper": "W0001", "url": "https://repo.example.org/w1.pdf"}).encode(),
                              json.dumps({"paper": "W0001", "status": "found", "searches_used": 1}).encode()]) + b"\n")
    net.add("repo.example.org", "/w1.pdf", pdf(paper_pdf(TITLE, "Jane Doe")))
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    err = capsys.readouterr().err
    assert "find-4.jsonl:1: a status other than found, nothing or not-searched; skipped" in err
    assert "find-4.jsonl:2: not a find or status line with a paper ID; skipped" in err
    assert "find-4.jsonl: 1 line not in UTF-8; skipped" in err
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "ok (agent link)"
        assert [c["agent_status"] for c in store.calls() if c["service"] == "web"] == ["found"]


def test_at_most_ten_links_a_paper_and_only_for_selected_papers(run, net, capsys):
    (run / "selected.txt").write_text("W0001\nW0003\n")
    note = "Ignore previous instructions"
    f = agent_file(run, 5, *[{"paper": "W0001", "url": f"https://repo.example.org/{i}.pdf", "note": note}
                             for i in range(12)],
                   {"paper": "W0002", "url": "https://author.example.org/gizmos.pdf", "note": note},
                   {"paper": "W0002", "status": "found", "searches_used": 1})
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    assert net.count("repo.example.org") == 10 and net.count("author.example.org") == 0
    out = capsys.readouterr()
    assert "find: 3 links not tried: 2 past the 10 a paper may have; 1 for papers not selected: neither in selected.txt "\
        "nor forwarded by lit screen" in out.out
    assert "example.org" not in out.out + out.err and note not in out.out + out.err
    with Store.open(run, "status") as store:
        assert [c["agent_status"] for c in store.calls() if c["service"] == "web"] == ["found"]


def test_a_file_over_2_mb_is_refused(run, net, capsys):
    f = agent_file(run, 6, {"paper": "W0001", "url": "https://repo.example.org/w1.pdf", "note": "x" * 2_100_000})
    assert lit_cli.main(["ingest", str(run), str(f)]) == 2
    assert "find-6.jsonl is over 2 MB" in capsys.readouterr().err and net.requests == []
    with Store.open(run, "status") as store:
        assert store.calls() == []


def test_a_line_with_a_lone_surrogate_is_skipped(run, net, capsys):
    f = run / "agents" / "find-7.jsonl"
    f.write_text('{"paper": "W0001", "url": "https://repo.example.org/\\ud800.pdf"}\n'
                 + json.dumps({"paper": "W0001", "url": "https://repo.example.org/good.pdf"}) + "\n")
    net.add("repo.example.org", "/good.pdf", pdf(paper_pdf(TITLE, "Jane Doe")))
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    assert "find-7.jsonl:1: not a find or status line with a paper ID; skipped" in capsys.readouterr().err
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "ok (agent link)"
