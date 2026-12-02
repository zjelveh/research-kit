#!/usr/bin/env python3
"""Look up the .bib entries a manuscript cites in OpenAlex and arXiv, for `check_bib.py --lookup` (references
spec §3). It reports; it never edits a .bib. `verified` means an index agrees on the title, the first author and
the year, not that the source was retrieved and read.

Adapted from Research Desk's servers/reference_lookup/server.py (github.com/najikay/claude-research-skills,
commit 38a618d), Copyright 2026 Naji Kayal, licensed under the Apache License 2.0
(plugins/kit/licenses/research-desk/LICENSE; its NOTICE is beside it). Changes for the kit:
- removed: the MCP layer, the search and citation-neighbour tools, the 60-entry cap and the 150-second deadline;
- added: the folding and matching rules (subtitles, Unicode dashes and apostrophes, HTML in record titles, name
  order and spelling, wrapped author fields, institutional authors and editors, a year gap as `partial`, a
  search's namesake, a wrong DOI that the title search hides); DOIs and arXiv ids read from URLs and from
  journal/note/eprinttype; biblatex date/journaltitle and crossref; @type(...) entries; the `not confirmed`
  verdict and the split by type, venue and forthcoming; the venue source lookup; the retry policy; the cache;
  the kit's user agent; OPENALEX_API_KEY and KIT_NO_NETWORK.

Nothing from the draft is sent: only an entry's DOI, arXiv id, title and year, and a cited venue's name.
"""
from __future__ import annotations

import contextlib
import difflib
import hashlib
import html
import http.client
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import PLUGIN_ROOT, _env_dir  # noqa: E402

OPENALEX_HOST, ARXIV_HOST = "api.openalex.org", "export.arxiv.org"
OPENALEX = f"https://{OPENALEX_HOST}/works"
SOURCES = f"https://{OPENALEX_HOST}/sources"
ARXIV = f"https://{ARXIV_HOST}/api/query"
FIELDS = "id,title,doi,publication_year,authorships,primary_location"
SOURCE_FIELDS = "id,display_name,abbreviated_title,alternate_titles,type"
SOURCE_TYPES = {"journal", "conference"}  # a source of another type (a newspaper is "other") is not a known venue
PAUSE_S = {OPENALEX_HOST: 0.25, ARXIV_HOST: 3.0}  # OpenAlex's polite spacing; arXiv asks for one call per 3 s
REQUEST_TIMEOUT_S = 10
BACKOFF_S = (2.0, 5.0)        # the waits before the two retries of a 429 or 5xx (a network error: the first, once)
FAILS_DOWN = 2                # failed requests in a row after which a host isn't asked again in the run
BUDGET_FREE = "OpenAlex's free daily budget for this network is used up (it resets at midnight UTC)"
BUDGET_KEY = "OpenAlex's daily budget for OPENALEX_API_KEY is used up (it resets at midnight UTC)"
KEY_HELP = "https://help.openalex.org/api/authentication/"
RULES_VERSION = 4             # raise whenever judge() or the verdicts change: older cache files are then ignored
KEEP_DAYS = {"verified": 180, "partial": 180, "mismatch": 180, "not found": 14, "not confirmed": 14,
             "known": 180, "unknown": 14,        # a venue's source lookup
             "covered": 180, "uncovered": 14}    # a venue's works with a DOI in a year: some, or none
INDEXED_TYPES = {"article", "inproceedings", "conference"}
MISSES = ("not found", "not confirmed")
ORDER = ("mismatch", "not found", "not confirmed", "partial", "unchecked", "not looked up")
SUBTITLE = "subtitle differs"
INSTITUTIONAL = "institutional author, not compared"
EDITORS = "editors only, not compared"
PERSON_SURNAMES = {"banks", "board", "nation", "nations", "center", "office"}  # institution words that are surnames
INSTITUTION_RE = re.compile(r"\b(?:bureau[sx]?|departments?|offices?|agency|agencies|institutes?|cent(?:er|re)s?|"
                            r"councils?|commissions?|organi[sz]ations?|associations?|ministry|ministries|"
                            r"foundations?|boards?|surveys?|census|statistics?|services?|administrations?|banks?|"
                            r"collaborators?|collaborations?|groups?|consortium|consortia|corporations?|nations?|"
                            r"academy|academies|projects?|networks?)\b")
PRIVATE_RE = re.compile(r"\b(mimeo\w*|manuscript|draft|in ?preparation|in ?progress|under ?review|submitted|unpublished|"
                        r"revise and resubmit|r\s*&\s*r|preliminary|do not (?:cite|circulate))(?!\w)", re.I)
