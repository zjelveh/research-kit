"""What retrieval does with a PDF or a page (lit spec §6.1, §6.2): PDF links from a landing page, a file kept with
an old one as .prev, an unreadable file told from a scan, a page whose link leads to the paper, and each URL asked
once a command."""
import time

import pytest

import lit_download
import lit_identity
import lit_merge
import lit_retrieval
from lit_download import Downloader
from lit_fake import html, make_run, paper_pdf, pdf, status
from lit_store import Store

TITLE = "Widgets in Small Towns: A Field Study"


def test_pdf_links_take_citation_pdf_url_first():
    page = ('<head><meta content="/a/1.pdf?download=1" name="citation_pdf_url">'
            "<meta name='citation_pdf_url' content='https://cdn.example.net/a/1.pdf'>"
            '<meta name="citation_pdf_url" content="http://[oops/1.pdf"></head><a href="/other.pdf">x</a>')
    assert lit_retrieval.pdf_links("https://pub.example.org/a/1", page) == [
        "https://pub.example.org/a/1.pdf?download=1", "https://cdn.example.net/a/1.pdf"]


def test_else_up_to_three_pdf_links_on_the_pages_host():
    page = '<a href="http://[oops/x.pdf">bad</a>' + "".join(f'<a href="/files/{n}.pdf">{n}</a>' for n in range(5)) + \
        '<a href="https://elsewhere.example.net/x.pdf">x</a><a href="/files/0.pdf">again</a><a href="/page">p</a>'
    assert lit_retrieval.pdf_links("https://repo.example.org/item/9", page) == [
        "https://repo.example.org/files/0.pdf", "https://repo.example.org/files/1.pdf",
        "https://repo.example.org/files/2.pdf"]
    page = '<a href="https://elsewhere.example.net/x.pdf">x</a>'
    assert lit_retrieval.pdf_links("https://repo.example.org/item/9", page) == []
    assert not lit_retrieval.is_pdf_url("http://[oops/a.pdf") and lit_retrieval.is_pdf_url("https://x.org/A.PDF")


def test_values():
    assert lit_retrieval.value_of(lit_identity.Score(doi=True), "find") == "ok (agent link)"
    assert lit_retrieval.value_of(lit_identity.Score(scan=True), "fetch") == "scan"
    assert lit_retrieval.value_of(lit_identity.Score(matched=3, words=5, am=False), "inbox") == "check"


@pytest.mark.needs_poppler
def test_keep_moves_an_old_file_aside(tmp_path):
    run = make_run(tmp_path)
    pdfs = run / "pdfs"
    pdfs.mkdir()
    for name in ("W0001.pdf", "W0001.txt"):
        (pdfs / name).write_text("old")
    tmp = pdfs / ".download-1.part"
    tmp.write_bytes(paper_pdf(TITLE))
    with Store.open(run, "fetch") as store:
        lit_retrieval.keep(store, "W0001", tmp, scan=False)
    assert (pdfs / "W0001.prev.pdf").read_text() == "old" and (pdfs / "W0001.prev.txt").read_text() == "old"
    assert TITLE in (pdfs / "W0001.txt").read_text() and not tmp.exists()


@pytest.fixture
def paper_store(tmp_path):
    run = make_run(tmp_path)
    with Store.open(run, "fetch") as store:
        store.add_records([{"source": "openalex", "source_id": "W1", "fields": {"title": TITLE,
                                                                                "authors": ["Jane Doe"]}}])
        lit_merge.merge(store)
        yield store, lit_identity.paper_of("W0001", store.works(), {r["id"]: r for r in store.records()})


@pytest.mark.needs_poppler
def test_a_page_whose_link_is_the_paper(paper_store, net):
    store, paper = paper_store
    net.add("repo.example.org", "/item/9", html('<a href="/files/9.pdf">full text</a>'))
    net.add("repo.example.org", "/files/9.pdf", pdf(paper_pdf(TITLE, "Jane Doe")))
    dl = Downloader(store, "find")
    assert lit_retrieval.try_url(store, dl, "https://repo.example.org/item/9", paper, page_ok=True,
                                 step="agent") == ("ok (agent link)", "ok")
    lines = [(c["service"], c["outcome"], c.get("count"), c.get("identity")) for c in store.calls()]
    assert lines == [("page", "ok", 1, None), ("download", "ok", None, "pass")]
    assert sorted(p.name for p in (store.run / "pdfs").iterdir()) == ["W0001.pdf", "W0001.txt"]


