#!/usr/bin/env python3
"""Check a Markdown report against its provenance file (report mode spec §2.5).

A report is a file that `reports:` in .claude/research.yml matches. Its provenance file, `<stem>_provenance.md`
beside it, has headings that repeat the report's (a leading number such as `2.3` is ignored) and, under them,
tables with the columns Number and Source. A Number cell holds one number as the report writes it, or `table N`:
the Nth table in that heading's own text, which also covers the same numbers in prose under the heading. A row
covers the equal numbers under its heading and the headings below it; rows before the first heading cover the
whole report. Other text in the provenance file is notes and isn't read.

Prints `<file>:<line>: <kind>: <detail>` lines, then one summary line per report. The kinds:
  no provenance row   a number no row covers
  stale row           a row whose number isn't written in its scope, whose table is gone, whose heading matches no
                      report heading, or whose Source is empty
  table row           a Markdown table row whose cell count differs from its header's
  missing image       an image whose local file doesn't exist (URLs are skipped)

Numbers: every digit run counts (tables, headings, footnotes, link and alt text) except in code, HTML comments,
tags and numeric entities, link targets and URLs, footnote labels, a heading's leading number (not a year) and list
markers; years (1800-2099,
four digits alone), days next to a month and ISO or d/m/y dates; a number after section, §, table, figure,
appendix, chapter, page, p., pp. or equation; a digit run after a letter (x2), or after `_` or `^` in notation;
ordinals and decades (21st, 1990s). Matching removes thousands commas, reads − as -, and drops a space before %.

Exit: 0 nothing listed, 1 something listed, 2 error (config, a REPORT not found or not matched, no provenance file,
no Number/Source table, a Number cell that isn't one number or `table N`, a heading matching two report headings).
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import KitError, glob_to_regex, load_config, provenance_file, report_files  # noqa: E402

FENCE_RE = re.compile(r"^\s*(?:(`{3,})[^`]*$|(~{3,}))")     # a backtick fence has no backtick after it
HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
# a heading's leading number (1., 2.3, A.1), but not a year (1800-2099) that starts the heading's text
LEAD_NUM_RE = re.compile(r"^(?!(?:18|19|20)\d\d(?!\d|\.\d))(?:\d+(?:\.\d+)*|[A-Z](?:\.\d+)+)\.?(?=\s|$)")
BLOCKQUOTE_RE = re.compile(r"^ {0,3}(?:> ?)+")
LIST_RE = re.compile(r"^(\s*)(?:(\d{1,9})[.)]|[-*+])(?=\s|$)")
LINKDEF_RE = re.compile(r"^ {0,3}\[(?!\^)[^\]]+\]:\s*(?:<[^>]*>|\S+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*$")
ENTITY_RE = re.compile(r"&#(?:\d+|[xX][0-9a-fA-F]+);")
PIPE_RE = re.compile(r"(?<!\\)\|")
DELIM_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
CODE_SPAN_RE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")
IMAGE_RE = re.compile(r"!\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*(<[^>]*>|[^\s()]*(?:\([^()\s]*\)[^\s()]*)*)")
LINK_TARGET_RE = re.compile(r"(?<=\])(?:\((?:[^()]|\([^()]*\))*\)|\[[^\]]*\])")
FOOTNOTE_RE = re.compile(r"\[\^[^\]\s]+\]:?")
URL_RE = re.compile(r"<[A-Za-z][A-Za-z0-9+.-]*:[^<>\s]*>|\b(?:https?|ftp)://\S+|\bwww\.\S+")
TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
DATE_RE = re.compile(r"(?<![\w.])(?:\d{4}-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?|\d{1,2}/\d{1,2}/\d{2,4})"
                     r"(?!\d)")
# A number: not right after a letter or digit (nor inside 1.2.3); an optional minus; digits with comma thousands
# groups, or a leading-dot decimal (.05); an optional decimal part; an optional % (a space before it allowed).
NUM_BODY = r"(?:(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?|\.\d+)(?:[ \u00a0]?%)?"
NUM_RE = re.compile(r"(?<![^\W_])(?<![^\W_]\.)(?:[-\u2212](?=\.?\d))?" + NUM_BODY)
CELL_NUM_RE = re.compile(r"[+\-\u2212]?" + NUM_BODY)
TABLE_REF_RE = re.compile(r"table\s+(\d+)", re.I)
ORDINAL_RE = re.compile(r"(?:st|nd|rd|th|s)(?![^\W\d_])", re.I)
NOTATION_RE = re.compile(r"(?:(?:[^\W_]|[})\]])_|\^)\{?$")
MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December|"
          "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")              # capitalized: "5 may be" is no date
DAY_AFTER_RE = re.compile(rf"\s*(?:{MONTHS})\b")
DAY_BEFORE_RE = re.compile(rf"\b(?:{MONTHS})\.?\s*$")
REF_ONE = r"section|sec\.|table|figure|fig\.|appendix|chapter|ch\.|page|p\.|equation|eq\."
REF_MANY = r"sections|secs\.|tables|figures|figs\.|appendices|chapters|pages|pp\.|equations|eqs\."
REF_ITEM = r"\(?[A-Z]?\d+(?:\.\d+)*[a-z]?\)?"
REF_JOIN = r"(?:,\s*)?(?:\band\b|\bor\b|&|\bto\b|\bthrough\b|-|–|—)"      # the last item: no more follow
REF_RE = re.compile(rf"(?:\b(?:{REF_ONE})|§)\s*\(?$|(?:\b(?:{REF_MANY})|§§)\s*(?:{REF_ITEM}\s*,\s*)*"
                    rf"(?:{REF_ITEM}\s*{REF_JOIN}\s*)?\(?$", re.I)


class Heading(NamedTuple):
    line: int
    level: int
    text: str      # as written, without the #s
    key: str       # without a leading number, spaces collapsed: what headings are compared by


class Table(NamedTuple):
    header: int            # line of the header row
    rows: list             # (line, cells) for the header and body rows, not the delimiter row


class Num(NamedTuple):
    line: int
    text: str
    key: str
    table: int | None      # index of the table it is in, if any


class Doc(NamedTuple):
    headings: list
    tables: list
    numbers: list
    images: list           # (line, target)
    bad_rows: list         # (line, detail)


def normalize(token: str) -> str:
    """The form numbers are matched in: no thousands commas, − as -, no space before %."""
    t = token.replace("\u2212", "-").replace(",", "")
    return re.sub(r"[ \u00a0]+%$", "%", t)


def _blank(s: str) -> str:
    return re.sub(r"[^\n]", " ", s)


def _sub_blank(rx: re.Pattern, line: str) -> str:
    return rx.sub(lambda m: _blank(m.group()), line)


def split_cells(line: str) -> list[str]:
    """A table row's cells, split at unescaped pipes; one leading and one trailing pipe are optional."""
    s = line.strip()
    parts = PIPE_RE.split(s)
    if s.startswith("|"):
        parts = parts[1:]
    if len(s) > 1 and PIPE_RE.search(s[-1:]) and not s.endswith("\\|"):
        parts = parts[:-1]
    return [p.strip() for p in parts]


