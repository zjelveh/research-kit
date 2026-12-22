"""The page tests and the automatic test (collection spec §3.3): a title as a quote (5 words or more) or a phrase, the
first author's surname as a whole word, the year within one; the automatic test passes a paper's own page and refuses
a page that only cites the candidate, a 2-word title, a notice, a page that is a notice (plan settled point 9), and
counts joined candidates as one; review fixes: more notice headings, a title standing on its own lines for the
automatic test, the reference list left out of a phrase, and agents' title and year quotes. Pages are text, as
lit_quotes.pages gives them: no poppler."""
import pytest

import lit_identify
from lit_fake import FILLER

TITLE = "Widgets in Small Towns: A Field Study"


def page(*lines) -> str:
    return "\n".join([*lines, *FILLER]) + "\n"


def rec(source="openalex", sid="W9001", **fields) -> dict:
    base = {"title": TITLE, "authors": ["Jane Doe"], "year": 2019}
    if source == "openalex":
        base["openalex"] = sid
    return {"source": source, "source_id": sid, "fields": {**base, **fields}}


OWN = page(TITLE, "Jane Doe", "Town Studies 2019")


def test_a_title_of_five_words_or_more_is_checked_as_a_quote():
    assert lit_identify.title_found(TITLE, OWN)
    assert lit_identify.title_found(TITLE, page("Widgets in Small", "Towns: A Field Study", "Jane Doe"))
    assert lit_identify.title_found(TITLE, page("Widgets in Small Towns: A ﬁeld Study", "Jane Doe"))
    assert lit_identify.title_found(TITLE, page("Wídgets in Smáll Towns: A Field Study"))
    assert lit_identify.title_found("Wídgets in Smáll Tówns: A Field Study", OWN)
    assert not lit_identify.title_found(TITLE, page("Widgets in Small Towns", "Jane Doe", "2019"))
    assert not lit_identify.title_found("", OWN)


def test_a_shorter_title_is_found_as_a_phrase():
    assert lit_identify.title_found("Town Widget Rules", page("This is where the town widget rules apply."))
    assert not lit_identify.title_found("Town Widget Rules", page("This is where the downtown widget rules apply."))


def test_the_author_is_a_whole_word():
    assert lit_identify.author_found(["Jane Doe"], page("Jane Doe and Rob Roe"))
    assert not lit_identify.author_found(["Jane Doe"], page("Jane Doering"))
    assert lit_identify.author_found(["Anna Müller"], page("ANNA MULLER"))
    assert lit_identify.author_found(["Anna Müller"], page("Anna Mueller"))
    assert not lit_identify.author_found(["Bureau of Town Statistics"], page("Bureau of Town Statistics"))
    assert not lit_identify.author_found([], OWN)
    assert not lit_identify.author_found([""], OWN)


def test_the_year_is_a_whole_number_within_one():
    assert lit_identify.year_found(2019, page("Town Studies 2020"))
    assert lit_identify.year_found(2019, page("Town Studies 2019"))
    assert not lit_identify.year_found(2019, page("Town Studies 2017"))
    assert not lit_identify.year_found(2019, page("Town Studies 12019"))
    assert not lit_identify.year_found(None, OWN)
    assert not lit_identify.year_found(True, page("Town Studies 1"))


def test_the_automatic_test_passes_a_paper_s_own_page():
    mine = rec(doi="10.5555/w.1")
    related = rec(sid="W9002", title="Gizmo Pricing and Widgets in Rural Counties", authors=["Rob Roe"], year=2018)
    groups = lit_identify.joined([related, mine])
    assert lit_identify.automatic(groups, OWN) == mine


def test_it_refuses_a_page_that_only_cites_the_candidate():
    citing = page("Gizmo Effects in Rural Counties", "Ann Poe", "2021",
                  "As Doe (2019) found for widgets in small towns, gizmos follow the same rules.")
    assert lit_identify.automatic(lit_identify.joined([rec(doi="10.5555/w.1")]), citing) is None


