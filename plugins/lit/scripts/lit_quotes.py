"""The quote check (screening spec §5): whether a quote that a reader copied is in its paper, on the page it names.

A paper's text for readers is screen/text/<W>.txt: pdftotext in reading order, a line `=== page N ===` before each
page, and the SHA-256 of its PDF on the first line. paged() writes it, without a manuscript's line numbers, and pages()
reads it back, for readers and the check alike.

A quote and a page are compared as their letters and digits alone: ligatures and other compatibility forms resolved
(NFKC), accents folded, lower case. So spacing, hyphens at a line's end and the kind of quotation mark never matter. A
quote starts and ends where a word or a number does ("35 towns" isn't in "1,350 towns"), and never at a hyphen inside a
word ("experimental" isn't in "non-experimental"). Then its numbers are compared as written: a passage whose numbers
differ in a sign (-, ±), a decimal point, a fraction's bar, %, a currency or a comparison (<, >, ≠, with or without =)
is no match, also when the quote stops just before it. Every minus and dash is one sign, but a dash after a letter or a
digit is none (1990-2010), and .35 is 0.35. check() says:
- ok: the quote is in the page it names; or in two parts, one at the end of a line in that page and the other at the
  start of a line in the next, with no more than LOOSE words of text between them on either page (footnotes, tables and
  page numbers aside; none when a part has fewer than 3 words), and no "not" beside the break. Two columns of one page,
  with footnotes between them, are read the same way;
- page: it is whole in another page, the nearest one;
- near: its longest run of words that the page has leads to a passage that difflib calls 0.90 alike, with the quote's
  own numbers and negations, and word for word the quote's but for misspellings and small words (alike_words()). A
  footnote's mark that the quote leaves out isn't one of its numbers. A quote from the paper's reference list is near
  too, however exact, with a note that says so;
- unchecked: the page it names has no text (a scan's page);
- fail: none of these, or a quote of fewer than 5 words or more than 60."""
from __future__ import annotations

import itertools
import re
import sys
import unicodedata
from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_match import PLAIN  # noqa: E402

MIN_WORDS, MAX_WORDS, MAX_CHARS = 5, 60, 1200
PART_WORDS = 3                          # the fewest words on each side of a break that has other text beside it
NEAR = 0.90
PLACES = 10                             # places of the longest run that are looked at
LOOSE = 25                              # words of the text that may stand between a quote's two parts
NOTE_WORDS = 100                        # the longest footnote
LINE_NUMBERS = 8                        # a page with as many lines that are only a number, one after another, has them
PAGE_RE = re.compile(r"=== page \d+ ===")
SOURCE = "PDF sha256: "
HAN = "぀-ヿ㐀-鿿豈-﫿"         # written without spaces: each character is a word
# a number whole ("1,350", "0.35"), but a year and the footnote's mark after its period apart; a word; a character
TOKEN_RE = re.compile(rf"(?:19|20)\d\d(?=\.\d{{1,2}}(?!\d))|\d+(?:[.,]\d+)*|[{HAN}]|[^\W\d_{HAN}]+")
WORD_RE = re.compile(rf"[{HAN}]|[^\s{HAN}]+")
LINE_HYPHEN_RE = re.compile(r"(?<=[^\W\d_])[-‐][ \t]*\r?\n\s*(?=[^\W\d_])")
NEGATION_RE = re.compile(r"\b(no|not|never|nor|neither|without|cannot|(?:ai|are|ca|could|did|do|does|had|has|have|is|"
                         r"might|must|need|ought|sha|should|was|were|wo|would)n\W{0,2}t)\b")
A_FEW_RE = re.compile(r"\ba\s+(few|little)\b")          # few is another thing than a few
SHORT_NOT_RE = re.compile(r"\b(ai|are|ca|could|did|do|does|had|has|have|is|might|must|need|ought|sha|should|was|were|wo|"
                          r"would|can)(?:n\W{0,2}t|not)\b")
FULL = {"ca": "can", "wo": "will", "sha": "shall"}
COUNT_RE = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|"
                      r"eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand|million|billion)\b")
