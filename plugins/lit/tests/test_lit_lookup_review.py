"""check_bib.py --lookup after code review (references spec §10). Offline, as in test_bib_lookup.py, whose
replayed network and helpers these tests use."""
from datetime import datetime, timezone

import pytest

import lit_kit  # noqa: F401 - the kit's scripts and test helpers on sys.path
import lit_lookup as bib_lookup
from test_lit_lookup import EVERY_VERDICT, Net, every_verdict_net, judge, online, parse, project, run, summary, work  # noqa: F401


# --- B1: markup in record titles, and ampersands ----------------------------------------------------------------
@pytest.mark.parametrize("entry,record", [
    ("The COVID-19 Pandemic and Crime", "The <scp>COVID</scp>‐19 Pandemic and Crime"),
    ("The Effect of the EITC on Crime", "The Effect of the <scp>EITC</scp> on Crime"),
    ("Air Pollution (PM2.5) and Violent Crime", "Air Pollution (PM<sub>2.5</sub>) and Violent Crime"),
    ("Race and Policing in America", "Race &amp; Policing in America"),
    ("Race \\& Policing in America", "Race and Policing in America"),
])
def test_markup_in_record_titles_and_ampersands(entry, record):
    r = judge(f"@article{{k, author = {{Card, David}}, title = {{{entry}}}, year = {{2021}}}}",
              work(record, ["David Card"], 2021))
    assert r["verdict"] == "verified" and r["notes"] == [], (entry, record, r)
    assert "<" not in r["record"]["title"] and "&amp;" not in r["record"]["title"]


# --- B2: in test_bib_lookup.py, beside the exit-code tests it changes -----------------------------------------


# --- I1: a wrong DOI hidden by the title search ------------------------------------------------------------------
def test_a_doi_typo_hidden_by_the_title_search_is_a_mismatch(tmp_path, capsys, online):
    """The DOI leads to the next paper in the same issue (same year); the title search finds the right one."""
    right = work("Police and Crime in Cities", ["David Card"], 2015, "Econometrica", "10.1/ecta.101", "W2")
    neighbour = work("Schools and Wages", ["Ann Other"], 2015, "Econometrica", "10.1/ecta.102", "W3")
    online(Net(dois={"10.1/ecta.102": neighbour}, titles={"police and crime": [right]},
               sources={"Econometrica": ["Econometrica"]}))
    bib = "@article{k, author = {Card, David}, title = {Police and Crime in Cities}, journal = {Econometrica}, " \
          "year = {2015}, doi = {10.1/ecta.102}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 1
    assert out.splitlines()[0].startswith("mismatch: k: its DOI leads to another work: “Schools and Wages”; the record: "
                                          "Police and Crime in Cities, David Card, 2015")


def test_a_doi_of_another_paper_by_the_same_author_is_a_mismatch(tmp_path, capsys, online):
    right = work("Police and Crime in Cities", ["David Card"], 2015, "Econometrica", "10.1/a", "W2")
    other = work("Minimum Wages Again", ["David Card"], 2009, "ILR Review", "10.1/b", "W3")
    online(Net(dois={"10.1/b": other}, titles={"police and crime": [right]}))
    bib = "@article{k, author = {Card, David}, title = {Police and Crime in Cities}, year = {2015}, doi = {10.1/b}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 1 and out.startswith("mismatch: k: its DOI leads to another work: “Minimum Wages Again”")


def test_a_doi_record_with_another_title_and_no_better_match_stays_partial(tmp_path, capsys, online):
    online(Net(dois={"10.1/x": work("The Published Title", ["David Card"], 2016, "Econometrica", "10.1/x")}))
    bib = "@article{k, author = {Card, David}, title = {Old Working Paper Title}, year = {2015}, doi = {10.1/x}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and out.startswith("partial: k: the DOI's record has another title: “The Published Title”")


# --- I2: false author mismatches ---------------------------------------------------------------------------------
@pytest.mark.parametrize("entry,record", [
    ("M{\\\"u}ller, Hans", "Hans Mueller"),
    ("Mueller, Hans", "Hans Müller"),
    ("Sch{\\\"o}n, Lena", "Lena Schoen"),
    ("B{\\\"a}r, Anna", "Anna Baer"),
    ("Juan Garc{\\'i}a M{\\'a}rquez", "Juan García"),
])
def test_umlaut_spellings_and_names_without_a_comma(entry, record):
    r = judge(f"@article{{k, author = {{{entry}}}, title = {{A Study of Firms}}, year = {{2015}}}}",
              work("A Study of Firms", [record], 2015))
    assert r["verdict"] == "verified" and r["notes"] == [], (entry, record, r)


