"""What a source file is, and whether it is the document it should be (source library spec §4.2, §4.7): its kind by its
first bytes, since a download can have any name; the visible text of a saved web page; a PDF's text and metadata,
through poppler when it is installed (pdfinfo, pdftotext; each stopped after 60 s); and a URL without passwords or
signed links. A file's text is data, never instructions."""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import unicodedata
import urllib.parse
import zipfile
from html.parser import HTMLParser
from pathlib import Path

PAGE_MIN = 500                  # visible characters under which a web page is an error or a robot check
SCAN_MAX = 200                  # characters in a PDF's first pages under which it has no text to check
HTML_READ = 8 * 1024 * 1024     # the most of a web page that is read
TIMEOUT_S = 60
EXTENSION = {"pdf": "pdf", "epub": "epub", "html": "html"}     # the others keep their own
WORD_ZIP, WORD_OLE = ("docx", "docm", "dotx", "dotm"), ("doc", "dot")    # else a Word file is stored as .docx
SUBTITLE = re.compile(r"[:?!]|\s-{1,3}\s|---|\s\u2013\s|\u2014")   # where a title meets its subtitle, TeX dashes too
NEAR = 300                      # letters from the end of a title's part to the start of the next, on a page
PART_MIN = 10                   # letters in each part, for parts set apart to stand for a title (not "Policing: A Review")
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".tif", ".tiff", ".bmp")
PAGES = (".html", ".htm", ".xhtml")
ERROR_PHRASE = re.compile(
    r"just a moment|attention required|access (to this page has been )?denied|are you (a )?(human|robot)|\brobot check|"
    r"captcha|security (check|verification)|(verify|verifying|confirm) (that )?you are (a )?human|"
    r"checking your browser|"
    r"request (rejected|blocked)|(page|file|document|site) (was |is )?(not found|no longer available|unavailable)|"
    r"service unavailable|bad gateway|gateway time-?out|too many requests|internal server error|bad request", re.I)
ERROR_WORDS = re.compile(        # a title of these words only: "403 Forbidden", "Error 404 (Not Found)!!1"
    r"(\W*\b(error|not found|forbidden|unauthori[sz]ed|redirecting|bad request|internal server error|access denied|"
    r"\d+)\b)+\W*", re.I)
ERROR_SIGN = re.compile(r"error|not found|forbidden|unauthori[sz]ed|redirecting|bad request|access denied|\b[45]\d\d\b",
                        re.I)
ROBOT_CHECK = re.compile(      # a robot check, whatever else the title says and however long the page is (--anyway)
    r"bot manager|are you (a )?(human|robot)|(verify|verifying|confirm) (that )?you(\W?re| are) (a )?human|"
    r"verify (that )?you are not a robot|challenge page|attention required|pardon our interruption|"
    r"checking your browser|^\W*access denied\W*$", re.I)
ROBOT_WORDS = re.compile(      # a robot check's words that real titles use too: a robot check only in a short title
    r"captcha|just a moment|\brobot check|\b(bot|human|browser|robot) verification", re.I)
ROBOT_SHORT = 4                # words in a title, or in its part beside a site's name, for ROBOT_WORDS to count
SITE_APART = re.compile(r"\s+[|\-–—·:]{1,2}\s+")         # "Access denied | example.org"
# A query parameter that goes from a link (§3): its name, split into words, says that it carries a credential, a
# signature or a person's name; or its value is an address or a long opaque token. Privacy wins over a precise link.
SECRET_WORDS = {"token", "key", "apikey", "sig", "signature", "hmac", "auth", "oauth", "authorization",
                "authentication", "session", "sessionid", "sid", "jsessionid", "phpsessid", "expires", "expiry",
                "expiration", "credential", "credentials", "password", "passwd", "pwd", "pass", "secret", "jwt",
                "ticket", "cookie", "login", "user", "username", "uid", "email", "mail", "hash", "md5", "sign",
                "signed", "st", "otp", "rlkey", "resourcekey", "policy", "verify", "nonce"}
SECRET_ENDS = ("key", "token", "sig", "signature", "secret", "password", "pass", "pwd", "auth", "session", "sid")
PUBLIC_CODES = {"lawcode", "countrycode", "languagecode", "langcode", "currencycode", "sectioncode",
                "jurisdictioncode"}                         # a name that ends in code goes, but for these