# a footnote's mark: one to three digits, or a list of them, set against a word or the mark that ends it
NOTE_RE = re.compile(r"([^\W\d_]|(?<!\d)(?:19|20)\d\d(?=[.,;)]))([.,;:)\]'\"’”]{0,3})\d{1,3}"
                     r"(?:[,–-]\d{1,3})*(?!\w|[.,]\d)")
MARK_RE = re.compile(r"(?:[^\W\d_]|(?:19|20)\d\d)[.,;:)\]'\"\u2019\u201d]{0,3}(\d{1,3}(?:[,\u2013-]\d{1,3})*)(?!\w|[.,]\d)")
NOTE_START_RE = re.compile(r"\s*(\d{1,3}|[*\u2020\u2021\u00a7\u00b6])(?![\w.,]*\d)")               # a line that a footnote starts
ASIDE_RE = re.compile(r"\s*(?:(?:table|figure|fig\.?|panel|exhibit)\s+[a-z]?\.?\d|(?:notes?|sources?)\s*[:.])")
# a hyphen inside a word, before and after a place in a text
HYPHENS = "-\u2010\u2011\u2013"
CUT_BEFORE_RE = re.compile(rf"[^\W\d_][{HYPHENS}]\Z")
CUT_AFTER_RE = re.compile(rf"[{HYPHENS}][^\W\d_]")
# the reference list: its heading, and those that end it (so a table of contents starts none)
NUMBERED = r"^[ \t]*(?:(?:\d{1,2}|[ivx]+)\.?[ \t]+)?"
LIST_RE = re.compile(
    NUMBERED + r"(?:r ?eferences(?: cited)?|bibliography|(?:works|literature) cited)[ \t]*[:.]?[ \t]*$", re.M)
LIST_END_RE = re.compile(
    NUMBERED + r"(?:(?:(?:online|web|supplement(?:al|ary)|supporting|technical)[ \t]+)*(?:appendix|appendices|annex|"
    r"supplement|information|materials?)\b.{0,80}|chapter[ \t]+\d.*|tables|figures|"
    r"abstract|introduction|background|data|methods?|results|discussion|conclusions?|acknowledge?ments?|(?:end)?notes)"
    r"[ \t]*[:.]?[ \t]*$", re.M)
CAPTION_RE = re.compile(r"^[ \t]*(?:table|figure|fig\.?)[ \t]+[a-z]?\.?\d", re.M)
ENTRY_RE = re.compile(                                                # [12], 12. or Doe, J.
    r"^[ \t]*(?:\[\d{1,3}\]|\d{1,3}\.[ \t]|[^\W\d_][^\W\d_'\u2019 -]{1,30},[ \t]+[^\W\d_]\.)", re.M)
LISTED = "in the reference list"
# the words that a near quote may leave out, add or change for one of its own kind: none that turns a sentence around
KINDS = tuple(frozenset(words.split()) for words in (
    "a an the this that these those", "is are was were be been being", "has have had", "in on at", "which that who"))
