"""`lit collection find`, `text` and `show` (collection spec §4.1 to §4.3, plan settled points 16 and 17): the words
as an FTS5 query (together, phrases, OR, punctuation as spaces); find's filters; each paper with its files and its
sightings' states; passages with their PDF page; one paper by any identifier or SHA-256; excluded papers and files,
and papers only a project gone out holds, found by nothing; JSON; no absolute path but the collection's files, and
nothing written to the collection. Files and texts are made by hand (put_text): no poppler."""
import json
import re

import pytest

import lit_collection
from collection_kit import A, B, coll, lit, put_text, snapshot  # noqa: F401 - coll is a fixture
from lit_collection_find import fts_query, state_words
from lit_fake import FILLER
from lit_paths import LitError

RUN = "notes/lit/searches/run"
C = {"name": "proj-c", "roots": ["c" * 40]}
MEANING = "The search matches words, not meaning: try other wordings"


def record(source, sid, title, authors, year, **more) -> dict:
    fields = {"title": title, "authors": list(authors), "year": year, "venue": "Town Studies", **more}
    if source == "openalex":
        fields["openalex"] = sid
    return {"source": source, "source_id": sid, "fields": fields}


ONE = record("openalex", "W9001", "Invented widget study in small towns", ["Jane Doe", "Rob Roe"], 2019,
             doi="10.5555/w.1", pmid="77", abstract="Invented widgets were counted in towns of every size.")
ONE_CR = record("crossref", "10.5555/w.1", "Invented widget study in small towns", ["Jane Doe", "Rob Roe"], 2019,
                doi="10.5555/w.1")
TWO = record("openalex", "W9002", "Gizmo pricing in rural counties", ["Ann Poe"], 2018, doi="10.5555/w.2",
             abstract="Invented gizmo prices rose in rural counties.")
THREE = record("openalex", "W9003", "Councils and their meeting budgets", ["Ana López", "Bo Ray", "Cy Fay", "Di Kay"],
               2020, doi="10.5555/w.3", abstract="Invented town councils met to set their budgets.")


def c():
    return lit_collection.open_collection()


def held(rec, project=A, lit_id="W0001", run=RUN) -> str:
    return c().append("paper", project=project, run=run, lit_id=lit_id, records=[rec], found_by=["s1"], absorbed=[])


def decide(lit_id, stage, kind, project=A, code="", hidden=False, waiting=False, run=RUN) -> str:
    return c().append("decision", project=project, run=run, lit_id=lit_id, stage=stage,
                      state={"kind": kind, "by": "agents", "code": code, "waiting": waiting, "hidden": hidden})


def ided(sha, rec, by="auto", **more) -> str:
    import lit_collection_papers
    return c().append("id", sha256=sha, paper=True, identifiers=lit_collection_papers.identifiers(rec["fields"]),
                      record=rec, by=by, replaces=[], **more)


def page(*lines) -> str:
    """A page: its lines, then filler, so that no file here is a scan."""
    return "\n".join([*lines, *FILLER]) + "\n"


def three(coll):
    """The three papers, each held by a run: ONE and TWO in proj-a, THREE in proj-b."""
    held(ONE)
    held(TWO, lit_id="W0002")
    held(THREE, project=B, lit_id="W0003")


def out(capsys, *args, code=0) -> str:
    capsys.readouterr()
    assert lit("collection", *args) == code
    return capsys.readouterr().out


def keys(text: str) -> list:
    return re.findall(r"^\d+\. (\S+)", text, re.M)


def test_fts_query():
    assert fts_query("pretrial detention") == '"pretrial" AND "detention"'
    assert fts_query('"failure to appear" bail') == '"failure to appear" AND "bail"'
    assert fts_query("detention OR remand bail") == '("detention" OR "remand") AND "bail"'
    assert fts_query("failure-to-appear") == '"failure" AND "to" AND "appear"'
    assert fts_query('widgets "towns') == '"widgets" AND "towns"'
    assert fts_query("widget* NEAR(towns)") == '"widget" AND "NEAR" AND "towns"'
    for nothing in ("OR", "", '" "', "* -"):
        with pytest.raises(LitError, match="no words to search for"):
            fts_query(nothing)