def _heading(line: str) -> tuple[int, str] | None:
    m = HEADING_RE.match(line)
    return (len(m.group(1)), (m.group(2) or "").strip()) if m else None


def heading_key(text: str) -> str:
    return " ".join(LEAD_NUM_RE.sub("", text.strip()).split())


def _is_number(m: re.Match, line: str, prev: str) -> bool:
    tok, before = m.group(), line[:m.start()]
    if NOTATION_RE.search(before):
        return False
    if "%" not in tok and ORDINAL_RE.match(line, m.end()):
        return False
    if re.fullmatch(r"\d{4}", tok) and 1800 <= int(tok) <= 2099:
        return False
    ctx = before if before.strip() else f"{prev} {before}"
    if re.fullmatch(r"\d{1,2}", tok) and 1 <= int(tok) <= 31 and (
            DAY_AFTER_RE.match(line, m.end()) or DAY_BEFORE_RE.search(ctx)):
        return False
    if re.fullmatch(r"\d+(?:\.\d+)*", tok) and REF_RE.search(ctx):
        return False
    return True


def read(text: str) -> Doc:
    """Read a Markdown file: its headings, tables, numbers, images and malformed table rows."""
    lines = text.removeprefix("﻿").replace("\r\n", "\n").split("\n")
    fenced, fence = [], None
    for line in lines:                                # fenced code blocks
        m = FENCE_RE.match(line)
        if fence is None and m:
            fence = m.group(1) or m.group(2)
            fenced.append("")
        elif fence is not None:
            if re.fullmatch(rf"\s*{re.escape(fence[0])}{{{len(fence)},}}\s*", line):
                fence = None
            fenced.append("")
        else:
            fenced.append(line)
    # HTML comments: an opener is found with code spans masked (so `<!--` in a span opens none), and it closes at
    # the first `-->` in the raw text (a backtick inside a comment pairs with nothing); code spans stay in `plain`
    text = "\n".join(fenced)
    spans = "\n".join(_sub_blank(CODE_SPAN_RE, line) for line in fenced)
    parts, pos = [], 0
    while (start := spans.find("<!--", pos)) != -1:
        end = text.find("-->", start + 4)
        if end == -1:
            break
        parts += [text[pos:start], _blank(text[start:end + 3])]
        pos = end + 3
    plain = "".join(parts + [text[pos:]]).split("\n")

    headings, masked, images = [], [], []
    block_start, in_list = True, False
    for i, line in enumerate(plain, 1):
        q = BLOCKQUOTE_RE.match(line)
        if q:
            line = _blank(q.group()) + line[q.end():]
        if not line.strip():
            block_start = True
            masked.append("")
            continue
        h = _heading(line)
        if h:
            if not q:                                 # a heading inside a blockquote is text, not a section
                headings.append(Heading(i, h[0], h[1], heading_key(h[1])))
            lead = LEAD_NUM_RE.match(h[1])
            line = line.replace("#", " ", h[0])
            if lead:
                j = line.index(h[1])
                line = line[:j] + _blank(lead.group()) + line[j + lead.end():]
            block_start, in_list = True, False
        elif LINKDEF_RE.match(line):
            masked.append("")
            continue
        else:
            m = LIST_RE.match(line)
            if m and (m.group(2) is None or block_start or in_list or int(m.group(2)) == 1):
                in_list = True
                line = line[:m.end(1)] + _blank(line[m.end(1):m.end()]) + line[m.end():]
            elif block_start and not line[:1].isspace():
                in_list = False
            block_start = False
        line = _sub_blank(CODE_SPAN_RE, line)
        for m in IMAGE_RE.finditer(line):
            images.append((i, m.group(1).strip("<>")))
        for rx in (FOOTNOTE_RE, LINK_TARGET_RE, URL_RE, TAG_RE, ENTITY_RE, DATE_RE):
            line = _sub_blank(rx, line)
        masked.append(line)

    tables, bad_rows, in_table = [], [], {}
    i = 0
    while i < len(plain) - 1:
        head, delim = plain[i], plain[i + 1]
        hc = split_cells(head)
        if (PIPE_RE.search(head) and not _heading(head) and DELIM_RE.match(delim)
                and (PIPE_RE.search(delim) or len(hc) == 1)):
            rows = [(i + 1, hc)]
            if len(split_cells(delim)) != len(hc):
                bad_rows.append((i + 2, f"{len(split_cells(delim))} cells, header has {len(hc)}"))
            j = i + 2
            while j < len(plain) and plain[j].strip() and not _heading(plain[j]):
                cells = split_cells(plain[j])
                rows.append((j + 1, cells))
                if len(cells) != len(hc):
                    bad_rows.append((j + 1, f"{len(cells)} cells, header has {len(hc)}"))
                j += 1
            for n, _ in rows:
                in_table[n] = len(tables)
            tables.append(Table(i + 1, rows))
            i = j
        else:
            i += 1

    numbers, prev = [], ""
    for i, line in enumerate(masked, 1):
        for m in NUM_RE.finditer(line):
            if _is_number(m, line, prev):
                numbers.append(Num(i, m.group(), normalize(m.group()), in_table.get(i)))
        prev = line
    return Doc(headings, tables, numbers, images, bad_rows)