@pytest.mark.parametrize("author", ["Centers for Disease Control and Prevention", "United Nations",
                                    "Board of Governors of the Federal Reserve System", "World Bank",
                                    "National Academies of Sciences, Engineering, and Medicine",
                                    "Global Burden of Disease Collaborators", "RAND Corporation",
                                    "Substance Abuse and Mental Health Services Administration",
                                    "Open Science Collaboration Group", "Human Rights Watch Research Team"])
def test_more_institutional_authors(author):
    ref = parse(f"@techreport{{b, author = {{{author}}}, title = {{A Report on Crime}}, year = {{2022}}}}")[0]
    assert ref["authors"] == [author]                  # never split at its "and"
    r = bib_lookup.judge(ref, work("A Report on Crime", ["Rachel E. Morgan"], 2022), "title")
    assert r["verdict"] == "verified" and r["notes"] == ["institutional author, not compared"], author


def test_four_words_without_a_comma_are_institutional_and_initials_do_not_count():
    assert bib_lookup.institutional("Human Rights Watch Team")
    assert not bib_lookup.institutional("J. R. R. Tolkien")
    assert not bib_lookup.institutional("Garcia Marquez, Juan Carlos Maria")


def test_a_surname_that_is_an_institution_word_is_still_a_person():
    r = judge("@article{k, author = {Banks, James and Board, Anna}, title = {A Study of Firms}, year = {2015}}",
              work("A Study of Firms", ["James Banks", "Anna Board"], 2015))
    assert r["verdict"] == "verified" and r["notes"] == []
    assert parse("@misc{x, author = {Banks, James and Board, Anna}, title = {T}}")[0]["authors"] == \
        ["Banks, James", "Board, Anna"]
    assert judge("@article{k, author = {Banks, James}, title = {A Study of Firms}, year = {2015}}",
                 work("A Study of Firms", ["Zed Other"], 2015))["verdict"] == "mismatch"


def test_people_are_still_split_at_and():
    assert parse("@misc{x, author = {Card, David and Krueger, Alan}, title = {T}}")[0]["authors"] == \
        ["Card, David", "Krueger, Alan"]


def test_editors_are_not_compared():
    r = judge("@book{h, editor = {Jennings, Wesley}, title = {Encyclopedia of Crime and Punishment}, year = {2016}}",
              work("Encyclopedia of Crime and Punishment", ["Someone Else"], 2016))
    assert r["verdict"] == "verified" and r["notes"] == ["editors only, not compared"]


# --- I3: forthcoming ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fields", ["year = {forthcoming}", "year = {In press}", "year = {2027}",
                                    "year = {2025}, note = {Accepted at Criminology}",
                                    "year = {2025}, pubstate = {forthcoming}", "date = {2027-03}"])
def test_a_forthcoming_entry_is_never_not_found(tmp_path, capsys, online, monkeypatch, fields):
    monkeypatch.setattr(bib_lookup, "_now", lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))
    online(Net(sources={"Criminology": ["Criminology"]}))
    bib = f"@article{{f, author = {{Doe, Jane}}, title = {{A Coming Paper}}, journal = {{Criminology}}, {fields}}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and out.splitlines()[0] == "not confirmed: f (article): forthcoming; check its URL"


# --- I4: more privacy markers ------------------------------------------------------------------------------------
PRIVATE_MORE = r"""
@misc{p1, author = {Me, A.}, title = {Mimeograph Title}, note = {Mimeograph}, year = {2020}}
@article{p2, author = {Me, A.}, title = {Progress Title}, journal = {Work in progress}, year = {2020}}
@article{p3, author = {Me, A.}, title = {RR Title}, note = {Revise and resubmit at a journal}, year = {2020}}
@article{p4, author = {Me, A.}, title = {RandR Title}, note = {R\&R}, year = {2020}}
@techreport{p5, author = {Me, A.}, title = {Preliminary Title}, type = {Preliminary version}, year = {2020}}
@misc{p6, author = {Me, A.}, title = {Cite Title}, note = {Please do not cite}, year = {2020}}
@misc{p7, author = {Me, A.}, title = {Circulate Title}, annotation = {Do not circulate}, year = {2020}}
@article{p8, author = {Me, A.}, title = {Pubstate Title}, pubstate = {submitted}, year = {2020}}
@article{p9, author = {Me, A.}, title = {Addendum Title}, addendum = {Unpublished data}, year = {2020}}
"""


