"""References in a comment that a replicator can't follow: decision numbers, files a replication package leaves out,
and sections of a spec or a plan.

The commit check (code_rules.py), the release audit and the package's build (release_comments.py) all use this module,
so they agree on what a reference is. In a project's code a reference goes in round brackets after the reason, on one
line: "the later start dates (D-012)". The build leaves such brackets out, so the comment must make sense without them.

A Reader reads one line of a comment or a docstring at a time.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from code_scan import ARCHIVE_DIRS

MARKS = ("D-", "CLM-")                                  # the kit's decisions and claims; a project adds its own marks
FOLDERS = ("docs", "notes", "state")                     # a package leaves these folders out, at any depth
QUICK = ("explore", "scratch")                           # and the folders whose names start with these
FILES = ("claude.md", "agents.md", "current_state.md", "decisions.md", "claims_ledger.md")   # the kit's working files
QUICK_VALUES = "params.yml"                              # but the kit's parameter reader names explore's own values
NUMBERED = r"\d+(?:\.\d+)*"
SECTION = rf"(?:§+\s*{NUMBERED}|\bsections?\s+{NUMBERED}|\btask\s+\d+)"
PATH = re.compile(r"(?<![\w/.:~@*{}<>-])(?P<path>(?:\.{1,2}/|/)?(?:(?:[\w.*{}<>-]+/)+[\w.*{}<>-]*|[\w-]+\.md\b))"
                  rf"(?:,?\s*(?i:{SECTION}))?")
PLAN = re.compile(rf"(?<![Aa]nalysis )\b(?:(?:[Ss]pec|[Pp]lan|[Mm]emo)\s+(?:§+\s*{NUMBERED}|[Tt]ask\s+\d+)|"
                  rf"[Ss]pec\s+sections?\s+{NUMBERED})")
WEB = re.compile(r"\b[a-z][a-z+.-]{0,20}://\S+|"
                 r"(?<![\w/.@-])(?:www\.|(?:[\w-]+\.)+(?:gov|org|com|edu|net|io)/)\S*", re.I)
NO_NOTE = re.compile(r"\b(?:Section|Schedule|Form|Table|Column|Part)s?\s$")                # "Section D-101"
EXTENSION = re.compile(r"\.(?:[rR]|[A-Za-z]\w{1,4})$")
WRITTEN = re.compile(r"\.(?:r|py|md|rmd|qmd|sh|do|jl|sql|stan|ipynb)$", re.I)      # code and notes, which aren't data
JOINED = re.compile(r"\b(?:and|or|to|see|per|as in|in|from|by|under|decisions?|also)\b|[\s,;/&–-]+", re.I)
# The words that may come before "spec §3": "the weather", but not "unlike the", which says something of its own.
BEFORE_PLAN = re.compile(
    r"(?:^|(?<=[,;]))\s*(?:(?:see|per|as\s+in|in|from|by|under)\s+)?(?:the\s+)?(?:(?!(?:not?|without|unlike|except|"
    r"exclud\w+|contradict\w+|replac\w+|overrid\w+|violat\w+|ignor\w+|reject\w+|chang\w+|amend\w+|before|after|"
    r"against|beyond|despite|drops?|but)\b)[A-Za-z][A-Za-z'-]*\s+)?$", re.I)
# Words that need what follows them, so a sentence can't lose the brackets right after one.
NEEDS_MORE = re.compile(
    r"\b(?:a|an|the|see|per|by|in|on|at|of|to|for|from|with|without|under|over|into|as|than|like|unlike|via|until|"
    r"since|because|between|among|against|except|besides|despite|during|before|after|within|about|and|or|nor|not|but|"
    r"that|which|what|who|where|when|whether|if|though|how|is|are|was|were|be|follows?|following|matches|cites?|"
    r"implements?|applies|contradicts|replaces|supersedes|says|gives|sets|needs|requires|means|equals)$", re.I)
# The same for these when they come first or more words follow: "the file the paper uses (D-125)" can lose them.
NEEDS_MORE_AMID = re.compile(r"\b(?:uses?|using|overrides?|excludes?|drops?|keeps?|takes?|reads?)$", re.I)
AFTER = re.compile(r"[\s.,;:!?)\]\"'*]|$")                 # what may come right after such brackets
MORE = re.compile(r"\s+\w")
ENDS = 40                                                  # literal: how much of what is said its last word is found in


@dataclass(frozen=True)
class Reference:
    """One reference in a line: where it starts and ends, and its text."""
    start: int
    end: int
    text: str


class Reader:
    """marks: a project's own marks for its numbered notes, beside D-. absent: whether a path or a file name in a
    comment fits only files the package leaves out; without it, the kit's working folders and files count."""

    def __init__(self, marks: tuple[str, ...] | list[str] = (), absent: Callable[[str], bool] | None = None):
        kits, own = ("|".join(map(re.escape, m)) for m in (MARKS, marks))
        first = rf"(?:{kits})(?P<kits>\d{{3}})(?!\d)" + (rf"|(?:{own})(?P<own>\d+)" if own else "(?P<own>(?!))?")
        self.number = re.compile(
            rf"(?<![\w-])(?P<first>{first})"
            rf"(?:\s?[-–]\s?(?P<mark>{kits}{'|' + own if own else ''})?(?P<last>\d+)(?!\w)|-[A-Z]\d*(?![\w-]))?"
            r"(?:\s?\(\d{1,2}\)|\s[A-Z](?=[\s,;:.)]|$))?(?!\w)")
        self.absent = absent

    def references(self, text: str) -> list[Reference]:
        """The references in a line, in order. A web address has none."""
        text = WEB.sub(lambda m: " " * len(m.group()), text)
        found = [Reference(*m.span(), m.group()) for m in PLAN.finditer(text)] + self._numbers(text)
        for m in PATH.finditer(text):
            start, stop = _unmarked(text, m.start(), m.end("path"))
            section = m.end() > m.end("path") and "." not in text[stop:m.end("path")]      # none after a full stop
            end = m.end() if section else stop
            if self._left_out(text[start:stop]):
                found.append(Reference(start, end, text[start:end]))
        out: list[Reference] = []
        for r in sorted(found, key=lambda r: (r.start, -r.end)):
            if not out or r.start >= out[-1].end:
                out.append(r)
        return out

    def _numbers(self, text: str) -> list[Reference]:
        """The numbers of decisions and other notes, a range ("D-012 to 015" with a dash) as one."""
        out = []
        for m in self.number.finditer(text):
            first, last, end = m["kits"] or m["own"], m["last"], m.end()
            if last and not (len(last) == len(first) and int(last) > int(first)):
                if not m["mark"] and text[m.end("first")] == "-":
                    continue                               # another kind of number: D-123-45
                end = m.end("first")
            if not NO_NOTE.search(text[max(0, m.start() - ENDS):m.start()]):
                out.append(Reference(m.start(), end, text[m.start():end]))
        return out

    def numbers(self, text: str) -> list[Reference]:
        """The references of a line that aren't files: decision numbers and sections of a spec or a plan."""
        return [r for r in self.references(text) if self.number.match(r.text) or PLAN.match(r.text)]

    def _left_out(self, token: str) -> bool:
        parts = [p for p in token.lower().split("/") if p not in ("", ".", "..")]
        if not parts:
            return False
        if parts[-1] in FILES or parts[0] == ".claude":
            return True
        if parts[-1] == QUICK_VALUES:
            return False
        slash = token.endswith("/")
        folders, ends = parts if slash else parts[:-1], slash or bool(EXTENSION.search(token))
        working = [f in FOLDERS or f in ARCHIVE_DIRS for f in folders]
        if ends and (any(f.startswith(QUICK) for f in folders) or working[:1] == [True]) \
                or parts[0] in ("docs", "notes") and len(parts) > 2 \
                or any(working) and WRITTEN.search(token):         # data/state/counts.csv is data
            return True
        return self.absent is not None and self.absent(token)

    def brackets(self, text: str) -> list[tuple[int, int]]:
        """The round brackets of a line that contain only references and come after the reason, where the sentence
        doesn't need them. None when the line without them would have another reference than those outside them: "the
        spec (D-012) section 5"."""
        refs = self.references(text)
        out: list[tuple[int, int]] = []
        for start, end in _pairs(text) if refs else []:
            inside = [r for r in refs if start < r.start and r.end < end]
            if inside and not (out and end <= out[-1][1]) and _only(text, start, end, inside) \
                    and _after_the_reason(text, start, end) and AFTER.match(text, end):
                out.append((start, end))
        stay = [r.text for r in refs if not any(a <= r.start and r.end <= b for a, b in out)]
        return out if not out or [r.text for r in self.references(_cut(text, out))] == stay else []

    def problems(self, text: str) -> list[str]:
        """The references of a line that aren't in such brackets, so that the build can't leave them out."""
        refs = self.references(text)
        spans = self.brackets(text) if refs else []
        return [r.text for r in refs if not any(a <= r.start and r.end <= b for a, b in spans)]

    def without(self, text: str) -> str:
        """The line without its brackets of references, and without the space before each."""
        return _cut(text, self.brackets(text))

    def rest(self, text: str) -> str:
        """The line with each reference blanked, for a rule that reads its other words."""
        for r in reversed(self.references(text)):
            text = text[:r.start] + " " * (r.end - r.start) + text[r.end:]
        return text


