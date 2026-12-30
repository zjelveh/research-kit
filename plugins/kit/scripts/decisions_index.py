#!/usr/bin/env python3
"""Regenerate the one-line-per-decision index in state/DECISIONS.md (spec §5.1), with each decision's status (decisions
spec §3.1): in the index, and in a line below the heading of a decision that a later one replaces or changes.

Exit: 0 ok (or index current with --check), 1 index stale (--check), 2 error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_log  # noqa: E402
from kitlib import KitError, atomic_write  # noqa: E402

BEGIN, END = "<!-- BEGIN INDEX -->", "<!-- END INDEX -->"


def build(text: str, path: Path) -> str:
    lines = text.split("\n")
    if lines.count(BEGIN) != 1 or lines.count(END) != 1 or lines.index(END) < lines.index(BEGIN):
        raise KitError(f"{path}: needs exactly one '{BEGIN}' followed by one '{END}'")
    log = decision_log.Log(text)
    if log.problems:
        raise KitError("\n  ".join(p.replace(str(decision_log.DECISIONS), str(path), 1) for p in log.problems))
    entries = []
    for e in log.entries.values():
        status = log.status(e.id)
        entries.append(f"- {e.id} ({e.date}): {e.title}" + (f" [{status}]" if status else ""))
    out, below = [], None                          # below: the heading's decision, on the line after it
    for line in lines:
        if below and decision_log.STATUS_LINE.fullmatch(line):
            continue
        out.append(line)
        m = decision_log.HEAD.fullmatch(line)
        below = m[1] if m else None
        if below and (status := log.status(below, parts=True)):
            out.append(f"*{status[0].upper()}{status[1:]}.*")
    b, e = out.index(BEGIN), out.index(END)
    return "\n".join(out[:b + 1] + entries + out[e:])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", type=Path, default=Path.cwd())
    ap.add_argument("--check", action="store_true", help="exit 1 if the index is stale; write nothing")
    a = ap.parse_args(argv)
    path = a.project / "state" / "DECISIONS.md"
    try:
        if not path.is_file():
            raise KitError(f"{path}: file not found")
        old = path.read_text(encoding="utf-8")
        new = build(old, path)
    except KitError as e:
        print(f"decisions_index: ERROR: {e}", file=sys.stderr)
        return 2
    if a.check:
        print("index current" if new == old else "index STALE: run decisions_index.py")
        return 0 if new == old else 1
    atomic_write(path, new)
    print("index written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