def test_state_words():
    s = {"kind": "exclude", "by": "agents", "code": "", "waiting": False, "hidden": False}
    assert state_words("abstract", {**s, "kind": "undecided"}) == "not screened yet"
    assert state_words("abstract", {**s, "kind": "forward"}) == "forwarded on title and abstract"
    assert state_words("abstract", {**s, "code": "no-towns"}) == "excluded on title and abstract (no-towns)"
    assert state_words("abstract", {**s, "kind": "review"}) == "a review, set aside on title and abstract"
    assert state_words("abstract", {**s, "kind": "out"}) == "out of scope"
    assert state_words("fulltext", {**s, "kind": "undecided"}) == "forwarded, not decided at full text"
    assert state_words("fulltext", {**s, "kind": "include"}) == "included at full text"
    assert state_words("fulltext", s) == "excluded at full text"
    assert state_words("fulltext", {**s, "kind": "review"}) == "a review, set aside at full text"
    assert state_words("abstract", {**s, "hidden": True}) == \
        "excluded on title and abstract (its reason hidden until the user judges it)"
    assert state_words("abstract", {**s, "kind": "forward", "waiting": True}) == \
        "forwarded on title and abstract, waiting for the user"


def test_find_matches_words_together_phrases_or_and_word_forms(coll, capsys):
    three(coll)
    assert keys(out(capsys, "find", "widgets", "towns")) == ["doi:10.5555/w.1"]
    assert keys(out(capsys, "find", '"town councils"')) == ["doi:10.5555/w.3"]
    assert sorted(keys(out(capsys, "find", "gizmo", "OR", "councils"))) == ["doi:10.5555/w.2", "doi:10.5555/w.3"]
    assert "doi:10.5555/w.1" in keys(out(capsys, "find", "town"))          # towns, by its stem
    assert keys(out(capsys, "find", "widget-towns")) == ["doi:10.5555/w.1"]
    assert keys(out(capsys, "find", "Doe")) == ["doi:10.5555/w.1"]             # authors are searched too


def test_the_filters(coll, capsys):
    three(coll)
    ided(put_text(coll, b"a file of proj-b", [page("Gizmo pricing in rural counties")],
                  project=B, path="notes/lit/pdfs/poe.pdf", sources=False), TWO)
    every = ["doi:10.5555/w.1", "doi:10.5555/w.2", "doi:10.5555/w.3"]
    assert sorted(keys(out(capsys, "find", "invented"))) == every
    assert keys(out(capsys, "find", "invented", "--year", "2019")) == ["doi:10.5555/w.1"]
    assert sorted(keys(out(capsys, "find", "invented", "--year", "2018-2020"))) == every
    assert sorted(keys(out(capsys, "find", "invented", "--year", "2019-2020"))) == ["doi:10.5555/w.1",
                                                                                     "doi:10.5555/w.3"]
    assert keys(out(capsys, "find", "invented", "--author", "Doe")) == ["doi:10.5555/w.1"]
    assert keys(out(capsys, "find", "invented", "--author", "roe")) == ["doi:10.5555/w.1"]
    assert keys(out(capsys, "find", "invented", "--author", "Lopez")) == ["doi:10.5555/w.3"]
    assert keys(out(capsys, "find", "invented", "--author", "Do")) == []
    assert sorted(keys(out(capsys, "find", "invented", "--project", "proj-b"))) == ["doi:10.5555/w.2",
                                                                                     "doi:10.5555/w.3"]
    assert len(keys(out(capsys, "find", "invented", "--limit", "1"))) == 1
    capsys.readouterr()
    assert lit("collection", "find", "invented", "--year", "twenty") == 2
    assert "--year" in capsys.readouterr().err