def test_a_two_word_title_and_a_notice_can_t_decide():
    short = rec(title="Town Widgets")
    assert lit_identify.found_all(short["fields"], page("Town Widgets", "Jane Doe", "2019"))
    assert lit_identify.automatic(lit_identify.joined([short]), page("Town Widgets", "Jane Doe", "2019")) is None

    notice = rec("crossref", "10.5555/w.1.err", doi="10.5555/w.1.err", update_to=["10.5555/w.1"])
    assert lit_identify.found_all(notice["fields"], OWN)
    assert lit_identify.automatic(lit_identify.joined([notice]), OWN) is None

    erratum = rec("crossref", "10.5555/w.1.c", doi="10.5555/w.1.c", update_to=["10.5555/w.1"],
                  title=f"Correction: {TITLE}")
    original = rec(doi="10.5555/w.1")
    both = page(TITLE, "Jane Doe", "Town Studies 2019", *FILLER, f"Correction: {TITLE}")
    assert not lit_identify.notice_page(both)               # the candidates decide here, not the page's heading
    groups = lit_identify.joined([original, erratum])
    assert len(groups) == 2
    assert all(lit_identify.found_all(g[0]["fields"], both) for g in groups)
    assert lit_identify.automatic(groups, both) is None


def test_a_page_that_is_a_notice_can_t_pass():
    groups = lit_identify.joined([rec(doi="10.5555/w.1")])
    assert lit_identify.automatic(groups, OWN) == groups[0][0]
    for heading in (f"Correction to: {TITLE}", "ERRATUM", "Corrigendum", "Retraction Note", "Retracted article",
                    "Expression of Concern"):
        assert lit_identify.automatic(groups, page(heading, TITLE, "Jane Doe", "Town Studies 2019")) is None, heading
    sixth = page(TITLE, "Jane Doe", "Town Studies 2019", "", FILLER[0], FILLER[1], "Erratum")
    assert lit_identify.automatic(groups, sixth) is None
    seventh = page(TITLE, "Jane Doe", "Town Studies 2019", FILLER[0], FILLER[1], FILLER[2], "Erratum")
    assert lit_identify.automatic(groups, seventh) == groups[0][0]

    officers = rec(title="Corrections Officers in Small Towns and Their Widgets")
    own = page("Corrections Officers in Small Towns and Their Widgets", "Jane Doe", "Town Studies 2019")
    assert lit_identify.automatic(lit_identify.joined([officers]), own) == officers


def test_joined_candidates_count_as_one():
    oa = rec(doi="10.5555/w.1")
    cr = rec("crossref", "10.5555/w.1", doi="10.5555/w.1")
    groups = lit_identify.joined([cr, oa])
    assert len(groups) == 1 and [r["source"] for r in groups[0]] == ["openalex", "crossref"]
    assert lit_identify.automatic(groups, OWN) == oa

    preprint = {"source": "arxiv", "source_id": "2001.00001",
                "fields": {"title": TITLE, "authors": ["Jane Doe"], "year": 2018, "arxiv": "2001.00001"}}
    article = rec(sid="W9002", doi="10.5555/w.2")
    groups = lit_identify.joined([preprint, article])
    assert len(groups) == 1 and [r["source"] for r in groups[0]] == ["openalex", "arxiv"]


# -- review fixes I-B2, I-I4, I-M1, I-M2 (2026-12-21) ------------------------------------------------------------------


def auto(text: str, *recs) -> dict | None:
    return lit_identify.automatic(lit_identify.joined(list(recs) or [rec(doi="10.5555/w.1")]), text)


@pytest.mark.parametrize("heading", [
    f"Author Correction: {TITLE}", f"Publisher Correction: {TITLE}", f"Editorial correction: {TITLE}",
    f"Editor's correction to {TITLE}", f"Editor’s Correction: {TITLE}", "CORRECTION", "Corrections",
    "Notice of Retraction", "Notice of Concern", "Editorial Expression of Concern", "Retraction Notice",
    "Correction notice"])
