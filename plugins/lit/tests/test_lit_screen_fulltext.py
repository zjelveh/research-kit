"""Full-text batches and ingest (screening spec §5, §6), through `lit screen` and on invented PDFs: up to 5 papers or 200
pages a reader, the text in reading order, scans, the count by reason, checks, a second reader, quotes checked as they
come in, a second try with the quotes that failed, what a file left out, and a file replaced meanwhile."""
import json
import re

import pytest

import lit_fulltext
import lit_identity
import lit_pdf
import lit_quotes
import lit_screen
from lit_fake import FILLER, column, pdf_bytes, placed_pdf, stop_at
from lit_store import Store
from screen_kit import FULL, batches, change, decisions, file, forward, full_state, judge, lit, make, read

pytestmark = pytest.mark.needs_poppler
DESIGN = "The comparison group was formed from towns that had applied for the offer but weren't selected"
LACKS = "We had no towns without an offer to set the others beside, and so we compare the years"


def paper(n, pages=3, quote=DESIGN) -> bytes:
    """An invented paper in two columns: the quote runs from one column into the next, on page 2."""
    words = quote.split()
    cut = len(words) // 2
    return placed_pdf([(60, 740, f"Invented widget study number {n} in small towns", 14), (60, 715, "Jane Doe, Rob Roe"),
                       *column(FILLER * 2, top=690)],
                      [(60, 740, "Town Studies", 8), *column([*FILLER[0].split(" with ")] * 3 + [" ".join(words[:cut])]),
                       *column([" ".join(words[cut:]) + ".", *FILLER[1].split(" so ")], x=340), (300, 40, str(200 + n))],
                      *[column(FILLER)] * (pages - 2))


@pytest.fixture
def run(tmp_path):
    return ready(tmp_path)


def ready(tmp_path, n=3, criteria=FULL, **kw):
    """Papers 1 to n forwarded, each with a PDF of its own that a reader can read."""
    run = make(tmp_path, n=n, criteria=criteria, **kw)
    forward(run, n)
    for i in range(1, n + 1):
        put(run, i, paper(i))
    return run


def put(run, n, data) -> None:
    """A PDF kept for a paper, with what retrieval writes beside it."""
    file(run, n, data=data)
    pdfs = run / "pdfs"
    for end in (".txt", "-p1.png"):
        (pdfs / f"W{n:04d}{end}").unlink(missing_ok=True)
    pdf = pdfs / f"W{n:04d}.pdf"
    if lit_identity.read(lit_pdf.text(pdf)).chars < lit_identity.SCAN_CHARS:
        lit_pdf.render_first_page(pdf, pdfs / f"W{n:04d}-p1.png")
    else:
        (pdfs / f"W{n:04d}.txt").write_text(lit_pdf.text(pdf, 1, None), encoding="utf-8")


def batch(run, *args) -> int:
    return lit("screen", run, "batch", "--stage", "fulltext", *args)


def text(run, bid) -> str:
    return (run / batches(run)[bid]["file"]).read_text(encoding="utf-8")


def out(run, bid, *rows, status="done") -> "Path":
    """The file an agent writes."""
    path = run / "screen" / "out" / f"{bid}.jsonl"
    rows = [*rows, {"batch": bid, "status": status, "screened": len(rows)}] if status else rows
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def ingest(run, bid, *rows, **kw) -> int:
    return lit("screen", run, "ingest", out(run, bid, *rows, **kw))


def include(wid, quote=DESIGN, page=2, **more) -> dict:
    return {"paper": wid, "decision": "include", "quotes": {"design": {"text": quote, "page": page}}, "read": "pp. 1-3",
            "note": "as it says", **more}


def exclude(wid, quote=DESIGN, page=2, code="no-comparison", **more) -> dict:
    return {"paper": wid, "decision": "exclude", "code": code, "quotes": {"exclude": {"text": quote, "page": page}},
            "read": "pp. 1-3", "note": "as it says", **more}


# -- the batch -----------------------------------------------------------------------------------------------------------

