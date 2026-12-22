#!/usr/bin/env python3
"""Look up the .bib entries a manuscript cites in OpenAlex and arXiv, and in Crossref an entry's DOI that OpenAlex
answers with another DOI's record, for the kit's `check_bib.py --lookup` (references spec §3), which runs `lit lookup`
with one JSON object on stdin (lit spec §7). It reports; it never edits a .bib. `verified` means an index agrees on the
title, the first author and the year, not that the source was retrieved and read.

Adapted from Research Desk's servers/reference_lookup/server.py (github.com/najikay/claude-research-skills,
commit 38a618d), Copyright 2026 Naji Kayal, licensed under the Apache License 2.0
(plugins/lit/licenses/research-desk/LICENSE; its NOTICE is beside it). Changes for the kit:
- removed: the MCP layer, the search and citation-neighbour tools, the 60-entry cap and the 150-second deadline;
- added: the folding and matching rules (subtitles, Unicode dashes and apostrophes, HTML in record titles, name
  order and spelling, wrapped author fields, institutional authors and editors, a year gap as `partial`, a
  search's namesake, a wrong DOI that the title search hides); DOIs and arXiv ids read from URLs and from
  journal/note/eprinttype; biblatex date/journaltitle and crossref; @type(...) entries; the `not confirmed`
  verdict and the split by type, venue and forthcoming; the venue source lookup; the retry policy; the cache;
  the kit's user agent; OPENALEX_API_KEY and KIT_NO_NETWORK;
- moved to lit (lit spec §7): the matching rules into lit_match.py; the cache under lit's cache folder, copied once
  from the kit's; the user agent research-kit-lit/<version>; OpenAlex's 429s through lit_limits; the contact email
  as mailto when set; the stdin contract;
- added in lit (lit spec §7.1): a DOI's record that doesn't answer for the entry's DOI (a merged record, by lit_match's
  shared rule) is never judged or taken from a search; Crossref's record of the DOI stands in for it (an arXiv DOI's
  goes to the arXiv id step instead, and its record stays in the searches).

Nothing from the draft is sent: only an entry's DOI, arXiv id, title and year, and a cited venue's name; Crossref
sees only the DOI of an entry that OpenAlex answered with another DOI's record, and contact_email as mailto when set.
"""
from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_match import (ARXIV_DOI, RANK, _balanced, _dict, _text, _venue_key, answers, arxiv_key,  # noqa: E402,F401
                       as_work, delatex, fold, institutional, judge, norm_doi, record_of, split_names, title_similarity,
                       titles_agree, year_of)
import lit_crossref  # noqa: E402
import lit_limits  # noqa: E402
import lit_openalex  # noqa: E402
from lit_paths import LitError, cache_dir as lit_cache_dir, settings, user_agent as lit_user_agent  # noqa: E402

OPENALEX_HOST, CROSSREF_HOST, ARXIV_HOST = "api.openalex.org", "api.crossref.org", "export.arxiv.org"
OPENALEX = f"https://{OPENALEX_HOST}/works"
SOURCES = f"https://{OPENALEX_HOST}/sources"
CROSSREF = f"https://{CROSSREF_HOST}/works"
ARXIV = f"https://{ARXIV_HOST}/api/query"
FIELDS = "id,title,doi,publication_year,authorships,primary_location"
DOI_FIELDS = f"{FIELDS},locations"   # the DOI step's: a record's locations hold its version DOIs and its arXiv id
SOURCE_FIELDS = "id,display_name,abbreviated_title,alternate_titles,type"
SOURCE_TYPES = {"journal", "conference"}  # a source of another type (a newspaper is "other") is not a known venue
PAUSE_S = {OPENALEX_HOST: 0.25, CROSSREF_HOST: 0.2,  # OpenAlex's polite spacing; Crossref by DOI as lit_http's
           ARXIV_HOST: 3.0}                          # crossref-doi; arXiv asks for one call per 3 s
REQUEST_TIMEOUT_S = 10
BACKOFF_S = (2.0, 5.0)        # the waits before the two retries of a 429 or 5xx (a network error: the first, once)
FAILS_DOWN = 2                # failed requests in a row after which a host isn't asked again in the run
BUDGET_FREE = "OpenAlex's free daily budget for this network is used up (it resets at midnight UTC)"
BUDGET_KEY = "OpenAlex's daily budget for OPENALEX_API_KEY is used up (it resets at midnight UTC)"
KEY_HELP = "https://help.openalex.org/api/authentication/"
RULES_VERSION = 5             # raise whenever judge() or the verdicts change: older cache files are then ignored
SOURCES_VERSION = 4           # the venue and coverage lookups' (sources/): raise only when those change
KEEP_DAYS = {"verified": 180, "partial": 180, "mismatch": 180, "not found": 14, "not confirmed": 14,
             "known": 180, "unknown": 14,        # a venue's source lookup
             "covered": 180, "uncovered": 14}    # a venue's works with a DOI in a year: some, or none