def test_more_notice_headings(heading):
    """I-B2: each heading makes page 1 a notice, so the automatic test can't pass even when the original's title,
    first author and year stand on it."""
    p = page(heading, TITLE, "Jane Doe", "Town Studies 2019")
    assert lit_identify.notice_page(p)
    assert auto(p) is None
    assert auto(page(TITLE, "Jane Doe", "Town Studies 2019")) is not None


@pytest.mark.parametrize("lines", [
    ("Comment on", f"“{TITLE}”"), ("Comments on", TITLE), ("A Reply to", TITLE), ("Reply to Doe", TITLE),
    ("Response to", f"“{TITLE}”"), ("A response to Doe (2019)", TITLE), ("Rejoinder", TITLE),
    ("Reviewed Work(s):", TITLE, "by Jane Doe"), ("Book Review", TITLE), ("BOOK REVIEWS", TITLE)])
def test_a_heading_above_the_title_that_answers_another_work(lines):
    """A comment, reply, rejoinder or book review can print the original's title on a line of its own under its
    heading: page 1 then answers another work, and the automatic test can't pass (main session, after fixer 2)."""
    p = page(*lines, "Jane Doe", "Town Studies 2019")
    assert lit_identify.notice_page(p)
    assert auto(p) is None


def test_titles_that_start_like_an_answer_aren_t_one():
    for title in ("Commentaries Widgets in Small Towns and Their Taxes", "Responses to Widget Taxes in Small Towns",
                  "Replying Widgets in Small Towns: A Field Study", "Reviewing Widget Studies in Small Towns"):
        assert not lit_identify.notice_page(page(title, "Jane Doe", "Town Studies 2019")), title


def test_titles_that_start_like_a_notice_aren_t_one():
    for title in ("Corrections Officers in Small Towns and Their Widgets", "Correctional Widgets in Small Towns",
                  "Publisher Correction Policies for Widget Journals", "Notices of Widget Sales in Small Towns"):
        assert not lit_identify.notice_page(page(title, "Jane Doe", "Town Studies 2019")), title


THE_FIVE = {
    "a comment": page(f"Comment on “{TITLE}”", "Rob Roe", "Town Studies 2020",
                      "Doe (2019) argues that widgets follow towns."),
    "a reply": page(f"A reply to Doe: {TITLE}", "Rob Roe", "Town Studies 2020", "Doe (2019) is answered here."),
    "a book review": page(f"Reviewed Work(s): {TITLE} by Jane Doe", "Review by: Rob Roe",
                          "Source: Town Studies, Vol. 3 (2020), pp. 1-2"),
    "a sequel": page(f"{TITLE}. Part II: Gizmos", "Jane Doe", "Town Studies 2020"),
    "a sentence": page("Gizmo Effects in Rural Counties", "Ann Poe", "2021",
                       f"In {TITLE}, Doe (2019) found for widgets in small towns that gizmos follow the same rules."),
}


@pytest.mark.parametrize("case", list(THE_FIVE))
def test_the_automatic_test_needs_the_title_on_its_own_lines(case):
    """I-I4: a title found only inside a longer line is not found for the automatic test; the agent path (quotes on
    page 1, title_found) still finds it, and the agent sees the page."""
    p = THE_FIVE[case]
    assert lit_identify.title_found(TITLE, p)
    assert not lit_identify.standing(TITLE, p)
    assert auto(p) is None


