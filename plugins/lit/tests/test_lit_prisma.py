"""The PRISMA flow (screening spec §8): every box counted from the store, adding up at any moment; prisma.md,
prisma.json and prisma.tex; status.md's Screening section and its identical files."""
import json
import re
import shutil
import subprocess

import pytest

import lit_criteria
import lit_merge
import lit_prisma
import lit_screen
from lit_fake import cr_item, ok
from lit_store import Store
from screen_kit import answer, batches, change, judge, lit, make, record, settings

OUT = "exclude:no-towns"
FILES = ("prisma.md", "prisma.json", "prisma.tex")
WEB = '''[[strand]]
id = "s1"
source = "openalex"
query = "widgets"

[[strand]]
id = "w1"
source = "web"
query = "reports on widgets"
allowance = 4
'''


def put(run, wid, *args, **kw):
    with Store.open(run, "screen") as store:
        judge(store, wid, *args, **kw)


def sync(run):
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)


def data(run) -> dict:
    return json.loads((run / "prisma.json").read_text())


def adds_up(run) -> dict:
    """Each box is what reaches the next level, and what was removed or is open between them."""
    c = data(run)
    both = ("databases", "other")
    for col in both:
        assert sum(c["identified"][col]["by_source"].values()) == c["identified"][col]["total"]
        assert c["identified"][col]["total"] - c["duplicates"][col] == c["papers"][col]
    assert sum(c["papers"][col] for col in both) == c["papers"]["total"]
    assert sum(c["out_of_scope"][k] for k in ("language", "type", "year")) == c["out_of_scope"]["total"]
    assert c["papers"]["total"] == c["out_of_scope"]["total"] + c["open"]["not_screened"] + c["screened"]
    assert c["screened"] == c["excluded"]["total"] + c["reviews"]["total"] + c["open"]["waiting"] + c["sought"]
    assert c["excluded"]["total"] == sum(sum(c["excluded"][who].values()) for who in ("agents", "person"))
    assert c["sought"] == c["retrieved"] + c["not_retrieved"]["total"]
    assert c["not_retrieved"]["total"] == sum(c["not_retrieved"]["by_reason"].values())
    assert c["open"]["in_batches"] <= c["open"]["not_screened"]
    with Store.open(run, "status") as store:                                  # and the papers are the run's
        assert c["papers"]["total"] == len(store.works())
    return c


def everything(tmp_path):
    """Each way a paper comes in, and each place it can be."""
    run = make(tmp_path, n=0, strands=WEB, settings='languages = ["en"]\nyears = "2000-"\ntypes = ["article"]\n')
    with Store.open(run, "search") as store:
        special = {1: {"language": "fr", "year": 1990}, 2: {"year": 1990}, 3: {"type": "book"}}
        store.add_records([record(i, **special.get(i, {})) for i in range(1, 13)], strand="s1")
        store.add_records([{**record(4), "source": "crossref", "source_id": "10.5555/w.4"}], strand="s1")   # duplicate
        store.add_records([{**record(5), "source": "crossref", "source_id": "10.5555/w.5"}], strand="w1")   # both ways
        store.add_records([{**record(13), "source": "crossref", "source_id": "10.5555/w.13"}], strand="w1")
        store.add_records([{"source": "web", "source_id": "ab12", "flags": ["unverified"],
                            "fields": {"citation": "Poe, P. (2015). A report on gizmos."}}], strand="w1")
        for key, n in (("seed1", 6), ("seed2", 14)):                          # one a strand found, one it missed
            store.add_records([record(n)], known=key)
            store.add_records([{"source": "known", "source_id": key, "fields": {"title": "As the list has it"}}],
                              known=key)
        store.add_records([record(15)])                                       # a lookup's partial, kept apart
        store.add_records([{**record(7), "source": "s2", "source_id": "p7"}])  # an abstract's lookup: no new paper
        lit_merge.merge(store)
    sync(run)
    return run


# -- the counts ------------------------------------------------------------------------------------------------------