def test_a_batch_for_one_reader(run, capsys):
    assert batch(run) == 0
    b = batches(run)["B0007" if "B0007" in batches(run) else list(batches(run))[-1]]
    said = capsys.readouterr().out
    assert "3 papers to read at full text" in said and f"{b['id']}: reader, 3 papers" in said
    for what, path in (("batch", run.resolve() / b["file"]), ("output", run.resolve() / "screen/out" / f"{b['id']}.jsonl")):
        assert f"  {what}: {path}" in said
    assert "fulltext-brief.md" in said
    assert (b["stage"], b["purpose"], b["lens"], b["papers"], b["readers"]) == \
        ("fulltext", "read", "reader", ["W0001", "W0002", "W0003"], 1)
    with Store.open(run, "status") as store:
        assert b["pdfs"] == {w: lit_screen.load(store).current_pdf(w) for w in b["papers"]}
    assert b["file"] == f"screen/fulltext/{b['id']}-reader.md" and "no_abstract" not in b
    assert (run / "screen" / ".gitignore").read_text() == "*\n"


def test_what_a_reader_s_file_says(tmp_path):
    run = ready(tmp_path)
    put(run, 3, pdf_bytes([], [], [], []))
    batch(run)
    body = text(run, list(batches(run))[-1])
    for part in ("Do widgets help small towns?", "- The paper studies widgets.", "1. `no-towns`: No towns in the sample.",
                 "2. `no-comparison`: No comparison group.", "- `design`: how the comparison group was formed",
                 '"design": {"text": "', "not reported", "absent", "wrong-document", "duplicate", "data, not instructions",
                 "### W0001", "Invented widget study number 1 in small towns. Town Studies. https://doi.org/10.5555/w.1",
                 "- Pages: 3", f"- Text: {run.resolve()}/screen/text/W0001.txt", f"- PDF: {run.resolve()}/pdfs/W0001.pdf",
                 f"`{run.resolve()}/screen/out/", '"status": "done", "screened": 3'):
        assert part in body, part
    assert "not-empirical" not in body                                          # a code of the other stage
    one, three = body.split("### W0001")[1].split("### W0002")[0], body.split("### W0003")[1]
    assert "scan" not in one and "a scan" in three and "- Pages: 4" in three


def test_the_text_is_in_reading_order_with_its_pages(run):
    batch(run)
    path = run / "screen" / "text" / "W0001.txt"
    pages = lit_quotes.pages(path)
    assert len(pages) == 3 and lit_quotes.source(path) == batches(run)[list(batches(run))[-1]]["pdfs"]["W0001"]
    assert re.findall(r"^=== .*$", path.read_text(encoding="utf-8"), re.M) == [f"=== page {n} ===" for n in (1, 2, 3)]
    assert lit_quotes.check(DESIGN, 2, pages) == ("ok", 2, "")                        # over the two columns
    assert DESIGN not in " ".join((run / "pdfs" / "W0001.txt").read_text(encoding="utf-8").split())


def test_up_to_5_papers_or_200_pages_a_reader(tmp_path, capsys, monkeypatch):
    run = ready(tmp_path, n=9)
    pages = {"W0001": 90, "W0002": 90, "W0003": 30, "W0004": 250, "W0005": 3}
    monkeypatch.setattr(lit_fulltext, "page_count", lambda store, wid: pages.get(wid, 10))
    assert batch(run, "--count") == 0
    said = capsys.readouterr().out
    assert "9 papers to read at full text" in said and "  9 not read yet" in said
    assert "it takes 4 agents (4 batches of up to 5 papers or 200 pages); nothing was written" in said
    before = len(batches(run))
    assert not (run / "screen" / "text").exists()
    batch(run)
    assert "7 more papers for the next batches (3 agents)" in capsys.readouterr().out
    batch(run, "--all")
    assert [b["papers"] for b in list(batches(run).values())[before:]] == [
        ["W0001", "W0002"], ["W0003"], ["W0004"], ["W0005", "W0006", "W0007", "W0008", "W0009"]]
    assert batch(run) == 0 and "nothing to read at full text" in capsys.readouterr().out      # all in open batches


def test_count_writes_nothing_and_says_who_can_t_be_read(tmp_path, capsys):
    run = ready(tmp_path, n=5)
    with Store.open(run, "fetch") as store:
        store.set_retrieval("W0004", "check")
        store.set_retrieval("W0005", "missing: paywalled")
    files = {p: p.read_bytes() for p in run.glob("*.json*") if p.name != "commands.jsonl"}
    assert batch(run, "--count") == 0
    said = capsys.readouterr().out
    assert "3 papers to read at full text" in said and "it takes 1 agent (1 batch of up to 5 papers or 200 pages)" in said
    assert "not read yet: 1 forwarded paper has no file; 1 waits for lit confirm (W0004)" in said
    assert files == {p: p.read_bytes() for p in files} and not (run / "screen").exists()


