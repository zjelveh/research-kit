"""check_bib.py --lookup through lit's lit_lookup.py (references spec §3, §6; lit spec §7), moved from the kit with
their output assertions unchanged. Every test is offline: the network is replayed by replacing lit_lookup.fetch,
check_bib.run_lit runs the lookup in this process (conftest), and conftest's guard refuses any real socket."""
import json
import os
import re
import subprocess
import sys
import threading
import zlib
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

import lit_kit  # noqa: F401 - the kit's scripts and test helpers on sys.path
import lit_lookup as bib_lookup
from build_fixture import minimal_project, write
from check_bib import main

SCRIPTS = Path(bib_lookup.__file__).resolve().parent
HOSTS = {"api.openalex.org", "export.arxiv.org"}


# --- a replayed network ----------------------------------------------------------------------------------------
def work(title, authors, year, venue=None, doi=None, wid="W1"):
    """An OpenAlex work, as the API returns it."""
    return {"id": f"https://openalex.org/{wid}", "title": title, "publication_year": year,
            "doi": f"https://doi.org/{doi}" if doi else None,
            "authorships": [{"author": {"display_name": a}} for a in authors],
            "primary_location": {"source": {"display_name": venue} if venue else None,
                                 "landing_page_url": f"https://example.org/{wid}"}}


def feed(*entries):
    """An arXiv Atom feed of (id, title, authors, year) entries."""
    body = "".join(
        f"<entry><id>http://arxiv.org/abs/{i}v1</id><title>{t}</title><published>{y}-01-01T00:00:00Z</published>"
        + "".join(f"<author><name>{a}</name></author>" for a in authors) + "</entry>"
        for i, t, authors, y in entries)
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'


def source_id(name):
    """The OpenAlex id the fake network gives a source named `name`."""
    return "S%d" % zlib.crc32(name.encode("utf-8"))


class Net:
    """Answers OpenAlex by DOI, title search, venue search and a venue's DOI coverage in a year, arXiv by id, and
    Crossref by DOI; records every request. titles: a lowercase piece of the searched title -> works. coverage: a
    source's name -> its count of works with a DOI in any year (3 when not given). crossref: a lowercase DOI -> its
    item (sent as the message), a body as text, or a status (404 when not given). status: host -> the status of
    every request."""

    def __init__(self, dois=None, titles=None, sources=None, arxiv=None, status=None, coverage=None, crossref=None):
        self.dois, self.titles = dois or {}, titles or {}
        self.sources, self.arxiv, self.status = sources or {}, arxiv or {}, status or {}
        self.coverage, self.crossref = coverage or {}, crossref or {}
        self.calls = []

    def served(self, n):
        return n if isinstance(n, dict) else {"display_name": n, "type": "journal",
                                              "id": f"https://openalex.org/{source_id(n)}"}

    def covered(self, sid):
        names = {self.served(n).get("id", "").rsplit("/", 1)[-1]: self.served(n)["display_name"]
                 for found in self.sources.values() for n in found}
        return self.coverage.get(names.get(sid), 3)

    def __call__(self, url, params, headers):
        self.calls.append((url, dict(params), dict(headers)))
        u = urlparse(url)
        st = self.status.get(u.hostname)
        if isinstance(st, list) and st:                # these statuses first, then real answers
            return st.pop(0), ""
        if isinstance(st, int):
            return st, ""
        if u.hostname == "api.crossref.org":
            c = self.crossref.get(unquote(u.path).removeprefix("/works/").lower(), 404)
            return (c, "") if isinstance(c, int) else (200, c if isinstance(c, str) else json.dumps({"message": c}))
        if u.hostname == "export.arxiv.org":
            aid = params.get("id_list")
            e = self.arxiv.get(aid) if aid else None
            return 200, feed((aid, *e)) if e else feed()
        if u.path.startswith("/works/"):
            w = self.dois.get(unquote(u.path).split("doi.org/", 1)[1].lower(), 404)
            return (w, "") if isinstance(w, int) else (200, json.dumps(w))
        if u.path == "/sources":
            found = self.sources.get(params["search"], [])
            return 200, json.dumps({"results": [self.served(n) for n in found]})
        if params.get("filter", "").startswith("primary_location.source.id:"):
            sid = params["filter"].split(",")[0].split(":", 1)[1]
            return 200, json.dumps({"meta": {"count": self.covered(sid)}, "results": []})
        s = params["search"].lower()
        hits = [w for piece, ws in self.titles.items() if piece in s for w in ws]
        if "filter" in params:
            hits = [w for w in hits if f"publication_year:{w['publication_year']}" == params["filter"]]
        return 200, json.dumps({"results": hits})

    def sent(self, text):
        return any(text in json.dumps([u, p]) for u, p, _ in self.calls)


@pytest.fixture
def online(monkeypatch):
    """Lift KIT_NO_NETWORK and replay `net` instead; no pauses."""
    monkeypatch.delenv("KIT_NO_NETWORK")
    monkeypatch.setattr(bib_lookup, "_sleep", lambda s: None)

    def use(net):
        monkeypatch.setattr(bib_lookup, "fetch", net)
        return net
    return use


def project(tmp_path, bib, tex="\\nocite{*}", files=None):
    p = minimal_project(tmp_path)
    write(p / "paper" / "refs.bib", bib)
    write(p / "paper" / "main.tex", "\\bibliography{refs}\n" + tex)
    for name, text in (files or {}).items():
        write(p / "paper" / name, text)
    return p


def run(p, capsys, *args):
    """(exit, the lookup's output, stderr); the check's own `no DOI or URL` lines are left out."""
    code = main(["--project", str(p), "--lookup", *args])
    out = capsys.readouterr()
    lines = [x for x in out.out.splitlines(keepends=True) if not x.startswith("no DOI or URL: ")]
    return code, "".join(lines), out.err


def summary(out):
    return next(line for line in out.splitlines() if line.startswith("lookup: ") and "cited entries" in line)


def parse(text):
    return bib_lookup.parse_bibtex(text)


def judge(entry, w, how="title"):
    return bib_lookup.judge(parse(entry)[0], w, how)


