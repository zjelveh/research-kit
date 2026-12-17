"""For the source library's tests (source library spec §10): invented projects, documents and Claude Code folders."""
from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import sources
from build_fixture import CONFIG, git, init_repo, minimal_project, write
from source_library import COLUMNS, Library

BIB = """@article{smith2019,
  title = {Widgets in {Small} Towns: A Field Study},
  author = {Smith, Jane and Poe, Ann}, year = 2019,
  doi = {10.1234/w.1},
}
@book{roe2001, title = {Gizmos of the Rural North}, author = {Roe, Rob}, year = 2001,
  url = {https://example.org/gizmos}}
@misc{act1998, title = {The Town Widgets Act}, year = 1998}
"""
TEX = "\\documentclass{article}\n\\begin{document}\nWidgets \\citep{smith2019}, gizmos \\citet{roe2001}.\n" \
      "\\bibliography{refs}\n\\end{document}\n"
TALK = "\\documentclass{beamer}\n\\begin{document}\nThe act \\cite{act1998}.\n\\bibliography{../../paper/refs}\n" \
       "\\end{document}\n"
FILLER = ["This invented text fills a page with plain sentences about nothing in particular at all.",
          "It is long enough for a page to be read as text, and not taken for a scan of one.",
          "Every name, number and place in it was made up for the tests of the source library."]
WORDS = " ".join(FILLER * 10)


def pdf(*lines, scan: bool = False, info: str = "", pages: int = 1, pad: int = 0) -> bytes:
    """A small PDF that poppler reads: its lines and filler on the first page, or no text (a scan). `info` goes in its
    Info dictionary, such as "/Producer (cairo 1.16)"; `pad` adds bytes."""
    def text(t):
        return t.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    shown = " ".join(f"({text(t)}) Tj T*" for t in (*lines, *FILLER))
    body = "" if scan else f"BT /F1 11 Tf 14 TL 72 720 Td {shown} ET"
    kids = " ".join(f"{5 + 2 * n} 0 R" for n in range(pages))
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", f"<< {info} >>"]
    for n in range(pages):
        stream = body if n == 0 else ""
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {6 + 2 * n} 0 R >>", f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"]
    out, offsets = b"%PDF-1.4\n" + b"%" + b"x" * pad + b"\n", []
    for n, o in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n".encode("latin-1")
    table = "".join(f"{o:010d} 00000 n \n" for o in offsets)
    n = len(objects) + 1
    return out + (f"xref\n0 {n}\n0000000000 65535 f \n{table}trailer\n<< /Size {n} /Root 1 0 R /Info 4 0 R >>\n"
                  f"startxref\n{len(out)}\n%%EOF\n").encode("latin-1")


WIDGETS = pdf("Widgets in Small Towns:", "A Field Study", "Jane Smith")
GIZMOS = pdf("Gizmos of the Rural North", "Rob Roe")


def html(title: str = "The Widget Register", text: str = WORDS) -> bytes:
    return (f"<!DOCTYPE html><html><head><title>{title}</title><style>p {{ color: red }}</style></head><body>"
            f"<p>{text}</p><script>var hidden = 'not read';</script></body></html>").encode()


def project(root: Path, *, paper: bool = True, repo: bool = True, config: str = CONFIG) -> Path:
    """A kit project with a manuscript, its .bib and a talk, and git as the kit's template sets it up, without the lines
    that came with the library."""
    p = minimal_project(root, config)
    write(p / ".gitignore", "paper/\n*.aux\n")
    write(p / "slides" / "talk" / "talk.tex", TALK)
    write(p / "notes" / "lit" / "map.md", "# Literature map\n")
    if paper:
        write(p / "paper" / "main.tex", TEX)
        write(p / "paper" / "refs.bib", BIB)
    if repo:
        init_repo(p)
    return p


def linked(p: Path, name: str = "wt", branch: str | None = None) -> Path:
    """A linked worktree of p, where Claude Code makes them."""
    there = p / ".claude" / "worktrees" / name
    git(p, "worktree", "add", "-q", "-b", branch or name, str(there))
    return there


