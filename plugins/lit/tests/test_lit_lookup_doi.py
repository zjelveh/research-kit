"""check_bib.py --lookup when OpenAlex answers an entry's DOI with another DOI's record (lit spec §7.1): Crossref's
record of the DOI stands in, the record OpenAlex answered with is never taken (an arXiv DOI goes to the arXiv id step,
and its record stays in the searches), and a record that answers for the DOI (its own, a version's, an arXiv DOI's
published version) is judged as before, with no Crossref call. Offline, as in test_lit_lookup.py, whose replayed
network and helpers these tests use."""
import json
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import pytest

import lit_kit  # noqa: F401 - the kit's scripts and test helpers on sys.path
import lit_lookup as bib_lookup
import lit_match
import lit_paths
from build_fixture import write
from lit_fake import cr_item, oa_work
from test_lit_lookup import (EVERY_VERDICT, Net, cache_files, every_verdict_net, online, project, run,  # noqa: F401
                             summary)

CROSSREF = "api.crossref.org"
BOOK = ("@book{k1, author = {Doe, Jane}, title = {The Invented Theory of Widgets}, publisher = {Town Press}, "
        "year = {1967}, doi = {10.1234/b.1}}\n")
REVIEW = oa_work(3, "The Invented Theory of Widgets: Strategies for Town Research", ["Jane Doe", "Rob Roe", "Sam Poe"],
                 1968, "10.1234/r.2")                     # a review OpenAlex merged with the book: one more author
BOOK_CR = cr_item("10.1234/b.1", "The Invented Theory of Widgets", [("Jane", "Doe"), ("Rob", "Roe")], 1967, kind="book")
BOOK_OA = oa_work(9, "The Invented Theory of Widgets", ["Jane Doe"], 1967, type="book")
SECOND = ("@book{k2, author = {Roe, Rob}, title = {Sprockets of the Rural North}, publisher = {Town Press}, "
          "year = {1970}, doi = {10.1234/b.3}}\n")
SECOND_REVIEW = oa_work(7, "Sprockets of the Rural North: A Review", ["Rob Roe", "Sam Poe"], 1971, "10.1234/r.4")
SECOND_CR = cr_item("10.1234/b.3", "Sprockets of the Rural North", [("Rob", "Roe")], 1970, kind="book")
SECOND_OA = oa_work(8, "Sprockets of the Rural North", ["Rob Roe"], 1970, type="book")
TITLE = "Widgets in Small Towns"
ARTICLE = ("@article{a1, author = {Doe, Jane}, title = {Widgets in Small Towns}, journal = {%s}, year = {2019}, "
           "doi = {10.1234/w.1}}\n")
MERGED = oa_work(4, TITLE, ["Jane Doe", "Ann Other"], 2019, "10.1234/c.9")    # a comment OpenAlex merged with it
ARTICLE_OA = oa_work(5, TITLE, ["Jane Doe"], 2019)
STOOD_IN = "OpenAlex answered the DOI with another DOI (10.1234/r.2); judged on Crossref's record"
NO_RECORD = "OpenAlex answered the DOI with another DOI (10.1234/r.2), and Crossref has no record of it"
NO_RECORD_C = "OpenAlex answered the DOI with another DOI (10.1234/c.9), and Crossref has no record of it"


def crossref_calls(net):
    return [(urlparse(u), p) for u, p, _ in net.calls if urlparse(u).hostname == CROSSREF]


def cached():
    """The cached verdicts, without the venue lookups (sources/)."""
    return [json.loads(f.read_text()) for f in cache_files() if "sources" not in f.parts]


def test_the_lookup_and_verify_share_one_rule():
    assert bib_lookup.answers is lit_match.answers and bib_lookup.norm_doi is lit_match.norm_doi


