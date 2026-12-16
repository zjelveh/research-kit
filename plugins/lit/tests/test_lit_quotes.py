"""The quote check (screening spec §5): a quote against its paper's pages, by letters and digits alone; on another page,
over a page break, nearly, and not at all; on invented PDFs with two columns, ligatures, hyphens and footnotes; and
the time it takes."""
import time

import pytest

import lit_pdf
import lit_quotes
from lit_fake import column, pdf_bytes, placed_pdf

DESIGN = "The comparison group was formed from 35 towns that had applied but were not selected by the state."
PAGES = ["Widgets in towns. We offered widgets to towns in the north and asked what came of it.",
         f"2 Design. {DESIGN} The offer was made by post in 2019, and the towns answered it within a month of that.",
         "3 Results. The effect of a widget was 0.35 points among the 1,350 people we asked about their gizmos."]


def check(quote, page=2, pages=PAGES):
    return lit_quotes.check(quote, page, pages)[:2]


def note(quote, page=1, pages=PAGES):
    return lit_quotes.check(quote, page, pages)[2]


# -- the text ----------------------------------------------------------------------------------------------------------

def test_a_text_is_written_with_its_pages_and_read_back(tmp_path):
    text = "One.\n=== page 7 ===\nstill one\f\fThree.\f"                        # a page's own line isn't a page's head
    f = tmp_path / "W0001.txt"
    f.write_text(lit_quotes.paged(text, "ab12"), encoding="utf-8")
    body = f.read_text(encoding="utf-8")
    assert [line for line in body.splitlines() if line.startswith("===")] == [f"=== page {n} ===" for n in (1, 2, 3)]
    pages = lit_quotes.pages(f)
    assert [" ".join(p.split()) for p in pages] == ["One. === page 7 === still one", "", "Three."]
    assert lit_quotes.source(f) == "ab12" and lit_quotes.source(tmp_path / "none.txt") is None


def numbered(lines, first=1):
    return "".join(f"{n}\n\n{line}\n\n" for n, line in enumerate(lines, first))


def test_a_manuscript_s_line_numbers_are_left_out(tmp_path):
    """A line that is only a number, one more than the line before: when a page has 8 or more of them."""
    words = "We assigned the towns to the offer by lot- | tery in 2011 and asked what came | of it. The towns had 35 | " \
            "12 | widgets each, and we | counted the gizmos that | they made in every | year of the ten | that followed."
    lines = [x.strip() for x in words.split("|")]
    f = tmp_path / "t.txt"
    f.write_text(lit_quotes.paged(numbered(lines) + "213\f" + numbered(lines, 10) + "214\f", "ab"), encoding="utf-8")
    pages = lit_quotes.pages(f)
    for page in pages:
        assert check("We assigned the towns to the offer by lottery in 2011 and asked what came of it", 1, [page]) == ("ok", 1)
        assert check("they made in every year of the ten that followed", 1, [page]) == ("ok", 1)
        assert [x for x in page.split("\n") if x.strip().isdigit()] in (["12", "213"], ["12", "214"])


def test_line_numbers_that_pdftotext_puts_together_are_left_out_too(tmp_path):
    """As on the pages of a reference list, whose entries it keeps whole."""
    entries = "\n".join(f"Doe, J. ({y}). Widgets in the towns of the\nnorth. Town Studies, 2." for y in (1991, 1992, 1993))
    text = numbered(["We asked what came of the offer", "in each of the towns", "of the north and the south"], 280) \
        + "".join(f"{n}\n\n" for n in range(283, 289)) + entries + "\n\n" \
        + numbered(["The towns had gizmos for a year", "and the widgets were sold"], 289)
    f = tmp_path / "t.txt"
    f.write_text(lit_quotes.paged(text + "\f", "ab"), encoding="utf-8")
    assert not [x for x in lit_quotes.pages(f)[0].split("\n") if x.strip().isdigit()]


@pytest.mark.parametrize("text", [
    "Towns\n" + "\n".join(["35", "12", "9", "140", "7", "7", "18", "20", "4", "31"]) + "\nAll of them.",      # a table
    "Arrests by year\n" + "\n".join(map(str, range(2001, 2013))) + "\nSource: the police.",                    # its years
    numbered(["One line of the list", "and one more"]) * 5,                                                   # a short list
    "Year\n\nEffect\n\nTowns\n\n" + numbered([f"0.{n}\n\n1{n}" for n in range(11, 21)], 2001),               # row by row
    "Year\n\nEffect\n\n" + numbered([f"0.{n}" for n in range(11, 21)], 2001),
    "Year\n\nEffect\n\nOffer\n\n" + numbered([f"0.{n}\n\nA widget for each of the towns" for n in range(11, 21)], 2001),
    "Year\n\nOffer\n\n" + numbered(["A widget for each of the towns"] * 10, 2001)])