# --- verdicts --------------------------------------------------------------------------------------------------
EVERY_VERDICT = r"""
@article{good, author = {Card, David and Krueger, Alan B.}, title = {Minimum Wages and Employment: A Case Study of the
  Fast-Food Industry in New Jersey and Pennsylvania}, journal = {American Economic Review}, year = {1994},
  doi = {10.1257/aer.84.4.772}}
@article{late, author = {Chalfin, Aaron and McCrary, Justin}, title = {Criminal Deterrence: A Review of the Literature},
  journal = {Journal of Economic Literature}, year = {2013}}
@article{wrongauthor, author = {Smith, John}, title = {Using Electoral Cycles in Police Hiring to Estimate the Effect of
  Police on Crime}, journal = {American Economic Review}, year = {1997}}
@article{ghost, author = {Doe, Jane}, title = {An Invented Paper on Crime}, journal = {Criminology}, year = {2020}}
@book{bookmiss, author = {Roe, Richard}, title = {A Book Nobody Indexed}, year = {2011}, publisher = {Press}}
@misc{bare, author = {Roe, Richard}, year = {2011}}
@unpublished{mine, author = {Me, A.}, title = {My Draft Paper}, year = {2026}}
"""


def every_verdict_net():
    return Net(dois={"10.1257/aer.84.4.772": work(
        "Minimum Wages and Employment: A Case Study of the Fast-Food Industry in New Jersey and Pennsylvania",
        ["David Card", "Alan B. Krueger"], 1994, "American Economic Review", "10.1257/aer.84.4.772")},
        titles={"criminal deterrence": [work("Criminal Deterrence: A Review of the Literature",
                                             ["Aaron Chalfin", "Justin McCrary"], 2017, "Journal of Economic Literature")],
                "electoral cycles": [work("Using Electoral Cycles in Police Hiring to Estimate the Effect of Police on Crime",
                                          ["Steven D. Levitt"], 1997, "American Economic Review")]},
        sources={"Criminology": ["Criminology"]})


def test_each_verdict(tmp_path, capsys, online):
    net = online(every_verdict_net())
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    lines = out.splitlines()
    assert "mismatch: wrongauthor: first author “Smith, John” is not among the record's authors; the record: " \
           "Using Electoral Cycles in Police Hiring to Estimate the Effect of Police on Crime, Steven D. Levitt, 1997, " \
           "American Economic Review, https://example.org/W1" in lines
    assert "not found: ghost (article, Criminology)" in lines
    assert "not confirmed: bookmiss (book): a book; check its URL" in lines
    assert any(x.startswith("partial: late: year differs: check which version is cited; the record: "
                            "Criminal Deterrence: A Review of the Literature, Aaron Chalfin et al., 2017") for x in lines)
    assert "unchecked: bare: no title, DOI or arXiv id" in lines
    assert "not looked up: mine (unpublished)" in lines
    assert not any("good" in x for x in lines)
    assert summary(out) == ("lookup: 7 cited entries: 1 verified, 1 partial, 1 mismatch, 1 not found, 1 not confirmed, "
                            "1 unchecked, 1 not looked up (0 from the cache)")
    order = [x.split(":")[0] for x in lines if not x.startswith("lookup")]
    assert order == ["mismatch", "not found", "not confirmed", "partial", "unchecked", "not looked up"]
    assert code == 1                                   # the article not found and the article mismatch
    assert not net.sent("My Draft Paper")


def test_a_title_search_sends_plain_words(tmp_path, capsys, online):
    """lit 0.7.2: a title search sends plain words, without what OpenAlex's search can read as syntax."""
    net = online(Net(titles={"crime and punishment": [work("Crime and Punishment (Revisited)", ["Jane Doe"], 2004)]}))
    bib = "@article{cp, author = {Doe, Jane}, title = {CRIME AND PUNISHMENT (REVISITED)*}, year = {2004}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    searched = [p["search"] for u, p, _ in net.calls if "search" in p and "/sources" not in u]
    assert searched and all(s == "CRIME and PUNISHMENT REVISITED" for s in searched)
    assert "1 verified" in out


def test_a_venue_search_sends_plain_words(tmp_path, capsys, online):
    """Review fix: the venue (source) search sends plain words too."""
    net = online(Net())
    bib = ("@article{x, author = {Doe, Jane}, title = {An Invented Paper on Widgets}, "
           "journal = {Crime (and) Justice | Review}, year = {2020}}")
    run(project(tmp_path, bib), capsys)
    venues = [p["search"] for u, p, _ in net.calls if "/sources" in u]
    assert venues == ["Crime and Justice Review"]


def test_a_venue_or_title_with_nothing_to_search_for_sends_nothing(tmp_path, capsys, online):
    """Re-check fix: a venue placeholder such as {?} is no venue, and a title with no words left makes no search."""
    net = online(Net())
    bib = ("@article{v, author = {Doe, Jane}, title = {An Invented Paper on Widgets}, journal = {?}, year = {2020}}\n"
           "@article{t, author = {Doe, Jane}, title = {?!}, year = {2020}}")
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert not [u for u, p, _ in net.calls if "/sources" in u]
    assert not [p for u, p, _ in net.calls if p.get("search") == ""]
    assert "unchecked: t: a title with nothing to search for, and no DOI or arXiv id" in out.splitlines()


def test_verified_notes_print_only_with_v(tmp_path, capsys, online):
    online(Net(titles={"do police reduce crime": [work(
        "Do Police Reduce Crime? Estimates Using the Allocation of Police Forces after a Terrorist Attack",
        ["Rafael Di Tella", "Ernesto Schargrodsky"], 2004, "American Economic Review")]}))
    bib = "@article{dt, author = {Di Tella, Rafael and Schargrodsky, Ernesto}, title = {Do Police Reduce Crime?}, " \
          "journal = {American Economic Review}, year = {2004}}"
    p = project(tmp_path, bib)
    code, out, _ = run(p, capsys)
    assert code == 0 and "verified: dt" not in out and "1 verified" in out
    code, out, _ = run(p, capsys, "-v")
    assert "verified: dt: subtitle differs" in out.splitlines()


# The review's probe cases (spec review 1, finding 1).
def test_dropped_subtitle_with_a_doi_is_verified():
    r = judge("@book{mhe, author = {Angrist, Joshua D. and Pischke, J{\\\"o}rn-Steffen}, title = {Mostly Harmless "
              "Econometrics}, year = {2009}, doi = {10.1515/9781400829828}}",
              work("Mostly Harmless Econometrics: An Empiricist's Companion", ["Joshua D. Angrist", "Jörn-Steffen Pischke"],
                   2008), "doi")
    assert r["verdict"] == "verified" and r["notes"] == ["subtitle differs"]


def test_dropped_subtitle_without_a_doi_is_verified():
    r = judge("@book{sl, author = {Sampson, Robert J. and Laub, John H.}, title = {Crime in the Making}, year = {1993}}",
              work("Crime in the Making: Pathways and Turning Points through Life", ["Robert J. Sampson", "John H. Laub"],
                   1993))
    assert r["verdict"] == "verified" and r["notes"] == ["subtitle differs"]
    r = judge("@article{w, author = {Hjalmarsson, Randi}, title = {Who Becomes a Criminal? Evidence from Sweden}, "
              "year = {2019}}", work("Who becomes a criminal? Evidence from Swedish data", ["Randi Hjalmarsson"], 2019))
    assert r["verdict"] == "verified" and r["notes"] == ["subtitle differs"]


