"""The project's decisions file, read (decisions spec §3.1): the entries of state/DECISIONS.md, which earlier ones each
replaces or changes, what rested on those, and the lines of "The design now" in CLAUDE.md.

The index (decisions_index.py), the commit check (settings_check.py), session start, the release audit and the search
(decisions.py) all read the file through this module, so they agree on which decisions are in effect. Reading never
fails: what is wrong with a file is in its Log's problems.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

DECISIONS = Path("state") / "DECISIONS.md"
RULES = Path("CLAUDE.md")
HEAD = re.compile(r"### (D-\d{3,}) — (.+) \((\d{4}-\d{2}-\d{2})\)\s*")
ENDS_ENTRY = re.compile(r"#{1,3} ")
NUMBER = re.compile(r"(?<![\w-])D-(\d{3,})(?!\d)"
                    r"(?:(?:[-–](?:D-)?|\s?[-–]\s?D-|\s(?:to|through)\s+D-)(\d{3,})(?![\w-]))?")
PART = re.compile(r"\*\*[A-Z][^*]*\*\*")                      # a bold part name at the start of a line
LINK = re.compile(r"\*\*(Replaces|Changes):\*\*\s*(.*)")
# A link in another form: its word in bold, or with a colon, and then a decision or the line's end.
ALMOST_LINK = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:\*\*(?P<bold>Replaces|Changes)\b(?:[\s:*]|\([^)]*\))*"
                         r"(?:D-\d{3,}|$)|(?P<plain>Replaces|Changes):\s*D-\d{3,})")
ALMOST_HEAD = re.compile(r"### \W*D-|#{1,6}\s*\W*D-\d{3,}\b")
RESTED = re.compile(r"\*\*What rested on (?:it|them):?\*\*:?\s*(.*)")
NOT_SET = re.compile(r"\*\*(?:Rejected|What rested on|Replaces|Changes)\b")
MARKER = re.compile(r"(\s*)(?:[-*+]|(?P<number>\d+)[.)])\s+(?:\[[ xX]\]\s+)?(?=\S)")       # a bullet or a number
ITEM = re.compile(r"(?P<what>.+?):\s+\**(?P<word>stays?|changes?|open)\b\**[\s,;.:]*(?P<why>.*)", re.S | re.I)
NONE_FOUND = re.compile(r"none found\b", re.I)
STATUS_LINE = re.compile(r"\*(?:Replaced|Changed) by D-\d{3,}.*\.\*\s*")       # decisions_index.py writes these
CHECKED = re.compile(r"<!-- LINKS CHECKED THROUGH (D-\d{3,}) -->")
DESIGN = re.compile(r"##\s+The design now\s*")
BULLET = re.compile(r"[-*]\s+\*\*(?P<name>[^*]+?):?\*\*:?\s*(?P<fact>.*)", re.S)
MOST_LINES = 10                                                # of "The design now"


@dataclass(frozen=True)
class Item:
    """One thing that rested on a decision: what it is, and whether it stays, changes or is open."""
    what: str
    word: str
    why: str


@dataclass
class Entry:
    """One decision. text: its lines below the heading, without the index's status line. rested: the items of its list,
    or None when it has none."""
    id: str
    title: str
    date: str
    line: int
    text: str = ""
    replaces: list[str] = field(default_factory=list)
    changes: dict[str, str] = field(default_factory=dict)       # the decision -> the part of it that changed
    rested: list[Item] | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def links(self) -> list[str]:
        return [*self.replaces, *self.changes]

    def says(self) -> str:
        """The title and the text without what was rejected and without the list, whose values the decision doesn't
        set."""
        out, skip = [self.title], False
        for line in self.text.split("\n"):
            if PART.match(line):
                skip = NOT_SET.match(line) is not None
            out += [] if skip else [line]
        return "\n".join(out)


@dataclass(frozen=True)
class DesignLine:
    """One line of "The design now": its bold name, its fact, and the decisions it names."""
    name: str
    fact: str
    line: int
    ids: tuple[str, ...]

    @property
    def label(self) -> str:
        """Its name, or the start of its fact when it has none."""
        return self.name or self.fact[:30].strip()


def numbers(text: str) -> list[str]:
    """The decisions a text names, in order, each once; "D-012 to D-014" names three."""
    out: list[str] = []
    for m in NUMBER.finditer(text):
        first, last = m[1], m[2]
        span = range(int(first), int(last) + 1) if last and len(last) == len(first) and int(last) > int(first) \
            else [int(first)]
        out += [f"D-{n:0{len(first)}d}" for n in span]
    return list(dict.fromkeys(out))


def rank(number: str) -> int:
    return int(number.removeprefix("D-"))


class Log:
    """The decisions of one text of the file, in its order."""

    def __init__(self, text: str):
        self.entries: dict[str, Entry] = {}
        self.problems: list[str] = []
        self.checked: str | None = m[1] if (m := CHECKED.search(text)) else None
        self._read(text.removeprefix("﻿").split("\n"))
        self.by: dict[str, list[tuple[str, str, str]]] = {}      # a decision -> (who, "replaced"|"changed", the part)
        for e in self.entries.values():
            for old in e.replaces:
                self.by.setdefault(old, []).append((e.id, "replaced", ""))
            for old, part in e.changes.items():
                self.by.setdefault(old, []).append((e.id, "changed", part))
        for e in self.entries.values():
            self.problems += [f"{DECISIONS}:{e.line}: {e.id}: {p}" for p in e.problems + self._wrong_links(e)]
        self.problems += self._cycles()

    def _read(self, lines: list[str]) -> None:
        entry, body = None, []

        def close():
            if entry is not None:
                _fill(entry, body)
        for n, raw in enumerate(lines, 1):
            line = raw.rstrip("\r")
            if ENDS_ENTRY.match(line) or ALMOST_HEAD.match(line):
                close()
                entry, body = None, []
                if ALMOST_HEAD.match(line):
                    m = HEAD.fullmatch(line)
                    if not m:
                        self.problems.append(f"{DECISIONS}:{n}: heading must be '### D-NNN — Title (YYYY-MM-DD)': "
                                             f"{line[:60]}")
                    elif m[1] in self.entries:
                        self.problems.append(f"{DECISIONS}:{n}: duplicate decision id {m[1]}")
                    else:
                        entry = self.entries[m[1]] = Entry(m[1], m[2], m[3], n)
            elif entry is not None and not (not body and STATUS_LINE.fullmatch(line)):
                body.append(line)
        close()

    def _wrong_links(self, e: Entry) -> list[str]:
        out = []
        for old in e.links:
            if old == e.id:
                out.append("replaces or changes itself")
            elif old not in self.entries:
                out.append(f"links to {old}, which this file doesn't have")
        both = set(e.replaces) & set(e.changes)
        return out + [f"both replaces and changes {old}" for old in sorted(both)]

    def _cycles(self) -> list[str]:
        """The entries whose links lead back to them: what is left after taking away, again and again, those that link
        to none left and those that none left links to."""
        left = {e.id: {old for old in e.links if old in self.entries and old != e.id} for e in self.entries.values()}
        while done := [i for i, olds in left.items() if not olds or not any(i in o for o in left.values())]:
            left = {i: olds - set(done) for i, olds in left.items() if i not in done}
        return [f"{DECISIONS}: the links of {', '.join(left)} lead back to where they start"] if left else []

    def replaced(self, number: str) -> bool:
        return any(how == "replaced" for _, how, _ in self.by.get(number, []))

    def in_effect(self) -> list[Entry]:
        return [e for e in self.entries.values() if not self.replaced(e.id)]

    def successors(self, number: str) -> list[str]:
        """The decisions in effect that a replaced one led to."""
        out, seen, todo = [], set(), [number]
        while todo:
            now = todo.pop(0)
            if now in seen:
                continue
            seen.add(now)
            after = [who for who, how, _ in self.by.get(now, []) if how == "replaced"]
            todo += after
            if not after and now != number:
                out.append(now)
        return out

    def status(self, number: str, parts: bool = False) -> str:
        """"replaced by D-020" or "changed by D-021", "" for a decision that stands as written; parts: with what each
        change was."""
        links = self.by.get(number, [])
        how = "replaced" if self.replaced(number) else "changed"
        said = []
        for who, kind, part in links:
            if kind == how:
                again = [w for w, k, _ in self.by.get(who, []) if k == "replaced"]
                notes = [part] if parts and part else []
                notes += [f"itself replaced by {', '.join(again)}"] if again else []
                said.append(who + (f" ({'; '.join(notes)})" if notes else ""))
        return f"{how} by {', '.join(said)}" if said else ""


def _fill(entry: Entry, body: list[str]) -> None:
    """Read an entry's links and its list from its lines."""
    entry.text = "\n".join(body).strip("\n")
    i = 0
    while i < len(body):
        if m := LINK.match(body[i]):
            said, i = _until(body, i, m[2], blank=True)
            _links(entry, m[1], " ".join(said))
        elif m := RESTED.match(body[i]):
            said, i = _until(body, i, m[1], blank=False)
            _rested(entry, said[1:])
        else:
            if m := ALMOST_LINK.match(body[i]):
                word = m["bold"] or m["plain"]
                entry.problems.append(f"write the link as **{word}:** at the start of its line, then the decisions: "
                                      f"{body[i].strip()[:60]}")
            i += 1


