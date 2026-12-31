"""The identity check (lit spec §6.2): scans, the DOI on page 1 (not page 2), each threshold, an unknown author,
`check`, short titles, and every version of a paper."""
import pytest

import lit_identity
import lit_pdf
from lit_fake import FILLER, paper_pdf, pdf_bytes
from lit_identity import Paper, Version

TITLE = "Widgets in Small Towns: A Field Study"          # five title words: widgets small towns field study
pytestmark = pytest.mark.needs_poppler


def text_of(tmp_path, data, name="x.pdf"):
    (tmp_path / name).write_bytes(data)
    return lit_identity.read(lit_pdf.text(tmp_path / name))


def paper(title=TITLE, author="Jane Doe", dois=()):
    return Paper("W0001", [Version(title, author)], list(dois))


def test_title_words_drop_short_words_stopwords_and_brackets():
    assert lit_identity.title_words("The Effects of Widgets [Review of Gizmos] on Town Life") == \
        {"widgets", "town", "life"}
    assert lit_identity.title_words("Widgets ﬁeld – Gárden") == {"widgets", "field", "garden"}


def test_a_doi_on_page_one_passes_but_not_on_page_two(tmp_path):
    other = "Gizmos of the Rural North"
    on1 = text_of(tmp_path, paper_pdf(other, "Rob Roe", doi="10.1234/w.1"))
    on2 = text_of(tmp_path, paper_pdf(other, "Rob Roe", page2=("doi:10.1234/w.1",)))
    longer = text_of(tmp_path, paper_pdf(other, "Rob Roe", doi="10.1234/w.12"))
    assert lit_identity.score(on1, paper(dois=["10.1234/w.1"])).identity == "doi"
    assert lit_identity.score(on2, paper(dois=["10.1234/w.1"])).identity == "fail"
    assert lit_identity.score(longer, paper(dois=["10.1234/w.1"])).identity == "fail"


def test_a_doi_with_a_double_hyphen_passes_on_the_doi():
    filler = " ".join(FILLER) * 3
    for printed in ("doi:10.1234/w--1.2", "doi:10.1234/w\u20131.2"):                 # as typed, or as a dash
        t = lit_identity.read(f"Gizmos of the Rural North\nRob Roe\n{printed}\n{filler}")
        assert lit_identity.score(t, paper(dois=["10.1234/w--1.2"])).identity == "doi", printed


@pytest.mark.parametrize("title_on_pdf,author_on_pdf,identity", [
    (TITLE, "Jane Doe", "pass"),                                   # tm 1.0 with the author
    ("Widgets in Small Towns", "Jane Doe", "pass"),               # tm 0.6 with the author
    ("Widgets in Small Towns", "Rob Roe", "check"),               # tm 0.6 without: kept for a person
    ("Widgets in Small Towns: A Field", "Rob Roe", "check"),       # tm 0.8 without
    (TITLE, "Rob Roe", "check"),                                   # tm 1.0 without: title words alone never pass
    ("Widgets in Towns", "Jane Doe", "fail"),                      # tm 0.4
])
def test_each_threshold(tmp_path, title_on_pdf, author_on_pdf, identity):
    s = lit_identity.score(text_of(tmp_path, paper_pdf(title_on_pdf, author_on_pdf)), paper())
    assert s.identity == identity, s.line()


def test_a_generic_title_s_words_without_its_author_are_a_check(tmp_path):
    # Another paper on the topic holds every word of a short, generic title (a book's, here) but not its author.
    t = text_of(tmp_path, paper_pdf("Gizmo Price Index Analysis in Rural Towns", "Rob Roe"))
    s = lit_identity.score(t, paper(title="Gizmo Price Index Analysis", author="Ann Poe"))
    assert (s.matched, s.words, s.am, s.identity, s.kept) == (4, 4, False, "check", True)


def test_an_unknown_author_counts_as_found(tmp_path):
    """A first author whose surname has under 3 letters stays unknown, counted as found, as before (lit 0.7.4)."""
    t = text_of(tmp_path, paper_pdf("Widgets in Small Towns", "Rob Roe"))
    for author in ("Li", "Wu"):
        s = lit_identity.score(t, paper(author=author))
        assert (s.am, s.identity) == (None, "pass"), author


@pytest.mark.parametrize("author", ["", "World Widget Organization"], ids=["no author", "an institution"])
def test_no_first_author_or_an_institution_passes_only_with_every_title_word(tmp_path, author):
    """lit 0.7.4 (lit spec §6.2): a version with no first author, or an institution as its first author, passes only
    with every title word; with 60% or more but not all of them it is a `check`. Case names of court opinions share a
    party with many other cases."""
    three = paper(title="Widget Board v. Town of Hillcrest", author=author)       # 4 title words
    every = text_of(tmp_path, paper_pdf("Widget Board v. Town of Hillcrest", "Rob Roe"))
    some = text_of(tmp_path, paper_pdf("Widget Board v. Town of Valleyford", "Rob Roe"), "y.pdf")
    s = lit_identity.score(every, three)
    assert (s.matched, s.words, s.am, s.identity) == (4, 4, None, "pass")
    s = lit_identity.score(some, three)
    assert (s.matched, s.words, s.am, s.identity, s.kept) == (3, 4, None, "check", True)
    two_of_three = paper(title="Widget Board v. Hillcrest", author=author)       # 3 title words
    s = lit_identity.score(some, two_of_three)
    assert (s.matched, s.words, s.identity) == (2, 3, "check")