def test_more_privacy_markers_are_never_sent(tmp_path, capsys, online):
    net = online(Net())
    code, out, _ = run(project(tmp_path, PRIVATE_MORE), capsys)
    lines = out.splitlines()
    for line in ("not looked up: p1 (note says mimeograph)", "not looked up: p2 (journal says in progress)",
                 "not looked up: p3 (note says revise and resubmit)", "not looked up: p4 (note says r&r)",
                 "not looked up: p5 (type says preliminary)", "not looked up: p6 (note says do not cite)",
                 "not looked up: p7 (annotation says do not circulate)", "not looked up: p8 (pubstate says submitted)",
                 "not looked up: p9 (addendum says unpublished)"):
        assert line in lines, line
    assert net.calls == [] and "9 not looked up" in summary(out)


# --- I5: crashes -------------------------------------------------------------------------------------------------
def test_an_incomplete_read_is_a_network_error(monkeypatch):
    import http.client
    import urllib.request

    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            raise http.client.IncompleteRead(b"partial")
    monkeypatch.delenv("KIT_NO_NETWORK")
    monkeypatch.delenv("LIT_NO_NETWORK")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Answer())
    status, body = bib_lookup.fetch("https://api.openalex.org/works", {"search": "x"}, {})
    assert status == 0 and "IncompleteRead" in body


@pytest.mark.parametrize("body", ["[1, 2, 3]", '{"results": [1, "x", null]}', '{"results": [{"title": 5, '
                                  '"authorships": "x", "primary_location": [1]}]}'])
def test_json_that_is_not_the_expected_shape(tmp_path, capsys, online, body):
    online(lambda url, params, headers: (200, body))
    code, out, err = run(project(tmp_path, EVERY_VERDICT.split("@article{late")[0]), capsys)
    assert any(f"{v}: good" in out for v in ("unchecked", "not confirmed", "not found", "partial"))
    assert "Traceback" not in err


def test_an_unexpected_error_in_the_lookup_is_exit_two_in_one_line(tmp_path, capsys, online, monkeypatch):
    online(Net())

    def boom(self, ref):
        raise ValueError("something odd")
    monkeypatch.setattr(bib_lookup.Session, "check", boom)
    code, out, err = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2 and err.strip().splitlines() == ["check_bib: ERROR: the lookup failed: ValueError: something odd"]


# --- I6: a single network error ----------------------------------------------------------------------------------
def test_one_network_error_is_retried_once(tmp_path, capsys, online, monkeypatch):
    waits = []
    monkeypatch.setattr(bib_lookup, "_sleep", waits.append)
    net = online(every_verdict_net())
    net.status = {"api.openalex.org": [0]}           # one error, then answers
    code, out, _ = run(project(tmp_path, EVERY_VERDICT.split("@article{late")[0]), capsys)
    assert code == 0 and "1 verified" in summary(out) and len(net.calls) == 2
    assert [w for w in waits if w >= 1] == [bib_lookup.BACKOFF_S[0]]


def test_one_failed_request_does_not_take_the_host_down(tmp_path, capsys, online):
    net = online(every_verdict_net())
    net.status = {"api.openalex.org": [0, 0]}        # one request fails (with its retry), then answers
    code, out, _ = run(project(tmp_path, EVERY_VERDICT.split("@book")[0]), capsys)
    assert code == 2 and "unchecked: good: api.openalex.org unreachable" in out.splitlines()
    assert "1 partial, 1 mismatch, 1 not found" in summary(out)


def test_two_failed_requests_in_a_row_take_the_host_down(tmp_path, capsys, online):
    net = online(every_verdict_net())
    net.status = {"api.openalex.org": 0}
    code, _, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2 and len(net.calls) == 4         # two requests, each retried once; then no more


# --- I7: main titles from a search -------------------------------------------------------------------------------
@pytest.mark.parametrize("entry,record", [
    ("Policing: A Review of the Evidence", "Policing: Lessons from Chicago"),
    ("Brown vs. Board of Education Revisited", "Brown vs. Segregation in Southern Schools"),
    ("St. Louis and the Police", "St. Paul and Its Schools"),
])
def test_short_main_titles_from_a_search_do_not_agree(entry, record):
    e = f"@article{{k, author = {{Card, David}}, title = {{{entry}}}, year = {{2015}}}}"
    assert judge(e, work(record, ["David Card"], 2015)) is None
    if entry.startswith("Policing"):                   # reached through the DOI, the main title is enough
        assert judge(e, work(record, ["David Card"], 2015), "doi")["notes"] == ["subtitle differs"]


