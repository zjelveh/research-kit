"""Safe downloads for retrieval (lit spec §6.1, §4.1). Every hop of a redirect chain is checked before it is asked:
a URL that parses, http or https only, a host name without spaces or control characters (a trailing dot ignored), no
user or password in it (and none logged), not Europe PMC, a host lit hasn't skipped, and every address the host
resolves to public (never loopback, private, site-local, link-local, multicast or reserved; an IPv6 address carrying
an IPv4 one is judged by it). The request then goes to those checked addresses, in the resolver's order, so a second
lookup can't send it elsewhere. No cookie, credential or proxy is used, and no redirect is followed by the library.
One host's requests are 1.5 s apart, and a host with 3 paywalled or blocked results is skipped for the rest of the
command; a URL answered earlier in the command for the same paper isn't asked again. A download stops at 60 s (a
watchdog covers the handshake, the headers and the body) and at 100 MB. A body that starts with %PDF is written to a
temporary file in pdfs/ as it arrives; the caller checks it and keeps it or sets it aside. Anything else is read only as
far as a page needs. A page's PDF links are read here, so a page that has one is never taken for a challenge (a
captcha, a bot check). Its waits go through lit_http.wait, so they're counted. Tests replace `hop` and `resolve`, and
lit_http's `_sleep`."""
from __future__ import annotations

import contextlib
import hashlib
import html
import http.client
import ipaddress
import os
import re
import socket
import ssl
import sys
import tempfile
import threading
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_http  # noqa: E402
import lit_paths  # noqa: E402
from lit_http import Raw  # noqa: E402

MAX_BYTES = 100 * 1024 * 1024
TIMEOUT_S = 60
CONNECT_S = 10                     # per address, so a dead one leaves time for the next
HOST_PAUSE_S = 1.5
HOST_STRIKES = 3                   # paywalled or blocked results before a host is skipped
MAX_HOPS = 5
REDIRECTS = (301, 302, 303, 307, 308)
ACCEPT = "application/pdf, text/html;q=0.9, */*;q=0.5"
CHUNK = 65536
PAGE_READ = 2_000_000              # bytes of a page kept for its links
NOT_TRIED = ("europepmc.org", "ebi.ac.uk")               # Europe PMC (lit spec §6.1, §13)
URL_SAFE = "/%:@!$&'()*+,;=-._~"   # what quoting leaves alone in a path (and, with ?, a query), as urllib does
PAGE_LINKS = 3                     # PDF links read from one landing page
CHALLENGE_HEAD = 4096              # characters at a page's start searched for a challenge's words, beside its <title>
CHALLENGE_WORDS = ("captcha", "are you a robot", "are you human", "verify you are human", "checking your browser",
                   "just a moment", "unusual traffic", "attention required")