def test_find_shows_files_and_sightings(coll, capsys):
    held(ONE)
    held(ONE_CR, project=B, lit_id="W0004")
    held(THREE, lit_id="W0003")
    held(TWO, project=B, lit_id="W0005")
    decide("W0001", "abstract", "forward")
    first = decide("W0001", "fulltext", "include")
    second = decide("W0004", "abstract", "exclude", project=B, code="no-towns")
    decide("W0003", "abstract", "exclude", hidden=True)
    sha = put_text(coll, b"widgets", [page("Invented widget study in small towns")])
    ided(sha, ONE)
    far = "f" * 64                                         # a file whose bytes haven't synced here
    c().append("file", sha256=far, bytes=10, ext="pdf", pages=3, whole=False,
               **{"from": {"project": B, "path": "notes/lit/pdfs/doe.pdf", "sources": False}})
    ided(far, ONE)
    me = first.rsplit(":", 1)[0]
    text = out(capsys, "find", "invented")
    assert text.splitlines()[-1] == f"find: 3 papers. {MEANING} too."
    blocks = re.split(r"\n(?=\d+\. )", "\n".join(text.splitlines()[:-1]))
    one = next(b for b in blocks if "doi:10.5555/w.1" in b.splitlines()[0])
    assert one.splitlines()[1:] == [
        "   Jane Doe, Rob Roe (2019). Invented widget study in small towns. Town Studies.",
        f"   files: {coll}/files/{sha}.pdf (1 page); 1 not synced here yet",
        f"   proj-a, {RUN}, W0001: included at full text ({me})",
        f"   proj-b, {RUN}, W0004: excluded on title and abstract (no-towns) ({second.rsplit(':', 1)[0]})"]
    assert one.splitlines()[0].endswith("doi:10.5555/w.1 (also openalex:W9001, pmid:77)")
    three_ = next(b for b in blocks if "doi:10.5555/w.3" in b.splitlines()[0])
    assert three_.splitlines()[1] == ("   Ana López, Bo Ray, Cy Fay et al. (2020). Councils and their meeting budgets. "
                                      "Town Studies.")
    assert three_.splitlines()[2:] == [
        "   files: none",
        f"   proj-a, {RUN}, W0003: excluded on title and abstract (its reason hidden until the user judges it) "
        f"({me})"]
    two = next(b for b in blocks if "doi:10.5555/w.2" in b.splitlines()[0])
    assert two.splitlines()[3:] == [f"   proj-b, {RUN}, W0005: not screened ({me})"]


def test_text_gives_passages_with_their_pdf_page(coll, capsys):
    held(TWO, lit_id="W0002")
    held(THREE, lit_id="W0003")
    two = put_text(coll, b"gizmos", [page("Gizmo pricing in rural counties"),
                                     page("Prices in the market were steady.", "the gizmo tariff fell",
                                          "Towns kept their budgets.")])
    ided(two, TWO)
    other = put_text(coll, b"councils", [page("Councils and their meeting budgets", "the gizmo tariff fell")])
    ided(other, THREE)
    put_text(coll, b"a scan", ["the gizmo tariff fell", "", ""])          # under 200 characters: a scan
    got = out(capsys, "text", "gizmo tariff", "--paper", "doi:10.5555/w.2").splitlines()
    assert got == [f"doi:10.5555/w.2, PDF page 2 ({coll}/files/{two}.pdf)",
                   "  Prices in the market were steady.",
                   "  the gizmo tariff fell",
                   "  Towns kept their budgets.",
                   f"text: 1 passage in 1 paper. {MEANING} too."]
    every = out(capsys, "text", "gizmo tariff")
    heads = [x for x in every.splitlines() if not x.startswith(" ") and not x.startswith("text: ")]
    assert sorted(heads) == sorted([f"doi:10.5555/w.2, PDF page 2 ({coll}/files/{two}.pdf)",
                                    f"doi:10.5555/w.3, PDF page 1 ({coll}/files/{other}.pdf)"])
    assert every.splitlines()[-1] == f"text: 2 passages in 2 papers. {MEANING} too."
    first = out(capsys, "text", "gizmo tariff", "--paper", "doi:10.5555/w.3").splitlines()
    assert first[1:3] == ["  Councils and their meeting budgets", "  the gizmo tariff fell"]


def test_text_keeps_apart_windows_that_don_t_touch(coll, capsys):
    sha = put_text(coll, b"far apart", [page("Widgets were counted.", "A first line.", "A second line.",
                                             "A third line.", "Widgets again, at the end.")])
    got = out(capsys, "text", "widgets").splitlines()
    assert got == [f"file:{sha}, PDF page 1 ({coll}/files/{sha}.pdf)",
                   "  Widgets were counted.", "  A first line.", "  ...", "  A third line.",
                   "  Widgets again, at the end.", f"  {FILLER[0]}",
                   f"text: 1 passage in 1 paper. {MEANING} too."]