def numbers(text: str) -> list[tuple[int, str]]:
    """The numbers a Markdown text writes, as (line, number as written)."""
    return [(n.line, n.text) for n in read(text).numbers]


class Outline:
    """A document's heading tree. Heading index -1 is the text before the first heading (the root)."""

    def __init__(self, doc: Doc, n_lines: int):
        self.h = doc.headings
        self.end = n_lines + 1
        self.parent = []
        for k, h in enumerate(self.h):
            p = k - 1
            while p >= 0 and self.h[p].level >= h.level:
                p -= 1
            self.parent.append(p)

    def at(self, line: int) -> int:
        k = -1
        for j, h in enumerate(self.h):
            if h.line > line:
                break
            k = j
        return k

    def chain(self, k: int) -> list[int]:
        out = [k]
        while k >= 0:
            k = self.parent[k]
            out.append(k)
        return out

    def scope(self, k: int) -> tuple[int, int]:
        """Lines [start, end) of heading k and the headings below it."""
        if k < 0:
            return 1, self.end
        nxt = next((h.line for h in self.h[k + 1:] if h.level <= self.h[k].level), self.end)
        return self.h[k].line, nxt

    def own(self, k: int) -> tuple[int, int]:
        """Lines [start, end) of heading k's own text, before the next heading of any level."""
        start = 1 if k < 0 else self.h[k].line
        return start, self.h[k + 1].line if k + 1 < len(self.h) else self.end