CHALLENGE_STATUS = (202,)          # lit spec §4.1: a 202 HTML challenge
META_RE = re.compile(r"<meta\b[^<>]*>", re.I)      # [^<>]: an unclosed tag ends at the next <, so a page is read once
NAME_RE = re.compile(r"""\bname\s*=\s*["']?citation_pdf_url\b""", re.I)
CONTENT_RE = re.compile(r"""\bcontent\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
HREF_RE = re.compile(r"""\bhref\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
HOST_RE = re.compile(r"[\w.:-]+")         # a host name (an IDN's letters too) or an IPv6 address: no space, no control
USERINFO_RE = re.compile(r"^([^:/?#]*:[/\\]*)[^/?#]*@")      # a URL urlsplit can't read: scheme, slashes, user@
URL_BREAKS_RE = re.compile(r"[\t\r\n]")                       # urlsplit drops these wherever they are


@dataclass
class Got:
    """One download: its outcome (ok, paywalled, blocked, not-found or error), the URL asked and the last hop's,
    and either a temporary PDF file or a page's HTML. `repeat`: answered earlier in this command, not asked."""
    outcome: str
    url: str
    final: str
    host: str = ""
    http: int | None = None
    note: str = ""
    pdf: Path | None = None
    page: str | None = None
    sha256: str | None = None
    size: int | None = None
    repeat: bool = False
    hops: list[str] = field(default_factory=list)      # every URL asked, in order: the first, then each redirect's


class Body:
    """Where a 2xx answer's body goes as it arrives. One that starts with %PDF goes to a temporary file in `folder`;
    anything else is kept to PAGE_READ bytes when a page is wanted, else only its first chunk (to tell a challenge
    page from a login page). `feed` says whether more is wanted."""

    def __init__(self, folder: Path, page_ok: bool):
        self.folder, self.page_ok = folder, page_ok
        self.kind: str | None = None             # pdf, page or other, once the first 4 bytes are in
        self.head, self.kept = b"", bytearray()
        self.size, self.too_large = 0, False
        self.path: Path | None = None
        self.file = None
        self.sha = hashlib.sha256()

    def feed(self, chunk: bytes) -> bool:
        self.size += len(chunk)
        if self.size > MAX_BYTES:
            self.too_large = True
            return False
        if self.kind is None:
            self.head += chunk
            if len(self.head) < 4:
                return True
            chunk, self.head = self.head, b""
            if chunk.startswith(b"%PDF"):
                self.kind = "pdf"
                self.folder.mkdir(exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=self.folder, prefix=".download-", suffix=".part")
                self.path, self.file = Path(tmp), os.fdopen(fd, "wb")
            else:
                self.kind = "page" if self.page_ok else "other"
        if self.kind == "pdf":
            self.file.write(chunk)
            self.sha.update(chunk)
            return True
        self.kept += chunk[:PAGE_READ - len(self.kept)]
        return self.kind == "page" and len(self.kept) < PAGE_READ

    def close(self) -> None:
        if self.kind is None:                    # under 4 bytes in all
            self.kind, self.kept = "other", bytearray(self.head)
        if self.file is not None:
            self.file.close()
            self.file = None

    def discard(self) -> None:
        self.close()
        if self.path is not None:
            self.path.unlink(missing_ok=True)
            self.path = None


def resolve(host: str) -> list[str]:
    """The host's addresses, in the resolver's order; [] when it doesn't resolve, or under LIT_NO_NETWORK (no lookup).
    The lookup isn't held to a download's 60 s. Replaced in tests."""
    if os.environ.get("LIT_NO_NETWORK"):
        return []
    try:
        return list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError):
        return []


def public(address: str) -> bool:
    """Whether an address may be downloaded from: global, and not multicast, reserved, loopback, link-local,
    site-local, private or unspecified; an IPv6 address that carries an IPv4 one (mapped, 6to4, Teredo) only if that
    one is."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        inner = [ip.ipv4_mapped, ip.sixtofour, ip.teredo[1] if ip.teredo else None]
        if any(x is not None and not public(str(x)) for x in inner):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                                 or getattr(ip, "is_site_local", False) or ip.is_private or ip.is_unspecified)


def doi_url(doi: str) -> str:
    """A DOI's https://doi.org/ link, its #, ? and & (and spaces) percent-encoded."""
    return "https://doi.org/" + urllib.parse.quote(doi, safe="/:;()<>[]._-")


def host_of(url: str) -> str:
    """The URL's host, lower case, without a trailing dot (europepmc.org. is europepmc.org); "" when there is none."""
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def without_userinfo(url: str) -> str:
    """The URL as it is logged and hashed, without a user or password. One whose host part holds an @ keeps only what
    follows its last @ there (urlsplit's netloc, so no port or host check can fail on it); from any other, everything
    from the scheme's colon and slashes (/ or \\) to the last @ before a /, ? or # goes, tabs and line breaks
    first dropped as urlsplit drops them. A URL with no user is returned as given."""
    try:
        u = urllib.parse.urlsplit(url)
        if "@" in u.netloc:
            return urllib.parse.urlunsplit((u.scheme, u.netloc.rpartition("@")[2], u.path, u.query, u.fragment))
    except ValueError:
        pass
    bare = URL_BREAKS_RE.sub("", url)
    cut = USERINFO_RE.sub(r"\1", bare)
    return url if cut == bare else cut


def on_host(url: str, hosts) -> bool:
    h = host_of(url)
    return bool(h) and any(h == x or h.endswith("." + x) for x in hosts)


def is_pdf_url(url: str) -> bool:
    try:
        return urllib.parse.urlsplit(url).path.lower().endswith(".pdf")
    except ValueError:
        return False


def _join(base: str, ref: str) -> str | None:
    """A page's link read against the page's URL; None when it is empty or isn't a URL."""
    ref = html.unescape(ref).strip()
    if not ref:
        return None
    try:
        u = urllib.parse.urljoin(base, ref)
        urllib.parse.urlsplit(u).port                          # noqa: B018 - a bad port raises ValueError
        return u
    except ValueError:
        return None