def test_titles_too_short_for_the_prefix_rule_or_unrelated_do_not_agree():
    assert bib_lookup.titles_agree("Crime and Policing", "Crime and Policing in Cities") == (True, "subtitle differs")
    assert bib_lookup.titles_agree("Crime Policing", "Crime Policing in Cities")[0] is False
    assert bib_lookup.titles_agree("The U.S. Crime Drop", "The U.S. Opioid Crisis")[0] is False
    assert judge("@article{a, author = {Card, David}, title = {Policing}, year = {2000}}",
                 work("Crime and Punishment: An Economic Approach", ["David Card"], 2000)) is None


def test_latex_markup_and_unicode_punctuation_in_titles():
    r = judge("@article{m, author = {Leo, Richard}, title = {The Effect of \\emph{Miranda} on {C}onfessions}, year = {1996}}",
              work("The Effect of Miranda on Confessions", ["Richard A. Leo"], 1996))
    assert r["verdict"] == "verified" and r["notes"] == []


@pytest.mark.parametrize("entry,record", [
    ("L{\\'o}pez-de-Silanes, Florencio", "Florencio López‐de‐Silanes"),       # U+2010 in the record
    ("Florencio López‐de‐Silanes", "Florencio Lopez-de-Silanes"),
    ("Sant'Anna, Pedro H. C.", "Pedro H. C. Sant’Anna"),                        # U+2019 in the record
    ("Sant’Anna, Pedro H. C.", "Pedro H. C. Sant'Anna"),
    ("Goodman-Bacon, Andrew", "Andrew Goodman‐Bacon"),
    ("de Chaisemartin, Cl{\\'e}ment", "Clément de Chaisemartin"),
    ("Chen Yuyu", "Yuyu Chen"),                                                 # family name first
    ("Yuyu Chen", "Chen Yuyu"),
])
def test_surnames_agree_across_punctuation_and_order(entry, record):
    r = judge(f"@article{{k, author = {{{entry}}}, title = {{A Study of Firms}}, year = {{2015}}}}",
              work("A Study of Firms", [record], 2015))
    assert r["verdict"] == "verified", (entry, record, r)


def test_an_author_field_wrapped_mid_name():
    r = judge("@article{ak, author = {Joshua D.\n   Angrist and Alan B. Krueger}, title = {Does Compulsory School "
              "Attendance Affect Schooling and Earnings?}, year = {1991}}",
              work("Does Compulsory School Attendance Affect Schooling and Earnings?", ["Joshua D. Angrist",
                                                                                        "Alan B. Krueger"], 1991))
    assert r["verdict"] == "verified"
    assert parse("@misc{x, author = {Smith, J. AND Doe, K.}, title = {T}}")[0]["authors"] == ["Smith, J.", "Doe, K."]
    assert parse("@misc{x, author = {{Barnes and Noble} and Doe, K.}, title = {T}}")[0]["authors"] == \
        ["Barnes and Noble", "Doe, K."]


@pytest.mark.parametrize("author", ["{Bureau of Justice Statistics}", "{Pew Research}", "Federal Bureau of Investigation",
                                    "National Research Council"])
def test_institutional_authors_are_not_compared(author):
    r = judge(f"@techreport{{b, author = {{{author}}}, title = {{Criminal Victimization in the Nation}}, year = {{2022}}}}",
              work("Criminal Victimization in the Nation", ["Rachel E. Morgan"], 2022))
    assert r["verdict"] == "verified" and r["notes"] == ["institutional author, not compared"]


def test_a_record_without_authors_is_not_compared():
    r = judge("@article{k, author = {Card, David}, title = {A Study of Firms}, year = {2015}}",
              work("A Study of Firms", [], 2015))
    assert r["verdict"] == "verified" and r["notes"] == ["the record lists no authors, not compared"]


def test_a_year_gap_is_partial_and_one_year_is_not():
    entry = "@techreport{w, author = {Chalfin, Aaron}, title = {Criminal Deterrence}, year = {2013}}"
    assert judge(entry, work("Criminal Deterrence", ["Aaron Chalfin"], 2014))["verdict"] == "verified"
    r = judge(entry, work("Criminal Deterrence", ["Aaron Chalfin"], 2017))
    assert r["verdict"] == "partial" and r["notes"] == ["year differs: check which version is cited"]


def test_an_entry_without_authors_is_partial():
    r = judge("@misc{k, title = {A Study of Firms}, year = {2015}}", work("A Study of Firms", ["David Card"], 2015))
    assert r["verdict"] == "partial" and r["notes"] == ["the entry has no authors"]


def test_a_doi_pointing_to_another_work(tmp_path, capsys, online):
    right = work("Using Electoral Cycles in Police Hiring to Estimate the Effect of Police on Crime", ["Steven D. Levitt"],
                 1997, "American Economic Review", wid="W2")
    other = work("A Different Paper on Fish", ["Ann Other"], 1960, "Fish Quarterly", "10.1/fish")
    online(Net(dois={"10.1/fish": other}, titles={"electoral cycles": [right]}))
    bib = "@book{lev, author = {Levitt, Steven D.}, title = {Using Electoral Cycles in Police Hiring to Estimate the " \
          "Effect of Police on Crime}, year = {1997}, doi = {10.1/fish}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 1                                   # through its DOI: whatever its type
    assert out.splitlines()[0] == ("mismatch: lev: its DOI leads to another work: “A Different Paper on Fish”; the record: "
                                   "Using Electoral Cycles in Police Hiring to Estimate the Effect of Police on Crime, "
                                   "Steven D. Levitt, 1997, American Economic Review, https://example.org/W2")


def test_a_doi_pointing_to_another_work_and_no_title_match_is_not_found(tmp_path, capsys, online):
    other = work("A Different Paper on Fish", ["Ann Other"], 1960, "Fish Quarterly", "10.1/fish")
    online(Net(dois={"10.1/fish": other}))
    bib = "@book{lev, author = {Levitt, Steven D.}, title = {Police Hiring}, year = {1997}, doi = {10.1/fish}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 1
    assert out.splitlines()[0] == "not found: lev (book): its DOI leads to another work: “A Different Paper on Fish”"


def test_a_doi_record_with_another_title_by_the_same_author_is_partial():
    r = judge("@article{k, author = {Card, David}, title = {Old Working Paper Title}, year = {2015}, doi = {10.1/x}}",
              work("The Published Title", ["David Card"], 2016), "doi")
    assert r["verdict"] == "partial" and r["notes"] == ["the DOI's record has another title: “The Published Title”"]