def test_a_title_standing_on_its_own_lines_still_passes():
    mine = rec(doi="10.5555/w.1")
    for p in (page(TITLE, "Jane Doe", "Town Studies 2019"),
              page("Widgets in Small", "Towns: A Field Study", "Jane Doe", "Town Studies 2019"),     # over two lines
              page("Widgets in Small Towns:", "A Field Study", "Jane Doe", "Town Studies 2019"),     # with a subtitle
              page(f"{TITLE}*", "Jane Doe", "Town Studies 2019"),                                   # footnote marks
              page(f"{TITLE} †", "Jane Doe", "Town Studies 2019"),
              page(f"{TITLE}1", "Jane Doe", "Town Studies 2019"),
              page(f"{TITLE}.1,2", "Jane Doe", "Town Studies 2019"),
              page(f"“{TITLE}”", "Jane Doe", "Town Studies 2019"),
              page("Town Studies", "", f"  {TITLE}  ", "", "Jane Doe", "Town Studies 2019")):
        assert lit_identify.standing(TITLE, p), p[:80]
        assert auto(p, mine) == mine, p[:80]


def test_a_title_without_its_subtitle_stands_only_when_the_subtitle_is_on_another_line():
    short = rec(title="Widgets in Small Towns", doi="10.5555/w.1")
    assert auto(page("Widgets in Small Towns:", "A Field Study", "Jane Doe", "Town Studies 2019"), short) == short
    assert auto(page(TITLE, "Jane Doe", "Town Studies 2019"), short) is None          # inside a longer line: an agent


def test_what_stands_beside_a_title_on_its_line_is_only_marks():
    for p in (page(f"{TITLE} 1", "Jane Doe", "Town Studies 2019"),                      # a number with a space: a part?
              page(f"{TITLE} ........ 1", "Jane Doe", "Town Studies 2019"),             # a table of contents
              page(f"{TITLE}2019", "Jane Doe", "Town Studies 2019"),
              page(f"1. {TITLE}", "Jane Doe", "Town Studies 2019"),
              page(f"{TITLE} (Jane Doe)", "Town Studies 2019")):
        assert not lit_identify.standing(TITLE, p), p[:80]
        assert auto(p) is None, p[:80]


def test_a_title_in_the_reference_list_is_not_found():
    """I-M2: lit_quotes' reference-list exclusion applies to a shorter title found as a phrase too, also when the
    list sets the title on its own line."""
    short = rec(title="Town Widget Rules", doi="10.5555/w.11")
    listed = page("Gizmo Effects in Rural Counties: A Letter", "Ann Poe", "Letters 2021", "", "References", "",
                  "Doe, J. (2019).", "Town Widget Rules", "Town Studies 3: 1-2.")
    assert not lit_identify.title_found("Town Widget Rules", listed)
    assert not lit_identify.standing("Town Widget Rules", listed)
    assert auto(listed, short) is None
    assert lit_identify.title_found("Town Widget Rules", page("This is where the town widget rules apply."))
    long_listed = page("Gizmo Effects in Rural Counties: A Letter", "Ann Poe", "Letters 2021", "", "References", "",
                       "Doe, J. (2019).", TITLE, "Town Studies 3: 1-2.")
    assert not lit_identify.title_found(TITLE, long_listed) and auto(long_listed) is None


def test_an_agent_s_title_quote_needs_three_title_words():
    """I-M2: a title quote of fewer than 3 title words can't settle a file (as in the automatic test): it goes to
    the user."""
    crime = rec(title="Crime", authors=["Jane Doe"], year=2019)
    citing = page("Gizmo Effects in Rural Counties", "Ann Poe", "2021",
                  "Crime in small towns, as Doe (2019) shows, follows widgets.")
    q = {"title": "Crime", "author": "Doe", "year": "2019"}
    assert lit_identify.quote_fault(q, crime["fields"], citing) == "the title quote has fewer than 3 title words"
    own = page("Town Widget Rules", "Jane Doe", "Town Studies 2018")
    three = rec(title="Town Widget Rules", year=2018)
    assert lit_identify.quote_fault({"title": "Town Widget Rules", "author": "Jane Doe", "year": "2018"},
                                    three["fields"], own) == ""


