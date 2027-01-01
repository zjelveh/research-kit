"""`lit fetch` looks in lit's collection before it asks an index or downloads (collection wiring spec §3.4): the files
that are identified as the paper, only when no project ever had them in another place than a paper's; each one
checked as a download is; a file that is still arriving waits; a second look after the lookups; and a paper whose own
file can't be opened here is named, not downloaded again. A project that doesn't use the collection never looks."""
import pytest

import lit_collection
import lit_collection_db
import lit_collection_fetch
import lit_collection_runs
import lit_retrieval
from build_fixture import write
from collection_kit import (A, B, clock, coll, computer, event, events, lit, page1_pdf, project, run_in,  # noqa: F401
                            seen, set_collection)
from lit_collection_papers import View
from lit_fake import cr_item, oa_work, ok, pdf_bytes
from lit_store import Store
from test_lit_filing import NEW, asked, beside, files, give, linked, lines, stopped, text_of, value
from test_lit_runfiles import SCAN, TITLES, fill, found, here, line, names, own, plain, run, sha  # noqa: F401

pytestmark = pytest.mark.needs_poppler
CITED = "notes/lit/pdfs/doe2019.pdf"


def at(path, project=B, **more) -> dict:
    """A place that a file was in, as its `file` event says it."""
    return {"project": project, "path": path, "sources": "notes/lit/sources/" in path, **more}


def in_run(project=B, lit_id="W0007", when=0) -> dict:
    """A run's paper that a file was filed for, with the time on the line of its log, in minutes."""
    return {"project": project, "run": "notes/lit/searches/other", "lit_id": lit_id,
            "line": f"2026-12-20T10:{when:02}:00+00:00 r"}


def record(n, **fields) -> dict:
    """The index record of paper n, as fill() gives it to the run."""
    title, author = TITLES[n]
    return {"source": "openalex", "source_id": f"W900{n}", "fields": {
        "title": title, "authors": [author], "year": 2019, "doi": f"10.5555/w.{n}", "openalex": f"W900{n}", **fields}}


def shelved(data, *places, n=1, rec=None, who="auto", bytes_here=True, ext="pdf") -> str:
    """A file in the collection, with one event for each place it was in, in that order; identified as paper n, or as
    the paper of `rec` (n=0: not identified). Its SHA-256."""
    from lit_collection_papers import identifiers
    c = lit_collection.open_collection()
    c.files.mkdir(exist_ok=True)
    if bytes_here:
        (c.files / f"{sha(data)}.{ext}").write_bytes(data)
    for place in places or (at(CITED),):
        c.append("file", sha256=sha(data), bytes=len(data), ext=ext, pages=3, whole=True, **{"from": place})
    if n:
        rec = rec or record(n)
        c.append("id", sha256=sha(data), paper=True, identifiers=identifiers(rec["fields"]), record=rec, by=who,
                 rule="test", replaces=[])
    return sha(data)


def select(run, *ns) -> None:
    (run / "selected.txt").write_text("".join(f"W000{n}\n" for n in ns))


def ours(run, wid="W0001") -> list:
    """The lines about a paper that this look in the collection wrote."""
    return [c for c in Store(run).calls() if c["service"] == "collection" and c.get("paper") == wid]


def hosts(net) -> set:
    return {r["host"] for r in net.requests}


# -- a paper's place ---------------------------------------------------------------------------------------------------

RENAMED = {"name": "proj-b-2027", "roots": B["roots"]}
OLD, NOW, OTHER = "a" * 64, "b" * 64, "c" * 64          # a paper's file, and the ones that come after it
PLACES = {
    "a run": ([in_run()], True),
    "cited in a library": ([at(CITED)], True),
    "a library in a folder of the project": ([at(f"report/{CITED}")], True),
    "two keys in pdfs": ([at(CITED), at("notes/lit/pdfs/doe2019b.pdf")], True),
    "a run and a library": ([in_run(), at(CITED)], True),
    "a part": ([at("notes/lit/pdfs/doe2019--appendix.pdf")], False),
    "a file set aside": ([at("notes/lit/pdfs/doe2019--old-2.pdf")], False),
    "sources": ([at("notes/lit/sources/draft.pdf")], False),
    "a drafts folder": ([at("drafts/doe2019.pdf")], False),
    "a paper folder": ([at("paper/refs/doe2019.pdf")], False),
    "a loose file": ([at("doe2019.pdf")], False),
    "a folder in pdfs": ([at("notes/lit/pdfs/new/doe2019.pdf")], False),
    "the inbox": ([at("notes/lit/inbox/doe2019.pdf")], False),
    "a folder that is almost a library": ([at("my-notes/lit/pdfs/doe2019.pdf")], False),
    "a place in a library's pdfs that says sources": ([{**at(CITED), "sources": True}], False),
    "a project's own file": ([{**at(CITED), "own": True}], False),
    "a project's own file in a run": ([{**in_run(), "own": True}, at(CITED)], False),
    "no place": ([{"project": B}], False),
    "no project": ([{"path": CITED, "sources": False}], False),
    "a run with no project": ([{k: v for k, v in in_run().items() if k != "project"}], False),
    "a run that doesn't say when": ([{**in_run(), "line": "t r"}], False),
    "drafts and pdfs": ([at("drafts/doe2019.pdf"), at(CITED)], False),
    "sources and pdfs": ([at("notes/lit/sources/report.pdf"), at(CITED)], False),
    "a file set aside, and pdfs": ([at("notes/lit/pdfs/doe2019--old.pdf"), at(CITED)], False),
    "sources in one project, cited in another": ([at("notes/lit/sources/draft.pdf", A), at(CITED)], False),
    "drafts in one project, a run of another": ([at("drafts/x.pdf", A), in_run()], False),
    "drafts and a run of one project": ([in_run(), at("drafts/x.pdf")], False),
    "sources in a project with a new name": ([at(CITED), at("notes/lit/sources/x.pdf", RENAMED)], False),
    "sources after the history was written again": (
        [at(CITED), at("notes/lit/sources/x.pdf", {**B, "roots": ["c" * 40]})], False)}