SMALL = frozenset("a an the this that these those has have had in on at of for and which who its our their".split())
# numbers as written
DASHES = "-\u2010-\u2015\u2043\u2212"
MONEY = "$\u00a2-\u00a5\u20a0-\u20bf"
RAISED_RE = re.compile("(?<=\\d)(?=[\u00b2\u00b3\u00b9\u00bc-\u00be\u2070-\u2089\u2150-\u215e])")      # 10\u2075 isn't 105
PLUS_MINUS_RE = re.compile(r"\+\s*/\s*[-\u2212\u2013]")
NOT_RE = re.compile("\u0338\\s*([=<>])")                        # \u2260 as some fonts have it
NOT = str.maketrans({"\u2260": "!=", "\u226e": "!<", "\u226f": "!>", "\u2270": "!\u2264", "\u2271": "!\u2265", "\u2044": "/"})
SOFT_MINUS_RE = re.compile(r"\u00ad(?=\s*[.\d])")             # a soft hyphen that a font has for its minus or its dash
MIDDLE_DOT_RE = re.compile(r"(?<![^\W\d_])[\u00b7\u2219\u22c5](?=\d)")     # 0\u00b735, as some journals print it
BARE_POINT_RE = re.compile(r"(?<![\w.)\]'\"\u2019\u201d%])\.(?=\d)")     # .35; not a footnote's mark
SIGN_RE = re.compile(rf"(\u00b1|[{DASHES}]+)(\s*)[{MONEY}]?\s*\Z")
JOINED_RE = re.compile(r"\d(?:([.,])|\s*(/)\s*)\Z")
MONEY_BEFORE_RE = re.compile(rf"([{MONEY}])\s*[{DASHES}\u00b1]?\s*\Z")
UNIT_RE = re.compile(rf"\s*([%\u2030]|[{MONEY}](?!\s*[{DASHES}]?\s*\.?\d))")
COMPARED_RE = re.compile("(!?[<>])\\s*=|!=|!?[<>\u2264\u2265\u2266\u2267\u2a7d\u2a7e]")
COMPARED = {"\u2264": "<=", "\u2266": "<=", "\u2a7d": "<=", "\u2265": ">=", "\u2267": ">=", "\u2a7e": ">="}


# -- the text of a paper (screen/text/<W>.txt) -------------------------------------------------------------------------

def paged(text: str, source: str) -> str:
    """pdftotext's output, whose pages end with a form feed, as readers get it: a line with the page's number before
    each page, and the PDF's SHA-256 first. A manuscript's line numbers are left out."""
    parts = text.split("\f")
    parts = parts[:-1] if len(parts) > 1 and not parts[-1].strip() else parts
    out = [f"{SOURCE}{source}"]
    for n, part in enumerate(parts, 1):
        lines = [f" {x}" if PAGE_RE.fullmatch(x.strip()) else x for x in unnumbered(part.split("\n"))]
        out += [f"=== page {n} ===", "\n".join(lines).rstrip() + "\n"]
    return "\n".join(out)


def unnumbered(lines: list[str]) -> list[str]:
    """A page's lines without a manuscript's line numbers: lines that are only a number, each one more (or five more)
    than the one before, LINE_NUMBERS of them or more, where a third or more have one line of text before the next. A
    table's numbers stay: its other cells stand between them, and a run of years is never taken for line numbers."""
    found = [(n, int(x)) for n, x in enumerate(lines) if re.fullmatch(r"\s*\d{1,5}\s*", x)]
    best: list[int] = []
    for step in (1, 5) if len(found) >= LINE_NUMBERS else ():
        run: dict[int, list[int]] = {}                                       # a number -> the lines that lead up to it
        for n, value in found:
            run[value] = [*run.get(value - step, []), n]
            best = max(best, run[value], key=len)
    between = ([x for x in lines[a + 1:b] if x.strip()] for a, b in zip(best, best[1:]))
    apart = sum(len(x) == 1 and len(re.findall(r"[^\W\d_]+", x[0])) >= PART_WORDS for x in between)
    years = all(re.fullmatch(r"(?:19|20)\d\d", lines[n].strip()) for n in best)
    drop = set(best) if len(best) >= LINE_NUMBERS and 3 * apart >= len(best) and not years else ()
    return [x for n, x in enumerate(lines) if n not in drop]


def pages(path: Path) -> list[str]:
    """The pages of a text that paged() made, in order."""
    out: list[list[str]] = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if PAGE_RE.fullmatch(line):
            out.append([])
        elif out:
            out[-1].append(line)
    return ["\n".join(lines) for lines in out]


def source(path: Path) -> str | None:
    """The SHA-256 of the PDF that a text was taken from; None when there is no such text."""
    try:
        with path.open(encoding="utf-8") as fh:
            line = fh.readline().rstrip("\n")
    except OSError:
        return None
    return line.removeprefix(SOURCE) if line.startswith(SOURCE) else None


# -- letters and digits ------------------------------------------------------------------------------------------------

class Read(NamedTuple):
    """A text as it is compared. `key` is its letters and digits, `flat` what they were taken from. The other lists
    run along its words and numbers: where each starts and ends in the key, and in `flat`."""
    key: str
    flat: str
    starts: list
    ends: list
    spans: list


