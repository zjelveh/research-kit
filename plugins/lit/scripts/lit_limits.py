"""OpenAlex's limits (lit spec §5.1): the 429 classifier, the budget and the limit sentinel, kept per key.

A budget belongs to a key, so its files are named by the first 12 hex digits of the key's SHA-256 (`nokey` without
one); the key itself is never written. lit_http uses this for searches, and lit_lookup for the kit's lookup."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_paths import state_dir  # noqa: E402

BURST_RE = re.compile(r"retry in \d+ seconds|every 5 minutes|budget is unchanged", re.I)
DAILY_RE = re.compile(r"budget|credit|quota|daily|insufficient|exceeded", re.I)
BURST_DEFAULT_S, BURST_MAX_S = 30, 300     # one burst wait: N+2 s, 30 s without an N, at most 300
BURST_CAP_S = 300                          # a command's burst waits in total
COST = {"single": 0, "list": 10}           # OpenAlex's costs as of 2026-12; a call's fall in -remaining wins


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _int(v) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _lower(headers) -> dict:
    return {str(k).lower(): v for k, v in (headers or {}).items()}


def _when(text) -> datetime | None:
    try:
        when = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else None


def key_tag(key: str | None) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12] if key else "nokey"


def _path(kind: str, key: str | None) -> Path:
    return state_dir() / f"openalex-{kind}-{key_tag(key)}.json"


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def classify_429(body: str, headers) -> str:
    """'burst', 'daily' or 'other', tried in that order (lit spec §5.1)."""
    h = _lower(headers)
    if BURST_RE.search(body or ""):
        return "burst"
    remaining, retry_after = _int(h.get("x-ratelimit-remaining")), _int(h.get("retry-after"))
    if (remaining is not None and remaining <= 0) or (retry_after is not None and retry_after > 120) \
            or DAILY_RE.search(body or ""):
        return "daily"
    return "other"


def burst_wait(body: str) -> int:
    m = re.search(r"retry in (\d+) seconds", body or "", re.I)
    return min(BURST_MAX_S, int(m.group(1)) + 2) if m else BURST_DEFAULT_S


def budget(key: str | None) -> dict | None:
    return _read(_path("budget", key))


def stale(b: dict) -> bool:
    """A budget from an earlier window: its reset has passed, or it was checked before the last midnight UTC (the
    budget is daily, so one without a reset time doesn't outlast its day)."""
    now, reset, checked = _now(), _when(b.get("reset")), _when(b.get("checked"))
    return (reset is not None and reset <= now) or checked is None or \
        checked < now.replace(hour=0, minute=0, second=0, microsecond=0)


def note_budget(key: str | None, headers, kind: str | None = "list") -> None:
    """Save x-ratelimit-limit, -remaining, -remaining-usd and -reset after an OpenAlex call, and learn the cost of a
    call of this kind from the fall in -remaining since the last call in the same budget window. Callers note only a
    2xx reply or a daily 429 (a burst 429's -remaining can read 0 while the day's budget is fine), and pass a kind
    only for a 2xx reply: after a 429, the fall can be someone else's spending on the same key."""
    h = _lower(headers)
    remaining = _int(h.get("x-ratelimit-remaining"))
    if remaining is None:
        return
    old = budget(key) or {}
    costs = dict(old.get("costs") or {})
    before = _int(old.get("remaining"))
    if kind and before is not None and remaining <= before and not stale(old):
        costs[kind] = before - remaining
    reset = _int(h.get("x-ratelimit-reset"))
    _write(_path("budget", key), {
        "checked": _now().isoformat(timespec="seconds"), "limit": _int(h.get("x-ratelimit-limit")),
        "remaining": remaining, "remaining_usd": h.get("x-ratelimit-remaining-usd"),
        "reset": (_now() + timedelta(seconds=reset)).isoformat(timespec="seconds") if reset is not None else None,
        "costs": costs})


def cost(key: str | None, kind: str) -> int:
    learned = _int(((budget(key) or {}).get("costs") or {}).get(kind))
    return COST[kind] if learned is None else learned


def next_midnight(now: datetime) -> datetime:
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=30, microsecond=0)


def set_sentinel(key: str | None, headers) -> datetime:
    """The daily limit: until reset = now + x-ratelimit-reset (else the next midnight UTC + 30 s), every OpenAlex call
    for this key, in every run, queues at once."""
    reset = _int(_lower(headers).get("x-ratelimit-reset"))
    until = (_now() + timedelta(seconds=reset) if reset and reset > 0 else next_midnight(_now())).replace(microsecond=0)
    _write(_path("limit", key), {"until": until.isoformat(timespec="seconds"),
                                 "set": _now().isoformat(timespec="seconds")})
    return until


def sentinel(key: str | None) -> datetime | None:
    """The limit's reset time while it holds; None (and the file removed) once it has passed."""
    path = _path("limit", key)
    until = _when((_read(path) or {}).get("until"))
    if until is None or until <= _now():
        with contextlib.suppress(OSError):
            path.unlink()
        return None
    return until


def unaffordable(key: str | None, kind: str) -> datetime | None:
    """The budget's reset when the last known budget can't cover a call of this kind; else None. No sentinel: a call
    that costs nothing can still go."""
    b = budget(key) or {}
    remaining, need, reset = _int(b.get("remaining")), cost(key, kind), _when(b.get("reset"))
    if remaining is None or need <= 0 or remaining >= need or stale(b):
        return None
    return reset or next_midnight(_now())