def put(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def run(p: Path, *args) -> int:
    return sources.main([str(args[0]), *map(str, args[1:]), "--project", str(p)])


def check_out(p: Path, *keys) -> str:
    """What `check` prints."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        run(p, "check", *keys)
    return out.getvalue()


def all_rows(p: Path) -> list[dict]:
    path = p / "notes" / "lit" / "sources.csv"
    if not path.is_file():
        return []
    found = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))
    assert all(tuple(r) == COLUMNS for r in found)
    return found


def rows(p: Path) -> dict[str, dict]:
    """The index's rows of files by file name, and the reasons of references without a copy by key; a reason of a lost
    file (origin none) is in reasons()."""
    return {r["file"] or r["key"]: r for r in all_rows(p) if not (r["file"] and r["origin"] == "none")}


def reasons(p: Path) -> list[tuple[str, str, str, str]]:
    """(key, file, sha256, note) of every reason row."""
    return sorted((r["key"], r["file"], r["sha256"], r["note"]) for r in all_rows(p)
                  if not r["file"] or r["origin"] == "none")


def ids(p: Path) -> list[tuple[str, str]]:
    """(file, sha256) of every file's row: one name can have several, of other bytes."""
    return sorted((r["file"], r["sha256"]) for r in all_rows(p) if r["file"] and r["origin"] != "none")


def names(p: Path) -> list[str]:
    """The files of the library's folders, hidden ones aside."""
    lit = p / "notes" / "lit"
    return sorted(f.relative_to(lit).as_posix() for top in ("pdfs", "sources") for f in (lit / top).rglob("*")
                  if f.is_file() and not f.name.startswith("."))


def record(p: Path) -> list[dict]:
    path = Library(p).record_file
    return [json.loads(x) for x in path.read_text().splitlines()] if path.is_file() else []


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stop_at(monkeypatch, owner, name, when=lambda *a, **k: True):
    """`owner.name` raises KeyboardInterrupt, as a Ctrl-C or a crash would, whenever `when` holds; a function that puts
    the real one back."""
    real = getattr(owner, name)

    def stop(*a, **k):
        if when(*a, **k):
            raise KeyboardInterrupt
        return real(*a, **k)
    monkeypatch.setattr(owner, name, stop)
    return lambda: monkeypatch.setattr(owner, name, real)


class Claude:
    """Claude Code's folders for a project, invented: its configuration folder and its temporary root."""

    def __init__(self, root: Path, monkeypatch):
        self.config, self.tmp = root / "claude-config", root / "claude-tmp"
        self.root = self.tmp / f"claude-{os.getuid()}"
        for d in (self.config, self.root):
            d.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(self.config))
        monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(self.tmp))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")

    @staticmethod
    def name(folder: Path) -> str:
        return "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in str(folder.resolve()))

    def scratch(self, p: Path, session: str = "s-1") -> Path:
        out = self.root / self.name(p) / session / "scratchpad"
        out.mkdir(parents=True, exist_ok=True)
        return out

    def results(self, p: Path, session: str = "s-1") -> Path:
        out = self.config / "projects" / self.name(p) / session / "tool-results"
        out.mkdir(parents=True, exist_ok=True)
        return out



def two_reports(tmp_path):
    """a and b each stored a report as sources/report.pdf; b merged a's work: b's index has both rows, of other bytes,
    at one name, and b's file is its own."""
    a = project(tmp_path / "a")
    b = tmp_path / "b"
    subprocess.run(["git", "clone", "-q", str(a), str(b)], check=True)
    shutil.copytree(a / "paper", b / "paper")
    mine_a, mine_b = pdf("The report as a has it"), pdf("The report as b has it")
    assert run(a, "add", put(tmp_path / "ra.pdf", mine_a), "--name", "report", "--title", "a's title",
               "--url", "https://example.org/a-report") == 0
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "a")
    assert run(b, "add", put(tmp_path / "rb.pdf", mine_b), "--name", "report") == 0
    git(b, "add", "-A")
    git(b, "commit", "-q", "-m", "b")
    git(b, "pull", "-q", "--no-rebase", "--no-edit", str(a), "main")
    assert ids(b) == sorted([("sources/report.pdf", sha(mine_a)), ("sources/report.pdf", sha(mine_b))])
    return a, b, mine_a, mine_b