@lru_cache(maxsize=1024)
def read(text: str) -> Read:
    text = unicodedata.normalize("NFKC", RAISED_RE.sub(" ", SOFT_MINUS_RE.sub("-", text)))
    text = NOT_RE.sub(r"!\1", PLUS_MINUS_RE.sub("\u00b1", text.translate(NOT)))            # before the accents go
    flat = unicodedata.normalize("NFKD", text.lower())
    flat = "".join(c for c in flat if not unicodedata.combining(c) and unicodedata.category(c) != "Cf")
    flat = BARE_POINT_RE.sub("0.", MIDDLE_DOT_RE.sub(".", LINE_HYPHEN_RE.sub("", flat.translate(PLAIN))))
    key, at, starts, ends, spans = [], 0, [], [], []
    for m in TOKEN_RE.finditer(flat):
        word = re.sub(r"[.,]", "", m.group())
        starts.append(at)
        at += len(word)
        ends.append(at)
        key.append(word)
        spans.append(m.span())
    return Read("".join(key), flat, starts, ends, spans)


def has(places: list, at: int) -> bool:
    """Whether a sorted list has a place."""
    n = bisect_left(places, at)
    return n < len(places) and places[n] == at


def find(part: str, page: Read):
    """Where a part is in a page's key."""
    at = page.key.find(part) if part else -1
    while at >= 0:
        yield at
        at = page.key.find(part, at + 1)


def words(text: str) -> list[str]:
    """A quote's words: what stands between spaces, with a letter or a digit in it."""
    return [w for w in WORD_RE.findall(text) if any(c.isalnum() for c in w)]


# -- numbers as written ------------------------------------------------------------------------------------------------

class Run(NamedTuple):
    """How a run of digits is written: its `sign` ("-", "\u00b1", "" or, when a dash could be one or not, None); the mark
    that joins it to the run before (".", ",", "/" or ""); whether it could be a group of thousands (the 350 of 1,350
    and 1 350); and its currency, when that comes first."""
    sign: str | None
    joined: str
    group: bool
    money: str


class Numbers(NamedTuple):
    """How a passage's numbers are written: `runs` of digits, by how many digits come before each; `units` (% or a
    currency), by how many digits come before them; `compared`, the comparisons; `after`, the comparison that comes next,
    with its number out of the passage."""
    digits: str
    runs: dict
    units: dict
    compared: list
    after: str


def numbers(text: str, start: int, end: int) -> Numbers:
    """The numbers of a passage, from `start` to `end` in `text`: what stands beside it is read for the first number's
    sign and the last one's unit."""
    runs, units, n, last = {}, {}, 0, None
    found = list(re.compile(r"\d+").finditer(text, start, end))
    for m in found:
        run, before = m.group(), text[max(0, m.start() - 12):m.start()]
        joined = (j[1] or j[2]) if (j := JOINED_RE.search(before)) else ""
        group = bool(last and len(run) == 3 and len(last.group()) <= 3 and last.group() != "0"
                     and re.fullmatch(r"[^\S\n]|,", text[last.end():m.start()]))
        money = MONEY_BEFORE_RE.search(before)
        runs[n] = Run(sign(before), "" if group and joined == "," else joined, group, money[1] if money else "")
        n, last = n + len(run), m
        if unit := UNIT_RE.match(text, m.end()):
            units[n] = unit[1]
    first = 0 if text[start:start + 1].isdigit() else start

    def mark(m: re.Match | None) -> str:
        return (f"{m[1]}=" if m[1] else COMPARED.get(m[0], m[0])) if m else ""
    after = COMPARED_RE.search(text, end)
    return Numbers("".join(m.group() for m in found), runs, units, [
        (len(re.findall(r"\d", text[start:m.start()])), mark(m)) for m in COMPARED_RE.finditer(text, first, end)],
        mark(after) or "=" * ("=" in text[end:]))