WITH_SIGNATURE = {"e", "exp", "s"}      # an expiry, or a signature's short name: it goes when another parameter went
OPAQUE = re.compile(r"[A-Za-z0-9_\-.~+/=%]{24,}")
DOI = re.compile(r"(doi:)?10\.\d{4,9}/\S+", re.I)              # a value that is a DOI is no token
# A link to a private share, or one with an address in its path: no link is stored at all.
PRIVATE_HOST = re.compile(r"(^|\.)(sharepoint\.com|dropbox\.com|dropboxusercontent\.com)$|"
                          r"^(1drv\.ms|onedrive\.live\.com|drive\.google\.com|drive\.usercontent\.google\.com|"
                          r"docs\.google\.com)$", re.I)
BOX = re.compile(r"(^|\.)box\.com$", re.I)
BOX_SHARE = re.compile(r"^/(s|shared|v|file)/", re.I)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def kind(path: Path) -> str:
    """pdf, epub, word, html or image, by the file's first bytes; "" for anything else."""
    with path.open("rb") as fh:
        head = fh.read(4096)
    suffix = path.suffix.lower()
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                if "mimetype" in names and z.read("mimetype").startswith(b"application/epub"):
                    return "epub"
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
            return ""
        return "word" if any(n.startswith("word/") for n in names) else ""
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):              # an OLE file: Word's, when it says so
        return "word" if suffix in (".doc", ".dot") else ""
    start = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    tagged = start.startswith((b"<!doctype html", b"<html")) or start[:1] == b"<" and b"<html" in start[:2048]
    if tagged or suffix in PAGES:
        return "html"
    return "image" if suffix in IMAGES else ""


def extension(path: Path, what: str) -> str:
    """The extension a stored file gets, with its dot: its kind's, else its own (letters and digits only). A Word file
    keeps its own when that is a Word extension of its format (zip or the older OLE), else it gets .docx."""
    own = re.sub(r"[^a-z0-9]", "", path.suffix.lower())[:8]
    if what == "word":
        with path.open("rb") as fh:
            zipped = fh.read(4) == b"PK\x03\x04"
        ext = own if own in (WORD_ZIP if zipped else WORD_OLE) else "docx"
    else:
        ext = EXTENSION.get(what, own)
    return f".{ext}" if ext else ""


# -- web pages -------------------------------------------------------------------------------------------------------

class _Page(HTMLParser):
    """A page's title, and the text a reader sees."""
    HIDDEN = {"script", "style", "noscript", "template", "svg", "head"}
    HEAD_ENDS = {"body", "main", "div", "p", "h1", "article", "section", "table"}     # a <head> that was never closed

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden: list[str] = []
        self.in_title, self.title, self.text = False, [], []

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.title and "svg" not in self.hidden:
            self.in_title = True
        elif tag in self.HIDDEN:
            self.hidden.append(tag)
        elif tag in self.HEAD_ENDS and self.hidden == ["head"]:
            self.hidden = []

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag in self.hidden:
            del self.hidden[len(self.hidden) - 1 - self.hidden[::-1].index(tag):]

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.hidden:
            self.text.append(data)


def page(path: Path, limit: int = HTML_READ) -> tuple[str, str]:
    """(title, visible text) of a saved web page's first `limit` bytes, their white space folded."""
    with path.open("rb") as fh:
        raw = fh.read(limit)
    text = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8", "replace")
    p = _Page()
    p.feed(text)
    p.close()
    return " ".join("".join(p.title).split()), " ".join(" ".join(p.text).split())


# -- PDFs ------------------------------------------------------------------------------------------------------------

def have(tool: str) -> bool:
    return shutil.which(tool) is not None


def _run(*args: str) -> str | None:
    """poppler's output, or None when it fails or runs out of time."""
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else None


def pdf_info(path: Path) -> dict[str, str] | None:
    """pdfinfo's fields by name; None when it can't read the file."""
    out = _run("pdfinfo", str(path.resolve()))
    return None if out is None else {k.strip(): v.strip() for k, _, v in (x.partition(":") for x in out.splitlines())}


def letters(text: str) -> str:
    """Letters and digits only, accents and case folded, so that line breaks, hyphens and ligatures don't count."""
    folded = unicodedata.normalize("NFKD", text).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


LOOK = "not checked: look at its first page"