# --- Crossref stands in -----------------------------------------------------------------------------------------
def test_a_doi_answered_with_another_doi_is_judged_on_crossrefs_record(tmp_path, capsys, online):
    """A book's DOI answered with a review's record (another DOI, the same title and first author)."""
    net = online(Net(dois={"10.1234/b.1": REVIEW}, crossref={"10.1234/b.1": BOOK_CR},
                     titles={"invented theory": [REVIEW]}))
    code, out, _ = run(project(tmp_path, BOOK), capsys, "-v")
    assert code == 0 and "1 verified" in summary(out)
    assert f"verified: k1: {STOOD_IN}" in out.splitlines()
    assert [p.path for p, _ in crossref_calls(net)] == ["/works/10.1234/b.1"]
    (res,) = cached()
    assert (res["by"], res["record"]["doi"], res["record"]["title"], res["answered_doi"]) == \
        ("doi", "10.1234/b.1", "The Invented Theory of Widgets", None)


def test_crossrefs_record_of_another_work_is_the_dois_own_mismatch(tmp_path, capsys, online):
    """Crossref's record is judged by the usual rules: a record of another work is the DOI leading to another work."""
    other = cr_item("10.1234/b.1", "A Different Book on Fish", [("Ann", "Other")], 1950, kind="book")
    online(Net(dois={"10.1234/b.1": REVIEW}, crossref={"10.1234/b.1": other}, titles={"invented theory": [REVIEW]}))
    code, out, _ = run(project(tmp_path, BOOK), capsys)
    assert code == 1
    assert out.splitlines()[0] == "not found: k1 (book): its DOI leads to another work: “A Different Book on Fish”"


@pytest.mark.parametrize("found", [[REVIEW], [REVIEW, BOOK_OA]], ids=["the review alone", "and the book"])
def test_a_book_whose_doi_crossref_has_no_record_of_is_left_to_the_searches(tmp_path, capsys, online, found):
    """Crossref answers 404: the DOI step found nothing, and the title search leaves the review out."""
    online(Net(dois={"10.1234/b.1": REVIEW}, titles={"invented theory": found}))
    code, out, _ = run(project(tmp_path, BOOK), capsys)
    assert code == 0
    if len(found) == 1:
        assert out.splitlines()[0] == f"not confirmed: k1 (book): {NO_RECORD}; open https://doi.org/10.1234/b.1"
    else:
        assert out.splitlines()[0] == (f"partial: k1: {NO_RECORD}; matched by title instead; the record: "
                                       "The Invented Theory of Widgets, Jane Doe, 1967, Town Studies, "
                                       "https://example.org/w9")
    assert "Strategies for Town Research" not in out and "DOI not in OpenAlex" not in out
    (res,) = cached()
    assert (res["answered_doi"], res["doi_unknown"]) == ("10.1234/r.2", False)


@pytest.mark.parametrize("found", [[MERGED], [MERGED, ARTICLE_OA]], ids=["the merged record alone", "and the article"])
def test_an_article_in_a_known_venue_whose_doi_crossref_has_no_record_of(tmp_path, capsys, online, found):
    online(Net(dois={"10.1234/w.1": MERGED}, titles={"widgets in small towns": found},
               sources={"Town Studies": ["Town Studies"]}))
    code, out, _ = run(project(tmp_path, ARTICLE % "Town Studies"), capsys)
    if len(found) == 1:
        assert code == 1
        assert out.splitlines()[0] == (f"not found: a1 (article, Town Studies): {NO_RECORD_C}; "
                                       "open https://doi.org/10.1234/w.1")
    else:
        assert code == 0
        assert out.splitlines()[0] == (f"partial: a1: {NO_RECORD_C}; matched by title instead; the record: "
                                       "Widgets in Small Towns, Jane Doe, 2019, Town Studies, https://example.org/w5")
    assert "Ann Other" not in out


def test_a_cached_miss_is_classified_again_with_the_answered_doi(tmp_path, capsys, online):
    net = online(Net(dois={"10.1234/w.1": MERGED}, titles={"widgets in small towns": [MERGED]},
                     sources={"Town Studies": ["Town Studies"]}))
    p = project(tmp_path, ARTICLE % "Town Weekly")
    code, out, _ = run(p, capsys)
    assert code == 0
    assert out.splitlines()[0] == f"not confirmed: a1 (article): {NO_RECORD_C}; open https://doi.org/10.1234/w.1"
    net.calls.clear()
    write(p / "paper" / "refs.bib", ARTICLE % "Town Studies")      # the venue isn't part of the cache key
    code, out, _ = run(p, capsys)
    assert code == 1 and "(1 from the cache)" in summary(out)
    assert out.splitlines()[0] == (f"not found: a1 (article, Town Studies): {NO_RECORD_C}; "
                                   "open https://doi.org/10.1234/w.1")
    assert not crossref_calls(net) and not any("/works/" in u for u, _, _ in net.calls)


