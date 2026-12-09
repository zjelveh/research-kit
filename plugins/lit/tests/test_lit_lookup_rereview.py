"""check_bib.py --lookup after the re-review of 25098bb (references spec §10): the reviewer's probe cases
(probe6.py), each a test, and the fixes N1-N8. Offline, as in test_bib_lookup.py."""
import json
from datetime import datetime, timezone
from urllib.parse import unquote, urlparse

import pytest

import lit_kit  # noqa: F401 - the kit's scripts and test helpers on sys.path
import lit_lookup as bib_lookup
from test_lit_lookup import Net, judge, online, parse, project, run, work  # noqa: F401

KNOWN = ("Criminology", "American Economic Review", "Journal of Public Economics", "The Lancet")


def W(title, authors, year, doi=None, venue=None):
    """A work as the probes write it (no landing page)."""
    return {"id": "https://openalex.org/W1", "title": title, "publication_year": year,
            "doi": f"https://doi.org/{doi}" if doi else None,
            "authorships": [{"author": {"display_name": a}} for a in authors],
            "primary_location": {"source": {"display_name": venue} if venue else None}}


def make(dois, search, known=KNOWN):
    def fetch(url, params, headers):
        u = urlparse(url)
        if u.hostname == "export.arxiv.org":
            return 200, '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"></feed>'
        if u.path.startswith("/works/"):
            w = dois.get(unquote(u.path).split("doi.org/", 1)[1].lower())
            return (404, "") if w is None else (200, json.dumps(w))
        if u.path == "/sources":
            return 200, json.dumps({"results": [{"display_name": n, "type": "journal", "id": f"https://openalex.org/S{i}"}
                                                for i, n in enumerate(known) if n.lower() == params["search"].lower()]})
        if params.get("filter", "").startswith("primary_location.source.id:"):
            return 200, json.dumps({"meta": {"count": 1}, "results": []})        # every known venue covered
        return 200, json.dumps({"results": search(params)})
    return fetch


@pytest.fixture
def go(tmp_path, monkeypatch):
    """(verdict, line or notes, EXIT1 or -) for the first entry of a .bib, as probe6.py's go()."""
    monkeypatch.delenv("KIT_NO_NETWORK")
    monkeypatch.setattr(bib_lookup, "_sleep", lambda s: None)
    monkeypatch.setattr(bib_lookup, "_now", lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))
    count = iter(range(1000))

    def call(bib, fetch):
        monkeypatch.setattr(bib_lookup, "fetch", fetch)
        ref = bib_lookup.parse_bibtex(bib)[0]
        s = bib_lookup.Session(bib_lookup.Cache(tmp_path / f"cache{next(count)}"), None, ())
        res = s.check(ref)
        shown = bib_lookup.line(ref, res) if res["verdict"] != "verified" else res.get("notes")
        return res["verdict"], shown, "EXIT1" if bib_lookup.serious(ref, res) else "-"
    return call


def J(bib, w, how="title"):
    r = bib_lookup.judge(bib_lookup.parse_bibtex(bib)[0], w, how)
    return None if r is None else (r["verdict"], r["reasons"], r["notes"])


# --- N1 (probes A, B): the DOI's record is the same work under another title ------------------------------------
def test_probe_a_journal_doi_with_the_working_paper_title_is_partial(go):
    pub = W("Do Police Reduce Crime? Evidence from City Budgets", ["Aaron Chalfin", "Justin McCrary"], 2018,
            "10.1162/rest_a_00694", "Review of Economics and Statistics")
    wp = W("Are U.S. Cities Underpoliced? Theory and Evidence", ["Aaron Chalfin", "Justin McCrary"], 2013,
           "10.3386/w18815", "NBER")
    assert go(r"@article{k, author={Chalfin, Aaron and McCrary, Justin}, title={Are U.S. Cities Underpoliced? Theory "
              r"and Evidence}, journal={Review of Economics and Statistics}, year={2018}, doi={10.1162/rest_a_00694}}",
              make({"10.1162/rest_a_00694": pub}, lambda p: [wp])) == (
        "partial", "partial: k: the DOI's record has another title: “Do Police Reduce Crime? Evidence from City "
        "Budgets”; the record: Do Police Reduce Crime? Evidence from City Budgets, Aaron Chalfin et al., 2018, Review "
        "of Economics and Statistics, https://doi.org/10.1162/rest_a_00694", "-")


