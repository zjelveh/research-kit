"""Safe downloads (lit spec §6.1, §4.1): every hop checked, the addresses pinned, no cookie or credential, host
pacing and skipping, a URL answered once per command, the size cap and the deadline, a PDF streamed to a temporary
file, a page only where one is wanted."""
import http.server
import random
import socket
import sys
import threading
import time

import pytest

import lit_download
import lit_http
from lit_download import Body, Downloader, public
from lit_fake import Raw, html, make_run, pdf, pdf_bytes, status
from lit_store import Store

PDF = pdf_bytes(["An invented page"])
real_hop = lit_download.hop


@pytest.fixture
def store(tmp_path):
    with Store.open(make_run(tmp_path), "fetch") as s:
        yield s


@pytest.mark.parametrize("address,ok", [
    ("93.184.215.14", True), ("2606:4700::1", True), ("127.0.0.1", False), ("10.1.2.3", False),
    ("192.168.0.9", False), ("172.16.0.1", False), ("169.254.169.254", False), ("100.64.0.1", False),
    ("0.0.0.0", False), ("224.0.0.1", False), ("240.0.0.1", False), ("::1", False), ("fe80::1", False),
    ("fc00::1", False), ("fec0::1", False), ("::ffff:127.0.0.1", False), ("::ffff:10.0.0.1", False),
    ("2002:7f00:1::", False), ("not an address", False)])
def test_only_public_addresses(address, ok):
    assert public(address) is ok


def test_a_pdf_goes_to_a_temporary_file_in_pdfs(store, net):
    net.addresses["files.example.org"] = ["93.184.215.14", "2606:4700::1"]
    net.add("files.example.org", "/a.pdf", pdf(PDF))
    got = Downloader(store, "fetch").get("https://files.example.org/a.pdf", paper="W0001")
    assert got.outcome == "ok" and got.pdf.parent == store.run / "pdfs" and got.pdf.name.endswith(".part")
    assert got.pdf.read_bytes() == PDF and got.size == len(PDF) and len(got.sha256) == 64
    assert net.requests[0]["addresses"] == ["93.184.215.14", "2606:4700::1"]        # every one, in order
    sent = {k.lower(): v for k, v in net.requests[0]["headers"].items()}
    assert sent["user-agent"].startswith("research-kit-lit/")
    assert not {"cookie", "authorization", "proxy-authorization"} & set(sent)


def test_the_body_is_streamed_and_read_only_as_far_as_needed(tmp_path, monkeypatch):
    b = Body(tmp_path, page_ok=False)
    assert b.feed(b"%P") and b.feed(b"DF-1.4 rest") and b.feed(b"x" * 10)
    b.close()
    assert b.kind == "pdf" and b.path.read_bytes() == b"%PDF-1.4 rest" + b"x" * 10 and b.size == 23
    other = Body(tmp_path, page_ok=False)
    assert not other.feed(b"<html>sign in</html>")                  # not a PDF, no page wanted: stop at once
    other.close()
    assert other.kind == "other" and other.path is None
    monkeypatch.setattr(lit_download, "PAGE_READ", 10)
    page = Body(tmp_path, page_ok=True)
    assert page.feed(b"<html>") and not page.feed(b"<a href=x.pdf>")
    assert bytes(page.kept) == b"<html><a h"
    monkeypatch.setattr(lit_download, "MAX_BYTES", 5)
    big = Body(tmp_path, page_ok=False)
    assert big.feed(b"%PDF") and not big.feed(b"-1.4") and big.too_large
    big.discard()
    assert big.path is None and sorted(p.name for p in tmp_path.iterdir()) == [b.path.name]