def test_an_identifier_the_service_does_not_know(tmp_path, capsys, online):
    online(Net(titles={"a study of firms": [work("A Study of Firms", ["David Card"], 2015, "Econometrica")]}))
    bib = "@article{k, author = {Card, David}, title = {A Study of Firms}, journal = {Econometrica}, year = {2015}, " \
          "doi = {10.9999/unknown}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0
    assert out.splitlines()[0].startswith("partial: k: the DOI is not in OpenAlex; matched by title instead; the record: "
                                          "A Study of Firms, David Card, 2015, Econometrica")


def test_a_doi_with_no_title(tmp_path, capsys, online):
    online(Net(dois={"10.1/x": work("A Study of Firms", ["David Card"], 2015, "Econometrica", "10.1/x")}))
    code, out, _ = run(project(tmp_path, "@article{k, author = {Card, David}, year = {2015}, doi = {10.1/x}}"), capsys)
    assert code == 0
    assert out.splitlines()[0] == ("partial: k: the entry has no title; the record: A Study of Firms, David Card, 2015, "
                                   "Econometrica, https://doi.org/10.1/x")


def test_an_arxiv_entry_is_looked_up_by_id_and_title(tmp_path, capsys, online):
    net = online(Net(arxiv={"2101.00001": ("Some arXiv Paper", ["Bea Author"], 2021)}))
    bib = "@misc{ax, author = {Author, Bea}, title = {Some arXiv Paper}, eprint = {2101.00001v2}, " \
          "archivePrefix = {arXiv}, year = {2021}}\n" \
          "@misc{ay, author = {Author, Bea}, title = {Another Preprint}, year = {2022}}\n" \
          "@article{az, author = {Author, Bea}, title = {Not a Preprint}, journal = {Econometrica}, year = {2022}}\n"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert "1 verified" in summary(out)
    arxiv_titles = [p.get("search_query") for u, p, _ in net.calls if "arxiv" in u and "search_query" in p]
    assert arxiv_titles == ['ti:"Another Preprint"']   # misc only: an article with no arXiv hint is not searched there


# --- the type and venue split ----------------------------------------------------------------------------------
SPLIT = r"""
@article{nyt, author = {Doe, Jane}, title = {Crime Falls Again}, journal = {The New York Times}, year = {2019}}
@book{bk, author = {Roe, Richard}, title = {A Book Nobody Indexed}, year = {2011}}
@misc{icpsr, author = {{United States Department of Justice}}, title = {National Crime Victimization Survey, 2019},
  doi = {10.3886/ICPSR37645.v1}, year = {2020}}
@article{jqc, author = {Doe, Jane}, title = {A Paper That Does Not Exist}, journal = {Journal of Quantitative Criminology},
  year = {2020}}
@article{nojournal, author = {Doe, Jane}, title = {Floating Article}, year = {2020}}
@incollection{ch, author = {Doe, Jane}, title = {A Chapter}, booktitle = {A Handbook}, year = {2020}}
"""


def test_the_type_and_venue_split(tmp_path, capsys, online):
    net = online(Net(sources={"Journal of Quantitative Criminology": ["Journal of Quantitative Criminology"],
                              "The New York Times": ["New York Times Book Review"]}))
    code, out, _ = run(project(tmp_path, SPLIT), capsys)
    lines = out.splitlines()
    assert "not confirmed: nyt (article): venue not in OpenAlex" in lines
    assert "not confirmed: bk (book): a book; check its URL" in lines
    assert "not confirmed: icpsr (misc): DOI not in OpenAlex; open https://doi.org/10.3886/ICPSR37645.v1" in lines
    assert "not found: jqc (article, Journal of Quantitative Criminology)" in lines
    assert "not confirmed: nojournal (article): no venue given" in lines
    assert "not confirmed: ch (incollection): an incollection; check its URL" in lines
    assert code == 1                                   # jqc alone
    assert [p["search"] for u, p, _ in net.calls if u.endswith("/sources")] == \
        ["The New York Times", "Journal of Quantitative Criminology"]


def test_a_newspaper_and_a_book_alone_exit_zero(tmp_path, capsys, online):
    online(Net())
    bib = SPLIT.split("@misc")[0]
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and "2 not confirmed" in summary(out)


def test_a_venue_is_looked_up_once_per_run_and_cached(tmp_path, capsys, online):
    net = online(Net(sources={"Criminology": ["Criminology"]}))
    bib = "".join(f"@article{{g{i}, author = {{Doe, Jane}}, title = {{Ghost Paper {i}}}, journal = {{Criminology}}, "
                  f"year = {{2020}}}}\n" for i in range(3))
    run(project(tmp_path, bib), capsys)
    assert sum(u.endswith("/sources") for u, _, _ in net.calls) == 1


# --- exit codes ------------------------------------------------------------------------------------------------
def test_a_title_search_mismatch_exits_one_only_for_articles_in_known_venues(tmp_path, capsys, online):
    rec = work("Using Electoral Cycles in Police Hiring", ["Steven D. Levitt"], 1997)
    online(Net(titles={"electoral cycles": [rec]}, sources={"American Economic Review": ["American Economic Review"]}))
    art = "@article{a, author = {Smith, John}, title = {Using Electoral Cycles in Police Hiring}, " \
          "journal = {American Economic Review}, year = {1997}}"
    code, out, _ = run(project(tmp_path, art), capsys)
    assert code == 1 and out.startswith("mismatch: a:")
    code, out, _ = run(project(tmp_path / "b", art.replace("@article", "@book")), capsys)
    assert code == 0 and out.startswith("mismatch: a:")
    code, out, _ = run(project(tmp_path / "c", art.replace("American Economic Review", "Some Weekly")), capsys)
    assert code == 0 and out.startswith("mismatch: a:")


def test_a_newspaper_title_found_by_search_is_another_work(tmp_path, capsys, online):
    """Review B2: a scholar's 'The Opioid Epidemic' is not the newspaper piece of that name."""
    online(Net(titles={"the opioid epidemic": [work("The Opioid Epidemic", ["Sam Scholar"], 2019, "Addiction")]}))
    bib = "@article{nyt, author = {Doe, Jane}, title = {The Opioid Epidemic}, journal = {The New York Times}, " \
          "year = {2016}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and out.splitlines()[0] == "not confirmed: nyt (article): venue not in OpenAlex"


def test_a_law_review_mismatch_does_not_exit_one(tmp_path, capsys, online):
    online(Net(titles={"policing the police": [work("Policing the Police", ["Pat Other"], 2016, "Some Journal")]},
               sources={"Harvard Law Review": [{"display_name": "Harvard Law Review", "type": "repository"}]}))
    bib = "@article{lr, author = {Roe, Richard}, title = {Policing the Police}, journal = {Harvard Law Review}, " \
          "year = {2016}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and out.startswith("mismatch: lr: first author “Roe, Richard” is not among the record's authors")


