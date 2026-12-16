"""The PRISMA flow at full text (screening spec §8): its boxes at each point of a run with every case, the exclusions
with citation, reason and quote (16b), what is hidden of the sample, near quotes, scans, agreement between two readers,
included.csv, status.md's line, and the diagram."""
import csv
import json
import re
import shutil
import subprocess

import pytest

import lit_screen
from lit_store import Store
from screen_kit import (FULL, OK, adds_up, batches, change, data, file, full, judge, lit, number, read, section)

OUT = "exclude:no-comparison"


@pytest.fixture
def run(tmp_path):
    return full(tmp_path, n=12, criteria=FULL.replace("readers = 1", "readers = 1\nsample = 0\nsample_fulltext = 0"))


def put(run, wid, *args, **kw):
    with Store.open(run, "screen") as store:
        read(store, wid, *args, **kw)


def text(run) -> str:
    return (run / "prisma.md").read_text()


def part(run, head) -> str:
    return text(run).split(f"\n## {head}\n", 1)[1].split("\n## ", 1)[0]


def every_case(run) -> None:
    """W0001 to W0012: each place a paper can be at full text."""
    put(run, "W0001", "include")
    put(run, "W0002", OUT, check="uphold")
    put(run, "W0003", "exclude:no-towns", check="uphold", absent="any town at all")
    put(run, "W0004", "review")
    put(run, "W0005", "unsure")
    put(run, "W0006", OUT)                                                       # not checked yet
    put(run, "W0007", "unsure", person="exclude:no-towns")
    put(run, "W0008", "include", person="review")
    put(run, "W0009", OUT, check="uphold", second="include")                     # a second pass would bring it back
    assert lit("confirm", run, "W0011", "no") == 0
    with Store.open(run, "fetch") as store:
        store.set_retrieval("W0010", "check")


# -- the counts ------------------------------------------------------------------------------------------------------------

def test_every_box_at_full_text_adds_up_at_every_point(run):
    before = adds_up(run)["full_text"]
    assert before["unsettled"]["total"] == 12 and before["assessed"] == 0
    every_case(run)
    c = adds_up(run)["full_text"]
    assert c["unsettled"] == {"to_confirm": 1, "in_batches": 0, "to_check": 1, "to_read": 1, "total": 3}
    assert c["assessed"] == 8
    assert c["excluded"] == {"agents": {"no-comparison": 1, "no-towns": 1}, "person": {"no-towns": 1}, "hidden": 0, "total": 3}
    assert c["reviews"] == {"agents": 1, "person": 1, "total": 2}
    assert c["included"] == {"agents": 1, "person": 0, "total": 1}
    assert c["waiting"] == {"by_reason": {"unsure": 1, "second-pass": 1}, "total": 2}
    assert (c["by_one_reader"], c["by_two_readers"], c["by_person"]) == (8, 0, {"total": 2, "sample": 0})
    put(run, "W0012", "include", quote="fail")                                   # to be read once more
    assert adds_up(run)["full_text"]["unsettled"]["total"] == 3
    with Store.open(run, "screen") as store:
        store.add_batch(stage="fulltext", purpose="read", lens="reader", criteria=lit_screen.load(store).version,
                        papers=["W0012"], pdfs={"W0012": "x"}, readers=1, scans=[], file="x")
    assert adds_up(run)["full_text"]["unsettled"]["in_batches"] == 1
    assert lit("link", run, "W0001", "W0002") == 0                               # W0002's file is set aside: W0001's counts
    assert adds_up(run)["full_text"]["excluded"]["agents"] == {"no-towns": 1}
    file(run, 3, data=b"%PDF another file")                                      # its decision was on the one before
    assert adds_up(run)["full_text"]["unsettled"]["total"] == 4
    with Store.open(run, "screen") as store:
        judge(store, "W0004", person="exclude:no-towns")                         # on title and abstract: it's out
    c = adds_up(run)
    assert c["full_text"]["reviews"]["total"] == 1 and c["excluded"]["person"] == {"no-towns": 1}


def test_the_table_the_diagrams_and_the_json_hold_one_number_each(run):
    every_case(run)
    c, md = data(run), text(run)
    rows = {m[1]: (m[2], m[3]) for m in re.finditer(r"^\| ([^|]+) \| ([^|]+) \| ?(.*?) ?\|$", md, re.M)}
    full = c["full_text"]
    want = {"With a file": c["retrieved"], "Still to be read or checked": full["unsettled"]["total"],
            "Assessed at full text": full["assessed"], "Excluded at full text": full["excluded"]["total"],
            "Reviews set aside at full text": full["reviews"]["total"],
            "Waiting for the user at full text": full["waiting"]["total"], "Included": full["included"]["total"]}
    mermaid, tex = md.split("```mermaid\n")[1].split("```")[0], (run / "prisma.tex").read_text()
    for label, n in want.items():
        assert number(rows[label][0]) == n, label
        for body in (mermaid, tex):
            assert re.search(rf"{label}: {n}\b", body), (label, n)
    assert rows["Still to be read or checked"][1] == "1 waiting for lit confirm, 1 waiting for a checker, 1 to be read"
    assert rows["Excluded at full text"][1] == "no-towns 2, no-comparison 1"
    assert rows["Waiting for the user at full text"][1] == "1 unsure, 1 that a second pass would bring back"
    assert "files --> unsettled" in mermaid and "files --> assessed" in mermaid and "assessed --> included" in mermaid