def _until(body: list[str], i: int, first: str, blank: bool) -> tuple[list[str], int]:
    """A part's lines from line i, up to the next part (or the next blank line), and the index past them."""
    out, i = [first], i + 1
    while i < len(body) and not PART.match(body[i]) and (body[i].strip() or not blank):
        out.append(body[i])
        i += 1
    return out, i


def _links(entry: Entry, kind: str, said: str) -> None:
    """`D-012 (which months count), D-015 (the cutoff)`: the decisions outside brackets, each with the brackets right
    after it."""
    outside, notes, depth, start = [], {}, 0, 0
    for k, c in enumerate(said):                                   # notes: where the brackets open -> their text
        if c == "(":
            if depth == 0:
                start = k
            depth += 1
        elif c == ")" and depth:
            depth -= 1
            if depth == 0:
                notes[start] = said[start + 1:k].strip()
        outside.append(c if depth == 0 and c != ")" else "\0")
    plain = "".join(outside)
    found = list(NUMBER.finditer(plain))
    if not found:
        entry.problems.append(f"{kind} names no decision")
    for m in found:
        at = m.end() + len(plain[m.end():]) - len(plain[m.end():].lstrip(" "))
        note = notes.get(at, "")
        for old in numbers(m.group()):
            if kind == "Replaces":
                entry.replaces += [old] if old not in entry.replaces else []
            else:
                entry.changes[old] = note
                if not note:
                    entry.problems.append(f"Changes {old} without saying what changed: write it in brackets after "
                                          f"{old}, or use Replaces")


