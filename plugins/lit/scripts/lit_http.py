"""lit's HTTP layer (lit spec §3, §4, §4.1, §5.1). Every API call goes through Client.call, which answers from the
run's saved responses when it can (`cached`, no budget), paces each service, adds the key and contact email only to
what is sent and keeps them out of what is logged, hashed and saved, classifies OpenAlex's 429s, and logs one
outcome per call. A call a limit stops raises Deferred; the command queues the rest of its work. Every sleep goes
through wait(), which counts the seconds for commands.jsonl. Tests replace `transport` and `_sleep`."""
from __future__ import annotations

import email.utils
import hashlib
import http.client
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_limits  # noqa: E402
import lit_paths  # noqa: E402
from lit_paths import scrub  # noqa: E402

PAUSE_S = {"openalex": 0.25, "crossref": 1.0, "crossref-doi": 0.2, "s2": 3.0, "s2-key": 1.1, "pubmed": 0.4,
           "arxiv": 3.0}
TIMEOUT_S = 30
BACKOFF_S = (2.0, 5.0, 10.0)       # waits before the retries of a 429 (other than OpenAlex's burst) or a 5xx
RETRY_AFTER_MAX_S = 60
MAX_BODY = 20 * 1024 * 1024
SECRET_PARAMS = ("mailto", "email", "api_key")


@dataclass
class Raw:
    """One answer. Status 0 when none came, with `error`: no-network, timeout, dns, refused, reset or an exception's
    name."""
    status: int
    body: bytes
    headers: dict = field(default_factory=dict)
    error: str | None = None


@dataclass
class Reply:
    outcome: str
    status: int
    data: object = None
    request: str = ""
    cached: bool = False
    note: str = ""

    @property
    def found(self) -> bool:
        return self.outcome in ("ok", "cached") and 200 <= self.status < 300


class Deferred(Exception):
    """A call a limit stopped (lit spec §4.1 `deferred`): the service, why, when it may go again (None: no sentinel,
    due in 10 minutes), whether the budget stopped it, whether it was never tried (its service was already deferred
    in this command, so it isn't a failure), and the rest of the work (set by the command)."""

    def __init__(self, service: str, reason: str, until=None, *, budget: bool = False, untried: bool = False):
        super().__init__(f"{service}: {reason}")
        self.service, self.reason, self.until, self.budget, self.untried = service, reason, until, budget, untried
        self.work: dict | None = None


class Stopped(Exception):
    """A strand page that failed (an error, a block, or an answer of an unexpected shape): the strand stops there
    instead of ending "done", and its rest is queued like a deferral, as a failure, with exit 2 (lit spec §4).
    `status`: the HTTP status of the answer that failed, 0 when none came (no network, a host that can't be reached)
    or when nothing was sent (a key refused earlier in the command)."""
    error, budget, untried, until = True, False, False, None

    def __init__(self, service: str, reason: str, status: int = 0):
        super().__init__(f"{service}: {reason}")
        self.service, self.reason, self.status = service, reason, status
        self.work: dict | None = None


def _why(reply: "Reply") -> str:
    why = f"{reply.outcome} (HTTP {reply.status})" if reply.status else reply.outcome
    return f"{why}: {reply.note}" if reply.note else why


def page_data(reply: "Reply", service: str, kind=dict):
    """A strand page's data: None at the end of results (not-found); Stopped for anything that failed."""
    if reply.outcome == "not-found":
        return None
    if not reply.found:
        raise Stopped(service, _why(reply), reply.status)
    if not isinstance(reply.data, kind):
        raise Stopped(service, "an answer of an unexpected shape")
    return reply.data


def answered(reply: "Reply", service: str) -> None:
    """A lookup that must answer before anything is written (verify and ingest, lit spec §5.3): a 404 or an empty
    result is an answer; a call that failed (an error, a block, a timeout, another 4xx, a refused key,
    LIT_NO_NETWORK) raises Stopped, so the row or find is queued as a failure."""
    if reply.outcome not in ("ok", "cached", "not-found"):
        raise Stopped(service, _why(reply), reply.status)


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


_waited = 0.0


def wait(seconds: float) -> None:
    """Every sleep lit takes in a run's command: slept through _sleep (which tests replace), then counted for
    commands.jsonl. A sleep cut short by an exception (SIGTERM's SystemExit) counts only the time it slept, at most
    the seconds planned."""
    global _waited
    planned, t0 = max(0.0, seconds), _monotonic()
    try:
        _sleep(seconds)
    except BaseException:
        _waited += min(planned, max(0.0, _monotonic() - t0))
        raise
    _waited += planned


def waited() -> float:
    return _waited


def _monotonic() -> float:
    return time.monotonic()


def _kind(e) -> str:
    if isinstance(e, TimeoutError):
        return "timeout"
    if isinstance(e, socket.gaierror):
        return "dns"
    if isinstance(e, ConnectionRefusedError):
        return "refused"
    if isinstance(e, ConnectionResetError):
        return "reset"
    return type(e).__name__