def test_a_search_record_whose_author_and_year_both_differ_is_another_work():
    entry = "@article{k, author = {Card, David}, title = {A Study of Firms}, year = {2015}}"
    assert judge(entry, work("A Study of Firms", ["Zed Other"], 2001)) is None
    assert judge(entry, work("A Study of Firms", ["Zed Other"], 2015))["verdict"] == "mismatch"
    assert judge(entry, work("A Study of Firms", ["Zed Other"], 2001), "doi")["verdict"] == "mismatch"


def test_a_mismatch_through_the_doi_exits_one_for_any_type(tmp_path, capsys, online):
    """Other authors and another year: not the same work (with the year within one it is `partial`)."""
    online(Net(dois={"10.1/x": work("A Study of Firms", ["Zed Other"], 2009)}))
    bib = "@techreport{k, author = {Card, David}, title = {A Study of Firms}, year = {2015}, doi = {10.1/x}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 1 and out.startswith("mismatch: k: first author “Card, David” is not among the record's authors")


def test_a_missing_key_still_exits_one(tmp_path, capsys, online):
    online(every_verdict_net())
    code, out, _ = run(project(tmp_path, EVERY_VERDICT.split("@article{late")[0], "\\cite{good,ghostkey}"), capsys)
    assert code == 1 and "missing from .bib: ghostkey" in out and "1 verified" in summary(out)


def test_openalex_down_with_arxiv_up(tmp_path, capsys, online):
    online(Net(status={"api.openalex.org": 0}, arxiv={"2101.00001": ("Some arXiv Paper", ["Bea Author"], 2021)}))
    bib = "@misc{ax, author = {Author, Bea}, title = {Some arXiv Paper}, eprint = {2101.00001}, eprinttype = {arxiv}, " \
          "year = {2021}}\n" + EVERY_VERDICT.split("@book")[0]
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 2
    assert "unchecked: good: api.openalex.org unreachable" in out.splitlines()
    assert "lookup: 4 entries unchecked: api.openalex.org unreachable; rerun to finish (the cache keeps the rest)" \
        in out.splitlines()
    assert "1 verified" in summary(out)


def test_a_host_that_failed_is_not_asked_again_in_the_run(tmp_path, capsys, online):
    net = online(Net(status={"api.openalex.org": 503}))
    run(project(tmp_path, EVERY_VERDICT), capsys)
    assert len(net.calls) == 3                         # one request, retried twice; then the host counts as down


def test_a_429_or_5xx_is_retried_twice(tmp_path, capsys, online, monkeypatch):
    waits = []
    monkeypatch.setattr(bib_lookup, "_sleep", waits.append)
    net = online(every_verdict_net())
    net.status = {"api.openalex.org": [503, 429]}     # then the host answers
    bib = EVERY_VERDICT.split("@article{late")[0]
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and "1 verified" in summary(out) and len(net.calls) == 3
    assert [w for w in waits if w >= 1] == list(bib_lookup.BACKOFF_S)


@pytest.mark.parametrize("status", [401, 403])
def test_openalex_refusing_the_request(tmp_path, capsys, online, status):
    online(Net(status={"api.openalex.org": status}))
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2
    assert f"lookup: OpenAlex refused the request ({status}); set OPENALEX_API_KEY if it now needs a key" in out


def test_kit_no_network_checks_nothing_and_exits_two(tmp_path, capsys, monkeypatch):
    def boom(*a):
        raise AssertionError("a request under KIT_NO_NETWORK")
    monkeypatch.setattr(bib_lookup, "fetch", boom)
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2
    assert "unchecked: good: KIT_NO_NETWORK is set" in out.splitlines()
    assert "lookup: 6 entries unchecked: KIT_NO_NETWORK is set" in out.splitlines()


def test_the_real_fetch_refuses_under_kit_no_network():
    assert bib_lookup.fetch("https://api.openalex.org/works", {}, {})[0] == 0


def test_the_socket_guard_stops_the_real_fetch(monkeypatch):
    """Without KIT_NO_NETWORK, conftest's guard still stops a request (aimed at TEST-NET-1, an address never
    routed, so a broken guard reaches no service)."""
    monkeypatch.delenv("KIT_NO_NETWORK")
    monkeypatch.delenv("LIT_NO_NETWORK")
    status, body = bib_lookup.fetch("https://192.0.2.1/works", {"search": "x"}, {"User-Agent": bib_lookup.user_agent()})
    assert status == 0 and "a test tried to reach the network" in body


def test_the_socket_guard_lets_loopback_through_and_stops_the_rest():
    import socket
    assert socket.getaddrinfo("127.0.0.1", 9)
    for call in (lambda: socket.getaddrinfo("api.openalex.org", 443), lambda: socket.gethostbyname("example.org"),
                 lambda: socket.gethostbyname_ex("example.org"), lambda: socket.gethostbyaddr("192.0.2.1"),
                 lambda: socket.getnameinfo(("192.0.2.1", 53), 0)):
        with pytest.raises(OSError, match="a test tried to reach the network"):
            call()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        with pytest.raises(OSError, match="a test tried to reach the network"):
            udp.sendto(b"x", ("192.0.2.1", 53))
        udp.sendto(b"x", ("127.0.0.1", 9))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
        assert isinstance(tcp.connect_ex(("127.0.0.1", 9)), int)   # loopback: the guard doesn't refuse it


# --- reading the .bib ------------------------------------------------------------------------------------------
def test_nocite_star_cites_every_entry(tmp_path, capsys, online):
    online(every_verdict_net())
    code, out, _ = run(project(tmp_path, EVERY_VERDICT, "\\cite{good}"), capsys)
    assert summary(out).startswith("lookup: 1 cited entries: 1 verified") and "not cited: 6 entries" in out
    code, out, _ = run(project(tmp_path / "b", EVERY_VERDICT, "\\cite{good}\\nocite{*}"), capsys)
    assert summary(out).startswith("lookup: 7 cited entries") and "not cited" not in out


def test_a_duplicate_key_across_files_the_first_named_wins(tmp_path, capsys, online):
    net = online(Net())
    p = project(tmp_path, "@article{k, author = {Doe, Jane}, title = {Second File Title}, year = {2020}}\n",
                files={"first.bib": "@article{k, author = {Doe, Jane}, title = {First File Title}, year = {2020}}\n"})
    write(p / "paper" / "main.tex", "\\bibliography{first,refs}\n\\cite{k}")
    code, out, _ = run(p, capsys)
    assert "duplicate: k (paper/first.bib, paper/refs.bib)" in out.splitlines()
    assert net.sent("First File Title") and not net.sent("Second File Title")