@pytest.mark.needs_poppler
def test_an_unreadable_pdf_is_an_error_not_a_scan(paper_store, net):
    store, paper = paper_store
    net.add("files.example.org", "/broken.pdf", pdf(b"%PDF-1.4\nnot really a pdf\n"))
    dl = Downloader(store, "fetch")
    assert lit_retrieval.try_url(store, dl, "https://files.example.org/broken.pdf", paper, page_ok=False,
                                 step="record") == (None, "error")
    (line,) = store.calls()
    assert (line["outcome"], line["note"]) == ("error", "unreadable PDF")
    assert [p.name for p in (store.run / "pdfs").iterdir()] == ["rejected"]
    assert store.works()["W0001"]["retrieval"] == ""


def test_each_url_is_asked_once_a_command_and_europe_pmc_links_never(paper_store, net):
    store, paper = paper_store
    net.add("pub.example.org", "/x.pdf", status(403))
    net.add("pub.example.org", "/article", html('<meta name="citation_pdf_url" content="/x.pdf">'
                                                '<meta name="citation_pdf_url" content="https://europepmc.org/a.pdf">'))
    dl = Downloader(store, "fetch")
    assert lit_retrieval.try_url(store, dl, "https://pub.example.org/x.pdf", paper, page_ok=False,
                                 step="openalex") == (None, "paywalled")
    assert lit_retrieval.try_url(store, dl, "https://pub.example.org/article", paper, page_ok=True,
                                 step="landing") == (None, "paywalled")
    assert net.count("pub.example.org") == 2 and net.count("europepmc.org") == 0
    assert dl.strikes["pub.example.org"] == 1 and len(store.calls()) == 2       # the repeat: no request, no line


@pytest.mark.parametrize("page", ["<meta " * 80_000, "<meta content='" * 40_000, '<a href="' * 60_000,
                                  "<title>" * 70_000, "<meta name=citation_pdf_url " * 20_000],
                         ids=["meta", "content", "href", "title", "name"])
def test_a_hostile_page_is_read_in_linear_time(paper_store, net, page):
    store, paper = paper_store
    net.add("pub.example.org", "/article", html(page))
    start = time.monotonic()
    lit_retrieval.try_url(store, Downloader(store, "fetch"), "https://pub.example.org/article", paper, page_ok=True,
                          step="landing")
    assert time.monotonic() - start < 5


def test_a_pages_citation_pdf_urls_are_deduplicated_and_capped():
    metas = "".join(f'<meta name="citation_pdf_url" content="https://h{i // 2}.example.net/x.pdf">' for i in range(400))
    assert lit_retrieval.pdf_links("https://pub.example.org/a", metas) == [
        "https://h0.example.net/x.pdf", "https://h1.example.net/x.pdf", "https://h2.example.net/x.pdf"]


def test_a_page_with_200_citation_pdf_urls_makes_four_requests(paper_store, net):
    store, paper = paper_store
    metas = "".join(f'<meta name="citation_pdf_url" content="https://h{i}.example.net/x.pdf">' for i in range(200))
    net.add("pub.example.org", "/article", html(f"<html><head>{metas}</head></html>"))
    lit_retrieval.try_url(store, Downloader(store, "fetch"), "https://pub.example.org/article", paper, page_ok=True,
                          step="landing")
    assert net.count() == 1 + lit_retrieval.PAGE_LINKS


def test_empty_links_and_links_back_to_the_page_are_skipped():
    base = "https://pub.example.org/article/1"
    empty = '<meta name="citation_pdf_url" content=""><meta name="citation_pdf_url" content=" ">'
    assert lit_retrieval.pdf_links(base, empty) == []
    itself = ('<meta name="citation_pdf_url" content="/article/1"><meta name="citation_pdf_url" '
              'content="https://pub.example.org/landing#top"><a href="/files/1.pdf">PDF</a>')
    assert lit_retrieval.pdf_links(base, itself, skip=["https://pub.example.org/landing"]) == [
        "https://pub.example.org/files/1.pdf"]                       # its only meta links skipped: the .pdf href
    epmc = '<meta name="citation_pdf_url" content="https://europepmc.org/a.pdf"><a href="/files/2.pdf">PDF</a>'
    assert lit_retrieval.pdf_links(base, epmc) == ["https://pub.example.org/files/2.pdf"]


