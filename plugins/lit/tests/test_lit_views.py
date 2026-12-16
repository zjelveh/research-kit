"""status.md, recall.md and lit status (lit spec §4, §5.3): each request counted once, what to check (retractions
first), the flow counts, each known paper's verdict and where it was found, and the budget printed, not written."""
import json

import lit_cli
import lit_limits
import lit_merge
from lit_fake import make_run, oa_work, ok, s2_paper, status
from lit_store import HEADER, Store

STRANDS = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets"

[[strand]]
id = "s2"
source = "crossref"
query = "widgets"

[[strand]]
id = "w1"
source = "web"
query = "reports on widgets"
allowance = 4
'''
TITLE = "An invented title long enough to merge"


def rec(source, sid, **f):
    return {"source": source, "source_id": sid, "fields": f}


def test_status(tmp_path):
    run = make_run(tmp_path, STRANDS, settings='languages = ["en"]\ntypes = ["article"]\n', selected="W0001 1\n")
    with Store.open(run, "search") as store:
        for outcome in ("rate-limited", "deferred", "rate-limited", "ok", "cached"):
            store.log_call(service="openalex", purpose="s1", outcome=outcome, request="r1")
        store.log_call(service="openalex", purpose="s1", outcome="not-found", request="r2")
        store.log_call(service="crossref", purpose="verify", outcome="error", request="r3")
        store.log_call(service="web", purpose="w1", outcome="deferred", request="r4", agent_status="not-searched",
                       count=0)
        store.add_records([rec("openalex", "W1", doi="10.1/a", year=2019, title=TITLE, language="en"),
                           rec("crossref", "10.1/a", doi="10.1/a", year=2020, title=TITLE),
                           rec("openalex", "W2", doi="10.1/b", language="fr", is_retracted=True),
                           rec("openalex", "W3", doi="10.1/c", language="en", type="book")], strand="s1")
        lit_merge.merge(store)
    text = (run / "status.md").read_text()
    lines = text.splitlines()
    assert lines[0] == HEADER
    for line in ("- s1 (openalex): done, 4 records, 2 requests", "- s2 (crossref): not run, 0 records, 0 requests",
                 "- w1 (web): agents: 0 found, 0 nothing, 1 not searched (0 searches), 0 records",
                 "| service | purpose | ok | deferred | not-found | error |",
                 "| crossref | verify | 0 | 0 | 0 | 1 |", "| openalex | s1 | 1 | 0 | 1 | 0 |",
                 "| web | w1 | 0 | 1 | 0 | 0 |", "cached answers: 1; rate-limited attempts: 2",
                 "- W0002: retraction (openalex)", "- W0001: year: openalex R00001 2019, crossref R00002 2020",
                 "- records identified: 4 (crossref 1, openalex 3)", "- duplicates removed: 1", "- papers: 3",
                 "- out of scope: 1 by language, 1 by type, 0 by year", "- selected: 1",
                 "- retrieved: 0; not retrieved: 1 (not tried 1)", "(none)"):
        assert line in lines, line
    assert text.index("### Retractions") < text.index("### Disagreements")


def test_status_after_a_deferral_shows_the_queued_call(tmp_path, net):
    run = make_run(tmp_path, STRANDS)
    page = ok({"meta": {"count": 600}, "results": [oa_work(i, f"Invented widget study {i}") for i in range(200)]})
    net.add("api.openalex.org", "/works", [page, status(429, "Insufficient budget", {"x-ratelimit-reset": "3600"})])
    net.add("api.crossref.org", "/works", ok({"message": {"total-results": 0, "items": []}}))
    assert lit_cli.main(["search", str(run)]) == 75
    lines = (run / "status.md").read_text().splitlines()
    s1 = next(x for x in lines if x.startswith("- s1 (openalex): "))
    assert s1.startswith("- s1 (openalex): queued until ") and s1.endswith("(daily limit), 200 records, 2 requests")
    assert any(x.startswith("- Q0001 openalex: search s1, due ") and x.endswith("(daily limit)") for x in lines)
    assert "- s2 (crossref): done, 0 records, 1 requests" in lines


S2_STRANDS = '''[[strand]]
id = "big"
source = "s2"
query = "widgets"