def test_every_redirect_hop_is_checked(store, net):
    net.addresses["inside.example.org"] = ["10.0.0.7"]
    net.addresses["both.example.org"] = ["93.184.215.14", "10.0.0.7"]
    net.add("doi.example.org", "/a", status(302, headers={"location": "https://inside.example.org/a.pdf"}))
    net.add("doi.example.org", "/b", status(301, headers={"location": "file:///etc/passwd"}))
    net.add("doi.example.org", "/m", status(302, headers={"location": "http://[oops/a.pdf"}))
    net.add("doi.example.org", "/e", status(302, headers={"location": "https://europepmc.org/articles/x.pdf"}))
    net.add("doi.example.org", "/c.pdf", pdf(PDF))                     # routes match by path prefix, in order
    net.add("doi.example.org", "/c", status(302, headers={"location": "/c.pdf"}))
    dl = Downloader(store, "fetch")
    got = dl.get("https://doi.example.org/a")
    assert (got.outcome, got.host) == ("blocked", "inside.example.org") and "non-public" in got.note
    got = dl.get("https://both.example.org/a.pdf")                     # one public address and one private
    assert got.outcome == "blocked" and "non-public" in got.note
    assert dl.get("https://doi.example.org/b").outcome == "blocked"
    assert (dl.get("https://doi.example.org/m").outcome, dl.get("https://doi.example.org/m").note) == \
        ("blocked", "not a URL (a redirect)")
    assert dl.get("https://doi.example.org/e").note == "Europe PMC isn't tried"
    got = dl.get("https://doi.example.org/c")
    assert got.outcome == "ok" and got.final == "https://doi.example.org/c.pdf"
    assert not {"inside.example.org", "both.example.org", "europepmc.org"} & {r["host"] for r in net.requests}


def test_urls_that_are_refused_before_any_request(store, net):
    dl = Downloader(store, "fetch")
    for url in ("ftp://files.example.org/a.pdf", "https://user:secret@files.example.org/a.pdf", "javascript:x",
                "http://[oops/a.pdf", "https://files.example.org:99999/a.pdf", "https://europepmc.org/x.pdf"):
        assert dl.get(url).outcome == "blocked", url
    net.addresses["nowhere.example.org"] = []
    assert dl.get("https://nowhere.example.org/a.pdf").outcome == "error"           # a DNS failure
    assert net.requests == []


def test_too_many_redirects_is_an_error(store, net):
    net.add("loop.example.org", "/", lambda req: status(302, headers={"location": req["url"] + "x"}))
    got = Downloader(store, "fetch").get("https://loop.example.org/a")
    assert (got.outcome, got.note) == ("error", "too many redirects") and len(net.requests) == 6


def test_one_hosts_downloads_are_paced(store, net):
    net.add("files.example.org", "/", pdf(PDF))
    net.add("other.example.org", "/", pdf(PDF))
    dl = Downloader(store, "fetch")
    dl.get("https://files.example.org/1.pdf")
    dl.get("https://other.example.org/1.pdf")
    assert net.sleeps == []
    dl.get("https://files.example.org/2.pdf")
    assert len(net.sleeps) == 1 and 1.4 < net.sleeps[0] <= 1.5


def test_a_host_with_three_paywalled_or_blocked_results_is_skipped(store, net):
    net.add("pub.example.org", "/a", status(403))
    net.add("pub.example.org", "/b", html("<html><body>Please solve this captcha</body></html>"))
    net.add("pub.example.org", "/c", html("<html><body>Sign in to read</body></html>"))
    dl = Downloader(store, "fetch")
    assert [dl.get(f"https://pub.example.org/{x}").outcome for x in "abc"] == ["paywalled", "blocked", "paywalled"]
    got = dl.get("https://pub.example.org/d.pdf")
    assert got.outcome == "blocked" and "skipped" in got.note and net.count("pub.example.org") == 3