PRIVATE_FIELDS = ("note", "howpublished", "type", "journal", "journaltitle", "pubstate", "addendum", "annotation")
FORTHCOMING_RE = re.compile(r"\b(forthcoming|in\s*press|accepted)\b", re.I)
FORTHCOMING_FIELDS = ("year", "note", "pubstate")
NS = {"a": "http://www.w3.org/2005/Atom"}
UNREAD = "unread"             # a venue whose source answer couldn't be read
PART = "part"                 # a venue OpenAlex knows but covers only in part (no works with a DOI that year)
PLACEHOLDER_AUTHORS = {"editor", "editors", "the editor", "the editors", "anonymous", "anon", "unknown",
                       "unknown author", "no author", "no authors", "none", "n a", "na", "various",
                       "various authors", "et al"}  # record author names that name no one


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def user_agent() -> str:
    """research-kit-check-bib/<kit version>: no address, name or URL (spec §3.6)."""
    try:
        version = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        version = "unknown"
    return f"research-kit-check-bib/{version}"


def cache_dir() -> Path:
    """KIT_CACHE_DIR, else $XDG_CACHE_HOME/research-kit, else ~/.cache/research-kit; then bib_lookup/."""
    return _env_dir("KIT_CACHE_DIR", "XDG_CACHE_HOME", Path.home() / ".cache") / "bib_lookup"


# -- HTTP (replaced in tests) -------------------------------------------------------------------------------------
def fetch(url: str, params: dict[str, str], headers: dict[str, str]) -> tuple[int, str]:
    """One GET -> (status, body). A network error is (0, message); it never raises. Refused under KIT_NO_NETWORK."""
    if os.environ.get("KIT_NO_NETWORK"):
        return 0, "KIT_NO_NETWORK is set"
    full = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    try:
        req = urllib.request.Request(full, headers=headers)
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as r:  # noqa: S310 - https to two known hosts
            return r.status, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as e:
        return 0, f"{type(e).__name__}: {e}"[:160]


def doi_path(doi: str) -> str:
    """A DOI as it goes into the OpenAlex URL: spaces removed, reserved characters escaped."""
    return urllib.parse.quote(doi.replace(" ", ""), safe="/")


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


def _rank(v: dict) -> tuple:
    return RANK[v["verdict"]], -len(v["notes"]), v["score"]


def parse_arxiv(xml: str) -> list[dict]:
    """An arXiv Atom feed as OpenAlex-shaped works."""
    try:
        root = ET.fromstring(xml)  # noqa: S314 - a feed from export.arxiv.org over https
    except ET.ParseError:
        return []
    out = []
    for e in root.findall("a:entry", NS):
        title = " ".join((e.findtext("a:title", default="", namespaces=NS) or "").split())
        if not title or title == "Error":
            continue
        aid = (e.findtext("a:id", default="", namespaces=NS) or "").strip()
        published = (e.findtext("a:published", default="", namespaces=NS) or "")[:4]
        doi = (e.findtext("arxiv:doi", default="", namespaces={"arxiv": "http://arxiv.org/schemas/atom"}) or "").strip()
        out.append({"id": aid, "title": title, "publication_year": int(published) if published.isdigit() else None,
                    "authorships": [{"author": {"display_name": " ".join((n.text or "").split())}}
                                    for n in e.findall("a:author/a:name", NS)],
                    "doi": f"https://doi.org/{doi}" if doi else None,
                    "primary_location": {"source": {"display_name": "arXiv"}, "landing_page_url": aid}})
    return out


# -- BibTeX --------------------------------------------------------------------------------------------------------
HEAD_RE = re.compile(r"@\s*(\w+)\s*(?=[{(])")
DOI_URL_RE = re.compile(r"doi\.org/(10\.\d{4,9}/\S+)", re.I)
ARXIV_URL_RE = re.compile(r"arxiv\.org/abs/([^\s?#]+)", re.I)
ARXIV_NOTE_RE = re.compile(r"arxiv:\s*(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[a-z]{2})?/\d{7})", re.I)
ARXIV_NEW_RE = re.compile(r"\d{4}\.\d{4,5}(v\d+)?")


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


def _closing(text: str, start: int) -> int:
    """Index just past the entry that opens at text[start], '{' or '(' (outside braces and quotes), or -1."""
    if text[start] == "{":
        return _balanced(text, start)
    depth, quoted, i = 0, False, start + 1
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and c == '"':
            quoted = not quoted
        elif depth == 0 and not quoted and c == ")":
            return i + 1
        i += 1
    return -1


