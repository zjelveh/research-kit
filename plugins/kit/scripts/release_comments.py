"""What a replicator can't follow in a package's text files (release reader spec §3.4, §3.5): references to decisions,
plans and notes that the package leaves out, such references in text the code prints, and dates and approvals in
comments.

read_file() reads one file's bytes and gives the bytes the package gets, without the brackets of references, and what
stays. The audit (release.py) lists what stays; the build (release_build.py) writes the bytes, once same_code() has
found the code unchanged. Both call read_file(), so they agree.
"""
from __future__ import annotations

import ast
import functools
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import yaml

import cleanup_read
import code_rules
from code_scan import READER_FILES, TABLE_FILES, lines_of
from kitlib import PLUGIN_ROOT, KitError
from references import Reader, Reference, without_words
from settings_check import LEFT_OUT, PARAMS

CODE = (".r", ".py")
SETTINGS = (".yml", ".yaml")
OTHER = (".sh", ".bash", ".md", ".rmd", ".qmd", ".stan", ".do", ".ado", ".jl", ".sql", ".toml", ".cfg", ".ini",
         ".ipynb", ".tex", ".rd", ".txt")
NAMED = ("makefile", "snakefile", "dockerfile")
KITS_OWN = {*(PurePosixPath(f).name for f in READER_FILES), *TABLE_FILES, "load.R", "check_inputs.R", "check_inputs.py"}
LONGEST = 1 << 20                                  # literal: bytes; a longer file is data, not text someone reads
CLEARED = re.compile(r"(?:#|%|//|<!--)\s*release-ok:\s*\S")
CLEARS_BELOW = re.compile(r"\A[^#]*#.*?(?<![\w-])release-ok:\s*\S")     # in a setting's comment: the next value too
COMMENT_LINE = re.compile(r"\ufeff?\s*#")
HASH = re.compile(r"(?:^|\s)#")
HASH_ONLY = (".sh", ".bash", ".toml")              # these have no other comments; so do the files in NAMED
QUOTED = re.compile(r"\"(?:\\.|[^\"\\])*(?:\"|$)|'(?:''|[^'])*(?:'|$)")
TAGGED = re.compile(r"(?:^|\s)[!&]\S*\s+$")        # a tag or an anchor before a value
NOT_SAME = "a line in one of its values looks like a comment"
KITS_HEADER = PLUGIN_ROOT / "templates" / "project" / "analysis" / "params.yml"
OLDER_HEADER_LINES = {
    "# relative to the project root. Changing a value needs approval. Keep this header and the blank line below."}


@dataclass
class FileRead:
    """data: the bytes the package gets. brackets: how many brackets of references they lack. changed: each line that
    lost one, as (line, before, after). Then what stays, as (line, the reference or the piece of history): in
    comments, in text the code prints or a setting's value, and dates and approvals in comments. unread: why no
    bracket could be left out, for a file with references that can't be read."""
    data: bytes
    brackets: int = 0
    changed: list[tuple[int, str, str]] = field(default_factory=list)
    comments: list[tuple[int, str]] = field(default_factory=list)
    printed: list[tuple[int, str]] = field(default_factory=list)
    history: list[tuple[int, str]] = field(default_factory=list)
    unread: str = ""


def reads(rel: str, size: int) -> bool:
    """Whether read_file() reads this file: code, settings or text, and not a long one."""
    name = PurePosixPath(rel).name.lower()
    return size <= LONGEST and (name in NAMED or name.endswith(CODE + SETTINGS + OTHER))


def kits_own(rel: str, data: bytes) -> bool:
    """Whether the file is the kit's copy, by its name and the kit's mark in its first lines: a project can't edit
    it."""
    return PurePosixPath(rel).name in KITS_OWN and b"research-kit" in b"\n".join(data.split(b"\n")[:5])


def read_file(rel: str, data: bytes, reader: Reader) -> FileRead:
    """One file, read for what a replicator can't follow."""
    low = rel.lower()
    try:
        text, unread = data.decode("utf-8"), ""
    except UnicodeDecodeError:
        text, unread = data.decode("latin-1"), "it isn't UTF-8"
    if not unread and low.endswith(CODE):
        src = code_rules.read("file.py" if low.endswith(".py") else "file.R", text)
        if src is not None:
            return _code(src, data, text, reader)
        unread = "it can't be parsed"
    if not unread and low.endswith(SETTINGS):
        return _settings(data, text, reader, LEFT_OUT if rel == PARAMS else ())
    return _all_stay(rel, data, text, reader, unread)


