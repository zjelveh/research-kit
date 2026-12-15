"""The matching rules lit adds to the lookup's (lit spec §5.2-§5.4): the citation rule, names, titles, abstracts."""
import ast
from pathlib import Path

import pytest

import lit_fetch
import lit_match
import lit_merge
import lit_verify
from lit_match import citation_verdict

FIELDS = {"title": "Widgets in Small Towns: A Field Study", "authors": ["Jane Doe", "Rob Roe"], "year": 2019}


@pytest.mark.parametrize("citation,expected", [
    ("Doe, J., & Roe, R. (2019). Widgets in small towns: A field study. Town Studies, 4, 1-20.", ("verified", [])),
    ("Doe, J. Widgets in small towns: a field study. Town Studies.", ("partial", ["year 2019"])),
    ("Smith, A. (2020). Widgets in small towns: a field study.", ("partial", ["first author Jane Doe"])),
    ("Smith, A. (2005). Widgets in small towns: a field study.", ("mismatch", ["first author Jane Doe", "year 2019"])),
    ("Doe, J. (2019). Widgets in cities.", None),
])
def test_the_citation_rule(citation, expected):
    assert citation_verdict(citation, FIELDS) == expected


def test_a_short_title_is_partial_at_most():
    short = {"title": "Policing", "authors": ["Jane Doe"], "year": 2019}
    assert citation_verdict("Doe, J. (2019). Policing.", short) == ("partial", ["a title of fewer than 3 words"])


@pytest.mark.parametrize("name,surname", [("Jane Doe", "doe"), ("Doe, Jane", "doe"),
                                          ("de Chaisemartin, Clément", "de chaisemartin"),
                                          ("Martin Luther King Jr.", "king"), ("", "")])
def test_surname(name, surname):
    assert lit_match.surname(name) == surname


def test_norm_title_and_words():
    assert lit_match.norm_title("Widgets & Towns: The “Field” Study!") == "widgets and towns the field study"
    assert lit_match.words("A study of 3D widgets in the towns") == ["study", "widgets", "the", "towns"]
    assert lit_match.title_words("A study of widgets in the towns") == {"study", "widgets", "towns"}


@pytest.mark.parametrize("text,out", [
    ("<jats:p>Abstract: " + "w" * 80 + "</jats:p>", "w" * 80),
    ("ABSTRACT " + "x" * 79, None),
    ("Background &amp; aims " + "y" * 70, "Background & aims " + "y" * 70),
    (None, None)])
def test_clean_abstract(text, out):
    assert lit_match.clean_abstract(text) == out


def test_inverted_index_to_text():
    assert lit_match.inverted_to_text({"widgets": [0, 3], "grow": [1], "in": [2]}) == "widgets grow in widgets"
    assert lit_match.inverted_to_text(None) == ""


def test_as_work_feeds_judge():
    ref = {"title": "Widgets in Small Towns", "authors": ["Doe, Jane"], "first_author": "Doe, Jane", "year": 2019}
    j = lit_match.judge(ref, lit_match.as_work({**FIELDS, "doi": "10.1/x", "venue": "Town Studies"}), "title")
    assert j["verdict"] == "verified" and j["notes"] == ["subtitle differs"] and j["record"]["doi"] == "10.1/x"


@pytest.mark.parametrize("citation,passes", [
    ("Doe, J. (2019). Widgets in small towns: a field.", True),          # 4 of the 5 title words: 80%
    ("Doe, J. (2019). Widgets in small towns.", False),                  # 3 of 5: 60%
])
def test_the_citation_rule_needs_80_percent_of_the_title_words(citation, passes):
    assert (citation_verdict(citation, FIELDS) is not None) == passes


@pytest.mark.parametrize("title,citation,expected", [
    # 4 of 5 words with "the" and "and", 2 of 3 without: a citation about the town hall
    ("The Rise and Fall of the Town", "Doe, J. (2019). The rise of the town hall and its budget.", None),
    # 6 of 7 words with the stopwords, 1 of 2 without: a citation about something else
    ("What the Town Did with Its Widgets", "Doe, J. (2019). On what the town did with its budget.", None),
    # 2 words once the stopwords are dropped: partial at most
    ("The Town and the Widget", "Doe, J. (2019). The town and the widget.",
     ("partial", ["a title of fewer than 3 words"])),
])
def test_stopwords_are_not_title_words_in_the_citation_rule(title, citation, expected):
    assert citation_verdict(citation, {"title": title, "authors": ["Jane Doe"], "year": 2019}) == expected


# -- a DOI answered with another DOI: one rule for verify and the lookup (lit spec §5.3, §7.1) -------------------------
@pytest.mark.parametrize("raw", ["10.1234/AB.1", "https://doi.org/10.1234/ab.1", "https://www.doi.org/10.1234/ab.1",
                                 "https://dx.doi.org/10.1234/AB.1", "doi.org/10.1234/ab.1", "doi:10.1234/ab.1",
                                 "DOI: 10.1234/ab.1", "10.1234%2Fab.1", " 10.1234/ab.1 "])
def test_a_doi_is_normalised_the_same_way_on_both_sides(raw):
    assert lit_match.norm_doi(raw) == "10.1234/ab.1"
    assert lit_match.answers({"doi": raw}, "https://doi.org/10.1234/AB.1")
    assert lit_match.answers({"doi": "10.1234/ab.1"}, raw)


def test_a_record_answers_by_its_doi_a_version_doi_or_an_arxiv_dois_id():
    answers = lit_match.answers
    assert answers({"doi": "10.1/p", "version_dois": ["10.1/x"]}, "10.1/X")
    assert answers({"doi": "10.1/p", "version_dois": ["https://doi.org/10.1/X"]}, "doi:10.1/x")
    assert not answers({"doi": "10.1/p", "version_dois": ["10.1/y"]}, "10.1/x")
    arxiv = "https://doi.org/10.48550/arXiv.2210.12345"
    assert answers({"doi": "10.1/pub", "arxiv": "2210.12345v2"}, arxiv)
    assert answers({"doi": "10.1/pub", "arxiv": "arXiv:2210.12345"}, "10.48550/ARXIV.2210.12345")
    assert not answers({"doi": "10.1/pub", "arxiv": "2210.99999"}, arxiv)
    assert not answers({"doi": "10.1/pub"}, arxiv)
    assert not answers({"doi": "10.1/pub", "arxiv": "2210.12345"}, "10.1/x")     # an arXiv id answers an arXiv DOI only
    assert not answers({}, "10.1/x") and not answers({"doi": "10.1/x"}, "")


def test_one_rule_shared_by_verify_merge_and_fetch():
    assert lit_verify.answers is lit_match.answers
    assert lit_merge.arxiv_key is lit_match.arxiv_key and lit_fetch.arxiv_key is lit_match.arxiv_key
    assert lit_match.ARXIV_DOI == "10.48550/arxiv."
    tree = ast.parse(Path(lit_match.__file__).read_text(encoding="utf-8"))
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
        {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not [m for m in imported if m.startswith("lit")], imported             # lit_match imports no lit module