def test_a_short_surname_keeps_the_old_rule_with_two_of_three(tmp_path):
    some = text_of(tmp_path, paper_pdf("Widget Board v. Town of Valleyford", "Rob Roe"))
    for author in ("Li", "Mei Wu"):
        s = lit_identity.score(some, paper(title="Widget Board v. Hillcrest", author=author))
        assert (s.matched, s.words, s.am, s.identity) == (2, 3, None, "pass"), author


@pytest.mark.parametrize("author", ["United States", "United States of America", "U.S.", "Supreme Court",
                                    "Supreme Court of the United States", "Court of Appeals for the Ninth Circuit",
                                    "Ohio", "State of Ohio", "Commonwealth of Pennsylvania",
                                    "People of the State of New York"])
def test_a_court_the_united_states_or_a_state_as_first_author_counts_as_an_institution(tmp_path, author):
    """lit 0.7.4 (lit spec §6.2, a project's report): a case's record names a court, the United States or a state as
    its author, and its name is on many cases' first pages: such a first author is an institution for the stricter
    rule, so 2 title words of 3 are a `check` even when the name is printed on the page."""
    some = text_of(tmp_path, paper_pdf("Widget Board v. Town of Valleyford", author))
    s = lit_identity.score(some, paper(title="Widget Board v. Hillcrest", author=author))
    assert (s.matched, s.words, s.am, s.identity) == (2, 3, None, "check"), author


def test_a_person_keeps_the_old_rule(tmp_path):
    """A person as first author, found on the page, passes with 3 title words of 4, and with 2 of 3; a surname that is
    also a state's name is a person's when the name has a given name."""
    some = text_of(tmp_path, paper_pdf("Widget Board v. Town of Valleyford", "Rob Roe and Ann Washington"))
    s = lit_identity.score(some, paper(title="Widget Board v. Town of Hillcrest", author="Rob Roe"))
    assert (s.matched, s.words, s.am, s.identity) == (3, 4, True, "pass")
    s = lit_identity.score(some, paper(title="Widget Board v. Hillcrest", author="Ann Washington"))
    assert (s.matched, s.words, s.am, s.identity) == (2, 3, True, "pass")


def test_a_hyphen_at_a_line_end_still_matches(tmp_path):
    t = text_of(tmp_path, pdf_bytes(["Wid-", "gets in Small Towns: A Field Study", "Jane Doe", *FILLER]))
    assert lit_identity.score(t, paper()).matched == 5


def test_a_scan_and_a_short_title(tmp_path):
    assert lit_identity.score(text_of(tmp_path, pdf_bytes([])), paper()).identity == "scan"
    t = text_of(tmp_path, paper_pdf("Town Widgets", "Jane Doe"))
    s = lit_identity.score(t, paper(title="Town Widgets"))
    assert s.identity == "short" and not s.kept and paper(title="Town Widgets").short


def test_every_version_is_tried(tmp_path):
    t = text_of(tmp_path, paper_pdf("Gizmos and Widgets in Rural Places", "Rob Roe"))
    both = Paper("W0001", [Version(TITLE, "Jane Doe"), Version("Gizmos and Widgets in Rural Places", "Rob Roe")])
    assert lit_identity.score(t, both).identity == "pass"


def test_a_citation_standing_in_for_a_title_reaches_check_at_most(tmp_path):
    cite = "Roe, R. (2020). Gizmos of the rural north. Rural Review, 3, 1-9."
    t = text_of(tmp_path, paper_pdf("Rural Review: Gizmos of the North", "Rob Roe"))     # another article there
    works = {"W0002": {"title": cite, "title_source": "web citation", "authors": "", "records": ""}}
    p = lit_identity.paper_of("W0002", works, {})
    assert p.versions == [Version(cite, "", citation=True)]
    s = lit_identity.score(t, p)
    assert (s.tm, s.am, s.identity) == (1.0, None, "check")


def test_paper_of_takes_versions_and_dois_from_index_records_only():
    works = {"W0001": {"title": TITLE, "title_source": "openalex", "authors": "Jane Doe; Rob Roe",
                       "records": "R00001 R00002 R00003"}}
    records = {"R00001": {"source": "openalex", "fields": {"title": TITLE, "authors": ["Jane Doe"],
                                                           "doi": "10.1234/W.1", "version_dois": ["10.5555/p.1"]}},
               "R00002": {"source": "arxiv", "fields": {"title": "Widgets in Small Towns", "authors": ["J. Doe"]}},
               "R00003": {"source": "known", "fields": {"citation": "Doe 2019", "doi": "10.9999/wrong"}}}
    p = lit_identity.paper_of("W0001", works, records)
    assert p.dois == ["10.1234/w.1", "10.5555/p.1"]
    assert p.versions == [Version(TITLE, "Jane Doe"), Version("Widgets in Small Towns", "J. Doe")]