class Row(NamedTuple):
    line: int
    heading: int           # provenance heading index, -1 before the first
    kind: str              # "num" or "table"
    value: str             # the number's key, or N
    shown: str             # the Number cell as written
    source: str


def _clean_cell(cell: str) -> str:
    s = cell.strip()
    while len(s) > 1 and s[0] == s[-1] and s[0] in "*_`":
        s = s[1:-1].strip()
    return s


def provenance_rows(doc: Doc, plain_name: str) -> tuple[list[Row], list[str], list[tuple[int, int]]]:
    """The rows of the tables with Number and Source columns, the errors in their Number cells, and those
    tables' first and last lines (other tables are notes)."""
    rows, errors, spans = [], [], []
    outline = Outline(doc, 0)
    for t in doc.tables:
        head = [_clean_cell(c).lower() for c in t.rows[0][1]]
        if "number" not in head or "source" not in head:
            continue
        spans.append((t.header, max(t.rows[-1][0], t.header + 1)))
        ni, si = head.index("number"), head.index("source")
        for line, cells in t.rows[1:]:
            num = _clean_cell(cells[ni]) if ni < len(cells) else ""
            src = cells[si].strip() if si < len(cells) else ""
            k = outline.at(line)
            ref = TABLE_REF_RE.fullmatch(num)
            if ref:
                rows.append(Row(line, k, "table", ref.group(1), num, src))
            elif CELL_NUM_RE.fullmatch(num):
                rows.append(Row(line, k, "num", normalize(num.lstrip("+")), num, src))
            else:
                errors.append(f"{plain_name}:{line}: a Number cell holds one number or 'table N', got {num!r}")
    if not spans:
        errors.append(f"{plain_name}: no table with the columns Number and Source")
    return rows, errors, spans


def _full(text: str) -> str:
    return " ".join(text.split())


class ReportErrors(Exception):
    pass