def test_a_table_s_numbers_stay_in_the_text(tmp_path, text):
    f = tmp_path / "t.txt"
    f.write_text(lit_quotes.paged(text + "\f", "ab"), encoding="utf-8")
    assert lit_quotes.pages(f)[0].split() == text.split()


# -- ok and page -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("quote", [
    DESIGN, "the comparison group was formed from 35 towns", "THE COMPARISON GROUP, was formed\nfrom 35 towns"])
def test_a_quote_that_is_in_its_page(quote):
    assert check(quote) == ("ok", 2)


@pytest.mark.parametrize("page,quote", [
    ("The diﬀerence was eﬃcient for the towns", "The difference was efficient for the towns"),      # ligatures
    ("The compar-\nison group was formed from towns", "The comparison group was formed from towns"),
    ("José’s towns weren’t “small” at all", "José's towns weren't \"small\" at all"),
    ("a well-\nknown list of the towns in Łódź", "a well-known list of the towns in Lodz"),
    ("the   towns\n\n  that applied\tfor a widget", "the towns that applied for a widget"),
    ("see the list.3 The towns were drawn at random", "The towns were drawn at random"),
    ("so it was in 2019.3 The towns were drawn", "so it was in 2019. "),
    ("H₂O in the x² towns of the north", "H2O in the x2 towns of the north"),
])
def test_what_never_matters(page, quote):
    assert check(quote, 1, [page]) == ("ok", 1)


def test_a_quote_on_another_page_is_found_there():
    assert check(DESIGN, 1) == ("page", 2)
    assert check(DESIGN, 213) == ("page", 2) and check(DESIGN, None) == ("page", 2)         # a printed page number, none
    assert check(DESIGN, 4, [DESIGN, "x", "y", "z", DESIGN]) == ("page", 5)                 # the nearest
    assert check(DESIGN, 2, [DESIGN, ""]) == ("page", 1)                                    # sooner than unchecked


@pytest.mark.parametrize("quote", [
    "selected by the state. The offer was made by the post in 2018",
    "5 towns that had applied but were not selected",                                      # 35: not from the middle
    "50 people we asked about their gizmos", "35 points among the 1,350 people we asked"])  # of a number
def test_part_of_a_number_is_another_number(quote):
    assert check(quote, 2)[0] == check(quote, 3)[0] == "fail"


def test_a_quote_never_starts_inside_a_word():
    page = ["The result was insignificant in the towns, and the state was unable to say why."]
    assert check("significant in the towns, and the state was", 1, page)[0] != "ok"


# -- over a page break -------------------------------------------------------------------------------------------------

BREAK = ["Widgets were offered to all the towns that had asked for them, and the towns that weren't\n"
         "chosen became the com-\n3 See the appendix for 35 other towns.\n213",
         "Doe and Roe: widgets in towns\nparison group of the study, which we follow for ten years."]


@pytest.mark.parametrize("quote,verdict", [
    ("the towns that weren't chosen became the comparison group of the study, which we follow", ("ok", 1)),
    ("became the comparison group of the study, which we follow", ("fail", 1)),            # two whole words before it
    ("that weren't chosen became the comparison group of the", ("ok", 1)),
])
def test_over_a_page_break_with_a_footnote_and_a_running_head(quote, verdict):
    assert check(quote, 1, BREAK) == verdict


def test_a_word_broken_over_the_pages_that_pdftotext_joined_to_the_footnote():
    quote = "the towns that weren't chosen became the comparison group of the study"
    assert check(quote, 1, [BREAK[0].replace("com-\n3 See", "com3 See"), BREAK[1]]) == ("ok", 1)
    assert check(quote, 1, [BREAK[0].replace("com-\n3 See", "com\nSee"), BREAK[1]]) == ("fail", 1)


def test_the_first_part_is_in_the_stated_page():
    quote = "the towns that weren't chosen became the comparison group of the study"
    assert check(quote, 2, BREAK)[0] == "fail"


def test_a_dropped_not_is_no_page_break():
    """The quote without its not is in two parts here, one in each page; but a not follows the first."""
    pages = ["In the north the towns were not assigned at random to the offer.",
             "Had they been assigned at random to the offer, we would compare them."]
    assert check("the towns were assigned at random to the offer", 1, pages) == ("fail", 1)
    pages = ["In the north the towns were", "never assigned at random to the offer."]
    assert check("the towns were assigned at random to the offer", 1, pages) == ("fail", 1)
    assert check("the towns were never assigned at random to the offer", 1, pages) == ("ok", 1)


