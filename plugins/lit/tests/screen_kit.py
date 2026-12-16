"""For the screening tests (screening spec §12): an invented run with its papers and criteria, decisions written
straight to the store, and agents' files for the batches `lit screen` wrote."""
import json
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