def check(project: Path, rel: str) -> tuple[list[str], str]:
    """The finding lines and the summary line for one report, from the project root."""
    path = project / rel
    prov = provenance_file(path)
    prel = prov.relative_to(project).as_posix()
    if not prov.is_file():
        raise ReportErrors([f"{prel}: not found; a report's provenance file sits beside it"])
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    doc = read(text)
    pdoc = read(prov.read_text(encoding="utf-8-sig", errors="replace"))
    rows, errors, spans = provenance_rows(pdoc, prel)
    outline = Outline(doc, text.count("\n") + 1)
    by_key, by_text = defaultdict(list), defaultdict(list)
    for k, h in enumerate(doc.headings):
        by_key[h.key].append(k)
        by_text[_full(h.text)].append(k)
    target = {-1: -1}                                # provenance heading -> report heading (None: no match)
    for k, h in enumerate(pdoc.headings):
        hits = by_key.get(h.key, []) if h.key else []
        if len(hits) != 1:                           # several, or an empty key: the full text, if it picks one
            exact = by_text.get(_full(h.text), [])
            if len(exact) == 1 or not h.key:
                hits = exact
        target[k] = hits[0] if len(hits) == 1 else None
        if len(hits) > 1 and any(r.heading == k for r in rows):
            lines = ", ".join(str(doc.headings[j].line) for j in hits)
            errors.append(f"{prel}:{h.line}: heading \"{h.text}\" matches {len(hits)} report headings (lines "
                          f"{lines}); a provenance heading must match one")
    if errors:
        raise ReportErrors(errors)

    def in_scope(k: int) -> set[str]:
        a, b = outline.scope(k)
        return {n.key for n in doc.numbers if a <= n.line < b}

    def own_tables(k: int) -> list[int]:
        a, b = outline.own(k)
        return [t for t, tb in enumerate(doc.tables) if a <= tb.header < b]

    cover_num, cover_tab = defaultdict(set), defaultdict(set)
    findings, stale = [], 0
    for r in rows:
        where = "before the first heading" if r.heading < 0 else f"under \"{pdoc.headings[r.heading].text}\""
        why = []
        k = target[r.heading]
        if k is None:
            why.append(f"heading \"{pdoc.headings[r.heading].text}\" matches no report heading")
        elif r.kind == "table":
            tabs = own_tables(k)
            n = int(r.value)
            if 1 <= n <= len(tabs):
                cover_tab[k].add(tabs[n - 1])
            else:
                why.append(f"no table {n} {where}")
        elif r.value in in_scope(k):
            cover_num[k].add(r.value)
        else:
            why.append("not written " + ("in the report" if r.heading < 0 else where))
        if not r.source:
            why.append("empty Source")
        if why:
            stale += 1
            findings.append((1, r.line, f"{prel}:{r.line}: stale row: {r.shown} ({'; '.join(why)})"))

    table_keys = [{n.key for n in doc.numbers if n.table == t} for t in range(len(doc.tables))]
    uncovered = 0
    for n in doc.numbers:
        chain = outline.chain(outline.at(n.line))
        if not any(n.key in cover_num[g] or any(n.table == t or (n.table is None and n.key in table_keys[t])
                                                 for t in cover_tab[g]) for g in chain):
            uncovered += 1
            findings.append((0, n.line, f"{rel}:{n.line}: no provenance row: {n.text}"))
    bad = [(0, line, f"{rel}:{line}: table row: {d}") for line, d in doc.bad_rows]
    bad += [(1, line, f"{prel}:{line}: table row: {d}") for line, d in pdoc.bad_rows   # provenance tables only
            if any(a <= line <= b for a, b in spans)]
    missing = []
    for line, target_ in doc.images:
        t = unquote(re.split(r"[?#]", target_, maxsplit=1)[0])
        if not t or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|//", t):
            continue
        f = project / t.lstrip("/") if t.startswith("/") else path.parent / t
        if not f.is_file():
            missing.append((0, line, f"{rel}:{line}: missing image: {target_}"))
    findings += bad + missing
    summary = (f"{rel}: numbers read {len(doc.numbers)}, without a provenance row {uncovered}, stale rows {stale}, "
               f"bad table rows {len(bad)}, missing images {len(missing)}")
    return [f for _, _, f in sorted(findings, key=lambda x: (x[0], x[1]))], summary


def pick(project: Path, cfg: dict, args: list[str]) -> tuple[list[str], list[str]]:
    """The REPORT arguments as paths from the project root, and the errors for those that can't be checked."""
    rxs = [glob_to_regex(g) for g in cfg["reports"]]
    out, errors = [], []
    for arg in args:
        p = Path(arg)
        if p.is_absolute():
            try:
                arg = p.resolve().relative_to(project).as_posix()
            except ValueError:
                errors.append(f"{arg}: not inside the project {project}")
                continue
        rel = PurePosixPath(arg).as_posix()
        if PurePosixPath(rel).stem.endswith("_provenance"):
            errors.append(f"{rel}: a provenance file, not a report")
        elif not any(rx.match(rel) for rx in rxs):
            errors.append(f"{rel}: not matched by 'reports:' {cfg['reports']}")
        elif not (project / rel).is_file():
            errors.append(f"{rel}: not found")
        elif rel not in out:
            out.append(rel)
    return out, errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", type=Path, default=Path.cwd())
    ap.add_argument("reports", nargs="*", metavar="REPORT",
                    help="a report's path from the project root (default: every file 'reports:' matches)")
    a = ap.parse_args(argv)
    project = a.project.resolve()
    try:
        cfg = load_config(project)
        if "reports" not in cfg:
            raise KitError("no 'reports:' key in .claude/research.yml; it lists the reports as globs from the "
                           "project root, such as [docs/*.md]")
        if a.reports:
            todo, errors = pick(project, cfg, a.reports)
        else:
            todo = [f.relative_to(project).as_posix() for f in report_files(project, cfg)]
            errors = []
            if not todo:
                raise KitError(f"no file matches 'reports:' {cfg['reports']}")
    except KitError as e:
        print(f"check_report: ERROR: {e}", file=sys.stderr)
        return 2
    listed = False
    for rel in todo:
        try:
            findings, summary = check(project, rel)
        except ReportErrors as e:
            errors += e.args[0]
            continue
        for line in findings:
            print(line)
        print(summary)
        listed = listed or bool(findings)
    for e in errors:
        print(f"check_report: ERROR: {e}", file=sys.stderr)
    return 2 if errors else 1 if listed else 0


if __name__ == "__main__":
    raise SystemExit(main())