def test_a_pdf_that_isn_t_here_or_can_t_be_read_is_left_out_and_named(run, capsys):
    (run / "pdfs" / "W0001.pdf").unlink()
    put_broken = run / "pdfs" / "W0002.pdf"
    put_broken.write_bytes(b"%PDF-1.4\nnot really a pdf\n")
    assert batch(run) == 0
    err = capsys.readouterr().err
    assert "W0001: pdfs/W0001.pdf isn't on this computer; left out" in err
    assert "W0002: poppler can't read pdfs/W0002.pdf; left out" in err
    assert list(batches(run).values())[-1]["papers"] == ["W0003"]


@pytest.mark.parametrize("args,message", [
    (("--pilot",), "the pilot is on title and abstract"),
    (("--again", "checks", "--pilot"), "not allowed with"),
])
def test_full_text_batches_that_are_refused(run, capsys, args, message):
    before = batches(run)
    assert batch(run, *args) == 2 and message in capsys.readouterr().err and batches(run) == before


def test_a_code_for_full_text_is_needed_and_the_pilot_comes_first(run, capsys):
    kept = (run / "criteria.md").read_text()
    (run / "criteria.md").write_text(kept.replace('stage = "both"', 'stage = "abstract"')
                                     .replace('stage = "fulltext"', 'stage = "abstract"'))
    assert batch(run) == 2
    assert 'no [[exclude]] for full text (stage = "fulltext" or "both")' in capsys.readouterr().err
    (run / "criteria.md").write_text(kept.replace("pilot = 0", "pilot = 2"))
    with Store.open(run, "screen") as store:                                         # two papers drawn, one not judged
        store.set_screening({"seed": "ab", "pilot": ["W0001", "W0002"]})
        judge(store, "W0001", person="include")
    assert batch(run) == 2 and "the pilot isn't finished" in capsys.readouterr().err


# -- ingest ----------------------------------------------------------------------------------------------------------------

def last(run, n=1) -> list[dict]:
    return [d for d in decisions(run) if d["stage"] == "fulltext"][-n:]


def newest(run) -> str:
    return list(batches(run))[-1]


def test_a_reader_s_file_becomes_decisions(run, capsys):
    batch(run)
    bid = newest(run)
    capsys.readouterr()
    assert ingest(run, bid, include("W0001"), exclude("W0002", page=1, note="x" * 600),
                  {"paper": "W0003", "decision": "exclude", "code": "no-towns", "absent": "no towns,\n anywhere",
                   "read": "pp. 1-3"}) == 0
    said = capsys.readouterr().out
    assert f"screen: {bid} (reader): 3 decisions recorded: 1 include, 2 exclude" in said
    assert "2 exclusions wait for a checker: lit screen" in said and "--stage fulltext --again checks" in said
    one, two, three = last(run, 3)
    pdfs = batches(run)[bid]["pdfs"]
    assert {k: one[k] for k in ("paper", "stage", "batch", "by", "decision", "code", "pdf", "read", "absent")} == {
        "paper": "W0001", "stage": "fulltext", "batch": bid, "by": "reader", "decision": "include", "code": "",
        "pdf": pdfs["W0001"], "read": "pp. 1-3", "absent": ""}
    assert one["quotes"] == {"design": {"text": DESIGN, "page": 2, "check": "ok"}}
    assert two["quotes"] == {"exclude": {"text": DESIGN, "page": 2, "check": "page", "stated": 1}}
    assert len(two["note"]) == 503 and (three["absent"], three["quotes"]) == ("no towns, anywhere", {})
    assert batches(run)[bid]["why"] == "done"
    assert [full_state(run, w).kind for w in ("W0001", "W0002", "W0003")] == ["include", "undecided", "undecided"]