def test_a_page_break_is_at_the_end_of_a_line_and_the_start_of_one():
    """Three common words are often in a page more than once, so a quote without its not would be found in two parts."""
    pages = ["The towns were small.\nIn the north the towns were not assigned at random to the offer.",
             "Had they been assigned at random to the offer, we would compare them."]
    quote = "the towns were assigned at random to the offer"
    assert check(quote, 1, pages) == ("fail", 1)
    assert check(quote, 1, ["In the north the towns were\n213", "Town Studies\n" + pages[1][14:]]) == ("ok", 1)


@pytest.mark.parametrize("first,then", [
    ("In the north the towns were\nnot assigned at random to the offer.", "Had they been\nassigned at random to the offer, so"),
    ("In the north the towns were\n213", "Town Studies\nAs the law asks, none of them was not\nassigned at random to the offer"),
    ("In the north the towns were small.", "assigned at random to the offer, so the law says"),
    ("In the north the towns were\n213", "Had they been assigned at random to the offer, so")])
def test_what_stands_beside_a_break_tells_a_quote_that_leaves_words_out(first, then):
    quote = "the towns were assigned at random to the offer"
    assert check(quote, 1, [first, then]) == ("fail", 1)


def test_over_two_columns_with_a_footnote_between_them():
    page = ("The widgets were offered to all the towns that the state had\n3 See the appendix for 35 other towns.\n\n"
            "in its list of the year before, and to no one else.")
    quote = "offered to all the towns that the state had in its list of the year before"
    assert check(quote, 1, [page]) == ("ok", 1)
    assert check(quote, 1, [page.replace("the state had\n3", "the st3").replace("\n\nin", "\n\nate had in")]) \
        == ("ok", 1)
    for other in (page.replace("3 See", "See"), page.replace("\n\n", "\n"),           # a line of the text left out
                  page.replace("\nin its", "\nnot in its"), page.replace("3 See", "not 3 See")):
        assert check(quote, 1, [other]) == ("fail", 1)


OVER = "We assigned the towns to the offer by lottery in each of the years that we followed"
BODY = ("They were matched on size, and nobody told them why.\nThe police of the state counted the arrests in each year,\n"
        "and the towns were visited twice by people who asked\nwhat they had made of the offer and of the letter.\n")
NOTE = ("3 See the appendix for the other towns, which the state\nleft out of its list for reasons that it gave us in a\n"
        "letter, and for the way in which we counted the years\nthat each of them had been in the list before the law.\n")


@pytest.mark.parametrize("between,verdict", [
    ("\n213", "ok"), (f"\n{NOTE}\n213", "ok"), (f"\n{NOTE.replace('3 See', '3' + chr(10) * 2 + 'See')}\n213", "ok"),
    (f"\n{NOTE}4 The law is of 2011.\n\n213", "ok"),
    ("\nDownloaded from the library of the state, for the use of one person only.\n213", "ok"),                # a foot
    (f"\n{BODY}213", "fail"), (f"\n{NOTE}\n{BODY}213", "fail"), (f"\n{BODY}\n{NOTE}\n213", "fail"),
    ("\n35 of them were small. " + BODY + "\n213", "fail"),                                    # a number, but no note's
    ("\n3 " + BODY * 4 + "\n213", "fail")])                                                        # longer than a note
def test_what_may_stand_between_the_parts_on_the_first_page(between, verdict):
    """Two passages with sentences of the text between them are no quote, though each ends or starts a line."""
    pages = [f"The list is old.3 We assigned the towns to the offer by lottery{between}",
             "Town Studies\nin each of the years that we\nfollowed."]
    assert check(OVER, 1, pages) == (verdict, 1)


def test_a_break_within_the_first_or_last_two_words_when_nothing_else_stands_there():
    first, then = "The list is old. We\n213", "Town Studies\nassigned the towns to the offer by lot-\n\n213"
    quote = "We assigned the towns to the offer by lottery in"
    assert check(quote, 1, [first, then.split("lot-")[0] + "lottery in the north."]) == ("ok", 1)
    assert check(quote.replace("We", "Towns"), 1, ["They list the to-\n213", then.split("lot-")[0].replace("\n", "\nwns ")
                                                   + "lottery in all."]) == ("ok", 1)
    assert check(quote, 1, [first.replace("213", "asked the towns of the north"), then.split("lot-")[0] + "lottery in all."]) \
        == ("fail", 1)
    assert check("assigned the towns to the offer by lottery in 2011", 2,
                 [first, then.replace("lot-", "lottery in"), "2011 and then in 2012."]) == ("ok", 2)


@pytest.mark.parametrize("before,verdict", [
    ("Doe and Roe\n\n", "ok"),
    ("Table 2: What the offer did to the towns of the north and of the south in all of the years\n(1)\n(2)\nArrests\n0.35\n"
     "\u22120.12\nGizmos 0.20 0.41\n\n", "ok"),
    (BODY, "fail"), (f"Town Studies\n\n{BODY}\n", "fail")])