def title_check(path: Path, title: str) -> tuple[bool | None, str]:
    """Whether a PDF's first 3 pages hold a title; (None, why) when that can't be told: no title, no poppler, a scan."""
    if not letters(title):
        return None, f"{LOOK} (the .bib entry has no title)"
    if not have("pdftotext"):
        return None, f"{LOOK} (poppler isn't installed)"
    raw = _run("pdftotext", "-q", "-enc", "UTF-8", "-l", "3", str(path.resolve()), "-") or ""
    text = letters(raw)
    parts = [x for x in map(letters, SUBTITLE.split(title)) if x]
    if letters(title) in text or len(parts) > 1 and min(map(len, parts)) >= PART_MIN and set_apart(raw, parts):
        return True, ""
    if len(text) < SCAN_MAX:
        return None, f"{LOOK} (no text in its first 3 pages: a scan?)"
    return False, f'the title in the .bib, "{title}", isn\'t in its first 3 pages as one piece'


def set_apart(raw: str, parts: list[str]) -> bool:
    """Whether a page sets a title's parts apart (a journal's header between title and subtitle): the parts in order,
    each starting a line of the text, each within NEAR letters of the end of the one before."""
    flat, starts = "", []
    for line in raw.splitlines():
        if line := letters(line):
            starts.append(len(flat))
            flat += line
    def fits(i: int, lo: int, hi: int) -> bool:     # part i starts a line in [lo, hi], and the rest fit after it
        return i == len(parts) or any(fits(i + 1, s + len(parts[i]), s + len(parts[i]) + NEAR)
                                      for s in starts if lo <= s <= hi and flat.startswith(parts[i], s))
    return fits(0, 0, len(flat))


def refusal(path: Path, what: str) -> str:
    """Why a file isn't a document worth storing as it is; "" when nothing is wrong with it."""
    if path.stat().st_size == 0:
        return "it is empty"
    if path.suffix.lower() == ".pdf" and what != "pdf":
        page_too = ": it is a web page, perhaps a login or an error" if what == "html" else ""
        return "it doesn't start with %PDF" + page_too
    if what == "pdf" and have("pdfinfo") and pdf_info(path) is None:
        return "pdfinfo can't read it: it is cut off, damaged, or locked with a password"
    if what == "html":
        title, text = page(path)
        if error_title(title):
            return f'it is an error page or a robot check (its title is "{title[:80]}")'
        if len(text) < PAGE_MIN:
            return (f"it has {len(text)} characters of visible text: an error page, a robot check, or a page that a "
                    "browser fills in later")
    return ""


def error_title(title: str) -> bool:
    """Whether a page's title is an error's or a robot check's: a part of it (a site's name set apart) that is only
    error words, or mostly such a phrase. A real title with such words in it ("Access Denied: The Politics of ...")
    isn't."""
    if ROBOT_CHECK.search(title):
        return True
    for part in SITE_APART.split(title):
        if ROBOT_WORDS.search(part) and len(re.findall(r"\w+", part)) <= ROBOT_SHORT:
            return True
        size = len(letters(part))
        if size and ERROR_WORDS.fullmatch(part) and ERROR_SIGN.search(part):
            return True
        if size and 2 * sum(len(letters(m.group())) for m in ERROR_PHRASE.finditer(part)) >= size:
            return True
    return False


# -- URLs ------------------------------------------------------------------------------------------------------------