def test_an_agent_s_year_quote_as_a_number_or_as_printed():
    """I-M1: the year quote may be a number or a string; its four-digit year is checked on page 1 and against the
    candidate."""
    fields = rec()["fields"]
    own = page(TITLE, "Jane Doe", "Town Studies, May 2019 (© Town Press)")
    for year in (2019, "2019", "(2019)", "May 2019", "© 2019", " 2019. "):
        assert lit_identify.quote_fault({"title": TITLE, "author": "Jane Doe", "year": year}, fields, own) == "", year
    for year, fault in ((True, "a quoted title, author and year are needed"),
                        (None, "a quoted title, author and year are needed"),
                        ("", "a quoted title, author and year are needed"),
                        ("19", "the year quote has no four-digit year"),
                        (19.5, "a quoted title, author and year are needed"),
                        ("2018-2019", "the year quote has two years"),
                        ("May 2017", "the year quote isn't on page 1"),
                        (2021, "the year quote isn't on page 1")):
        assert lit_identify.quote_fault({"title": TITLE, "author": "Jane Doe", "year": year}, fields, own) == fault, \
            year
    later = page(TITLE, "Jane Doe", "Town Studies 2021")
    assert lit_identify.quote_fault({"title": TITLE, "author": "Jane Doe", "year": 2021}, fields, later) == \
        "the quoted year isn't the candidate's"


# -- after the re-check of the review fixes (main session, 2026-12-21) ----------------------------------------------


@pytest.mark.parametrize("lines", [
    ("Discussion of", TITLE), ("Commentary on", TITLE), ("REVIEW ESSAY", TITLE), ("Author Correction", TITLE),
    ("Publisher correction:", TITLE)])
def test_more_headings_above_the_title(lines):
    assert lit_identify.notice_page(page(*lines, "Jane Doe", "Town Studies 2019"))
    assert auto(page(*lines, "Jane Doe", "Town Studies 2019")) is None


def test_a_line_next_to_the_title_that_answers_or_continues_it():
    """Beyond the first 6 lines, or with the answer's word wrapped onto its own line: the line just above or below a
    standing title that is a heading, a reply or a part keeps it from standing."""
    late = ["Town Studies Vol. 3", "Pages 1-20", "Received 2019", "Accepted 2019", "Published online", "Open access",
            "Discussion of"]
    for p in (page(*late, TITLE, "Jane Doe", "Town Studies 2019"),
              page(f"{TITLE}:", "Reply", "Rob Roe", "Town Studies 2020"),
              page(f"{TITLE}:", "Part II", "Jane Doe", "Town Studies 2020")):
        assert not lit_identify.standing(TITLE, p), p[:90]
        assert auto(p) is None
    assert lit_identify.standing(TITLE, page(*late[:6], TITLE, "Jane Doe", "Town Studies 2019"))


def test_an_agent_can_t_name_the_original_on_a_notice_or_answer_page():
    """A correction or a comment prints the original's title, author and year, so the quotes stand for the original:
    on such a page only a candidate that is itself a notice or an answer can be the file."""
    q = {"title": TITLE, "author": "Doe", "year": "2019"}
    original = {"records": [rec()]}
    for p in (page("Comment on", f"“{TITLE}”", "Jane Doe", "Town Studies 2019"),
              page("CORRECTION", TITLE, "Jane Doe", "Town Studies 2019")):
        assert "isn't one" in lit_identify.group_fault(q, original, p)[0]
    comment = {"records": [rec(sid="W9002", title=f"Comment on “{TITLE}”", authors=["Jane Doe"], year=2019)]}
    p = page(f"Comment on “{TITLE}”", "Jane Doe", "Town Studies 2019")
    assert lit_identify.group_fault({"title": f"Comment on “{TITLE}”", "author": "Doe", "year": "2019"}, comment,
                                    p) == ("", comment["records"][0])
    assert lit_identify.group_fault(q, original, OWN) == ("", original["records"][0])


