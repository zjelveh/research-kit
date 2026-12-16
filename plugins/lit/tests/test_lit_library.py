"""needs_download.md, the library list (lit spec §6.4): the selected papers still without a file, by priority then
year, each with a link through library_proxy (a DOI) or library_search (no DOI), and what was tried."""
import lit_merge
import lit_paths
from lit_fake import make_run
from lit_store import HEADER, Store


def settings(text):
    lit_paths.config_dir().mkdir(parents=True, exist_ok=True)
    (lit_paths.config_dir() / "settings.toml").write_text(text)


def build(tmp_path, selected):
    run = make_run(tmp_path, selected=selected)
    with Store.open(run, "merge") as store:
        store.add_records([
            {"source": "crossref", "source_id": "10.1234/a.1", "fields": {
                "title": "Widgets in Small Towns", "authors": ["Jane Doe", "Rob Roe"], "year": 2021,
                "venue": "Town Studies", "doi": "10.1234/a.1"}},
            {"source": "crossref", "source_id": "10.1234/b.2", "fields": {
                "title": "Gizmos of the Rural North", "authors": ["Ann Poe"], "year": 2015, "doi": "10.1234/b.2"}},
            {"source": "openalex", "source_id": "W3", "fields": {
                "title": "A Handbook of Sprockets", "authors": ["Lee Moe"], "year": 2010, "type": "book",
                "isbn": "9780000000001", "openalex": "W3"}},
            {"source": "openalex", "source_id": "W4", "fields": {"title": "Filed Already", "year": 2012,
                                                                 "openalex": "W4"}}])
        lit_merge.merge(store)
        store.set_retrieval("W0002", "missing: paywalled")
        store.set_retrieval("W0004", "ok (script)")
        store.log_call(service="download", purpose="fetch", outcome="paywalled", paper="W0002", request="r1",
                       url="https://doi.org/10.1234/b.2")
        store.log_call(service="download", purpose="fetch", outcome="paywalled", paper="W0002", request="r1",
                       url="https://doi.org/10.1234/b.2")                           # the same URL counts once
        store.log_call(service="page", purpose="fetch", outcome="not-found", paper="W0002", request="r2")
        store.log_call(service="web", purpose="find", outcome="not-found", paper="W0002", agent_status="nothing",
                       count=2, request="r3")
    return run


def test_the_list_with_proxy_and_catalogue_links(tmp_path):
    settings('library_proxy = "https://proxy.example.edu/login?url="\n'
             'library_search = "https://catalog.example.edu/search?q={query}"\n')
    run = build(tmp_path, "W0001 2\nW0002 2\nW0003 1\nW0004 1\n")
    text = (run / "needs_download.md").read_text()
    assert text.splitlines()[0] == HEADER and "`inbox/`" in text and "`lit inbox <run> --apply`" in text
    assert "notes.md" in text
    heads = [line for line in text.splitlines() if line.startswith("## ")]
    assert heads == ["## 1. W0003 (priority 1)", "## 2. W0002 (priority 2)", "## 3. W0001 (priority 2)"]
    assert "- ISBN 9780000000001: https://catalog.example.edu/search?q=A+Handbook+of+Sprockets" in text
    assert "- DOI 10.1234/a.1: https://proxy.example.edu/login?url=https://doi.org/10.1234/a.1" in text
    assert "- Jane Doe; Rob Roe; 2021; Town Studies" in text
    assert ("- tried: 2 tries (not-found 1, paywalled 1); find-copy agents: nothing (2 searches); "
            "missing: paywalled") in text
    assert "- tried: nothing yet (run lit fetch)" in text and "W0004" not in text


def test_without_settings_and_with_nothing_missing(tmp_path):
    run = build(tmp_path, "W0001\nW0003\n")
    text = (run / "needs_download.md").read_text()
    assert "- DOI 10.1234/a.1: https://doi.org/10.1234/a.1" in text
    assert "- ISBN 9780000000001; set library_search in lit's settings for a catalogue link" in text
    (run / "selected.txt").write_text("W0004\n")
    with Store.open(run, "status"):
        pass
    assert "Nothing to download: every selected paper has a file." in (run / "needs_download.md").read_text()


def test_with_nothing_selected_it_names_both_ways_in(tmp_path):
    text = (build(tmp_path, "") / "needs_download.md").read_text()
    assert "No papers are selected yet: none in selected.txt, and none forwarded by lit screen." in text


def test_a_known_rows_doi_is_marked_unchecked(tmp_path):
    run = make_run(tmp_path, selected="W0001\n")
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "known", "source_id": "seed", "flags": ["unverified"],
                            "fields": {"citation": "Doe, J. (2019). Widgets.", "doi": "10.1234/maybe"}}],
                          known="seed")
        lit_merge.merge(store)
    assert "- DOI 10.1234/maybe (from known.csv or an agent, not checked by an index): https://doi.org/10.1234/maybe" \
        in (run / "needs_download.md").read_text()


def test_a_bad_setting_names_the_file_and_key_but_no_path(tmp_path):
    settings('library_search = "https://catalog.example.edu/search"\n')          # no {query}
    run = build(tmp_path, "W0001\n")
    text = (run / "needs_download.md").read_text()
    assert "Links without the library settings: settings.toml: library_search: needs {query}" in text
    assert str(lit_paths.config_dir()) not in text and str(tmp_path) not in text


def test_a_persons_decision_is_the_requests_last_word_and_dois_are_encoded(tmp_path):
    run = make_run(tmp_path, selected="W0001\n")
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "crossref", "source_id": "10.1234/a#b?c&d", "fields": {
            "title": "Odd DOIs", "doi": "10.1234/a#b?c&d"}}])
        lit_merge.merge(store)
        store.log_call(service="download", purpose="fetch", outcome="ok", paper="W0001", request="r1", identity="check",
                       by="script")
        store.log_call(service="download", purpose="fetch", outcome="wrong-paper", paper="W0001", request="r1",
                       identity="check", by="person")
        store.set_retrieval("W0001", "missing: wrong-paper")
    text = (run / "needs_download.md").read_text()
    assert "- tried: 1 try (wrong-paper 1); missing: wrong-paper" in text
    assert "- DOI 10.1234/a#b?c&d: https://doi.org/10.1234/a%23b%3Fc%26d" in text


def test_the_list_says_when_it_lacks_the_papers_that_screening_forwarded(tmp_path):
    import screen_kit
    import lit_criteria
    run = screen_kit.make(tmp_path, n=2)
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        screen_kit.judge(store, "W0001", "include", "include")
    assert "W0001 (priority 3)" in (run / "needs_download.md").read_text()
    screen_kit.settings(run, "```toml", "```")
    with Store.open(run, "merge"):
        pass
    text = (run / "needs_download.md").read_text()
    assert "This list lacks the papers that the screening brought forward: plan.md: needs exactly one" in text
    assert "Nothing to download" not in text and "No papers are selected" not in text and str(tmp_path) not in text