def pdf_links(base: str, page: str, skip=()) -> list[str]:
    """A landing page's PDF links: up to 3 of its citation_pdf_url meta tags; else up to 3 links ending in .pdf on the
    page's own host. Relative links are read against the page's URL (`base`). An empty link, one that isn't a URL, one
    back to the page (`base` or a URL in `skip`, whatever its #fragment) and one to Europe PMC are skipped, so a page
    whose only meta links were skipped is read for its .pdf links."""
    asked = {urllib.parse.urldefrag(u)[0] for u in (base, *skip)}

    def usable(ref: str) -> str | None:
        u = _join(base, ref)
        return u if u and urllib.parse.urldefrag(u)[0] not in asked and not on_host(u, NOT_TRIED) else None
    links: list[str] = []
    for tag in META_RE.findall(page):
        content = CONTENT_RE.search(tag)
        u = usable(content.group(1) or content.group(2) or "") if NAME_RE.search(tag) and content else None
        if u and u not in links:
            links.append(u)
            if len(links) == PAGE_LINKS:
                return links
    if links:
        return links
    host = host_of(base)
    for m in HREF_RE.finditer(page):
        u = usable(m.group(1) or m.group(2) or "")
        if u and host_of(u) == host and is_pdf_url(u) and u not in links:
            links.append(u)
            if len(links) == PAGE_LINKS:
                break
    return links


def challenge(page: str, status: int) -> bool:
    """Whether a page is a challenge (a captcha, a bot check) by its status (a 202) or by a challenge's words in its
    <title> or its first 4 KB. Asked only of a page without PDF links: a landing page may hold a captcha for its
    comments or its login form."""
    low = page.lower()
    title, start = "", low.find("<title")
    end = low.find(">", start) if start >= 0 else -1
    close = low.find("</title", end) if end >= 0 else -1
    if close >= 0:
        title = low[end + 1:close]
    head = low[:CHALLENGE_HEAD]
    return status in CHALLENGE_STATUS or any(w in head or w in title for w in CHALLENGE_WORDS)


def target(u: urllib.parse.SplitResult) -> str:
    """The request line's path and query, spaces and non-ASCII percent-encoded as urllib's quote does."""
    path = urllib.parse.quote(u.path or "/", safe=URL_SAFE)
    return path + ("?" + urllib.parse.quote(u.query, safe=URL_SAFE + "?") if u.query else "")


class _Pinned(http.client.HTTPConnection):
    """An HTTP connection to the checked addresses, each in turn, the URL's host kept in the Host header. Once
    connected, a watchdog shuts the connection at the deadline, whatever is being waited for: the TLS handshake, the
    headers or the body. It shuts a duplicate of the socket taken at connect time, which reaches the same connection
    once TLS wraps the socket and after http.client has let go of it, and is closed only once the watchdog has
    stopped."""

    def __init__(self, host, port, addresses, deadline):
        super().__init__(host, port, timeout=CONNECT_S)
        self.addresses, self.deadline, self.late = addresses, deadline, False
        self.watchdog: threading.Timer | None = None
        self.copy: socket.socket | None = None

    def _connect_any(self) -> socket.socket:
        last: OSError = OSError("no address")
        for address in self.addresses:
            left = self.deadline - lit_http._monotonic()
            if left <= 0:
                raise TimeoutError("the deadline passed before connecting")
            try:
                sock = socket.create_connection((address, self.port), min(CONNECT_S, left))
            except OSError as e:
                last = e
                continue
            left = max(0.01, self.deadline - lit_http._monotonic())
            sock.settimeout(left)
            self.copy = copy = sock.dup()

            def shut():
                self.late = True
                with contextlib.suppress(OSError):
                    copy.shutdown(socket.SHUT_RDWR)
            self.watchdog = threading.Timer(left, shut)
            self.watchdog.daemon = True
            self.watchdog.start()
            return sock
        raise last

    def connect(self):
        self.sock = self._connect_any()

    def stop_watching(self) -> None:
        """Stop the watchdog, wait for it, and close its copy of the socket; safe to call again."""
        if self.watchdog is not None:
            self.watchdog.cancel()
            self.watchdog.join()
            self.watchdog = None
        if self.copy is not None:
            self.copy.close()
            self.copy = None


class _PinnedTLS(_Pinned):
    """The same over TLS, the certificate checked against the URL's host."""
    default_port = 443

    def connect(self):
        self.sock = ssl.create_default_context().wrap_socket(self._connect_any(), server_hostname=self.host)