@pytest.mark.parametrize("answer", [
    {**BOOK_CR, "title": []},
    {k: v for k, v in BOOK_CR.items() if k != "DOI"},
    "not json",
    json.dumps({"message": "a string"}),
    json.dumps([1, 2]),
], ids=["no title", "no DOI", "not JSON", "a message that isn't a record", "not an object"])
def test_a_crossref_answer_without_a_title_is_no_record(tmp_path, capsys, online, answer):
    online(Net(dois={"10.1234/b.1": REVIEW}, crossref={"10.1234/b.1": answer}, titles={"invented theory": [REVIEW]}))
    code, out, _ = run(project(tmp_path, BOOK), capsys)
    assert code == 0
    assert out.splitlines()[0] == f"not confirmed: k1 (book): {NO_RECORD}; open https://doi.org/10.1234/b.1"


@pytest.mark.parametrize("status,asked", [(503, 3), (0, 2)])            # a 5xx retried twice, a network error once
def test_crossref_unreachable_leaves_the_entry_unchecked(tmp_path, capsys, online, status, asked):
    """Even when a title search would verify the entry: a DOI never checked against any record isn't verified on a
    search alone. Nothing is cached, and the second entry doesn't ask Crossref again."""
    net = online(Net(dois={"10.1234/b.1": REVIEW, "10.1234/b.3": SECOND_REVIEW},
                     titles={"invented theory": [BOOK_OA], "sprockets": [SECOND_OA]}, status={CROSSREF: status}))
    code, out, _ = run(project(tmp_path, BOOK + SECOND), capsys)
    lines = out.splitlines()
    assert code == 2
    assert "unchecked: k1: api.crossref.org unreachable" in lines
    assert "unchecked: k2: api.crossref.org unreachable" in lines
    assert "lookup: 2 entries unchecked: api.crossref.org unreachable; rerun to finish (the cache keeps the rest)" \
        in lines
    assert [p.path for p, _ in crossref_calls(net)] == ["/works/10.1234/b.1"] * asked
    assert cached() == []


@pytest.mark.parametrize("found", [True, False], ids=["arXiv has the id", "arXiv lacks it"])
def test_crossref_unreachable_still_runs_the_arxiv_id_step(tmp_path, capsys, online, found):
    """The title searches are skipped, but the entry's arXiv id is an identifier, not a search: when it verifies, the
    entry is verified by arXiv id; otherwise it stays unchecked with the outage, uncached."""
    arxiv = {"2210.12345": ("The Invented Theory of Widgets", ["Jane Doe"], 1967)} if found else {}
    net = online(Net(dois={"10.1234/b.1": REVIEW}, arxiv=arxiv, titles={"invented theory": [BOOK_OA]},
                     status={CROSSREF: 503}))
    code, out, _ = run(project(tmp_path, BOOK.replace("}}", "}, eprint = {2210.12345}, archiveprefix = {arXiv}}")),
                       capsys)
    assert [p["id_list"] for _, p, _ in net.calls if "id_list" in p] == ["2210.12345"]
    assert not any("search" in p or "search_query" in p for _, p, _ in net.calls)
    if found:
        assert code == 0 and "1 verified" in summary(out), out
        (res,) = cached()
        assert res["by"] == "arxiv"
    else:
        assert code == 2 and "unchecked: k1: api.crossref.org unreachable" in out.splitlines()
        assert cached() == []


def test_crossref_refusing_the_request_leaves_the_entry_unchecked_without_an_outage(tmp_path, capsys, online):
    """Another 4xx isn't an outage (no exit 2, and Crossref is asked again), but the DOI still wasn't checked."""
    net = online(Net(dois={"10.1234/b.1": REVIEW, "10.1234/b.3": SECOND_REVIEW},
                     titles={"invented theory": [BOOK_OA], "sprockets": [SECOND_OA]}, status={CROSSREF: 400}))
    code, out, _ = run(project(tmp_path, BOOK + SECOND), capsys)
    assert code == 0 and "unchecked: k1: api.crossref.org answered HTTP 400" in out.splitlines()
    assert len(crossref_calls(net)) == 2 and cached() == []