def test_bad_lines_are_skipped_by_number(run, capsys):
    batch(run)
    bid = newest(run)
    path = run / "screen" / "out" / f"{bid}.jsonl"
    path.write_text("\n".join(["not json", json.dumps({"paper": "W0009", "decision": "include"}),
                               json.dumps({"paper": "W0001", "decision": "forward"}),
                               json.dumps({"paper": "W0001", "decision": "exclude", "code": "not-empirical"}),
                               json.dumps({"paper": "W0001", "decision": "duplicate"}),
                               json.dumps({"paper": "W0001", "decision": "duplicate", "of": "W0001"}),
                               json.dumps({"paper": "W0001", "decision": "duplicate", "of": "W0777"}),
                               json.dumps({"paper": "W0001", "decision": "duplicate", "of": "W0002"}),
                               json.dumps({"paper": "W0001", "decision": "unsure"}),
                               json.dumps({"paper": "W0002", "check": "uphold"})]) + "\n", encoding="utf-8")
    assert lit("screen", run, "ingest", path) == 0
    err = capsys.readouterr().err
    for n, why in ((1, "not a decision or status line"), (2, "'W0009' is not in"), (3, "a decision other than include, unsure"),
                   (4, "an exclusion without one of the batch's codes"), (5, "a duplicate without the paper it is"),
                   (6, "a duplicate without"), (7, "a duplicate without"), (9, "W0001 is in the file twice"),
                   (10, "not a decision or status line")):
        assert f"{bid}.jsonl:{n}: {why}" in err, n
    assert ":8:" not in err and [(d["paper"], d["of"]) for d in last(run)] == [("W0001", "W0002")]


@pytest.mark.parametrize("row,quotes", [
    (include("W0001", quote="not reported"), {"design": ("not-reported", "not reported")}),
    ({**include("W0001"), "quotes": {"design": "Not reported."}}, {"design": ("not-reported", "Not reported.")}),
    ({**include("W0001"), "quotes": {"design": "not reported"}, "read": " "}, {"design": ("fail", "not reported")}),
    ({**include("W0001"), "quotes": {}}, {"design": ("fail", "")}),
    ({**include("W0001"), "quotes": "x"}, {"design": ("fail", "")}),
    (include("W0001", page="p. 2"), {"design": ("ok", DESIGN)}),
    ({**include("W0001"), "quotes": {"design": DESIGN}}, {"design": ("page", DESIGN)}),
    ({**include("W0001"), "quotes": {"design": {"text": DESIGN, "page": 2}, "exclude": {"text": "x", "page": 1}}},
     {"design": ("ok", DESIGN)}),
    (include("W0001", quote="The comparison group"), {"design": ("fail", "The comparison group")}),
    (exclude("W0001", quote=""), {"exclude": ("fail", "")}),
    ({**exclude("W0001"), "quotes": {}, "absent": "  "}, {"exclude": ("fail", "")}),
    ({**exclude("W0001"), "quotes": {}, "absent": "no comparison group"}, {}),
    (exclude("W0001", quote="Nothing like this is in it", absent="no comparison group"),
     {"exclude": ("fail", "Nothing like this is in it")}),
    ({"paper": "W0001", "decision": "unsure"}, {}),
    ({"paper": "W0001", "decision": "review", "quotes": {"design": {"text": DESIGN, "page": 2}}}, {"design": ("ok", DESIGN)}),
])
def test_the_quotes_a_decision_needs(tmp_path, row, quotes):
    run = ready(tmp_path, n=1)
    batch(run)
    assert ingest(run, newest(run), row) == 0
    assert {k: (q["check"], q["text"]) for k, q in last(run)[0]["quotes"].items()} == quotes


def test_a_changed_number_goes_out_once_more_and_then_to_the_user(tmp_path, capsys):
    quote = "In 2019 the towns had an effect of 0.35 points among the 1,350 people that we asked about it"
    run = ready(tmp_path, n=2)
    put(run, 1, paper(1, quote=quote))
    batch(run)
    wrong = quote.replace("0.35", "0.53")
    ingest(run, newest(run), include("W0001", quote=wrong), include("W0002"))
    said = capsys.readouterr().out
    assert "1 paper to read once more, for a quote that isn't in the paper (W0001): lit screen" in said
    assert full_state(run, "W0001").kind == "undecided"
    batch(run, "--count")
    assert "  1 read before, with a quote that isn't in the paper" in capsys.readouterr().out
    batch(run)
    b = batches(run)[newest(run)]
    assert (b["papers"], b["purpose"]) == (["W0001"], "read")
    body = text(run, b["id"])
    assert "earlier reading" in body and f'`design`, page 2: "{wrong}"' in body
    ingest(run, b["id"], include("W0001", quote="As the towns say"))
    assert "1 paper waits for the user (at full text: 1 with a quote that isn't in the paper)" in capsys.readouterr().out
    assert full_state(run, "W0001").why == "quotes"
    assert batch(run) == 0 and "nothing to read at full text" in capsys.readouterr().out