def test_every_box_adds_up_at_every_point(tmp_path):
    run = everything(tmp_path)
    with Store.open(run, "status") as store:
        ids = {n: next(w for w, r in store.works().items() if r["doi"] == f"10.5555/w.{n}") for n in range(1, 16)}
    assert not any((run / f).exists() for f in FILES)                         # no decision yet
    lit("screen", run, "batch", "--stage", "abstract")
    one, two = list(batches(run))
    lit("screen", run, "ingest", answer(run, one, {ids[6]: OUT, ids[7]: OUT, ids[8]: "review", ids[9]: OUT,
                                                   ids[10]: "exclude:not-empirical"}))
    c = adds_up(run)
    assert c["identified"] == {
        "databases": {"by_source": {"crossref": 1, "openalex": 12}, "total": 13},
        "other": {"by_source": {"web": 3, "known": 1, "lookup": 1, "citation": 0}, "total": 5}}
    assert c["duplicates"] == {"databases": 1, "other": 1} and c["papers"] == {"databases": 12, "other": 4, "total": 16}
    assert c["out_of_scope"] == {"language": 1, "type": 1, "year": 1, "total": 3}      # W0001 once, by its first reason
    assert (c["screened"], c["open"]["not_screened"], c["open"]["in_batches"]) == (0, 13, 13)
    lit("screen", run, "ingest", answer(run, two, {ids[6]: OUT, ids[7]: OUT, ids[8]: "review", ids[9]: OUT,
                                                   ids[11]: OUT}, leave=(ids[12],)))
    c = adds_up(run)
    assert (c["screened"], c["open"]["not_screened"], c["open"]["in_batches"]) == (12, 1, 0)
    assert c["excluded"] == {"agents": {"no-towns": 3}, "person": {}, "total": 3}
    assert c["reviews"] == {"agents": 1, "person": 0, "total": 1} and c["sought"] == 8
    put(run, ids[7], second="include")                                        # the second pass brings one back: waiting
    c = adds_up(run)
    assert c["open"]["waiting"] == 1 and c["excluded"]["total"] == 2 and c["sought"] == 8
    put(run, ids[11], person="exclude:not-empirical")
    c = adds_up(run)
    assert c["excluded"] == {"agents": {"no-towns": 2}, "person": {"not-empirical": 1}, "total": 3} and c["sought"] == 7
    assert lit("link", run, ids[9], ids[10]) == 0                             # one excluded, one forwarded
    c = adds_up(run)
    assert c["open"]["merged"] == 1 and c["sought"] == 7 and c["excluded"]["total"] == 2
    assert c["duplicates"]["databases"] == 2 and c["papers"]["total"] == 15
    with Store.open(run, "fetch") as store:
        for n, value in ((4, "ok (script)"), (5, "missing: paywalled"), (13, "check")):
            store.set_retrieval(ids[n], value)
    c = adds_up(run)
    assert (c["retrieved"], c["to_confirm"]) == (2, 1)
    assert c["not_retrieved"] == {"by_reason": {"not tried": 4, "paywalled": 1}, "total": 5}
    settings(run, 'languages = ["en"]\nyears = "2000-"\ntypes = ["article"]', "languages = []")
    lit("status", run)
    c = adds_up(run)                                                          # they can be screened now
    assert c["out_of_scope"]["total"] == 0 and c["open"]["not_screened"] == 4
    put(run, ids[1], person="include")
    assert adds_up(run)["open"]["not_screened"] == 3


def test_a_web_find_that_crossref_confirmed_is_a_web_find(tmp_path):
    """Also when its strand has left plan.md since: calls.jsonl says that agents ran it."""
    run = everything(tmp_path)
    put(run, "W0004", "include", "include")
    before = data(run)["identified"]
    assert before["other"]["by_source"]["web"] == 3
    with Store.open(run, "ingest") as store:
        store.log_call(service="web", purpose="w1", outcome="ok", agent_status="found", request="r", count=2)
        store.log_call(service="crossref", purpose="w1", outcome="ok", request="q")
    settings(run, WEB, WEB.split("\n\n")[0] + "\n")
    lit("status", run)
    assert data(run)["identified"] == before


