"""The library in any order (source library spec §10): short random sequences of adds, replacements, renames and losses,
from the main checkout and a linked worktree, some of them stopped part-way. After every step no stored bytes are gone
but those that the user deleted; `index` then makes every row right, and a second `index`
changes nothing. The seeds are fixed, so a sequence that fails can be run again."""
import os
import random

import pytest

import check_bib
import source_files
import source_library
from source_library import Library
from sources_kit import ids, linked, names, pdf, project, put, rows, run, sha, stop_at

SEQUENCES, STEPS = 16, 14
KEYS = ("smith2019", "roe2001", "act1998")
STOPS = ((Library, "put"), (Library, "_claim"), (Library, "log"), (Library, "set_row"),
         (source_library, "atomic_write"))


class Sequence:
    def __init__(self, tmp_path, seed, monkeypatch):
        self.r, self.patch = random.Random(seed), monkeypatch
        self.p = project(tmp_path)
        self.wt = linked(self.p)
        self.lit = self.p / "notes" / "lit"
        self.docs = [put(tmp_path / "down" / f"{n}.pdf", pdf(f"Document {n}")) for n in range(6)]
        self.kept: set[str] = set()              # the SHA-256 of what the library has had, less what the user deleted
        self.own: set[str] = set()               # what was saved in the worktree's own folders, until it is in the main

    def here(self) -> dict[str, str]:
        return {n: sha((self.lit / n).read_bytes()) for n in names(self.p)}

    def in_worktree(self) -> set[str]:
        return {sha((self.wt / "notes" / "lit" / n).read_bytes()) for n in names(self.wt)}

    def target(self) -> list[str]:
        return self.r.choice((["--key", self.r.choice(KEYS)], ["--key", self.r.choice(KEYS), "--part", "appendix"],
                              ["--name", self.r.choice(("report", "Report", "law"))]))

    def add(self, checkout) -> None:
        stored = [self.lit / n for n in names(self.p)]
        extra = [x for x in ("--replace",) if self.r.random() < 0.5]
        target = self.target()
        run(checkout, "add", self.r.choice([*self.docs, *stored]), *target, *(extra if target[0] == "--key" else []))

    def download(self, checkout) -> None:
        """A file saved straight into a library folder, sometimes the worktree's own."""
        base = self.r.choice((self.p, self.wt)) / "notes" / "lit" / self.r.choice(("sources", "pdfs"))
        doc, to = self.r.choice(self.docs), base / f"new{self.r.randint(1, 3)}.pdf"
        if not to.exists():
            put(to, doc.read_bytes())
            (self.own if self.wt in base.parents else self.kept).add(sha(doc.read_bytes()))

    def by_hand(self, checkout) -> None:
        """The user renames a file, or deletes it."""
        mine = names(self.p)
        if not mine:
            return
        one = self.r.choice(mine)
        if self.r.random() < 0.5:
            os.rename(self.lit / one, self.lit / one.replace(".pdf", f"-{self.r.randint(1, 99)}x.pdf"))
            return
        gone = self.here()[one]
        (self.lit / one).unlink()
        if gone not in self.here().values():
            self.kept.discard(gone)

    def step(self) -> None:
        checkout = self.r.choice((self.p, self.wt))
        what = self.r.choice([self.add] * 6 + [self.download] * 2 + [self.by_hand] * 2 + [lambda c: run(c, "index")] * 2
                             + [lambda c: run(c, "check"), lambda c: run(c, "none", self.r.choice(KEYS), "--why", "x")])
        restore = None
        if self.r.random() < 0.3:
            calls, nth = [], self.r.randint(1, 3)
            restore = stop_at(self.patch, *self.r.choice(STOPS),
                              when=lambda *a, **k: calls.append(1) or len(calls) == nth)
        try:
            what(checkout)
        except KeyboardInterrupt:
            pass
        finally:
            if restore:
                restore()

    def check(self) -> None:
        now = self.here()
        assert self.kept <= set(now.values())                                    # nothing that was stored is gone
        assert self.own <= set(now.values()) | self.in_worktree()                # nor what waits in the worktree
        self.own -= set(now.values())
        self.kept |= set(now.values())
        for doc in self.docs:
            assert doc.is_file()                                                 # an original stays where it was

    def settle(self, checkout) -> None:
        assert run(checkout, "index") == 0
        self.check()
        assert names(self.wt) == [] or checkout == self.p                        # the worktree's own files came home
        now, mine, lib = self.here(), rows(checkout), Library(checkout)
        lib.read_record()
        own = lib.record.own                                                     # changed by the user: other bytes
        changed = {n for n in now if (n, now[n]) not in own and any(m == n for m, _ in own)}     # than it stored
        have = set(ids(checkout))
        assert {(n, s) for n, s in now.items() if n not in changed} <= have      # every file has its row, and is right
        path = checkout / "notes" / "lit" / "sources.csv"
        text = path.read_text() if mine else ""
        assert run(checkout, "index") == 0 and (not mine or text == path.read_text())


@pytest.mark.parametrize("part", range(4))
def test_any_sequence_keeps_every_file_and_index_makes_every_row_right(tmp_path, monkeypatch, part):
    monkeypatch.setattr(source_files, "have", lambda tool: False)           # no title check: any document is any key's
    monkeypatch.setattr(check_bib, "kpsewhich", lambda name: None)          # only for the time they take
    monkeypatch.setattr(source_library.os, "fsync", lambda fd: None)
    for seed in range(part * SEQUENCES // 4, (part + 1) * SEQUENCES // 4):
        (tmp_path / str(seed)).mkdir()
        s = Sequence(tmp_path / str(seed), seed, monkeypatch)
        try:
            for _ in range(STEPS):
                s.step()
                s.check()
            for checkout in (s.wt, s.p):
                s.settle(checkout)
        except AssertionError as e:
            raise AssertionError(f"sequence {seed}: {e}") from e