def test_what_may_stand_before_the_second_part_on_its_page(before, verdict):
    pages = ["We assigned the towns to the offer by lottery\n213", f"{before}in each of the years that we\nfollowed."]
    assert check(OVER, 1, pages) == (verdict, 1)


def test_only_footnotes_stand_between_two_columns():
    page = "The list is old.3 We assigned the towns to the offer by lottery\n{}\nin each of the years that we\nfollowed."
    assert check(OVER, 1, [page.format(NOTE)]) == ("ok", 1)
    for between in (NOTE + "\n" + BODY, "35 towns applied. " + BODY, NOTE * 4):
        assert check(OVER, 1, [page.format(between)]) == ("fail", 1)


# -- near and fail -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("quote", [
    DESIGN.replace("formed", "fromed"),                                                   # a slip
    DESIGN.replace("had applied", "applied"),                                             # a word left out
    DESIGN.replace("by the state", "by this state"),
    "comparison groups were formed from 35 towns that had applied but were not selected by the state"])
def test_nearly_the_page_s_words(quote):
    assert check(quote) == ("near", 2)


@pytest.mark.parametrize("quote", [
    DESIGN.replace("35", "53"), DESIGN.replace("35 ", ""), DESIGN.replace("not ", ""),
    DESIGN.replace("were not", "weren't all not"), DESIGN.replace("had applied", "had never applied"),
    DESIGN.replace("35", "350"), "53" + DESIGN.split("35")[1],
    "The comparison group was formed by the towns themselves, as the law of the state asks",   # other words
    "Nothing like this is in the paper at all, on any page of it"])
def test_a_changed_number_a_dropped_not_and_other_words_fail(quote):
    assert check(quote) == ("fail", 2)


@pytest.mark.parametrize("page,quote", [
    ("The towns in the list didn’t answer the letter that the state had sent to them",
     "The towns in the list did answer the letter that the state had sent to them"),
    ("The towns in the list were chosen without any regard to the letter of the state",
     "The towns in the list were chosen with any regard to the letter of the state"),
    ("The towns cannot answer the letter that the state had sent to all of them",
     "The towns can answer the letter that the state had sent to all of them"),
    ("In all three towns of the north the letter that the state had sent was read",
     "In all four towns of the north the letter that the state had sent was read"),
])
def test_negations_and_numbers_in_words(page, quote):
    assert check(quote, 1, [page]) == ("fail", 1)
    assert check(page, 1, [page]) == ("ok", 1)


def test_the_same_negation_spelled_another_way_is_near():
    page = "The towns in the list didn’t answer the letter that the state had sent to them"
    assert check(page.replace("didn’t", "did not"), 1, [page]) == ("near", 1)


@pytest.mark.parametrize("mark", ["towns.3 They", "towns3. They", "towns,12,13 They", "towns.³ They"])
def test_a_footnote_mark_left_out_is_near_and_a_changed_one_fails(mark):
    page = f"The widgets were offered to all of the {mark} were then asked about their gizmos by post"
    quote = "The widgets were offered to all of the towns. They were then asked about their gizmos by post"
    assert check(quote, 1, [page]) == ("near", 1)
    assert check(quote.replace("towns.", "towns.4"), 1, [page]) == ("fail", 1)


CHANGES = "We offered widgets to the towns, and this led to a {} of arrests that the state called {} in its report"


@pytest.mark.parametrize("page,quote", [
    (("decrease", "significant"), ("increase", "significant")), (("decrease", "insignificant"), ("decrease", "significant")),
    (("decrease", "significant"), ("decrease", "non-significant")), (("higher rate", "modest"), ("lower rate", "modest")),
    (("rate", "consistent"), ("rate", "inconsistent")), (("rate", "advantageous"), ("rate", "disadvantageous")),
    (("rate", "typical"), ("rate", "atypical")), (("lower rate", "modest"), ("rate", "modest")),                 # left out
    (("rate", "modest"), ("modest", "rate")), (("total number", "modest"), ("number total", "modest")),         # swapped
    (("rate", "modest"), ("rate", "modest or")), (("reform employee", "modest"), ("reform employer", "modest")),
])
def test_another_word_one_left_out_and_two_swapped_fail(page, quote):
    """Nearly alike letter by letter, and yet not what the paper says."""
    page, quote = CHANGES.format(*page), CHANGES.format(*quote)
    assert check(quote, 1, [page]) == ("fail", 1) and check(page, 1, [page]) == ("ok", 1)
    assert check(page, 1, [quote]) == ("fail", 1)


@pytest.mark.parametrize("old,new", [
    ("offered", "offred"), ("offered", "ofefred"), ("widgets", "widget"), ("report", "reports"), ("the state", "state"),
    ("towns, and this", "towns and the"), ("in its report", "in report"), ("called", "caled")])