def test_probe_b_a_title_in_another_language_and_a_duplicate_without_a_doi_is_partial(go):
    fr = W("L'effet de la police sur la criminalité", ["Jean Tremblay"], 2019, "10.1111/cars.12345",
           "Canadian Review of Sociology")
    dup = W("The Effect of Police on Crime", ["Jean Tremblay"], 2019, None, None)
    verdict, shown, exit1 = go(r"@article{k, author={Tremblay, Jean}, title={The Effect of Police on Crime}, "
                               r"journal={Canadian Review of Sociology}, year={2019}, doi={10.1111/cars.12345}}",
                               make({"10.1111/cars.12345": fr}, lambda p: [dup]))
    assert (verdict, exit1) == ("partial", "-")
    assert shown.startswith("partial: k: the DOI's record has another title: “L'effet de la police sur la criminalité”")


def test_the_doi_typo_cases_are_still_a_mismatch(go):
    """Another author in the same year, and the same author in another year: the title search finds the entry."""
    right = W("Police and Crime in Cities", ["David Card"], 2015, "10.1/a", "Econometrica")
    bib = r"@article{k, author={Card, David}, title={Police and Crime in Cities}, journal={Econometrica}, year={2015}, " \
          r"doi={10.1/b}}"
    for other in (W("Schools and Wages", ["Ann Other"], 2015, "10.1/b"), W("Minimum Wages Again", ["David Card"], 2009,
                                                                           "10.1/b")):
        verdict, shown, exit1 = go(bib, make({"10.1/b": other}, lambda p: [right]))
        assert (verdict, exit1) == ("mismatch", "EXIT1")
        assert shown.startswith(f"mismatch: k: its DOI leads to another work: “{other['title']}”")


def test_a_doi_record_of_the_same_work_with_another_title_alone():
    r = judge("@article{k, author = {Card, David}, title = {Old Working Paper Title}, year = {2015}, doi = {10.1/x}}",
              work("The Published Title", ["David Card"], 2016), "doi")
    assert r["verdict"] == "partial" and r["notes"] == ["the DOI's record has another title: “The Published Title”"]
    r = judge("@article{k, author = {Card, David}, title = {Old Working Paper Title}, year = {2015}, doi = {10.1/x}}",
              work("The Published Title", ["David Card"], 2019), "doi")
    assert r["verdict"] == "another work"


# --- N2 (probes C, C2, D): names without a comma --------------------------------------------------------------------
def test_probe_c_a_two_letter_surname_against_initials():
    rec = W("Corruption and Growth in Chinese Provinces", ["W. Li", "H. Cai"], 2015)
    assert J(r"@article{k, author={Wei Li and Hongbin Cai}, title={Corruption and Growth in Chinese Provinces}, "
             r"year={2015}}", rec) == ("verified", [], [])
    assert J(r"@article{k, author={Li, Wei}, title={Corruption and Growth in Chinese Provinces}, year={2015}}", rec) == \
        ("verified", [], [])


def test_probe_c2_the_same_given_name_is_not_the_same_author():
    assert J(r"@article{k, author={Wei Li}, title={Corruption and Growth in Chinese Provinces}, year={2015}}",
             W("Corruption and Growth in Chinese Provinces", ["Wei Zhang"], 2015))[0] == "mismatch"


@pytest.mark.parametrize("who", ["David Smith", "Alan Smith"])
def test_probe_d_a_shared_first_name_is_a_mismatch(who):
    title = "Minimum Wages and Employment: A Case Study of the Fast-Food Industry in New Jersey and Pennsylvania"
    assert J(f"@article{{k, author={{{who}}}, title={{{title}}}, year={{1994}}}}",
             W(title, ["David Card", "Alan B. Krueger"], 1994)) == \
        ("mismatch", [f"first author “{who}” is not among the record's authors"], [])