def test_show_by_any_identifier_or_sha256(coll, capsys):
    held(ONE)
    held(ONE_CR, project=B, lit_id="W0004")
    decide("W0001", "fulltext", "include")
    sha = put_text(coll, b"widgets", [page("Invented widget study in small towns")])
    ided(sha, ONE, rule="page 1: title, first author, year")
    far = "e" * 64
    c().append("file", sha256=far, bytes=10, ext="pdf", pages=3, whole=False,
               **{"from": {"project": B, "run": RUN, "lit_id": "W0004"}})
    agent = ided(far, ONE, by="agent", evidence={"title": "Invented widget study", "author": "Doe", "year": "2019"})
    me = agent.rsplit(":", 1)[0]
    shown = out(capsys, "show", "doi:10.5555/w.1")
    for name in ("openalex:W9001", "pmid:77", sha, f"sha256:{sha}", "https://doi.org/10.5555/w.1"):
        assert out(capsys, "show", name) == shown
    assert shown.splitlines() == [
        "doi:10.5555/w.1",
        "identifiers: doi:10.5555/w.1, openalex:W9001, pmid:77",
        "title: Invented widget study in small towns",
        "authors: Jane Doe, Rob Roe",
        "year: 2019",
        "venue: Town Studies",
        "abstract: Invented widgets were counted in towns of every size.",
        "records:",
        "  openalex W9001",
        "  crossref 10.5555/w.1",
        "files:",
        f"  {coll}/files/{sha}.pdf, PDF, 1 page, identified by the automatic test, from proj-a, "
        f"notes/lit/pdfs/{sha[:12]}.pdf",
        f"  not synced here yet, PDF, 3 pages, identified by an agent ({me}), quoting \"Invented widget study\", "
        f"\"Doe\", \"2019\", from proj-b, {RUN}, W0004",
        "parts: none",
        "in:",
        f"  proj-a, {RUN}, W0001: included at full text ({me})",
        f"  proj-b, {RUN}, W0004: not screened ({me})"]
    alone = put_text(coll, b"nobody knows", [page("A file no one has identified")])
    got = out(capsys, "show", f"file:{alone}").splitlines()
    assert got[0] == f"file:{alone}"
    assert f"  {coll}/files/{alone}.pdf, PDF, 1 page, not identified yet, from proj-a, " \
           f"notes/lit/pdfs/{alone[:12]}.pdf" in got
    assert "in: none" in got and "records: none" in got
    capsys.readouterr()
    assert lit("collection", "show", "doi:10.5555/w.404") == 2
    assert "no paper or file in the collection has doi:10.5555/w.404" in capsys.readouterr().err
    assert lit("collection", "show", "not-an-identifier") == 2


def test_excluded_and_hidden_papers_are_left_out(coll, capsys):
    held(ONE)
    held(TWO, lit_id="W0002")
    two = put_text(coll, b"gizmos", [page("Gizmo pricing in rural counties", "the gizmo tariff fell")])
    ided(two, TWO)
    junk = put_text(coll, b"junk", [page("A widget tariff list", "the gizmo tariff fell")])
    ided(junk, ONE)
    assert lit("collection", "exclude", "doi:10.5555/w.2", "--why", "not about widgets") == 0
    assert lit("collection", "exclude", junk, "--why", "a duplicate scan") == 0
    held(THREE, project=C, lit_id="W0003")
    gone = put_text(coll, b"proj-c's", [page("Councils and their meeting budgets", "the gizmo tariff fell")],
                    project=C, path="notes/lit/pdfs/c.pdf", sources=False)
    c().append("project-out", project=C)
    assert keys(out(capsys, "find", "invented")) == ["doi:10.5555/w.1"]
    found = out(capsys, "find", "widget")
    assert "files: none" in found and junk not in found
    assert out(capsys, "find", "gizmo").splitlines() == [f"find: no paper matches. {MEANING}."]
    assert out(capsys, "find", "councils").splitlines() == [f"find: no paper matches. {MEANING}."]
    assert out(capsys, "text", "gizmo tariff").splitlines() == [f"text: no passage matches. {MEANING}."]
    shown = out(capsys, "show", "doi:10.5555/w.2").splitlines()
    assert shown[-1] == "excluded: not about widgets"
    assert any(x.endswith(", excluded: a duplicate scan") for x in out(capsys, "show", junk).splitlines())
    capsys.readouterr()
    for hidden in ("doi:10.5555/w.3", gone):
        assert lit("collection", "show", hidden) == 2
        assert "no paper or file in the collection has" in capsys.readouterr().err


