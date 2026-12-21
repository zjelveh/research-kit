"""lit ingest for web strands (lit spec §5.2): status lines recorded so `not-searched` can be resent; each citation
resolved by Crossref or OpenAlex and confirmed by the citation rule, or kept as an unverified web record."""
import json

import pytest

import lit_cli
from lit_fake import cr_item, make_run, oa_work, ok, status
from lit_store import Store

WEB = '''[[strand]]
id = "w1"
source = "web"
query = "state reports on widgets"
allowance = 4
'''
AGENT = "\n".join([
    json.dumps({"strand": "w1", "citation": "Roe, R. (2018). Gizmos of the rural north. Rural Review, 3, 1-9.",
                "url": "https://example.org/gizmos", "kind": "article", "note": "author page"}),
    json.dumps({"strand": "w1", "citation": "State Widget Office (2021). Annual widget report 2021.",
                "url": "https://example.gov/widgets-2021.pdf", "kind": "report", "note": ""}),
    "not json at all",
    json.dumps({"strand": "w1", "status": "found", "searches_used": 3})]) + "\n"


def routes(net):
    net.add("api.crossref.org", "/works", lambda req: ok({"message": {"items": [
        cr_item("10.1234/g.2", "Gizmos of the Rural North", [("Rob", "Roe")], 2018)]
        if "gizmos" in req["params"].get("query.bibliographic", "").lower() else []}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))


@pytest.fixture
def run(tmp_path):
    r = make_run(tmp_path, WEB)
    (r / "agents" / "w1-1.jsonl").write_text(AGENT)
    return r


def test_ingest_resolves_citations_or_keeps_them_unverified(run, net, capsys):
    routes(net)
    assert lit_cli.main(["ingest", str(run), str(run / "agents" / "w1-1.jsonl")]) == 0
    with Store.open(run, "status") as store:
        recs = {r["source"]: r for r in store.records()}
        (call,) = [c for c in store.calls() if c["service"] == "web" and c.get("agent_status")]
    assert set(recs) == {"crossref", "web"}
    assert recs["crossref"]["strands"] == ["w1"] and recs["crossref"]["fields"]["doi"] == "10.1234/g.2"
    web = recs["web"]
    assert web["flags"] == ["unverified"] and web["strands"] == ["w1"]
    assert web["fields"] == {"citation": "State Widget Office (2021). Annual widget report 2021.",
                             "url": "https://example.gov/widgets-2021.pdf", "type": "report"}
    assert (call["outcome"], call["agent_status"], call["count"], call["purpose"]) == ("ok", "found", 3, "w1")
    assert "w1-1.jsonl:3: " in capsys.readouterr().err


@pytest.mark.parametrize("st,outcome", [("found", "ok"), ("nothing", "not-found"), ("not-searched", "deferred")])
def test_status_lines_are_recorded_so_not_searched_can_be_resent(run, st, outcome):
    f = run / "agents" / "w1-2.jsonl"
    f.write_text(json.dumps({"strand": "w1", "status": st, "searches_used": 0}) + "\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    with Store.open(run, "status") as store:
        (c,) = [c for c in store.calls() if c.get("agent_status")]
    assert (c["outcome"], c["agent_status"], c["purpose"]) == (outcome, st, "w1")


def test_every_file_is_logged_as_its_strand_s_and_counted_nowhere(run, net):
    """So calls.jsonl says which strands agents ran (screening spec §8), also when a file has no status line."""
    routes(net)
    f = run / "agents" / "w1-1.jsonl"
    lit_cli.main(["ingest", str(run), str(f)])
    text = (run / "status.md").read_text()
    assert "| web | w1 | 1 | 0 |" in text and "- w1 (web): agents: 1 found, 0 nothing, 0 not searched (3 searches)" in text
    f.write_text("\n".join(AGENT.splitlines()[:2]) + "\n")                    # its agent wrote no status line
    with Store.open(run, "status") as store:
        before = store.calls()
    lit_cli.main(["ingest", str(run), str(f)])
    with Store.open(run, "status") as store:
        new = store.calls()[len(before):]
    assert [(c["service"], c["purpose"], c["outcome"], c["file"]) for c in new if c["service"] == "web"] == [
        ("web", "w1", "ok", "agents/w1-1.jsonl")]
    assert not any(k in c for c in new for k in ("agent_status", "count") if c["service"] == "web")
    again = (run / "status.md").read_text()
    for head in ("## Strands", "## Calls", "## Find-copy agents"):
        assert again.split(head)[1].split("\n## ")[0].split("cached answers")[0] == \
            text.split(head)[1].split("\n## ")[0].split("cached answers")[0], head


def test_a_deferred_citation_creates_no_record_and_queues_the_file(run, net):
    net.add("api.crossref.org", "/works", status(503))
    assert lit_cli.main(["ingest", str(run), str(run / "agents" / "w1-1.jsonl")]) == 76
    with Store.open(run, "status") as store:
        assert store.records() == []
        assert store.queue()[0]["work"] == {"command": "ingest", "file": "agents/w1-1.jsonl"}


def test_a_file_outside_the_run_is_refused(run, tmp_path, capsys):
    outside = tmp_path / "elsewhere.jsonl"
    outside.write_text(AGENT)
    assert lit_cli.main(["ingest", str(run), str(outside)]) == 2
    assert "is outside the run folder" in capsys.readouterr().err


def test_a_rerun_adds_no_rows_and_asks_nothing(run, net):
    routes(net)
    f = run / "agents" / "w1-1.jsonl"
    lit_cli.main(["ingest", str(run), str(f)])
    before, asked = (run / "records.jsonl").read_text(), len(net.requests)
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    assert (run / "records.jsonl").read_text() == before and len(net.requests) == asked


def test_a_find_holding_line_separators_is_one_line(run, net):
    routes(net)
    note = "page 2\u2028of the report\u2029see\u0085also"
    f = run / "agents" / "w1-3.jsonl"
    f.write_text(json.dumps({"strand": "w1", "citation": "State Widget Office (2022). Widget report.",
                             "url": "https://example.org/r", "kind": "report", "note": note},
                            ensure_ascii=False) + "\n", encoding="utf-8")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    with Store.open(run, "status") as store:
        (web,) = store.records()
    assert web["fields"]["note"] == note


def test_a_find_whose_lookup_doesnt_answer_writes_nothing_and_queues_the_file(run, net, capsys):
    f = run / "agents" / "w1-1.jsonl"
    net.add("api.crossref.org", "/works", status(400))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    assert lit_cli.main(["ingest", str(run), str(f)]) == 2
    with Store.open(run, "status") as store:
        assert store.records() == [] and [bool(c.get("agent_status")) for c in store.calls()
                                           if c["service"] == "web"] == [False, True]
        (entry,) = store.queue()
        assert entry["work"] == {"command": "ingest", "file": "agents/w1-1.jsonl"} and entry["attempts"] == 1
    net.routes.clear()
    routes(net)
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    with Store.open(run, "status") as store:
        assert store.queue() == [] and sorted(r["source"] for r in store.records()) == ["crossref", "web"]


@pytest.mark.parametrize("url", ["https://example.org/doi/10.1234/d.9?download=true",
                                 "https://example.org/doi/10.1234/d.9#section-2",
                                 "https://example.org/doi/pdf/10.1234/d.9.pdf"])
def test_a_doi_in_a_url_drops_its_query_fragment_and_pdf(run, net, url):
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    net.add("api.openalex.org", "/works", ok({"results": []}))
    f = run / "agents" / "w1-4.jsonl"
    f.write_text(json.dumps({"strand": "w1", "citation": "Doe, J. (2020). Downloaded widgets.", "url": url,
                             "kind": "article"}) + "\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    (doi_call,) = [r for r in net.requests if "/works/https://doi.org/" in r["path"]]
    assert doi_call["path"].endswith("/works/https://doi.org/10.1234/d.9")


def test_a_doi_that_finds_nothing_falls_back_to_the_title_search(run, net):
    net.add("api.crossref.org", "/works", ok({"message": {"items": []}}))
    net.add("api.openalex.org", "/works/https://doi.org/", status(404))
    net.add("api.openalex.org", "/works", ok({"results": [oa_work(4, "Downloaded widgets in towns", ["Jane Doe"],
                                                                  2020, "10.1234/d.10")]}))
    f = run / "agents" / "w1-5.jsonl"
    f.write_text(json.dumps({"strand": "w1", "citation": "Doe, J. (2020). Downloaded widgets in towns.",
                             "url": "https://doi.org/10.1234/d.9", "kind": "article"}) + "\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    with Store.open(run, "status") as store:
        (r,) = store.records()
    assert (r["source"], r["fields"]["doi"]) == ("openalex", "10.1234/d.10")


def test_a_malformed_status_or_line_is_skipped_and_the_rest_go_on(run, capsys):
    f = run / "agents" / "w1-4.jsonl"
    f.write_bytes(b"\n".join([json.dumps({"strand": "w1", "status": ["found"]}).encode(), b"[" * 100_000,
                              b'{"strand": "w1", "note": "\xff\xfe"}',
                              json.dumps({"strand": "w1", "status": "nothing", "searches_used": 1}).encode()]) + b"\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    err = capsys.readouterr().err
    assert "w1-4.jsonl:1: a status other than found, nothing or not-searched; skipped" in err
    assert "w1-4.jsonl:2: not a find or status line; skipped" in err and "1 line not in UTF-8; skipped" in err
    with Store.open(run, "status") as store:
        assert [c["agent_status"] for c in store.calls() if "agent_status" in c] == ["nothing"]


def test_a_line_with_a_lone_surrogate_is_skipped(run, net, capsys):
    routes(net)
    f = run / "agents" / "w1-9.jsonl"
    f.write_text('{"strand": "w1", "citation": "Widget report \\ud800 2021", "url": "https://example.gov/w.pdf"}\n'
                 + json.dumps({"strand": "w1", "status": "nothing", "searches_used": 1}) + "\n")
    assert lit_cli.main(["ingest", str(run), str(f)]) == 0
    assert "w1-9.jsonl:1: not a find or status line; skipped" in capsys.readouterr().err
    with Store.open(run, "status") as store:
        assert [c["agent_status"] for c in store.calls() if "agent_status" in c] == ["nothing"]


def test_find_dois_finds_every_doi():
    import lit_ingest
    text = ("See doi:10.5555/w.1. and https://doi.org/10.5555/w.2?x=1, then 10.5555/W.3.pdf;\n"
            "and once more 10.5555/w.1 here.")
    assert lit_ingest.find_dois(text) == ["10.5555/w.1", "10.5555/w.2", "10.5555/w.3"]
    assert lit_ingest.find_doi(text) == "10.5555/w.1"
    assert lit_ingest.find_dois("no DOI here") == [] and lit_ingest.find_doi("no DOI here") is None
