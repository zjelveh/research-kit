"""lit's HTTP layer (lit spec §3, §4, §4.1): saved answers, one outcome per call, keys and the contact kept out."""
import re
import socket
import urllib.error
import xml.etree.ElementTree as ET

import pytest

import lit_http
import lit_paths
from lit_fake import Raw, html, make_run, ok, status, xml
from lit_http import Client
from lit_store import Store

WORKS = "https://api.openalex.org/works"
CR = "https://api.crossref.org/works"


@pytest.fixture
def store(tmp_path):
    with Store.open(make_run(tmp_path), "search") as s:
        yield s


def client(store):
    return Client(store, lit_paths.settings())


def outcomes(store):
    return [c["outcome"] for c in store.calls()]


def contact(email="someone@example.org"):
    lit_paths.config_dir().mkdir(parents=True, exist_ok=True)
    (lit_paths.config_dir() / "settings.toml").write_text(f'contact_email = "{email}"\n')


def test_an_answer_is_saved_and_asked_again_is_answered_from_it(store, net):
    net.add("api.openalex.org", "/works", ok({"results": [{"id": "W1"}]}))
    c = client(store)
    count = lambda d: len(d["results"])                                    # noqa: E731
    first = c.call("openalex", WORKS, {"search": "widgets"}, purpose="s1", count=count)
    second = c.call("openalex", WORKS, {"search": "widgets"}, purpose="s1", count=count)
    assert (first.outcome, second.outcome) == ("ok", "cached") and second.data == first.data and second.found
    assert net.count() == 1 and outcomes(store) == ["ok", "cached"] and [x["count"] for x in store.calls()] == [1, 1]
    assert (store.run / "responses" / first.request).is_file() and c.last_request == first.request


def test_a_search_with_no_results_is_not_found(store, net):
    net.add("api.openalex.org", "/works", ok({"results": []}))
    reply = client(store).call("openalex", WORKS, {"search": "nothing"}, purpose="s1",
                               count=lambda d: len(d["results"]))
    assert (reply.outcome, reply.status, reply.found) == ("not-found", 200, False)
    assert outcomes(store) == ["not-found"]


def test_a_scrubbed_xml_body_still_parses(store, net):
    contact()
    net.add("eutils.ncbi.nlm.nih.gov", "/entrez", xml("<Set><Affiliation>someone@example.org</Affiliation></Set>"))
    c = client(store)
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
    first = c.call("pubmed", url, {"id": "1"}, purpose="abstracts", parse=ET.fromstring)
    again = c.call("pubmed", url, {"id": "1"}, purpose="abstracts", parse=ET.fromstring)
    assert (first.outcome, again.outcome) == ("ok", "cached")
    assert again.data.findtext("Affiliation") == "[removed]"


def test_save_false_neither_reads_nor_writes_saved_answers(store, net):
    net.add("api.crossref.org", "/works", ok({"message": {"items": [{"DOI": "10.1/a"}]}}))
    c = client(store)
    for _ in range(2):
        assert c.call("crossref", CR, {"cursor": "*"}, purpose="s2", pause="crossref", save=False).outcome == "ok"
    assert net.count() == 2 and not (store.run / "responses").exists()


@pytest.mark.parametrize("answer,data,reason", [
    (ok({"results": []}), {"results": []}, None), (status(400), None, "error (HTTP 400)"),
    (Raw(0, b"", {}, "timeout"), None, "error"), (ok([1, 2]), None, "an answer of an unexpected shape")])
def test_page_data_tells_the_end_of_results_from_a_failure(store, net, answer, data, reason):
    net.add("api.openalex.org", "/works", answer)
    reply = client(store).call("openalex", WORKS, {"search": "w"}, purpose="s1",
                               count=lambda d: len(d["results"]) if isinstance(d, dict) else 1)
    if reason is None:
        assert lit_http.page_data(reply, "openalex") is None              # zero results: the end
    else:
        with pytest.raises(lit_http.Stopped, match=re.escape(reason)):
            lit_http.page_data(reply, "openalex")


def test_the_request_hash_leaves_out_keys_and_the_contact(store, net, monkeypatch):
    net.add("api.openalex.org", "/works", ok({"results": []}))
    a = client(store).call("openalex", WORKS, {"search": "w"}, purpose="s1")
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-123")
    contact()
    b = client(store).call("openalex", WORKS, {"search": "w"}, purpose="s1")
    assert a.request == b.request and b.outcome == "cached"