def test_a_web_strand_is_known_from_its_files_also_without_a_status_line(tmp_path, net):
    run = make(tmp_path, n=2, strands=WEB)
    net.add("api.crossref.org", "/works", ok({"message": {"items": [
        cr_item("10.5555/g.2", "Gizmos of the Rural North", [("Rob", "Roe")], 2018)]}}))
    (run / "agents" / "w1-1.jsonl").write_text(json.dumps({
        "strand": "w1", "citation": "Roe, R. (2018). Gizmos of the rural north. Rural Review, 3, 1-9.",
        "url": "https://example.org/gizmos", "kind": "article"}) + "\n")
    assert lit("ingest", run, run / "agents" / "w1-1.jsonl") == 0
    sync(run)
    put(run, "W0001", "include", "include")
    before = data(run)["identified"]
    assert (before["databases"]["by_source"], before["other"]["by_source"]["web"]) == ({"openalex": 2}, 1)
    settings(run, WEB, WEB.split("\n\n")[0] + "\n")                          # the strand leaves plan.md
    lit("status", run)
    assert data(run)["identified"] == before


def test_agreement_with_and_without_a_kappa(tmp_path):
    run = make(tmp_path, n=8)
    sync(run)
    put(run, "W0001", "include", "unsure")
    put(run, "W0002", "include", "include")
    a = data(run)["agreement"]
    assert a == {"papers": 2, "forward": {"agreed": 2, "share": 1.0, "kappa": None},
                 "four_way": {"agreed": 1, "share": 0.5, "kappa": 0.0}}
    text = (run / "prisma.md").read_text()
    assert "forward or not: 2 of 2 papers (100.0%); kappa is undefined" in text
    for n in (3, 4, 5):
        put(run, f"W000{n}", OUT, OUT)
    put(run, "W0006", "include", OUT, person=OUT)                             # settled by the user: still a split
    a = data(run)["agreement"]
    pairs = [("f", "f")] * 2 + [("e", "e")] * 3 + [("f", "e")]
    assert a["papers"] == 6 and a["forward"] == {"agreed": 5, "share": round(5 / 6, 6),
                                                 "kappa": round(lit_screen.kappa(pairs), 6)}
    assert f"(83.3%), kappa {a['forward']['kappa']:.2f}" in (run / "prisma.md").read_text()


# -- the files -------------------------------------------------------------------------------------------------------

def test_the_three_files_say_that_lit_wrote_them(tmp_path):
    run = everything(tmp_path)
    put(run, "W0004", "include", "include")
    assert (run / "prisma.md").read_text().startswith("<!-- generated by lit from the store")
    assert data(run)["generated"].startswith("generated by lit from the store")
    assert (run / "prisma.tex").read_text().startswith("% generated by lit from the store")
    before = [(run / f).read_bytes() for f in FILES]
    lit("status", run)
    assert [(run / f).read_bytes() for f in FILES] == before                  # nothing in them moves by itself
    assert not (run / "included.csv").exists()                                # full text, lit 0.5.0


def number(text) -> int:
    return int(re.match(r"[\d,]+", text).group().replace(",", ""))