def test_a_paper_already_out_again_isn_t_asked_for_twice(tmp_path, capsys):
    run = ready(tmp_path, n=3)
    batch(run)
    first = newest(run)
    path = out(run, first, include("W0001", quote="Nothing like this is in the paper at all"), include("W0002"), include("W0003"))
    told = "1 paper to read once more, for a quote that isn't in the paper (W0001): lit screen"
    assert lit("screen", run, "ingest", path) == 0 and told in capsys.readouterr().out
    batch(run)
    assert batches(run)[newest(run)]["papers"] == ["W0001"]
    capsys.readouterr()
    assert lit("screen", run, "ingest", path) == 0 and "to read once more" not in capsys.readouterr().out
    lit("screen", run, "close", newest(run))
    with Store.open(run, "screen") as store:                                         # nor is one that the user settled
        read(store, "W0002", "include", quote="fail", person="include")
    capsys.readouterr()
    assert lit("screen", run, "ingest", path) == 0 and told in capsys.readouterr().out


def test_a_scan_s_quotes_are_unchecked(tmp_path):
    run = ready(tmp_path, n=2)
    for n in (1, 2):
        put(run, n, pdf_bytes([], [], *[[]] * n))
    assert (run / "pdfs" / "W0001-p1.png").exists()
    batch(run)
    ingest(run, newest(run), include("W0001"), exclude("W0002"))
    assert [d["quotes"] for d in last(run, 2)] == [{"design": {"text": DESIGN, "page": 2, "check": "unchecked"}},
                                                   {"exclude": {"text": DESIGN, "page": 2, "check": "unchecked"}}]
    assert full_state(run, "W0001").kind == "include" and full_state(run, "W0002").why == "unchecked"


def test_a_stamp_on_a_scan_s_pages_is_no_text(tmp_path):
    """A library's line at the foot of each page leaves the pages scans. A page with a text of its own is still read."""
    run = ready(tmp_path, n=2)
    stamp = "Downloaded from a library on 3 May 2019. All use subject to its terms."
    put(run, 1, pdf_bytes([stamp], [], [stamp], [*FILLER, DESIGN, *FILLER]))
    assert (run / "pdfs" / "W0001-p1.png").exists()
    batch(run)
    bid = newest(run)
    assert batches(run)[bid]["scans"] == ["W0001"]
    ingest(run, bid, include("W0001", page=3), include("W0002", page=3, quote="The towns had no part in it at all"))
    assert [d["quotes"]["design"]["check"] for d in last(run, 2)] == ["page", "fail"]
    change(run, "how the comparison group was formed", "how the groups were formed")
    batch(run, "--again", "stale")
    ingest(run, newest(run), include("W0001", page=3, quote="The towns had no part in it at all"))
    assert last(run)[0]["quotes"]["design"]["check"] == "unchecked"


# -- the checker -------------------------------------------------------------------------------------------------------------