def test_once_every_paper_is_read_the_diagram_has_prisma_s_boxes_alone(run):
    for n in range(1, 13):
        put(run, f"W{n:04d}", "include")
    mermaid = text(run).split("```mermaid\n")[1].split("```")[0]
    for body in (mermaid, (run / "prisma.tex").read_text()):
        assert "With a file" not in body and "Still to be" not in body and "Waiting" not in body
        assert "Assessed at full text: 12" in body and "Excluded at full text: 0" in body and "Included: 12" in body
    assert "sought --> assessed" in mermaid and "assessed --> included" in mermaid


# -- what prisma.md says -----------------------------------------------------------------------------------------------------

def test_each_exclusion_with_its_citation_reason_and_quote(run):
    every_case(run)
    put(run, "W0012", "exclude:no-comparison", check="uphold", quote="near", person=OUT)
    body = part(run, "Excluded at full text")
    cite = "{0}: Jane Doe and Rob Roe{1} (2019). Invented widget study number {1} in small towns. Town Studies. " \
        "https://doi.org/10.5555/w.{1}"
    assert "| `no-towns` | No towns in the sample. | 1 | 1 | 2 |" in body
    assert "| `no-comparison` | No comparison group. | 1 | 1 | 2 |" in body
    lines = [x for x in body.splitlines() if x.startswith("- W")]
    assert lines == [
        f"- {cite.format('W0003', 3)}. `no-towns`. What it doesn't have: any town at all",
        f"- {cite.format('W0007', 7)}. `no-towns`, by the user",
        f"- {cite.format('W0002', 2)}. `no-comparison`. Page 2: \"{OK['text']}\"",
        f"- {cite.format('W0012', 12)}. `no-comparison`, by the user. Page 2: \"{OK['text']}\" (nearly the paper's words)"]
    assert "W0009" not in body                                                     # it waits for the user
    assert lit("screen", run, "decide", "exclude", "W0002", "--stage", "fulltext", "--code", "no-comparison", "--note",
               "None | at all.") == 0
    assert "`no-comparison`, by the user. The user's note: None \\| at all. Page 2: \"" in part(run, "Excluded at full text")
    assert "(at full text)" in part(run, "Reviews set aside") and "W0004: " in part(run, "Reviews set aside")


def test_the_sample_s_reasons_are_hidden_until_the_user_has_judged_them(tmp_path):
    run = full(tmp_path, n=5, criteria=FULL.replace("readers = 1", "readers = 1\nsample_fulltext = 2"))
    with Store.open(run, "screen") as store:
        store.set_screening({"seed": "cd" * 16, "pilot": []})
        for n in range(1, 6):
            read(store, f"W000{n}", OUT, check="uphold", quote="near")
        sample = lit_screen.load(store).sample("fulltext")
    body, near = part(run, "Excluded at full text"), part(run, "Quotes that are nearly the paper's words")
    for w in (f"W000{n}" for n in range(1, 6)):
        line = next(x for x in body.splitlines() if x.startswith(f"- {w}"))
        assert ("In the sample: its reason is hidden until the user has judged it" in line) == (w in sample)
        assert (OK["text"] in line) == ("no-comparison" in line) == (f"- {w}, `exclude`, page 2" in near) == (w not in sample)
    assert "- at full text: 2 of the sample's 2 exclusions wait for the user" in part(run, "Errors among the exclusions")
    put(run, sample[0], person=OUT)
    assert OK["text"] in next(x for x in part(run, "Excluded at full text").splitlines() if x.startswith(f"- {sample[0]}"))


def test_how_the_papers_were_read(run):
    every_case(run)
    put(run, "W0012", "include", quote="unchecked")
    with Store.open(run, "screen") as store:
        rows = store.works()
        rows["W0001"]["retraction"] = "retraction (10.5555/r.1, 2020)"
        store.write_works(rows)
    body = part(run, "How the papers were screened")
    for said in ("At full text, one automated reader (a Claude agent) read all 9 papers assessed. Another agent checked "
                 "its exclusions", "The user decided 2 papers at full text.", "read 1 exclusion at full text again, in a second pass",
                 "Included on quotes from a scan, which the script can't look up: W0012."):
        assert said in body, said
    put(run, "W0006", person="include")                                          # the one exclusion nobody checked
    with Store.open(run, "status") as store:
        assert sum(map(lit_screen.load(store).checked, store.works())) == 3
    assert "two automated readers" not in body and "Agreement between the two readers" not in text(run)
    assert "Included, with a notice of retraction that the user hasn't decided on: W0001." in text(run)
    change(run, "No comparison group.", "No group to compare with.")
    lit("screen", run, "batch", "--stage", "fulltext", "--again", "stale", "--count")
    with Store.open(run, "screen") as store:
        import lit_criteria
        lit_criteria.sync(store)
    assert "Decided by the user at full text under earlier criteria: W0006, W0007, W0008." in part(run, "How the papers were screened")
    assert any("read at full text under earlier criteria, and stale: " in x and "--stage fulltext --again stale --count" in x
               for x in section(run, "Screening"))


