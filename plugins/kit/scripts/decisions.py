#!/usr/bin/env python3
"""The project's decisions, searched and checked (decisions spec §3).

  decisions.py find WORD ... [--all]    the decisions in effect and the settings that have every word
  decisions.py rests D-NNN ...          what names a decision: settings, decisions, design lines, code, claims
  decisions.py open                     what waits for the user: proposed settings, changes still to apply, open items
  decisions.py check                    wrong links, and what still names a replaced decision

A replaced decision is left out of `find`, which says how many match; --all shows them. `rests` reads the files on disk
and the last commit, so what an edit has just changed is listed too.
Exit: 0 ok, 1 nothing found (find) or a problem (check), 2 error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_log  # noqa: E402
import kit_params  # noqa: E402
import settings_check  # noqa: E402
from code_scan import code_files, library_folders, lines_of  # noqa: E402
from decision_log import DECISIONS, RULES, Entry, Log  # noqa: E402
from kitlib import KitError, find_project, load_config  # noqa: E402

LEDGER = Path("state") / "CLAIMS_LEDGER.md"
MOST = 12                            # matches shown with their text
START = 240                          # characters of a decision's text that `find` shows
LONG = 120                           # characters of a setting's comment or a line of code
DECIDED = re.compile(r"\*\*Decision\b[^*]*\*\*[^\S\n]*:?\s*")
FEW = 4                              # letters: a shorter word of a title isn't suggested for a search
COMMON = {"with", "from", "that", "this", "than", "then", "into", "only", "each", "when", "which", "what", "their",
          "after", "before", "over", "under", "between", "also", "both", "does", "have", "uses", "used", "stays"}


def cut(text: str, most: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " ..."


def matches(words: list[str], *texts: str) -> bool:
    """Whether every word starts a word of the texts, in any case; a name's parts at _ are words too."""
    said = "\n".join(texts).replace("_", " ").lower()
    return all(re.search(rf"(?<![^\W_]){re.escape(w)}", said) for w in words)


def start_of(e: Entry) -> str:
    """What an entry decided: the start of its Decision part, or of its text."""
    m = DECIDED.search(e.text)
    return cut(re.split(r"\n\s*\n|\n\*\*", e.text[m.end():] if m else e.text)[0], START)


def heading(e: Entry, log: Log) -> str:
    status = log.status(e.id, parts=True)
    return f"{e.id} ({e.date}): {e.title}" + (f" [{status}]" if status else "")


def shown(s: settings_check.Setting) -> str:
    return f"{s.name}: {s.value!r}  # {cut(s.about, LONG)} (line {s.line})"


def find(project: Path, words: list[str], everything: bool) -> int:
    log = decision_log.read(project)
    path = project / settings_check.PARAMS
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    entries = kit_params.read_text(text, settings_check.PARAMS)[0] if kit_params.kits(text) else {}
    marks = settings_check.settings(text, frozenset())
    words = [w.lower() for given in words for w in re.split(r"[\s_]+", given) if w]
    hits = [e for e in log.entries.values() if matches(words, e.id, e.title, e.text)]
    named = {n: (v, line, about) for n, (v, line, about) in entries.items() if matches(words, n, str(v), about)}
    for s in (marks[n] for n in named if n in marks):               # the decision behind a setting that matches
        hits += [log.entries[d] for d in s.decisions if d in log.entries and log.entries[d] not in hits]
    old = [e for e in hits if log.replaced(e.id)]
    now = [e for e in hits if everything or not log.replaced(e.id)]
    if log.entries and log.checked is None:
        print("Nobody has checked this project's older decisions for ones that a later one replaced, so one below may "
              "be out of date (/kit:checkpoint, \"Older decisions\").\n")
    for e in now:
        print(heading(e, log))
        if len(now) <= MOST:
            print(f"    {start_of(e)}")
            if names := [n for n, (_, _, about) in entries.items() if e.id in decision_log.numbers(about)]:
                print(f"    settings that name it: {', '.join(names)}")
    if named:
        print(("\n" if now else "") + f"Settings in {settings_check.PARAMS}:")
        for n, (v, line, about) in named.items():
            print(f"    {n}: {v!r}  # {cut(about, LONG)} (line {line})")
    if old and not everything:
        print(f"\nReplaced and left out (--all shows them): {', '.join(e.id for e in old)}")
    if not hits and not named:
        print(f"no decision and no setting has all of: {' '.join(words)}")
        return 1
    return 0


def committed(project: Path) -> tuple:
    """The settings, the decisions and the design lines of the last commit."""
    folders = settings_check.top_folders(project)
    return (settings_check.settings(settings_check.show(project, f"HEAD:{settings_check.PARAMS}"), folders),
            Log(settings_check.show(project, f"HEAD:{DECISIONS.as_posix()}") or ""),
            decision_log.design(settings_check.show(project, f"HEAD:{RULES}") or ""))