def word_brackets(text: str, words: tuple[str, ...]) -> list[tuple[int, int, str]]:
    """The round brackets of a line that contain one of these words alone, after a word and a space, each with its word:
    the marks of a setting (settings_check.py). The comment was whole without them, whatever word is before them."""
    return [(a, b, text[a + 1:b - 1]) for a, b in _pairs(text) if text[a + 1:b - 1] in words
            and text[:a].endswith((" ", "\t")) and re.search(r"\w", text[:a]) and AFTER.match(text, b)]


def without_words(text: str, words: tuple[str, ...]) -> str:
    """The line without those brackets, and without the space before each."""
    return _cut(text, [(a, b) for a, b, _ in word_brackets(text, words)])


def _cut(text: str, spans: list[tuple[int, int]]) -> str:
    out, at = [], 0
    for start, end in spans:
        out.append(text[at:start].rstrip(" \t"))
        at = end
    return "".join([*out, text[at:]])


def _unmarked(text: str, start: int, end: int) -> tuple[int, int]:
    """A path's place without the full stop after it and the marks of Markdown around it."""
    while end > start and text[end - 1] in ".*}>":
        end -= 1
    while start < end and text[start] in "*{<":
        start += 1
    return (start + 1, end - 1) if end - start > 2 and text[start] == text[end - 1] == "_" else (start, end)