# --- records that still answer, with no Crossref call -------------------------------------------------------------
ANSWERING = {
    "its own DOI": ("10.1234/w.1", oa_work(5, TITLE, ["Jane Doe"], 2019, "10.1234/w.1")),
    "a case-only difference": ("10.1234/W.1", oa_work(5, TITLE, ["Jane Doe"], 2019, "10.1234/w.1")),
    "percent-encoded": ("10.1234/w%3C1", oa_work(5, TITLE, ["Jane Doe"], 2019, "10.1234/w<1")),
    "a version's DOI": ("10.1234/w.1", oa_work(5, TITLE, ["Jane Doe"], 2019, "10.1234/p.9",
                                               locations=[{"landing_page_url": "https://doi.org/10.1234/W.1"}])),
    "an arXiv DOI's published version": (
        "10.48550/arXiv.2210.12345", oa_work(5, TITLE, ["Jane Doe"], 2019, "10.1234/pub.6",
                                             locations=[{"landing_page_url": "https://arxiv.org/abs/2210.12345v2"}])),
    "a record without a DOI": ("10.1234/w.1", oa_work(5, TITLE, ["Jane Doe"], 2019)),
    "a record parse_work can't read": ("10.1234/w.1", {k: v for k, v in oa_work(5, TITLE, ["Jane Doe"], 2019,
                                                                                  "10.1234/x.7").items() if k != "id"}),
}


@pytest.mark.parametrize("case", ANSWERING)
def test_a_record_that_answers_for_the_doi_is_judged_as_before(tmp_path, capsys, online, case):
    doi, record = ANSWERING[case]
    net = online(Net(dois={doi.lower(): record}))
    code, out, _ = run(project(tmp_path, (ARTICLE % "Town Studies").replace("10.1234/w.1", doi)), capsys)
    assert code == 0 and "1 verified" in summary(out), out
    assert not crossref_calls(net)
    (res,) = cached()
    assert res["by"] == "doi" and res["answered_doi"] is None


@pytest.mark.parametrize("locations", [[], [{"landing_page_url": "https://arxiv.org/abs/2210.99999"}]],
                         ids=["no arXiv location", "another preprint's"])
def test_an_arxiv_doi_whose_record_does_not_answer_is_decided_by_the_arxiv_step(tmp_path, capsys, online, locations):
    """Crossref holds no arXiv DOIs: the arXiv id is taken from the DOI, and the arXiv step decides."""
    published = oa_work(6, TITLE, ["Jane Doe", "Ann Other"], 2023, "10.1234/pub.6", locations=locations)
    net = online(Net(dois={"10.48550/arxiv.2210.12345": published}, arxiv={"2210.12345": (TITLE, ["Jane Doe"], 2022)},
                     titles={"widgets in small towns": [published]}))
    bib = ("@misc{x1, author = {Doe, Jane}, title = {Widgets in Small Towns}, year = {2022}, "
           "doi = {10.48550/arXiv.2210.12345}}\n")
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and "1 verified" in summary(out), out
    assert not crossref_calls(net)
    assert [p["id_list"] for u, p, _ in net.calls if "id_list" in p] == ["2210.12345"]
    (res,) = cached()
    assert (res["by"], res["other"], res["record"]["url"]) == ("arxiv", None, "http://arxiv.org/abs/2210.12345v1")


ARXIV_ARTICLE = ("@article{x1, author = {Doe, Jane}, title = {Widgets in Small Towns}, journal = {%s}, year = {2022}, "
                 "doi = {10.48550/arXiv.2210.12345}}\n")
ARXIV_MISC = ("@misc{x1, author = {Doe, Jane}, title = {Widgets in Small Towns}, year = {2022}, "
              "doi = {10.48550/arXiv.2210.12345}}\n")
PUBLISHED = oa_work(6, TITLE, ["Jane Doe"], 2022, "10.1234/pub.6")      # the published version, no arXiv location
NO_ARXIV = ("OpenAlex answered the arXiv DOI with another DOI (10.1234/pub.6), and arXiv has no record of the id; "
            "open https://doi.org/10.48550/arXiv.2210.12345")


