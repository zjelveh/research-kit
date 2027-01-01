"""`lit collection status` (collection spec §3.3): files and papers, how each file was identified, what waits for an
agent or the user, the texts' troubles, exclusions, projects in and out (and those seen here without a declaration),
the papers known only by a run, each computer's last event, unreadable lines, names lit didn't write, and queued
calls. The fixture gives each count of a line a value of its own, so that no count can stand in for another. Events
and files are made by hand: no poppler, no network."""
import hashlib
import json
from datetime import datetime, timezone

import lit_collection
import lit_identify
import lit_paths
import lit_store
from collection_kit import A, B, coll, lit, own_id, put_text  # noqa: F401 - coll is a fixture
from lit_collection_papers import identifiers
from lit_fake import FILLER

T = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
ME, OTHER = "c-0000000a", "c-0000000b"
C = {"name": "proj-c", "roots": ["c" * 40]}
RUN = "notes/lit/searches/run"
PAGE = "\n".join(["An invented paper on widgets in towns", "Jane Doe", "2019", *FILLER]) + "\n"


def hexed(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def rec(n: int) -> dict:
    return {"source": "openalex", "source_id": f"W9{n:03d}",
            "fields": {"title": f"Invented widget study number {n} in small towns", "authors": ["Jane Doe"],
                       "year": 2019, "doi": f"10.5555/s.{n}", "openalex": f"W9{n:03d}"}}


def state(name: str):
    return lit_paths.state_dir() / "collection" / name


def other_line(n: int, minute: int, kind: str, **payload) -> str:
    return json.dumps({"id": f"{OTHER}:{n}", "time": f"2026-12-21T10:{minute:02d}:00.000+00:00", "host": "host-b",
                       "kind": kind, **payload}) + "\n"


def build(coll, monkeypatch) -> dict:
    monkeypatch.setattr(lit_store, "_now", lambda: T)
    own_id(ME)
    c = lit_collection.open_collection()
    f = {}

    def filed(name, ext="pdf", project=A, pages=3):
        f[name] = hexed(name)
        c.append("file", sha256=f[name], bytes=100, ext=ext, pages=pages,
                 **{"from": {"project": project, "path": f"notes/lit/pdfs/{name}.{ext}", "sources": False}})
        return f[name]

    def texted(name, *, text=True, pages=10, thin=0, cut=False, timeout=False, unreadable=False):
        c.append("text", sha256=f[name], text_sha256=hexed("text " + name) if text else None,
                 pages=pages if text else None, chars=5000 if text else 0, first=3000 if text else 0, thin=thin,
                 scan=False, cut=cut, timeout=timeout, unreadable=unreadable)

    def ided(name, n, by, **more):
        c.append("id", sha256=f[name], paper=True, identifiers=identifiers(rec(n)["fields"]), record=rec(n), by=by,
                 replaces=[], **more)

    def stored(name):
        f[name] = put_text(coll, name.encode(), [PAGE])
        return f[name]

    for k, n in zip(range(1, 6), (1, 2, 3, 4, 4)):              # 5 by the automatic test; A4 and A5 one paper
        filed(f"A{k}")
        ided(f"A{k}", n, "auto", rule=lit_identify.AUTO_RULE)
    texted("A1", cut=True)
    texted("A2", cut=True)
    for k in (3, 4, 5):
        texted(f"A{k}", text=False, timeout=True)
    for k in range(1, 5):                                       # 4 by an agent, most pages nearly empty
        filed(f"G{k}")
        ided(f"G{k}", 10 + k, "agent", evidence={})
        texted(f"G{k}", pages=4, thin=3)
    for k in range(1, 4):                                       # 3 by the user, unreadable
        filed(f"P{k}")
        ided(f"P{k}", 20 + k, "user", answer=f"10.5555/s.{20 + k}")
        texted(f"P{k}", text=False, unreadable=True)
    filed("N1", ext="doc", pages=None)                          # not a paper, a .doc
    c.append("id", sha256=f["N1"], paper=False, identifiers=[], record=None, by="user", answer="not a paper",
             replaces=[])
    filed("V1")
    c.append("part", sha256=f["V1"], relation="part", of={"identifiers": ["doi:10.5555/s.1"]}, by="agent",
             evidence={}, replaces=[])
    filed("V2")
    c.append("part", sha256=f["V2"], relation="version", of={"sha256": f["A2"]}, by="user",
             answer=f"version of {f['A2']}", replaces=[])
    texted("V1", pages=4, thin=3)
    texted("V2", pages=4, thin=3)

    f["SCAN"] = put_text(coll, b"a scan", ["x"])               # a scan, on the user's list
    lit_identify.route(f["SCAN"], "user", "scan")
    filed("U1")                                                 # unreadable, on the user's list
    texted("U1", text=False, unreadable=True)
    lit_identify.route(f["U1"], "user", "no text")
    for k in range(1, 5):                                       # 4 more .doc files, one on the user's list, the
        #                                                             other three not looked at yet by identify
        filed(f"D{k}", ext="doc", pages=None)
    lit_identify.route(f["D1"], "user", "no text")
    for name in ("W1", "W2", "W3", "NONE1", "EX1"):             # for agents
        stored(name)
        lit_identify.route(f[name], "agent", cands=[])
    lit_store.append_jsonl(state("batches.jsonl"), {"id": "I0001", "event": "open", "time": lit_store.iso_ms(T),
                                                    "files": [f["W1"], f["W2"]], "candidates": {}})
    lit_store.append_jsonl(state("said.jsonl"), {"time": "2026-12-21T10:00:30.000+00:00", "batch": "I0000",
                                                 "sha256": f["NONE1"], "answer": "none", "candidate": None,
                                                 "quotes": {}, "verdict": "none", "note": ""})
    c.append("excluded", what=f"sha256:{f['EX1']}", why="a duplicate")
    for k in range(1, 5):                                       # 4 that wait for a search of an agent's reading
        stored(f"R{k}")
        lit_identify.route(f[f"R{k}"], "agent", cands=[])
        lit_store.append_jsonl(state("said.jsonl"), {"time": "2026-12-21T10:00:30.000+00:00", "batch": "I0000",
                                                     "sha256": f[f"R{k}"], "answer": "none", "candidate": None,
                                                     "quotes": {"title": "An invented paper on widgets in towns",
                                                                "author": "Jane Doe", "year": "2019"},
                                                     "verdict": "none, read", "note": ""})
    filed("CONFLICT")                                           # two ids that disagree: on the user's list
    ided("CONFLICT", 31, "auto", rule=lit_identify.AUTO_RULE)
    f["O1"] = hexed("O1")                                       # owned by the other computer

    c.append("paper", project=A, run=RUN, lit_id="W0007", records=[], found_by=["known"], absorbed=[],
             title="An invented note on towns")
    c.append("paper", project=A, run=RUN, lit_id="W0008", records=[rec(40)], found_by=["s1"], absorbed=[])
    c.append("excluded", what="doi:10.5555/s.40", why="not about widgets")
    c.append("excluded", what="doi:10.5555/s.3", why="a notice")
    c.append("paper", project=C, run=RUN, lit_id="W0001", records=[rec(50)], found_by=["s1"], absorbed=[])
    filed("HIDDEN", project=C)
    c.append("project-out", project=C)

    (coll / "index" / f"{OTHER}.jsonl").write_text(
        other_line(1, 1, "file", sha256=f["O1"], bytes=10, ext="pdf", pages=2,
                   **{"from": {"project": B, "path": "notes/lit/pdfs/o1.pdf", "sources": False}})
        + "{not an event\n"
        + other_line(2, 2, "id", sha256=f["CONFLICT"], paper=True, identifiers=identifiers(rec(32)["fields"]),
                     record=rec(32), by="agent", evidence={}, replaces=[])
        + other_line(3, 5, "paper", project=B, run=RUN, lit_id="W0001", records=[rec(1)], found_by=["s1"],
                     absorbed=[]), encoding="utf-8")
    lit_store.atomic(state("seen.json"), json.dumps({"proj-d": lit_store.iso_ms(T)}) + "\n")
    (coll / "files" / f"{f['W1']} (conflicted copy).pdf").write_bytes(b"a copy")
    lit_store.append_jsonl(state("queue.jsonl"), {"id": "Q0001", "service": "openalex", "reason": "a limit",
                                                  "due": "2026-12-21T10:10:00+00:00", "work": {
                                                      "command": "identify", "file": f["W3"]}, "key": "k",
                                                  "attempts": 1})
    return f


def test_status_counts_everything_the_spec_lists(coll, monkeypatch, capsys):
    f = build(coll, monkeypatch)
    capsys.readouterr()
    assert lit("collection", "status") == 0
    said = capsys.readouterr().out.splitlines()
    gone = said.pop(2)              # this computer's own files, of which these events have no bytes in files/
    assert gone.startswith("gone from the collection, or not synced back yet: 21 files: ")
    assert gone.endswith("; and 1 more")
    assert gone.count("(proj-a, ") == 20
    assert said == [
        f"collection: {coll}",
        "files: 32 (10 synced here, 1 not synced here yet, 21 gone from the collection, or not synced back yet)",
        "papers: 29, of which 16 known only by a file (file:) and 1 only by a run, with no identifier (run:)",
        "not a paper (not counted among the papers): 1 file",                               # N1
        "excluded before identification (not counted among the papers): 1 file",            # EX1
        "identified: 5 by the automatic test, 4 by an agent, 3 by the user; 1 not a paper; 2 part or version",
        "waiting: 3 for an agent (2 in an open batch), 4 for a search of an agent's reading (lit collection "
        "identify), 0 for the other version's text (lit collection identify), 0 for a comparison (lit collection "
        "batch), 5 on the user's list, 1 owned by another computer; 3 not looked at yet (lit collection "
        "identify)",                                                                    # D2 to D4
        "open batches: I0001 (2 files, opened under a minute ago); for one whose agent stopped without finishing: "
        "lit collection batch --reopen <id>",
        "text: 1 scan, 2 cut, 3 timed out, 4 unreadable, 5 .doc files without their text, 6 with most pages nearly "
        "empty",
        "excluded: 1 file, 2 papers",
        "projects: in: proj-a, proj-b; out (hidden): proj-c; seen here without a declaration: proj-d",
        f"papers known only by a run, with no identifier: proj-a, {RUN}, W0007",
        "records that cross a distinct pair, kept apart from every paper: none",
        f"computers: {ME} (host-a), last event 2026-12-21 10:00 UTC; {OTHER} (host-b), last event 2026-12-21 10:05 "
        "UTC",
        f"unreadable lines: 1 ({OTHER})",
        f"names lit didn't write: files/{f['W1']} (conflicted copy).pdf",
        "queued calls: 1, the next due 2026-12-21 10:10 UTC"]


def test_status_writes_nothing_but_the_database(coll, monkeypatch, capsys):
    build(coll, monkeypatch)
    from collection_kit import snapshot
    lit("collection", "status")
    before, mine = snapshot(coll), snapshot(lit_paths.state_dir())
    assert lit("collection", "status") == 0
    assert snapshot(coll) == before and snapshot(lit_paths.state_dir()) == mine


def test_an_empty_collection(coll, capsys):
    capsys.readouterr()
    assert lit("collection", "status") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"collection: {coll}",
        "files: 0",
        "papers: 0",
        "not a paper (not counted among the papers): none",
        "excluded before identification (not counted among the papers): none",
        "identified: none",
        "waiting: none",
        "open batches: none",
        "text: none",
        "excluded: none",
        "projects: none",
        "papers known only by a run, with no identifier: none",
        "records that cross a distinct pair, kept apart from every paper: none",
        "computers: none",
        "unreadable lines: none",
        "names lit didn't write: none",
        "queued calls: none"]