def test_json_output(coll, capsys):
    held(ONE)
    decide("W0001", "fulltext", "include")
    sha = put_text(coll, b"widgets", [page("Invented widget study in small towns", "the widget tariff fell")])
    ided(sha, ONE)
    [found] = json.loads(out(capsys, "find", "widget", "--json"))
    assert set(found) == {"key", "identifiers", "title", "authors", "year", "venue", "files", "in"}
    assert found["key"] == "doi:10.5555/w.1" and found["identifiers"] == ["doi:10.5555/w.1", "openalex:W9001",
                                                                          "pmid:77"]
    assert found["authors"] == ["Jane Doe", "Rob Roe"] and found["year"] == 2019
    [f] = found["files"]
    assert f["sha256"] == sha and f["path"] == f"{coll}/files/{sha}.pdf" and f["pages"] == 1
    [s] = found["in"]
    assert (s["project"], s["run"], s["lit_id"], s["state"]) == ("proj-a", RUN, "W0001", "included at full text")
    [p] = json.loads(out(capsys, "text", "widget tariff", "--json"))
    assert set(p) == {"key", "sha256", "page", "path", "lines"}
    assert (p["key"], p["sha256"], p["page"], p["path"]) == ("doi:10.5555/w.1", sha, 1, f"{coll}/files/{sha}.pdf")
    assert p["lines"] == ["Invented widget study in small towns", "the widget tariff fell", FILLER[0]]
    one = json.loads(out(capsys, "show", "pmid:77", "--json"))
    assert {"key", "identifiers", "title", "authors", "year", "venue", "files", "in", "records", "abstract", "parts",
            "excluded"} <= set(one)
    assert one["abstract"] == ONE["fields"]["abstract"] and one["parts"] == [] and one["excluded"] is None
    assert [(r["source"], r["source_id"]) for r in one["records"]] == [("openalex", "W9001")]
    assert json.loads(out(capsys, "find", "nothing-like-it", "--json")) == []


def test_no_absolute_path_but_the_collection_s(coll, capsys, tmp_path, monkeypatch):
    held(ONE)
    held(TWO, project=B, lit_id="W0002")
    decide("W0001", "abstract", "forward")
    sha = put_text(coll, b"widgets", [page("Invented widget study in small towns", "the widget tariff fell")])
    ided(sha, ONE)
    c().append("file", sha256="d" * 64, bytes=10, ext="pdf", pages=3,
               **{"from": {"project": B, "run": RUN, "lit_id": "W0002"}})
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    out(capsys, "find", "widget")                               # the database brought up to date once
    before = snapshot(coll)
    outputs = [out(capsys, *args) for args in (
        ("find", "widget"), ("find", "invented", "--json"), ("text", "widget tariff"), ("text", "widget", "--json"),
        ("show", "doi:10.5555/w.1"), ("show", sha, "--json"), ("show", "d" * 64), ("find", "gizmo"))]
    for text in outputs:
        for path in re.findall(r"(?<!\S)/\S+", text) + re.findall(r'"(/[^"]+)"', text):
            assert path.startswith(str(coll)), (path, text)
    assert any(str(coll) in text for text in outputs)
    assert snapshot(coll) == before
    assert list(elsewhere.iterdir()) == []


def test_nothing_found_says_words_not_meaning(coll, capsys):
    three(coll)
    assert out(capsys, "find", "harbour").splitlines() == [
        "find: no paper matches. The search matches words, not meaning: try other wordings."]
    capsys.readouterr()
    assert lit("collection", "find", "OR") == 2
    assert "no words to search for" in capsys.readouterr().err


# -- review fix I-I5 (2026-12-21) --------------------------------------------------------------------------------------