@pytest.mark.parametrize("bib", [ARXIV_ARTICLE % "Town Studies", ARXIV_MISC], ids=["an article", "a misc"])
def test_an_arxiv_dois_record_that_does_not_answer_stays_in_the_title_searches(tmp_path, capsys, online, bib):
    """For an arXiv DOI that record is typically the published version of the same paper: it isn't judged as the DOI's
    record, but the title searches take it as before lit 0.3.1, and arXiv having no record of the id taken from the DOI
    doesn't make that `partial`."""
    net = online(Net(dois={"10.48550/arxiv.2210.12345": PUBLISHED}, titles={"widgets in small towns": [PUBLISHED]},
                     sources={"Town Studies": ["Town Studies"]}))
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and "1 verified" in summary(out), out
    assert not crossref_calls(net)
    (res,) = cached()
    assert (res["by"], res["record"]["doi"], res["answered_doi"]) == ("title", "10.1234/pub.6", "10.1234/pub.6")


@pytest.mark.parametrize("bib,line,exit_code", [
    (ARXIV_ARTICLE % "Town Studies", f"not found: x1 (article, Town Studies): {NO_ARXIV}", 1),
    (ARXIV_MISC, f"not confirmed: x1 (misc): {NO_ARXIV}", 0),
], ids=["an article in a known venue", "a misc"])
def test_an_arxiv_doi_whose_record_does_not_answer_and_that_arxiv_lacks_says_so(tmp_path, capsys, online, bib, line,
                                                                               exit_code):
    """A miss names the DOI OpenAlex answered with, never an empty reason; a cached miss is classified the same way."""
    net = online(Net(dois={"10.48550/arxiv.2210.12345": PUBLISHED}, sources={"Town Studies": ["Town Studies"]}))
    p = project(tmp_path, bib)
    for cached_run in (False, True):
        code, out, _ = run(p, capsys)
        assert code == exit_code and out.splitlines()[0] == line, out
        assert ("(1 from the cache)" in summary(out)) == cached_run
    assert not crossref_calls(net)
    (res,) = cached()
    assert (res["answered_doi"], res["doi_unknown"]) == ("10.1234/pub.6", False)


@pytest.mark.parametrize("bib,searched", [
    (ARXIV_ARTICLE % "Town Weekly", False),
    (ARXIV_MISC, True),
    (ARXIV_ARTICLE.replace("year = {2022}", "year = {2022}, url = {https://arxiv.org/pdf/2210.12345}") % "Town Weekly",
     True),
    (ARXIV_ARTICLE.replace("year = {2022}", "year = {2022}, eprint = {2210.12345}") % "Town Weekly", True),
], ids=["an article", "a misc", "an arxiv.org URL", "an eprint"])
def test_an_arxiv_id_taken_from_the_doi_adds_the_id_step_and_no_arxiv_title_search(tmp_path, capsys, online, bib,
                                                                                    searched):
    """The id taken from an arXiv DOI adds only the arXiv id step: the title goes to arXiv only where it did before."""
    net = online(Net())
    run(project(tmp_path, bib), capsys)
    arxiv = [p for u, p, _ in net.calls if urlparse(u).hostname == "export.arxiv.org"]
    assert [p["id_list"] for p in arxiv if "id_list" in p] == ["2210.12345"]
    assert any("search_query" in p for p in arxiv) == searched