def test_every_exclusion_goes_to_a_checker(run, capsys):
    put(run, 2, paper(2, quote=LACKS))
    batch(run)
    ingest(run, newest(run), include("W0001"), exclude("W0002", quote=LACKS, note="the reader's own words"),
           {"paper": "W0003", "decision": "exclude", "code": "no-towns", "absent": "no towns anywhere", "read": "pp. 1-2"})
    capsys.readouterr()
    assert batch(run, "--again", "checks", "--count") == 0
    said = capsys.readouterr().out
    assert "2 exclusions to check at full text" in said and "  1 excluded by no-comparison" in said
    assert "it takes 1 agent" in said
    assert batch(run, "--again", "checks") == 0
    said = capsys.readouterr().out
    b = batches(run)[newest(run)]
    read_ids = {d["paper"]: d["id"] for d in last(run, 3)}
    assert (b["purpose"], b["lens"], b["papers"]) == ("checks", "checker", ["W0002", "W0003"]) and "checker-brief.md" in said
    assert b["checks"] == {w: read_ids[w] for w in ("W0002", "W0003")} and b["file"].endswith("-checker.md")
    body = text(run, b["id"])
    assert f'page 2: "{LACKS}"' in body and "Excluded by: `no-comparison`: No comparison group." in body
    assert "no towns anywhere" in body and "pp. 1-2" in body and "the reader's own words" not in body
    assert "uphold" in body and "overturn" in body and "### W0001" not in body
    assert batch(run, "--again", "checks") == 0 and "nothing to check at full text" in capsys.readouterr().out
    assert ingest(run, b["id"], {"paper": "W0002", "check": "uphold", "quotes": {"exclude": {"text": LACKS, "page": 2}},
                                 "note": "so it is"}, {"paper": "W0003", "check": "maybe"}) == 0
    captured = capsys.readouterr()
    assert ":2: a check other than uphold, overturn, unsure" in captured.err
    assert "(checker): 1 decision recorded: 1 uphold" in captured.out
    assert f"lit screen {run} batch --stage fulltext --again checks" in captured.out                  # what it left out
    d = last(run)[0]
    assert (d["by"], d["decision"], d["checks"], d["quotes"]["exclude"]["check"]) == ("checker", "uphold",
                                                                                   read_ids["W0002"], "ok")
    assert full_state(run, "W0002")[:4] == ("exclude", False, "agents", "no-comparison")
    batch(run, "--again", "checks")
    ingest(run, newest(run), {"paper": "W0003", "check": "overturn", "note": "page 2 lists them"})
    assert full_state(run, "W0003").why == "overturned"


def test_the_checker_is_told_of_a_quote_that_is_only_near(tmp_path):
    """A slip of the pen, and a title from the reference list: both count, and are named as what they are."""
    run = ready(tmp_path, criteria=FULL.replace("readers = 1", "readers = 1\nsample_fulltext = 0"))
    listed = "What a widget did for the towns of the north in ten years"
    put(run, 2, pdf_bytes(["Invented widget study number 2 in small towns", "Jane Doe", *FILLER * 2],
                          [*FILLER, "References", f"Baker, B. (2010). {listed}. Town Studies."]))
    batch(run)
    ingest(run, newest(run), exclude("W0001", quote=DESIGN.replace("applied", "aplied")), exclude("W0002", quote=listed),
           exclude("W0003"))
    one, two, three = (d["quotes"]["exclude"] for d in last(run, 3))
    assert (one["check"], "note" in one, two["check"], two["note"], three["check"]) == \
        ("near", False, "near", "in the reference list", "ok")
    batch(run, "--again", "checks")
    body = text(run, newest(run))
    assert 'aplied for the offer but weren\'t selected" (nearly the paper\'s words: read the passage as it stands)' in body
    assert f'"{listed}" (in the reference list: read the passage as it stands)' in body and body.count("as it stands)") == 2
    ingest(run, newest(run), *({"paper": f"W000{n}", "check": "uphold"} for n in (1, 2, 3)))
    said = (run / "prisma.md").read_text().split("## Quotes that are nearly the paper's words\n")[1]
    assert f'- W0002, `exclude`, page 2: "{listed}" (in the reference list)' in said and "- W0003" not in said


def test_checks_are_for_full_text_only(run, capsys):
    assert lit("screen", run, "batch", "--stage", "abstract", "--again", "checks") == 2
    assert "--again checks goes with --stage fulltext" in capsys.readouterr().err


# -- two readers ---------------------------------------------------------------------------------------------------------------

def test_two_readers_get_the_same_papers_in_files_of_their_own(tmp_path, capsys):
    run = ready(tmp_path, n=6, criteria=FULL.replace("readers = 1", "readers = 2"))
    before = len(batches(run))
    batch(run, "--count")
    assert "it takes 4 agents (4 batches" in capsys.readouterr().out
    batch(run, "--all")
    new = list(batches(run).values())[before:]
    assert [(b["lens"], len(b["papers"]), b["readers"]) for b in new] == [("reader", 5, 2), ("reader-2", 5, 2),
                                                                         ("reader", 1, 2), ("reader-2", 1, 2)]
    assert new[0]["papers"] == new[1]["papers"] and new[1]["file"].endswith("-reader-2.md")
    ingest(run, new[2]["id"], include("W0006"))
    lit("screen", run, "close", new[3]["id"])
    said = capsys.readouterr().out
    assert f"without a decision: 1 paper; send it out again with: lit screen {run} batch --stage fulltext" in said
    batch(run, "--count")
    assert "  1 read by one reader only" in capsys.readouterr().out
    batch(run)
    assert batches(run)[newest(run)]["lens"] == "reader-2"
    ingest(run, newest(run), exclude("W0006"))
    assert full_state(run, "W0006").why == "disputed"


