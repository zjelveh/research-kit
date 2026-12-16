"""For the screening tests (screening spec §12): an invented run with its papers and criteria, decisions written
straight to the store, and agents' files for the batches `lit screen` wrote."""
import csv
import hashlib
import io
import json
import re
from pathlib import Path

import lit_cli
import lit_merge
import lit_screen
from lit_fake import make_run
from lit_store import Store

CRITERIA = '''# Criteria

```toml
question = "Do widgets help small towns?"

[settings]
pilot = 0

[[include]]
what = "The paper studies widgets."

[[exclude]]
code = "not-empirical"
what = "No data and no estimates."
stage = "abstract"
examples = ["an editorial"]
exceptions = ["a protocol whose results were published is unsure"]
from_title = true

[[exclude]]
code = "no-towns"
what = "No towns in the sample."
stage = "both"

[[exclude]]
code = "no-comparison"
what = "No comparison group."
stage = "fulltext"
```
'''

UNSAMPLED = CRITERIA.replace("pilot = 0", "pilot = 0\nsample = 0\nsample_fulltext = 0")     # no exclusion is hidden


def record(n, **fields):
    """An index record of an invented paper, W000n once merged when they are added in order."""
    base = {"title": f"Invented widget study number {n} in small towns", "authors": ["Jane Doe", f"Rob Roe{n}"],
            "year": 2019, "venue": "Town Studies", "type": "article", "language": "en", "doi": f"10.5555/w.{n}",
            "abstract": f"We study widgets in town {n} and report an estimate of their effect on gizmos."}
    return {"source": "openalex", "source_id": f"X{n}", "fields": {k: v for k, v in {**base, **fields}.items() if v}}


def make(tmp_path, n=6, criteria=CRITERIA, settings="", special=None, **kw) -> Path:
    """A run with papers W0001 to W000n and its criteria.md; `special` gives a paper's own fields by number."""
    run = make_run(tmp_path, settings=settings, **kw)
    add(run, range(1, n + 1), special)
    if criteria:
        (run / "criteria.md").write_text(criteria, encoding="utf-8")
    return run


def add(run, numbers, special=None) -> None:
    with Store.open(run, "search") as store:
        store.add_records([record(i, **(special or {}).get(i, {})) for i in numbers], strand="s1")
        lit_merge.merge(store)


def change(run, old, new) -> None:
    """Edit criteria.md, as the user would."""
    text = (run / "criteria.md").read_text(encoding="utf-8")
    assert old in text
    (run / "criteria.md").write_text(text.replace(old, new, 1), encoding="utf-8")


def settings(run, old, new) -> None:
    text = (run / "plan.md").read_text(encoding="utf-8")
    assert old in text
    (run / "plan.md").write_text(text.replace(old, new, 1), encoding="utf-8")


def lit(*args) -> int:
    return lit_cli.main([str(a) for a in args])


def split(answer: str) -> dict:
    """"exclude:no-towns" as a decision's fields."""
    decision, _, code = answer.partition(":")
    return {"decision": decision, "code": code}


def judge(store, wid, include=None, codes=None, *, second=None, person=None, version=None, blind=False,
          purpose="screen") -> None:
    """Decisions by the screeners named, each from a batch of its own, and then the person's, under `version` (by
    default the criteria last logged)."""
    import lit_criteria
    version = version or lit_criteria.current(store)["version"]
    for by, answer in (("include", include), ("codes", codes), ("second-pass", second)):
        if answer:
            bid = store.add_batch(stage="abstract", purpose="second-pass" if by == "second-pass" else purpose,
                                  lens="include" if by == "second-pass" else by, criteria=version, papers=[wid],
                                  no_abstract=[wid] if blind else [], file="x")
            store.add_decision(paper=wid, stage="abstract", batch=bid, by=by, criteria=version, **split(answer))
            store.close_batch(bid, "done")
    if person:
        store.add_decision(paper=wid, stage="abstract", by="person", criteria=version, **split(person))


def state(run, wid) -> lit_screen.State:
    with Store.open(run, "status") as store:
        return lit_screen.load(store).state(wid, "abstract")