def test_a_url_answered_for_a_paper_is_not_asked_again_nor_counted_again(store, net):
    net.add("pub.example.org", "/x.pdf", status(403))
    net.add("doi.org", "/", status(302, headers={"location": "https://pub.example.org/x.pdf"}))
    dl = Downloader(store, "fetch")
    dl.answered[("W0001", "https://pub.example.org/x.pdf")] = "paywalled"
    got = dl.get("https://pub.example.org/x.pdf", paper="W0001")
    assert (got.outcome, got.repeat) == ("paywalled", True) and net.requests == []
    got = dl.get("https://doi.org/10.1234/x", paper="W0001")                # a redirect to it: one request
    assert (got.outcome, got.repeat, got.final) == ("paywalled", True, "https://pub.example.org/x.pdf")
    assert net.count() == 1 and dl.strikes["pub.example.org"] == 0
    assert dl.get("https://pub.example.org/x.pdf", paper="W0002").outcome == "paywalled"   # another paper asks
    assert dl.strikes["pub.example.org"] == 1


def test_outcomes(store, net, monkeypatch):
    monkeypatch.setattr(lit_download, "MAX_BYTES", 100)
    net.add("x.example.org", "/404", status(404))
    net.add("x.example.org", "/410", status(410))
    net.add("x.example.org", "/418", status(418))
    net.add("x.example.org", "/503", status(503))
    net.add("x.example.org", "/429", status(429))
    net.add("x.example.org", "/big", pdf(b"%PDF" + b"x" * 200))
    net.add("x.example.org", "/202", html("<html>checking your browser</html>", 202))
    net.add("x.example.org", "/page", html("<html><body>a landing page</body></html>"))
    net.add("x.example.org", "/short", Raw(200, b"%PDF-1.4 cut", {"content-type": "application/pdf"}, "incomplete"))
    dl = Downloader(store, "fetch")
    got = {p: dl.get(f"https://x.example.org/{p}") for p in ("404", "410", "418", "503", "big", "202", "short")}
    assert {p: g.outcome for p, g in got.items()} == {"404": "not-found", "410": "not-found", "418": "error",
                                                       "503": "error", "big": "error", "202": "blocked",
                                                       "short": "error"}
    assert got["big"].note == "over the 100 MB cap" and got["big"].pdf is None
    assert (got["short"].note, got["short"].pdf) == ("incomplete", None)
    assert list(store.run.glob("pdfs/*")) == []                                # nothing of the cut file kept
    assert dl.get("https://x.example.org/page").outcome == "paywalled"              # a page where a PDF was wanted
    page = dl.get("https://x.example.org/page", page_ok=True)
    assert page.outcome == "ok" and "landing page" in page.page
    limited = dl.get("https://x.example.org/429", paper="W0001")
    assert limited.outcome == "blocked"
    assert [c["outcome"] for c in store.calls()] == ["rate-limited"] * 3              # one line per retried 429


def test_a_wait_past_the_deadline_is_not_waited(store, net, monkeypatch):
    monkeypatch.setattr(lit_download, "TIMEOUT_S", 5)
    net.add("x.example.org", "/429", status(429, headers={"retry-after": "10"}))
    net.add("x.example.org", "/503", status(503, headers={"retry-after": "8"}))
    dl = Downloader(store, "fetch")
    assert dl.get("https://x.example.org/429").outcome == "blocked"
    assert dl.get("https://x.example.org/503").outcome == "error"
    assert net.count() == 2 and [s for s in net.sleeps if s > 2] == [] and store.calls() == []


def test_no_network_is_an_error_without_a_lookup(store, monkeypatch):
    looked = []
    monkeypatch.setattr(lit_download.socket, "getaddrinfo", lambda *a, **k: looked.append(a) or [])
    got = Downloader(store, "fetch").get("https://files.example.org/a.pdf")
    assert (got.outcome, got.note) == ("error", "no-network")
    assert lit_download.resolve("files.example.org") == [] and looked == []


