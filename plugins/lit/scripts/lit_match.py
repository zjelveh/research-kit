"""lit's matching rules (lit spec §5.3, §5.4, §7): folding, titles, names and judge(), shared by the kit's reference
lookup (lit_lookup.py), verify, merge and ingest, so there is one set of rules; lit's additions follow at the end.

Adapted from Research Desk's servers/reference_lookup/server.py (github.com/najikay/claude-research-skills,
commit 38a618d), Copyright 2026 Naji Kayal, licensed under the Apache License 2.0
(plugins/lit/licenses/research-desk/LICENSE; its NOTICE is beside it), by way of the kit's bib_lookup.py, whose
docstring (now lit_lookup.py's) lists the changes.
"""
from __future__ import annotations

import difflib
import html
import re
import unicodedata
import urllib.parse

SUBTITLE = "subtitle differs"
INSTITUTIONAL = "institutional author, not compared"
EDITORS = "editors only, not compared"
PERSON_SURNAMES = {"banks", "board", "nation", "nations", "center", "office"}  # institution words that are surnames
INSTITUTION_RE = re.compile(r"\b(?:bureau[sx]?|departments?|offices?|agency|agencies|institutes?|cent(?:er|re)s?|"
                            r"councils?|commissions?|organi[sz]ations?|associations?|ministry|ministries|"
                            r"foundations?|boards?|surveys?|census|statistics?|services?|administrations?|banks?|"
                            r"collaborators?|collaborations?|groups?|consortium|consortia|corporations?|nations?|"
                            r"academy|academies|projects?|networks?)\b")
PLACEHOLDER_AUTHORS = {"editor", "editors", "the editor", "the editors", "anonymous", "anon", "unknown",
                       "unknown author", "no author", "no authors", "none", "n a", "na", "various",
                       "various authors", "et al"}  # record author names that name no one


# -- text ---------------------------------------------------------------------------------------------------------
ACCENTS = {'"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
           "c": "\u0327", "v": "\u030c", "u": "\u0306", "H": "\u030b", "r": "\u030a", "k": "\u0328"}
SYMBOL_ACCENT_RE = re.compile(r"""\\(["'`^~=.])\s*(?:\{\s*(\\i|[A-Za-z])\s*\}|(\\i|[A-Za-z]))""")
LETTER_ACCENT_RE = re.compile(r"\\([cvuHrk])(?:\s*\{\s*(\\i|[A-Za-z])\s*\}|\s+(\\i|[A-Za-z]))")
LETTERS = {"ss": "ß", "o": "ø", "O": "Ø", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "l": "ł", "L": "Ł",
           "aa": "å", "AA": "Å", "i": "i", "j": "j"}
LETTER_RE = re.compile(r"\\(ss|ae|AE|oe|OE|aa|AA|o|O|l|L|i|j)(?![A-Za-z])\s*")
PLAIN = str.maketrans({"ß": "ss", "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ł": "l",
                       "Ł": "L", "đ": "d", "Đ": "D", "ı": "i", "þ": "th"})
UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
DASH_RE = re.compile("[\u2010-\u2015\u2212]|-{2,}")
APOSTROPHE_RE = re.compile("[\u2018\u2019\u02bc`]")


def _accent(m: re.Match) -> str:
    letter = m.group(2) or m.group(3)
    return ("i" if letter == "\\i" else letter) + ACCENTS[m.group(1)]


def delatex(t: str) -> str:
    """LaTeX to plain text: accents ({\\"u}, \\'e, \\c{c}) and letters ({\\ss}, \\o) to characters, escaped
    specials kept, other commands (\\emph, \\textit) dropped with their argument kept, braces and $ removed."""
    out = SYMBOL_ACCENT_RE.sub(_accent, t)
    out = LETTER_ACCENT_RE.sub(_accent, out)
    out = LETTER_RE.sub(lambda m: LETTERS[m.group(1)], out)
    out = re.sub(r"\\([&%$#_{}])", r"\1", out)
    out = re.sub(r"\\\\|~", " ", out)
    out = re.sub(r"\\[A-Za-z]+\*?\s*", "", out)
    return unicodedata.normalize("NFC", re.sub(r"[{}$]", "", out))