def batches(run) -> dict:
    with Store.open(run, "status") as store:
        return store.batches()


def decisions(run) -> list:
    with Store.open(run, "status") as store:
        return store.decisions()


def answer(run, bid, answers=None, default="include", status="done", leave=()) -> Path:
    """The file an agent writes for a batch: an answer for each paper ("exclude:no-towns"), and its status line."""
    batch, out = batches(run)[bid], run / "screen" / "out" / f"{bid}.jsonl"
    rows = [{"paper": w, **{k: v for k, v in split((answers or {}).get(w, default)).items() if v}, "note": "as it says"}
            for w in batch["papers"] if w not in leave]
    if status:
        rows.append({"batch": bid, "status": status, "screened": len(rows)})
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return out


def sheet(run) -> list[dict]:
    return list(csv.DictReader(io.StringIO((run / "review.csv").read_text(encoding="utf-8-sig"))))


def fill(run, answers, *, sep=",", encoding="utf-8-sig") -> None:
    """The user's decisions in review.csv, "exclude:no-towns:a note" by paper, or by (stage, paper), saved as a
    spreadsheet saves it."""
    rows = sheet(run)
    for r in rows:
        said = answers.get((r["stage"], r["paper"]), answers.get(r["paper"]))
        if said is not None:
            r["decision"], r["code"], r["note"] = (said.split(":") + ["", ""])[:3]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), delimiter=sep, lineterminator="\r\n")
    w.writeheader()
    w.writerows(rows)
    (run / "review.csv").write_bytes(buf.getvalue().encode(encoding))


# -- the flow (screening spec §8) ------------------------------------------------------------------------------------------

def data(run) -> dict:
    return json.loads((run / "prisma.json").read_text())


def sums(c) -> None:
    """Each box is what reaches the next level, and what was removed or is open between them."""
    both = ("databases", "other")
    for col in both:
        assert sum(c["identified"][col]["by_source"].values()) == c["identified"][col]["total"]
        assert c["identified"][col]["total"] - c["duplicates"][col] == c["papers"][col]
    assert sum(c["papers"][col] for col in both) == c["papers"]["total"]
    assert sum(c["out_of_scope"][k] for k in ("language", "type", "year")) == c["out_of_scope"]["total"]
    assert c["papers"]["total"] == c["out_of_scope"]["total"] + c["open"]["not_screened"] + c["screened"]
    assert c["screened"] == c["excluded"]["total"] + c["reviews"]["total"] + c["open"]["waiting"] + c["sought"]
    assert c["excluded"]["total"] == sum(sum(c["excluded"][who].values()) for who in ("agents", "person")) \
        + c["excluded"]["hidden"]
    assert c["sought"] == c["retrieved"] + c["not_retrieved"]["total"]
    assert c["not_retrieved"]["total"] == sum(c["not_retrieved"]["by_reason"].values())
    assert c["open"]["in_batches"] <= c["open"]["not_screened"]
    full = c["full_text"]
    assert c["retrieved"] == full["unsettled"]["total"] + full["assessed"]
    assert full["assessed"] == sum(full[k]["total"] for k in ("excluded", "reviews", "waiting", "included"))
    assert full["excluded"]["total"] == sum(sum(full["excluded"][who].values()) for who in ("agents", "person")) \
        + full["excluded"]["hidden"]
    for k in ("reviews", "included"):
        assert full[k]["total"] == full[k]["agents"] + full[k]["person"]
    assert full["waiting"]["total"] == sum(full["waiting"]["by_reason"].values())
    assert full["unsettled"]["total"] == sum(full["unsettled"][k] for k in ("to_confirm", "in_batches", "to_check", "to_read"))


def adds_up(run) -> dict:
    """The counts in prisma.json, which add up, and are of the run's papers."""
    c = data(run)
    sums(c)
    assert len((run / "included.csv").read_text().splitlines()) == c["full_text"]["included"]["total"] + 1
    with Store.open(run, "status") as store:
        assert c["papers"]["total"] == len(store.works())
    return c


def number(text) -> int:
    return int(re.match(r"[\d,]+", text).group().replace(",", ""))