def given(*those) -> set:
    """The files that can be given out, by their events in the order of their times."""
    view = View([event("file", sha256=s, at=n, **{k: v for k, v in place.items() if k == "own"},
                       **{"from": {k: v for k, v in place.items() if k != "own"}}) if s else
                 event("not-this-paper", sha256=OLD, withdraws=[], at=n, **{"from": place})
                 for n, (s, place) in enumerate(those)])
    now = lit_collection_fetch.runs_now(view)
    return {s for s, _ in those if s and lit_collection_fetch.from_a_paper(view, s, now)}


@pytest.mark.parametrize("name", PLACES)
def test_a_paper_s_place(name):
    """The order of the events doesn't matter: a computer that lags behind or a wrong clock can turn it around."""
    places, good = PLACES[name]
    for order in (places, places[::-1]):
        assert given(*((OLD, place) for place in order)) == ({OLD} if good else set())


RUNS = {
    "replaced": ([(OLD, in_run(when=1)), (NOW, in_run(when=2))], {NOW}),
    "the later line's event written first": ([(NOW, in_run(when=2)), (OLD, in_run(when=1))], {NOW}),
    "filed again after it was replaced": ([(OLD, in_run(when=1)), (NOW, in_run(when=2)), (OLD, in_run(when=3))], {OLD}),
    "two files at one time": ([(OLD, in_run()), (NOW, in_run())], set()),
    "two papers": ([(OLD, in_run()), (NOW, in_run(lit_id="W0008"))], {OLD, NOW}),
    "a time that can't be read": ([(OLD, in_run()), (NOW, {**in_run(), "line": "t r"})], set()),
    "a person's no": ([(OLD, in_run(when=1)), ("", in_run(when=2))], set()),
    "filed again after the no": ([(OLD, in_run(when=1)), ("", in_run(when=2)), (OLD, in_run(when=3))], {OLD}),
    "replaced in a run, and cited": ([(OLD, in_run(when=1)), (NOW, in_run(when=2)), (OLD, at(CITED))], {OLD, NOW}),
    "replaced in one run, the file of another": (
        [(OLD, in_run(when=1)), (NOW, in_run(when=2)), (OLD, in_run(A, when=1))], {NOW}),
    "a project with a new name": (                                  # its run's lines are all written again
        [(OLD, in_run(when=1)), (OLD, in_run(RENAMED, when=1)), (NOW, in_run(RENAMED, when=2))], {NOW})}


@pytest.mark.parametrize("name", RUNS)
def test_a_run_s_file_is_the_one_on_its_latest_line(name):
    those, good = RUNS[name]
    assert given(*those) == good


@pytest.mark.parametrize("mine, good", [
    ({"W0008": OLD}, {OLD}), ({"W0007": NOW, "W0008": OLD}, {NOW}), ({"W0008": OLD, "W0009": NOW}, set())],
    ids=["the merged paper's file", "both have one", "two merged papers have one"])
def test_the_file_of_a_paper_that_merged(mine, good):
    """W0008 and W0009 merged into W0007: which file it has isn't told by the lines, but when there is one."""
    run = in_run()["run"]
    view = View([seen(B, run, "W0007", absorbed=["W0008", "W0009"]), seen(B, run, "W0008", absorbed=["W0009"]),
                 *(event("file", sha256=s, **{"from": in_run(lit_id=w)}) for w, s in mine.items())])
    now = lit_collection_fetch.runs_now(view)
    assert {s for s in mine.values() if lit_collection_fetch.from_a_paper(view, s, now)} == good


def test_a_project_that_went_out(coll):
    """It can't make a file a paper's, and what it said against giving one out still counts."""
    draft = at("drafts/x.pdf")
    shas = [shelved(own(1), at(CITED)), shelved(own(2), in_run(), n=2), shelved(own(3), at(CITED), at(CITED, A), n=3),
            shelved(own(1, "a draft"), draft, at(CITED, A))]
    lit_collection.open_collection().append("project-out", project=B)
    view = lit_collection_db.current(lit_collection.open_collection()).view
    now = lit_collection_fetch.runs_now(view)
    assert [lit_collection_fetch.from_a_paper(view, s, now) for s in shas] == [False, False, True, False]