def fold(t: str, umlauts: bool = False) -> str:
    """Folded for comparison (spec §3.3): accents removed (with `umlauts`, ä, ö and ü spelled ae, oe and ue
    first), every dash to -, every apostrophe to ', & (and LaTeX's \\&) to 'and', lower case, whitespace (line
    breaks too) collapsed."""
    t = delatex(t)
    t = unicodedata.normalize("NFKD", t.translate(UMLAUTS) if umlauts else t)
    t = "".join(c for c in t if not unicodedata.combining(c)).translate(PLAIN)
    t = APOSTROPHE_RE.sub("'", DASH_RE.sub("-", t)).replace("&", " and ")
    return " ".join(t.lower().split())


def _words(t: str) -> list[str]:
    return [w for w in re.sub(r"[^\w ]+", " ", fold(t)).replace("_", " ").split() if len(w) > 1]


def title_similarity(a: str, b: str) -> float:
    """Token overlap of two titles in [0, 1]; letters-only similarity rescues hyphen and spelling variants."""
    la, lb = _words(a), _words(b)
    ta, tb = set(la), set(lb)
    if not ta or not tb:
        return 0.0
    joined = difflib.SequenceMatcher(None, "".join(la), "".join(lb), autojunk=False).ratio()
    return max(len(ta & tb) / len(ta | tb), joined if joined >= 0.9 else 0.0)


MAIN_CUT_RE = re.compile(r":|\?| - |\.(?=\s|$)")
ABBREVIATIONS = {"inc", "ltd", "corp", "dept", "univ", "etc", "vol", "eds", "fig", "nos", "est"}


def main_title(t: str) -> str:
    """The title up to its first :, ?, ' - ' or a period that ends a sentence: not the period of a short
    abbreviation (vs., St., U.S.)."""
    f = fold(t)
    for m in MAIN_CUT_RE.finditer(f):
        if m.group() == ".":
            word = re.search(r"[\w']*$", f[:m.start()]).group()
            if len(word) < 3 or word in ABBREVIATIONS or f[:m.start() - len(word)].endswith("."):
                continue
        return f[:m.start()]
    return f


def titles_agree(a: str, b: str, by_identifier: bool = False) -> tuple[bool, str | None]:
    """(agree, note): similar titles; or similar main titles (of three words or more, unless the record was
    reached through the entry's DOI or arXiv id), or one title's words a prefix of the other's with at least
    three words (a dropped subtitle), noted."""
    if title_similarity(a, b) >= 0.9:
        return True, None
    ma, mb = main_title(a), main_title(b)
    long_enough = by_identifier or min(len(_words(ma)), len(_words(mb))) >= 3
    if (ma, mb) != (fold(a), fold(b)) and long_enough and title_similarity(ma, mb) >= 0.9:
        return True, SUBTITLE
    short, long_ = sorted((_words(a), _words(b)), key=len)
    if len(short) >= 3 and len(long_) > len(short) and long_[:len(short)] == short:
        return True, SUBTITLE
    return False, None


def year_of(v) -> int | None:
    """The four-digit year in 2021, '2021', '2021-05' or '2021/22' (None when none)."""
    m = re.search(r"(?<!\d)(1[6-9]\d\d|20\d\d)(?!\d)", str(v or ""))
    return int(m.group(1)) if m else None


