"""The user's list, `apply`, `link` and `exclude` (collection spec §3.3 steps 4 and 5, plan settled points 1, 6 and
7): the list holds scans, agents' "none", refused answers and conflicts, for Excel (a BOM; semicolons and
Windows-1252 read back); `apply` looks up what the user typed and runs the page tests on page 1, refuses a row that
fails them unless `anyway`, applies a scan's row without them, reads each kind of answer, and stops at a deferral with
the row left; the list is never rewritten while it has answers not applied. Files and texts are made by hand
(put_text): no poppler."""
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

import lit_collection
import lit_collection_db
import lit_identify
import lit_limits
import lit_paths
import lit_store
from collection_kit import A, coll, computer, events, host, lit, put_text  # noqa: F401 - coll: fixture
from lit_fake import FILLER, oa_work, ok, status

TITLE = "Widgets in Small Towns: A Field Study"
COLUMNS = ["why", "sha256", "file", "from", "first_lines", "candidates", "agent", "answer", "anyway", "note"]
RUN = "notes/lit/searches/run"
MINE = oa_work(9001, TITLE, ["Jane Doe"], 2019, "10.5555/w.1")
ANSWER_LINE = ("  answer: a DOI or pmid:, openalex:, arxiv:; version of <identifier or sha256>; part of <identifier or "
               "sha256>; not a paper; exclude (with the reason in note)")


def first_page(title=TITLE, author="Jane Doe", year=2019) -> str:
    return "\n".join([title, author, f"Town Studies {year}", *FILLER]) + "\n"


def rec(sid, title=TITLE, author="Jane Doe", year=2019, doi=None) -> dict:
    fields = {"title": title, "authors": [author], "year": year, "openalex": sid}
    if doi:
        fields["doi"] = doi
    return {"source": "openalex", "source_id": sid, "fields": fields}


def folder():
    return lit_paths.state_dir() / "collection"


def as_other(monkeypatch, tmp_path, work) -> None:
    """`work()` done as another computer, then back to this one."""
    here = os.environ["LIT_STATE_DIR"], os.environ["LIT_CACHE_DIR"]
    computer(monkeypatch, tmp_path, "host-b")
    work()
    monkeypatch.setenv("LIT_STATE_DIR", here[0])
    monkeypatch.setenv("LIT_CACHE_DIR", here[1])
    host(monkeypatch, "host-a")


def four(coll, monkeypatch, tmp_path) -> dict:
    """A scan (from a run), an agent's none, a refused answer, and a file with two ids that disagree."""
    s = {"scan": put_text(coll, b"a scan", [""], project=A, run=RUN, lit_id="W0003", line="t r")}
    lit_identify.route(s["scan"], "user", "scan")
    s["none"] = put_text(coll, b"none", [first_page("Gizmo Pricing in Rural Counties", "Rob Roe", 2018)])
    lit_identify.route(s["none"], "agent", cands=[{"cid": "C1", "records": [rec("W9002", "Gizmo Pricing in Rural "
                                                                               "Counties", "Rob Roe", 2018,
                                                                               "10.5555/w.2")],
                                                   "from": ["a title search"]}])
    s["refused"] = put_text(coll, b"refused", [first_page("Town Councils and Their Widget Budgets", "Ann Poe", 2020)])
    lit_identify.route(s["refused"], "agent", cands=[{"cid": "C1", "records": [rec(
        "W9003", "Town Councils and Their Widget Budgets", "Ann Poe", 2020, "10.5555/w.3")],
        "from": ["a title search"]}])
    assert lit("collection", "batch", "--all") == 0
    answers = folder() / "answers" / "I0001.jsonl"
    answers.write_text("\n".join(json.dumps(x) for x in (
        {"file": s["none"], "answer": "none", "note": "a draft on gizmo pricing"},
        {"file": s["refused"], "answer": "paper", "candidate": "C1", "title": "Town Councils in Big Cities",
         "author": "Ann Poe", "year": "2020"},
        {"batch": "I0001", "status": "done", "files": 2})) + "\n", encoding="utf-8")
    assert lit("collection", "ingest", answers) == 0
    s["conflict"] = put_text(coll, b"conflict", [first_page()])
    c = lit_collection.open_collection()
    s["auto"] = c.append("id", sha256=s["conflict"], paper=True, identifiers=["doi:10.5555/w.1", "openalex:W9001"],
                         record=rec("W9001", doi="10.5555/w.1"), by="auto", rule=lit_identify.AUTO_RULE, replaces=[])
    other = {}
    as_other(monkeypatch, tmp_path, lambda: other.setdefault("id", lit_collection.open_collection().append(
        "id", sha256=s["conflict"], paper=True, identifiers=["doi:10.5555/w.2", "openalex:W9002"],
        record=rec("W9002", "Gizmo Pricing in Rural Counties", "Rob Roe", 2018, "10.5555/w.2"), by="agent",
        evidence={}, replaces=[])))
    s["other"] = other["id"]
    return s