def test_files_identify_hasn_t_looked_at_wait_too(coll, capsys):
    """Just after an import nothing is routed yet: status says how many files wait for lit collection identify, not
    "waiting: none"."""
    own_id(ME)
    put_text(coll, b"%PDF-1.4 an invented file", [PAGE])
    routed = put_text(coll, b"%PDF-1.4 another invented file", [PAGE])
    lit_identify.route(routed, "agent")
    capsys.readouterr()
    assert lit("collection", "status") == 0
    assert ("waiting: 1 for an agent (0 in an open batch), 0 for a search of an agent's reading (lit collection "
            "identify), 0 for the other version's text (lit collection identify), 0 for a comparison (lit "
            "collection batch), 0 on the user's list, 0 owned by another computer; 1 not looked at yet (lit "
            "collection identify)") in capsys.readouterr().out.splitlines()


def test_more_than_twenty_run_papers_are_cut(coll, capsys):
    c = lit_collection.open_collection()
    for n in range(1, 24):
        c.append("paper", project=A, run=RUN, lit_id=f"W{n:04d}", records=[], found_by=["known"], absorbed=[],
                 title=f"An invented note {n}")
    capsys.readouterr()
    assert lit("collection", "status") == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("papers known only by a run"))
    assert line.endswith(f"proj-a, {RUN}, W0020; and 3 more")
    assert line.count(f"proj-a, {RUN}, W") == 20