# -- a file from the collection ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("place", [at(CITED), in_run()])
def test_a_file_of_the_collection_is_the_paper_s_without_a_download(run, coll, net, capsys, place):
    s = shelved(own(1), place)
    linked(run, net, 1, own(1, "the publisher's"))
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.5555/w.1", TITLES[1][0])}))
    assert lit("fetch", run) == 0
    said = capsys.readouterr().out.splitlines()
    assert "fetch: W0001: ok (collection)" in said and "fetch: 1 ok, 0 check, 0 scan, 0 missing of 1 selected" in said
    assert value(run) == "ok (collection)" and (found(run).sha, found(run).where) == (s, "collection")
    [c] = lines(run)
    assert (c["service"], c["purpose"], c["outcome"], c["by"], c["identity"]) == (
        "collection", "collection", "ok", "script", "pass")
    assert (c["sha256"], c["size"], c["note"] != "", "url" in c) == (s, len(own(1)), True, False)
    assert files(coll) == {f"{s}.pdf"} and beside(run) == [text_of(own(1))]
    assert hosts(net) == {"api.crossref.org"}            # its retraction is asked about, and no link to a PDF
    assert "Widgets in Small Towns" in (run / "pdfs" / text_of(own(1))).read_text()
    net.requests.clear()
    assert lit("fetch", run) == 0 and len(lines(run)) == 1 and net.requests == []


@pytest.mark.parametrize("data, said", [(SCAN, "scan"), (pdf_bytes(["Widgets in Small Towns: A Field Study", "2019",
                                                                    *["Filler text of the invented page"] * 30]),
                                                         "check")], ids=["scan", "check"])
def test_a_file_that_a_person_has_to_confirm(run, coll, data, said):
    shelved(data, who="user")
    select(run, 1)
    assert lit("fetch", run) == 0
    assert value(run) == said and found(run).where == "collection" and not list((run / "pdfs").glob(".*"))
    assert lit("confirm", run, "W0001", "yes") == 0 and value(run) == "ok (collection)"
    assert lit("confirm", run, "W0001", "no") == 0 and value(run) == "missing: wrong-paper"
    assert lit("fetch", run) == 0 and value(run).startswith("missing: ") and len(ours(run)) == 3     # not given again


def test_a_file_that_a_library_got_from_a_run_that_kept_it(run, coll, tmp_path, net):
    """A download in one project's run is found by the run of another."""
    linked(run, net, 1, own(1))
    assert lit("fetch", run) == 0 and asked(net, 1) == 1
    other = fill(run_in(project(tmp_path / "work", "proj-c"), n=0))
    linked(other, net, 1, own(1))
    assert lit("fetch", other) == 0
    assert value(other) == "ok (collection)" and asked(net, 1) == 1


def test_a_file_that_a_run_replaced_isn_t_given_out(run, coll, tmp_path, net, clock):
    """The first one was an earlier version; both are identified as the paper."""
    first, final = own(1, "an earlier version"), own(1)
    assert give(run, 1, first) == 0
    clock.on(hours=1)
    assert give(run, 1, final) == 0
    other = fill(run_in(project(tmp_path / "work", "proj-c"), n=0))
    select(other, 1)
    assert lit("fetch", other) == 0
    assert files(coll) == {f"{sha(first)}.pdf", f"{sha(final)}.pdf"} and found(other).sha == sha(final)


# -- each reason a file is left out ------------------------------------------------------------------------------------

def _refused_here(run, s) -> None:
    Store(run).log_call(service="download", purpose="fetch", outcome="wrong-paper", paper="W0001", by="person",
                        request="r1", file_sha256=s)


def _refused_there(run, s) -> None:
    """A person said in a run of another project that the file isn't this paper; later one said that it is."""
    c = lit_collection.open_collection()
    where = in_run()
    c.append("paper", project=B, run=where["run"], lit_id="W0007", records=[record(1)], found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=s, withdraws=[], **{"from": where})
    c.append("id", sha256=s, paper=True, identifiers=["doi:10.5555/w.1"], record=record(1), by="user", replaces=[])


def _failed_before(run, s) -> None:
    Store(run).log_call(service="download", purpose="fetch", outcome="wrong-paper", paper="W0001", request="r1",
                        url="https://pub.example.org/x.pdf", sha256=s)


def _append(kind, **payload):
    return lambda run, s: lit_collection.open_collection().append(kind, sha256=s, **payload)


def _excluded(what):
    return lambda run, s: lit_collection.open_collection().append(
        "excluded", what=what or f"sha256:{s}", why="not for use")


REASONS = {
    "a part": (0, _append("part", relation="part", of={"identifiers": ["doi:10.5555/w.1"]}, by="user", replaces=[])),
    "another version": (0, _append("part", relation="version", of={"identifiers": ["doi:10.5555/w.1"]}, by="user",
                                   replaces=[])),
    "excluded": (1, _excluded(None)),
    "its paper excluded": (1, _excluded("doi:10.5555/w.1")),
    "not a paper": (0, _append("id", paper=False, by="user", replaces=[])),
    "not identified": (0, lambda run, s: None),
    "two papers": (1, _append("id", paper=True, identifiers=["doi:10.5555/w.2"], record=record(2), by="auto",
                              rule="test", replaces=[])),
    "refused in this run": (1, _refused_here),
    "refused in the collection": (1, _refused_there),
    "failed before": (1, _failed_before)}