def test_a_string_defined_in_one_file_serves_the_next(tmp_path, capsys, online):
    net = online(Net())
    p = project(tmp_path, "@article{k, author = {Doe, Jane}, title = {A Ghost}, journal = crim, year = {2020}}\n",
                files={"strings.bib": "@string{crim = {Criminology}}\n"})
    write(p / "paper" / "main.tex", "\\bibliography{strings,refs}\n\\cite{k}")
    run(p, capsys)
    assert [pr["search"] for u, pr, _ in net.calls if u.endswith("/sources")] == ["Criminology"]


def test_biblatex_fields_eprints_urls_and_crossref():
    refs = {r["citekey"]: r for r in parse(r"""
@string{aer = {American Economic Review}}
@article{bl, author = {Doe, Jane}, title = {A biblatex Entry}, journaltitle = {Criminology}, date = {2019-05}}
@article{lev, author = {Levitt, Steven D.}, title = {Police}, journal = aer # { Papers}, year = 1997}
@article{eprintonly, author={A, B}, title={Some arXiv paper}, eprint={2101.00001}, eprinttype={arxiv}, year={2021}}
@misc{prefixed, author={A, B}, title={Prefixed}, eprint={arXiv:2103.00002v1}, year={2021}}
@misc{tilde, author={A, B}, title={Tilde}, url={https://example.edu/~me/see-arxiv.org/abs/2104.00003}}
@article{escaped, author={A, B}, title={Escaped}, doi={10.1000/abc\_def}}
@article{oldarxiv, author={A, B}, title={Old arXiv paper}, eprint={hep-th/9901001}, eprinttype={arXiv}, year={1999}}
@article{urlarxiv, author={A, B}, title={URL arXiv paper}, url={https://arxiv.org/abs/2301.01234v3}, year={2023}}
@article{notearxiv, author={A, B}, title={Note arXiv paper}, journal={arXiv preprint arXiv:2302.04567}, year={2023}}
@article{doiurl, author={A, B}, title={DOI URL paper}, url={https://doi.org/10.1093/qje/qjx001}, year={2017}}
@article{doifield, author={A, B}, title={DOI field paper}, doi={https://doi.org/10.1/ABC}, year={2017}}
@incollection{chap, crossref = {handbook}, author = {Chalfin, Aaron}, title = {Economic Costs of Crime}}
@book{handbook, editor = {Jennings, Wesley}, title = {Encyclopedia of Crime and Punishment}, year = {2016}}
""")}
    assert refs["bl"]["year"] == 2019 and refs["bl"]["venue"] == "Criminology"
    assert refs["lev"]["venue"] == "American Economic Review Papers" and refs["lev"]["year"] == 1997
    assert refs["eprintonly"]["arxiv"] == "2101.00001" and refs["oldarxiv"]["arxiv"] == "hep-th/9901001"
    assert refs["prefixed"]["arxiv"] == "2103.00002"
    assert refs["tilde"]["url"] == "https://example.edu/~me/see-arxiv.org/abs/2104.00003"
    assert refs["tilde"]["arxiv"] == "2104.00003" and refs["escaped"]["doi"] == "10.1000/abc_def"
    assert refs["urlarxiv"]["arxiv"] == "2301.01234" and refs["notearxiv"]["arxiv"] == "2302.04567"
    assert refs["doiurl"]["doi"] == "10.1093/qje/qjx001" and refs["doifield"]["doi"] == "10.1/ABC"
    assert refs["chap"]["venue"] == "Encyclopedia of Crime and Punishment" and refs["chap"]["year"] == 2016
    assert refs["chap"]["title"] == "Economic Costs of Crime" and refs["chap"]["authors"] == ["Chalfin, Aaron"]
    assert refs["handbook"]["authors"] == ["Jennings, Wesley"]   # an edited book: its editors


def test_parenthesised_entries_and_unreadable_ones():
    refs = parse("@article(paren, author = {Roe, R.}, title = {Crime (and) Punishment}, year = {2001})\n"
                 "@comment{ @article{commented, title={Inside a comment}} }\n"
                 "@article{broken, title = {Unclosed\n"
                 "@article{after, title = {After}, year = {2000}}\n")
    by = {r["citekey"]: r for r in refs}
    assert by["paren"]["title"] == "Crime (and) Punishment" and "commented" not in by
    assert by["broken"].get("unreadable") and by["after"]["title"] == "After"


def test_parenthesised_entry_with_and_without_lookup(tmp_path, capsys, online):
    bib = "@article(paren, author = {Roe, R.}, title = {Crime (and) Punishment}, year = {2001})\n"
    p = project(tmp_path, bib, "\\cite{paren}")
    assert main(["--project", str(p)]) == 0
    assert capsys.readouterr().out == "no DOI or URL: paren\n" \
        "no stored copy: 1 cited reference (sources.py check lists them)\n"                  # kit 0.20.0's line
    net = online(Net())
    run(p, capsys)
    assert net.sent("Crime and Punishment")         # lit 0.7.2: sent as plain words, without the parentheses


def test_an_unreadable_cited_entry(tmp_path, capsys, online):
    online(Net())
    code, out, _ = run(project(tmp_path, "@article{broken, title = {Unclosed\n", "\\cite{broken}"), capsys)
    assert "unchecked: broken: could not read the entry" in out.splitlines() and code == 0


def test_bib_order_follows_the_manuscript():
    import check_bib
    assert "bib_order" in check_bib.Manuscript._fields


def test_bib_order_is_the_naming_order(tmp_path):
    import check_bib
    p = project(tmp_path, "", files={"zeta.bib": "", "alpha.bib": ""})
    write(p / "paper" / "main.tex", "\\bibliography{zeta,alpha}\n\\addbibresource{refs.bib}")
    doc = check_bib.manuscript(p / "paper", ["main.tex"])
    assert [b.name for b in doc.bib_order] == ["zeta.bib", "alpha.bib", "refs.bib"]
    assert doc.bibs == set(doc.bib_order)


# --- what is sent ----------------------------------------------------------------------------------------------
PRIVATE = r"""
@unpublished{u1, author = {Me, A.}, title = {Unpublished Title}, year = {2026}}
@misc{m1, author = {Me, A.}, title = {Mimeo Title}, note = {Mimeo, University of Somewhere}, year = {2026}}
@article{m2, author = {Me, A.}, title = {Review Title}, journal = {Under review}, year = {2026}}
@techreport{m3, author = {Me, A.}, title = {Draft Title}, type = {Working draft}, year = {2026}}
@misc{m4, author = {Me, A.}, title = {Prep Title}, howpublished = {In preparation}, year = {2026}}
@article{sk, author = {Me, A.}, title = {Skipped Title}, journal = {Criminology}, year = {2026}}
"""