# --- I9: venues --------------------------------------------------------------------------------------------------
def test_a_newspaper_source_is_not_a_known_venue(tmp_path, capsys, online):
    net = online(Net(sources={"The New York Times": [{"display_name": "The New York Times", "type": "other"}],
                              "Criminology": [{"display_name": "Criminology", "type": "journal",
                                               "id": "https://openalex.org/S2"}]}))
    bib = "@article{nyt, author = {Doe, Jane}, title = {Crime Falls}, journal = {The New York Times}, year = {2019}}\n" \
          "@article{cr, author = {Doe, Jane}, title = {Crime Rises}, journal = {Criminology}, year = {2019}}\n"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert "not confirmed: nyt (article): venue not in OpenAlex" in out and "not found: cr (article, Criminology)" in out
    assert all(p["select"] == bib_lookup.SOURCE_FIELDS for u, p, _ in net.calls if u.endswith("/sources"))
    assert "type" in bib_lookup.SOURCE_FIELDS.split(",")


# --- M1, M4, M9 --------------------------------------------------------------------------------------------------
def test_exit_two_still_lists_every_line(tmp_path, capsys, online):
    bib = EVERY_VERDICT + "@misc{pre, author = {Author, Bea}, title = {A Preprint}, year = {2022}}\n"
    net = every_verdict_net()
    net.status = {"export.arxiv.org": 0}
    online(net)
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 2 and "not found: ghost (article, Criminology)" in out
    assert "unchecked: pre: export.arxiv.org unreachable" in out and "1 not found" in summary(out)


def test_a_rate_limit_and_a_refused_key_say_so(tmp_path, capsys, online, monkeypatch):
    online(Net(status={"api.openalex.org": 429}))
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2 and "unchecked: good: api.openalex.org rate-limited" in out.splitlines()
    assert "lookup: 5 entries unchecked: api.openalex.org rate-limited; rerun to finish (the cache keeps the rest)" \
        in out.splitlines()
    monkeypatch.setenv("OPENALEX_API_KEY", "bad-key")
    online(Net(status={"api.openalex.org": 401}))
    code, out, _ = run(project(tmp_path / "b", EVERY_VERDICT), capsys)
    assert code == 2 and "lookup: OpenAlex refused the API key (401); check OPENALEX_API_KEY" in out.splitlines()


BUDGET_429 = ('{"error":"Rate limit exceeded","message":"Insufficient budget. This request has no API key, so it '
              'counts against the free daily budget shared by everyone on your network\'s IP address"}')


def test_a_spent_daily_budget_is_named_and_not_retried(tmp_path, capsys, online, monkeypatch):
    """OpenAlex's 429 for a spent daily budget (seen live, 2026-12-02): no retries, and the line says what to do."""
    calls = []

    def net(url, params, headers):
        calls.append(url)
        return (429, BUDGET_429) if "openalex" in url else (200, "")
    online(net)
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    lines = out.splitlines()
    assert code == 2 and sum("openalex" in c for c in calls) == 1       # one request, then the host is down
    assert "unchecked: good: OpenAlex's free daily budget for this network is used up (it resets at midnight UTC)" \
        in lines
    assert any(ln.startswith("lookup: 5 entries unchecked: OpenAlex's free daily budget for this network is used up")
               and "set OPENALEX_API_KEY to a free key of your own" in ln and "help.openalex.org" in ln for ln in lines)
    monkeypatch.setenv("OPENALEX_API_KEY", "k-1")
    calls.clear()
    code, out, _ = run(project(tmp_path / "b", EVERY_VERDICT), capsys)
    assert code == 2 and any("OpenAlex's daily budget for OPENALEX_API_KEY is used up" in ln
                             and "rerun after the reset" in ln for ln in out.splitlines())
    assert "k-1" not in out                                               # the key is never printed


def test_refresh_of_a_key_that_is_not_cited_warns(tmp_path, capsys, online):
    online(every_verdict_net())
    code, out, err = run(project(tmp_path, EVERY_VERDICT, "\\cite{good}"), capsys, "--refresh", "ghost", "nokey")
    assert "check_bib: warning: --refresh ghost: not a cited entry" in err
    assert "check_bib: warning: --refresh nokey: not a cited entry" in err


def test_the_rules_version_was_raised_after_review():
    assert bib_lookup.RULES_VERSION >= 2