def transport(method: str, url: str, headers: dict, body: bytes | None = None) -> Raw:
    """One request; never raises. Refused under LIT_NO_NETWORK."""
    if os.environ.get("LIT_NO_NETWORK"):
        return Raw(0, b"", {}, "no-network")
    try:
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310 - https to the named APIs
            return Raw(r.status, r.read(MAX_BODY), {k.lower(): v for k, v in r.headers.items()})
    except urllib.error.HTTPError as e:
        try:
            data = e.read(65536)
        except (OSError, http.client.HTTPException):
            data = b""
        return Raw(e.code, data, {k.lower(): v for k, v in (e.headers or {}).items()})
    except urllib.error.URLError as e:
        return Raw(0, b"", {}, _kind(e.reason))
    except (OSError, http.client.HTTPException, ValueError) as e:
        return Raw(0, b"", {}, _kind(e))


def clean_url(url: str, params: dict) -> str:
    """The URL as logged and hashed: without mailto, email or api_key."""
    kept = {k: v for k, v in params.items() if k not in SECRET_PARAMS}
    return url + ("?" + urllib.parse.urlencode(kept) if kept else "")


def request_hash(method: str, clean: str, body: bytes | None = None) -> str:
    return hashlib.sha256(lit_paths.utf8_safe(f"{method} {clean}\n").encode() + (body or b"")).hexdigest()


def _html(text: str, headers: dict) -> bool:
    return "text/html" in str(headers.get("content-type", "")) or \
        text.lstrip()[:15].lower().startswith(("<!doctype html", "<html"))


def _count(count, data):
    try:
        return count(data) if count and data is not None else None
    except (TypeError, KeyError, AttributeError):
        return None