def test_the_table_and_the_diagrams_hold_the_json_s_numbers(tmp_path):
    run = everything(tmp_path)
    for wid, answers in (("W0004", ("include", "include")), ("W0005", (OUT, OUT)), ("W0006", ("review", "exclude:no-towns")),
                         ("W0007", ("include", OUT))):
        put(run, wid, *answers)
    put(run, "W0007", person="exclude:not-empirical")
    put(run, "W0005", second="unsure")
    c, text = data(run), (run / "prisma.md").read_text()
    rows = {m[1]: m[2] for m in re.finditer(r"^\| ([^|]+) \| ([^|]+) \|.*\|$", text, re.M)}
    for label, value in (("Identified in databases", c["identified"]["databases"]["total"]),
                         ("Identified by other methods", c["identified"]["other"]["total"]),
                         ("Duplicates removed", sum(c["duplicates"].values())), ("Papers", c["papers"]["total"]),
                         ("Out of scope", c["out_of_scope"]["total"]), ("Not screened yet", c["open"]["not_screened"]),
                         ("Screened on title and abstract", c["screened"]), ("Excluded", c["excluded"]["total"]),
                         ("Reviews set aside", c["reviews"]["total"]), ("Waiting for the user", c["open"]["waiting"]),
                         ("Sought for retrieval", c["sought"]), ("Not retrieved", c["not_retrieved"]["total"]),
                         ("With a file", c["retrieved"])):
        assert number(rows[label]) == value, label
    assert rows["Assessed at full text"] == rows["Included"] == "not screened yet (lit 0.5.0)"
    assert "| `not-empirical` | No data and no estimates. | 0 | 1 | 1 |" in text and c["full_text"] is None
    mermaid = text.split("```mermaid\n")[1].split("```")[0]
    tex = (run / "prisma.tex").read_text()
    for body in (mermaid, tex):
        for label, value in (("Screened on title and abstract", c["screened"]), ("Excluded", c["excluded"]["total"]),
                             ("Sought for retrieval", c["sought"]), ("Not retrieved", c["not_retrieved"]["total"]),
                             ("Papers", c["papers"]["total"])):
            assert re.search(rf"{label}: {value}\b", body), (label, value)


def test_what_prisma_md_says_about_the_screening(tmp_path):
    run = everything(tmp_path)
    put(run, "W0004", "include", "include")
    put(run, "W0005", "review", "review")
    put(run, "W0006", person="include")
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    text = (run / "prisma.md").read_text()
    for part in ("Two automated screeners (Claude agents)", "judged 2 of the 3 screened papers", "The user decided 1 paper.",
                 "found both ways", "no screening boxes", "merges a paper's versions", "can still arrive",
                 "`needs_download.md`", "under earlier criteria: W0006", "## Reviews set aside",
                 "W0005: Jane Doe and Rob Roe5 (2019). Invented widget study number 5 in small towns. Town Studies. "
                 "https://doi.org/10.5555/w.5"):
        assert part in text, part


def test_a_code_gone_since_keeps_its_wording(tmp_path):
    """The latest one it had in criteria.jsonl, whatever order the versions first came in."""
    run = everything(tmp_path)
    put(run, "W0004", "exclude:not-empirical", "exclude:not-empirical")
    put(run, "W0005", OUT, OUT)
    for old, new in (("No towns in the sample.", "No small towns."), ("No small towns.", "No towns in the sample."),
                     ('code = "no-towns"', 'code = "no-places"'),
                     ('code = "not-empirical"\nwhat = "No data and no estimates."', 'code = "no-data"\nwhat = "No data."')):
        change(run, old, new)
        sync(run)
    text = (run / "prisma.md").read_text()
    for line in ("| `no-data` | No data. | 0 | 0 | 0 |", "| `no-places` | No towns in the sample. | 0 | 0 | 0 |",
                 "| `no-towns` | No towns in the sample. (a code of earlier criteria) | 1 | 0 | 1 |",
                 "| `not-empirical` | No data and no estimates. (a code of earlier criteria) | 1 | 0 | 1 |"):
        assert line in text, line


def test_a_bad_plan_keeps_the_old_files_and_names_the_error(tmp_path, capsys):
    run = everything(tmp_path)
    put(run, "W0004", "include", "include")
    before = [(run / f).read_bytes() for f in FILES]
    good = (run / "plan.md").read_text()
    (run / "plan.md").write_text("# no block\n")
    capsys.readouterr()
    assert lit("status", run) == 0
    assert "prisma.md, prisma.json and prisma.tex are the old ones: plan.md" in capsys.readouterr().err
    assert [(run / f).read_bytes() for f in FILES] == before
    (run / "plan.md").write_text(good)
    lit("status", run)
    assert capsys.readouterr().err == ""