def split_entries(text: str) -> list[tuple[str, str, str | None]]:
    """(kind, key, body) for every @entry{key, ...} or @entry(key, ...); @string as ('string', '', body); body
    None for an entry that never closes. @comment and @preamble are skipped, with whatever they hold."""
    out, pos = [], 0
    while m := HEAD_RE.search(text, pos):
        kind, open_at = m.group(1).lower(), m.end()
        end = _closing(text, open_at)
        if end < 0:
            km = re.match(r"\s*([^,\s{}()]+)\s*,", text[open_at + 1:])
            if km and kind not in ("comment", "preamble", "string"):
                out.append((kind, km.group(1), None))
            pos = open_at + 1
            continue
        pos = end
        inner = text[open_at + 1:end - 1]
        if kind in ("comment", "preamble"):
            continue
        if kind == "string":
            out.append((kind, "", inner))
            continue
        km = re.match(r"\s*([^,\s]+)\s*,", inner)
        if km:
            out.append((kind, km.group(1), inner[km.end():]))
    return out


def _fields(body: str, strings: dict[str, str]) -> dict[str, str]:
    """name = {value} | "value" | bare, with nested braces kept whole, # joins, and @string names expanded.
    Values are raw (LaTeX kept)."""
    fields: dict[str, str] = {}
    i = 0
    while i < len(body):
        m = re.compile(r"\s*([\w\-:.]+)\s*=\s*").match(body, i)
        if not m:
            nxt = body.find(",", i)
            if nxt < 0:
                break
            i = nxt + 1
            continue
        name, i = m.group(1).lower(), m.end()
        parts: list[str] = []
        while i < len(body):
            if body[i] == "{":
                end = _balanced(body, i)
                end = len(body) if end < 0 else end
                parts.append(body[i + 1:end - 1])
                i = end
            elif body[i] == '"':
                j = i + 1
                while j < len(body) and body[j] != '"':
                    j += 2 if body[j] == "\\" else 1
                parts.append(body[i + 1:j])
                i = j + 1
            else:
                bm = re.compile(r"\s*([^,#{}\"]+)").match(body, i)
                raw = bm.group(1).strip() if bm else ""
                parts.append(strings.get(raw.lower(), raw))
                i = bm.end() if bm else len(body)
            tail = re.compile(r"\s*#\s*").match(body, i)
            if not tail:
                break
            i = tail.end()
        fields[name] = "".join(parts)
        nxt = body.find(",", i)
        if nxt < 0:
            break
        i = nxt + 1
    return fields


def _clean(v: str) -> str:
    return " ".join(delatex(v).split())


def _verbatim(v: str) -> str:
    """An identifier or URL as written: escapes and braces dropped, nothing else changed (a ~ stays)."""
    return re.sub(r"[{}\s]", "", re.sub(r"\\([&%$#_{}~])", r"\1", v))


def _entry(key: str, kind: str, raw: dict[str, str]) -> dict:
    """An entry as the lookup reads it: title, authors (editors for an edited book), year (or biblatex's date),
    DOI (or one in a doi.org URL), arXiv id (eprint, an arxiv.org/abs/ URL, or arXiv:<id> in journal or note)
    and venue (journal, journaltitle or booktitle)."""
    f = {k: _clean(v) for k, v in raw.items()}
    names = split_names(raw.get("author") or raw.get("editor") or "")
    url = _verbatim(raw.get("url", ""))
    prefix = (f.get("archiveprefix") or f.get("eprinttype") or "").lower()
    eprint = _verbatim(raw.get("eprint", ""))
    if re.match(r"arxiv:", eprint, re.I):
        eprint, prefix = eprint[6:].strip(), "arxiv"
    arxiv = eprint if eprint and ("arxiv" in prefix or ARXIV_NEW_RE.fullmatch(eprint)) else ""
    if not arxiv and (m := ARXIV_URL_RE.search(url)):
        arxiv = m.group(1)
    for name in ("journal", "journaltitle", "note"):
        if not arxiv and (m := ARXIV_NOTE_RE.search(f.get(name, ""))):
            arxiv = m.group(1)
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", _verbatim(raw.get("doi", "")), flags=re.I)
    if not doi and (m := DOI_URL_RE.search(url)):
        doi = m.group(1)
    return {"citekey": key, "kind": kind, "title": f.get("title") or None,
            "authors": [_clean(n) for n in names], "first_author": names[0] if names else "",
            "editors_only": not raw.get("author") and bool(names),
            "year": year_of(f.get("year")) or year_of(f.get("date")), "doi": doi or None,
            "arxiv": re.sub(r"v\d+$", "", arxiv) or None,
            "venue": f.get("journal") or f.get("journaltitle") or f.get("booktitle") or None,
            "url": url or None, "fields": f}


