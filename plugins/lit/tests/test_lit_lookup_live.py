"""check_bib.py --lookup after the first live run (references spec §10, "After the live run"): a DOI record with
placeholder or other authors, and journals OpenAlex covers only in part. Offline, as in test_bib_lookup.py."""
import json
from datetime import timedelta
from urllib.parse import urlparse

import pytest

import lit_kit  # noqa: F401 - the kit's scripts and test helpers on sys.path
import lit_lookup as bib_lookup
from test_lit_lookup import Net, judge, online, project, run, source_id, summary, work  # noqa: F401

TITLE = "Compelling Appearance in Court: Administration of Bail in Philadelphia"
FOOTE = ("@article{foote_1954, author = {Foote, Caleb}, title = {%s}, journal = {University of Pennsylvania Law "
         "Review}, year = {1954}, doi = {10.2307/3309895}}" % TITLE)


def foote(authors, year=1954):
    return work(TITLE, authors, year, "University of Pennsylvania Law Review", "10.2307/3309895")


# --- 1. a DOI record with placeholder or other authors ----------------------------------------------------------
def test_the_foote_case(tmp_path, capsys, online):
    """The live run's false mismatch: OpenAlex's only author for the JSTOR DOI is 'Editors,'."""
    online(Net(dois={"10.2307/3309895": foote(["Editors,"])}))
    code, out, _ = run(project(tmp_path, FOOTE), capsys, "-v")
    assert code == 0 and "1 verified" in summary(out)
    assert "verified: foote_1954: the record lists no authors, not compared" in out.splitlines()


@pytest.mark.parametrize("junk", ["Editors,", "The Editors", "Anonymous", "[Anonymous]", "Unknown", "No author",
                                  "editors.", "(Anonymous)", "Editor", "Anon.", "N/A"])
def test_placeholder_authors_are_no_authors(junk):
    r = judge(FOOTE, foote([junk]), "doi")
    assert r["verdict"] == "verified" and r["notes"] == ["the record lists no authors, not compared"], junk
    assert r["record"]["authors"] == []
    r = judge(FOOTE, foote([junk, "Caleb Foote"]), "doi")
    assert r["verdict"] == "verified" and r["notes"] == [] and r["record"]["authors"] == ["Caleb Foote"]


def test_a_real_name_that_contains_a_placeholder_word_is_kept():
    assert bib_lookup.record_of(foote(["Unknown Smith", "Anonymous Editors Group"]))["authors"] == \
        ["Unknown Smith", "Anonymous Editors Group"]


def test_through_a_doi_the_same_work_with_other_authors_is_partial(tmp_path, capsys, online):
    online(Net(dois={"10.2307/3309895": foote(["Jane Roe", "John Doe", "Ann Third"], 1955)}))
    code, out, _ = run(project(tmp_path, FOOTE), capsys)
    assert code == 0
    assert out.splitlines()[0].startswith("partial: foote_1954: the record lists other authors: Jane Roe, John Doe; "
                                          f"the record: {TITLE}, Jane Roe et al., 1955")
    r = judge(FOOTE, foote(["Jane Roe"]), "doi")
    assert r["verdict"] == "partial" and r["reasons"] == [] and r["notes"] == ["the record lists other authors: Jane Roe"]


def test_other_authors_and_another_year_through_a_doi_is_still_a_mismatch():
    assert judge(FOOTE, foote(["Jane Roe"], 1970), "doi")["verdict"] == "mismatch"


def test_other_authors_by_title_search_is_still_a_mismatch():
    assert judge(FOOTE, foote(["Jane Roe"]), "title")["verdict"] == "mismatch"


# --- 2. journals OpenAlex covers only in part ------------------------------------------------------------------------
FP = "@article{fp, author = {Doe, Jane}, title = {Pretrial Supervision in Practice}, journal = {Federal Probation}, " \
     "year = {%s}}\n"


def coverage_calls(net):
    return [p for u, p, _ in net.calls if "has_doi" in p.get("filter", "")]


def test_a_journal_without_dois_that_year_is_covered_only_in_part(tmp_path, capsys, online):
    """The live run's false `not found`: Federal Probation registers no DOIs."""
    online(Net(sources={"Federal Probation": ["Federal Probation"]}, coverage={"Federal Probation": 0}))
    code, out, _ = run(project(tmp_path, FP % 2009), capsys)
    assert code == 0
    assert out.splitlines()[0] == "not confirmed: fp (article): OpenAlex covers Federal Probation only in part"


def test_a_journal_with_dois_that_year_gives_not_found(tmp_path, capsys, online):
    online(Net(sources={"Federal Probation": ["Federal Probation"]}, coverage={"Federal Probation": 12}))
    code, out, _ = run(project(tmp_path, FP % 2024), capsys)
    assert code == 1 and out.splitlines()[0] == "not found: fp (article, Federal Probation)"