def sheet() -> tuple:
    me = lit_collection.open_collection().computer()
    path = lit_collection.open_collection().review / f"{me}.csv"
    return path, me


def rows() -> dict:
    path, _ = sheet()
    return {r["sha256"]: r for r in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))}


def fill(answers: dict, sep=",", encoding="utf-8-sig") -> None:
    """The user's answers by file ({sha: {column: value}}), saved as a spreadsheet would."""
    path, _ = sheet()
    got = list(rows().values())
    for r in got:
        r.update(answers.get(r["sha256"], {}))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, delimiter=sep, lineterminator="\r\n")
    w.writeheader()
    w.writerows(got)
    path.write_bytes(buf.getvalue().encode(encoding))


def users(coll) -> list:
    """The user's id events, in this computer's order (events() reads computers by their random IDs)."""
    return [e for e in events(coll, "id") if e["by"] == "user"]


def view():
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        return db.view


def test_the_list_holds_what_waits_for_the_user(coll, monkeypatch, tmp_path, capsys):
    s = four(coll, monkeypatch, tmp_path)
    claims = len(events(coll, "claim"))
    capsys.readouterr()
    assert lit("collection", "review") == 0
    path, me = sheet()
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    header = next(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    assert header == COLUMNS
    got = rows()
    assert set(got) == {s["scan"], s["none"], s["refused"], s["conflict"]}
    assert got[s["scan"]]["why"] == "scan"
    assert got[s["none"]]["why"] == "none of the candidates"
    assert got[s["refused"]]["why"] == "the agent's quotes didn't check: the title quote isn't on page 1"
    assert got[s["conflict"]]["why"] == "two identifications disagree"
    for sha, r in got.items():
        assert r["file"] == f"files/{sha}.pdf"                 # relative to the collection folder (review fix I-M7)
        assert r["answer"] == r["anyway"] == r["note"] == ""
    assert got[s["scan"]]["from"] == f"proj-a, {RUN}, W0003"
    assert got[s["none"]]["from"] == f"proj-a, notes/lit/pdfs/{s['none'][:12]}.pdf"
    assert got[s["none"]]["first_lines"] == f"Gizmo Pricing in Rural Counties / Rob Roe / Town Studies 2018 / " \
                                            f"{FILLER[0]} / {FILLER[1]}"[:300]
    assert got[s["none"]]["candidates"] == "C1: Roe 2018, Gizmo Pricing in Rural Counties, doi:10.5555/w.2"
    assert got[s["none"]]["agent"] == "none: a draft on gizmo pricing"
    assert got[s["refused"]]["agent"] == "C1, refused: the title quote isn't on page 1"
    assert got[s["conflict"]]["agent"] == ("auto: doi:10.5555/w.1, openalex:W9001 | agent: doi:10.5555/w.2, "
                                           "openalex:W9002")
    new = events(coll, "claim")[claims:]
    assert len(new) == 1 and sorted(new[0]["sha256s"]) == sorted([s["scan"], s["conflict"]])
    out = capsys.readouterr().out.splitlines()
    assert out == [f"review: wrote {path}: 4 files for the user (1 scan, 1 none of the candidates, 1 the agent's "
                   "quotes didn't check, 1 two identifications disagree)", ANSWER_LINE, "  then: lit collection apply"]


def test_apply_reads_excel_s_encodings(coll, monkeypatch, tmp_path, capsys):
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    fill({s["scan"]: {"answer": "exclude", "note": "Rémy's copy, a duplicate"}}, sep=";", encoding="cp1252")
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    [e] = events(coll, "excluded")
    assert e["what"] == f"sha256:{s['scan']}" and e["why"] == "Rémy's copy, a duplicate"
    assert capsys.readouterr().out.splitlines()[-1] == "apply: 1 applied, 0 refused, 0 settled since and skipped"
    assert view().files[s["scan"]].excluded == "Rémy's copy, a duplicate"


def test_apply_looks_up_a_doi_and_checks_the_page(coll, monkeypatch, tmp_path, net):
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", ok(MINE))
    fill({s["conflict"]: {"answer": "10.5555/w.1"}})
    assert lit("collection", "apply") == 0
    assert [r["path"] for r in net.requests] == ["/works/https://doi.org/10.5555/w.1"]
    mine = users(coll)[-1]
    assert mine["by"] == "user" and mine["sha256"] == s["conflict"] and mine["answer"] == "10.5555/w.1"
    assert sorted(mine["replaces"]) == sorted([s["auto"], s["other"]])
    assert mine["record"]["source_id"] == "W9001" and mine["identifiers"] == ["doi:10.5555/w.1", "openalex:W9001"]
    assert view().files[s["conflict"]].state == "identified"


def test_a_failing_row_is_refused_unless_anyway(coll, monkeypatch, tmp_path, net, capsys):
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.9",
            ok(oa_work(9009, "Harbour Gizmos of the Northern Coast", ["Ann Poe"], 2020, "10.5555/w.9")))
    fill({s["refused"]: {"answer": "doi:10.5555/w.9"}})
    n = len(events(coll))
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    assert capsys.readouterr().out.splitlines() == [
        f"apply: {s['refused'][:12]}: refused: the record of doi:10.5555/w.9 doesn't match page 1 (title not found; "
        "first author found; year found); write yes in its anyway column to apply it all the same",
        "apply: 0 applied, 1 refused, 0 settled since and skipped"]
    assert len(events(coll)) == n
    fill({s["refused"]: {"anyway": "Yes"}})
    assert lit("collection", "apply") == 0
    mine = users(coll)[-1]
    assert mine["by"] == "user" and mine["sha256"] == s["refused"] and mine["record"]["source_id"] == "W9009"