def parse_bibtex(text: str) -> list[dict]:
    """Every entry of a .bib text, in order and with duplicates kept: braces, quotes, nesting, @string macros
    (a macro serves every entry after it), @type{...} and @type(...); a crossref parent fills the fields its
    child lacks (its title as the child's booktitle). An entry that never closes is {'unreadable': True}."""
    strings: dict[str, str] = {}
    raw: list[tuple[str, str, dict | None]] = []
    for kind, key, body in split_entries(text):
        if kind == "string":
            strings.update(_fields(body, strings))
        else:
            raw.append((kind, key, None if body is None else _fields(body, strings)))
    first: dict[str, dict] = {}
    for _, key, fields in raw:
        if fields is not None:
            first.setdefault(key.lower(), fields)
    out = []
    for kind, key, fields in raw:
        if fields is None:
            out.append({"citekey": key, "kind": kind, "unreadable": True})
            continue
        parent = first.get(_clean(fields.get("crossref", "")).lower())
        if parent is not None and parent is not fields:
            fields = dict(fields)
            if "booktitle" not in fields and "title" in parent:
                fields["booktitle"] = parent["title"]
            for name, value in parent.items():
                if name not in fields and name not in ("title", "crossref", "ids"):
                    fields[name] = value
        out.append(_entry(key, kind, fields))
    return out


def private_reason(ref: dict) -> str | None:
    """Why an entry is never looked up (spec §3.1, §3.6), or None."""
    if ref["kind"] == "unpublished":
        return "unpublished"
    for name in PRIVATE_FIELDS:
        if m := PRIVATE_RE.search(ref["fields"].get(name, "")):
            return f"{name} says {m.group(1).lower()}"
    return None


def forthcoming(ref: dict) -> bool:
    """Forthcoming, in press or accepted in its year, note or pubstate, or a year after the current one."""
    if any(FORTHCOMING_RE.search(ref["fields"].get(name, "")) for name in FORTHCOMING_FIELDS):
        return True
    return bool(ref.get("year")) and ref["year"] > _now().year


def entry_digest(ref: dict) -> str:
    """The cache key: SHA-256 of the folded DOI, arXiv id, title, author list and year."""
    parts = [fold(ref.get("doi") or ""), fold(ref.get("arxiv") or ""), fold(ref.get("title") or ""),
             " and ".join(fold(a) for a in ref.get("authors") or []), str(ref.get("year") or "")]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _venue_key(s: str) -> str:
    return " ".join(w for w in re.sub(r"[^\w ]+", " ", fold(s).replace("&", " and ")).split() if w != "the")


def same_venue(venue: str, source: dict) -> bool:
    """A journal or conference source whose name, abbreviated title or an alternate title is the venue's."""
    if source.get("type") not in SOURCE_TYPES:
        return False
    alternates = source.get("alternate_titles") if isinstance(source.get("alternate_titles"), list) else []
    names = [source.get("display_name"), source.get("abbreviated_title"), *alternates]
    return any(isinstance(n, str) and n and (_venue_key(n) == _venue_key(venue) or title_similarity(n, venue) >= 0.9)
               for n in names)