def test_an_entry_without_a_year_is_not_confirmed(tmp_path, capsys, online):
    net = online(Net(sources={"Federal Probation": ["Federal Probation"]}, coverage={"Federal Probation": 12}))
    code, out, _ = run(project(tmp_path, FP.replace(", year = {%s}", "")), capsys)
    assert code == 0
    assert out.splitlines()[0] == "not confirmed: fp (article): OpenAlex covers Federal Probation only in part"
    assert coverage_calls(net) == []


def test_the_coverage_query_sends_only_the_source_id_and_year(tmp_path, capsys, online, monkeypatch):
    net = online(Net(sources={"Federal Probation": ["Federal Probation"]}, coverage={"Federal Probation": 0}))
    run(project(tmp_path, FP % 2009), capsys)
    sid = source_id("Federal Probation")
    assert coverage_calls(net) == [{"filter": f"primary_location.source.id:{sid},publication_year:2009,has_doi:true",
                                    "per-page": "1"}]
    assert [urlparse(u).path for u, p, _ in net.calls if "has_doi" in p.get("filter", "")] == ["/works"]
    monkeypatch.setenv("OPENALEX_API_KEY", "k-1")
    net.calls.clear()
    run(project(tmp_path / "b", FP % 2010), capsys)
    assert coverage_calls(net)[0]["api_key"] == "k-1" and set(coverage_calls(net)[0]) == {"filter", "per-page", "api_key"}


def test_the_coverage_is_asked_once_per_venue_and_year_and_cached(tmp_path, capsys, online, monkeypatch):
    net = online(Net(sources={"Federal Probation": ["Federal Probation"], "Criminology": ["Criminology"]},
                     coverage={"Federal Probation": 0, "Criminology": 5}))
    bib = "".join(FP.replace("{fp,", f"{{fp{i},").replace("Pretrial", f"Pretrial {i}") % y
                  for i, y in enumerate((2009, 2009, 2024))) + \
        "@article{cr, author = {Doe, Jane}, title = {A Ghost}, journal = {Criminology}, year = {2009}}\n"
    p = project(tmp_path, bib)
    run(p, capsys)
    asked = sorted(c["filter"].split(",")[:2][1] + " " + c["filter"].split(",")[0][-4:] for c in coverage_calls(net))
    assert len(coverage_calls(net)) == 3, asked             # FP 2009 once, FP 2024, Criminology 2009
    net.calls.clear()
    run(p, capsys)
    assert net.calls == []                                     # all from the cache
    now = bib_lookup._now()
    monkeypatch.setattr(bib_lookup, "_now", lambda: now + timedelta(days=15))
    net.calls.clear()
    run(p, capsys)                                             # the entries' 14 days are over: looked up again
    again = {c["filter"].split(",")[0].split(":", 1)[1] for c in coverage_calls(net)}
    assert again == {source_id("Federal Probation")}         # a count of 0 lasts 14 days, others 180
    monkeypatch.setattr(bib_lookup, "_now", lambda: now + timedelta(days=181))
    net.calls.clear()
    run(p, capsys)
    assert {c["filter"].split(",")[0].split(":", 1)[1] for c in coverage_calls(net)} == \
        {source_id("Federal Probation"), source_id("Criminology")}


def test_a_search_mismatch_in_a_journal_covered_only_in_part_does_not_exit_one(tmp_path, capsys, online):
    rec = work("Pretrial Supervision in Practice", ["Pat Other"], 2009)
    for count, code in ((0, 0), (4, 1)):
        online(Net(titles={"pretrial supervision": [rec]}, sources={"Federal Probation": ["Federal Probation"]},
                   coverage={"Federal Probation": count}))
        got, out, _ = run(project(tmp_path / str(count), FP % 2009), capsys, "--refresh")
        assert got == code and out.startswith("mismatch: fp: first author “Doe, Jane”"), (count, out)


@pytest.mark.parametrize("answer,verdict,code", [((200, "[1]"), "not confirmed: fp (article): venue not checked", 0),
                                                 ((200, '{"meta": {}}'), "not confirmed: fp (article): venue not checked",
                                                  0),
                                                 ((0, ""), "unchecked: fp: api.openalex.org unreachable", 2)])
def test_an_unreadable_coverage_answer_and_an_outage(tmp_path, capsys, online, answer, verdict, code):
    net = Net(sources={"Federal Probation": ["Federal Probation"]})

    def fetch(url, params, headers):
        return answer if "has_doi" in params.get("filter", "") else net(url, params, headers)
    online(fetch)
    got, out, _ = run(project(tmp_path, FP % 2009), capsys)
    assert got == code and out.splitlines()[0] == verdict


def test_the_rules_version_was_raised_after_the_live_run():
    assert bib_lookup.RULES_VERSION >= 4