def test_status_lists_a_record_that_crosses_a_distinct_pair(coll, capsys):
    """S11: a record carrying both identifiers of a distinct pair joins no paper, and status lists it."""
    c = lit_collection.open_collection()
    for n, doi in ((1, "10.5555/a.1"), (2, "10.5555/b.1")):
        c.append("paper", project=A, run=RUN, lit_id=f"W000{n}", records=[{
            "source": "openalex", "source_id": f"W900{n}", "fields": {"title": f"An invented study {n}", "doi": doi,
                                                                    "openalex": f"W900{n}"}}], found_by=["s1"],
            absorbed=[])
    c.append("paper", project=A, run=RUN, lit_id="W0003", records=[{
        "source": "crossref", "source_id": "10.5555/a.1", "fields": {"title": "An invented study 1",
                                                                     "doi": "10.5555/a.1",
                                                                     "version_dois": ["10.5555/b.1"]}}],
        found_by=["s1"], absorbed=[])
    c.append("distinct", a="doi:10.5555/a.1", b="doi:10.5555/b.1")
    capsys.readouterr()
    assert lit("collection", "status") == 0
    assert "records that cross a distinct pair, kept apart from every paper: crossref 10.5555/a.1" in \
        capsys.readouterr().out.splitlines()


# -- review fix I-M5 (2026-12-21) --------------------------------------------------------------------------------------