def test_a_slip_of_the_pen_and_a_small_word_are_near(old, new):
    page = CHANGES.format("rate", "modest")
    assert check(page.replace(old, new), 1, [page]) == ("near", 1)


@pytest.mark.parametrize("old,new", [("were offered", "offered"), ("by the state", "the state"), ("with a", "without a"),
                                     ("with a", "a"), ("and", "or"), ("a few", "few"), ("a few", "the few"),
                                     ("a little", "little")])
def test_small_words_that_change_what_is_said_fail(old, new):
    page = ("The towns were offered a widget by the state, with a letter and a list of all of the people who had applied, "
            "and a few of them had a little interest in the widgets of the state")
    assert check(page.replace(old, new, 1), 1, [page]) == ("fail", 1)


def test_a_word_left_out_after_the_first_one_fails():
    page = "In 2010 the comparison group had no contact with the service of the state in any of the years"
    assert check("the group had no contact with the service of the state in any of the years", 1, [page]) == ("fail", 1)
    page = page.replace("of the state", "of state")
    assert check("the comparison group had no contact with the service of the", 1, [page]) == ("fail", 1)


def test_a_word_that_the_paper_has_elsewhere_is_no_misspelling():
    page = "The county had the widgets of the towns in its own list for all of the years that we followed them"
    quote = page.replace("county", "country")
    assert check(quote, 1, [page]) == ("near", 1)
    assert check(quote, 1, [page, "Each country has a list."]) == ("fail", 1)


# -- where a quote starts ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("prefix", ["non-", "quasi-", "Non\u2010", "pre\u2011", "non\u2013", "non-\n"])
def test_a_quote_that_starts_after_a_hyphen_is_refused(prefix):
    page = f"We rely on {prefix}experimental evidence from the towns in the list that the state had"
    quote = "experimental evidence from the towns in the list that the state had"
    assert check(quote, 1, [page]) == ("fail", 1)
    assert check(quote.replace("evidence", "evidense"), 1, [page]) == ("fail", 1)
    assert check(prefix + quote, 1, [page]) == ("ok", 1)
    assert check(quote, 1, [page, f"So {quote}."]) == ("page", 2)


def test_a_quote_that_stops_at_a_hyphen_is_refused():
    page = ["The towns of the north that we asked were all crime-free, and \u2013 as we said \u2013 small"]
    assert check("The towns of the north that we asked were all crime", 1, page) == ("fail", 1)
    assert check("as we said, small and quiet as they come", 1, [page[0] + " and quiet as they come"]) == ("ok", 1)


def test_near_is_for_the_stated_page():
    assert check(DESIGN.replace("formed", "fromed"), 1) == ("fail", 1)


# -- numbers as written --------------------------------------------------------------------------------------------------

RESULT = "The effect of a widget in the towns was {} points among the people that we asked"


@pytest.mark.parametrize("page,quote", [
    ("\u22120.35", "-0.35"), ("\u2212 0.35", "\u20130.35"), ("\u20130.35", "\u2014 0.35"), ("-.35", "\u22120.35"), (".35", "0.35"),
    ("\xad0.35", "-0.35"), ("-$35", "\u2212$35"), ("(\u22120.35, 0.10)", "(-0.35, .10)"),
    ("< 0.05", "<.05"), ("\u2264 0.05", "<= 0.05"), ("\u2a7e 5", "\u2265 5"), ("> 5", ">5"), ("\uff1c 5", "< 5"),
    ("1990\u20132010", "1990-2010"), ("1990 \u2013 2010", "1990-2010"), ("1990-\n2010", "1990-2010"), ("1990\xad2010", "1990-2010"),
    ("35%\u201340%", "35%-40%"), ("COVID-19 and 5", "COVID 19 and 5"), ("1,350", "1350"), ("1 350", "1,350"), ("12,13", "12, 13"),
    ("\u22120.5\u20130.3", "-0.5-0.3"), ("0.35 \u2212 0.20", "0.35 -0.20"),
    ("35 %", "35%"), ("$1,350", "$1350"), ("$ 35", "$35"), ("35 \u20ac", "35\u20ac"), ("\xb10.35", "\xb1 0.35"), ("+/-0.35", "\xb10.35"),
    ("1/2", "\xbd"), ("3\xbd", "3 1/2"), ("p \u2260 0.05", "p \u2260.05"), ("\u0338= 5", "\u2260 5"), ("1 350 200", "1,350,200"),
    ("10\u2075", "10\u2075"), ("35%\u201340%", "35% \u2013 40%"),
])
def test_numbers_that_are_the_same_as_written(page, quote):
    assert check(RESULT.format(quote), 1, [RESULT.format(page)]) == ("ok", 1)
    assert check(RESULT.format(page), 1, [RESULT.format(quote)]) == ("ok", 1)