def sign(before: str) -> str | None:
    """A number's sign, from what stands before it: "-" or "\u00b1", "" for none, or None for a dash that could be one or
    not: with a space on each side between two numbers, or at the start of a line, where it could be a list's."""
    m = SIGN_RE.search(before)
    if not m:
        return ""
    dashes, gap, left = m[1], m[2], before[:m.start()]
    if dashes == "\u00b1":
        return dashes
    if re.search(r"[\w%]\Z", left):                                    # 1990-2010, but also -0.5\u2013\u22120.3
        return "" if len(dashes) == 1 else None if len(set(dashes)) == 1 else "-"
    if gap and (re.search(r"[\d%]\s+\Z|\n\s*\Z", left) or not left.strip()):
        return None
    return "-"


def same_numbers(a: Numbers, b: Numbers) -> bool:
    """Whether a quote (`a`) and a passage with the same digits have them in the same numbers, with the same signs, units
    and comparisons, the one that the quote stops after included."""
    if a.digits != b.digits or a.compared != b.compared or a.units != b.units or a.after not in ("", b.after):
        return False
    for n in a.runs.keys() | b.runs.keys():
        x, y = a.runs.get(n), b.runs.get(n)
        if x is None or y is None:                                    # 1,350 and 1350, but not 3.5 and 35, or 12 13
            if not (x or y).group or (x or y)[:2] != ("", ""):
                return False
        elif x.sign != y.sign and (None not in (x.sign, y.sign) or "\u00b1" in (x.sign, y.sign)) or x.money != y.money \
                or x.joined != y.joined and not {x.joined, y.joined} <= {",", ""}:
            return False
    return True


def passage(r: Read, at: int, to: int) -> tuple[str, int, int]:
    """What stands between two places of a key, with what is beside it up to the words before and after, and where it
    starts and ends in that."""
    n, last = bisect_left(r.starts, at), bisect_left(r.ends, to)
    start, since = r.spans[n][0], r.spans[n - 1][1] - 1 if n else 0
    end, until = r.spans[last][1], r.spans[last + 1][0] + 1 if last + 1 < len(r.spans) else len(r.flat)
    return r.flat[since:until], start - since, end - since


# -- the check ---------------------------------------------------------------------------------------------------------

def cut_word(page: Read, at: int | None = None, to: int | None = None) -> bool:
    """Whether a passage that starts at `at`, or one that ends at `to`, does so at a hyphen inside a word: the
    "experimental" of non-experimental."""
    start = None if at is None else page.spans[bisect_left(page.starts, at)][0]
    return bool(start and CUT_BEFORE_RE.search(page.flat, max(0, start - 2), start)
                or to is not None and CUT_AFTER_RE.match(page.flat, page.spans[bisect_left(page.ends, to)][1]))


def whole(q: Read, page: Read):
    """The places in a page's key where the quote is whole."""
    size, mine = len(q.key), None
    for at in find(q.key, page):
        if has(page.starts, at) and has(page.ends, at + size) and not cut_word(page, at, at + size):
            mine = mine or numbers(*passage(q, 0, size))
            if same_numbers(mine, numbers(*passage(page, at, at + size))):
                yield at


def over_break(q: Read, page: Read, after: Read):
    """The places in a page's key where the quote starts, when it runs from one page into the next, or from one column
    into the next with a footnote between. What stands between its parts can't be much of the paper's text
    (close_by()), and a negation beside the break is taken for one that the quote leaves out. A word may be broken at
    the break."""
    inner = [(m.start(), m.end()) for m in WORD_RE.finditer(q.flat) if any(c.isalnum() for c in m.group())]
    at = {span[0]: s for span, s in zip(q.spans, q.starts)}                 # a word's place in `flat` -> in the key
    heads = [next(at[p] for p in range(a, b) if p in at) for a, b in inner] + [len(q.key)]
    low, high = (heads[PART_WORDS], heads[-1 - PART_WORDS]) if len(inner) >= 2 * PART_WORDS else (1, 0)
    mine = numbers(*passage(q, 0, len(q.key)))

    def same(end: int, then: Read, at: int) -> bool:
        """Whether the numbers are the quote's, in the part that ends at `end` and the one from `at` in `then`."""
        (one, start, cut_at), (two, skip, stop) = passage(page, end - cut, end), passage(then, at, at + len(rest))
        return same_numbers(mine, numbers(f"{one[:cut_at]}\n{two[skip and 1:]}", start, cut_at + 1 + stop - bool(skip)))
    for cut in range(len(q.key) - 2, 1, -1):
        first, rest, inside = q.key[:cut], q.key[cut:], not has(q.ends, cut)
        most = LOOSE if low <= cut <= high else 0
        before = [s + cut for s in find(first, page)
                  if has(page.starts, s) and ends_part(page, s + cut, inside) and not cut_word(page, s)]
        for then in (after, page) if before else ():
            for s in find(rest, then):
                if has(then.ends, s + len(rest)) and starts_part(then, s) and not cut_word(then, to=s + len(rest)):
                    yield from (e - cut for e in before if close_by(page, e, then, s, most) and same(e, then, s))