def split_names(raw: str) -> list[str]:
    """A BibTeX name list split at ' and ' (any case) outside braces, after collapsing whitespace, so a field
    wrapped mid-name stays one name."""
    s = " ".join(raw.split())
    low, out, depth, start, i = s.lower(), [], 0, 0, 0
    while i < len(s):
        c = s[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and low.startswith(" and ", i):
            out.append(s[start:i])
            i = start = i + 5
            continue
        i += 1
    out.append(s[start:])
    names: list[str] = []
    for n in (n.strip() for n in out if n.strip()):
        prev = names[-1] if names else None
        if prev is not None and not any(_braced(x) or _comma_person(x) for x in (prev, n)) and \
                (_institution_piece(prev) or _institution_piece(n)):
            names[-1] = f"{prev} and {n}"        # Centers for Disease Control and Prevention: one name
        else:
            names.append(n)
    return names


def _braced(name: str) -> bool:
    return name.startswith("{") and _balanced(name, 0) == len(name)


def _institution_words(f: str) -> list[str]:
    return [m.group() for m in INSTITUTION_RE.finditer(f)]


def _plain_words(f: str) -> list[str]:
    return [w for w in f.split() if len(w.strip(".,")) > 1]          # initials not counted


def _person(name: str) -> bool:
    """A person's name although it holds an institution word that is also a surname (PERSON_SURNAMES):
    'Banks, James' ('Last, First' whose institution words are all such surnames, in the surname), or 'James
    Banks' (two words, no comma, the last such a surname; not nation or nations: United Nations). A name with no
    institution word written 'Last, First' is a person too."""
    f = fold(name)
    words = _institution_words(f)
    if f.count(",") == 1 and len(f.split()) <= 4:
        surname = f.split(",")[0].split()
        return all(w in PERSON_SURNAMES and w in surname for w in words)
    plain = _plain_words(f)
    return "," not in f and len(plain) == 2 and words == [plain[-1]] and \
        plain[-1] in PERSON_SURNAMES - {"nation", "nations"}


def _comma_person(name: str) -> bool:
    f = fold(name)
    return f.count(",") == 1 and len(f.split()) <= 4 and _person(name)


def _institution_piece(name: str) -> bool:
    return bool(_institution_words(fold(name))) and not _person(name)


SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "md"}


def name_words(name: str) -> set[str]:
    return {w for n in (fold(name), fold(name, umlauts=True)) for w in re.split(r"[\s\-.,]+", n) if w}


def author_agrees(name: str, record_names: list[str]) -> bool:
    """Whether the entry's first author is among the record's authors (spec §3.3). 'Last, First': any word of the
    surname (two letters or more, split at spaces and hyphens) is a word of a record author's name. A name with
    no comma: any word but the first (two letters or more); the first word only when it is the last word of a
    record author's name (family name first: 'Zhang Wei' and 'W. Zhang'). ä, ö and ü also match ae, oe and ue."""
    theirs = set().union(*(name_words(a) for a in record_names))
    lasts = {v.split()[-1].strip(".") for a in record_names for v in (fold(a), fold(a, umlauts=True)) if v.split()}
    for n in dict.fromkeys((fold(name), fold(name, umlauts=True))):
        if "," in n:
            words = [w for w in re.split(r"[\s\-.]+", n.split(",")[0]) if w]
            if any(w in theirs for w in [w for w in words if len(w) >= 2] or words):
                return True
            continue
        tokens = [t for t in n.split() if t.strip(".") not in SUFFIXES]
        rest = [w for t in tokens[1:] for w in re.split(r"[\-.]+", t) if len(w) >= 2]
        if any(w in theirs for w in rest) or (tokens and tokens[0].strip(".") in lasts):
            return True
    return False


def institutional(raw_first: str) -> bool:
    """A braced whole name ({Pew Research}); a name with a word such as Bureau, Council or Nations, unless it is
    a person's (_person: 'Banks, James', 'James Banks'), so an export's 'Organization, World Health' is one;
    or a name of four or more words (initials not counted) with no comma."""
    raw = raw_first.strip()
    if _braced(raw):
        return True
    f = fold(raw)
    if _institution_words(f):
        return not _person(raw)
    return "," not in f and len(_plain_words(f)) >= 4


US_STATES = {"alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware",
             "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
             "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana",
             "nebraska", "nevada", "new hampshire", "new jersey", "new mexico", "new york", "north carolina",
             "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina",
             "south dakota", "tennessee", "texas", "utah", "vermont", "virginia", "washington", "west virginia",
             "wisconsin", "wyoming"}