def test_a_scan_s_row_needs_no_anyway(coll, monkeypatch, tmp_path, net):
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", ok(MINE))
    fill({s["scan"]: {"answer": "https://doi.org/10.5555/w.1"}})
    assert lit("collection", "apply") == 0
    mine = users(coll)[-1]
    assert mine["by"] == "user" and mine["sha256"] == s["scan"] and mine["record"]["source_id"] == "W9001"
    assert mine["replaces"] == []


def test_other_identifiers_and_answers(coll, net, capsys):
    shas = []
    for n in range(7):
        shas.append(put_text(coll, f"scan {n}".encode(), [""]))
        lit_identify.route(shas[-1], "user", "scan")
    assert lit("collection", "review") == 0
    net.add("api.openalex.org", "/works/pmid:77",
            ok(oa_work(9077, "Gizmo Health in Towns", ids={"pmid": "https://pubmed.ncbi.nlm.nih.gov/77"})))
    net.add("api.openalex.org", "/works/W9001", ok(MINE))
    fill({shas[0]: {"answer": "pmid:77"}, shas[1]: {"answer": "openalex:W9001"},
          shas[2]: {"answer": "Version of 10.5555/w.1"}, shas[3]: {"answer": f"part of {shas[0]}"},
          shas[4]: {"answer": "Not a paper"}, shas[5]: {"answer": "exclude", "note": "a duplicate scan"},
          shas[6]: {"answer": "widgets please"}})
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    out = capsys.readouterr().out.splitlines()
    assert f"apply: {shas[6][:12]}: can't read the answer \"widgets please\"" in out
    assert out[-1] == "apply: 6 applied, 1 refused, 0 settled since and skipped"
    assert sorted(r["path"] for r in net.requests) == ["/works/W9001", "/works/pmid:77"]
    ids = {e["sha256"]: e for e in events(coll, "id")}
    assert ids[shas[0]]["record"]["source_id"] == "W9077" and "pmid:77" in ids[shas[0]]["identifiers"]
    assert ids[shas[1]]["record"]["source_id"] == "W9001" and ids[shas[1]]["answer"] == "openalex:W9001"
    assert ids[shas[4]]["paper"] is False and ids[shas[4]]["record"] is None and ids[shas[4]]["identifiers"] == []
    assert ids[shas[4]]["answer"] == "Not a paper" and ids[shas[4]]["by"] == "user"
    parts = {e["sha256"]: e for e in events(coll, "part")}
    assert parts[shas[2]]["relation"] == "version" and parts[shas[2]]["of"] == {"identifiers": ["doi:10.5555/w.1"]}
    assert parts[shas[3]]["relation"] == "part" and parts[shas[3]]["of"] == {"sha256": shas[0]}
    assert parts[shas[2]]["by"] == "user" and parts[shas[2]]["answer"] == "Version of 10.5555/w.1"
    [e] = events(coll, "excluded")
    assert e["what"] == f"sha256:{shas[5]}" and e["why"] == "a duplicate scan"
    assert shas[6] not in ids and shas[6] not in parts
    v = view()
    assert v.files[shas[4]].state == "not a paper" and v.files[shas[2]].state == "part"


