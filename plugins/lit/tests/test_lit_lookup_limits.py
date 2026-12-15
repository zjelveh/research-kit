"""The lookup's OpenAlex 429s through lit's classifier and sentinel (lit spec §5.1, §7), with the moved tests'
replayed network."""
import urllib.request

import lit_kit  # noqa: F401
import lit_limits
import lit_lookup as bib_lookup
import lit_paths
from test_lit_lookup import EVERY_VERDICT, every_verdict_net, online, project, run, summary  # noqa: F401

GOOD = EVERY_VERDICT.split("@article{late")[0]


def answers(net, *first):
    """`net`, after these (status, body, headers) answers to OpenAlex."""
    queue = list(first)

    def fetch(url, params, headers):
        if queue and "openalex" in url:
            status, body, h = queue.pop(0)
            return bib_lookup.Response(status, body, h)
        return net(url, params, headers)
    return fetch


def test_a_burst_429_waits_and_retries(tmp_path, capsys, online, monkeypatch):
    waits = []
    monkeypatch.setattr(bib_lookup, "_sleep", waits.append)
    online(answers(every_verdict_net(), (429, "Too many requests: retry in 7 seconds", {})))
    code, out, _ = run(project(tmp_path, GOOD), capsys)
    assert code == 0 and "1 verified" in summary(out)
    assert 9 in waits and not [w for w in waits if w in bib_lookup.BACKOFF_S]


def test_bursts_past_five_minutes_leave_the_rest_unchecked(tmp_path, capsys, online, monkeypatch):
    waits = []
    monkeypatch.setattr(bib_lookup, "_sleep", waits.append)
    online(answers(every_verdict_net(), *[(429, "retry in 100 seconds", {})] * 10))
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2 and "unchecked: good: api.openalex.org rate-limited" in out.splitlines()
    assert sum(w for w in waits if w >= 1) <= lit_limits.BURST_CAP_S


def test_a_daily_limit_sets_the_sentinel_and_the_next_run_asks_nothing(tmp_path, capsys, online):
    net = every_verdict_net()
    online(answers(net, (429, "", {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "3600"})))
    code, out, _ = run(project(tmp_path, EVERY_VERDICT), capsys)
    assert code == 2 and lit_limits.sentinel(None) is not None
    assert any(line.startswith("lookup: ") and "free daily budget" in line for line in out.splitlines())
    calls = []

    def counting(url, params, headers):
        calls.append(url)
        return net(url, params, headers)
    online(counting)
    code, out, _ = run(project(tmp_path / "b", EVERY_VERDICT), capsys)
    assert code == 2 and not [c for c in calls if "openalex" in c]          # queued at once, without asking
    assert ("unchecked: good: OpenAlex's free daily budget for this network is used up (it resets at midnight UTC)"
            in out.splitlines())


def test_the_budget_headers_are_saved(tmp_path, capsys, online):
    net = every_verdict_net()

    def fetch(url, params, headers):
        status, body = net(url, params, headers)
        return bib_lookup.Response(status, body, {"x-ratelimit-remaining": "990", "x-ratelimit-limit": "1000"})
    online(fetch)
    run(project(tmp_path, GOOD), capsys)
    assert lit_limits.budget(None)["remaining"] == 990


def test_the_contact_email_goes_to_openalex_and_never_to_arxiv(tmp_path, capsys, online):
    lit_paths.config_dir().mkdir(parents=True)
    (lit_paths.config_dir() / "settings.toml").write_text('contact_email = "someone@example.org"\n')
    net = online(every_verdict_net())
    bib = GOOD + ("@misc{ax, author = {B, A}, title = {Some arXiv paper}, eprint = {2101.00001}, "
                  "archivePrefix = {arXiv}}\n")
    run(project(tmp_path, bib), capsys)
    assert all(p.get("mailto") == "someone@example.org" for u, p, _ in net.calls if "openalex" in u)
    assert not any("mailto" in p for u, p, _ in net.calls if "arxiv" in u)


def test_an_unwritable_state_folder_warns_once_and_the_run_goes_on(tmp_path, capsys, online, monkeypatch):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where lit's state folder would be\n")
    monkeypatch.setenv("LIT_STATE_DIR", str(blocked))
    net = every_verdict_net()

    def fetch(url, params, headers):
        status, body = net(url, params, headers)
        return bib_lookup.Response(status, body, {"x-ratelimit-remaining": "990"})
    online(fetch)
    code, out, err = run(project(tmp_path, GOOD), capsys)
    assert code == 0 and "1 verified" in summary(out)
    assert err.count("lit's state folder can't be written") == 1


def test_the_real_fetch_keeps_the_headers(monkeypatch):
    class Answer:
        status, headers = 200, {"X-RateLimit-Remaining": "12"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"
    monkeypatch.delenv("KIT_NO_NETWORK")
    monkeypatch.delenv("LIT_NO_NETWORK")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: Answer())
    reply = bib_lookup.fetch("https://api.openalex.org/works", {"search": "x"}, {})
    status, body = reply
    assert (status, body) == (200, "{}") and reply.headers == {"x-ratelimit-remaining": "12"}


def test_a_burst_429_leaves_the_budget_alone(tmp_path, capsys, online, monkeypatch):
    monkeypatch.setattr(bib_lookup, "_sleep", lambda s: None)
    online(answers(every_verdict_net(), (429, "retry in 7 seconds", {"x-ratelimit-remaining": "0"})))
    code, out, _ = run(project(tmp_path, GOOD), capsys)
    assert code == 0 and lit_limits.budget(None) is None          # the burst's 0 isn't the day's budget
