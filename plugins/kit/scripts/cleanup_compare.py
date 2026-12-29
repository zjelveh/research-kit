"""Compares two versions of a result for cleanup.py rerun (cleanup spec §3.4): whether two files are the same, the same
but for comments, the same numbers in another layout, or different, and where."""
from __future__ import annotations

import difflib
import filecmp
import gzip
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lint_tables  # noqa: E402

SAME, COMMENTS, LAYOUT, DIFFERENT = ("the same", "the same but for comments", "the same numbers in another layout",
                                     "DIFFERENT")
NEW, LOST = "NEW", "NO LONGER WRITTEN"
SHOWN = 5                                                       # literal: differences shown for a file
WIDE = 160                                                      # literal: characters shown of a line
# What a PDF writer adds that says when the file was made.
PDF_DATES = re.compile(rb"/(?:CreationDate|ModDate)\s*\((?:\\.|[^\\)])*\)|/ID\s*\[[^\]]*\]|"
                       rb"<(?:xmp|xap):(?:CreateDate|ModifyDate|MetadataDate)>[^<]*<")
MACRO_SOURCE = re.compile(r"(\\newcommand\{\\[A-Za-z]+\}\{.*\})% src=.*")
DEFINED = re.compile(r"\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand)\*?\s*(?:\{\s*\\([A-Za-z@]+)\s*\}|"
                     r"\\([A-Za-z@]+))|\\def\s*\\([A-Za-z@]+)")
# siunitx's settings: in a number's command, in a table's column, and for the whole file. Those in PLACED only place a
# number; the others can change the digits it prints.
SIUNITX = re.compile(r"\\(?:num|tablenum|SI|qty|sisetup)(?![A-Za-z])\s*|(?<!\\)S\s*(?=\[[^\]]*=)")
LETTERS = 0x4E00                                                # literal: the first of 20,000 letters no table spec has
PLACED = re.compile(r"(?:table|detect|input|group|text|number-font|color|mode|reset|propagate)\b.*")
# Commands that change how a cell looks and not what it says; those in ARGS come with arguments that aren't text.
STYLE = re.compile(r"\\(?:textbf|textit|emph|text|textrm|textsf|textsc|textnormal|mathbf|mathrm|mathit|mathsf|bm|"
                   r"boldsymbol|bfseries|itshape|small|footnotesize|scriptsize|tiny|normalsize|large|centering|"
                   r"raggedright|raggedleft|num|tablenum|sym|ensuremath|mbox|makecell|shortstack|left|right|"
                   r"quad|qquad|,|;|:|!| )(?![A-Za-z])(?:\[[^\]]*\])?|~|\\[()]|\$")
ARGS = {"multicolumn": 2, "multirow": 2, "cellcolor": 1, "rowcolor": 1, "textcolor": 1, "color": 1, "rule": 2,
        "hspace": 1, "vspace": 1, "phantom": 1, "hphantom": 1, "vphantom": 1, "label": 1, "ref": 1, "cref": 1}
WITH_ARGS = re.compile(rf"\\({'|'.join(ARGS)})(?![A-Za-z])\*?")
RULES = re.compile(r"\\(?:hline|toprule|midrule|bottomrule|cmidrule|cline|addlinespace|noalign|specialrule|hdashline)"
                   r"(?![A-Za-z])\*?(?:\([^)]*\))?(?:\[[^\]]*\])?(?:\{[^{}]*\})*")
NUMBER = re.compile(r"(?<![\w.\\])(?:(?<!-)-)?\d(?:[\d,]*\d)?(?:\.\d+)?(?!\d|\.\d|\\[a-z]*(?:width|height|skip)|"
                    r"(?:pt|em|ex|cm|mm|in|bp)\b)")


@dataclass
class Verdict:
    kind: str
    detail: list[str] = field(default_factory=list)


def judge(rel: str, old: Path, new: Path) -> Verdict:
    """How the new version of a result compares with the old one."""
    if old.is_symlink() or new.is_symlink():
        if old.is_symlink() and new.is_symlink() and old.readlink() == new.readlink():
            return Verdict(SAME)
        if not (old.is_file() and new.is_file()):
            return Verdict(DIFFERENT, ["one of the two is a link to a file that isn't there"])
    if filecmp.cmp(old, new, shallow=False):
        return Verdict(SAME)
    a, b = old.read_bytes(), new.read_bytes()
    name = rel.lower()
    if name.endswith(".pdf"):
        same = PDF_DATES.sub(b"", a) == PDF_DATES.sub(b"", b)
        return Verdict(SAME) if same else Verdict(DIFFERENT, ["the two PDFs differ in more than their dates"])
    if name.endswith(".gz"):
        try:
            a, b = gzip.decompress(a), gzip.decompress(b)
        except (OSError, EOFError):
            return Verdict(DIFFERENT, [_sizes(a, b)])
        if a == b:
            return Verdict(SAME)
    if name.endswith(".tex"):
        return tex(a, b)
    return lines(a, b)