def _rested(entry: Entry, lines: list[str]) -> None:
    items: list[str] = []
    indent, numbered = 0, False
    for line in lines:
        m = MARKER.match(line.replace("**", ""))
        if m and items and m["number"] and not numbered:
            m = None                               # a wrapped line that starts with "2018. "
        inner = m is not None and items and len(m[1]) > indent
        if inner and not ITEM.match(items[-1]):
            items.pop()                            # a heading of the items below it
        elif inner:
            m = None                               # a remark below an item
        if m:
            indent, numbered = len(m[1]), m["number"] is not None
            items.append(line.replace("**", "")[m.end():])
        elif items and line.strip():
            items[-1] += " " + line.replace("**", "").strip()
    entry.rested = []
    for item in items:
        if NONE_FOUND.match(item):
            continue
        m = ITEM.match(item)
        if m:
            word = {"stay": "stays", "change": "changes"}.get(m["word"].lower(), m["word"].lower())
            entry.rested.append(Item(m["what"].strip(), word, m["why"].strip()))
        else:
            entry.problems.append(f"an item of What rested on it isn't \"<what>: stays, changes or open, <why>\": "
                                  f"{item[:60].strip()}")


def design(text: str) -> list[DesignLine] | None:
    """The lines of "The design now" in a project's CLAUDE.md, or None when it has no such section."""
    lines, out, inside, seen = text.removeprefix("﻿").split("\n"), [], False, False
    bullets: list[tuple[int, str]] = []
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip("\r")
        if re.match(r"#{1,2} ", line):
            inside = DESIGN.fullmatch(line) is not None
            seen = seen or inside
        elif inside and re.match(r"[-*]\s", line):
            bullets.append((n, line))
        elif inside and bullets and line.startswith(" ") and line.strip():
            bullets[-1] = bullets[-1][0], bullets[-1][1] + " " + line.strip()
    for n, bullet in bullets:
        m = BULLET.match(bullet)
        name, fact = (m["name"].strip(), m["fact"].strip()) if m else ("", bullet[2:].strip())
        out.append(DesignLine(name, fact, n, tuple(numbers(fact))))
    return out if seen else None


def design_problems(lines: list[DesignLine] | None, log: Log) -> list[str]:
    """What is wrong with "The design now", one line each."""
    if lines is None:
        return []
    out = [f"{RULES}: The design now has {len(lines)} lines; keep at most {MOST_LINES}"] if len(lines) > MOST_LINES \
        else []
    for d in lines:
        what = f"{RULES}:{d.line}: the design line \"{d.label}\""
        if not d.name:
            out.append(f"{what} has no bold name")
        if not d.ids:
            out.append(f"{what} names no decision")
        for number in d.ids:
            if number not in log.entries:
                out.append(f"{what} names {number}, which {DECISIONS} doesn't have")
            elif log.replaced(number):
                out.append(f"{what} names {number}, {log.status(number)}")
    return out


def read(project: Path) -> Log:
    """The log of the project's file as it is on disk; an empty one when there is no file."""
    path = project / DECISIONS
    return Log(path.read_text(encoding="utf-8", errors="replace") if path.is_file() else "")