def test_family_name_first_without_a_comma():
    assert J(r"@article{k, author={Zhang Wei}, title={A Study of Firms}, year={2015}}",
             W("A Study of Firms", ["W. Zhang"], 2015)) == ("verified", [], [])


# --- N3, N4 (probes E, F): institutions written "Last, First", and people with institution words ---------------------
def test_probe_e_an_exported_institution_is_an_institution():
    note = ["institutional author, not compared"]
    assert J(r"@article{k, author={Organization, World Health}, title={Global Status Report on Road Safety}, "
             r"year={2018}}", W("Global Status Report on Road Safety", ["Etienne Krug"], 2018)) == ("verified", [], note)
    assert J(r"@article{k, author={Prevention, Centers for Disease Control and}, title={Vital Signs: Overdose Deaths "
             r"Involving Opioids}, year={2017}}",
             W("Vital Signs: Overdose Deaths Involving Opioids", ["Puja Seth"], 2017)) == ("verified", [], note)


def test_probe_f_two_people_one_with_an_institution_word_for_a_surname():
    bib = r"@article{k, author={James Banks and Richard Blundell}, title={Retirement and Consumption in the United " \
          r"Kingdom}, year={1998}}"
    assert parse(bib)[0]["authors"] == ["James Banks", "Richard Blundell"]
    assert J(bib, W("Retirement and Consumption in the United Kingdom", ["Someone Else"], 1998))[0] == "mismatch"
    assert J(bib, W("Retirement and Consumption in the United Kingdom", ["James Banks", "Richard Blundell"], 1998)) == \
        ("verified", [], [])


@pytest.mark.parametrize("name,institution", [("Banks, James", False), ("Board, Anna", False), ("Office, Tom", False),
                                              ("Organization, World Health", True), ("Bank, World", True),
                                              ("James Banks", False), ("United Nations", True), ("World Bank", True),
                                              ("Pew Research Center", True)])
def test_which_names_are_institutions(name, institution):
    assert bib_lookup.institutional(name) is institution


# --- G: biblatex pubstate keys (N6) ------------------------------------------------------------------------------
@pytest.mark.parametrize("pubstate,reason", [("inpreparation", "pubstate says inpreparation"),
                                             ("submitted", "pubstate says submitted"), ("prepublished", None),
                                             ("underreview", "pubstate says underreview"),
                                             ("inprogress", "pubstate says inprogress")])
def test_probe_g_pubstate_keys(pubstate, reason):
    ref = parse("@article{k, author={Me, A.}, title={Secret}, journaltitle={Criminology}, date={2025}, "
                "pubstate={%s}}" % pubstate)[0]
    assert bib_lookup.private_reason(ref) == reason


def test_pubstate_keys_without_spaces_are_never_sent(tmp_path, capsys, online):
    net = online(Net())
    bib = "@article{a, author={Me, A.}, title={Secret One}, journaltitle={Criminology}, pubstate={inpreparation}}\n" \
          "@article{b, author={Me, A.}, title={Secret Two}, journaltitle={Criminology}, pubstate={underreview}}\n"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert net.calls == [] and "2 not looked up" in out


# --- H, I, J, K, L: forthcoming (N5) and the other probes -----------------------------------------------------------
@pytest.mark.parametrize("year", [2026, 2025])
def test_probe_h_an_invented_article_of_this_year_is_not_found(go, year):
    assert go(rf"@article{{k, author={{Smith, John}}, title={{An Invented Paper on Policing in {year}}}, "
              rf"journal={{Criminology}}, year={{{year}}}}}", make({}, lambda p: [])) == \
        ("not found", "not found: k (article, Criminology)", "EXIT1")