def test_private_entries_and_skipped_keys_are_never_looked_up(tmp_path, capsys, online):
    net = online(Net())
    code, out, _ = run(project(tmp_path, PRIVATE), capsys, "--skip", "sk")
    lines = out.splitlines()
    assert "not looked up: u1 (unpublished)" in lines
    assert "not looked up: m1 (note says mimeo)" in lines
    assert "not looked up: m2 (journal says under review)" in lines
    assert "not looked up: m3 (type says draft)" in lines
    assert "not looked up: m4 (howpublished says in preparation)" in lines
    assert "not looked up: sk (--skip)" in lines
    assert net.calls == [] and code == 0 and "6 not looked up" in summary(out)


def test_requests_carry_only_the_entry_data_and_go_to_two_hosts(tmp_path, capsys, online, monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-123")
    net = online(every_verdict_net())
    bib = EVERY_VERDICT + PRIVATE + "@misc{ax, author = {B, A}, title = {Some arXiv paper}, eprint = {2101.00001}, " \
                                    "archivePrefix = {arXiv}, year = {2021}}\n"
    run(project(tmp_path, bib), capsys)
    refs = [r for r in parse(bib) if not r.get("unreadable")]
    titles = {r["title"] for r in refs if r.get("title")}
    allowed = {"search": titles | {r["venue"] for r in refs if r.get("venue")},
               "filter": {f"publication_year:{r['year']}" for r in refs if r.get("year")}
               | {f"primary_location.source.id:{source_id(r['venue'])},publication_year:{r['year']},has_doi:true"
                  for r in refs if r.get("venue") and r.get("year")},
               "id_list": {r["arxiv"] for r in refs if r.get("arxiv")},
               "search_query": {f'ti:"{t}"' for t in titles},
               "select": {bib_lookup.FIELDS, bib_lookup.DOI_FIELDS, bib_lookup.SOURCE_FIELDS},
               "per-page": {"1", "5", "10"}, "max_results": {"1", "5"}}
    dois = {r["doi"] for r in refs if r.get("doi")}
    assert net.calls
    for url, params, headers in net.calls:
        u = urlparse(url)
        assert u.scheme == "https" and u.hostname in HOSTS and not u.query
        assert u.path in ("/works", "/sources", "/api/query") or unquote(u.path).split("doi.org/", 1)[1] in dois
        for name, value in params.items():
            if name == "api_key":
                assert u.hostname == "api.openalex.org" and value == "k-123"
            else:
                assert value in allowed[name], (name, value)
        assert ("api_key" in params) == (u.hostname == "api.openalex.org")
    for private in ("Unpublished Title", "Mimeo Title", "Review Title", "Draft Title", "Prep Title", "Me, A."):
        assert not net.sent(private)


def test_the_user_agent_carries_no_url_or_address(tmp_path, capsys, online):
    net = online(every_verdict_net())
    run(project(tmp_path, EVERY_VERDICT), capsys)
    agents = {h["User-Agent"] for _, _, h in net.calls}
    assert len(agents) == 1
    agent = agents.pop()
    assert re.fullmatch(r"research-kit-lit/\d+\.\d+\.\d+", agent), agent
    assert set(h for _, _, hs in net.calls for h in hs) <= {"User-Agent", "Accept"}


# --- the cache -------------------------------------------------------------------------------------------------
def cache_files():
    return sorted(p for p in bib_lookup.cache_dir().rglob("*.json"))


def test_a_second_run_makes_no_request(tmp_path, capsys, online):
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    code1, out1, _ = run(p, capsys)
    first = len(net.calls)
    code2, out2, _ = run(p, capsys)
    assert len(net.calls) == first and code1 == code2
    assert out2.replace("(5 from the cache)", "(0 from the cache)") == out1
    data = json.loads(cache_files()[0].read_text())
    assert {"version", "verdict", "notes", "record", "date"} <= set(data)


def test_an_edited_entry_is_looked_up_again(tmp_path, capsys, online):
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    run(p, capsys)
    net.calls.clear()
    write(p / "paper" / "refs.bib", EVERY_VERDICT.replace("{2020}", "{2021}"))   # ghost's year
    run(p, capsys)
    assert net.sent("An Invented Paper on Crime") and not net.sent("Criminal Deterrence")


def test_a_changed_journal_takes_effect_on_a_cached_miss(tmp_path, capsys, online):
    online(Net(sources={"Criminology": ["Criminology"]}))
    p = project(tmp_path, "@article{g, author = {Doe, Jane}, title = {A Ghost}, journal = {Crim. Weekly}, year = {2020}}")
    assert "not confirmed: g (article): venue not in OpenAlex" in run(p, capsys)[1]
    write(p / "paper" / "refs.bib", "@article{g, author = {Doe, Jane}, title = {A Ghost}, journal = {Criminology}, "
                                    "year = {2020}}")
    code, out, _ = run(p, capsys)
    assert "not found: g (article, Criminology)" in out and "(1 from the cache)" in out and code == 1


def test_refresh_all_and_refresh_some(tmp_path, capsys, online):
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    run(p, capsys)
    net.calls.clear()
    run(p, capsys, "--refresh")
    assert net.sent("Criminal Deterrence") and net.sent("An Invented Paper on Crime")
    net.calls.clear()
    code, out, _ = run(p, capsys, "--refresh", "late")
    assert net.sent("Criminal Deterrence") and not net.sent("An Invented Paper on Crime")
    assert "(4 from the cache)" in out


def test_a_new_rules_version_ignores_the_cache(tmp_path, capsys, online, monkeypatch):
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    run(p, capsys)
    monkeypatch.setattr(bib_lookup, "RULES_VERSION", bib_lookup.RULES_VERSION + 1)
    net.calls.clear()
    run(p, capsys)
    assert net.sent("Criminal Deterrence") and net.sent("An Invented Paper on Crime")


@pytest.mark.parametrize("days,again", [(13, set()), (15, {"An Invented Paper on Crime"}),
                                        (179, {"An Invented Paper on Crime"}),
                                        (181, {"An Invented Paper on Crime", "Criminal Deterrence"})])
def test_expiry(tmp_path, capsys, online, monkeypatch, days, again):
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    run(p, capsys)
    now = bib_lookup._now()
    monkeypatch.setattr(bib_lookup, "_now", lambda: now + timedelta(days=days))
    net.calls.clear()
    run(p, capsys)
    assert {t for t in ("An Invented Paper on Crime", "Criminal Deterrence") if net.sent(t)} == again


def test_unchecked_is_never_cached(tmp_path, capsys, online):
    net = online(Net(status={"api.openalex.org": 0}))
    p = project(tmp_path, EVERY_VERDICT)
    run(p, capsys)
    assert cache_files() == []
    net.status = {}
    net.calls.clear()
    run(p, capsys)
    assert net.sent("Criminal Deterrence")


def test_an_unreadable_cache_file_is_replaced(tmp_path, capsys, online):
    net = online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT)
    run(p, capsys)
    for f in cache_files():
        f.write_text("{not json")
    net.calls.clear()
    code, out, _ = run(p, capsys)
    assert net.sent("Criminal Deterrence") and "(0 from the cache)" in out
    assert all(json.loads(f.read_text())["version"] == (bib_lookup.SOURCES_VERSION if "sources" in f.parts
                                                        else bib_lookup.RULES_VERSION) for f in cache_files())