def hop(url: str, addresses: list[str], headers: dict, deadline: float, body: Body) -> Raw:
    """One GET for `url` to the checked addresses, never following a redirect: the status and the headers (lower
    case); a 2xx answer's body goes to `body` as it arrives, by the deadline (lit_http._monotonic). Never raises;
    error `too-large`, `timeout` or `incomplete` (the connection closed before Content-Length's bytes came) when the
    body was cut short, else as lit_http.transport. Refused under LIT_NO_NETWORK. Replaced in tests."""
    if os.environ.get("LIT_NO_NETWORK"):
        return Raw(0, b"", {}, "no-network")
    status, got, conn = 0, {}, None
    try:
        u = urllib.parse.urlsplit(url)
        kind = _PinnedTLS if u.scheme == "https" else _Pinned
        conn = kind(u.hostname, u.port or (443 if u.scheme == "https" else 80), addresses, deadline)
        conn.request("GET", target(u), headers=headers)
        resp = conn.getresponse()
        status, got = resp.status, {k.lower(): v for k, v in resp.getheaders()}
        if 200 <= status < 300:
            length = got.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BYTES:
                return Raw(status, b"", got, "too-large")
            wanted = True
            while wanted:
                chunk = resp.read1(CHUNK)
                if not chunk:
                    break
                wanted = body.feed(chunk)
            if wanted and resp.length and not conn.late:          # EOF before Content-Length's bytes
                conn.stop_watching()
                return Raw(status, b"", got, "incomplete")
        conn.stop_watching()
        return Raw(status, b"", got, "timeout" if conn.late else "too-large" if body.too_large else None)
    except (OSError, http.client.HTTPException, ValueError) as e:      # InvalidURL is an HTTPException
        late = conn is not None and conn.late
        if conn is not None:
            conn.stop_watching()
        return Raw(status, b"", got, "timeout" if late else lit_http._kind(e))
    finally:
        if conn is not None:
            conn.stop_watching()
            conn.close()
        body.close()


