"""OpenAlex's limits (lit spec §5.1): the 429 classifier, the budget and the sentinel, per key."""
from datetime import datetime, timedelta, timezone

import pytest

import lit_limits
import lit_paths

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def now(monkeypatch):
    monkeypatch.setattr(lit_limits, "_now", lambda: NOW)


@pytest.mark.parametrize("body,headers,kind", [
    ("Rate limit exceeded. Please retry in 12 seconds.", {}, "burst"),
    ("New accounts may spend $0.10 every 5 minutes; your daily budget is unchanged.",
     {"x-ratelimit-remaining": "0"}, "burst"),
    ("Insufficient budget for this request", {}, "daily"),
    ("", {"x-ratelimit-remaining": "0"}, "daily"),
    ("", {"X-RateLimit-Remaining": "-3"}, "daily"),
    ("", {"retry-after": "3600"}, "daily"),
    ("Daily credit quota exceeded", {}, "daily"),
    ("", {"retry-after": "30"}, "other"),
    ("Too Many Requests", {"x-ratelimit-remaining": "5"}, "other"),
])
def test_the_classifier_in_its_order(body, headers, kind):
    assert lit_limits.classify_429(body, headers) == kind


@pytest.mark.parametrize("body,wait", [("retry in 12 seconds", 14), ("retry in 900 seconds", 300),
                                       ("every 5 minutes", 30)])
def test_the_burst_wait(body, wait):
    assert lit_limits.burst_wait(body) == wait


def test_budget_files_are_named_per_key_and_never_hold_it():
    lit_limits.note_budget("key-one", {"x-ratelimit-remaining": "900", "x-ratelimit-limit": "1000",
                                       "x-ratelimit-reset": "60"})
    lit_limits.note_budget("key-two", {"x-ratelimit-remaining": "5"})
    lit_limits.note_budget(None, {"x-ratelimit-remaining": "7"})
    names = sorted(p.name for p in lit_paths.state_dir().iterdir())
    tag = lit_limits.key_tag("key-one")
    assert len(tag) == 12 and tag != lit_limits.key_tag("key-two") and lit_limits.key_tag(None) == "nokey"
    assert f"openalex-budget-{tag}.json" in names and "openalex-budget-nokey.json" in names and len(names) == 3
    b = lit_limits.budget("key-one")
    assert (b["remaining"], b["limit"]) == (900, 1000)
    assert b["reset"] == (NOW + timedelta(seconds=60)).isoformat(timespec="seconds")
    assert "key-one" not in "".join(p.read_text() for p in lit_paths.state_dir().iterdir())


def test_a_response_without_budget_headers_changes_nothing():
    lit_limits.note_budget("k", {})
    assert lit_limits.budget("k") is None


def test_the_sentinel_holds_until_its_reset(monkeypatch):
    until = lit_limits.set_sentinel("k", {"x-ratelimit-reset": "3600"})
    assert until == NOW + timedelta(seconds=3600) and lit_limits.sentinel("k") == until
    assert lit_limits.sentinel("other-key") is None and lit_limits.sentinel(None) is None
    monkeypatch.setattr(lit_limits, "_now", lambda: until + timedelta(seconds=1))
    assert lit_limits.sentinel("k") is None and not list(lit_paths.state_dir().glob("openalex-limit-*"))


def test_without_a_reset_header_the_sentinel_lasts_to_midnight_utc_and_30_seconds():
    assert lit_limits.set_sentinel(None, {}) == datetime(2026, 12, 10, 0, 0, 30, tzinfo=timezone.utc)


def test_the_cost_falls_back_to_the_table_and_learns_from_the_headers():
    assert lit_limits.cost("k", "list") == 10 and lit_limits.cost("k", "single") == 0
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "100", "x-ratelimit-reset": "600"}, "list")
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "75", "x-ratelimit-reset": "600"}, "list")
    assert lit_limits.cost("k", "list") == 25                    # the fall wins over the table


def test_a_429_teaches_no_cost():
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "4000", "x-ratelimit-reset": "600"}, "list")
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "600"}, None)   # a 429's headers
    assert lit_limits.budget("k")["costs"] == {} and lit_limits.budget("k")["remaining"] == 0
    assert lit_limits.cost("k", "list") == 10


def test_a_list_call_the_budget_cannot_cover_waits_for_the_reset_without_a_sentinel():
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "4", "x-ratelimit-reset": "120"}, "list")
    assert lit_limits.unaffordable("k", "single") is None
    assert lit_limits.unaffordable("k", "list") == NOW + timedelta(seconds=120)
    assert lit_limits.sentinel("k") is None


def test_a_budget_without_a_reset_goes_stale_at_midnight_utc(monkeypatch):
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "4"}, "list")             # no reset header
    assert lit_limits.unaffordable("k", "list") == datetime(2026, 12, 10, 0, 0, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(lit_limits, "_now", lambda: datetime(2026, 12, 10, 0, 5, tzinfo=timezone.utc))
    assert lit_limits.unaffordable("k", "list") is None                            # checked before midnight
    lit_limits.note_budget("k", {"x-ratelimit-remaining": "2"}, "list")             # a new day: no cost learned
    assert lit_limits.cost("k", "list") == 10