def test_the_list_is_never_rewritten_with_answers_not_applied(coll, monkeypatch, tmp_path, net, capsys):
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    path, me = sheet()
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.9",
            ok(oa_work(9009, "Harbour Gizmos of the Northern Coast", ["Ann Poe"], 2020, "10.5555/w.9")))
    fill({s["refused"]: {"answer": "10.5555/w.9"}, s["scan"]: {"answer": "exclude", "note": "a duplicate"}})
    assert lit("collection", "apply") == 0
    before = path.read_bytes()
    capsys.readouterr()
    assert lit("collection", "review") == 2
    assert (f"review/{me}.csv has 1 filled row that isn't applied: lit collection apply first, or clear it"
            in capsys.readouterr().err)
    assert path.read_bytes() == before
    fill({s["refused"]: {"answer": ""}})
    assert lit("collection", "review") == 0
    assert set(rows()) == {s["none"], s["refused"], s["conflict"]}


def test_a_lookup_deferred_leaves_the_row(coll, monkeypatch, tmp_path, net, capsys):
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1",
            [status(429, "Insufficient budget", {"x-ratelimit-reset": "60"}), ok(MINE)])
    fill({s["scan"]: {"answer": "10.5555/w.1"}})
    n = len(events(coll))
    capsys.readouterr()
    assert lit("collection", "apply") == 75
    assert any(x.startswith("DEFERRED: openalex until ") for x in capsys.readouterr().out.splitlines())
    assert len(events(coll)) == n and rows()[s["scan"]]["answer"] == "10.5555/w.1"
    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    monkeypatch.setattr(lit_limits, "_now", lambda: later)
    monkeypatch.setattr(lit_store, "_now", lambda: later)
    assert lit("collection", "apply") == 0
    mine = users(coll)[-1]
    assert mine["by"] == "user" and mine["sha256"] == s["scan"]


def test_link_distinct_and_exclude(coll):
    sha = put_text(coll, b"one file", [first_page()])
    assert lit("collection", "link", "doi:10.5555/w.1", "https://openalex.org/W9002") == 0
    assert lit("collection", "link", "--distinct", "10.5555/w.1", "doi:10.5555/W.2") == 0
    [link] = events(coll, "link")
    [distinct] = events(coll, "distinct")
    assert (link["a"], link["b"]) == ("doi:10.5555/w.1", "openalex:W9002")
    assert (distinct["a"], distinct["b"]) == ("doi:10.5555/w.1", "doi:10.5555/w.2")
    assert lit("collection", "exclude", "pmid:77", "--why", "not about widgets") == 0
    assert lit("collection", "exclude", sha, "--why", "a duplicate") == 0
    assert [(e["what"], e["why"]) for e in events(coll, "excluded")] == [("pmid:77", "not about widgets"),
                                                                       (f"sha256:{sha}", "a duplicate")]
    n = len(events(coll))
    assert lit("collection", "link", sha, "doi:10.5555/w.1") == 2
    assert lit("collection", "link", "widgets", "doi:10.5555/w.1") == 2
    assert lit("collection", "exclude", f"run:proj-a/{RUN}/W0001", "--why", "x") == 2
    assert len(events(coll)) == n