INDEXED_TYPES = {"article", "inproceedings", "conference"}
MISSES = ("not found", "not confirmed")
ORDER = ("mismatch", "not found", "not confirmed", "partial", "unchecked", "not looked up")
PRIVATE_RE = re.compile(r"\b(mimeo\w*|manuscript|draft|in ?preparation|in ?progress|under ?review|submitted|unpublished|"
                        r"revise and resubmit|r\s*&\s*r|preliminary|do not (?:cite|circulate))(?!\w)", re.I)
PRIVATE_FIELDS = ("note", "howpublished", "type", "journal", "journaltitle", "pubstate", "addendum", "annotation")
FORTHCOMING_RE = re.compile(r"\b(forthcoming|in\s*press|accepted)\b", re.I)
FORTHCOMING_FIELDS = ("year", "note", "pubstate")
NS = {"a": "http://www.w3.org/2005/Atom"}
UNREAD = "unread"             # a venue whose source answer couldn't be read
PART = "part"                 # a venue OpenAlex knows but covers only in part (no works with a DOI that year)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def user_agent() -> str:
    """research-kit-lit/<lit version> (lit spec §7): no address, name or URL."""
    return lit_user_agent()


def cache_dir() -> Path:
    """lit's cache folder (LIT_CACHE_DIR, else $XDG_CACHE_HOME/lit, else ~/.cache/lit), then bib_lookup/."""
    return lit_cache_dir() / "bib_lookup"


# -- HTTP (replaced in tests) -------------------------------------------------------------------------------------

def has_venue(ref: dict) -> bool:
    """Whether the entry names a venue OpenAlex can be asked about: one with words left once plain_search has taken
    out what its search reads as syntax (a placeholder such as `{?}` has none) (lit 0.7.2)."""
    return bool(lit_openalex.plain_search(ref.get("venue") or ""))

class Response(tuple):
    """(status, body), unpacked as before, with the answer's headers as .headers (names in lower case)."""

    def __new__(cls, status: int, body: str, headers=None):
        self = super().__new__(cls, (status, body))
        self.headers = {str(k).lower(): v for k, v in (headers or {}).items()}
        return self


def fetch(url: str, params: dict[str, str], headers: dict[str, str]) -> tuple[int, str]:
    """One GET -> (status, body), with .headers. A network error is (0, message); it never raises. Refused under
    KIT_NO_NETWORK or LIT_NO_NETWORK."""
    for switch in ("KIT_NO_NETWORK", "LIT_NO_NETWORK"):
        if os.environ.get(switch):
            return Response(0, f"{switch} is set")
    full = f"{url}?{urllib.parse.urlencode(params)}" if params else url
    try:
        req = urllib.request.Request(full, headers=headers)
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as r:  # noqa: S310 - https to three known hosts
            return Response(r.status, r.read().decode("utf-8", errors="replace"), dict(getattr(r, "headers", {})))
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4096).decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException):
            body = ""
        return Response(e.code, body, dict(e.headers or {}))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as e:
        return Response(0, f"{type(e).__name__}: {e}"[:160])