@pytest.mark.parametrize("page,quote", [
    ("\u22120.35", "0.35"), ("\u2212 0.35", "0.35"), ("3.5", "35"), ("3,5", "35"), ("1.350", "1,350"), (".35", "35"),
    ("p < 0.05", "p > 0.05"), ("p < 0.05", "p = 0.05"), ("p < 0.05", "p 0.05"), ("p \u2264 0.05", "p < 0.05"),
    ("p > 5", "p \u2265 5"), ("0.01 < p", "0.01 > p"), ("(\u22120.35, 0.10)", "(-0.35, -0.10)"), ("-$35", "$35"), ("$-35", "$35"),
    ("0.35 \u22120.20", "0.35 0.20"), ("\u22120.5\u2013\u22120.3", "-0.5-0.3"), ("\xad0.35", "0.35"), ("10.5", "1.05"),
    ("35%", "35"), ("35%\u201340%", "35\u201340%"), ("35\u2030", "35%"), ("$35", "35"), ("$35", "\u20ac35"), ("35\u20ac", "35"), ("-$35", "-35"),
    ("\xb10.35", "0.35"), ("\xb10.35", "\u22120.35"), ("p \u2260 0.05", "p = 0.05"), ("p \u226e 5", "p < 5"), ("1/2", "12"), ("1/2", "1.2"),
    ("0.35 \xb1 0.12", "0.35 - 0.12"), ("\u22120.35 \xb1 0.12", "-0.35 \u2013 0.12"), ("0.35 \u2013 0.50", "0.35 \xb1 0.50"),
    ("1/2", "1 2"), ("\xbd", "12"), ("3\xbd", "31/2"), ("12 13", "1213"), ("12, 13", "1213"), ("2 350", "23 50"), ("10\u2075", "105"),
])
def test_a_sign_a_decimal_point_or_a_comparison_that_differs_fails(page, quote):
    assert check(RESULT.format(quote), 1, [RESULT.format(page)]) == ("fail", 1)
    assert check(RESULT.format(page), 1, [RESULT.format(quote)]) == ("fail", 1)
    slip = RESULT.replace("effect", "efect")                                              # nearly the page's words
    assert check(slip.format(quote), 1, [RESULT.format(page)]) == ("fail", 1)
    assert check(slip.format(page), 1, [RESULT.format(page)]) == ("near", 1)


def test_a_quote_that_starts_at_a_number_without_its_sign_fails():
    page = RESULT.format("\u22120.35")
    assert check("0.35 points among the people that we asked", 1, [page]) == ("fail", 1)
    assert check("-0.35 points among the people that we asked", 1, [page]) == ("ok", 1)
    assert check("points among the people that we asked", 1, ["p < " + page]) == ("ok", 1)
    assert check("2010 the towns were offered a widget", 1, ["From 1990\u20132010 the towns were offered a widget"]) \
        == ("ok", 1)
    lines = RESULT.format("\u22120.35").replace("was \u2212", "was\n\u2212")                        # at a line's start
    assert check(RESULT.format("-0.35"), 1, [lines]) == ("ok", 1)
    assert check(RESULT.format("0.35"), 1, [lines]) == ("fail", 1)
    item = "The list:\n- 35 towns were offered a widget"                                    # a list's mark, not a sign
    assert check("35 towns were offered a widget", 1, [item]) == ("ok", 1)


@pytest.mark.parametrize("number", ["35%", "35 %", "35\u20ac", "35 \u20ac"])
def test_a_quote_that_stops_before_a_number_s_sign_fails(number):
    page = f"The share of the towns that had a widget was {number}, and then it was $40 a year"
    quote = "The share of the towns that had a widget was"
    assert check(f"{quote} 35", 1, [page]) == ("fail", 1) and check(f"{quote} {number}", 1, [page]) == ("ok", 1)
    assert check(f"{quote} 35", 1, [page.replace(number, "35").replace(", and then it was", "")]) == ("ok", 1)      # 35 $40


def test_a_quote_that_stops_at_a_comparison_has_the_page_s():
    page = "The towns that had a widget were calmer in all of the years (p < 0.05) than the towns that had none"
    quote = "The towns that had a widget were calmer in all of the years (p {}"
    assert check(quote.format("<"), 1, [page]) == check(quote.format(""), 1, [page]) == ("ok", 1)
    assert check(quote.format(">"), 1, [page]) == check(quote.format("="), 1, [page]) == ("fail", 1)


