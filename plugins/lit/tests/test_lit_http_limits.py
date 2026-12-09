"""lit_http's limits (lit spec §5.1, §4.1): bursts, the daily limit, the budget, other 429s and 5xx, deferral."""
from datetime import datetime, timedelta, timezone

import pytest

import lit_http
import lit_limits
import lit_paths
import lit_store
from lit_fake import make_run, ok, status
from lit_http import Client, Deferred
from lit_store import Store

WORKS = "https://api.openalex.org/works"
S2 = "https://api.semanticscholar.org/graph/v1/paper/search"


@pytest.fixture
def store(tmp_path):
    with Store.open(make_run(tmp_path), "search") as s:
        yield s


def ask(c, q="w"):
    return c.call("openalex", WORKS, {"search": q}, purpose="s1", cost="list")


def outcomes(store):
    return [x["outcome"] for x in store.calls()]


def test_a_burst_429_waits_and_retries(store, net):
    net.add("api.openalex.org", "/works", [status(429, "Please retry in 4 seconds"), ok({"results": []})])
    assert ask(Client(store, lit_paths.settings())).outcome == "ok" and 6 in net.sleeps
    assert outcomes(store) == ["rate-limited", "ok"]


def test_bursts_past_five_minutes_defer_without_a_sentinel(store, net):
    net.add("api.openalex.org", "/works", status(429, "retry in 200 seconds"))
    with pytest.raises(Deferred) as e:
        ask(Client(store, lit_paths.settings()))
    assert e.value.service == "openalex" and e.value.until is None and not e.value.budget
    assert sum(w for w in net.sleeps if w >= 1) <= lit_limits.BURST_CAP_S and lit_limits.sentinel(None) is None
    assert outcomes(store) == ["rate-limited", "deferred"]


def test_a_daily_limit_writes_the_sentinel_and_later_calls_queue_without_contact(store, net, tmp_path):
    net.add("api.openalex.org", "/works", status(429, "Insufficient budget", {"x-ratelimit-reset": "7200"}))
    c = Client(store, lit_paths.settings())
    with pytest.raises(Deferred) as e:
        ask(c)
    assert e.value.budget and e.value.until == lit_limits.sentinel(None)
    with pytest.raises(Deferred) as later:
        ask(c, "other")                                        # the rest of this command
    assert later.value.untried and not e.value.untried         # never tried: not a failure in the queue
    with Store.open(make_run(tmp_path / "second"), "search") as other:   # and every other run until the reset
        with pytest.raises(Deferred):
            ask(Client(other, lit_paths.settings()), "third")
    assert net.count() == 1


def test_a_budget_that_cannot_cover_a_list_call_defers_it_but_not_a_lookup(store, net):
    lit_limits.note_budget(None, {"x-ratelimit-remaining": "3", "x-ratelimit-reset": "600"}, "list")
    net.add("api.openalex.org", "/works", ok({"id": "W1"}))
    c = Client(store, lit_paths.settings())
    with pytest.raises(Deferred) as e:
        ask(c)
    assert e.value.budget and e.value.until is not None and net.count() == 0 and lit_limits.sentinel(None) is None
    single = c.call("openalex", f"{WORKS}/https://doi.org/10.1/x", purpose="verify")    # the same command
    assert single.outcome == "ok"


def test_another_openalex_429_backs_off_then_defers(store, net):
    net.add("api.openalex.org", "/works", status(429, "Too Many Requests"))
    with pytest.raises(Deferred) as e:
        ask(Client(store, lit_paths.settings()))
    assert not e.value.budget and [w for w in net.sleeps if w >= 1] == list(lit_http.BACKOFF_S)
    assert outcomes(store) == ["rate-limited"] * 3 + ["deferred"]


def test_a_lasting_s2_429_honors_retry_after_and_defers_for_the_command(store, net):
    net.add("api.semanticscholar.org", "/graph", status(429, "", {"retry-after": "7"}))
    c = Client(store, lit_paths.settings())
    with pytest.raises(Deferred) as e:
        c.call("s2", S2, {"query": "w"}, purpose="s3")
    assert e.value.service == "s2" and [w for w in net.sleeps if w >= 4] == [7, 7, 7]
    with pytest.raises(Deferred):
        c.call("s2", S2, {"query": "other"}, purpose="s3")
    assert net.count() == 4


def test_a_5xx_after_retries_is_deferred_not_an_error(store, net):
    net.add("api.crossref.org", "/works", [status(503), status(502), status(500), status(503)])
    with pytest.raises(Deferred) as e:
        Client(store, lit_paths.settings()).call("crossref", "https://api.crossref.org/works", {"query": "w"},
                                                 purpose="s4", pause="crossref")
    assert e.value.reason == "HTTP 503 after retries" and outcomes(store) == ["deferred"]