def test_an_agent_s_title_with_a_subtitle_the_record_lacks():
    """A record without its subtitle: the agent copies the printed title, and it still agrees with the candidate's."""
    short = {"records": [rec(title="Is Widget Misconduct Contagious?")]}
    printed = "Is Widget Misconduct Contagious? Peer Influence on Council Behavior in Small Towns"
    p = page(printed, "Jane Doe", "Town Studies 2019")
    assert lit_identify.group_fault({"title": printed, "author": "Doe", "year": "2019"}, short, p)[0] == ""
    assert lit_identify.group_fault({"title": "Gizmo Pricing in Rural Counties Today", "author": "Doe",
                                     "year": "2019"}, short, page("Gizmo Pricing in Rural Counties Today",
                                                                  "Jane Doe", "2019"))[0] != ""


# -- lit 0.7.3: a mark glued to a surname (collection spec §3.5 point 1) ------------------------------------------


def quoted(name: str, p: str) -> str:
    """Why an agent's quotes of TITLE, this author and 2019 fail the page tests on p ("" when they pass)."""
    return lit_identify.quotes_fault({"title": TITLE, "author": name, "year": "2019"}, p)


@pytest.mark.parametrize("name, line", [
    ("Ana Marbeck", "Ana Marbeck1, Rob Roe2"),                       # digits
    ("Li Tavo", "Li Tavo1,2 and Rob Roe3"),
    ("Wei Zhong", "Wei Zhong1∗ and Rob Roe"),
])
def test_digits_glued_to_a_surname_are_a_mark_everywhere(name, line):
    """The automatic test and apply (author_found) and an agent's quote all find a surname with digits glued on."""
    p = page(TITLE, line, "Town Studies 2019")
    assert lit_identify.author_found([name], p)
    assert quoted(name, p) == ""


@pytest.mark.parametrize("name, line", [
    ("Kim Quiller", "Kim Quillera, Rob Roeb and Ann Poec"),          # a letter mark, then a comma
    ("Eva Ostrander", "Eva Ostrandera , Rob Roeb"),                  # spaces before the comma
    ("Dan Hollis", "Dan Hollisc,f and Rob Roe"),
    ("Mei Chen", "Mei Chena, Rob Roeb"),                             # a real mark on a 4-letter surname
    ("Kim Quiller", "Rob Roe and Kim Quillerb"),                     # a letter mark at the end of the line
    ("Kim Quiller", "Kim Quillerd2 and Rob Roe"),                    # a letter mark, then a digit
])
def test_a_letter_glued_to_a_surname_is_a_mark_only_in_an_agent_s_quote(name, line):
    """The letter part (a to f) is found in an agent's quote, whose surname must also be the candidate's first author;
    the automatic test and apply, with no such check, take glued digits only (lit 0.7.3 review, S4)."""
    p = page(TITLE, line, "Town Studies 2019")
    assert quoted(name, p) == ""
    assert not lit_identify.author_found([name], p)


@pytest.mark.parametrize("name, line", [
    ("Al Kraus", "Ann Smith1, Tom Krause2"),
    ("Bo Green", "Ann Smith, Paul Greene,"),
    ("Al Martin", "Ann Smitha, Martina"),
    ("Jo Albert", "Ann Smith, Lucy Alberta,"),
])
def test_the_automatic_test_refuses_a_longer_name_that_ends_in_a_to_f(name, line):
    """S4: a surname that is another name's start, followed by a letter a to f and a comma, a digit or a line end:
    the automatic test doesn't find the record's first author there."""
    r = rec(authors=[name], doi="10.5555/w.1")
    p = page(TITLE, line, "Town Studies 2019")
    assert not lit_identify.author_found([name], p)
    assert lit_identify.automatic(lit_identify.joined([r]), p) is None