def doi_path(doi: str) -> str:
    """A DOI as it goes into the OpenAlex URL: spaces removed, reserved characters escaped."""
    return urllib.parse.quote(doi.replace(" ", ""), safe="/")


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
    A file from another rules version (RULES_VERSION, or SOURCES_VERSION under sources/), past its days, or
    unreadable is ignored (and replaced by the next put)."""

    def __init__(self, root: Path):
        self.root, self.broken = root, False

    def _path(self, digest: str, sub: str = "") -> Path:
        return (self.root / sub if sub else self.root) / digest[:2] / f"{digest}.json"

    @staticmethod
    def version(sub: str = "") -> int:
        return SOURCES_VERSION if sub == "sources" else RULES_VERSION

    def get(self, digest: str, sub: str = "") -> dict | None:
        try:
            data = json.loads(self._path(digest, sub).read_text(encoding="utf-8"))
            when = datetime.fromisoformat(data["date"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        keep = KEEP_DAYS.get(data.get("verdict")) if isinstance(data, dict) else None
        if data.get("version") != self.version(sub) or keep is None or when.tzinfo is None:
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
                json.dump({**data, "version": self.version(sub), "date": _now().isoformat()}, fh, ensure_ascii=False)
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
        self.mailto = settings()["contact_email"] or None     # sent to OpenAlex and Crossref only when set
        self.burst_waited = 0.0                                # a run's burst waits, at most lit_limits.BURST_CAP_S
        self.state_warned = False

    def limits(self, fn, *args):
        """A lit_limits call whose state folder can't be written: warn once and go on, as the cache does, so the
        lookup's exit codes stay as they were (lit spec §7)."""
        try:
            return fn(*args)
        except OSError as e:
            if not self.state_warned:
                self.state_warned = True
                print(f"check_bib: warning: lit's state folder can't be written ({e.strerror or e}); going on "
                      "without OpenAlex's budget record", file=sys.stderr)
            return None

    def get(self, url: str, params: dict[str, str]) -> tuple[int, str]:
        host = urllib.parse.urlparse(url).hostname
        if host in self.down:
            return 0, self.down[host]
        key = os.environ.get("OPENALEX_API_KEY") or None
        if host == OPENALEX_HOST and self.limits(lit_limits.sentinel, key):   # the daily limit holds, every run
            self.down[host] = BUDGET_KEY if key else BUDGET_FREE
            return 0, self.down[host]
        params = dict(params)
        if host == OPENALEX_HOST and key:
            params["api_key"] = key
        if host in (OPENALEX_HOST, CROSSREF_HOST) and self.mailto:
            params["mailto"] = self.mailto
        headers = {"User-Agent": self.agent, "Accept": "application/json, application/atom+xml"}
        attempt = 0
        while True:
            wait = self.last.get(host, float("-inf")) + PAUSE_S[host] - time.monotonic()
            if wait > 0:
                _sleep(wait)
            self.last[host] = time.monotonic()
            answer = fetch(url, params, headers)
            status, body = answer
            got = getattr(answer, "headers", {})
            kind = None
            if host == OPENALEX_HOST:
                if status == 429:
                    kind = lit_limits.classify_429(body, got)
                if 200 <= status < 300 or kind == "daily":       # a burst 429's -remaining isn't the day's budget
                    kind_of_call = ("single" if "/works/" in url else "list") if 200 <= status < 300 else None
                    self.limits(lit_limits.note_budget, key, got, kind_of_call)
            if kind == "burst":
                pause = lit_limits.burst_wait(body)
                if self.burst_waited + pause <= lit_limits.BURST_CAP_S:
                    self.burst_waited += pause
                    _sleep(pause)
                    continue                                   # past the cap: rate-limited, the rest unchecked
            spent = kind == "daily"
            if spent:
                self.limits(lit_limits.set_sentinel, key, got)
            again = kind != "burst" and not spent and (status == 429 or status >= 500 or (status == 0 and attempt == 0))
            if again and attempt < len(BACKOFF_S):
                _sleep(BACKOFF_S[attempt])
                attempt += 1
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

    def crossref(self, doi: str) -> tuple[dict | None, tuple[str, bool] | None]:
        """Crossref's record of the entry's DOI, as a work judge() reads, for a DOI OpenAlex answered with another
        DOI's record (lit spec §7.1): (work, None); (None, None) when there is none (a 404, or an answer without a
        title, without a DOI, or unreadable); (None, (why, whether Crossref couldn't be reached)) when the call
        failed. Crossref that couldn't be reached isn't asked again in the run."""
        status, body = self.get(f"{CROSSREF}/{doi_path(doi)}", {})
        if status == 404:
            return None, None
        if status != 200:
            why, reached = self.failure(CROSSREF_HOST, status)
            if reached:
                self.down.setdefault(CROSSREF_HOST, why)
            return None, (why, reached)
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        rec = lit_crossref.parse_item(data.get("message") if isinstance(data, dict) else None)
        if rec is None or not rec["fields"].get("title"):
            return None, None
        return as_work(rec["fields"]), None

    def verify(self, ref: dict) -> dict:
        """Every applicable step in turn (spec §3.2); every candidate judged, the best kept; stop at the first
        `verified`. A DOI's OpenAlex record that doesn't answer for the entry's DOI (lit_match.answers: OpenAlex merged
        another work in) is never judged, nor taken from a title search: Crossref's record of the DOI stands in, and
        with none the other steps decide; when Crossref can't be asked, only the arXiv id step can still verify. An
        arXiv DOI goes to the arXiv id step instead, and its record, typically the published version, stays in the
        title searches (lit spec §7.1)."""
        doi = norm_doi(ref.get("doi"))
        derived = doi.startswith(ARXIV_DOI) and not ref.get("arxiv")
        if derived:                               # Crossref holds no arXiv DOIs: the arXiv id step decides
            ref = {**ref, "arxiv": arxiv_key(doi.removeprefix(ARXIV_DOI))}
        doi_id = doi.startswith(ARXIV_DOI) and bool(ref.get("arxiv")) and \
            arxiv_key(ref["arxiv"]) == arxiv_key(doi.removeprefix(ARXIV_DOI))   # the arXiv step asks the DOI's own id
        steps = []
        if ref.get("doi"):
            steps.append(("doi", f"{OPENALEX}/https://doi.org/{doi_path(ref['doi'])}", {"select": DOI_FIELDS}))
        if ref.get("arxiv"):
            steps.append(("arxiv", ARXIV, {"id_list": ref["arxiv"], "max_results": "1"}))
        plain = lit_openalex.plain_search(ref.get("title") or "")      # lit 0.7.2: no search syntax (HTTP 400)
        if plain:
            steps.append(("title", OPENALEX, {"search": plain, "select": FIELDS, "per-page": "10"}))
            if ref.get("year"):
                steps.append(("title+year", OPENALEX, {"search": plain, "filter": f"publication_year:{ref['year']}",
                                                       "select": FIELDS, "per-page": "5"}))
            if (ref.get("arxiv") and not derived) or "arxiv.org" in (ref.get("url") or "") or ref["kind"] == "misc":
                query = 'ti:"' + re.sub(r'["\\]', " ", ref["title"]) + '"'
                steps.append(("arxiv-title", ARXIV, {"search_query": query, "max_results": "5"}))
        if not steps:
            why = "a title with nothing to search for, and no DOI or arXiv id" if (ref.get("title") or "").strip() \
                else "no title, DOI or arXiv id"
            return {"verdict": "unchecked", "why": why}
        best, failed, other, unknown, renamed = None, [], None, [], None
        answered = merged = None          # the DOI OpenAlex answered the entry's with, and that record's OpenAlex id
        stood_in = no_record = False      # Crossref's record stood in for it, or Crossref had none
        no_arxiv = False                  # arXiv has no record of the id of an arXiv DOI answered so
        cr_failed = False                 # Crossref couldn't be asked: only the arXiv id step runs on
        for how, url, params in steps:
            if cr_failed and how != "arxiv":     # a DOI never checked against a record isn't verified by a search
                continue
            host = urllib.parse.urlparse(url).hostname
            status, body = self.get(url, params)
            if status == 404 or (status == 200 and how == "arxiv" and not parse_arxiv(body)):
                if how == "arxiv" and doi_id and answered:
                    no_arxiv = True
                elif how in ("doi", "arxiv"):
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
                rec = lit_openalex.parse_work(data) if how == "doi" else None
                if rec and rec["fields"].get("doi") and not answers(rec["fields"], ref["doi"]):
                    answered = rec["fields"]["doi"]
                    if doi.startswith(ARXIV_DOI):    # typically the published version: left to the searches
                        continue
                    merged = rec["fields"].get("openalex", "").lower()
                    work, failure = self.crossref(ref["doi"])
                    if failure:                      # the searches are skipped; the arXiv id step still runs
                        failed.append(failure)
                        cr_failed = True
                        continue
                    if work is None:
                        no_record = True
                        continue
                    cands, stood_in = [work], True
                elif how != "doi" and merged:        # the record OpenAlex answered the DOI with is never taken
                    cands = [c for c in cands if not isinstance(c, dict)
                             or _text(c.get("id")).strip().rstrip("/").rsplit("/", 1)[-1].lower() != merged]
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
               "doi_unknown": "doi" in unknown, "answered_doi": answered if no_record or no_arxiv else None,
               "other": other}
        if best is None:
            return res
        res.update(verdict=best["verdict"], reasons=list(best["reasons"]), notes=list(best["notes"]),
                   record=best["record"], by=best["by"])
        if other:
            res.update(verdict="mismatch", reasons=[other, *res["reasons"]])
        elif renamed and best is not renamed:      # a search's record agrees, but the identifier's is the citation's
            res.update(verdict="partial", reasons=[], notes=list(renamed["notes"]), record=renamed["record"],
                       by=renamed["by"])
        elif no_record or unknown:
            if no_record:
                what = f"OpenAlex answered the DOI with another DOI ({answered}), and Crossref has no record of it"
            else:
                what = "the DOI is not in OpenAlex" if unknown[0] == "doi" else "the arXiv id is not in arXiv"
            how = "title" if "title" in best["by"] else {"doi": "DOI", "arxiv": "arXiv id"}[best["by"]]
            res["notes"].insert(0, f"{what}; matched by {how} instead")
            if res["verdict"] == "verified":
                res["verdict"] = "partial"
        if stood_in and res["by"] == "doi":      # after the best is chosen, so _rank isn't changed by it
            res["notes"].insert(0, f"OpenAlex answered the DOI with another DOI ({answered}); "
                                   "judged on Crossref's record")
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
            status, body = self.get(SOURCES, {"search": lit_openalex.plain_search(venue), "select": SOURCE_FIELDS,
                                              "per-page": "10"})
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
        `not confirmed`, with the reason (spec §3.4). A miss whose DOI OpenAlex answered with another DOI's record,
        and that Crossref (or for an arXiv DOI, arXiv) has no record of, gives that as its reason (lit spec §7.1)."""
        out = self._classify(ref, res)
        if res.get("answered_doi") and not res.get("other") and out["verdict"] in MISSES:
            if norm_doi(ref["doi"]).startswith(ARXIV_DOI):
                what = (f"OpenAlex answered the arXiv DOI with another DOI ({res['answered_doi']}), and arXiv has no "
                        "record of the id")
            else:
                what = (f"OpenAlex answered the DOI with another DOI ({res['answered_doi']}), and Crossref has no "
                        "record of it")
            out = {**out, "why": f"{what}; open https://doi.org/{ref['doi']}"}
        return out

    def _classify(self, ref: dict, res: dict) -> dict:
        kind, venue = ref["kind"], ref.get("venue")
        if res.get("other"):
            return {**res, "verdict": "not found", "why": res["other"]}
        if kind in INDEXED_TYPES and forthcoming(ref):
            return {**res, "verdict": "not confirmed", "why": "forthcoming; check its URL"}
        if kind in INDEXED_TYPES and has_venue(ref):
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
                or not has_venue(ref):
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


# -- lit's entry (lit spec §7) -------------------------------------------------------------------------------------
CONTRACT = {"project": str, "lists": list, "cited": list, "cite_all": bool, "skip": list,
            "refresh": (list, type(None)), "list_uncited": bool, "verbose": bool}


def kit_cache() -> Path | None:
    """The kit's verdict cache before kit 0.19.0: KIT_CACHE_DIR, else $XDG_CACHE_HOME/research-kit, else
    ~/.cache/research-kit; then bib_lookup/. None when KIT_CACHE_DIR is relative."""
    if os.environ.get("KIT_CACHE_DIR"):
        base = Path(os.environ["KIT_CACHE_DIR"]).expanduser()
        return base / "bib_lookup" if base.is_absolute() else None
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".cache") / "research-kit" / "bib_lookup"


def migrate_kit_cache() -> None:
    """On lit's first lookup, copy the kit's old cache into lit's, if lit's is empty."""
    new, old = cache_dir(), kit_cache()
    try:
        if old is None or not old.is_dir() or (new.is_dir() and any(new.iterdir())):
            return
        shutil.copytree(old, new, dirs_exist_ok=True)
    except OSError as e:                  # an unwritable cache folder: warn, as the cache itself does, and go on
        print(f"check_bib: warning: the kit's old lookup cache couldn't be copied to {new} ({e.strerror or e}); "
              "going on without it", file=sys.stderr)


def lookup(payload) -> int:
    """The kit's contract: run() on the payload, with check_bib's error lines and its exit codes 0, 1 and 2."""
    try:
        bad = [k for k, kind in CONTRACT.items()
               if not isinstance(payload, dict) or not isinstance(payload.get(k), kind)]
        if bad:
            raise LitError(f"the lookup's input lacks or mistypes {', '.join(bad)}")
        migrate_kit_cache()
        return run(Path(payload["project"]), [[Path(f) for f in fs] for fs in payload["lists"]],
                   set(payload["cited"]), payload["cite_all"], skip=payload["skip"], refresh=payload["refresh"],
                   list_uncited=payload["list_uncited"], verbose=payload["verbose"])
    except (LitError, OSError) as e:
        print(f"check_bib: ERROR: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 - an odd answer or entry: one line and exit 2, never a traceback
        print(f"check_bib: ERROR: the lookup failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 2


def cmd_lookup(args: list[str]) -> int:
    """`lit lookup`: the payload as one JSON object on stdin."""
    if args:
        print("check_bib: ERROR: lit lookup takes no arguments; it reads one JSON object on stdin", file=sys.stderr)
        return 2
    try:
        payload = json.loads(sys.stdin.read())
    except ValueError as e:
        print(f"check_bib: ERROR: the lookup's input is not JSON: {e}", file=sys.stderr)
        return 2
    return lookup(payload)