def test_the_log_line_and_doi_links(store, net):
    net.add("doi.example.org", "/a", status(302, headers={"location": "https://pub.example.org/a.pdf"}))
    net.add("pub.example.org", "/a.pdf", status(403))
    dl = Downloader(store, "fetch")
    dl.log(dl.get("https://doi.example.org/a"), paper="W0002")
    (line,) = store.calls()
    assert (line["service"], line["purpose"], line["outcome"], line["http"], line["paper"], line["host"]) == \
        ("download", "fetch", "paywalled", 403, "W0002", "pub.example.org")
    assert line["url"] == "https://doi.example.org/a" and line["request"] == lit_http.request_hash("GET", line["url"])
    assert lit_download.doi_url("10.1234/a#b?c&d e") == "https://doi.org/10.1234/a%23b%3Fc%26d%20e"


# -- the real hop, against a server on 127.0.0.1 only ---------------------------------------------------------------
class Handler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):  # noqa: N802
        Handler.seen.append({"path": self.path, "host": self.headers["Host"], "cookie": self.headers["Cookie"]})
        try:
            if self.path == "/slow-headers":
                time.sleep(2)
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("Location", "http://elsewhere.example.org/x.pdf")
                self.end_headers()
                return
            body = b"%PDF" + b"x" * 5000 if self.path in ("/sized", "/unsized", "/trickle", "/short") else PDF
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            if self.path != "/unsized":
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.path == "/short":                              # closes after 100 of its 5004 bytes
                self.wfile.write(body[:100])
                return
            if self.path == "/trickle":
                for byte in body[:40]:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(0.2)
                return
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("LIT_NO_NETWORK")
    Handler.seen = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def real(port, path, tmp_path, deadline_s=5, addresses=("127.0.0.1",)):
    body = Body(tmp_path, page_ok=False)
    raw = lit_download.hop(f"http://files.example.org:{port}{path}", list(addresses), {"User-Agent": "t"},
                           lit_http._monotonic() + deadline_s, body)
    return raw, body


def test_the_real_hop_goes_to_the_checked_address_and_follows_nothing(server, tmp_path, monkeypatch):
    raw, body = real(server, "/a b/ü.pdf", tmp_path)
    assert (raw.status, raw.error, body.kind, body.path.read_bytes()) == (200, None, "pdf", PDF)
    assert Handler.seen[0]["path"] == "/a%20b/%C3%BC.pdf"                  # quoted as urllib does
    assert Handler.seen[0]["host"] == f"files.example.org:{server}" and Handler.seen[0]["cookie"] is None
    raw, _ = real(server, "/moved", tmp_path)
    assert raw.status == 302 and raw.headers["location"] == "http://elsewhere.example.org/x.pdf"
    raw, body = real(server, "/short", tmp_path)
    assert (raw.status, raw.error) == (200, "incomplete")
    monkeypatch.setattr(lit_download, "MAX_BYTES", 1000)
    for path in ("/sized", "/unsized"):                    # the cap: by Content-Length, or while reading
        raw, body = real(server, path, tmp_path)
        assert raw.error == "too-large", path
    raw, _ = real(server, "/a.pdf", tmp_path, deadline_s=-1)     # the deadline passed before connecting
    assert raw.error == "timeout" and len(Handler.seen) == 5


@pytest.mark.skipif(sys.platform != "linux", reason="127.0.0.2 answers only where all of 127/8 is loopback")
def test_the_real_hop_tries_each_address_in_turn(server, tmp_path):
    raw, body = real(server, "/a.pdf", tmp_path, addresses=("127.0.0.2", "127.0.0.1"))    # .2 refuses
    assert (raw.status, body.kind) == (200, "pdf")


@pytest.mark.parametrize("path", ["/trickle", "/slow-headers"])
def test_the_real_hop_stops_at_the_deadline(server, tmp_path, path):
    start = time.monotonic()
    raw, _ = real(server, path, tmp_path, deadline_s=0.5)
    assert raw.error == "timeout" and time.monotonic() - start < 1.5