def ends_part(page: Read, at: int, inside: bool) -> bool:
    """Whether a part can end a page at this place of its key: at a line's end; when it breaks a word, at a hyphen, or
    where pdftotext took the hyphen for one inside a line, and set the footnote's number against what is left."""
    n = bisect_left(page.ends, at)
    if n == len(page.ends) or page.ends[n] != at:
        return False
    last = n + 1 == len(page.spans)
    gap = page.flat[page.spans[n][1]:None if last else page.spans[n + 1][0]]
    if inside:
        return bool(re.match(r"[-\u2010]\s*(?:\n|$)", gap)) or not gap and not last         # "com1 See the appendix"
    return last or "\n" in gap and not NEGATION_RE.match(page.flat, page.spans[n + 1][0])


def starts_part(page: Read, at: int) -> bool:
    """Whether a part can start a page at this place of its key: at a line's start."""
    n = bisect_left(page.starts, at)
    if n == len(page.starts) or page.starts[n] != at:
        return False
    if not n:
        return True
    a, b = page.spans[n - 1]
    return "\n" in page.flat[b:page.spans[n][0]] and not NEGATION_RE.fullmatch(page.flat[a:b])


def close_by(page: Read, end: int, then: Read, start: int, most: int) -> bool:
    """Whether a part that ends at `end` in one page and a part that starts at `start` in the next can be one passage:
    no more than `most` words of text come after the first on its page, or before the second on its own. In one page,
    between two columns, what stands between them is a footnote: it starts with the note's mark, and an empty line
    ends it."""
    a, b = page.spans[bisect_left(page.ends, end)][1], then.spans[bisect_left(then.starts, start)][0]
    if then is not page:
        return loose(page.flat[a:], page) <= most and loose(then.flat[:b], then) <= most
    gap = page.flat[a:b]
    return end < start and bool(re.match(r"[-\u2010]?\s*[\d*\u2020\u2021\u00a7\u00b6]", gap)
                                and re.search(r"\n[ \t]*\n[\W_]*$", gap)) and loose(gap, page) <= most


def loose(text: str, page: Read) -> int:
    """The words of the paper's text in what stands beside a break, its tables, its footnotes and lines of fewer than
    five words left out. A footnote starts with a mark that stands against a word somewhere in the page, has up to
    NOTE_WORDS words and ends at an empty line after a full stop; a table starts with its caption and ends at an empty
    line."""
    marks = {"*", "\u2020", "\u2021", "\u00a7", "\u00b6"}
    for m in MARK_RE.finditer(page.flat):
        marks.update(re.findall(r"\d+", m[1]))
    count, left, table, ended = 0, 0, False, True        # `left`: the words that the footnote may still have
    for line in text.split("\n"):
        if not line.strip():
            table, left = False, 0 if ended else left
            continue
        n, m = sum(any(c.isalpha() for c in w) for w in line.split()), NOTE_START_RE.match(line)
        if m and m[1] in marks:
            marks.discard(m[1])
            table, left, ended = False, NOTE_WORDS, False
        elif ASIDE_RE.match(line):
            table, left = True, 0
        else:
            ended = bool(re.search(r"[.!?)\]\"\u201d]\s*$", line))
        if table:
            continue
        if left:
            left -= n
            count += max(0, -left)
            left = max(left, 0)
        elif n >= PART_WORDS + 2:
            count += n
    return count


