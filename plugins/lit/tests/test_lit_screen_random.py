"""Screening in any order (screening spec §6): short random sequences of what agents, the user and retrieval do, at both
stages, with papers that merge, files that come and go, rules that change and `readers` that goes from 1 to 2 and back.
After every step each paper is in one state, the flow adds up and the user's decisions stand. From wherever a sequence
stops, the run can be carried to its end. A file that the user refuses is never lost (source library spec §7). The seeds are fixed, so a sequence that fails can be run again."""
import hashlib
import json
import os
import random

import pytest

import lit_criteria
import lit_fulltext
import lit_inbox
import lit_merge
import lit_pdf
import lit_prisma
import lit_screen
from lit_paths import LitError
from lit_store import Store, has_file
from screen_kit import FULL, change, fill, judge, make, sheet, sums

QUOTE = "The comparison group was formed from towns that had applied and weren't chosen by the state"
WRONG = "Nothing of the kind is in this paper, on any page of it or beside it at all"
PAPERS, SEQUENCES, ROUNDS = 5, 100, 20
KINDS = {"abstract": lit_screen.OUTCOME, "fulltext": lit_fulltext.SETTLED}
RULES = ("No comparison group.", "No group to compare with."), ("No towns in the sample.", "No small towns."), \
    ("The paper studies widgets.", "The paper studies gizmos.")