[[strand]]
id = "small"
source = "s2"
query = "gizmos"
'''


def test_a_strand_stopped_by_a_paging_limit_says_so(tmp_path, net):
    run = make_run(tmp_path, S2_STRANDS)

    def page(req):
        if req["params"]["query"] == "gizmos":
            return ok({"total": 2, "offset": 0, "data": [s2_paper("g1", "A gizmo paper"), s2_paper("g2", "Another")]})
        off = int(req["params"]["offset"])
        return ok({"total": 5000, "offset": off, "next": off + 100,
                   "data": [s2_paper(f"p{off + i}", f"Invented widget study {off + i}") for i in range(100)]})
    net.add("api.semanticscholar.org", "/graph/v1/paper/search", page)
    for _ in range(2):                                        # the second time from saved answers only
        assert lit_cli.main(["search", str(run)]) == 0
        lines = (run / "status.md").read_text().splitlines()
        assert ("- big (s2): done, 1000 records, 10 requests; stopped at Semantic Scholar's limit of 1,000 results "
                "(5,000 reported), not at the end of the results") in lines
        assert "- small (s2): done, 2 records, 1 requests" in lines
    assert net.count() == 11


def test_an_agent_file_ingested_twice_counts_its_status_once(tmp_path):
    run = make_run(tmp_path, STRANDS)
    f = run / "agents" / "w1-1.jsonl"
    f.write_text(json.dumps({"strand": "w1", "status": "found", "searches_used": 3}) + "\n")
    assert [lit_cli.main(["ingest", str(run), str(f)]) for _ in range(2)] == [0, 0]
    lines = (run / "status.md").read_text().splitlines()
    assert "- w1 (web): agents: 1 found, 0 nothing, 0 not searched (3 searches), 0 records" in lines


def test_a_bad_plan_is_named_in_status(tmp_path):
    run = make_run(tmp_path)
    (run / "plan.md").write_text("# no block\n")
    with Store.open(run, "merge"):
        pass
    assert "plan.md: needs exactly one" in (run / "status.md").read_text()


KNOWN = ('key,citation,title,year,first_author\nseed1,,Widgets in Towns,2019,Doe\n'
         'seed2,"Roe, R. (2018). Gizmos of the rural north.",,,\n'
         'seed3,"Poe, P. (2020). Sprocket supply in villages.",,,\n'
         'seed4,"Later, L. (2021). Not verified yet.",,,\n'
         'seed5,"Poe, P. (2020). Sprockets of the north.",,,\n')


def test_recall_lines(tmp_path):
    run = make_run(tmp_path, STRANDS, known=KNOWN)
    with Store.open(run, "verify") as store:
        store.add_records([rec("openalex", "W1", title="Widgets in Towns", year=2019, authors=["Jane Doe"])],
                          strand="s1", known="seed1")
        store.add_records([{**rec("known", "seed1", title="Widgets in Towns"), "flags": [],
                            "verify": {"verdict": "verified", "differs": [], "record": "R00001", "by": "doi"}}],
                          known="seed1")
        store.add_records([{**rec("known", "seed2", citation="Roe, R. (2018). Gizmos of the rural north."),
                            "flags": ["unverified"], "verify": {"verdict": "not found", "differs": []}}], known="seed2")
        store.add_records([rec("crossref", "10.1/g", doi="10.1/g", title="Gizmos of the Rural North", year=2018,
                               authors=["Rob Roe"])], strand="s2")
        store.add_records([{**rec("known", "seed3", citation="Poe, P. (2020). Sprocket supply in villages."),
                            "flags": ["unverified"],
                            "verify": {"verdict": "mismatch",
                                       "differs": ["first author “Poe” is not among the record's authors"]}}],
                          known="seed3")
        store.enqueue("crossref", "HTTP 503 after retries", None, {"command": "verify", "key": "seed4"}, budget=False)
        (cand,) = store.add_records([rec("crossref", "10.1/h", doi="10.1/h", title="Sprockets of the North",
                                         year=2020, authors=["Pat Smith"])])
        store.add_records([{**rec("known", "seed5", citation="Poe, P. (2020). Sprockets of the north."),
                            "flags": ["unverified"],
                            "verify": {"verdict": "partial", "differs": ["first author Pat Smith"],
                                       "candidate_record": cand}}], known="seed5")
        lit_merge.merge(store)
    lines = (run / "recall.md").read_text().splitlines()
    assert lines[0] == HEADER
    assert "- seed1: verified; W0001; found by s1" in lines
    assert "- seed2: not found; W0002 (unverified); missed; s2 found W0003 by the citation rule (verified)" in lines
    assert ("- seed3: mismatch (first author “Poe” is not among the record's authors); W0004 (unverified); missed"
            in lines)
    assert "- seed4: waiting for the queue" in lines
    assert ("- seed5: partial (first author Pat Smith); W0006 (unverified); missed; candidate W0005 "
            "(first author Pat Smith): `lit link <run> W0006 W0005` joins them") in lines


def test_lit_status_prints_the_budget_and_keeps_it_out_of_status_md(tmp_path, capsys):
    run = make_run(tmp_path)
    lit_limits.note_budget(None, {"x-ratelimit-remaining": "990", "x-ratelimit-limit": "1000",
                                  "x-ratelimit-reset": "600"})
    assert lit_cli.main(["status", str(run)]) == 0
    out = capsys.readouterr().out
    assert "OpenAlex budget (key nokey): 990 of 1000 left" in out and "OpenAlex limit: none" in out
    assert "queued calls: 0" in out and "990" not in (run / "status.md").read_text()


def test_verify_alone_identifies_nothing(tmp_path, net):
    run = make_run(tmp_path, STRANDS, known='key,citation\nk1,"Roe, R. (2018). Gizmos of the rural north."\n')
    net.add("api.crossref.org", "/works", ok({"message": {"items": [
        {"DOI": "10.1234/g.2", "title": ["Gizmos of the Rural North"], "author": [{"given": "Rob", "family": "Roe"}],
         "issued": {"date-parts": [[2018]]}, "type": "journal-article"}]}}))
    assert lit_cli.main(["verify", str(run)]) == 0
    lines = (run / "status.md").read_text().splitlines()
    assert "- records identified: 0" in lines and "- duplicates removed: 0" in lines and "- papers: 1" in lines


def test_retrieval_in_status(tmp_path):
    run = make_run(tmp_path, selected="W0001\nW0002\nW0003\nW0004\nW0005\n")
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", f"10.1/{x}", doi=f"10.1/{x}") for x in "abcde"])
        lit_merge.merge(store)
        for w, v in (("W0001", "ok (script)"), ("W0002", "check"), ("W0003", "scan"), ("W0004", "missing: paywalled")):
            store.set_retrieval(w, v)
        store.log_call(service="web", purpose="find", outcome="deferred", paper="W0004", agent_status="nothing",
                       count=2, request="a")
        store.log_call(service="web", purpose="find", outcome="deferred", paper="W0004",
                       agent_status="not-searched", count=0, request="b")         # the last word counts
    lines = (run / "status.md").read_text().splitlines()
    for line in ("- retrieved: 3 (2 waiting for `lit confirm`); not retrieved: 2 (not tried 1, paywalled 1)",
                 "- W0002: check: check pdfs/W0002.pdf, then `lit confirm <run> W0002 yes` or `no`",
                 "- W0003: scan: look at pdfs/W0003-p1.png, then `lit confirm <run> W0003 yes` or `no`",
                 "- agents: 0 found, 0 nothing, 1 not searched (0 searches)", "- not searched: W0004"):
        assert line in lines, line


def test_the_resend_list_holds_only_selected_papers_without_a_file(tmp_path):
    run = make_run(tmp_path, selected="W0001\nW0002\nW0003\n")
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", f"10.1/{x}", doi=f"10.1/{x}") for x in "abcd"])
        lit_merge.merge(store)
        for w in ("W0001", "W0002", "W0003", "W0004"):
            store.log_call(service="web", purpose="find", outcome="deferred", paper=w, agent_status="not-searched",
                           count=0, request=w)
        store.set_retrieval("W0002", "ok (library)")             # filed since: not resent
        store.set_retrieval("W0003", "missing: paywalled")
    lines = (run / "status.md").read_text().splitlines()
    assert "- agents: 0 found, 0 nothing, 4 not searched (0 searches)" in lines           # W0004: no longer selected
    assert "- not searched: W0001, W0003" in lines