class Downloader:
    """One command's downloads, for one purpose (fetch, find or inbox): pacing, host skipping, the answers given so
    far (paper, URL) -> outcome, and the log."""

    def __init__(self, store, purpose: str):
        self.store, self.purpose = store, purpose
        self.headers = {"User-Agent": lit_paths.user_agent(), "Accept": ACCEPT}
        self.last: dict[str, float] = {}
        self.strikes: Counter = Counter()
        self.answered: dict[tuple[str, str], str] = {}
        self.refused: set | None = None             # lit_retrieval.refused(), read at the first PDF

    def _pace(self, host: str) -> None:
        wait = self.last.get(host, float("-inf")) + HOST_PAUSE_S - lit_http._monotonic()
        if wait > 0:
            lit_http.wait(wait)
        self.last[host] = lit_http._monotonic()

    def _refuse(self, url: str, current: str) -> str | None:
        """Why a hop may not be asked, or None."""
        try:
            u = urllib.parse.urlsplit(current)
            u.port                                              # noqa: B018 - a bad port raises ValueError
        except ValueError:
            return "not a URL"
        if u.scheme not in ("http", "https") or not u.hostname:
            return "not an http or https URL" + (" (a redirect)" if current != url else "")
        host = host_of(current)
        if not HOST_RE.fullmatch(host):
            return "not a host name"
        if u.username is not None or u.password is not None:
            return "a URL with a user or password"
        if on_host(current, NOT_TRIED):
            return "Europe PMC isn't tried"
        if self.strikes[host] >= HOST_STRIKES:
            return f"{host} skipped: {HOST_STRIKES} paywalled or blocked results in this command"
        return None

    def get(self, url: str, *, paper: str | None = None, page_ok: bool = False) -> Got:
        """Download one URL, checking every hop. A PDF body goes to a temporary file in pdfs/ (Got.pdf); an HTML
        page is returned (Got.page) when `page_ok`, else it is `paywalled`. A URL this paper's tries answered
        earlier in the command isn't asked again (Got.repeat). A 429 is retried (each attempt logged rate-limited),
        then blocked; a 5xx is retried, then an error; a wait that would pass the deadline isn't waited."""
        current, deadline, attempt, hops = url, lit_http._monotonic() + TIMEOUT_S, 0, 0
        asked: list[str] = []
        while True:
            if paper and (paper, current) in self.answered:
                return Got(self.answered[(paper, current)], url, current, host_of(current),
                           note="answered earlier in this command", repeat=True, hops=asked)
            why = self._refuse(url, current)
            host = host_of(current)
            if why:
                return self._end(Got("blocked", url, current, host, note=why), asked)
            if os.environ.get("LIT_NO_NETWORK"):
                return self._end(Got("error", url, current, host, note="no-network"), asked)
            addresses = resolve(host)
            if not addresses:
                return self._end(Got("error", url, current, host, note="dns"), asked)
            if not all(public(a) for a in addresses):
                return self._end(Got("blocked", url, current, host, note=f"{host} has a non-public address"), asked)
            self._pace(host)
            body = Body(self.store.run / "pdfs", page_ok)
            if current not in asked:
                asked.append(current)
            raw = hop(current, addresses, self.headers, deadline, body)
            st = raw.status
            if st in REDIRECTS and raw.headers.get("location"):
                body.discard()
                hops += 1
                if hops > MAX_HOPS:
                    return self._end(Got("error", url, current, host, st, note="too many redirects"), asked)
                try:
                    current = urllib.parse.urljoin(current, raw.headers["location"].strip())
                except ValueError:
                    return self._end(Got("blocked", url, current, host, st, note="not a URL (a redirect)"), asked)
                continue
            if (st == 429 or st >= 500) and attempt < len(lit_http.BACKOFF_S):
                after = lit_http.retry_after(raw.headers)
                wait = after if after is not None and after >= 0 else lit_http.BACKOFF_S[attempt]
                if wait <= lit_http.RETRY_AFTER_MAX_S and lit_http._monotonic() + wait < deadline:
                    body.discard()
                    if st == 429:
                        self.log(Got("rate-limited", url, current, host, st), paper=paper, outcome="rate-limited")
                    lit_http.wait(wait)
                    attempt += 1
                    continue
            got = self._classify(url, current, host, raw, body, asked)
            if got.pdf is None:
                body.discard()
            return self._end(got, asked)

    def _classify(self, url, current, host, raw: Raw, body: Body, asked: list[str]) -> Got:
        st = raw.status
        if raw.error == "too-large" or body.too_large:
            return Got("error", url, current, host, st, note="over the 100 MB cap")
        if raw.error == "timeout":
            return Got("error", url, current, host, st, note="timeout")
        if st == 0:
            return Got("blocked" if raw.error in ("refused", "reset") else "error", url, current, host,
                       note=raw.error or "")
        if raw.error:                                         # incomplete, or a failure after the status line
            return Got("error", url, current, host, st, note=raw.error)
        if st == 429:
            return Got("blocked", url, current, host, st, note="rate-limited by the host")
        if st >= 500:
            return Got("error", url, current, host, st)
        if st in (401, 403):
            return Got("paywalled", url, current, host, st)
        if st in (404, 410):
            return Got("not-found", url, current, host, st)
        if not 200 <= st < 300:
            return Got("error", url, current, host, st)
        if body.kind == "pdf":
            return Got("ok", url, current, host, st, pdf=body.path, sha256=body.sha.hexdigest(), size=body.size)
        text = bytes(body.kept).decode("utf-8", "replace")
        if lit_http._html(text, raw.headers):
            if not pdf_links(current, text, asked) and challenge(text, st):
                return Got("blocked", url, current, host, st, note="a challenge page")
            if body.page_ok:
                return Got("ok", url, current, host, st, page=text)
        return Got("paywalled", url, current, host, st, note="not a PDF: a login or paywall page")

    def _end(self, got: Got, asked: list[str]) -> Got:
        got.hops = list(asked)
        if got.outcome in ("paywalled", "blocked") and got.host:
            self.strikes[got.host] += 1
        return got

    def log(self, got: Got, *, paper: str | None, outcome: str | None = None, service: str = "download",
            note: str | None = None, **extra) -> None:
        """One line in calls.jsonl for a try: the URL asked (never its user or password), the last hop's host when it
        redirected elsewhere."""
        url = without_userinfo(got.url)
        self.store.log_call(service=service, purpose=self.purpose, outcome=outcome or got.outcome,
                            request=lit_http.request_hash("GET", url), url=url, http=got.http, paper=paper,
                            host=got.host if got.host != host_of(got.url) else None, note=note or got.note or None,
                            sha256=got.sha256, size=got.size, **extra)