@pytest.mark.parametrize("name, line", [
    ("Ann Lee", "A study for Leeds Town Council"),
    ("Bo Smith", "Bo Smithson and Rob Roe"),
    ("Jo Day", "Widgets sold within 21 days"),
    ("Ann Lee", "Rob Roe on the lees of wine"),
    ("Ann Le", "Ann Lee3 and Rob Roe"),                              # a surname of 2 letters takes no letter
    ("Ann Lee", "Ann Leea, Rob Roeb"),                               # nor one of 3
    ("Al King", "Al Kingi and Rob Roe"),                             # mid-line
    ("Al King", "Al Kingi, Rob Roe"),                                # before a comma
    ("Al King", "Al Kingi1 and Rob Roe"),                            # before a digit
    ("Al King", "Rob Roe and Al Kingi"),                             # before a line end
    ("Mei Chen", "Mei Cheng and Rob Roe"),
    ("Mei Chen", "Mei Cheng, Rob Roe"),
    ("Mei Chen", "Mei Cheng1 and Rob Roe"),
    ("Mei Chen", "Rob Roe and Mei Cheng"),
    ("Kim Quiller", "Kim Quillerab, Rob Roe"),                       # two letters are a word, not a mark
])
def test_a_longer_word_is_not_a_glued_mark(name, line):
    p = page(TITLE, line, "Town Studies 2019")
    assert not lit_identify.author_found([name], p)
    assert quoted(name, p) == "the author quote isn't on page 1"


def test_the_year_keeps_the_whole_number():
    assert not lit_identify.year_found(2019, page(TITLE, "Kim Quiller", "Town Studies 20191"))
    quiller = rec(authors=["Kim Quiller"])["fields"]
    q = {"title": TITLE, "author": "Kim Quiller", "year": "2019"}
    assert lit_identify.quote_fault(q, quiller, page(TITLE, "Kim Quiller", "Town Studies 20191")) == \
        "the year quote isn't on page 1"


def test_the_automatic_test_takes_a_digit_mark_and_an_agent_s_quotes_a_letter_mark_too():
    quiller = rec(authors=["Kim Quiller"], doi="10.5555/w.1")
    for line, auto in (("Kim Quillera, Rob Roeb", None), ("Kim Quiller1, Rob Roe2", quiller)):
        p = page(TITLE, line, "Town Studies 2019")
        assert lit_identify.automatic(lit_identify.joined([quiller]), p) == auto, line
        assert lit_identify.quote_fault({"title": TITLE, "author": "Kim Quiller", "year": "2019"},
                                        quiller["fields"], p) == "", line


def test_a_quote_that_keeps_the_mark_is_still_not_the_candidate_s_author():
    quiller = rec(authors=["Kim Quiller"])["fields"]
    p = page(TITLE, "Kim Quillera, Rob Roeb", "Town Studies 2019")
    assert lit_identify.quote_fault({"title": TITLE, "author": "Kim Quillera", "year": "2019"}, quiller, p) == \
        "the quoted author isn't the candidate's first author"


# -- lit 0.7.3: a version's year (collection spec §3.5 point 2) ---------------------------------------------------


def test_the_judgment_takes_the_answer_s_kind_and_returns_the_record_it_accepted():
    """A version's year may be up to 10 years earlier than the record's, or one later; a paper's and a part's within
    one. The judgment returns the record that stood, not the candidate's best."""
    q = {"title": TITLE, "author": "Doe", "year": "2014"}
    p = page(TITLE, "Jane Doe", "Working paper, 2014")
    late, stood = rec(sid="W9001", year=2025), rec("crossref", "10.5555/w.1", year=2019, doi="10.5555/w.1")
    assert lit_identify.group_fault(q, {"records": [late, stood]}, p, "version") == ("", stood)
    for kind in ("paper", "part"):
        assert lit_identify.group_fault(q, {"records": [late, stood]}, p, kind) == (
            "the quoted year isn't the candidate's", None), kind
    for year, ok in ((2024, True), (2025, False), (2013, True), (2012, False), (None, False)):
        assert (lit_identify.quote_fault(q, rec(year=year)["fields"], p, "version") == "") is ok, year