# -- the cache -----------------------------------------------------------------------------------------------------
class Cache:
    """One JSON file per entry, <sha[:2]>/<sha>.json, written atomically; a venue's source lookup under sources/.
    A file from another rules version, past its days, or unreadable is ignored (and replaced by the next put)."""

    def __init__(self, root: Path):
        self.root, self.broken = root, False

    def _path(self, digest: str, sub: str = "") -> Path:
        return (self.root / sub if sub else self.root) / digest[:2] / f"{digest}.json"

    def get(self, digest: str, sub: str = "") -> dict | None:
        try:
            data = json.loads(self._path(digest, sub).read_text(encoding="utf-8"))
            when = datetime.fromisoformat(data["date"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        keep = KEEP_DAYS.get(data.get("verdict")) if isinstance(data, dict) else None
        if data.get("version") != RULES_VERSION or keep is None or when.tzinfo is None:
            return None
        return data if _now() - when <= timedelta(days=keep) else None

    def put(self, digest: str, data: dict, sub: str = "") -> None:
        """Write whole, then rename, so two runs never leave a partial file. An unwritable cache warns once,
        and the run goes on without it."""
        if self.broken:
            return
        path, tmp = self._path(digest, sub), None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{digest[:12]}.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({**data, "version": RULES_VERSION, "date": _now().isoformat()}, fh, ensure_ascii=False)
            os.replace(tmp, path)
            tmp = None
        except OSError as e:
            self.broken = True
            print(f"check_bib: warning: the lookup cache {self.root} can't be written ({e.strerror or e}); "
                  "going on without it", file=sys.stderr)
        finally:
            if tmp:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)


# -- one run -------------------------------------------------------------------------------------------------------
class Session:
    """A run's requests: pacing per host, retries, the API key, and hosts that stopped answering (not asked again
    in this run)."""

    def __init__(self, cache: Cache, refresh: list[str] | None = None, skip=()):
        self.cache, self.skip = cache, set(skip)
        self.refresh_all, self.refresh = refresh == [], set(refresh or ())
        self.down: dict[str, str] = {}
        self.fails: Counter = Counter()          # failed requests in a row, per host
        self.last: dict[str, float] = {}
        self.venues: dict[str, bool | str] = {}
        self.source_ids: dict[str, str] = {}     # folded venue -> its OpenAlex source id
        self.coverage: dict[str, bool | str] = {}
        self.agent = user_agent()

    def get(self, url: str, params: dict[str, str]) -> tuple[int, str]:
        host = urllib.parse.urlparse(url).hostname
        if host in self.down:
            return 0, self.down[host]
        params = dict(params)
        if host == OPENALEX_HOST and os.environ.get("OPENALEX_API_KEY"):
            params["api_key"] = os.environ["OPENALEX_API_KEY"]
        headers = {"User-Agent": self.agent, "Accept": "application/json, application/atom+xml"}
        spent = False
        for attempt in range(len(BACKOFF_S) + 1):
            wait = self.last.get(host, float("-inf")) + PAUSE_S[host] - time.monotonic()
            if wait > 0:
                _sleep(wait)
            self.last[host] = time.monotonic()
            status, body = fetch(url, params, headers)
            # OpenAlex's daily budget (per key, or without one per network address) resets at midnight UTC:
            # retrying in seconds can't help
            spent = host == OPENALEX_HOST and status == 429 and "budget" in body.lower()
            again = not spent and (status == 429 or status >= 500 or (status == 0 and attempt == 0))
            if again and attempt < len(BACKOFF_S):
                _sleep(BACKOFF_S[attempt])
                continue
            break
        self.fails[host] = self.fails[host] + 1 if status == 0 else 0
        if host == OPENALEX_HOST and status in (401, 403):
            what = "the API key" if os.environ.get("OPENALEX_API_KEY") else "the request"
            self.down[host] = f"OpenAlex refused {what} ({status})"
        elif spent:
            self.down[host] = BUDGET_KEY if os.environ.get("OPENALEX_API_KEY") else BUDGET_FREE
        elif status == 429:
            self.down[host] = f"{host} rate-limited"
        elif status in (401, 403) or status >= 500 or self.fails[host] >= FAILS_DOWN:
            self.down[host] = f"{host} unreachable"
        return status, body

    def failure(self, host: str, status: int) -> tuple[str, bool]:
        """(why a request failed, whether a service couldn't be reached: exit 2)."""
        if host in self.down:
            return self.down[host], True
        if status == 0 or status >= 500:
            return f"{host} unreachable", True
        return f"{host} answered HTTP {status}", False

    def verify(self, ref: dict) -> dict:
        """Every applicable step in turn (spec §3.2); every candidate judged, the best kept; stop at the first
        `verified`."""
        steps = []
        if ref.get("doi"):
            steps.append(("doi", f"{OPENALEX}/https://doi.org/{doi_path(ref['doi'])}", {"select": FIELDS}))
        if ref.get("arxiv"):
            steps.append(("arxiv", ARXIV, {"id_list": ref["arxiv"], "max_results": "1"}))
        if ref.get("title"):
            steps.append(("title", OPENALEX, {"search": ref["title"], "select": FIELDS, "per-page": "10"}))
            if ref.get("year"):
                steps.append(("title+year", OPENALEX, {"search": ref["title"], "filter": f"publication_year:{ref['year']}",
                                                       "select": FIELDS, "per-page": "5"}))
            if ref.get("arxiv") or "arxiv.org" in (ref.get("url") or "") or ref["kind"] == "misc":
                query = 'ti:"' + re.sub(r'["\\]', " ", ref["title"]) + '"'
                steps.append(("arxiv-title", ARXIV, {"search_query": query, "max_results": "5"}))
        if not steps:
            return {"verdict": "unchecked", "why": "no title, DOI or arXiv id"}
        best, failed, other, unknown, renamed = None, [], None, [], None
        for how, url, params in steps:
            host = urllib.parse.urlparse(url).hostname
            status, body = self.get(url, params)
            if status == 404 or (status == 200 and how == "arxiv" and not parse_arxiv(body)):
                if how in ("doi", "arxiv"):
                    unknown.append(how)
                continue
            if status != 200:
                failed.append(self.failure(host, status))
                continue
            if how.startswith("arxiv"):
                cands = parse_arxiv(body)
            else:
                try:
                    data = json.loads(body)
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    failed.append((f"{host} gave an unreadable answer", False))
                    continue
                results = data.get("results")
                cands = results if isinstance(results, list) else [data] if data.get("title") else []
            judged = [j for j in (judge(ref, c, how) for c in cands if isinstance(c, dict)) if j is not None]
            if how in ("doi", "arxiv") and judged and all(j["verdict"] == "another work" for j in judged):
                other = (f"its {'DOI' if how == 'doi' else 'arXiv id'} leads to another work: "
                         f"“{judged[0]['record']['title']}”")
            if how in ("doi", "arxiv") and not renamed:  # the same work under another title (a journal's title)
                renamed = next((j for j in judged if j["verdict"] == "partial" and j.get("title_agrees") is False),
                               None)
            for j in judged:
                if j["verdict"] != "another work" and (best is None or _rank(j) > _rank(best)):
                    best = j
            if best is not None and best["verdict"] == "verified":
                break
        if failed and (best is None or best["verdict"] != "verified"):
            outage = next((why for why, reached in failed if reached), None)
            return {"verdict": "unchecked", "why": outage or failed[0][0], "outage": outage}
        res = {"verdict": "miss", "reasons": [], "notes": [], "record": None, "by": None,
               "doi_unknown": "doi" in unknown, "other": other}
        if best is None:
            return res
        res.update(verdict=best["verdict"], reasons=list(best["reasons"]), notes=list(best["notes"]),
                   record=best["record"], by=best["by"])
        if other:
            res.update(verdict="mismatch", reasons=[other, *res["reasons"]])
        elif renamed and best is not renamed:      # a search's record agrees, but the identifier's is the citation's
            res.update(verdict="partial", reasons=[], notes=list(renamed["notes"]), record=renamed["record"],
                       by=renamed["by"])
        elif unknown:
            what = "the DOI is not in OpenAlex" if unknown[0] == "doi" else "the arXiv id is not in arXiv"
            how = "title" if "title" in best["by"] else {"doi": "DOI", "arxiv": "arXiv id"}[best["by"]]
            res["notes"].insert(0, f"{what}; matched by {how} instead")
            if res["verdict"] == "verified":
                res["verdict"] = "partial"
        return res

    def venue_known(self, venue: str) -> bool | str | None:
        """Whether OpenAlex knows the venue as a source: True, False, None when it couldn't be reached, or
        UNREAD when its answer couldn't be read (not an outage). One call per venue name, cached like an entry."""
        key = fold(venue)
        if key in self.venues:
            return self.venues[key]
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        hit = None if self.refresh_all else self.cache.get(digest, "sources")
        if hit is None:
            status, body = self.get(SOURCES, {"search": venue, "select": SOURCE_FIELDS, "per-page": "10"})
            if status != 200:
                if self.failure(OPENALEX_HOST, status)[1]:
                    return None
                self.venues[key] = UNREAD
                return UNREAD
            try:
                data = json.loads(body)
            except ValueError:
                data = None
            if not isinstance(data, dict):
                self.venues[key] = UNREAD
                return UNREAD
            results = data.get("results") if isinstance(data.get("results"), list) else []
            match = next((r for r in results if isinstance(r, dict) and same_venue(venue, r)), None)
            hit = {"verdict": "known", "id": _text(match.get("id")).rsplit("/", 1)[-1]} if match \
                else {"verdict": "unknown"}
            self.cache.put(digest, hit, "sources")
        self.venues[key] = hit["verdict"] == "known"
        self.source_ids[key] = _text(hit.get("id"))
        return self.venues[key]

    def covered(self, source: str, year: int) -> bool | str | None:
        """Whether OpenAlex holds works with a DOI in the source that year: True, False, None when it couldn't be
        reached, or UNREAD. One query per source and year, sending only those two; cached beside the sources."""
        key = f"{source}:{year}"
        if key in self.coverage:
            return self.coverage[key]
        digest = hashlib.sha256(f"coverage\x1f{key}".encode("utf-8")).hexdigest()
        hit = None if self.refresh_all else self.cache.get(digest, "sources")
        if hit is None:
            status, body = self.get(OPENALEX, {"filter": f"primary_location.source.id:{source},"
                                                         f"publication_year:{year},has_doi:true", "per-page": "1"})
            if status != 200 and self.failure(OPENALEX_HOST, status)[1]:
                return None
            try:
                count = _dict(_dict(json.loads(body)).get("meta")).get("count") if status == 200 else None
            except ValueError:
                count = None
            if not isinstance(count, int) or isinstance(count, bool):
                self.coverage[key] = UNREAD
                return UNREAD
            hit = {"verdict": "covered" if count > 0 else "uncovered", "count": count}
            self.cache.put(digest, hit, "sources")
        self.coverage[key] = hit["verdict"] == "covered"
        return self.coverage[key]

    def venue_state(self, ref: dict) -> bool | str | None:
        """Whether the index should hold the entry's venue: True (OpenAlex knows it as a journal or conference
        and holds works with a DOI there in the entry's year), PART (it knows it but covers it only in part, or
        the entry has no year), False (it doesn't know it), UNREAD, or None (an outage)."""
        known = self.venue_known(ref["venue"])
        if known is not True:
            return known
        source = self.source_ids.get(fold(ref["venue"]))
        if not source:
            return UNREAD
        if not ref.get("year"):
            return PART
        cover = self.covered(source, ref["year"])
        return PART if cover is False else cover

    def classify(self, ref: dict, res: dict) -> dict:
        """A miss is `not found` only where the index should hold the entry: an article, inproceedings or
        conference paper in a venue OpenAlex knows (or one whose DOI leads to another work); otherwise
        `not confirmed`, with the reason (spec §3.4)."""
        kind, venue = ref["kind"], ref.get("venue")
        if res.get("other"):
            return {**res, "verdict": "not found", "why": res["other"]}
        if kind in INDEXED_TYPES and forthcoming(ref):
            return {**res, "verdict": "not confirmed", "why": "forthcoming; check its URL"}
        if kind in INDEXED_TYPES and venue:
            state = self.venue_state(ref)
            if state is None:
                why = self.down.get(OPENALEX_HOST) or f"{OPENALEX_HOST} unreachable"
                return {"verdict": "unchecked", "why": why, "outage": why}
            if state is UNREAD:
                return {**res, "verdict": "not confirmed", "why": "venue not checked"}
            if state is PART:
                return {**res, "verdict": "not confirmed", "why": f"OpenAlex covers {venue} only in part"}
            if state is True:
                return {**res, "verdict": "not found", "why": None}
        if res.get("doi_unknown"):
            why = f"DOI not in OpenAlex; open https://doi.org/{ref['doi']}"
        elif kind not in INDEXED_TYPES:
            why = f"{'an' if kind[:1] in 'aeiou' else 'a'} {kind}; check its URL"
        elif not venue:
            why = "no venue given"
        else:
            why = "venue not in OpenAlex"
        return {**res, "verdict": "not confirmed", "why": why}

    def check(self, ref: dict) -> dict:
        """One cited entry's verdict, from the cache when it holds one."""
        if ref.get("unreadable"):
            return {"verdict": "unchecked", "why": "could not read the entry"}
        reason = "--skip" if ref["citekey"] in self.skip else private_reason(ref)
        if reason:
            return {"verdict": "not looked up", "why": reason}
        if os.environ.get("KIT_NO_NETWORK"):
            return {"verdict": "unchecked", "why": "KIT_NO_NETWORK is set", "outage": "KIT_NO_NETWORK is set"}
        digest = entry_digest(ref)
        fresh = self.refresh_all or ref["citekey"] in self.refresh
        res = None if fresh else self.cache.get(digest)
        if res is not None and not all(isinstance(res.get(k), list) for k in ("reasons", "notes")):
            res = None                                  # not a file this script wrote
        if res is not None:
            res = {**(self.classify(ref, res) if res["verdict"] in MISSES else res), "cached": True}
        else:
            res = self.verify(ref)
            if res["verdict"] == "miss":
                res = self.classify(ref, res)
            if res["verdict"] != "unchecked":
                self.cache.put(digest, {k: v for k, v in res.items() if k not in ("score", "title_agrees")})
        return self.place(ref, res)

    def place(self, ref: dict, res: dict) -> dict:
        """A mismatch found by title search counts (exit 1) only where `not found` would: an article,
        inproceedings or conference paper in a venue OpenAlex knows and covers with DOIs that year (spec §3.4)."""
        if res["verdict"] != "mismatch" or through_identifier(res) or ref["kind"] not in INDEXED_TYPES \
                or not ref.get("venue"):
            return res
        state = self.venue_state(ref)
        if state is None:
            why = self.down.get(OPENALEX_HOST) or f"{OPENALEX_HOST} unreachable"
            return {"verdict": "unchecked", "why": why, "outage": why, "cached": res.get("cached")}
        return {**res, "indexed": state is True}


def show(rec: dict | None) -> str:
    """<title>, <first author> et al., <year>, <venue>, <doi or url>."""
    if not rec:
        return ""
    authors = [a for a in rec.get("authors") or [] if a]
    who = authors[0] + (" et al." if len(authors) > 1 else "") if authors else None
    link = f"https://doi.org/{rec['doi']}" if rec.get("doi") else rec.get("url")
    return ", ".join(str(x) for x in (rec.get("title"), who, rec.get("year"), rec.get("venue"), link) if x)


def line(ref: dict, res: dict) -> str:
    key, v = ref["citekey"], res["verdict"]
    if v in ("mismatch", "partial"):
        return f"{v}: {key}: {'; '.join(res['reasons'] + res['notes'])}; the record: {show(res['record'])}"
    if v == "not found":
        where = ", ".join(x for x in (ref["kind"], ref.get("venue")) if x)
        return f"not found: {key} ({where})" + (f": {res['why']}" if res.get("why") else "")
    if v == "not confirmed":
        return f"not confirmed: {key} ({ref['kind']}): {res['why']}"
    if v == "not looked up":
        return f"not looked up: {key} ({res['why']})"
    return f"{v}: {key}: {res['why']}"


def through_identifier(res: dict) -> bool:
    return bool(res.get("other")) or res.get("by") in ("doi", "arxiv")


def serious(ref: dict, res: dict) -> bool:
    """Exit 1 (spec §3.4): a mismatch through the DOI or arXiv id, whatever the type; a mismatch by title search
    of an article, inproceedings or conference paper in a venue OpenAlex knows; `not found` (given only there,
    or when the DOI leads to another work)."""
    if res["verdict"] == "mismatch":
        return through_identifier(res) or bool(res.get("indexed"))
    return res["verdict"] == "not found"


def duplicates(lists: list[list[Path]], texts: dict[Path, str]) -> dict[str, list[Path]]:
    """key -> the files that hold it, for a key in two places among the files one document names."""
    out: dict[str, list[Path]] = {}
    for files in lists:
        where: dict[str, list[Path]] = {}
        for f in dict.fromkeys(files):
            for kind, key, _ in split_entries(texts[f]):
                if kind != "string":
                    where.setdefault(key, []).append(f)
        for key, fs in where.items():
            if len(fs) > 1:
                out.setdefault(key, fs)
    return out


def run(project: Path, lists: list[list[Path]], cited: set[str], cite_all: bool = False, *, skip=(),
        refresh: list[str] | None = None, list_uncited: bool = False, verbose: bool = False) -> int:
    """Look up the cited entries of the .bib files `lists` names (one list per document, in the order it names
    them) and print one line per entry that isn't verified (spec §3.4). Returns 0, 1 or 2."""
    project = Path(project).resolve()
    files = list(dict.fromkeys(f for fs in lists for f in fs))
    texts = {f: Path(f).read_text(encoding="utf-8", errors="replace") for f in files}
    first: dict[str, dict] = {}
    for ref in parse_bibtex("\n".join(texts[f] for f in files)):
        first.setdefault(ref["citekey"], ref)
    looked = [r for k, r in first.items() if cite_all or k in cited]
    uncited = [k for k in first if not (cite_all or k in cited)]
    session = Session(Cache(cache_dir()), refresh, skip)
    cited_keys = {r["citekey"] for r in looked}
    for key in dict.fromkeys(refresh or ()):
        if key not in cited_keys:
            print(f"check_bib: warning: --refresh {key}: not a cited entry", file=sys.stderr)
    results = []
    for i, ref in enumerate(looked, 1):
        results.append((ref, session.check(ref)))
        if i % 20 == 0:
            print(f"check_bib: lookup: {i} of {len(looked)} entries", file=sys.stderr, flush=True)
    for verdict in ORDER:
        for ref, res in results:
            if res["verdict"] == verdict:
                print(line(ref, res))

    def shown(f: Path) -> str:
        f = Path(f).resolve()
        return f.relative_to(project).as_posix() if f.is_relative_to(project) else f.name

    for key, fs in duplicates(lists, texts).items():
        print(f"duplicate: {key} ({', '.join(shown(f) for f in fs)})")
    if uncited:
        print(f"not cited: {len(uncited)} entries")
        if list_uncited:
            for key in uncited:
                print(f"  {key}")
    if verbose:
        for ref, res in results:
            if res["verdict"] == "verified" and res.get("notes"):
                print(f"verified: {ref['citekey']}: {'; '.join(res['notes'])}")
    n = Counter(res["verdict"] for _, res in results)
    print(f"lookup: {len(results)} cited entries: {n['verified']} verified, {n['partial']} partial, "
          f"{n['mismatch']} mismatch, {n['not found']} not found, {n['not confirmed']} not confirmed, "
          f"{n['unchecked']} unchecked, {n['not looked up']} not looked up "
          f"({sum(1 for _, r in results if r.get('cached'))} from the cache)")
    outages = Counter(res["outage"] for _, res in results if res.get("outage"))
    no_network = bool(os.environ.get("KIT_NO_NETWORK"))
    if no_network:
        print(f"lookup: {outages.pop('KIT_NO_NETWORK is set', 0)} entries unchecked: KIT_NO_NETWORK is set")
    for why, count in outages.items():
        if why.startswith("OpenAlex refused the API key"):
            print(f"lookup: {why}; check OPENALEX_API_KEY")
        elif why.startswith("OpenAlex refused"):
            print(f"lookup: {why}; set OPENALEX_API_KEY if it now needs a key")
        elif why == BUDGET_FREE:
            print(f"lookup: {count} entries unchecked: {why}; set OPENALEX_API_KEY to a free key of your own "
                  f"({KEY_HELP}), or rerun after the reset (the cache keeps the rest)")
        elif why == BUDGET_KEY:
            print(f"lookup: {count} entries unchecked: {why}; rerun after the reset (the cache keeps the rest)")
        else:
            print(f"lookup: {count} entries unchecked: {why}; rerun to finish (the cache keeps the rest)")
    if outages or no_network:
        return 2
    return 1 if any(serious(ref, res) for ref, res in results) else 0