def test_an_empty_citation_pdf_url_is_not_found_without_asking_the_page_again(paper_store, net):
    store, paper = paper_store
    net.add("pub.example.org", "/article/1", html('<html><meta name="citation_pdf_url" content=""></html>'))
    dl = Downloader(store, "fetch")
    assert lit_retrieval.try_url(store, dl, "https://pub.example.org/article/1", paper, page_ok=True,
                                 step="landing") == (None, "not-found")
    assert net.count() == 1 and dl.strikes["pub.example.org"] == 0
    assert [(c["service"], c["outcome"], c.get("count")) for c in store.calls()] == [("page", "not-found", 0)]


def test_a_link_that_leads_back_to_its_page_does_not_ask_the_page_again(paper_store, net):
    store, paper = paper_store
    net.add("pub.example.org", "/go.pdf", status(302, headers={"location": "https://pub.example.org/article"}))
    net.add("pub.example.org", "/article", html('<meta name="citation_pdf_url" content="/go.pdf">'))
    dl = Downloader(store, "fetch")
    assert lit_retrieval.try_url(store, dl, "https://pub.example.org/article", paper, page_ok=True,
                                 step="landing") == (None, "not-found")
    assert [r["path"] for r in net.requests] == ["/article", "/go.pdf"]


def test_a_landing_page_with_a_captcha_script_is_read_for_its_link(paper_store, net):
    store, paper = paper_store
    page = ('<html><head><title>Widgets</title><meta name="citation_pdf_url" content="https://pub.example.org/a.pdf">'
            '<script src="https://captcha.example.net/api.js" async></script></head>'
            '<body>Article text. <form id="login">captcha</form></body></html>')
    net.add("pub.example.org", "/article", html(page))
    net.add("pub.example.org", "/a.pdf", pdf(paper_pdf(TITLE, "Jane Doe")))
    dl = Downloader(store, "fetch")
    got = dl.get("https://pub.example.org/article", paper="W0001", page_ok=True)
    assert (got.outcome, got.page is not None, dl.strikes["pub.example.org"]) == ("ok", True, 0)


@pytest.mark.parametrize("page,where", [
    ("<html><head><title>Just a moment...</title></head><body>" + "x" * 9000 + "</body></html>", "blocked"),
    ("<html><body>Please solve this captcha to go on.</body></html>", "blocked"),
    ("<html><body>" + "x" * 9000 + " a captcha form for comments</body></html>", "ok"),
    ("<html><body>Sign in to read.</body></html>", "ok")], ids=["title", "head", "late", "login"])
def test_a_page_without_pdf_links_is_a_challenge_only_by_its_title_or_first_kb(store_only, net, page, where):
    net.add("pub.example.org", "/article", html(page))
    got = Downloader(store_only, "fetch").get("https://pub.example.org/article", page_ok=True)
    assert got.outcome == where and (got.note == "a challenge page") == (where == "blocked")


@pytest.fixture
def store_only(tmp_path):
    with Store.open(make_run(tmp_path), "fetch") as store:
        yield store


def test_every_hop_of_a_redirect_is_answered_for_its_paper(paper_store, net):
    store, paper = paper_store
    net.add("doi.org", "/", status(302, headers={"location": "https://pub.example.org/landing"}))
    net.add("pub.example.org", "/landing", status(302, headers={"location": "https://pub.example.org/final.pdf"}))
    net.add("pub.example.org", "/final.pdf", status(403))
    dl = Downloader(store, "fetch")
    got = dl.get("https://doi.org/10.1234/x", paper="W0001", page_ok=True)
    assert got.hops == ["https://doi.org/10.1234/x", "https://pub.example.org/landing",
                        "https://pub.example.org/final.pdf"]
    net.requests.clear()
    dl = Downloader(store, "fetch")
    assert lit_retrieval.try_url(store, dl, "https://doi.org/10.1234/x", paper, page_ok=True,
                                 step="landing") == (None, "paywalled")
    assert lit_retrieval.try_url(store, dl, "https://pub.example.org/landing", paper, page_ok=True,
                                 step="landing") == (None, "paywalled")
    assert [r["path"] for r in net.requests] == ["/10.1234/x", "/landing", "/final.pdf"]   # the hop: not again