@pytest.mark.parametrize("why", REASONS)
def test_a_file_that_is_left_out(run, coll, net, why):
    n, do = REASONS[why]
    s = shelved(own(1), in_run(), at(CITED), n=n)
    do(run, s)
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0
    assert ours(run) == [] and asked(net, 1) == 1 and (value(run), found(run).sha) == ("ok (script)", sha(NEW))


@pytest.mark.parametrize("say", [_refused_here, _failed_before])
def test_what_the_run_s_log_says_of_a_file_is_enough(run, coll, net, monkeypatch, say):
    """The collection doesn't know it (its database was busy after the command); said of a paper that merged since."""
    monkeypatch.setattr(lit_collection_runs, "after_command", lambda *a, **k: None)
    both = record(1, version_dois=["10.5555/w.2"])
    s = shelved(own(1), rec=both)
    say(run, s)
    with (run / "calls.jsonl").open() as fh:
        told = fh.read()
    (run / "calls.jsonl").write_text(told.replace('"W0001"', '"W0002"'))
    assert lit("link", run, "W0001", "W0002") == 0
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0
    assert ours(run) == [] and found(run).sha == sha(NEW)


def test_a_no_about_another_identifier_of_the_paper_holds(run, coll, net):
    """The person's no named the paper by a DOI that this run doesn't have, and the collection does."""
    both = record(1, version_dois=["10.5555/other.1"])
    s = shelved(own(1), rec=both)
    c, where = lit_collection.open_collection(), in_run()
    c.append("paper", project=B, run=where["run"], lit_id="W0007", records=[{
        "source": "crossref", "source_id": "10.5555/other.1", "fields": {
            "title": TITLES[1][0], "authors": ["Jane Doe"], "year": 2019, "doi": "10.5555/other.1"}}],
        found_by=["s1"], absorbed=[])
    c.append("not-this-paper", sha256=s, withdraws=[], **{"from": where})
    c.append("id", sha256=s, paper=True, identifiers=["doi:10.5555/w.1"], record=both, by="user", replaces=[])
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0 and ours(run) == [] and found(run).sha == sha(NEW)


@pytest.mark.parametrize("place", ["notes/lit/sources/draft.pdf", "drafts/x.pdf", "both"])
def test_a_draft_is_never_given_out(run, coll, net, place):
    places = [at(p) for p in (("notes/lit/sources/draft.pdf", "drafts/x.pdf") if place == "both" else (place,))]
    shelved(own(1), *places, who="user")
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0
    assert ours(run) == [] and asked(net, 1) == 1 and found(run).sha == sha(NEW)


def test_a_word_file_is_left_out(run, coll, net):
    shelved(own(1), ext="docx")
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0 and ours(run) == [] and asked(net, 1) == 1


def test_a_paper_is_found_by_its_index_records_only(coll, tmp_path, net):
    """Not by its title, by the DOI of a known.csv row, or by one that an agent gave."""
    import lit_merge
    other = run_in(project(tmp_path / "work"), n=0, known=(
        f'key,title,authors,year,doi\nk1,"{TITLES[1][0]}",Jane Doe,2019,10.5555/w.1\n'))
    with Store.open(other, "merge") as store:
        store.add_records([{"source": "web", "source_id": "x", "fields": {
            "title": TITLES[2][0], "authors": ["Rob Roe"], "year": 2019, "doi": "10.5555/w.2"}}], strand="s1")
        store.add_records([{"source": "openalex", "source_id": "W7003", "fields": {
            "title": TITLES[3][0], "authors": ["Ann Poe"], "year": 2019, "openalex": "W7003"}}], strand="s1")
        lit_merge.merge(store)
    for n in TITLES:
        shelved(own(n), n=n)
    works = Store(other).works()
    (other / "selected.txt").write_text("".join(f"{w}\n" for w in works))
    assert len(works) >= 2 and lit("fetch", other) == 0
    assert [c for c in Store(other).calls() if c["service"] == "collection"] == []


def test_a_file_whose_bytes_aren_t_its_name_isn_t_used(run, coll, net):
    s = shelved(own(1))
    (coll / "files" / f"{s}.pdf").write_bytes(own(1)[:-10])
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0
    assert ours(run) == [] and found(run).sha == sha(NEW)


# -- the check ---------------------------------------------------------------------------------------------------------

def test_a_candidate_that_fails_gets_one_line_and_the_next_is_tried(run, coll, net, capsys):
    wrong, broken, right = own(2), b"%PDF-1.4 no pages", own(1)
    for data in (wrong, broken, right):
        shelved(data)
    select(run, 1)
    assert lit("fetch", run) == 0
    tried = {c["sha256"]: c["outcome"] for c in ours(run)}
    assert {sha(right): "ok"}.items() <= tried.items() <= {sha(wrong): "wrong-paper", sha(broken): "error",
                                                           sha(right): "ok"}.items()
    assert value(run) == "ok (collection)" and found(run).sha == sha(right)
    assert not (run / "pdfs" / "rejected").exists() and len(files(coll)) == 3