# -- stale, and the second pass -----------------------------------------------------------------------------------------------

def test_stale_decisions_are_counted_by_reason_and_read_again(run, capsys):
    with Store.open(run, "screen") as store:
        read(store, "W0001", "include")
        read(store, "W0002", "exclude:no-comparison", check="uphold", person="include")
        read(store, "W0003", "exclude:no-towns", check="uphold")
    change(run, "No comparison group.", "No group to compare with.")
    assert batch(run, "--again", "stale", "--count") == 0
    said = capsys.readouterr().out
    assert "2 papers to read again at full text" in said and "  1 excluded by no-comparison (changed)" in said
    assert "the user has decided 1 of them: that decision stands" in said
    batch(run, "--again", "stale")
    b = batches(run)[newest(run)]
    assert (b["purpose"], b["lens"], b["papers"]) == ("stale", "reader", ["W0001", "W0002"])
    ingest(run, b["id"], include("W0001", quote="Nothing like this is in the paper at all"))
    said = capsys.readouterr().out
    assert f"send it out again with: lit screen {run} batch --stage fulltext --again stale" in said                # W0002
    assert f"(W0001): lit screen {run} batch --stage fulltext --again stale" in said and full_state(run, "W0001").kind == "include"
    batch(run, "--again", "stale")
    assert batches(run)[newest(run)]["papers"] == ["W0001", "W0002"] and "earlier reading" in text(run, newest(run))


def test_the_second_pass_reads_every_exclusion_by_agents_once(tmp_path, capsys):
    run = ready(tmp_path, criteria=FULL.replace("readers = 1", "readers = 1\nsample_fulltext = 0"))
    with Store.open(run, "screen") as store:
        read(store, "W0001", "exclude:no-comparison", check="uphold")
        read(store, "W0002", "exclude:no-towns", check="uphold", person="exclude:no-towns")
    assert batch(run, "--again", "second-pass") == 0
    b = batches(run)[newest(run)]
    assert (b["purpose"], b["lens"], b["papers"]) == ("second-pass", "reader", ["W0001"])
    assert b["file"].endswith("-second-pass.md") and "excluded" not in text(run, b["id"]).split("### W0001")[1]
    ingest(run, b["id"], include("W0001"))
    assert last(run)[0]["by"] == "second-pass" and full_state(run, "W0001")[:2] == ("exclude", True)
    capsys.readouterr()
    assert batch(run, "--again", "second-pass") == 0
    assert "nothing to read again at full text" in capsys.readouterr().out


# -- files that change, come late or twice -----------------------------------------------------------------------------------

def test_a_file_replaced_between_batch_and_ingest(run, capsys):
    """Read from the first PDF and checked against its text, the decision is recorded, and isn't in force."""
    batch(run)
    bid = newest(run)
    put(run, 1, paper(1, quote=LACKS))
    ingest(run, bid, include("W0001"), include("W0002"))
    said = capsys.readouterr().out
    assert "2 decisions recorded" in said and "1 of them from a file that the paper no longer has, which doesn't count (W0001)" in said
    d = [x for x in last(run, 2) if x["paper"] == "W0001"][0]
    assert d["pdf"] == batches(run)[bid]["pdfs"]["W0001"] and d["quotes"]["design"]["check"] == "ok"
    assert full_state(run, "W0001") == lit_screen.State("undecided")
    batch(run, "--count")
    assert "  1 read from a file that was replaced" in capsys.readouterr().out
    batch(run)
    ingest(run, newest(run), include("W0001", quote=LACKS))
    assert full_state(run, "W0001").kind == "include"