def _after_the_reason(text: str, start: int, end: int) -> bool:
    """Whether the brackets come after a space and a word that can end what is said. Without them, the last character
    must not join the one after them: a quote before a docstring's closing quotes, or a backslash."""
    at = start
    while at and text[at - 1] in " \t":
        at -= 1
    first = re.search(r"\w", text)
    if at == start or first is None or first.start() >= at:
        return False
    said = text[max(0, at - ENDS):at]
    if said[-1] == "\\" or said[-1] in "'\"" and text[end:end + 1] == said[-1]:
        return False
    if re.search(r"[.!?:;,(–—-]$", said) or NEEDS_MORE.search(said):
        return False
    m = NEEDS_MORE_AMID.search(said)
    return not (m and (MORE.match(text, end) or at - len(m.group()) <= first.start()))


def _only(text: str, start: int, end: int, inside: list[Reference]) -> bool:
    """Whether the brackets contain nothing but the references and the words that join them."""
    at, rest = start + 1, []
    for r in inside:
        before = text[at:r.start]
        rest.append(BEFORE_PLAN.sub("", before) if PLAN.match(r.text) else before)
        at = r.end
    return not JOINED.sub("", " ".join([*rest, text[at:end - 1]]))


def _pairs(text: str) -> list[tuple[int, int]]:
    """Each pair of round brackets that closes in the line, as (start, end), outer pairs first."""
    out, stack = [], []
    for i, c in enumerate(text):
        if c == "(":
            stack.append(i)
        elif c == ")" and stack:
            out.append((stack.pop(), i + 1))
    return sorted(out)