@pytest.mark.parametrize("data, outcome", [(own(2), "wrong-paper"), (b"%PDF-1.4 no pages", "error")],
                         ids=["wrong-paper", "error"])
def test_a_candidate_that_failed_isn_t_tried_again(run, coll, net, capsys, data, outcome):
    s = shelved(data)
    select(run, 1)
    assert lit("fetch", run) == 0 and lit("fetch", run) == 0
    [c] = ours(run)
    assert (c["outcome"], c["sha256"], c.get("by"), bool(c["note"])) == (outcome, s, None, True)
    assert value(run) == "missing: not-found" and events(coll, "not-this-paper") == []
    assert [e for e in events(coll, "file") if "run" in e["from"]] == []
    lit("status", run)
    tries = {f"{outcome} 1", "not-found 1"}                                # the candidate, and the DOI's page
    assert f"2 tries ({', '.join(sorted(tries))})" in (run / "needs_download.md").read_text()


def test_a_file_that_goes_while_it_is_read_didn_t_fail(run, coll, monkeypatch):
    s = shelved(own(1))
    select(run, 1)
    real = lit_retrieval.examine

    def examine(path, image=None):
        path.unlink()
        return real(path, image)
    monkeypatch.setattr(lit_retrieval, "examine", examine)
    assert lit("fetch", run) == 0 and ours(run) == []
    monkeypatch.setattr(lit_retrieval, "examine", real)
    (coll / "files" / f"{s}.pdf").write_bytes(own(1))
    assert lit("fetch", run) == 0 and value(run) == "ok (collection)"