def facts(text: str) -> tuple:
    """What a passage nearly alike has to share with the quote: its digits, its numbers in words, its negations."""
    said = ["not" if m not in ("no", "never", "nor", "neither", "without") else m for m in NEGATION_RE.findall(text)]
    return re.sub(r"\D", "", text), COUNT_RE.findall(text), said


def near(q: Read, page: Read, known) -> int | None:
    """Where the page has a passage nearly the quote's, in its key. The longest run of the quote's words that the page
    has places it; its two ends are then set where difflib finds the most alike. `known`: the paper's words."""
    best, low = (0, 0), 0
    for high in range(len(q.ends)):                         # the run that ends with each word, as long as it goes
        while low <= high and q.key[q.starts[low]:q.ends[high]] not in page.key:
            low += 1
        if low <= high:
            best = max(best, (q.starts[low], q.ends[high]), key=lambda r: r[1] - r[0])
    start, end = best
    if start == end:
        return None
    run, size = q.key[start:end], len(q.key)
    slack = round(size * (2 / NEAR - 2)) + 1                 # a longer passage is under NEAR however alike
    found, where = 0.0, (0, 0)
    for n, at in enumerate(find(run, page)):
        if n == PLACES:
            break
        stop = at + len(run)
        left = {s: alike(q.key[:start], page.key[s:at])
                for s in page.starts[bisect_left(page.starts, at - start - slack):bisect_right(page.starts, at)]}
        right = {e: alike(q.key[end:], page.key[stop:e])
                 for e in page.ends[bisect_left(page.ends, stop):bisect_right(page.ends, stop + size - end + slack)]}
        for s, a in left.items():
            for e, b in right.items():
                ratio = 2 * (a + len(run) + b) / (size + e - s)
                if ratio > found:
                    found, where = ratio, (s, e)
    if not found:
        return None
    s, e = where
    if cut_word(page, s, e) or SequenceMatcher(None, q.key, page.key[s:e], autojunk=False).ratio() < NEAR:
        return None
    text, start, end = passage(page, s, e)
    mine, said, its = numbers(*passage(q, 0, size)), facts(q.flat), text[start:end]
    for t in dict.fromkeys((its, NOTE_RE.sub(r"\1\2", its))):
        if facts(t) == said and same_numbers(mine, numbers(text[:start] + t + text[end:], start, start + len(t))) \
                and alike_words(tokens(q.flat), tokens(t), known):
            return s
    return None


def tokens(text: str) -> list[str]:
    """A text's words and numbers, as they are compared; didn't as did not, and a few as one word."""
    r = read(A_FEW_RE.sub(r"a\1", SHORT_NOT_RE.sub(lambda m: f"{FULL.get(m[1], m[1])} not", text)))
    return [r.key[a:b] for a, b in zip(r.starts, r.ends)]


def alike_words(mine: list[str], its: list[str], known) -> bool:
    """Whether a quote's words are the page's, in their order, but for misspellings, a small word left out, added or
    changed for one of its kind (the and a), and words written as one or as two. Its first and its last word are the
    page's too: what would stand beside "the" there is out of sight."""
    def ahead(places: set) -> set:
        """Those places in the page's words, and the ones that small words lead to from them."""
        out = set()
        for n in places:
            out.add(n)
            while n < len(its) and its[n] in SMALL:
                n += 1
                out.add(n)
        return out
    reach = [ahead({0})]                        # after each of the quote's words, where in the page's it can be
    for i, word in enumerate(mine, 1):
        then = set(reach[-1]) if word in SMALL and 1 < i < len(mine) else set()
        for n in reach[-1]:
            then.update([n + 1] if n < len(its) and slip(word, its[n], known) else [])
            then.update(m for m in (n + 2, n + 3) if m <= len(its) and "".join(its[n:m]) == word)
        for k in range(2, min(i, 3) + 1):
            then.update(n + 1 for n in reach[i - k] if n < len(its) and its[n] == "".join(mine[i - k:i]))
        reach.append(ahead(then))
    return len(its) in reach[-1]