def _all_stay(rel: str, data: bytes, text: str, reader: Reader, unread: str) -> FileRead:
    """A file whose text the package gets as it is. In a shell file, a TOML file or a Makefile, a path counts only in a
    comment: elsewhere it is a file the code reads or writes, which other lines of the audit are about."""
    name, out = PurePosixPath(rel).name.lower(), FileRead(data)
    comments_only = name in NAMED or name.endswith(HASH_ONLY)
    for n, line in enumerate(lines_of(text), 1):
        start = 0 if not comments_only else m.start() if (m := HASH.search(line)) else len(line)
        out.comments += [(n, r.text) for r in _uncleared(line, reader, CLEARED)
                         if r.start >= start or not _is_file(r)]
    out.unread = unread if out.comments else ""
    return out


def _uncleared(line: str, reader: Reader, mark: re.Pattern) -> list[Reference]:
    """A line's references; those in the reason alone, when it has the mark of an exception."""
    m = mark.search(line)
    return reader.references(" " * (m.end() - 1) + line[m.end() - 1:] if m else line)


def _is_file(r: Reference) -> bool:
    return "/" in r.text or r.text.lower().endswith(".md")


def as_it_is(rel: str, data: bytes, reader: Reader) -> FileRead:
    """A file R can't read, which goes in as it is: every reference stays."""
    return _all_stay(rel, data, data.decode("utf-8", "replace"), reader, "R can't read it")


def _finish(out: FileRead, text: str, lines: list[str]) -> FileRead:
    out.changed = [(n, a, b) for n, (a, b) in enumerate(zip(lines_of(text), lines), 1) if a != b]
    if out.changed:
        out.data = "\n".join(lines).encode("utf-8")
    return out


def _code(src: code_rules.Source, data: bytes, text: str, reader: Reader) -> FileRead:
    lines, out = lines_of(text), FileRead(data)
    cleared = src.escaped("allowed") | src.escaped("release-ok")
    programs = code_rules.program_lines(src)
    parts = []                                     # (line, start, end, all stay, the reason of an exception)
    for n, c in src.comments.items():
        line = lines[n - 1]
        at = len(line) - len(c.text) - (line.endswith("\r") and not c.text.endswith("\r"))    # Python's leaves \r out
        parts += [(n, at + a, at + b, c.roxygen or n in programs, k > 0)
                  for k, (a, b) in enumerate(code_rules.comment_parts(c.text))]
    parts += [(n, a, b, stays, False) for n, a, b, stays in _docstring_rows(src, lines)]
    for n, start, end, stays, reason in sorted(parts, key=lambda p: (p[0], -p[1])):     # the last part of a line first
        line = lines[n - 1]
        part = line[start:end]
        if reason or n not in cleared:
            out.comments += [(n, r.text) for r in reader.references(part)] if stays else \
                            [(n, p) for p in reader.problems(part)]
        if not stays and (found := len(reader.brackets(part))):
            out.brackets += found
            lines[n - 1] = line[:start] + reader.without(part) + line[end:]
    out.comments.sort()
    out.printed = _printed(src, reader, cleared)
    out.history = [(n, hit) for n, hit in code_rules.history_lines(src, reader) if n not in cleared]
    return _finish(out, text, lines)


def _docstring_rows(src: code_rules.Source, lines: list[str]) -> list[tuple[int, int, int, bool]]:
    """Each docstring's lines in the file, as (line, start, end) in characters, and whether its text must stay."""
    out, fixed = [], code_rules.fixed_docstrings(src)
    marks = 1 if lines and lines[0].startswith("\ufeff") else 0
    for node in ast.walk(src.tree) if src.tree is not None else ():
        if (doc := code_rules.docstring_of(node)) is None:
            continue
        for n in range(doc.lineno, doc.end_lineno + 1):
            line, mark = lines[n - 1], marks if n == 1 else 0
            start = _characters(line[mark:], doc.col_offset) + mark if n == doc.lineno else 0
            end = _characters(line[mark:], doc.end_col_offset) + mark if n == doc.end_lineno else len(line)
            out.append((n, start, end, doc.lineno in fixed))
    return out


def _characters(line: str, offset: int) -> int:
    """A place in a line given in bytes, as Python's syntax tree has it, in characters."""
    return len(line.encode("utf-8")[:offset].decode("utf-8", "ignore"))


def _printed(src: code_rules.Source, reader: Reader, cleared: set[int]) -> list[tuple[int, str]]:
    """The references in the code's own strings. A path without a space in its line of a string is a file the code reads
    or writes, which other lines of the audit are about."""
    out = set()
    for first, last, value in _strings(src):
        for k, row in enumerate(value.split("\n") if cleared.isdisjoint(range(first, last + 1)) else ()):
            out.update((min(first + k, last), r.text) for r in reader.references(row)
                       if not _is_file(r) or re.search(r"\s", row.strip()))
    return sorted(out)