def test_the_place_that_has_the_numbers_as_written_counts():
    """The same words twice in a page, once with each sign; and on another page."""
    pages = [RESULT.format("\u22120.35"), f"{RESULT.format('0.35')}. {RESULT.format(chr(0x2212) + '0.35')}"]
    assert check(RESULT.format("-0.35"), 2, pages) == ("ok", 2)
    assert check(RESULT.format("0.35"), 1, pages) == ("page", 2)


def test_numbers_as_written_over_a_page_break():
    pages = ["In the north an effect of \u22120.35 points was found in the towns\n213",
             "Town Studies\nthat had a widget, at p < 0.05, from 1990\u20132010."]
    quote = "an effect of {} points was found in the towns that had a widget, at p {} 0.05, from 1990-2010"
    assert check(quote.format("-0.35", "<"), 1, pages) == ("ok", 1)
    for other in (("0.35", "<"), ("-0.35", ">")):
        assert check(quote.format(*other), 1, pages) == ("fail", 1)
    footnote = [pages[0].replace("213", "3 See the appendix for 35 other towns.\n\n") + pages[1].split("\n")[1]]
    assert check(quote.format("-0.35", "<"), 1, footnote) == ("ok", 1)
    assert check(quote.format("0.35", "<"), 1, footnote) == ("fail", 1)


# -- the reference list ------------------------------------------------------------------------------------------------

CITED = "Doe, J. (2010). What a widget did for the towns of the north in ten years. Town Studies, 2, 1-19."


@pytest.mark.parametrize("head", ["References", "REFERENCES", "7. References", "Bibliography", "Works cited", "References:"])
def test_a_quote_from_the_reference_list_is_near_with_a_note(head):
    pages = [f"2 Design\n{DESIGN}\n\n{head}\n\nBaker, B. (2009). Gizmos.",
             f"{CITED}\n\nAppendix A. More towns\nThe towns that the state had left out were small."]
    quote = "What a widget did for the towns of the north in ten years"
    assert lit_quotes.check(quote, 2, pages) == ("near", 2, lit_quotes.LISTED)
    assert lit_quotes.check(quote, 1, pages) == ("near", 2, lit_quotes.LISTED)                         # on another page
    assert lit_quotes.check(quote.replace("widget", "wigdet"), 2, pages) == ("near", 2, lit_quotes.LISTED)
    assert lit_quotes.check(DESIGN, 1, pages) == ("ok", 1, "") and note(DESIGN.replace("formed", "fromed"), 1, pages) == ""
    assert lit_quotes.check("The towns that the state had left out were small", 2, pages) == ("ok", 2, "")      # after it


def test_a_table_of_contents_starts_no_reference_list():
    pages = ["Contents\nIntroduction\nReferences\nAppendix", f"1 Introduction\n{DESIGN}", f"References\n{CITED}"]
    assert lit_quotes.check(DESIGN, 2, pages) == ("ok", 2, "")
    assert note("What a widget did for the towns of the north in ten years", 3, pages) == lit_quotes.LISTED
    assert note(DESIGN, 1, [f"The state gave us a list of\nreferences to the law.\n{DESIGN}"]) == ""


def test_a_table_after_the_list_ends_it_and_one_inside_it_doesn_t():
    more = "Evans, E. (2011). More of them.\nFrost, F. (2012). And more.\n"
    table = "Table 3: What the offer did to the towns of the north\n0.35\n"
    quote, title = "What the offer did to the towns of the north", "What a widget did for the towns of the north in ten years"
    assert note(quote, 1, [f"References\n{CITED}\n{table}"]) == ""
    for pages in ([f"References\n{table}{CITED}\n{more}"], [f"References\n{table}\n{more}", CITED]):
        assert note(title, len(pages), pages) == lit_quotes.LISTED


def test_a_quote_both_in_the_text_and_in_the_list_is_ok():
    pages = [f"As Doe asked: what a widget did for the towns of the north in ten years.\nReferences\n{CITED}"]
    assert lit_quotes.check("What a widget did for the towns of the north in ten years", 1, pages) == ("ok", 1, "")


# -- no text, and how long a quote is ----------------------------------------------------------------------------------

def test_a_page_without_text_is_unchecked():
    cover = ["A paper that a library scanned, with this page of text before it.", " \n", ""]
    assert check(DESIGN, 2, cover) == ("unchecked", 2)
    assert check(DESIGN, 1, cover) == ("fail", 1)
    assert check(DESIGN, 9, cover) == ("fail", 9)
    assert check(DESIGN, None, ["", ""]) == ("unchecked", None)                   # a scan, no page given
    assert check(DESIGN, None, cover) == ("fail", None)


@pytest.mark.parametrize("words,verdict", [(4, "fail"), (5, "ok"), (60, "ok"), (61, "fail")])
def test_a_quote_has_5_to_60_words(words, verdict):
    text = " ".join(f"w{chr(97 + n % 26)}{n}" for n in range(80))
    assert check(" ".join(text.split()[:words]), 1, [text])[0] == verdict