STATE_OF_RE = re.compile(r"^(?:the )?(?:people of )?(?:the )?(?:(?:state|commonwealth) of )?")


def court_or_state(name: str) -> bool:
    """A court, the United States or a US state, as a case's record names its author (lit 0.7.4, lit spec §6.2, from
    a project's report): a name with the word court; one with "united states", or that is U.S. or USA; a state's name
    alone, or after "state of", "commonwealth of" or "people of the state of". Such a name, printed on many cases'
    first pages, counts as an institution where lit asks for a person (the identity check's stricter rule, the
    collection's surnames). A person whose surname is Court counts as a court too: the safe side."""
    f = " ".join(re.sub(r"[^\w ]+", " ", fold(name or "")).split())
    if not f:
        return False
    if re.search(r"\bcourts?\b", f) or re.search(r"\bunited states\b", f) or f in ("us", "u s", "usa", "u s a"):
        return True
    return STATE_OF_RE.sub("", f) in US_STATES


# -- records and verdicts ------------------------------------------------------------------------------------------
def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _text(v) -> str:
    return v if isinstance(v, str) else "" if v is None else str(v)


def placeholder(name: str) -> bool:
    """A record author's name that names no one: Editors, The Editors, [Anonymous], Unknown, No author."""
    return " ".join(re.sub(r"[^\w ]+", " ", fold(name)).split()) in PLACEHOLDER_AUTHORS


def record_of(work: dict) -> dict:
    """The record's title (its HTML markup, such as <scp> or &amp;, removed), authors (from authorships; a
    placeholder such as 'Editors,' left out), year, venue (from primary_location), DOI and URL. A field of an
    unexpected shape reads as empty."""
    loc = _dict(work.get("primary_location"))
    authorships = work.get("authorships") if isinstance(work.get("authorships"), list) else []
    title = _text(work.get("title") or work.get("display_name"))
    return {"title": " ".join(html.unescape(re.sub(r"<[^>]+>", "", title)).split()),
            "authors": [n for n in (_text(_dict(_dict(a).get("author")).get("display_name")) for a in authorships)
                        if n.strip() and not placeholder(n)],
            "year": year_of(work.get("publication_year")),
            "venue": _text(_dict(loc.get("source")).get("display_name")) or None,
            "doi": re.sub(r"^https?://(dx\.)?doi\.org/", "", _text(work.get("doi"))) or None,
            "url": _text(loc.get("landing_page_url") or work.get("id")) or None}


def judge(ref: dict, work: dict, how: str) -> dict | None:
    """Compare an entry with one record (spec §3.3). None when the titles are unrelated; verdict 'another work'
    when a record reached through the entry's DOI or arXiv id has another title and another first author or a
    year off by more than one (the same work under another title is `partial`)."""
    rec = record_of(work)
    ident = {"doi": "DOI", "arxiv": "arXiv id"}.get(how)
    out = {"by": how, "record": rec, "reasons": [], "notes": [], "score": 0.0}
    if not ref.get("title"):
        return {**out, "verdict": "partial", "notes": ["the entry has no title"]} if ident else None
    agree, title_note = titles_agree(ref["title"], rec["title"], by_identifier=bool(ident))
    out["score"] = title_similarity(ref["title"], rec["title"])
    out["title_agrees"] = agree
    year, rec_year = ref.get("year"), rec["year"]
    year_ok = None if not (year and rec_year) else abs(year - rec_year) <= 1
    names = ref.get("authors") or []
    if not names:
        author, author_note = None, "the entry has no authors"
    elif ref.get("editors_only"):
        author, author_note = None, EDITORS
    elif institutional(ref.get("first_author") or names[0]):
        author, author_note = None, INSTITUTIONAL
    elif not any(rec["authors"]):
        author, author_note = None, "the record lists no authors, not compared"
    else:
        author, author_note = author_agrees(names[0], rec["authors"]), None
    if not agree:
        if not ident:
            return None
        if author is False or year_ok is False:        # another author, or another year: another work
            return {**out, "verdict": "another work"}
        return {**out, "verdict": "partial", "notes": [f"the {ident}'s record has another title: “{rec['title']}”"]}
    if not ident and author is False and year_ok is False:
        return None                                # a search's namesake: another work by another author
    if title_note:
        out["notes"].append(title_note)
    same_work = bool(ident) and year_ok is not False   # the identifier's record, its title and year agreeing
    if author is False and same_work:
        out["notes"].append(f"the record lists other authors: {', '.join(rec['authors'][:2])}")
    elif author is False:
        out["reasons"].append(f"first author “{names[0]}” is not among the record's authors")
    if year_ok is False:
        out["notes"].append("year differs: check which version is cited")
    if author_note:
        out["notes"].append(author_note)
    partial = year_ok is False or not names or (author is False and same_work)
    out["verdict"] = "mismatch" if out["reasons"] else "partial" if partial else "verified"
    return out