def _strings(src: code_rules.Source) -> list[tuple[int, int, str]]:
    """Each string that isn't a docstring, as (its first line, its last, its value)."""
    if src.tree is None:
        return [(line, line + t.count("\n"), code_rules.r_value(t)) for kind, t, line in src.toks if kind == "str"]
    docs = {id(code_rules.docstring_of(node)) for node in ast.walk(src.tree)}
    return [(node.lineno, node.end_lineno, node.value) for node in ast.walk(src.tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs]


def _settings(data: bytes, text: str, reader: Reader, marks: tuple[str, ...] = ()) -> FileRead:
    """A YAML file. marks: the words in brackets that say what kind of setting one is (settings_check.py), which leave a
    whole comment line too. Brackets are left out of whole comment lines, when the values stay the same; a reference in a
    comment after a value, or in a value, stays."""
    lines, out = lines_of(text), FileRead(data)
    whole, held = [], False                        # held: the comment line above clears the value
    for n, line in enumerate(lines, 1):
        cleared = bool(CLEARS_BELOW.search(line))
        if COMMENT_LINE.match(line):
            whole.append((n, line, cleared))
            held = cleared
        else:
            mark = _comment_start(line)
            for r in _uncleared(line, reader, CLEARS_BELOW):
                if r.start > mark:
                    out.comments.append((n, r.text))
                elif not held and not (_is_file(r) and _only_a_path(line[:mark], r)):
                    out.printed.append((n, r.text))
            held = False
        said = line[_comment_start(line):]
        if not cleared and line.rstrip() not in _kits_header() and (hit := code_rules.history_hit(reader.rest(said))):
            out.history.append((n, hit))
    new = list(lines)
    for n, line, _ in whole:
        new[n - 1] = without_words(reader.without(line), marks)
    why = "" if new == lines else _differ(text, "\n".join(new))
    for n, line, cleared in whole:
        spans = [] if why else reader.brackets(line)
        out.brackets += len(spans)
        out.comments += [(n, r.text) for r in _uncleared(line, reader, CLEARS_BELOW)
                         if not any(a <= r.start and r.end <= b for a, b in spans)]
    out.comments.sort()
    if why:
        out.unread = why if out.comments else ""
        return out
    return _finish(out, text, new)


@functools.cache
def _kits_header() -> set[str]:
    """The lines the kit writes at the top of a parameter file, which a project keeps, with those of older versions."""
    now = {line.rstrip() for line in lines_of(KITS_HEADER.read_text(encoding="utf-8")) if line.startswith("#")}
    return now | OLDER_HEADER_LINES


def _comment_start(line: str) -> int:
    """Where the comment of a line in a YAML file starts: at a # that is first or after a space, outside quotes."""
    i, before = 0, ""                              # before: the last character that isn't a space
    while i < len(line):
        c = line[i]
        if c in "'\"" and (not before or before in ":-,[{" or TAGGED.search(line[:i])):
            i, before = QUOTED.match(line, i).end(), c
            continue
        if c == "#" and (i == 0 or line[i - 1] in " \t\ufeff"):
            return i
        i, before = i + 1, before if c.isspace() or c == "\ufeff" else c
    return len(line)


def _only_a_path(line: str, r: Reference) -> bool:
    """Whether a value, or an item of a list, is the path alone, so a file the code reads, which other lines of the
    audit are about."""
    before, after = line[:r.start].rstrip(), line[r.end:].strip()
    quoted = before[-1:] in ("'", '"') and after[:1] == before[-1:]
    return quoted or before[-1:] in (":", "-", "[", ",") and after[:1] in ("", ",", "]")


def _differ(old: str, new: str) -> str:
    """Why a YAML file can't lose its brackets, or "" when its values stay the same."""
    try:
        return "" if repr(list(yaml.safe_load_all(old))) == repr(list(yaml.safe_load_all(new))) else NOT_SAME
    except (yaml.YAMLError, ValueError):           # ValueError: a date that doesn't exist
        return "its values can't be loaded"


def same_code(found: dict[str, tuple[bytes, FileRead]]) -> list[str]:
    """Check that each R or Python file (its path, its bytes and how it was read) is the same code without its
    brackets. A file R can't read goes in as it is; the paths of those. A file whose code would differ is an error of
    the kit's."""
    pairs = [(rel, old, new.data) for rel, (old, new) in found.items() if new.changed and rel.lower().endswith(CODE)]
    unread = []
    for (rel, old, _), c in zip(pairs, cleanup_read.compare(pairs) if pairs else []):
        if c.status == "unreadable" and "old" in c.note:
            unread.append(rel)
        elif c.status != "same":
            at = f"line {c.old_line}: {c.old.strip()}" if c.old_line else c.note
            raise KitError(f"{rel}: without its references the file would no longer be the same code ({at}). This is "
                           "an error in the kit")
    return unread


# --- the lines of the audit and the build -----------------------------------------------------------------------------

LINES, NAMES, FILES = 20, 8, 3                     # literal: how many line numbers, references and files a line names


def said(found: dict[str, FileRead], aside: set[str], shown: Callable[[str], str] = str) -> list[str]:
    """What to fix in these files: a line for each kind in each file the paper's pipeline runs or reads, and one for
    each folder of the others (aside), tests among them, whose first advice is to leave them out. shown: a path as it
    may be printed."""
    lines, folders = [], {}
    for rel, out in sorted(found.items()):
        if rel not in aside:
            lines += _said(rel, shown(rel), out)
        elif out.comments or out.printed:
            folders.setdefault(PurePosixPath(rel).parent.as_posix(), []).append(rel)
    for folder, rels in folders.items():
        names = [x for rel in rels for x in sorted(found[rel].comments + found[rel].printed)]
        unread = [f"{PurePosixPath(shown(rel)).name}: {found[rel].unread}" for rel in rels if found[rel].unread]
        why = f" ({'; '.join(unread[:FILES])})" if unread else ""
        end = "leave {} out (release_exclude:), or take the references out"
        if len(rels) == 1:
            lines.append(f"{shown(rels[0])}: {_names(names)}: a replicator can't look {_them(names)} up, and the "
                         f"paper's pipeline doesn't run or read this file: {end.format('it')}{why}")
        else:
            some = ", ".join(PurePosixPath(shown(rel)).name for rel in rels[:FILES]) + (
                ", ..." if len(rels) > FILES else "")
            lines.append(f"{folder}/: {len(rels)} files that the paper's pipeline doesn't run or read ({some}): "
                         f"{_names(names)}: a replicator can't look {_them(names)} up: {end.format('them')}{why}")
    return lines


def _said(rel: str, name: str, out: FileRead) -> list[str]:
    lines = []
    if out.comments:
        what = (f"{name}:{_places(out.comments)}: {_names(out.comments)}: a replicator can't look "
                f"{_them(out.comments)} up: ")
        if out.unread or not rel.lower().endswith(CODE + SETTINGS):
            why = f" ({out.unread})" if out.unread else ""
            lines.append(f"{what}take {_them(out.comments)} out, since the build changes nothing in this file{why}")
        else:
            lines.append(f"{what}write the reason in plain words with the reference in brackets of its own after it, "
                         "\"the later start dates (D-125)\", or take it out")
    if out.printed:
        where = "a setting's value" if rel.lower().endswith(SETTINGS) else "text the code prints or saves"
        lines.append(f"{name}:{_places(out.printed)}: {_names(out.printed)} in {where}: take {_them(out.printed)} out "
                     "of the text")
    if out.history:
        lines.append(f"{name}:{_places(out.history)}: {_names(out.history)} in a comment: when a line was written, "
                     "approved or reviewed goes in the commit message; write a date of the data out (March 3, 2009)")
    return lines


def _places(found: list[tuple[int, str]]) -> str:
    ns = sorted({n for n, _ in found})
    return ", ".join(map(str, ns[:LINES])) + (f" and {len(ns) - LINES} more lines" if len(ns) > LINES else "")


def _names(found: list[tuple[int, str]]) -> str:
    names = list(dict.fromkeys(f'"{t}"' for _, t in found))
    return ", ".join(names[:NAMES]) + (f" and {len(names) - NAMES} more" if len(names) > NAMES else "")


def _them(found: list[tuple[int, str]]) -> str:
    return "it" if len({t for _, t in found}) == 1 else "them"


def only_left_out(names: set[str], left_out: Callable[[str], bool]) -> Callable[[str], bool]:
    """For a path or a file name in a comment: whether it fits only tracked files that the package leaves out (the
    `absent` of a Reader). names: the tracked files."""
    ends: dict[str, list[str]] = {}
    for f in names:
        ends.setdefault(PurePosixPath(f).name.lower(), []).append(f)

    def absent(token: str) -> bool:
        path = token.lower().removeprefix("./").rstrip("/")
        if token.endswith("/") or path in ("readme.md", ""):
            return False
        fits = [f for f in ends.get(PurePosixPath(path).name, [])
                if f.lower() == path or f.lower().endswith("/" + path)]
        return bool(fits) and all(map(left_out, fits))
    return absent