def test_a_run_without_checkers_names_none(run):
    for n in range(1, 13):
        put(run, f"W{n:04d}", "include" if n > 1 else "review")
    body = part(run, "How the papers were screened")
    assert "one automated reader (a Claude agent) read all 12 papers assessed.\n" in body and "checked" not in body


def test_two_readers_and_their_agreement(tmp_path):
    run = full(tmp_path, n=6, criteria=FULL.replace("readers = 1", "readers = 2\nsample_fulltext = 0"))
    for w, a, b in (("W0001", "include", "include"), ("W0002", OUT, "exclude:no-towns"), ("W0003", "include", OUT),
                    ("W0004", "unsure", "include"), ("W0005", "review", "review")):
        put(run, w, a, b, readers=2)
    put(run, "W0003", person="include")
    c = adds_up(run)["full_text"]
    a = c["agreement"]
    assert (c["by_one_reader"], c["by_two_readers"], a["papers"]) == (0, 5, 5)
    pairs = [("include", "include"), ("exclude", "exclude"), ("include", "exclude"), ("unsure", "include"), ("review", "review")]
    assert a["decision"] == {"agreed": 3, "share": 0.6, "kappa": round(lit_screen.kappa(pairs), 6)}
    assert a["include"]["agreed"] == 3
    assert c["excluded"]["agents"] == {"no-towns": 1} and c["waiting"]["by_reason"] == {"unsure": 1}
    body = part(run, "Agreement between the two readers at full text")
    assert "- include or not: 3 of 5 papers (60.0%), kappa" in body and "- the decision itself: 3 of 5 papers" in body
    assert "two automated readers (Claude agents) read all 5 papers assessed" in text(run)
    put(run, "W0006", "include", "include", quote="near", readers=2)
    assert part(run, "Quotes that are nearly the paper's words").count("- W0006, `design`, page 2: ") == 1     # not twice
    for said in ("duplicate", "wrong-document"):                                   # each is a decision like another
        put(run, "W0006", said, "include", readers=2)
    assert data(run)["full_text"]["agreement"]["papers"] == 6


def test_included_csv(run):
    every_case(run)
    put(run, "W0012", person="include")
    rows = list(csv.DictReader((run / "included.csv").open(encoding="utf-8")))
    assert [r["paper"] for r in rows] == ["W0001", "W0012"]
    assert rows[0] == {"paper": "W0001", "title": "Invented widget study number 1 in small towns", "year": "2019",
                       "authors": "Jane Doe; Rob Roe1", "venue": "Town Studies", "doi": "10.5555/w.1", "file": "pdfs/W0001.pdf"}


def test_status_says_where_full_text_stands(run):
    every_case(run)
    assert ("- full text: 1 included, 3 excluded, 2 reviews set aside, 2 waiting for the user, 3 still to be read or checked "
            "(1 waiting for lit confirm, 1 waiting for a checker, 1 to be read)") in section(run, "Screening")
    assert any(x.startswith("- waiting for the user: 2 (at full text: 1 unsure, 1 that a second pass") for x in
               section(run, "Screening"))
    assert not any("sample at full text" in x and "wait" in x for x in section(run, "Screening"))


@pytest.mark.needs_poppler
@pytest.mark.skipif(not shutil.which("pdflatex"), reason="needs pdflatex")
def test_the_whole_diagram_compiles_and_no_box_covers_another(run, tmp_path):
    every_case(run)
    (tmp_path / "paper.tex").write_text("\\documentclass{article}\n\\usepackage{tikz}\n\\pagestyle{empty}\n"
                                        "\\begin{document}\n\\noindent\\input{run/prisma.tex}\n\\end{document}\n")
    got = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "paper.tex"], cwd=tmp_path,
                         capture_output=True, text=True, timeout=120)
    if "File `tikz.sty' not found" in got.stdout:
        pytest.skip("needs TikZ")
    assert got.returncode == 0, got.stdout[-2000:]
    assert "Overfull" not in got.stdout and "1 page" in got.stdout
    out = subprocess.run(["pdftotext", "-layout", "paper.pdf", "-"], cwd=tmp_path, capture_output=True, text=True).stdout
    places = [out.index(x) for x in ("Sought for retrieval: 12", "Not retrieved: 1", "With a file: 11", "Assessed at full text: 8",
                                     "Waiting for the user at full", "Included: 1")]
    assert places == sorted(places), out
    assert json.loads((run / "prisma.json").read_text())["full_text"]["included"]["total"] == 1 and batches(run)