def _sizes(a: bytes, b: bytes) -> str:
    return f"not text: {len(a):,} bytes, now {len(b):,}"


def _text(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _cut(line: str) -> str:
    return line if len(line) <= WIDE else line[:WIDE] + "…"


def lines(a: bytes, b: bytes) -> Verdict:
    x, y = _text(a), _text(b)
    if x is None or y is None:
        return Verdict(DIFFERENT, [_sizes(a, b)])
    x, y = x.split("\n"), y.split("\n")
    if len(x) == len(y):
        at = [i for i, (s, t) in enumerate(zip(x, y)) if s != t]
        out = [part for i in at[:SHOWN] for part in (f"line {i + 1}: {_cut(x[i])}", f"  now: {_cut(y[i])}")]
        if len(at) > SHOWN:
            out.append(f"and {len(at) - SHOWN} more lines of {len(x)}")
        return Verdict(DIFFERENT, out)
    at = next((i for i, (s, t) in enumerate(zip(x, y)) if s != t), min(len(x), len(y)))
    first = [_cut(t[at]) if at < len(t) else "(the end)" for t in (x, y)]
    return Verdict(DIFFERENT, [f"{len(x)} lines, now {len(y)}; the first that differs is line {at + 1}: {first[0]}",
                               f"  now: {first[1]}"])


# --- LaTeX -----------------------------------------------------------------------------------------------------------

def tex(a: bytes, b: bytes) -> Verdict:
    # A byte that isn't UTF-8 stays one that differs from every other.
    texts = [re.sub(r"\r\n?", "\n", t.decode("utf-8", "surrogateescape")) for t in (a, b)]
    kept = [[MACRO_SOURCE.sub(r"\1", line) for line in t.split("\n") if not line.lstrip().startswith("%")]
            for t in texts]
    if kept[0] == kept[1]:
        return Verdict(COMMENTS)
    x, y = map(lint_tables.without_comments, texts)
    old, new = cells(x), cells(y)
    m, n = definitions(x), definitions(y)
    used = set(re.findall(r"\\([A-Za-z@]+)", y))
    if out := [f"\\{k}: {_cut(m.get(k, 'not there'))}, now {_cut(n.get(k, 'not there'))}"
               for k in dict.fromkeys([*m, *n]) if m.get(k) != n.get(k)
               and (k in m and (k in n or k in used) or not (old and new))]:
        return Verdict(DIFFERENT, out[:SHOWN] + ([f"and {len(out) - SHOWN} more"] if len(out) > SHOWN else []))
    if old and new:
        p, q = digits(x), digits(y)
        if p != q:
            return Verdict(DIFFERENT, ["siunitx settings that can change the digits printed: "
                                       f"{'; '.join(p) or 'none'}, now {'; '.join(q) or 'none'}"])
        v = _tables(x, y, *([c.text for c in side] for side in (old, new)))
        a, b = ([c for c in side if re.search(r"\d", c.text)] for side in (old, new))
        at = [(i, c, d) for i, (c, d) in enumerate(zip(a, b), 1) if c.settings != d.settings]
        if v.kind == LAYOUT and at:
            return Verdict(DIFFERENT, ["siunitx settings that can change the digits printed:",
                                       *(f"number {i}, {_cut(c.text)}: {c.settings or 'none'}, now "
                                         f"{d.settings or 'none'}" for i, c, d in at[:SHOWN]),
                                       *([f"and {len(at) - SHOWN} more"] if len(at) > SHOWN else [])])
        return v
    return lines(*("\n".join(t).encode("utf-8", "surrogateescape") for t in kept))


def definitions(plain: str) -> dict[str, str]:
    """What each command that the file defines stands for."""
    out = {}
    for m in DEFINED.finditer(plain):
        i = m.end()
        while i < len(plain) and plain[i] in " \t\n[#0123456789":
            i = lint_tables._group_end(plain, i) if plain[i] == "[" else i + 1
        if i < len(plain) and plain[i] == "{":
            text = plain[m.end():lint_tables._group_end(plain, i)].strip()
            out[next(filter(None, m.groups()))] = text[1:-1] if text.startswith("{") else text
    return out


def digits(plain: str) -> list[str]:
    """The siunitx settings for the whole file that can change the digits a number prints, in order."""
    return [s for m in SIUNITX.finditer(plain) if m.group().startswith("\\sisetup")
            and plain[m.end():m.end() + 1] == "{" for s in settings(plain, m.end())]


def settings(plain: str, i: int) -> list[str]:
    """The settings in the brackets or braces at i, those that only place a number aside."""
    inner = plain[i + 1:lint_tables._group_end(plain, i) - 1]
    parts = [re.sub(r"\s", "", s) for s in re.split(r",(?![^{]*\})", inner)]
    return [s for s in parts if s and not PLACED.match(s)]


@dataclass
class Said:
    """What a cell says, and its column's siunitx settings that can change the digits it prints."""
    text: str
    settings: str = ""


def cells(plain: str) -> list[Said]:
    """What each cell of a comment-free text's tables says, in reading order, empty cells aside."""
    out, end, kept = [], -1, {}
    marked = plain                                              # with a letter of its own for each S[...] column type
    for m in SIUNITX.finditer(plain):
        if m.group().startswith("S"):
            stop, letter = lint_tables._group_end(plain, m.end()), chr(LETTERS + len(kept))
            kept[letter] = ", ".join(settings(plain, m.end()))
            marked = marked[:m.start()] + letter.ljust(stop - m.start()) + marked[stop:]
    for t in lint_tables.tabulars(marked, lint_tables.new_column_types(marked)):
        if t.env.begin < end:
            continue                                                # inside a cell of the one before
        end = t.env.end
        for c in t.cells:
            cell = plain[c.start:c.end]
            if s := says(cell):
                # In a \multicolumn, its own column type; in braces, a number is text that siunitx leaves alone.
                own = next((x for x in marked[c.start:c.end] if x in kept), "") if c.column == "multi" else c.column
                body = RULES.sub("", cell).strip()
                braced = body.startswith("{") and lint_tables._group_end(body, 0) == len(body)
                out.append(Said(s, "" if braced else kept.get(own, "")))
    return out


def says(cell: str) -> str:
    """A cell's text without bold, sizes, rules, math signs, braces and spaces. An exponent stays one (10^2 is not
    102), and stars are stars."""
    s = RULES.sub("", cell)
    for m in reversed(list(SIUNITX.finditer(s))):
        if s[m.end():m.end() + 1] == "[":                       # its settings, when they can change its digits
            end = lint_tables._group_end(s, m.end())
            kept = settings(s, m.end())
            s = f"{s[:m.end()]}{'<' + ','.join(kept) + '>' if kept else ''}{s[end:]}"
    while m := WITH_ARGS.search(s):
        i = m.end()
        for _ in range(ARGS[m.group(1)]):
            while i < len(s) and s[i] in " \t\n[":
                i = lint_tables._group_end(s, i) if s[i] == "[" else i + 1
            if i < len(s) and s[i] == "{":
                i = lint_tables._group_end(s, i)
            elif i < len(s):
                i += 1                                              # \multirow{2}*{...}
        s = s[:m.start()] + s[i:]
    s = STYLE.sub("", s.replace("\\textsuperscript", "^"))
    s = re.sub(r"[{}\s]", "", s).replace("\\ast", "*").replace("\\star", "*").replace("−", "-")
    return re.sub(r"\^(?=\*)", "", s)


def _tables(x: str, y: str, old: list[str], new: list[str]) -> Verdict:
    a, b = ([c for c in t if re.search(r"\d", c)] for t in (old, new))
    if a != b:
        return Verdict(DIFFERENT, _changes("number", a, b))
    p, q = ([c for c in t if not re.search(r"\d", c)] for t in (old, new))
    out = _changes("label", p, q)
    left = [n for n in dict.fromkeys(outside(x)) if n not in outside(y)]
    if left:
        out.append(f"numbers in the old caption and notes that the new file lacks: {', '.join(left)}")
    return Verdict(LAYOUT, out)


def _changes(word: str, a: list[str], b: list[str]) -> list[str]:
    if len(a) == len(b):
        out = [f"{word} {i}: {_cut(s)}, now {_cut(t)}" for i, (s, t) in enumerate(zip(a, b), 1) if s != t]
        return out[:SHOWN] + ([f"and {len(out) - SHOWN} more"] if len(out) > SHOWN else [])
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != "equal":
            old, new = (_cut(" | ".join(t)) or "none" for t in (a[i1:i2], b[j1:j2]))
            out.append(f"{word}s {i1 + 1} to {i2}: {old}, now {new}" if i2 > i1 + 1 else
                       f"{word} {i1 + 1}: {old}, now {new}")
    return out[:SHOWN] + ([f"and {len(out) - SHOWN} more places"] if len(out) > SHOWN else [])


def outside(plain: str) -> list[str]:
    """The numbers of a comment-free text that are in no table: its caption and notes."""
    for t in reversed(lint_tables.tabulars(plain, {})):
        plain = plain[:t.env.begin] + " " + plain[t.env.end:]
    plain = re.sub(r"\\(?:label|ref|cref|input|includegraphics|setlength|vspace|hspace|begin|end|setcounter|"
                   r"resizebox|definecolor|newcommand)\*?(?:\[[^\]]*\])?(?:\{[^{}]*\})*", " ", plain)
    return NUMBER.findall(plain.replace("$", "").replace("{,}", ","))