def test_the_real_hop_stops_a_tls_handshake_at_the_deadline(tmp_path, monkeypatch):
    monkeypatch.delenv("LIT_NO_NETWORK")
    with socket.socket() as silent:                                       # connects, and never says a word
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        start = time.monotonic()
        raw = lit_download.hop(f"https://files.example.org:{silent.getsockname()[1]}/x.pdf", ["127.0.0.1"], {},
                               lit_http._monotonic() + 0.5, Body(tmp_path, page_ok=False))
    assert raw.error == "timeout" and time.monotonic() - start < 1.5


def test_a_trailing_dot_names_the_same_host(store, net):
    assert lit_download.host_of("https://Pub.Example.org./x") == "pub.example.org"
    assert lit_download.on_host("https://doi.org./10.1234/x", ("doi.org",))
    dl = Downloader(store, "fetch")
    assert dl.get("https://europepmc.org./articles/x.pdf").note == "Europe PMC isn't tried"
    net.add("doi.example.org", "/r", status(302, headers={"location": "https://www.ebi.ac.uk./x.pdf"}))
    assert dl.get("https://doi.example.org/r").note == "Europe PMC isn't tried"
    assert net.count("europepmc.org.") == net.count("www.ebi.ac.uk.") == 0
    net.add("pub.example.org", "/", status(403))
    net.add("pub.example.org.", "/", status(403))
    dl = Downloader(store, "fetch")
    got = [dl.get(f"https://pub.example.org/{i}") for i in range(2)] + \
        [dl.get(f"https://pub.example.org./{i}") for i in range(2)]
    assert [g.outcome for g in got] == ["paywalled"] * 3 + ["blocked"] and "skipped" in got[-1].note
    assert list(dl.strikes) == ["pub.example.org"]                          # one host, not two


@pytest.mark.parametrize("host", ["a b.example.org", "a\x7fb.example.org", "a\x01b.example.org", "a!b.example.org"],
                         ids=["space", "del", "control", "bang"])
def test_a_host_outside_the_host_name_set_is_refused_and_hop_never_raises(store, net, host, tmp_path, monkeypatch):
    url = f"http://{host}/x.pdf"
    got = Downloader(store, "fetch").get(url)
    assert (got.outcome, got.note) == ("blocked", "not a host name") and net.requests == []
    monkeypatch.setattr(lit_download, "hop", real_hop)
    raw = lit_download.hop(url, ["127.0.0.1"], {}, lit_http._monotonic() + 1, Body(tmp_path, page_ok=False))
    assert raw.status == 0 and raw.error


def test_a_user_and_password_never_reach_the_log(store, net):
    dl = Downloader(store, "fetch")
    url = "https://jane:secret@files.example.org/a.pdf?x=1"
    dl.log(dl.get(url, paper="W0001"), paper="W0001")
    (line,) = store.calls()
    assert line["url"] == "https://files.example.org/a.pdf?x=1" and line["note"] == "a URL with a user or password"
    assert line["request"] == lit_http.request_hash("GET", line["url"])
    assert "secret" not in (store.run / "calls.jsonl").read_text()
    assert lit_download.without_userinfo("http://a@b@files.example.org:8/p@q") == "http://files.example.org:8/p@q"
    assert lit_download.without_userinfo("http://[oops@x/a") == "http://x/a"
    assert lit_download.without_userinfo("https://files.example.org/a@b") == "https://files.example.org/a@b"


@pytest.mark.parametrize("error,outcome", [("refused", "blocked"), ("reset", "blocked"), ("timeout", "error")])
def test_a_refused_or_reset_connection_is_blocked_and_a_timeout_an_error(store, net, error, outcome):
    net.add("files.example.org", "/", Raw(0, b"", {}, error))
    dl = Downloader(store, "fetch")
    got = dl.get("https://files.example.org/a.pdf", paper="W0001")
    assert (got.outcome, got.note, got.pdf) == (outcome, error, None)
    assert dl.strikes["files.example.org"] == (outcome == "blocked")