def test_the_key_and_contact_are_sent_but_never_written_or_printed(store, net, monkeypatch, capsys):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-123")
    contact()
    net.add("api.openalex.org", "/works", lambda req: ok({"echo": req["url"]}))
    net.add("api.crossref.org", "/works", lambda req: ok({"echo": req["url"]}))
    c = client(store)
    c.call("openalex", WORKS, {"search": "w"}, purpose="s1")
    c.call("crossref", CR, {"query": "w"}, purpose="s2", pause="crossref")
    sent = [r["params"] for r in net.requests]
    assert sent[0]["api_key"] == "k-secret-123" and sent[0]["mailto"] == "someone@example.org"
    assert "api_key" not in sent[1] and sent[1]["mailto"] == "someone@example.org"
    written = (store.run / "calls.jsonl").read_text() + "".join(
        p.read_text() for p in (store.run / "responses").iterdir())
    printed = "".join(capsys.readouterr())
    for secret in ("k-secret-123", "someone@example.org", "someone%40example.org"):
        assert secret not in written and secret not in printed
    assert "research-kit-lit/" in net.requests[0]["headers"]["User-Agent"]


@pytest.mark.parametrize("answer,outcome", [
    (status(404), "not-found"), (status(410), "not-found"), (status(400), "error"),
    (Raw(0, b"", {}, "timeout"), "error"), (Raw(0, b"", {}, "dns"), "error"),
    (Raw(0, b"", {}, "refused"), "blocked"), (Raw(0, b"", {}, "reset"), "blocked"),
    (html("<html>Please wait while we check your browser</html>", 202), "blocked"),
    (html("<!doctype html><html>Solve this captcha</html>"), "blocked"),
    (Raw(200, b"{not json", {"content-type": "application/json"}), "error"),
])
def test_each_outcome_from_its_case(store, net, answer, outcome):
    net.add("api.crossref.org", "/works", answer)
    reply = client(store).call("crossref", f"{CR}/10.1/x", purpose="verify", pause="crossref-doi")
    assert reply.outcome == outcome and outcomes(store)[-1] == outcome and not reply.found


def test_only_2xx_and_404_are_saved(store, net):
    net.add("api.crossref.org", "/works/10.1/gone", status(404))
    net.add("api.crossref.org", "/works/10.1/bad", status(400))
    c = client(store)
    c.call("crossref", f"{CR}/10.1/gone", purpose="verify")
    c.call("crossref", f"{CR}/10.1/bad", purpose="verify")
    assert len(list((store.run / "responses").iterdir())) == 1
    again = c.call("crossref", f"{CR}/10.1/gone", purpose="verify")
    assert again.outcome == "cached" and again.status == 404 and not again.found


def test_a_refused_key_stops_that_service_for_the_command(store, net):
    net.add("api.semanticscholar.org", "/graph", status(403))
    net.add("api.crossref.org", "/works", ok({"message": {}}))
    c = client(store)
    s2 = "https://api.semanticscholar.org/graph/v1/paper/search"
    assert c.call("s2", s2, {"query": "a"}, purpose="s3").outcome == "error"
    assert c.call("s2", s2, {"query": "b"}, purpose="s3").outcome == "error"
    assert c.call("crossref", CR, {"query": "a"}, purpose="s4").outcome == "ok"
    assert net.count("api.semanticscholar.org") == 1


def test_lit_no_network_is_an_error_without_contact(store, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a request under LIT_NO_NETWORK")
    monkeypatch.setattr(lit_http.urllib.request, "urlopen", boom)
    reply = client(store).call("openalex", WORKS, {"search": "w"}, purpose="s1")
    assert reply.outcome == "error" and store.calls()[-1]["note"] == "no-network"


def test_pauses_per_service(store, net):
    net.add("api.crossref.org", "/works", ok({"message": {}}))
    c = client(store)
    for q in ("a", "b"):
        c.call("crossref", CR, {"query": q}, purpose="s1", pause="crossref")
    assert any(0.5 < w <= 1.0 for w in net.sleeps)


def test_the_real_transport_names_network_errors(monkeypatch):
    monkeypatch.delenv("LIT_NO_NETWORK")
    for exc, kind in ((urllib.error.URLError(socket.gaierror("x")), "dns"),
                      (urllib.error.URLError(ConnectionRefusedError()), "refused"),
                      (urllib.error.URLError(TimeoutError()), "timeout"), (ConnectionResetError(), "reset")):
        def fail(*a, exc=exc, **k):
            raise exc
        monkeypatch.setattr(lit_http.urllib.request, "urlopen", fail)
        assert lit_http.transport("GET", WORKS, {}).error == kind


def test_a_cached_answer_skips_the_pause(store, net):
    net.add("api.crossref.org", "/works", ok({"message": {}}))
    c = client(store)
    for _ in range(3):
        c.call("crossref", CR, {"query": "a"}, purpose="s1", pause="crossref")
    assert outcomes(store) == ["ok", "cached", "cached"] and net.sleeps == []


def test_a_json_body_with_an_escaped_url_parses_after_the_scrub(store, net):
    import json
    net.add("api.crossref.org", "/works", ok({"message": {"note": json.dumps({"u": "https://x.org/?email=abc"})}}))
    reply = client(store).call("crossref", CR, {"query": "a"}, purpose="s1")
    assert reply.outcome == "ok" and json.loads(reply.data["message"]["note"]) == {"u": "https://x.org/?email=[removed]"}