def slip(a: str, b: str, known) -> bool:
    """Whether the quote's word `a` is the page's `b`, or a misspelling of it: one letter left out, added, changed or
    swapped with its neighbour, in a word of 5 letters or more, never the first one or a changed last one, when the
    paper has no such word. A plural's s may differ, and a small word be another of its kind."""
    if a == b or any(a in kind and b in kind for kind in KINDS):
        return True
    if not (a.isalpha() and b.isalpha()) or min(len(a), len(b)) < 4:
        return False
    if a + "s" == b or b + "s" == a:
        return True
    if min(len(a), len(b)) < 5 or a[0] != b[0] or a in known:
        return False
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    a, b = a[i:], b[i:]
    j = next((j for j, (x, y) in enumerate(zip(a[::-1], b[::-1])) if x != y), min(len(a), len(b)))
    a, b = a[:len(a) - j], b[:len(b) - j]
    return len(a) + len(b) == 1 or len(a) == len(b) == 1 and j > 0 or len(a) == 2 and a == b[::-1]


def alike(a: str, b: str) -> int:
    """How many characters two pieces share, in difflib's order."""
    if not a or not b:
        return 0
    return sum(block.size for block in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())


@lru_cache(maxsize=64)
def lists(pages: tuple[str, ...]) -> list[tuple]:
    """Where the paper's reference lists start and end: (page, place in its `flat`) of each heading "References" and of
    the heading that ends it, or the end of the paper. A running head repeats the first inside the list. A table after
    the list ends it, but not one that stands in it, with more of its entries below."""
    kinds = (("list", LIST_RE), ("end", LIST_END_RE), ("caption", CAPTION_RE), ("entry", ENTRY_RE))
    marks = sorted((n, m.start(), kind) for n, page in enumerate(pages) for kind, r in kinds
                   for m in r.finditer(read(page).flat))
    out, start = [], None
    for i, (n, at, kind) in enumerate(marks):
        if kind == "caption":
            below = [k for _, _, k in itertools.takewhile(lambda m: m[2] != "end", marks[i:])]
            kind = "" if below.count("entry") > 1 else "end"
        if kind == "list" and start is None:
            start = (n, at)
        elif kind == "end" and start is not None:
            out, start = [*out, (start, (n, at))], None
    return out + ([(start, (len(pages), 0))] if start else [])


def check(quote: str, page: int | None, pages: list[str]) -> tuple[str, int | None, str]:
    """(ok, page, near, unchecked or fail; the page the quote is on, or the one it names; a note, or "")."""
    q = read(quote) if len(quote) <= 10 * MAX_CHARS else None
    if q is None or len(q.key) > MAX_CHARS or not MIN_WORDS <= len(words(quote)) <= MAX_WORDS:
        return "fail", page, ""
    here = read(pages[page - 1]) if page and 1 <= page <= len(pages) else None

    def found(places, said: str, n: int) -> tuple[str, int, str] | None:
        """The verdict on the first of some places in page n that is in the text, or else in its reference list."""
        out, r = None, read(pages[n - 1])
        for at in places:
            spot = n - 1, r.spans[bisect_left(r.starts, at)][0]
            if not any(a <= spot < b for a, b in lists(tuple(pages))):
                return said, n, ""
            out = out or ("near", n, LISTED)
        return out
    if here:
        after = read(pages[page] if page < len(pages) else "")
        if out := found(whole(q, here), "ok", page) or found(over_break(q, here, after), "ok", page):
            return out
    for n in sorted(range(1, len(pages) + 1), key=lambda n: (abs(n - (page or 0)), n)):
        if n != page and (out := found(whole(q, read(pages[n - 1])), "page", n)):
            return out
    if here and not here.key or page is None and pages and not any(read(p).key for p in pages):
        return "unchecked", page, ""
    known = {w for p in pages for w in tokens(read(p).flat)} if here else ()
    at = near(q, here, known) if here else None
    return ("fail", page, "") if at is None else found([at], "near", page)