def test_an_older_file_under_the_paper_s_name_is_set_aside(run, coll):
    line(run, "W0001", own(2))
    here(run, "W0001.pdf", own(2))
    _refused_here(run, sha(own(2)))
    Store(run).set_retrieval("W0001", "missing: wrong-paper")
    s = shelved(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0
    assert (value(run), found(run).sha, found(run).old) == ("ok (collection)", s, None)
    assert names(run) == {"W0001.prev.pdf": own(2)}


def test_a_file_put_in_the_run_by_hand_is_left_alone(run, coll, capsys):
    shelved(own(1))
    select(run, 1)
    here(run, "W0001.pdf", b"%PDF by hand")
    assert lit("fetch", run) == 0
    assert "pdfs/W0001.pdf is there but lit didn't file it" in capsys.readouterr().out
    assert ours(run) == [] and names(run) == {"W0001.pdf": b"%PDF by hand"} and value(run) == ""


@pytest.mark.parametrize("step", ["before-aside", "before-freed", "before-line", "before-value", "before-text"])
def test_a_stop_at_each_step(run, coll, net, monkeypatch, step):
    """The paper had another file, which was refused on another computer and is still here."""
    line(run, "W0001", own(2))
    here(run, "W0001.pdf", own(2))
    _refused_here(run, sha(own(2)))
    Store(run).set_retrieval("W0001", "missing: wrong-paper")
    s = shelved(own(1))
    linked(run, net, 1, NEW)
    stopped(monkeypatch, step, "fetch", run)
    logged = step in ("before-value", "before-text")
    assert [c["outcome"] for c in ours(run)] == (["ok"] if logged else [])
    assert value(run) == ("ok (collection)" if step == "before-text" else "missing: wrong-paper")
    assert sha(own(2)) in {sha(x) for x in names(run).values()} and f"{s}.pdf" in files(coll)
    assert lit("merge", run) == 0 and value(run) == ("ok (collection)" if logged else "missing: wrong-paper")
    assert lit("fetch", run) == 0
    assert (value(run), found(run).sha, len(ours(run)), asked(net, 1)) == ("ok (collection)", s, 1, 0)
    assert names(run) == {"W0001.prev.pdf": own(2)} and lit("path", run, "W0001") == 0
    assert text_of(own(1)) in beside(run)
    assert not list((run / "pdfs").glob(".*"))


# -- arriving, and gone ------------------------------------------------------------------------------------------------

@pytest.fixture
def far(coll, tmp_path, monkeypatch):
    """A function that shelves a file from another computer, whose bytes aren't here yet."""
    def shelve(data, *places, **kw) -> str:
        with monkeypatch.context() as m:
            computer(m, tmp_path, "host-b")
            return shelved(data, *places, bytes_here=False, **kw)
    return shelve


def test_a_paper_whose_file_is_arriving_waits(run, coll, far, net, capsys):
    s = far(own(1))
    linked(run, net, 1, NEW)
    Store(run).set_retrieval("W0001", "missing: paywalled")
    net.add("api.crossref.org", "/works/", ok({"message": cr_item("10.5555/w.1", TITLES[1][0])}))
    capsys.readouterr()
    assert lit("fetch", run) == 0
    said = capsys.readouterr().out.splitlines()
    assert "fetch: W0001: in the collection, not synced here yet" in said
    assert "fetch: 0 ok, 0 check, 0 scan, 0 missing of 1 selected; 1 in the collection, not synced here yet" in said
    assert value(run) == "missing: paywalled" and hosts(net) == {"api.crossref.org"}
    assert lit("fetch", run) == 0
    assert [(c["outcome"], c["sha256"]) for c in ours(run)] == [("deferred", s)]            # said once
    (coll / "files" / f"{s}.pdf").write_bytes(own(1))
    assert lit("fetch", run) == 0
    assert (value(run), found(run).sha, asked(net, 1)) == ("ok (collection)", s, 0)


def test_a_paper_that_waits_isn_t_among_those_to_download(run, coll, far, capsys):
    """Also in the lists that later commands write, until the file is here and fetched, or gone."""
    s = far(own(1))
    select(run, 1, 2)
    assert lit("fetch", run) == 0
    for _ in range(2):
        todo, _, waits = (run / "needs_download.md").read_text().partition("## Not to download")
        assert "W0002" in todo and "W0001" not in todo
        assert "W0001: Widgets in Small Towns" in waits and "W0002" not in waits
        assert lit("status", run) == 0
    select(run, 1)
    assert lit("status", run) == 0
    text = (run / "needs_download.md").read_text()
    assert "Not to download" in text and "every selected paper has a file" not in text
    (coll / "files" / f"{s}.pdf").write_bytes(own(1))
    assert lit("status", run) == 0 and "Not to download" in (run / "needs_download.md").read_text()
    assert lit("fetch", run) == 0 and "every selected paper has a file" in (run / "needs_download.md").read_text()


@pytest.mark.parametrize("how", ["the project went out", "the folder can't be reached"])
def test_only_a_project_that_is_in_has_papers_that_wait(run, coll, far, tmp_path, how):
    far(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0 and "## Not to download" in (run / "needs_download.md").read_text()
    if how == "the project went out":
        write(run.parents[3] / "lit.toml", 'collection = "out"\n')
    else:
        set_collection(tmp_path / "elsewhere")
    assert lit("status", run) == 0
    text = (run / "needs_download.md").read_text()
    assert "Not to download" not in text and "W0001 (priority" in text


def test_a_paper_whose_file_went_while_it_waited_is_to_be_downloaded(run, coll, far):
    s = far(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0
    shelved(own(1), bytes_here=False)                                   # it came here, and is gone since
    assert lit("status", run) == 0
    text = (run / "needs_download.md").read_text()
    assert "Not to download" not in text and "W0001 (priority" in text and "nothing yet" in text and s


def test_the_user_can_file_a_copy_of_an_arriving_paper(run, coll, far):
    far(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0 and value(run) == ""
    assert give(run, 1, own(1)) == 0 and value(run) == "ok (library)"


def test_a_file_that_is_here_goes_before_one_that_is_arriving(run, coll, far, capsys):
    """Candidates are tried by SHA-256: one that is arriving comes before the file that is here, and one after it."""
    s = shelved(own(1))
    others = [own(1, f"copy {n}") for n in range(40)]
    far(next(x for x in others if sha(x) < s))
    far(next(x for x in others if sha(x) > s))
    select(run, 1)
    assert lit("fetch", run) == 0
    assert (value(run), found(run).sha) == ("ok (collection)", s)
    assert "not synced here yet" not in capsys.readouterr().out


def test_a_paper_waits_when_the_file_that_is_here_failed(run, coll, far, net, capsys):
    far(own(1))
    shelved(own(2))
    linked(run, net, 1, NEW)
    for _ in range(2):
        assert lit("fetch", run) == 0
        assert "fetch: W0001: in the collection, not synced here yet" in capsys.readouterr().out
    assert sorted(c["outcome"] for c in ours(run)) == ["deferred", "wrong-paper"]
    assert asked(net, 1) == 0 and value(run) == ""


def test_a_file_that_is_gone_from_the_collection_is_no_reason_to_wait(run, coll, net):
    shelved(own(1), bytes_here=False)
    linked(run, net, 1, NEW)
    assert lit("fetch", run) == 0
    assert (value(run), found(run).sha) == ("ok (script)", sha(NEW))


@pytest.mark.parametrize("state, why", [
    ("gone", "its file is gone from the collection, or not synced back yet"),
    ("arriving", "its file is in lit's collection, not synced here yet (stored 20"),
    ("no", "its file isn't on this computer, and lit's collection doesn't have it")])
def test_a_paper_whose_own_file_can_t_be_opened_is_named(run, coll, far, net, capsys, state, why):
    line(run, "W0001", own(1))
    linked(run, net, 1, NEW)
    if state == "gone":
        shelved(own(1), bytes_here=False)
    elif state == "arriving":
        far(own(1))
    capsys.readouterr()
    assert lit("fetch", run) == 0
    said = capsys.readouterr().out
    assert f"fetch: W0001: {why}" in said and "not downloaded again" in said and "1 ok, 0 check" in said
    assert asked(net, 1) == 0 and value(run) == "ok (script)" and len(lines(run)) == 1


def test_a_paper_whose_file_can_be_opened_isn_t_named(run, coll, capsys):
    shelved(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0
    capsys.readouterr()
    assert lit("fetch", run) == 0 and "W0001" not in capsys.readouterr().out


# -- when it looks -----------------------------------------------------------------------------------------------------

def test_a_second_look_after_the_lookups(run, coll, far, net, capsys):
    """The run knows the paper by its OpenAlex ID, the collection by a DOI that OpenAlex's answer brings."""
    import lit_merge
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": "W7004", "fields": {
            "title": "Gadget Repair in Harbour Towns", "authors": ["Lee Moe"], "year": 2019, "openalex": "W7004"}}],
            strand="s1")
        lit_merge.merge(store)
    copies = sorted((page1_pdf("Gadget Repair in Harbour Towns", "Lee Moe", lines=[f"copy {n}"]) for n in range(3)),
                    key=sha)
    data = copies[1]
    for shelve, copy in ((far, copies[0]), (shelved, data), (far, copies[2])):          # two more are arriving
        shelve(copy, rec={"source": "crossref", "source_id": "10.5555/g.4", "fields": {
            "title": "Gadget Repair in Harbour Towns", "authors": ["Lee Moe"], "year": 2019, "doi": "10.5555/g.4"}})
    select(run, 4)
    net.add("api.openalex.org", "/works", ok({"results": [oa_work(
        7004, "Gadget Repair in Harbour Towns", ("Lee Moe",), doi="10.5555/g.4",
        primary_location={"is_oa": True, "pdf_url": "https://pub.example.org/w4.pdf"})]}))
    assert lit("fetch", run) == 0
    assert "api.openalex.org" in hosts(net) and "pub.example.org" not in hosts(net)
    assert value(run, "W0004") == "ok (collection)" and found(run, "W0004").sha == sha(data)
    assert "not synced here yet" not in capsys.readouterr().out


def test_a_file_that_the_lookups_show_to_be_arriving(run, coll, far, net, capsys):
    import lit_merge
    with Store.open(run, "merge") as store:
        store.add_records([{"source": "openalex", "source_id": "W7004", "fields": {
            "title": TITLES[1][0] + " Again", "authors": ["Jane Doe"], "year": 2019, "openalex": "W7004"}}],
            strand="s1")
        lit_merge.merge(store)
    far(own(1), rec=record(1, openalex="W7777", doi="10.5555/g.4"))
    select(run, 4)
    net.add("api.openalex.org", "/works", ok({"results": [oa_work(
        7004, TITLES[1][0] + " Again", doi="10.5555/g.4",
        primary_location={"is_oa": True, "pdf_url": "https://pub.example.org/w4.pdf"})]}))
    assert lit("fetch", run) == 0
    assert "pub.example.org" not in hosts(net) and value(run, "W0004") == ""
    assert "fetch: W0004: in the collection, not synced here yet" in capsys.readouterr().out


def test_the_database_is_opened_once_and_only_when_a_paper_has_no_file(run, coll, monkeypatch):
    opened, real = [], lit_collection_db.current
    monkeypatch.setattr(lit_collection_db, "current", lambda *a, **k: opened.append(1) or real(*a, **k))
    monkeypatch.setattr(lit_collection_runs, "after_command", lambda *a, **k: None)
    line(run, "W0001", own(1))
    select(run, 1)
    assert lit("fetch", run) == 0 and opened == []
    select(run, 1, 2, 3)
    assert lit("fetch", run) == 0 and opened == [1]


@pytest.mark.parametrize("declared", ["out", None])
def test_a_project_that_doesn_t_use_the_collection_never_looks(coll, tmp_path, net, monkeypatch, capsys, declared):
    other = fill(run_in(project(tmp_path / "work", "proj-c", declared), n=0))
    shelved(own(1))
    line(other, "W0002", own(2))
    linked(other, net, 1, NEW)
    linked(other, net, 2, NEW)
    monkeypatch.setattr(lit_collection_runs, "after_command", lambda *a, **k: None)
    monkeypatch.setattr(lit_collection_db, "current", lambda *a, **k: pytest.fail("the database was opened"))
    capsys.readouterr()
    assert lit("fetch", other) == 0
    assert capsys.readouterr().out.splitlines() == ["fetch: W0001: ok (script)",
                                                    "fetch: 2 ok, 0 check, 0 scan, 0 missing of 2 selected"]
    assert names(other) == {"W0001.pdf": NEW} and ours(other) == []


def test_with_no_collection_set(plain, net, capsys):
    linked(plain, net, 1, own(1))
    capsys.readouterr()
    assert lit("fetch", plain) == 0
    assert capsys.readouterr().out.splitlines() == ["fetch: W0001: ok (script)",
                                                    "fetch: 1 ok, 0 check, 0 scan, 0 missing of 1 selected"]
    assert names(plain) == {"W0001.pdf": own(1)}


def test_with_no_collection_set_the_same_lookups_are_sent(plain, net):
    """In the order of selected.txt, whatever the priorities are, so that an answer kept from before is found again."""
    (plain / "selected.txt").write_text("W0003 2\nW0001 1\nW0002 3\n")
    net.add("api.semanticscholar.org", "/graph/v1/paper/batch", ok([]))
    assert lit("fetch", plain) == 0
    [asked_for] = [r["body"]["ids"] for r in net.requests if r["host"] == "api.semanticscholar.org"]
    assert asked_for == ["DOI:10.5555/w.3", "DOI:10.5555/w.1", "DOI:10.5555/w.2"]


def test_a_run_with_a_link_among_its_files_isn_t_given_a_file(run, coll, tmp_path, net):
    """Nothing of such a run goes to the collection, so the collection wouldn't know that the run uses the file."""
    shelved(own(1))
    linked(run, net, 1, NEW)
    (tmp_path / "elsewhere.txt").write_text("notes\n")
    (run / "more.txt").symlink_to(tmp_path / "elsewhere.txt")
    assert lit("fetch", run) == 0
    assert ours(run) == [] and names(run) == {"W0001.pdf": NEW}


def test_a_python_without_full_text_search_stops_first(run, coll, net, monkeypatch, capsys):
    monkeypatch.setattr(lit_collection_db, "PROBE", "CREATE VIRTUAL TABLE t USING no_such_module(x)")
    linked(run, net, 1, NEW)
    net.requests.clear()
    assert lit("fetch", run) == 2 and net.requests == [] and value(run) == ""
    assert "FTS5" in capsys.readouterr().err


# -- what the collection is told ---------------------------------------------------------------------------------------

def test_the_hook_writes_where_the_file_is_used_and_no_second_id(run, coll):
    s = shelved(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0
    [e] = [e for e in events(coll, "file") if "run" in e["from"]]
    assert (e["sha256"], e["from"]["lit_id"], e["whole"], e["pages"]) == (s, "W0001", True, 3)
    assert len(events(coll, "id")) == 1
    n = len(events(coll))
    assert lit("collection", "sync", run) == 0 and len(events(coll)) == n


def both_versions(run) -> dict:
    """The run's W0001 has the preprint's record too, joined by a person's link; the preprint's record."""
    preprint = {"source": "arxiv", "source_id": "2101.00001", "fields": {
        "title": TITLES[1][0], "authors": ["Jane Doe"], "year": 2019, "arxiv": "2101.00001"}}
    import lit_merge
    with Store.open(run, "merge") as store:
        store.add_records([preprint], strand="s1")
        lit_merge.merge(store)
    assert len(Store(run).works()) == 3                 # one paper with W0001, by its title
    return preprint


@pytest.mark.parametrize("answer", [None, "yes"])
def test_a_file_stays_the_version_that_the_collection_says(run, coll, answer):
    """The file is the preprint; the run has the preprint and the article as one paper. Another id, of the article,
    would make the file a conflict of two papers."""
    preprint = both_versions(run)
    data = SCAN if answer else own(1)
    s = shelved(data, rec=preprint, who="user" if answer else "agent")
    select(run, 1)
    assert lit("fetch", run) == 0 and value(run) == ("scan" if answer else "ok (collection)")
    if answer:
        assert lit("confirm", run, "W0001", answer) == 0 and value(run) == "ok (collection)"
    view = lit_collection_db.current(lit_collection.open_collection()).view
    assert view.files[s].state == "identified" and view.paper_of("arxiv:2101.00001").files == [s]


def test_a_person_s_no_withdraws_the_collection_s_word(run, coll):
    s = shelved(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0 and lit("confirm", run, "W0001", "no") == 0
    assert value(run) == "missing: wrong-paper" and files(coll) == {f"{s}.pdf"}
    view = lit_collection_db.current(lit_collection.open_collection()).view
    assert view.files[s].state == "unidentified"
    assert lit("fetch", run) == 0 and [c["outcome"] for c in ours(run)] == ["ok", "wrong-paper"]


# -- the counts --------------------------------------------------------------------------------------------------------

def test_a_file_of_the_collection_counts_as_a_file(run, coll):
    shelved(own(1))
    shelved(own(2), n=2, bytes_here=False)
    select(run, 1, 2)
    assert lit("fetch", run) == 0 and lit("status", run) == 0
    status = (run / "status.md").read_text()
    assert "- retrieved: 1; not retrieved: 1 (" in status and "| collection | collection | 1 |" in status
    missing = (run / "needs_download.md").read_text()
    assert TITLES[2][0] in missing and TITLES[1][0] not in missing


def test_a_strand_that_is_called_collection_counts_its_own_lines_only(coll, tmp_path):
    import lit_views
    strand = {"id": "collection", "source": "collection", "query": "widgets"}
    given = {"time": "2026-12-31T10:00:00+00:00", "service": "collection", "purpose": "collection", "outcome": "ok",
             "paper": "W0001", "request": "r1", "by": "script"}
    assert lit_views.strand_lines({"strands": [strand]}, [given], [], [], [])[0].startswith("- collection")
    assert "not run" in lit_views.strand_lines({"strands": [strand]}, [given], [], [], [])[0]
    search = {**{k: v for k, v in given.items() if k not in ("paper", "by")}, "request": "r2", "held": 3}
    assert "done" in lit_views.strand_lines({"strands": [strand]}, [search, given], [], [], [])[0]


def test_the_prisma_flow_names_no_search_for_a_file_of_the_collection(run, coll):
    import lit_prisma
    shelved(own(1))
    select(run, 1)
    assert lit("fetch", run) == 0 and lit_prisma.searched(Store(run)) == []