def test_find_lists_a_paper_s_other_versions_and_parts(coll, capsys):
    """I-I5: a paper whose only files are another version and a part shows them on its files line, marked, and in
    --json with their relation; its own files have none."""
    held(ONE)
    pre = put_text(coll, b"a preprint", [page("Invented widget study in small towns, a preprint")])
    c().append("part", sha256=pre, relation="version", of={"identifiers": ["doi:10.5555/w.1"]}, by="agent",
               evidence={}, replaces=[])
    far = "e" * 64                                      # a part whose bytes haven't synced here
    c().append("file", sha256=far, bytes=10, ext="pdf", pages=2, whole=False,
               **{"from": {"project": A, "path": "notes/lit/pdfs/appendix.pdf", "sources": False}})
    c().append("part", sha256=far, relation="part", of={"identifiers": ["doi:10.5555/w.1"]}, by="user",
               answer="part of doi:10.5555/w.1", replaces=[])
    lines = out(capsys, "find", "invented").splitlines()
    assert f"   files: {coll}/files/{pre}.pdf (1 page) (another version); 1 not synced here yet (a part)" in lines
    own = put_text(coll, b"the article", [page("Invented widget study in small towns")])
    ided(own, ONE)
    lines = out(capsys, "find", "invented").splitlines()
    assert (f"   files: {coll}/files/{own}.pdf (1 page); {coll}/files/{pre}.pdf (1 page) (another version); 1 not "
            "synced here yet (a part)") in lines
    [found] = json.loads(out(capsys, "find", "invented", "--json"))
    assert [(f["sha256"], f["relation"]) for f in found["files"]] == [(own, None), (pre, "version"), (far, "part")]
    assert found["files"][2]["path"] is None
    one = json.loads(out(capsys, "show", "doi:10.5555/w.1", "--json"))
    assert [(f["sha256"], f["relation"]) for f in one["files"]] == [(own, None)]
    assert [(f["sha256"], f["relation"]) for f in one["parts"]] == [(pre, "version"), (far, "part")]


# -- a file that isn't here: gone, or arriving (collection wiring spec §2) ---------------------------------------------

def test_a_file_that_is_gone_is_told_from_one_that_is_arriving(coll, tmp_path, monkeypatch, capsys):
    """The files of one paper: one is here, one was here and is gone, two are another computer's."""
    from collection_kit import computer
    held(ONE)
    here = put_text(coll, b"widgets", [page("Invented widget study in small towns")])
    gone = put_text(coll, b"widgets, later", [page("Invented widget study in small towns, corrected")])
    with monkeypatch.context() as m:
        computer(m, tmp_path, "host-b")
        far = [put_text(coll, data, [page("Invented widget study in small towns, again")])
               for data in (b"widgets, another", b"widgets, one more")]
        for sha in (here, gone, *far):
            ided(sha, ONE)
    for sha in (gone, *far):
        (coll / "files" / f"{sha}.pdf").unlink()
    lost, late = "gone from the collection, or not synced back yet", "not synced here yet"
    lines = out(capsys, "find", "invented").splitlines()
    assert f"   files: {coll}/files/{here}.pdf (1 page); 2 {late}; 1 {lost}" in lines
    shown = [x.split(", PDF")[0].strip() for x in out(capsys, "show", "doi:10.5555/w.1").splitlines() if ", PDF" in x]
    assert shown == [f"{coll}/files/{here}.pdf", *(lost if s == gone else late for s in sorted((gone, *far)))]
    [said] = [x for x in out(capsys, "text", "corrected").splitlines() if "PDF page" in x]
    assert said == f"doi:10.5555/w.1, PDF page 1 ({lost})"
    assert all(x == f"doi:10.5555/w.1, PDF page 1 ({late})" for x in out(capsys, "text", "again").splitlines()
               if "PDF page" in x)
    states = {here: None, gone: "gone", **dict.fromkeys(far, "arriving")}
    [found] = json.loads(out(capsys, "find", "invented", "--json"))
    one = json.loads(out(capsys, "show", "doi:10.5555/w.1", "--json"))
    passages = json.loads(out(capsys, "text", "invented", "--json"))
    for files in (found["files"], one["files"], passages):
        assert {f["sha256"]: f.get("missing") for f in files} == states
        assert all((f["path"] is None) == ("missing" in f) for f in files)