@pytest.mark.needs_poppler
@pytest.mark.skipif(not shutil.which("pdflatex"), reason="needs pdflatex")
def test_prisma_tex_compiles_and_no_box_covers_another(tmp_path):
    run = everything(tmp_path)
    for wid, answers in (("W0004", ("include", "include")), ("W0005", (OUT, OUT)), ("W0006", ("review", "review")),
                         ("W0007", (OUT, OUT)), ("W0008", ("exclude:not-empirical", OUT))):
        put(run, wid, *answers)
    put(run, "W0005", second="include")
    with Store.open(run, "fetch") as store:
        store.set_retrieval("W0004", "missing: 100% of_the & tries #1")       # nothing a reason holds breaks TeX
    (tmp_path / "paper.tex").write_text("\\documentclass{article}\n\\usepackage{tikz}\n\\pagestyle{empty}\n"
                                        "\\begin{document}\n\\noindent\\input{run/prisma.tex}\n\\end{document}\n")
    got = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "paper.tex"], cwd=tmp_path,
                         capture_output=True, text=True, timeout=120)
    if "File `tikz.sty' not found" in got.stdout:
        pytest.skip("needs TikZ")
    assert got.returncode == 0, got.stdout[-2000:]
    assert "Overfull" not in got.stdout                                       # it fits an article's text
    html = subprocess.run(["pdftotext", "-bbox", "paper.pdf", "-"], cwd=tmp_path, capture_output=True, text=True).stdout
    words = [(float(x), float(y), w) for x, y, w in re.findall(r'<word xMin="([\d.]+)" yMin="([\d.]+)".*?>(.*?)</word>',
                                                               html)]
    middle = next(x for x, _, w in words if w == "other") - 60                # between the two columns
    right = " ".join(w for _, _, w in sorted((round(y), x, w) for x, y, w in words if x > middle))
    heads = [right.index(h) for h in ("Identified by", "Duplicates removed", "Out of scope", "Not screened yet", "Excluded",
                                      "Reviews set aside", "Waiting for", "Not retrieved")]
    assert heads == sorted(heads), right                                      # boxes that overlap mix their lines
    assert "year 1 Not screened yet" in right and "100% of the &amp; tries #1" in right     # the underscore is a rule


# -- status.md -------------------------------------------------------------------------------------------------------

def section(run, name) -> list[str]:
    text = (run / "status.md").read_text()
    return text.split(f"\n## {name}\n\n")[1].split("\n\n## ")[0].splitlines() if f"\n## {name}\n" in text else []


def test_status_has_no_screening_section_before_any_screening(tmp_path):
    run = make(tmp_path, criteria=None)
    assert section(run, "Screening") == [] and "- selected: 0" in section(run, "Flow")


def test_status_says_where_the_screening_stands(tmp_path):
    run = make(tmp_path, n=9, selected="W0007 1\nW0002\n")
    change(run, "pilot = 0", "pilot = 1\nsample = 1")
    sync(run)
    with Store.open(run, "screen") as store:
        store.set_screening({"seed": "ab" * 16, "pilot": ["W0001"]})
        judge(store, "W0002", OUT, OUT)
        judge(store, "W0003", "include", OUT)
        judge(store, "W0004", "include", "include")
        judge(store, "W0005", "review", "review")
        judge(store, "W0006", person="include")
        store.add_batch(stage="abstract", purpose="screen", lens="codes", papers=["W0007", "W0008"], no_abstract=[],
                        file="x", criteria=lit_criteria.current(store)["version"])
    lines = section(run, "Screening")
    for line in ("- title and abstract: 3 forwarded, 1 excluded, 1 review set aside, 4 not screened yet (2 in open batches, "
                 "1 waiting for the user in the pilot)",
                 "- open batches: B0009 (codes, 2 papers)",
                 "- waiting for the user: 3 (1 pilot, 1 disagreement, 1 sample): `lit screen <run> review`",
                 "- pilot: the user has judged 0 of 1 paper",
                 "- sample: 1 of the sample's 1 exclusion waits for the user; no error rate until all are judged",
                 "- in selected.txt but not screened: W0007; `lit screen <run> decide include <W> --stage abstract` "
                 "brings one into the review",
                 "- in selected.txt but excluded: W0002"):
        assert line in lines, line
    assert "- selected: 5 (3 forwarded by the screening)" in section(run, "Flow")
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    lines = section(run, "Screening")
    assert ("- screened under earlier criteria, and stale: 4 papers; count them with "
            "`lit screen <run> batch --stage abstract --again stale --count`") in lines
    assert "- decided by the user under earlier criteria: W0006" in lines