class Sequence:
    """A run, and what its user has decided: (stage, paper) -> each decision's number, kind and PDF."""

    def __init__(self, tmp_path, seed):
        self.r = random.Random(seed)
        self.run = make(tmp_path, n=PAPERS, criteria=FULL.replace(
            "readers = 1", f"readers = {self.r.choice((1, 2))}\nsample = {self.r.choice((0, 2))}\n"
            f"sample_fulltext = {self.r.choice((0, 2))}"))
        self.reading = seed % 3 > 0             # two thirds start at full text: every paper forwarded, with a file
        self.stages = ["abstract"] + ["fulltext"] * 7 if self.reading else ["abstract"] * 4 + ["fulltext"]
        self.files: dict[str, str] = {}                                         # each paper's PDF, by its SHA-256
        self.refused: set[tuple[str, str]] = set()              # (paper, SHA-256) of each file the user said isn't it
        self.mine: dict[tuple, list[tuple]] = {}
        self.clock = 0
        self.last = 0                                  # how many of the record's decisions `mine` has seen
        self.contested: set[tuple] = set()             # merged with another decision since: the user is asked again

    def start(self) -> None:
        lit_criteria.sync(self.store)
        for n in range(1, PAPERS + 1) if self.reading else ():
            judge(self.store, f"W{n:04d}", "include", "include")
            self.file(f"W{n:04d}")

    def meet(self, what, *args) -> None:
        """A step that can bring two earlier decisions together, so that the user is asked about a merged paper: a link,
        another file, a paper that comes forward, rules or a setting that one of the two was judged under. What agents
        say of a paper since it merged never does (ingest)."""
        before = self.waiting()
        what(*args)
        self.contested |= self.waiting() - before

    def scr(self):
        return lit_screen.load(self.store)

    def papers(self) -> list[str]:
        return self.scr().papers()

    # -- the steps -------------------------------------------------------------------------------------------------------
    def batch(self, stage=None, again=None, everything=False) -> None:
        stage = stage or self.r.choice(self.stages)
        again = again or self.r.choice((None, None, "stale", "second-pass", *(["checks"] * 2 if stage == "fulltext" else [])))
        lit_screen.batch(self.store, stage, again=again, everything=everything)

    def opened(self) -> list[dict]:
        return [b for b in self.store.batches().values() if not b["closed"]]

    def answer(self, batch, w, honest) -> dict:
        r, checking = self.r, batch["lens"] == "checker"
        if batch["stage"] == "abstract":
            said = r.choice(("include", "exclude", "exclude", "unsure", "review"))
        elif checking:
            said = r.choice(("uphold", "uphold", "overturn", "unsure"))
        else:
            said = r.choice(("include", "exclude", "exclude", "review") if honest else lit_fulltext.DECISIONS)
        row = {"paper": w, "check" if checking else "decision": said}
        if said == "exclude":
            row["code"] = "no-towns" if batch["stage"] == "abstract" else r.choice(("no-towns", "no-comparison"))
        if said == "duplicate":
            row["of"] = r.choice([f"W{n:04d}" for n in range(1, PAPERS + 1) if f"W{n:04d}" != w])
        if batch["stage"] == "fulltext" and (not checking or r.random() < 0.3):
            quote = {"text": QUOTE if honest or r.random() < 0.7 else WRONG, "page": 2}
            row |= {"read": "pp. 1-2", "quotes": {"exclude" if checking or said == "exclude" else "design": quote}}
        return row

    def ingest(self, batch=None, honest=False) -> None:
        late = [b for b in self.store.batches().values() if b["why"] == "closed"]
        if not batch and not self.opened() + late:
            return
        b = batch or self.r.choice(self.opened() * 4 + late)
        papers = b["papers"] if honest or self.r.random() < 0.7 else self.r.sample(b["papers"], len(b["papers"]) // 2)
        rows = [self.answer(b, w, honest) for w in papers]
        rows += [{"batch": b["id"], "status": "done", "screened": len(rows)}] if honest or self.r.random() < 0.8 else []
        path = self.run / "screen" / "out" / f"{b['id']}.jsonl"
        path.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
        before = self.waiting()
        lit_screen.ingest(self.store, [path])
        if any(row["time"] > b["time"] for row in self.store.retired().values()):
            self.contested |= self.waiting() - before               # it was written for a paper that merged since

    def close(self) -> None:
        if self.opened():
            lit_screen.close(self.store, self.r.choice(self.opened())["id"])

    def decide(self, w=None, stage=None, said=None) -> None:
        stage, w = stage or self.r.choice(self.stages), w or self.r.choice(self.papers())
        said = said or self.r.choice(lit_screen.CHOICES[stage])
        lit_screen.decide(self.store, said, [w], stage, "no-towns" if said == "exclude" else "")
        self.noted()

    def apply(self) -> None:
        lit_screen.review(self.store)
        rows = {(x["stage"], x["paper"]): self.r.choice(("include", "review", "exclude:no-towns")) for x in sheet(self.run)
                if self.r.random() < 0.5}
        if rows:
            fill(self.run, rows)
            lit_screen.apply(self.store)
            self.noted()

    def noted(self) -> None:
        """The user's new decisions, from the record."""
        new, self.last = self.store.decisions()[self.last:], len(self.store.decisions())
        for n, d in enumerate(new, self.last - len(new)):
            key = d["stage"], self.store.resolve(d["paper"])
            if d["by"] == "person":
                self.contested.discard(key)
                if d["decision"] == "wrong-document":
                    self.taken_out(key[1])
                if d["decision"] in KINDS[d["stage"]]:
                    self.mine.setdefault(key, []).append((n, KINDS[d["stage"]][d["decision"]], d.get("pdf")))

    def put(self, w, n) -> None:
        """One of a few PDFs of one size, as a paper's, each written at a second of its own."""
        pdf, body = self.run / "pdfs" / f"{w}.pdf", f"%PDF {n}".encode()
        pdf.parent.mkdir(exist_ok=True)
        pdf.write_bytes(body)
        pdf.with_suffix(".txt").write_text("\f\f")
        self.clock += 1
        os.utime(pdf, (self.clock, self.clock))
        self.files[w], self.store.loaded = hashlib.sha256(body).hexdigest(), None                  # as another command sees it

    def file(self, w=None) -> None:
        """A PDF filed for a paper, which another paper can have too."""
        w = w or self.r.choice(self.papers())
        self.put(w, self.r.randint(1, 3))
        self.store.log_call(service="inbox", purpose="inbox", outcome="ok", paper=w, identity="pass", by="person", size=6,
                            request=self.files[w], sha256=self.files[w])
        self.store.set_retrieval(w, "ok (library)")

    def by_hand(self) -> None:
        """Another PDF put in a paper's place, which no log knows."""
        if self.files:
            self.put(self.r.choice(sorted(self.files)), 9)

    def refuse(self) -> None:
        w = self.r.choice(self.papers())
        lit_inbox.confirm(self.store, w, "no")
        self.taken_out(w)

    def taken_out(self, w) -> None:
        sha = self.files.pop(w, None)
        self.refused |= {(w, sha)} if sha else set()

    def link(self) -> None:
        if len(self.papers()) < 3 or self.r.random() < 0.5:
            return
        kept, gone = sorted(self.r.sample(self.papers(), 2))
        lit_merge.link(self.store, kept, gone)
        pdf = self.files.pop(gone, None)
        self.files.update({kept: self.files.get(kept, pdf)} if pdf else {})
        for stage in KINDS:
            both = sorted(self.mine.pop((stage, kept), []) + self.mine.pop((stage, gone), []))
            self.mine.update({(stage, kept): both} if both else {})
        self.contested = {(s, self.store.resolve(w)) for s, w in self.contested}

    def rules(self) -> None:
        text, (a, b) = (self.run / "criteria.md").read_text(), self.r.choice(RULES)
        change(self.run, *((a, b) if a in text else (b, a)))
        lit_criteria.sync(self.store)

    def read_again(self) -> None:
        """The rules change, and agents judge again what the change made stale."""
        self.meet(self.rules)
        stage = self.r.choice(self.stages)
        for again in ("stale", "checks") if stage == "fulltext" else ("stale",):
            self.batch(stage, again, everything=True)
            for b in self.opened():
                self.ingest(b, honest=self.r.random() < 0.5)

    def readers(self) -> None:
        n = 1 if "readers = 2" in (self.run / "criteria.md").read_text() else 2
        change(self.run, f"readers = {3 - n}", f"readers = {n}")
        lit_criteria.sync(self.store)

    def step(self) -> None:
        what = self.r.choice([self.batch] * 5 + [self.ingest] * 8 + [self.decide] * 3 + [self.link] * 2 + [
            self.read_again] * 2 + [self.readers] * 2 + [self.file, self.refuse, self.by_hand, self.apply, self.close])
        try:
            what() if what in (self.ingest, self.read_again) else self.meet(what)
        except LitError:
            pass                                                         # a step that lit refuses changes nothing

    # -- what holds after every step ---------------------------------------------------------------------------------------
    def waiting(self) -> set[tuple]:
        return {(stage, w) for stage in KINDS for w in self.papers() if self.scr().state(w, stage).why == "merged"}

    def check(self) -> None:
        scr = self.scr()
        sums(lit_prisma.counts(self.store, scr))
        for w in scr.papers():
            assert scr.state(w).kind in ("out", "undecided", "forward", "review", "exclude")
            assert scr.state(w, "fulltext").kind in ("out", "undecided", "include", "review", "exclude")
            path = self.run / "pdfs" / f"{w}.pdf"
            assert path.exists() == has_file(scr.works[w]["retrieval"]) == (w in self.files), w    # none lost, none back
            assert scr.current_pdf(w) == self.files.get(w, ""), w
        for w, sha in self.refused:
            kept = self.run / "pdfs" / "rejected" / f"{w}-{sha[:12]}.pdf"
            assert kept.is_file() and hashlib.sha256(kept.read_bytes()).hexdigest() == sha, w
        left = [w for ws in lit_fulltext.left(scr).values() for w in ws]
        assert sorted(left) == sorted(set(left)) == sorted(scr.unsettled())
        for (stage, w), made in self.mine.items():                                       # no decision of the user's is lost
            s, on = scr.state(w, stage), [kind for _, kind, pdf in made if pdf in (None, scr.current_pdf(w))]
            if on and s.kind != "out" and (stage, w) not in self.contested and (stage == "abstract" or scr.current_pdf(w)):
                assert (s.by, s.kind) == ("person", on[-1]), (stage, w, s, made)

    # -- to the end ----------------------------------------------------------------------------------------------------------
    def finish(self) -> None:
        for _ in range(ROUNDS):
            for b in self.opened():
                self.ingest(b, honest=True)
                self.check()
            assert not self.opened()
            for w in self.scr().forwarded():
                if not has_file(self.scr().works[w]["retrieval"]):
                    self.meet(self.file, w)
            for stage, again in (("abstract", None), ("abstract", "stale"), ("fulltext", None), ("fulltext", "checks"),
                                 ("fulltext", "stale")):
                lit_screen.batch(self.store, stage, again=again, everything=True)
            if not self.opened():
                rows = self.scr().waiting()
                if not rows:
                    break
                for _, stage, w in rows:
                    if (stage, w) in {(s, p) for _, s, p in self.scr().waiting()}:         # not settled by the one before
                        self.meet(self.decide, w, stage, "include")
                        self.check()
        scr = self.scr()
        assert not self.opened() and not scr.undecided() and not scr.unsettled() and not scr.waiting()
        assert not self.contested & self.waiting()


@pytest.mark.parametrize("part", range(4))
def test_any_sequence_keeps_every_paper_in_one_state_and_comes_to_an_end(tmp_path, monkeypatch, part):
    monkeypatch.setattr(lit_pdf, "need", lambda: None)
    monkeypatch.setattr(lit_pdf, "text", lambda *a, **k: f"A paper about widgets\f{QUOTE}.\f")
    refused = 0
    for seed in range(part * SEQUENCES // 4, (part + 1) * SEQUENCES // 4):
        (tmp_path / str(seed)).mkdir()
        s = Sequence(tmp_path / str(seed), seed)
        with Store.open(s.run, "screen") as s.store:
            try:
                s.start()
                for n in range(32 if s.reading else 20):
                    s.step()
                    s.check()
                s.finish()
                refused += len(s.refused)
            except Exception as e:
                raise AssertionError(f"sequence {seed}: {type(e).__name__}: {e}") from e
    assert refused > 5                                              # the sequences do refuse files