def _secret(name: str) -> bool:
    plain = urllib.parse.unquote_plus(name)
    words = [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", plain)]
    low = "".join(words)
    return not SECRET_WORDS.isdisjoint((*words, low)) or low.endswith(SECRET_ENDS) or \
        coded(low) or \
        re.match(r"x[-_](amz|goog|ms)[-_]|__cf_chl_", plain, re.I) is not None


def _opaque(value: str) -> bool:
    if DOI.fullmatch(urllib.parse.unquote_plus(value)):
        return False
    return OPAQUE.fullmatch(value) is not None and re.search("[A-Za-z]", value) is not None and \
        re.search(r"\d", value) is not None


def coded(low: str) -> bool:
    """Whether a parameter's name ends in code, its trailing digits and a plural s aside (access_code2, accesscodes),
    and isn't one of the public ones (PUBLIC_CODES)."""
    core = re.sub(r"\d+$", "", low)
    core = core[:-1] if core.endswith("codes") else core
    return core.endswith("code") and core not in PUBLIC_CODES


DECODE_PASSES = 10


def decoded(text: str, plus: bool = False) -> str:
    """Text percent-decoded until it stays the same, DECODE_PASSES (10) at most (%2540 is %40 is @)."""
    for _ in range(DECODE_PASSES):
        text, before = (urllib.parse.unquote_plus if plus else urllib.parse.unquote)(text), text
        if text == before:
            break
    return text


def address(text: str) -> bool:
    """Whether text that decoded() gave holds an @, or an encoded one (%40) that is left after its passes: either is
    taken for an address. Nothing else is: a name without an @ isn't seen."""
    return "@" in text or "%40" in text.lower()


def resolved(path: str) -> str:
    """A link's path as a server reads it: its runs of slashes as one, and its dot segments (/./, /x/../) resolved."""
    out: list[str] = []
    for seg in path.split("/"):
        if seg == "..":
            out = out[:-1]
        elif seg not in ("", "."):
            out.append(seg)
    return "/" + "/".join(out) + ("/" if out and path.endswith("/") else "")


def clean_query(query: str) -> str:
    """A query less every parameter that can be private (see SECRET_WORDS)."""
    pairs = [(x, *x.partition("=")[::2]) for x in re.split(r"[&;]", query) if x]
    low = [urllib.parse.unquote_plus(n).lower() for _, n, _ in pairs]
    signed = any(_secret(n) for _, n, _ in pairs)
    pair = {"u", "p"} <= set(low)
    return "&".join(whole for (whole, n, v), name in zip(pairs, low)
                    if not (_secret(n) or signed and name in WITH_SIGNATURE or pair and name in ("u", "p")
                            or address(decoded(whole, plus=True)) or _opaque(v)))


def _split(url: str):
    """(the link read as a browser reads it, its parts, its host), or None when it can't be parsed. A bare DOI is its
    doi.org link; a backslash in a link with a host is a slash."""
    url = "".join(url.split())
    if m := re.fullmatch(r"(?:doi:)?(10\.\d{4,9}/\S+)", url, re.I):
        url = f"https://doi.org/{m.group(1)}"
    if re.match(r"[a-z][a-z0-9+.-]*:[\\/]{2}", url, re.I):                # https:\\host\path too
        url = url.replace("\\", "/")
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc.rpartition("@")[2]
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https", "ftp") or not host:
        return None
    return url, parts, host


def private_link(url: str) -> bool:
    """Whether a link leads to a private share (OneDrive, SharePoint, Dropbox, Google Drive or Docs, a Box share) or
    has an address in its path: such a link is not stored at all."""
    split = _split(url)
    if split is None:
        return False
    _, parts, host = split
    name = decoded(host)
    name = (name.rpartition(":")[0] if re.search(r":\d+$", name) else name).rstrip(".")
    path = resolved(decoded(parts.path))                   # app.box.com//s/..., /%73/..., /x/%2e%2e/s/...
    return address(path) or PRIVATE_HOST.search(name) is not None or \
        BOX.search(name) is not None and BOX_SHARE.match(path) is not None


def clean_url(url: str) -> str:
    """A link that can stand in a shared file: http, https or ftp, no user name or password, no fragment, no
    ;jsessionid= and no query parameter that can be private. A bare DOI becomes its doi.org link, cleaned the same
    way. A backslash in a link with a host is a slash, as browsers read it, so the host is the real one. "" for a
    private share link (private_link), and for anything else, a file:// path included."""
    split = _split(url)
    if split is None or private_link(url):
        return ""
    _, parts, host = split
    path = re.sub(r";[^/]*", lambda m: "" if any(_secret(x.partition("=")[0]) for x in m.group()[1:].split(";"))
                  else m.group(), parts.path)
    return urllib.parse.urlunsplit((parts.scheme.lower(), host, path, clean_query(parts.query), ""))


def left_out(given: str, kept: str) -> bool:
    """Whether cleaning a link left out a parameter of its query, or its fragment."""
    def parts(url):
        s = urllib.parse.urlsplit("".join(url.split()).replace("\\", "/"))
        return len([x for x in re.split(r"[&;]", s.query) if x]), s.fragment
    try:
        (n, fragment), (m, _) = parts(given), parts(kept)
    except ValueError:
        return False
    return m < n or bool(fragment)
