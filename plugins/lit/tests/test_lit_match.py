"""The matching rules lit adds to the lookup's (lit spec §5.2-§5.4): the citation rule, names, titles, abstracts."""
import pytest

import lit_match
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