def test_the_cost_is_learned_from_replies_and_not_from_a_429(store, net):
    net.add("api.openalex.org", "/works", [
        ok({"results": []}, {"x-ratelimit-remaining": "500", "x-ratelimit-reset": "600"}),
        ok({"results": []}, {"x-ratelimit-remaining": "480", "x-ratelimit-reset": "600"}),
        status(429, "Insufficient budget", {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "600"})])
    c = Client(store, lit_paths.settings())
    ask(c, "a")
    ask(c, "b")
    assert lit_limits.budget(None)["remaining"] == 480 and lit_limits.cost(None, "list") == 20
    with pytest.raises(Deferred):
        ask(c, "c")
    assert lit_limits.budget(None)["remaining"] == 0 and lit_limits.cost(None, "list") == 20


def test_the_burst_cap_holds_across_calls_in_one_command(store, net):
    net.add("api.openalex.org", "/works", [status(429, "retry in 198 seconds"), ok({"results": [{"id": "W1"}]}),
                                           status(429, "retry in 198 seconds")])
    c = Client(store, lit_paths.settings())
    assert ask(c, "a").outcome == "ok"
    with pytest.raises(Deferred):
        ask(c, "b")                                            # 200 s more would pass the 5-minute cap
    assert [w for w in net.sleeps if w >= 1] == [200]


NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("after,due", [("3600", NOW + timedelta(hours=1)),
                                       ("Wed, 09 Dec 2026 17:00:00 GMT", NOW + timedelta(hours=2)),
                                       ("7", None)])
def test_a_retry_after_past_the_wait_cap_is_the_queued_entrys_due_time(store, net, monkeypatch, after, due):
    monkeypatch.setattr(lit_limits, "_now", lambda: NOW)
    monkeypatch.setattr(lit_store, "_now", lambda: NOW)
    net.add("api.semanticscholar.org", "/graph", status(429, "", {"retry-after": after}))
    with pytest.raises(Deferred) as e:
        Client(store, lit_paths.settings()).call("s2", S2, {"query": "w"}, purpose="s3")
    assert e.value.until == due
    e.value.work = {"command": "search", "strand": "s3"}
    store.defer(e.value)
    assert store.queue()[0]["due"] == lit_store.iso(due or NOW + lit_store.WAIT)


def test_secrets_stay_out_on_the_retry_and_429_paths(store, net, monkeypatch, capsys):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-123")
    lit_paths.config_dir().mkdir(parents=True, exist_ok=True)
    (lit_paths.config_dir() / "settings.toml").write_text('contact_email = "someone@example.org"\n')
    net.add("api.openalex.org", "/works", [lambda req: status(429, f"Please retry in 1 seconds ({req['url']})"),
                                           lambda req: status(503, req["url"]),
                                           lambda req: ok({"echo": req["url"]})])
    net.add("api.crossref.org", "/works", lambda req: status(429, req["url"], {"retry-after": "1"}))
    c = Client(store, lit_paths.settings())
    assert ask(c).outcome == "ok"
    with pytest.raises(Deferred) as e:
        c.call("crossref", "https://api.crossref.org/works", {"query": "w"}, purpose="s4", pause="crossref")
    assert sorted({x["outcome"] for x in store.calls()}) == ["deferred", "ok", "rate-limited"]
    written = (store.run / "calls.jsonl").read_text() + "".join(
        p.read_text() for p in (store.run / "responses").iterdir())
    shown = "".join(capsys.readouterr()) + str(e.value) + e.value.reason
    for secret in ("k-secret-123", "someone@example.org", "someone%40example.org"):
        assert secret not in written and secret not in shown, secret


@pytest.mark.parametrize("after,requests", [("3600", 1), ("Wed, 09 Dec 2026 17:00:00 GMT", 1), ("61", 1), ("7", 4)])
def test_a_retry_after_past_the_wait_cap_is_queued_at_once(store, net, monkeypatch, after, requests):
    monkeypatch.setattr(lit_limits, "_now", lambda: NOW)
    net.add("api.crossref.org", "/works", status(503, "", {"retry-after": after}))
    with pytest.raises(Deferred) as e:
        Client(store, lit_paths.settings()).call("crossref", "https://api.crossref.org/works", {"query": "w"},
                                                 purpose="s4", pause="crossref")
    assert net.count() == requests and [w for w in net.sleeps if w >= 4] == [7] * (requests - 1)
    assert e.value.reason == ("HTTP 503 after retries" if requests > 1 else "HTTP 503, Retry-After past 60 s")