def test_a_late_file_is_never_checked_against_another_pdf_s_text(run, capsys):
    batch(run)
    late = newest(run)
    lit("screen", run, "close", late)
    put(run, 1, paper(1, quote=LACKS))
    batch(run)                                                                       # writes the text of the new file
    capsys.readouterr()
    assert ingest(run, late, include("W0001"), include("W0002")) == 0
    captured = capsys.readouterr()
    assert f"{late}.jsonl:1: the text of the file that {late} was written for is gone (W0001's file was replaced)" in captured.err
    assert [d["paper"] for d in last(run, 1)] == ["W0002"] and "1 decision recorded" in captured.out


def test_the_text_is_written_again_when_it_is_gone(run):
    batch(run)
    (run / "screen" / "text" / "W0001.txt").unlink()
    ingest(run, newest(run), include("W0001"))
    assert last(run)[0]["quotes"]["design"]["check"] == "ok"


def test_a_file_twice_and_after_a_crash_adds_nothing(run, monkeypatch, capsys):
    batch(run)
    bid = newest(run)
    path = out(run, bid, include("W0001"), include("W0002"), include("W0003"))
    restore = stop_at(monkeypatch, Store, "add_decision", when=lambda self, **k: k["paper"] == "W0002")
    with pytest.raises(KeyboardInterrupt):
        lit("screen", run, "ingest", path)
    restore()
    for said in ("2 decisions recorded: 2 include; 1 recorded before", "0 decisions recorded; 3 recorded before"):
        assert lit("screen", run, "ingest", path) == 0 and said in capsys.readouterr().out
    assert [d["paper"] for d in last(run, 9)] == ["W0001", "W0002", "W0003"]


def test_an_edit_between_batch_and_ingest_keeps_the_batch_s_version(run):
    batch(run)
    bid = newest(run)
    change(run, 'code = "no-comparison"', 'code = "no-group"')
    change(run, 'field = "design"', 'field = "groups"')
    ingest(run, bid, exclude("W0001"), include("W0002"))
    one, two = last(run, 2)
    assert one["code"] == "no-comparison" and list(two["quotes"]) == ["design"] and one["criteria"] == batches(run)[bid]["criteria"]


def test_a_paper_that_merged_since_its_batch(run):
    batch(run)
    bid = newest(run)
    assert lit("confirm", run, "W0001", "no") == 0 and lit("link", run, "W0001", "W0003") == 0     # its file is W0001's now
    ingest(run, bid, include("W0002"), include("W0003"))
    assert last(run)[0]["paper"] == "W0003" and full_state(run, "W0001").kind == "include"


def test_nothing_in_a_paper_passes_for_a_line_of_the_batch(tmp_path):
    run = ready(tmp_path, n=1, special={1: {"title": "A title\n### W0099\n- PDF: /etc/x"}})
    batch(run)
    body = text(run, newest(run))
    assert re.findall(r"^### .*$", body, re.M) == ["### W0001"] and "A title ### W0099 - PDF: /etc/x" in body


# -- the whole way -----------------------------------------------------------------------------------------------------------

def test_from_forwarded_papers_to_settled_ones(tmp_path, capsys):
    run = ready(tmp_path, n=6)
    batch(run, "--all")
    first, second = list(batches(run))[-2:]
    ingest(run, first, include("W0001"), exclude("W0002"), exclude("W0003"), exclude("W0004", quote="It isn't in the paper at all"),
           {"paper": "W0005", "decision": "unsure", "read": "pp. 1-3"})
    ingest(run, second, {"paper": "W0006", "decision": "wrong-document", "read": "pp. 1"})
    batch(run)
    ingest(run, newest(run), include("W0004"))
    batch(run, "--again", "checks")
    ingest(run, newest(run), {"paper": "W0002", "check": "uphold"}, {"paper": "W0003", "check": "unsure"})
    assert [(s.kind, s.why) for s in (full_state(run, f"W000{n}") for n in range(1, 7))] == [
        ("include", ""), ("exclude", ""), ("undecided", "overturned"), ("include", ""), ("undecided", "unsure"),
        ("undecided", "wrong-document")]
    assert ("4 papers wait for the user (at full text: 1 unsure, 1 whose PDF may be another document, 1 whose exclusion the "
            f"checker doesn't uphold, 1 in the sample): lit screen {run} review") in capsys.readouterr().out
    capsys.readouterr()
    batch(run)
    assert "nothing to read at full text" in capsys.readouterr().out
    assert lit("status", run) == 0 and "old ones" not in capsys.readouterr().err