def test_selected_papers_out_of_scope_are_listed_apart(tmp_path):
    """`decide` refuses them: only plan.md's settings bring them into the review."""
    run = make(tmp_path, selected="W0001\nW0002\nW0003\n", settings='languages = ["en"]\n', special={
        1: {"language": "fr"}, 3: {"language": "de"}})
    sync(run)
    lines = section(run, "Screening")
    assert ("- in selected.txt but out of scope: W0001, W0003; they are retrieved, and screened only when the settings in "
            "plan.md take them in") in lines
    assert "- in selected.txt but not screened: W0002; `lit screen <run> decide include <W> --stage abstract` brings " \
        "one into the review" in lines


def test_status_and_prisma_count_a_paper_with_a_file_the_same_way(tmp_path):
    run = make(tmp_path, n=5)
    sync(run)
    with Store.open(run, "fetch") as store:
        for n, value in enumerate(("ok (script)", "check", "scan", "missing: paywalled", ""), 1):
            judge(store, f"W000{n}", "include", "include")
            store.set_retrieval(f"W000{n}", value)
    c = data(run)
    assert (c["retrieved"], c["to_confirm"], c["not_retrieved"]["total"]) == (3, 2, 2)
    assert "- retrieved: 3 (2 waiting for `lit confirm`); not retrieved: 2 (not tried 1, paywalled 1)" in section(run, "Flow")


def test_identical_files_are_listed_to_check(tmp_path):
    run = make(tmp_path, n=5)
    (run / "pdfs").mkdir()
    for wid, body in (("W0001", b"%PDF one"), ("W0002", b"%PDF one"), ("W0003", b"%PDF two"), ("W0004", b"%PDF one")):
        (run / "pdfs" / f"{wid}.pdf").write_bytes(body)
    with Store.open(run, "fetch") as store:
        for wid in ("W0001", "W0002", "W0003", "W0004"):
            store.set_retrieval(wid, "ok (script)")
    want = ("- {0} and {1} have the same file: one paper (`lit link <run> {0} {1}`), or two, with a file that is wrong "
            "for one of them or holds both (`lit link <run> --distinct {0} {1}`)")
    lines = section(run, "To check")
    assert "### Identical files" in lines
    assert [x for x in lines if "same file" in x] == [want.format(*p) for p in (
        ("W0001", "W0002"), ("W0001", "W0004"), ("W0002", "W0004"))]
    for pair in (("W0001", "W0002"), ("W0002", "W0004")):
        lit("link", run, "--distinct", *pair)
    assert [x for x in section(run, "To check") if "same file" in x] == [want.format("W0001", "W0004")]
    lit("link", run, "W0001", "W0004")
    assert "### Identical files" not in section(run, "To check")


def test_counts_is_what_the_files_are_made_of(tmp_path):
    run = everything(tmp_path)
    put(run, "W0004", "include", "include")
    with Store.open(run, "status") as store:
        c = lit_prisma.counts(store, lit_screen.load(store))
    assert {k: v for k, v in data(run).items() if k != "generated"} == json.loads(json.dumps(c))