def test_a_real_refused_connection_is_blocked(store, monkeypatch):
    monkeypatch.delenv("LIT_NO_NETWORK")
    monkeypatch.setattr(lit_download, "resolve", lambda host: ["127.0.0.1"])
    monkeypatch.setattr(lit_download, "public", lambda address: address == "127.0.0.1")
    with socket.socket() as s:                                     # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    got = Downloader(store, "fetch").get(f"http://files.example.org:{port}/a.pdf")
    assert (got.outcome, got.note) == ("blocked", "refused")


@pytest.mark.parametrize("url", [" https://jane:secret@files.example.org/a.pdf",
                                 "\x01https://jane:secret@files.example.org/a.pdf",
                                 "https:\\\\jane:secret@files.example.org/a.pdf",
                                 "HTTPS://jane:secret@Files.Example.org:8443/a.pdf", "http://jane:secret@[oops/a.pdf",
                                 "https://jane:secret@files.example.org:99999/a.pdf"],
                         ids=["space", "control", "backslash", "port", "bracket", "bad-port"])
def test_a_user_and_password_never_pass_whatever_comes_before_them(store, net, url):
    assert "secret" not in lit_download.without_userinfo(url)
    dl = Downloader(store, "fetch")
    dl.log(dl.get(url, paper="W0001"), paper="W0001")
    assert "secret" not in (store.run / "calls.jsonl").read_text() and net.requests == []


@pytest.mark.parametrize("url", ["https://jane:secret\\x@files.example.org:abc/a.pdf",
                                 "https://ja\\ne:secret@files.example.org:8443\\a.pdf",
                                 "https://jane:secret\\x@files.example.org:99999/a.pdf",
                                 "https://jane:secret\\x@[oops/a.pdf"],
                         ids=["port-abc", "backslash-path", "99999", "oops"])
def test_a_backslash_in_the_user_or_password_hides_nothing(store, net, url):
    dl = Downloader(store, "fetch")
    dl.log(dl.get(url, paper="W0001"), paper="W0001")
    assert "secret" not in (store.run / "calls.jsonl").read_text() and net.requests == []


@pytest.mark.parametrize("url,logged", [
    (" https://jane:secret@files.example.org/a.pdf", "https://files.example.org/a.pdf"),
    ("https:/\t/jane:secret@files.example.org/a.pdf", "https://files.example.org/a.pdf"),
    ("HTTPS://jane:secret@Files.Example.org:8443/a.pdf?x=1#p", "https://Files.Example.org:8443/a.pdf?x=1#p"),
    ("https://files.example.org/a@b.pdf", "https://files.example.org/a@b.pdf"),
    ("https:\\\\jane:secret@files.example.org/a.pdf", "https:\\\\files.example.org/a.pdf")],
    ids=["space", "tab", "case", "at-in-path", "backslashes"])
def test_a_logged_url_is_the_url_as_read_without_its_user(url, logged):
    assert lit_download.without_userinfo(url) == logged


def test_no_user_or_password_survives_random_urls():
    rng = random.Random(808)

    def junk(alphabet, most):
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, most)))
    inside = ["a", "Z", "9", ".", "-", ":", "@", "[", "]", "%", "\\", " ", "\t", "\n", "\x01", "\x7f", "é"]
    for _ in range(3000):
        url = (junk([" ", "\t", "\x01", "\x7f"], 2) + rng.choice(["https", "http", "HTTPS", "ftp", "x"]) + ":"
               + rng.choice(["//", "/", "", "\\\\", "/\t/", "\\/", "///"]) + junk(inside, 4) + "secret"
               + junk(inside, 4) + "@" + junk(["a", "b", "9", ".", "-", "[", "]", ":"], 8)
               + rng.choice(["", ":8443", ":abc", ":99999"]) + rng.choice(["", "/a.pdf", "\\a.pdf", "?q=1", "#f"]))
        assert "secret" not in lit_download.without_userinfo(url), repr(url)