@pytest.mark.parametrize("quote", ["", "  \n", "... -- !", "x" * 100_000])
def test_a_quote_that_is_none(quote):
    assert check(quote) == ("fail", 2)


def test_characters_written_without_spaces_count_as_words():
    page = "我們研究小鎮的工具及其影響。"
    assert check(page[2:9], 1, [page]) == ("ok", 1)
    assert check(page[2:5], 1, [page]) == ("fail", 1)


# -- PDFs --------------------------------------------------------------------------------------------------------------

LEFT = ["We offered widgets to towns. The com-", "parison group was formed from towns",
        "that had applied for the offer but weren’t", "selected, which makes the ﬁnal esti-",
        "mate credible. Jos\xe9’s “data”, a well-", "known source, put it at −0.35 points, so",
        "that the towns which had no widget are", "a fair measure of what would have been"]
RIGHT = ["the case without the offer. We return to", "this point below, where the estimates are",
         "shown for each of the 1,350 towns in the", "sample and in the towns around them. The",
         "towns that were offered a widget were not", "chosen at random by the state, which"]
NEXT = ["had its own list of them. They were then", "visited twice a year for ten years."]


@pytest.fixture
def pdf_pages(tmp_path):
    """The pages of an invented two-column paper as readers and the check see them: running heads, page numbers, a
    footnote under the right column, and a last page that is an image."""
    (tmp_path / "p.pdf").write_bytes(placed_pdf(
        [(60, 740, "Doe and Roe: widgets in towns", 8), *column(LEFT), *column(RIGHT, x=320),
         (320, 580, "3 See the appendix for 35 other towns.", 7), (300, 40, "213")],
        [(60, 740, "Town Studies 12 (2019)", 8), *column(NEXT), (300, 40, "214")],
        []))
    (tmp_path / "p.txt").write_text(lit_quotes.paged(lit_pdf.text(tmp_path / "p.pdf", 1, None, layout=False), "ab"),
                                    encoding="utf-8")
    return lit_quotes.pages(tmp_path / "p.txt")


@pytest.mark.needs_poppler
@pytest.mark.parametrize("quote,page,verdict", [
    ("The comparison group was formed from towns that had applied for the offer but weren't selected", 1, ("ok", 1)),
    ("which makes the final estimate credible. José's \"data\", a well-known source", 1, ("ok", 1)),
    ("put it at -0.35 points, so that the towns which had no widget", 1, ("ok", 1)),
    ("a fair measure of what would have been the case without the offer", 1, ("ok", 1)),       # over the columns
    ("The towns that were offered a widget were not chosen at random by the state, which had its own list of them",
     1, ("ok", 1)),                                                                            # over the pages
    ("The towns that were offered a widget were chosen at random by the state, which had its own list of them",
     1, ("fail", 1)),
    ("shown for each of the 1,530 towns in the sample and in the towns around them", 1, ("fail", 1)),
    ("They were then visited twice a year for ten years", 1, ("page", 2)),
    ("They were then visited twice a year for ten years", 3, ("page", 2)),
    ("They were visited twice a year for ten years after that", 3, ("unchecked", 3)),
])
def test_quotes_from_a_two_column_pdf(pdf_pages, quote, page, verdict):
    assert len(pdf_pages) == 3
    assert check(quote, page, pdf_pages) == verdict


@pytest.mark.needs_poppler
def test_the_text_is_in_reading_order(tmp_path):
    f = tmp_path / "p.pdf"
    f.write_bytes(placed_pdf([*column(LEFT), *column(RIGHT, x=320)]))
    beside, read = lit_pdf.text(f), lit_pdf.text(f, layout=False)
    assert "towns                the towns" not in read and "formed from towns\nthat had applied" in read
    assert "formed from towns\nthat had applied" not in beside and "this point below" in beside.split("\n")[1]
    f.write_bytes(pdf_bytes([], ["a page"], []))
    assert lit_pdf.text(f, 1, None, layout=False).count("\f") == 3                   # a page without text is a page


# -- time --------------------------------------------------------------------------------------------------------------

def test_a_quote_against_60_pages_takes_well_under_a_second():
    """The worst case: nearly in its page, with an anchor that comes up often, after a look at every other page."""
    words = "the towns of the north and the towns of the south were in the list that the state had made for them".split()
    pages = [" ".join(words[(n * k) % len(words)] + ("" if k % 9 else f" {n}{k}") for k in range(700)) for n in range(1, 61)]
    long = " ".join(pages[29].split()[100:160])
    for quote in (long.replace("state", "stat", 1), long.replace("north", "nroth"), " ".join(long.split()[::-1])):
        start = time.monotonic()
        check(quote, 30, pages)
        assert time.monotonic() - start < 0.8