def test_next_years_article_is_forthcoming_and_a_report_keeps_its_type(go):
    assert go(r"@article{k, author={Smith, John}, title={An Invented Paper}, journal={Criminology}, year={2027}}",
              make({}, lambda p: [])) == ("not confirmed", "not confirmed: k (article): forthcoming; check its URL", "-")
    assert go(r"@techreport{k, author={Smith, John}, title={An Invented Report}, year={2027}}",
              make({}, lambda p: [])) == ("not confirmed", "not confirmed: k (techreport): a techreport; check its URL",
                                          "-")


@pytest.mark.parametrize("year", [2026, 2024])
def test_probe_i_a_doi_to_another_work_wins_over_forthcoming(go, year):
    oth = W("Completely Unrelated Paper", ["Jane Other"], 2019, "10.1/zzz", "X")
    assert go(rf"@article{{k, author={{Smith, John}}, title={{An Invented Paper}}, journal={{Criminology}}, "
              rf"year={{{year}}}, doi={{10.1/zzz}}}}", make({"10.1/zzz": oth}, lambda p: [])) == \
        ("not found", "not found: k (article, Criminology): its DOI leads to another work: “Completely Unrelated Paper”",
         "EXIT1")
    assert go(rf"@article{{k, author={{Smith, John}}, title={{An Invented Paper}}, journal={{Criminology}}, "
              rf"year={{2028}}, doi={{10.1/zzz}}}}", make({"10.1/zzz": oth}, lambda p: []))[0] == "not found"


def test_probe_j_an_accepted_manuscript_note_is_private(go):
    assert go(r"@article{k, author={Smith, John}, title={An Invented Paper}, journal={Criminology}, year={2019}, "
              r"note={Author accepted manuscript}}", make({}, lambda p: [])) == \
        ("not looked up", "not looked up: k (note says manuscript)", "-")


def test_probe_k_in_press_is_forthcoming(go):
    assert go(r"@article{k, author={Smith, John}, title={An Invented Paper}, journal={Criminology}, year={in press}}",
              make({}, lambda p: [])) == ("not confirmed", "not confirmed: k (article): forthcoming; check its URL", "-")


def test_probe_l_no_year_and_another_author_in_an_unknown_venue(go):
    assert go(r"@article{k, author={Smith, John}, title={Policing the Police}, journal={Some Law Forum}}",
              make({}, lambda p: [W("Policing the Police", ["A. Other"], 2005)])) == (
        "mismatch", "mismatch: k: first author “Smith, John” is not among the record's authors; the record: Policing "
        "the Police, A. Other, 2005, https://openalex.org/W1", "-")


# --- N7, N8: venues -------------------------------------------------------------------------------------------------
def test_works_count_is_not_asked_for():
    assert bib_lookup.SOURCE_FIELDS.split(",") == ["id", "display_name", "abbreviated_title", "alternate_titles", "type"]


@pytest.mark.parametrize("answer", [(200, "[1, 2]"), (200, "not json"), (400, "")])
def test_an_unreadable_venue_answer_is_not_an_outage(tmp_path, capsys, online, answer):
    def fetch(url, params, headers):
        return answer if urlparse(url).path == "/sources" else (200, json.dumps({"results": []}))
    online(fetch)
    bib = "@article{g, author = {Doe, Jane}, title = {A Ghost}, journal = {Criminology}, year = {2020}}\n"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and "not confirmed: g (article): venue not checked" in out.splitlines()
    assert "unchecked" not in out.replace("0 unchecked", "")


def test_an_unreadable_venue_answer_leaves_a_search_mismatch_out_of_exit_one(tmp_path, capsys, online):
    def fetch(url, params, headers):
        if urlparse(url).path == "/sources":
            return 200, "[1]"
        return 200, json.dumps({"results": [work("Policing the Police", ["Pat Other"], 2016)]})
    online(fetch)
    bib = "@article{lr, author = {Roe, Richard}, title = {Policing the Police}, journal = {Criminology}, year = {2016}}"
    code, out, _ = run(project(tmp_path, bib), capsys)
    assert code == 0 and out.startswith("mismatch: lr:")


def test_the_rules_version_was_raised_after_the_re_review():
    assert bib_lookup.RULES_VERSION >= 3