def test_an_unwritable_cache_warns_once_and_the_run_goes_on(tmp_path, capsys, online, monkeypatch):
    blocked = write(tmp_path / "blocked", "a file where the cache folder would be\n")
    monkeypatch.setenv("LIT_CACHE_DIR", str(blocked))
    online(every_verdict_net())
    code, out, err = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 1 and "1 verified" in summary(out)
    assert err.count("warning: the lookup cache") == 1


def test_two_writers_at_once(tmp_path):
    cache = bib_lookup.Cache(bib_lookup.cache_dir())
    errors = []

    def writer(n):
        try:
            for i in range(60):
                cache.put(f"{i % 4:064x}", {"verdict": "verified", "writer": n, "notes": [], "record": None})
        except Exception as e:                         # noqa: BLE001 - reported below
            errors.append(e)
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    files = list(bib_lookup.cache_dir().rglob("*"))
    assert sorted(f.name for f in files if f.is_file()) == sorted(f"{i:064x}.json" for i in range(4))
    assert all(json.loads(f.read_text())["verdict"] == "verified" for f in files if f.is_file())


def test_two_processes_at_once(tmp_path):
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import lit_lookup as b\n"
            "c = b.Cache(b.cache_dir())\n"
            "for i in range(80): c.put(f'{i % 3:064x}', {'verdict': 'partial', 'notes': [], 'record': None})\n")
    procs = [subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS)]) for _ in range(4)]
    assert [p.wait() for p in procs] == [0] * 4
    files = [f for f in bib_lookup.cache_dir().rglob("*") if f.is_file()]
    assert len(files) == 3 and all(json.loads(f.read_text())["verdict"] == "partial" for f in files)


def test_an_interrupted_run_keeps_the_entries_it_finished(tmp_path, capsys, online):
    net = every_verdict_net()

    def interrupted(url, params, headers):
        if "An Invented Paper" in json.dumps(params):
            raise KeyboardInterrupt
        return net(url, params, headers)
    online(interrupted)
    p = project(tmp_path, EVERY_VERDICT)
    with pytest.raises(KeyboardInterrupt):
        run(p, capsys)
    online(net)
    net.calls.clear()
    run(p, capsys)
    assert net.sent("An Invented Paper on Crime")
    assert not net.sent("Criminal Deterrence") and not net.sent("10.1257")


def test_the_cache_path(monkeypatch, tmp_path):
    monkeypatch.setenv("LIT_CACHE_DIR", str(tmp_path / "c"))
    assert bib_lookup.cache_dir() == tmp_path / "c" / "bib_lookup"
    monkeypatch.delenv("LIT_CACHE_DIR")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "x"))
    assert bib_lookup.cache_dir() == tmp_path / "x" / "lit" / "bib_lookup"
    monkeypatch.setenv("XDG_CACHE_HOME", "relative")
    assert bib_lookup.cache_dir() == Path.home() / ".cache" / "lit" / "bib_lookup"
    monkeypatch.delenv("XDG_CACHE_HOME")
    assert bib_lookup.cache_dir() == Path.home() / ".cache" / "lit" / "bib_lookup"


def test_a_relative_lit_cache_dir_is_an_error(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LIT_CACHE_DIR", "relative")
    monkeypatch.delenv("KIT_NO_NETWORK")
    code, _, err = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2 and "LIT_CACHE_DIR" in err


# --- output ----------------------------------------------------------------------------------------------------
def test_not_cited_is_a_count_and_list_uncited_lists_them(tmp_path, capsys, online):
    online(every_verdict_net())
    p = project(tmp_path, EVERY_VERDICT, "\\cite{good}")
    out = run(p, capsys)[1]
    assert "not cited: 6 entries" in out.splitlines() and "  ghost" not in out
    out = run(p, capsys, "--list-uncited")[1]
    lines = out.splitlines()
    i = lines.index("not cited: 6 entries")
    assert lines[i + 1:i + 7] == ["  late", "  wrongauthor", "  ghost", "  bookmiss", "  bare", "  mine"]


def test_progress_goes_to_stderr(tmp_path, capsys, online):
    online(Net())
    bib = "".join(f"@book{{b{i}, author = {{Doe, Jane}}, title = {{Book {i}}}, year = {{2000}}}}\n" for i in range(45))
    code, out, err = run(project(tmp_path, bib), capsys)
    assert "lookup: 20 of 45 entries" in err and "lookup: 40 of 45 entries" in err and "of 45" not in out


def test_lookup_flags_need_lookup(tmp_path, capsys):
    p = project(tmp_path, EVERY_VERDICT)
    for flags in (["--refresh"], ["--skip", "x"], ["--list-uncited"], ["-v"]):
        with pytest.raises(SystemExit) as e:
            main(["--project", str(p), *flags])
        assert e.value.code == 2


# --- no change elsewhere ---------------------------------------------------------------------------------------
def test_output_without_lookup_is_unchanged(tmp_path, capsys):
    bib = "@article{smith2020,\n  title = {A},\n  doi = {10.1/x},\n}\n@book{jones2019,\n  title = {B},\n}\n"
    p = project(tmp_path, bib, "\\citep[p.~2]{smith2020} and \\citet{jones2019} \\cite{ghost}")
    assert main(["--project", str(p)]) == 1
    assert capsys.readouterr().out == "no DOI or URL: jones2019\nmissing from .bib: ghost\n" \
        "no stored copy: 3 cited references (sources.py check lists them)\n"                 # kit 0.20.0's line


def test_bib_lookup_carries_the_licence_notice():
    head = (SCRIPTS / "lit_lookup.py").read_text(encoding="utf-8")[:3000]
    assert "Research Desk" in head and "Copyright 2026 Naji Kayal" in head and "Apache License 2.0" in head
    assert "commit 38a618d" in head and "plugins/lit/licenses/research-desk/LICENSE" in head
    assert "removed:" in head and "added:" in head