RANK = {"verified": 3, "partial": 2, "mismatch": 1}


def _balanced(text: str, start: int) -> int:
    """Index just past the brace block that opens at text[start] == '{', or -1."""
    depth, i = 0, start
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def _venue_key(s: str) -> str:
    return " ".join(w for w in re.sub(r"[^\w ]+", " ", fold(s).replace("&", " and ")).split() if w != "the")


# -- lit's additions (lit spec §5.2-§5.4) ---------------------------------------------------------------------------
STOPWORDS = frozenset("""a about after against all also among an and are as at be been before between both but by can
could did do does during each effect effects evidence for from had has have how in into is it its more new not of on
or our over than that the their them these this those through to under use using was we were what when which while
who why will with within without""".split())
WORD_RE = re.compile(r"[^\W\d_]{3,}")
CITATION_YEAR_RE = re.compile(r"(?<!\d)(1[6-9]\d\d|20\d\d)(?!\d)")


def words(text: str) -> list[str]:
    """Folded words of three or more letters, in order."""
    return WORD_RE.findall(fold(text or ""))


def title_words(title: str) -> set[str]:
    """A title's words for comparing titles: three or more letters, stopwords removed."""
    return {w for w in words(title) if w not in STOPWORDS}


def norm_title(title: str) -> str:
    """A title folded, its punctuation dropped and its spaces collapsed: what the same-title rule compares."""
    return " ".join(re.sub(r"[^\w\s]", " ", fold(title or "")).replace("_", " ").split())


def surname(name: str, umlauts: bool = False) -> str:
    """The folded surname of 'Last, First' (before the comma) or 'First Last' (the last word, suffixes dropped); with
    `umlauts`, ä, ö and ü spelled ae, oe and ue."""
    f = fold(name or "", umlauts)
    if "," in f:
        return f.split(",")[0].strip(" .")
    tokens = [t for t in f.split() if t.strip(".") not in SUFFIXES]
    return tokens[-1].strip(" .") if tokens else ""


def citation_verdict(citation: str, fields: dict) -> tuple[str, list[str]] | None:
    """The citation rule, for a row with a citation but no parsed title (lit spec §5.3). At least 80% of the candidate's
    title words (three or more letters, stopwords dropped: a citation holds "the" and "and" anyway) appear in the
    citation; its first author's surname appears; its year is within one of a year in the citation. All three:
    verified. The title words and one other: partial. The title words alone: mismatch. Fewer title words: None. A
    title of fewer than 3 such words is `partial` at most: a short, generic title is in too many citations (lit spec
    §1). Returns (verdict, what differs)."""
    cite = fold(citation or "")
    share, n = title_in_citation(citation, fields.get("title"))
    if share < 0.8:
        return None
    authors = fields.get("authors") or []
    sur = surname(authors[0]) if authors else ""
    author_ok = bool(sur) and re.search(rf"(?<!\w){re.escape(sur)}(?!\w)", cite) is not None
    year = fields.get("year")
    year_ok = bool(year) and any(abs(int(y) - int(year)) <= 1 for y in CITATION_YEAR_RE.findall(cite))
    differs = ([] if author_ok else [f"first author {authors[0] if authors else '(none)'}"]) + \
        ([] if year_ok else [f"year {year or '(none)'}"])
    verdict = "verified" if author_ok and year_ok else "partial" if author_ok or year_ok else "mismatch"
    if verdict == "verified" and n < 3:
        verdict, differs = "partial", differs + ["a title of fewer than 3 words"]
    return verdict, differs