class Client:
    """One command's calls."""

    def __init__(self, store, settings: dict):
        self.store, self.settings = store, settings
        self.secrets = lit_paths.secrets()
        self.agent = lit_paths.user_agent()
        self.openalex_key = os.environ.get("OPENALEX_API_KEY") or None
        self.s2_key = os.environ.get("S2_API_KEY") or None
        self.last: dict[str, float] = {}             # service -> when its last call went
        self.stopped: dict[str, str] = {}            # service -> why: an API's 401 or 403, for the rest of the command
        self.blocked: dict[str, Deferred] = {}       # service -> its deferral, for the rest of the command
        self.burst_waited = 0.0
        self.last_request: str | None = None

    def call(self, service: str, url: str, params: dict | None = None, *, purpose: str, pause: str | None = None,
             cost: str = "single", method: str = "GET", body=None, parse=json.loads, count=None, total=None,
             fault=None, paper: str | None = None, save: bool = True) -> Reply:
        """One API call. `pause` names a PAUSE_S entry (default: the service's); `cost` is OpenAlex's kind (single
        or list); `parse` reads the body (json.loads, ET.fromstring, or None for text); `count(data)` is logged, and
        a count of 0 is `not-found`; `total(data)`, the results the service reports for a search, is logged too, so
        status.md can tell a paging limit from the end of the results. `fault(data)` names an error a 2xx answer
        reports inside it (PubMed's ERROR, an arXiv page empty before the end): logged `error` and never saved, so a
        rerun asks again. `save=False` neither answers from nor writes responses/ (a cursor page, whose cursor
        expires)."""
        params = dict(params or {})
        data_bytes = None if body is None else json.dumps(body).encode("utf-8")
        clean = clean_url(url, params)
        request = self.last_request = request_hash(method, clean, data_bytes)

        def log(outcome, http=None, **extra):
            self.store.log_call(service=service, purpose=purpose, outcome=outcome, request=request, url=clean,
                                http=http, paper=paper, **extra)

        saved = self.store.response(request) if save else None
        if saved is not None:
            good = 200 <= saved["http"] < 300
            data = (parse(saved["body"]) if parse else saved["body"]) if good else None
            log("cached", saved["http"], count=_count(count, data), total=_count(total, data))
            return Reply("cached", saved["http"], data, request, cached=True)
        if service in self.stopped:
            log("error", note=self.stopped[service])
            return Reply("error", 0, None, request, note=self.stopped[service])
        if service in self.blocked:
            d = self.blocked[service]
            log("deferred", note=f"{d.reason} (earlier in this command)")
            raise Deferred(d.service, d.reason, d.until, budget=d.budget, untried=True)
        if service == "openalex":
            until = lit_limits.sentinel(self.openalex_key)
            if until is not None:
                self._defer(log, service, "daily limit", until, budget=True)
            until = lit_limits.unaffordable(self.openalex_key, cost)
            if until is not None:            # not into self.blocked: a single-record lookup (cost 0) can still go
                log("deferred", note="budget too low for this call")
                raise Deferred(service, "budget too low for this call", until, budget=True)
        send = dict(params)
        if service == "openalex" and self.openalex_key:
            send["api_key"] = self.openalex_key
        if service in ("openalex", "crossref") and self.settings.get("contact_email"):
            send["mailto"] = self.settings["contact_email"]
        full = url + ("?" + urllib.parse.urlencode(send) if send else "")
        headers = {"User-Agent": self.agent, "Accept": "application/json, application/xml;q=0.9, */*;q=0.5"}
        if service == "s2" and self.s2_key:
            headers["x-api-key"] = self.s2_key
        if data_bytes is not None:
            headers["Content-Type"] = "application/json"
        attempt = 0
        while True:
            self._pace(service, pause)
            raw = transport(method, full, headers, data_bytes)
            text = scrub(raw.body.decode("utf-8", "replace"), self.secrets)
            st = raw.status
            kind = lit_limits.classify_429(text, raw.headers) if st == 429 and service == "openalex" else "other"
            if service == "openalex" and (200 <= st < 300 or kind == "daily"):   # a burst's -remaining isn't the day's
                lit_limits.note_budget(self.openalex_key, raw.headers, cost if 200 <= st < 300 else None)
            if 200 <= st < 300 and _html(text, raw.headers) and (st == 202 or "captcha" in text.lower()):
                log("blocked", st, note="a challenge page")
                return Reply("blocked", st, None, request)
            if 200 <= st < 300 or st == 404:
                data = None
                if st != 404:
                    try:
                        data = parse(text) if parse else text
                    except (ValueError, ET.ParseError):
                        log("error", st, note="malformed response")
                        return Reply("error", st, None, request)
                    problem = str(_count(fault, data) or "")[:200]
                    if problem:
                        log("error", st, note=problem)
                        return Reply("error", st, None, request, note=problem)
                if save:
                    self.store.save_response(request, st, text)
                n = _count(count, data)
                outcome = "not-found" if st == 404 or n == 0 else "ok"        # a search with no results: not-found
                log(outcome, st, count=n, total=_count(total, data))
                return Reply(outcome, st, data, request)
            if st == 410:
                log("not-found", st)
                return Reply("not-found", st, None, request)
            if st == 429 or st >= 500:
                if kind == "daily":
                    self._defer(log, service, "daily limit", lit_limits.set_sentinel(self.openalex_key, raw.headers),
                                budget=True, http=st)
                if kind == "burst":
                    burst = lit_limits.burst_wait(text)
                    if self.burst_waited + burst > lit_limits.BURST_CAP_S:
                        self._defer(log, service, "burst limit past the 5-minute wait", None, http=st)
                    log("rate-limited", st, note=f"burst: waiting {burst} s")
                    self.burst_waited += burst
                    wait(burst)
                    continue
                until = self._retry_until(raw.headers)
                if until is not None:                  # the service asks for longer than a command waits
                    self._defer(log, service, f"HTTP {st}, Retry-After past {RETRY_AFTER_MAX_S} s", until, http=st)
                if attempt < len(BACKOFF_S):
                    if st == 429:
                        log("rate-limited", st)            # one line per attempt; a 5xx retry logs nothing
                    wait(self._retry_wait(raw.headers, attempt))
                    attempt += 1
                    continue
                self._defer(log, service, f"HTTP {st} after retries", None, http=st)
            if st in (401, 403):
                self.stopped[service] = f"{service} refused the request ({st}); check its key"
                log("error", st, note=self.stopped[service])
                return Reply("error", st, None, request, note=self.stopped[service])
            if st == 0:
                if raw.error in ("timeout", "reset") and attempt == 0:
                    attempt += 1
                    continue
                outcome = "blocked" if raw.error in ("refused", "reset") else "error"
                log(outcome, note=raw.error)
                return Reply(outcome, 0, None, request, note=raw.error or "")
            log("error", st)
            return Reply("error", st, None, request)

    def _defer(self, log, service, reason, until, *, budget=False, http=None):
        log("deferred", http, note=reason)
        d = Deferred(service, reason, until, budget=budget)
        self.blocked[service] = d
        raise d

    def _pace(self, service: str, pause: str | None) -> None:
        key = pause or ("s2-key" if service == "s2" and self.s2_key else service)
        left = self.last.get(service, float("-inf")) + PAUSE_S[key] - _monotonic()
        if left > 0:
            wait(left)
        self.last[service] = _monotonic()

    @staticmethod
    def _retry_wait(headers: dict, attempt: int) -> float:
        after = retry_after(headers)
        return after if after is not None and after >= 0 else BACKOFF_S[attempt]

    @staticmethod
    def _retry_until(headers: dict):
        """A Retry-After longer than the in-command wait cap: when the call, queued at once, is due; else None."""
        after = retry_after(headers)
        return lit_limits._now() + timedelta(seconds=after) if after is not None and after > RETRY_AFTER_MAX_S \
            else None


def retry_after(headers: dict) -> float | None:
    """Retry-After in seconds, given as seconds or as an HTTP date; None without one."""
    value = (headers or {}).get("retry-after")
    seconds = lit_limits._int(value)
    if seconds is not None:
        return seconds
    try:
        when = email.utils.parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    return (when - lit_limits._now()).total_seconds()