def section(run, name) -> list[str]:
    text = (run / "status.md").read_text()
    return text.split(f"\n## {name}\n\n")[1].split("\n\n## ")[0].splitlines() if f"\n## {name}\n" in text else []


# -- full text (screening spec §5) -----------------------------------------------------------------------------------------

FULL = CRITERIA.replace("pilot = 0", "pilot = 0\nreaders = 1").replace('stage = "fulltext"\n', '''stage = "fulltext"

[[quote]]
field = "design"
what = "how the comparison group was formed"
''')


def file(run, *numbers, data=None, identity="pass") -> None:
    """A file for each paper, as fetch would have kept it: `data`, or bytes of the paper's own that no tool reads. With
    the `identity` check or scan, it waits for `lit confirm`."""
    (run / "pdfs").mkdir(exist_ok=True)
    with Store.open(run, "fetch") as store:
        for n in numbers:
            wid, body = f"W{n:04d}", data or f"%PDF invented file {n}{'.' * n}".encode()
            (run / "pdfs" / f"{wid}.pdf").write_bytes(body)
            (run / "pdfs" / f"{wid}{'-p1.png' if identity == 'scan' else '.txt'}").write_text("\f")
            store.log_call(service="download", purpose="fetch", outcome="ok", paper=wid, identity=identity, by="script",
                           url=f"https://files.example.org/{wid}-{len(body)}.pdf", request=f"r{wid}-{len(body)}",
                           sha256=hashlib.sha256(body).hexdigest(), size=len(body))
            store.set_retrieval(wid, "ok (script)" if identity == "pass" else identity)


def forward(run, n=6) -> None:
    """criteria.md logged, and papers 1 to n forwarded, each with a file."""
    import lit_criteria
    with Store.open(run, "screen") as store:
        lit_criteria.sync(store)
        for i in range(1, n + 1):
            judge(store, f"W{i:04d}", "include", "include")
    file(run, *range(1, n + 1))


def full(tmp_path, n=6, criteria=FULL, **kw) -> Path:
    """A run whose papers are at full text."""
    run = make(tmp_path, n=n, criteria=criteria, **kw)
    forward(run, n)
    return run


OK = {"text": "towns that had applied and weren't chosen", "page": 2, "check": "ok"}


def read(store, wid, reader=None, reader_2=None, check=None, *, second=None, person=None, quote="ok", version=None,
         pdf=None, readers=1, purpose="read", absent="") -> None:
    """Decisions at full text, each from a batch of its own, in the order of the arguments: "exclude:no-comparison" by a
    reader, "uphold" by the checker of the reader's last. `quote` is the check of their quotes; `pdf`, the file they
    were read from (the paper's own)."""
    import lit_criteria
    version = version or lit_criteria.current(store)["version"]
    pdf = pdf or lit_screen.load(store).current_pdf(wid)
    for by, said in (("reader", reader), ("reader-2", reader_2), ("checker", check), ("second-pass", second)):
        if not said:
            continue
        more = {}
        if by == "checker":
            more = {"checks": [d["id"] for d in store.decisions() if d["by"] == "reader" and d["paper"] == wid][-1]}
        quotes = {} if absent or by == "checker" and quote == "ok" else \
            {"exclude" if said.startswith("exclude") else "design": {**OK, "check": quote}}
        bid = store.add_batch(stage="fulltext", purpose={"checker": "checks", "second-pass": by}.get(by, purpose),
                              lens="reader" if by == "second-pass" else by, criteria=version, papers=[wid],
                              pdfs={wid: pdf}, readers=readers, file="x", **more)
        store.add_decision(paper=wid, stage="fulltext", batch=bid, by=by, criteria=version, **split(said), pdf=pdf,
                           quotes=quotes, absent=absent, read="pp. 1-9", **more,
                           **({"of": "W9999"} if said == "duplicate" else {}))
        store.close_batch(bid, "done")
    if person:
        store.add_decision(paper=wid, stage="fulltext", by="person", criteria=version, **split(person), pdf=pdf)


def full_state(run, wid) -> lit_screen.State:
    with Store.open(run, "status") as store:
        return lit_screen.load(store).state(wid, "fulltext")