def test_not_a_paper_and_excluded_unidentified_files_aren_t_counted_as_papers(coll, capsys):
    """I-M5: neither the papers count (status, and the strand's calls line for PRISMA's methods) nor db.held() counts
    a file the user said is not a paper, or an excluded file not identified; status lists them on their own lines."""
    import lit_collection_db
    own_id(ME)
    c = lit_collection.open_collection()
    c.append("paper", project=A, run=RUN, lit_id="W0001", records=[rec(1)], found_by=["s1"], absorbed=[])
    put_text(coll, b"an invented file not identified yet", [PAGE])
    form = put_text(coll, b"an invented form", [PAGE])
    c.append("id", sha256=form, paper=False, identifiers=[], record=None, by="user", answer="not a paper",
             replaces=[])
    twice = put_text(coll, b"an invented duplicate", [PAGE])
    c.append("excluded", what=f"sha256:{twice}", why="a duplicate")
    named = put_text(coll, b"an invented paper, identified, then excluded", [PAGE])
    c.append("id", sha256=named, paper=True, identifiers=identifiers(rec(2)["fields"]), record=rec(2), by="user",
             answer="10.5555/s.2", replaces=[])
    c.append("excluded", what=f"sha256:{named}", why="a second copy")
    with lit_collection_db.open_db(c) as db:
        assert db.held() == 3
    capsys.readouterr()
    assert lit("collection", "status") == 0
    lines = capsys.readouterr().out.splitlines()
    assert "papers: 3, of which 1 known only by a file (file:) and 0 only by a run, with no identifier (run:)" in lines
    assert "not a paper (not counted among the papers): 1 file" in lines
    assert "excluded before identification (not counted among the papers): 1 file" in lines