@pytest.mark.parametrize("args", [["review"], ["apply"]])
def test_review_and_apply_with_nothing(coll, capsys, args):
    assert lit("collection", *args) == (0 if args == ["review"] else 2)


def test_apply_lets_the_database_go_before_it_calls(coll, monkeypatch, tmp_path, net):
    """S4: apply holds this computer's database lock only while it reads the database, never through a lookup."""
    from collection_kit import db_lock_free
    s = four(coll, monkeypatch, tmp_path)
    assert lit("collection", "review") == 0
    free = []

    def answer(req):
        free.append(db_lock_free())
        return ok(MINE)
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1", answer)
    fill({s["conflict"]: {"answer": "10.5555/w.1"}})
    assert lit("collection", "apply") == 0
    assert free == [True] and users(coll)[-1]["sha256"] == s["conflict"]


# -- review fix I-M7 (2026-12-21) --------------------------------------------------------------------------------------

def test_the_list_names_each_file_relative_to_the_collection_folder(coll, tmp_path, capsys):
    """I-M7: the list is in the collection folder, seen by every computer: its file column is files/<sha256>.<ext>,
    relative to that folder, also for a file not synced here yet; nothing absolute is in it."""
    far = "e" * 64
    lit_collection.open_collection().append("file", sha256=far, bytes=10, ext="docx", pages=None, **{
        "from": {"project": A, "path": "notes/lit/pdfs/far.docx", "sources": False}})
    lit_identify.route(far, "user", "scan")
    here = put_text(coll, b"a scan here", [""])
    lit_identify.route(here, "user", "scan")
    assert lit("collection", "review") == 0
    got = rows()
    assert got[far]["file"] == f"files/{far}.docx" and got[here]["file"] == f"files/{here}.pdf"
    path, _ = sheet()
    text = path.read_text(encoding="utf-8-sig")
    assert str(tmp_path) not in text and str(coll) not in text


# -- lit 0.7.3: a mark glued to a surname (collection spec §3.5 point 1) ------------------------------------------

@pytest.mark.parametrize("byline, applies", [("Kim Quiller1, Rob Roe2", True), ("Kim Quillera, Rob Roeb", False)])
def test_apply_finds_a_surname_with_digits_glued_on_but_not_a_letter(coll, net, capsys, byline, applies):
    """The page prints "Quiller1," (Quiller, with the affiliation mark 1): the user's DOI applies without anyway. A
    letter mark ("Quillera,") counts only in an agent's quote, whose surname must also be the candidate's first author;
    apply has no such check, so the row needs anyway (lit 0.7.3 review, S4)."""
    sha = put_text(coll, b"a marked page", [first_page(TITLE, byline, 2019)])
    lit_identify.route(sha, "agent", cands=[])
    assert lit("collection", "batch") == 0
    answers = folder() / "answers" / "I0001.jsonl"
    answers.write_text(json.dumps({"file": sha, "answer": "none", "note": "a study of widgets"}) + "\n",
                       encoding="utf-8")
    assert lit("collection", "ingest", answers) == 0
    assert lit("collection", "review") == 0
    assert rows()[sha]["why"] == "none of the candidates"
    net.add("api.openalex.org", "/works/https://doi.org/10.5555/w.1",
            ok(oa_work(9001, TITLE, ["Kim Quiller", "Rob Roe"], 2019, "10.5555/w.1")))
    fill({sha: {"answer": "10.5555/w.1"}})
    capsys.readouterr()
    assert lit("collection", "apply") == 0
    out = capsys.readouterr().out.splitlines()
    if applies:
        assert out[-1] == "apply: 1 applied, 0 refused, 0 settled since and skipped"
        assert users(coll)[-1]["sha256"] == sha and users(coll)[-1]["record"]["source_id"] == "W9001"
    else:
        assert out == [f"apply: {sha[:12]}: refused: the record of doi:10.5555/w.1 doesn't match page 1 (title found; "
                       "first author not found; year found); write yes in its anyway column to apply it all the same",
                       "apply: 0 applied, 1 refused, 0 settled since and skipped"]
        assert users(coll) == []
