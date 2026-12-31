"""The identity check (lit spec §6.2), shared by fetch, the find-copy ingest and the inbox: is this PDF the paper?
It reads pages 1-3 (pdftotext -layout), folded as lit_match folds titles (ligatures, accents and Unicode dashes too).

- Title words: words of 4 or more letters, stopwords and [bracketed] text removed. tm is the share of them found
  among the text's words (a word broken at a line-end hyphen is found too); `matched` is how many.
- am: whether the first author's surname is found as a whole word. Unknown (None) when there is no surname of 3 or
  more letters or the author is an institution; unknown counts as found. A version with no first author, or an
  institution as its first author (a court, the United States and a state count as institutions here: a case's
  record names them as its author), passes only with every title word, and is a `check` with fewer (lit 0.7.4: case
  names of court opinions share a party, or "United States", with many other cases); a surname under 3 letters (Li,
  Wu) keeps the old rule.

Outcomes, checked against every version of the paper (each record's title and first author), the best kept:
`scan` (a text layer under 200 characters); `doi` (the paper's DOI, or a version's, printed on page 1); `pass`
(tm >= 0.6 with am); `check` (tm >= 0.6 without am, however many title words match: kept for a person to
confirm, since a generic title's words, such as "Interrupted Time Series Analysis", are all in many papers on its
topic); `short` (fewer than 3 title words, so the title can't decide); `fail`. A citation standing in for a title
(an unverified paper's) isn't a title (lit spec §5.4): its words include the venue's, so it reaches `check` at most.
Only index records give DOIs and versions: a known.csv row's or an agent's DOI may be wrong."""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_match import DASH_RE, STOPWORDS, court_or_state, fold, institutional, surname  # noqa: E402
from lit_merge import NOT_INDEXED, is_notice  # noqa: E402

SCAN_CHARS = 200
TM_WITH_AUTHOR = 0.6
MIN_WORDS = 3
KEPT = ("doi", "pass", "check", "scan")
RANK = {"doi": 5, "pass": 4, "check": 3, "short": 2, "fail": 1, "scan": 0}
BRACKETED_RE = re.compile(r"\[[^\]]*\]")
WORD4_RE = re.compile(r"[^\W\d_]{4,}")
LINE_HYPHEN_RE = re.compile(r"(\w)-[ \t]*\r?\n\s*(\w)")


@dataclass(frozen=True)
class Version:
    title: str
    first_author: str = ""
    citation: bool = False              # the title is a citation standing in for one


@dataclass
class Paper:
    """What a PDF is checked against: the paper's versions and its DOIs (lower case)."""
    wid: str
    versions: list[Version]
    dois: list[str] = field(default_factory=list)

    @property
    def short(self) -> bool:
        return all(len(title_words(v.title)) < MIN_WORDS for v in self.versions)


@dataclass
class Text:
    """A PDF's pages 1-3, read once and scored against many papers (the inbox)."""
    chars: int
    page1: str
    folded: str
    words: set


@dataclass
class Score:
    scan: bool = False
    doi: bool = False
    matched: int = 0
    words: int = 0
    am: bool | None = None
    citation: bool = False
    strict: bool = False                # no first author, or an institution: unknown counts only with every title word

    @property
    def tm(self) -> float:
        return self.matched / self.words if self.words else 0.0

    @property
    def identity(self) -> str:
        if self.scan:
            return "scan"
        if self.doi:
            return "doi"
        if self.words < MIN_WORDS:
            return "short"
        if not self.citation and self.tm >= TM_WITH_AUTHOR and self.am is not False and \
                not (self.am is None and self.strict and self.matched < self.words):
            return "pass"
        return "check" if self.tm >= TM_WITH_AUTHOR else "fail"

    @property
    def kept(self) -> bool:
        return self.identity in KEPT

    def line(self) -> str:
        if self.scan:
            return "a scan (no text layer)"
        author = {True: "author found", False: "author not found", None: "author unknown"}[self.am]
        return (("DOI on page 1; " if self.doi else "")
                + f"title words {self.matched} of {self.words} ({self.tm:.2f}); {author}")


def title_words(title: str) -> set[str]:
    return {w for w in WORD4_RE.findall(fold(BRACKETED_RE.sub(" ", title or ""))) if w not in STOPWORDS}


def read(text: str) -> Text:
    """pdftotext's pages 1-3, read for scoring: page 1 lower-cased (for DOIs), the whole folded, and its words,
    also as joined across a line-end hyphen."""
    folded = fold(text)
    page1 = " ".join(DASH_RE.sub("-", text.split("\f", 1)[0]).lower().split())
    words = set(WORD4_RE.findall(folded)) | set(WORD4_RE.findall(fold(LINE_HYPHEN_RE.sub(r"\1\2", text))))
    return Text(chars=len("".join(text.split())), page1=page1, folded=folded, words=words)


def doi_on_page1(t: Text, dois: list[str]) -> bool:
    """A DOI as a whole on page 1: not part of a longer DOI (10.1/ab.1 isn't 10.1/ab.12); a sentence's period may
    follow it. Its dashes are folded as page 1's are (a -- is one -)."""
    folded = (DASH_RE.sub("-", d.lower()) for d in dois if d)
    return any(re.search(rf"(?<![\w.]){re.escape(d)}(?![\w-]|[./]\w)", t.page1) for d in folded)


def no_person(first_author: str) -> bool:
    """A version with no first author, or an institution as its first author (lit 0.7.4; a court, the United States
    and a state count as institutions here: lit_match.court_or_state): its unknown author counts as found only with
    every title word."""
    return not first_author.strip() or institutional(first_author) or court_or_state(first_author)


def author_found(t: Text, first_author: str) -> bool | None:
    if no_person(first_author):
        return None
    names = {n for n in (surname(first_author), surname(first_author, umlauts=True)) if len(re.sub(r"\W", "", n)) >= 3}
    if not names:
        return None
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", t.folded) for n in names)


def score(t: Text, paper: Paper) -> Score:
    """The best version's score: scan first, then the DOI, then the title words and the author."""
    if t.chars < SCAN_CHARS:
        return Score(scan=True)
    doi = doi_on_page1(t, paper.dois)
    best = None
    for v in paper.versions or [Version("")]:
        want = title_words(v.title)
        s = Score(doi=doi, matched=len(want & t.words), words=len(want), am=author_found(t, v.first_author),
                  citation=v.citation, strict=no_person(v.first_author))
        if best is None or (RANK[s.identity], s.tm, s.matched, s.am is not False) > \
                (RANK[best.identity], best.tm, best.matched, best.am is not False):
            best = s
    return best


def paper_of(wid: str, works: dict, records: dict) -> Paper:
    """A paper's versions and DOIs from works.csv and its records: the merged title and first author, then each index
    record's (not a notice's). DOIs come from index records only."""
    row = works[wid]
    recs = [records[r] for r in row["records"].split() if r in records]
    index = [r for r in recs if r["source"] not in NOT_INDEXED and not is_notice(r)]
    versions = [Version(row["title"], row["authors"].split("; ")[0] if row["authors"] else "",
                        citation=row["title_source"].endswith(" citation"))]
    for r in index:
        authors = r["fields"].get("authors") or [""]
        versions.append(Version(r["fields"].get("title") or "", str(authors[0])))
    dois = [str(d).lower() for r in index for d in (r["fields"].get("doi"), *(r["fields"].get("version_dois") or []))
            if d]
    return Paper(wid, [v for v in dict.fromkeys(versions) if v.title], list(dict.fromkeys(dois)))