def title_in_citation(citation: str, title: str) -> tuple[float, int]:
    """(the share of the title's words found in the citation, how many title words): words of three or more letters,
    stopwords dropped (a citation holds "the" and "and" anyway). (0.0, 0) for a title of no such words."""
    have = set(WORD_RE.findall(fold(citation or "")))
    want = title_words(title or "")
    return (sum(w in have for w in want) / len(want) if want else 0.0), len(want)


def as_work(fields: dict) -> dict:
    """A record's fields in the shape of an OpenAlex work, as judge() and record_of() read it."""
    return {"id": fields.get("openalex") or fields.get("url"), "title": fields.get("title"),
            "publication_year": fields.get("year"),
            "doi": f"https://doi.org/{fields['doi']}" if fields.get("doi") else None,
            "authorships": [{"author": {"display_name": a}} for a in fields.get("authors") or []],
            "primary_location": {"source": {"display_name": fields["venue"]} if fields.get("venue") else None,
                                 "landing_page_url": fields.get("url")}}


def clean_abstract(text) -> str | None:
    """Tags and entities removed, a leading "Abstract" dropped; kept only at 80 characters or more (lit spec §5.4)."""
    if not isinstance(text, str):
        return None
    t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())
    t = re.sub(r"^abstract\b[\s:.\-–—]*", "", t, flags=re.I)
    return t if len(t) >= 80 else None


def inverted_to_text(index) -> str:
    """OpenAlex's abstract_inverted_index ({word: [positions]}) as text."""
    if not isinstance(index, dict):
        return ""
    placed = sorted((p, w) for w, ps in index.items() if isinstance(ps, list) for p in ps if isinstance(p, int))
    return " ".join(w for _, w in placed)


# -- a DOI answered with another DOI (lit spec §5.3, §7.1): one rule for verify and the lookup -----------------------
ARXIV_DOI = "10.48550/arxiv."
DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:www\.|dx\.)?doi\.org/|doi\.org/|doi:)", re.I)


def norm_doi(doi) -> str:
    """A DOI as answers() compares it: a https://(www.|dx.)doi.org/, doi.org/ or doi: prefix stripped, percent-encoding
    unquoted, lower case. One function for both sides."""
    return urllib.parse.unquote(DOI_PREFIX_RE.sub("", str(doi or "").strip()).strip()).strip().lower()


def arxiv_key(raw) -> str:
    """An arXiv id as the same-paper rule compares it: lower case, without `arXiv:` or a version (v2); an old-style
    id keeps its slash (hep-th/9901001)."""
    return re.sub(r"v\d+$", "", str(raw or "").strip().lower().removeprefix("arxiv:"))


def answers(fields: dict, doi: str) -> bool:
    """Whether a record's fields answer for this DOI, both sides normalised (norm_doi): its own DOI, one of its
    version DOIs, or, for an arXiv DOI (10.48550/arxiv.<id>), its arXiv id. OpenAlex can merge a work with another
    (a book with a review of it) and answer one's DOI with the other's record; it answers a preprint's arXiv DOI with
    its published version, and Crossref holds no arXiv DOIs to check that against. A caller judges a record without
    a DOI as before."""
    want = norm_doi(doi)
    if not want:
        return False
    if want in {norm_doi(d) for d in [fields.get("doi"), *(fields.get("version_dois") or [])] if d}:
        return True
    return want.startswith(ARXIV_DOI) and bool(fields.get("arxiv")) and \
        arxiv_key(fields["arxiv"]) == arxiv_key(want.removeprefix(ARXIV_DOI))