def rests(project: Path, numbers: list[str]) -> int:
    cfg = load_config(project)
    disk, last = settings_check.now(project), committed(project)
    log = disk[1]
    code = code_files(project, cfg, library_folders(project, cfg))[0]
    for rel in (kit_params.EXPLORE,):
        code += [rel.as_posix()] if (project / rel).is_file() else []
    for number in numbers:
        if number not in log.entries:
            raise KitError(f"{DECISIONS} has no {number}")
        e = log.entries[number]
        a, b = (settings_check.naming(number, *files) for files in (disk, last))
        print(f"What names {heading(e, log)}\n")
        had = {**last[0], **disk[0]}
        lines = {n: f"setting {shown(had[n])}" for n in (*a.settings, *b.settings)}
        lines |= {d: heading((log if d in log.entries else last[1]).entries[d], log)
                  for d in (*a.decisions, *b.decisions)}
        facts = {d.label: d for d in (*(last[2] or []), *(disk[2] or []))}
        lines |= {f"design line {n}": f"design line {n}: {facts[n].fact}" for n in (*a.design, *b.design)}
        print("These go in the new decision's list, each with stays, changes or open:")
        print("\n".join(f"- {line}" for line in lines.values()) or "- none")
        where = named_in(project, code, number)
        print("\nLines of code that name it:")
        print("\n".join(f"- {rel}: {', '.join(f'line {n}' for n in ns)}" for rel, ns in where.items()) or "- none")
        if claims := named_in(project, [LEDGER.as_posix()], number):
            print(f"\nClaims in {LEDGER} that name it: " + ", ".join(f"line {n}" for n in next(iter(claims.values()))))
        words = [w for w in dict.fromkeys(re.findall(r"[^\W\d_]+", e.title.lower()))
                 if len(w) >= FEW and w not in COMMON]
        print("\nA setting, a decision or an analysis can rest on it without naming it. Search the settings, the "
              f"decisions, the code and the paper for it too, for example for: {', '.join([*words, *a.settings])}\n")
    return 0


def named_in(project: Path, files: list[str], number: str) -> dict[str, list[int]]:
    out = {}
    for rel in files:
        path = project / rel
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if "D-" in text and (ns := [n for n, line in enumerate(lines_of(text), 1)
                                        if number in decision_log.numbers(line)]):
                out[rel] = ns
    return out


def waiting(project: Path) -> int:
    w = settings_check.waiting(*settings_check.now(project))
    if not w:
        print("nothing waits for the user")
        return 0
    if w.proposed:
        print("Proposed settings, which the user hasn't approved:")
        print("\n".join(f"- {shown(s)}" for s in w.proposed))
    if w.to_apply:
        print("Changes a decision makes that aren't applied yet:")
        print("\n".join(f"- {what}: {why}" for what, why in w.to_apply))
    if w.open:
        print("Open: the user hasn't said whether these stay or change:")
        print("\n".join(f"- {number}: {i.what}: {i.why}" for number, i in w.open))
    return 0


def check(project: Path) -> int:
    found, log, lines = settings_check.now(project)
    out = [*log.problems, *decision_log.design_problems(lines, log)]
    out += [f"{settings_check.PARAMS}:{found[what.split()[1]].line}: {what} {why}"
            for what, why in settings_check.waiting(found, log, None).to_apply if what.startswith("setting ")]
    out += [f"{settings_check.PARAMS}:{s.line}: setting {s.name} names {d}, which {DECISIONS} doesn't have"
            for s in found.values() for d in s.decisions if d not in log.entries]
    cfg = load_config(project)
    old = [e.id for e in log.entries.values() if log.replaced(e.id)]
    code = code_files(project, cfg, library_folders(project, cfg))[0]
    notes = [f"{rel}:{n}: names {number}, {log.status(number)}" for number in old
             for rel, ns in named_in(project, code, number).items() for n in ns]
    print("\n".join(out) or "decisions: no problem found")
    if notes:
        print("\nComments in code that name a replaced decision; look at each:\n" + "\n".join(notes))
    if log.entries and log.checked is None:
        print("\nThe older decisions haven't been checked for ones that a later one replaced (/kit:checkpoint, "
              "\"Older decisions\").")
    return 1 if out else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", type=Path, default=Path.cwd())
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find", help="the decisions in effect and the settings that have every word")
    f.add_argument("words", nargs="+")
    f.add_argument("--all", action="store_true", help="show the replaced decisions too")
    r = sub.add_parser("rests", help="what names a decision")
    r.add_argument("numbers", nargs="+", metavar="D-NNN")
    sub.add_parser("open", help="what waits for the user")
    sub.add_parser("check", help="wrong links, and what still names a replaced decision")
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        if not (project / DECISIONS).is_file():
            raise KitError(f"{project / DECISIONS}: file not found")
        return find(project, a.words, a.all) if a.cmd == "find" else rests(project, a.numbers) if a.cmd == "rests" \
            else waiting(project) if a.cmd == "open" else check(project)
    except KitError as e:
        print(f"decisions: ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