# --- what's sent, and how fast ------------------------------------------------------------------------------------
@pytest.mark.parametrize("email", [None, "someone@example.org"])
def test_what_is_sent_and_how_fast(tmp_path, capsys, online, monkeypatch, email):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-123")
    if email:
        lit_paths.config_dir().mkdir(parents=True)
        (lit_paths.config_dir() / "settings.toml").write_text(f'contact_email = "{email}"\n')
    net = Net(dois={"10.1234/b.1": REVIEW, "10.1234/b.3": SECOND_REVIEW,
                    "10.1234/w.1": oa_work(5, TITLE, ["Jane Doe"], 2019, "10.1234/w.1")},
              crossref={"10.1234/b.1": BOOK_CR, "10.1234/b.3": SECOND_CR})
    events = []

    def fetch(url, params, headers):
        events.append(("fetch", urlparse(url).hostname))
        return net(url, params, headers)
    online(fetch)
    monkeypatch.setattr(bib_lookup, "_sleep", lambda s: events.append(("sleep", s)))
    monkeypatch.setattr(bib_lookup, "time", SimpleNamespace(monotonic=lambda: 0.0))    # every pause waited in full
    code, out, _ = run(project(tmp_path, BOOK + SECOND + ARTICLE % "Town Studies"), capsys)
    assert code == 0 and "3 verified" in summary(out)
    assert {urlparse(u).hostname for u, _, _ in net.calls} == {"api.openalex.org", CROSSREF}
    for url, params, _ in net.calls:
        u = urlparse(url)
        assert u.scheme == "https" and not u.query
        if u.hostname == CROSSREF:
            assert u.path.removeprefix("/works/") in {"10.1234/b.1", "10.1234/b.3"}
            assert params == ({"mailto": email} if email else {})
        else:
            assert unquote(u.path).split("doi.org/", 1)[1] in {"10.1234/b.1", "10.1234/b.3", "10.1234/w.1"}
            mailto = {"mailto": email} if email else {}
            assert params == {"select": bib_lookup.DOI_FIELDS, "api_key": "k-123", **mailto}
    assert bib_lookup.DOI_FIELDS.split(",") == bib_lookup.FIELDS.split(",") + ["locations"]
    assert bib_lookup.PAUSE_S[CROSSREF] == 0.2
    second = [i for i, e in enumerate(events) if e == ("fetch", CROSSREF)][1]
    assert events[second - 1] == ("sleep", 0.2)


# --- the cache ----------------------------------------------------------------------------------------------------
def test_a_verdict_cached_under_rules_version_4_is_not_used_and_a_venue_lookup_is(tmp_path, capsys, online,
                                                                                  monkeypatch):
    assert (bib_lookup.RULES_VERSION, bib_lookup.SOURCES_VERSION) == (5, 4)
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    monkeypatch.setattr(bib_lookup, "RULES_VERSION", 4)                     # as lit 0.3.0 wrote them
    run(p, capsys)
    assert {json.loads(f.read_text())["version"] for f in cache_files()} == {4}
    assert any("sources" in f.parts for f in cache_files())
    monkeypatch.setattr(bib_lookup, "RULES_VERSION", 5)
    net.calls.clear()
    code, out, _ = run(p, capsys)
    assert net.sent("Criminal Deterrence") and net.sent("An Invented Paper on Crime") and "(0 from the cache)" in out
    assert not any(urlparse(u).path == "/sources" or "has_doi" in q.get("filter", "") for u, q, _ in net.calls)


EPRINT_TOO = (ARXIV_ARTICLE % "Town Studies").replace("year = {2022}", "year = {2022}, eprint = {2210.12345}")


@pytest.mark.parametrize("bib", [ARXIV_ARTICLE % "Town Studies", EPRINT_TOO], ids=["doi only", "doi and the same eprint"])
def test_an_arxiv_doi_with_its_own_eprint_is_treated_as_one_without(tmp_path, capsys, online, bib):
    """An arXiv DOI with an eprint of the same id (a common Zotero export) gets the arXiv DOI rule: the published
    record found by title verifies, and a miss names the DOI OpenAlex answered with."""
    online(Net(dois={"10.48550/arxiv.2210.12345": PUBLISHED}, titles={"widgets in small towns": [PUBLISHED]},
               sources={"Town Studies": ["Town Studies"]}))
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert "1 verified" in summary(out), out


@pytest.mark.parametrize("bib", [ARXIV_ARTICLE % "Town Studies", EPRINT_TOO], ids=["doi only", "doi and the same eprint"])
def test_an_arxiv_doi_with_its_own_eprint_names_the_answered_doi_on_a_miss(tmp_path, capsys, online, bib):
    online(Net(dois={"10.48550/arxiv.2210.12345": PUBLISHED}, sources={"Town Studies": ["Town Studies"]}))
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert out.splitlines()[0] == f"not found: x1 (article, Town Studies): {NO_ARXIV}", out

