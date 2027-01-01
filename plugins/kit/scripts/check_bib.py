#!/usr/bin/env python3
"""Every \\cite key in the manuscript and slides must exist in a .bib they use; list entries lacking a DOI or URL
(spec §5.3). The manuscript is the paper's lint globs plus everything they \\input or \\include; its .bib
files are the ones it names (\\bibliography, \\addbibresource), else those beside its files. One more line counts the
cited references without a stored copy (sources.py); it doesn't change the exit code.

--lookup also looks the cited entries up in OpenAlex and arXiv, and in Crossref an entry's DOI that OpenAlex answers
with another DOI's record, through the lit plugin's `lit lookup` (lit spec §7, §7.1; references spec §3), on demand
only: it needs the network, which nothing else here does. --refresh [KEY ...] ignores the lookup's cache (for every
entry, or those keys), --skip KEY leaves an entry out of it, --list-uncited lists the entries nothing cites, and -v
also prints verified entries that carry a note.

Exit: 0 ok; 1 missing keys, or (with --lookup) a cited entry whose DOI or arXiv id leads to another record, or
a cited article in a journal OpenAlex knows that is a mismatch or not found; 2 error, or a lookup that couldn't
reach a service or failed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import KitError, find_lit, load_config  # noqa: E402

CITE_RE = re.compile(r"\\((?:[A-Za-z]*cite|Cite)[A-Za-z]*)\*?(?:\[[^\]]*\])*\{([^}]*)\}")  # not \DeclareAutoCiteCommand
NOT_CITATIONS = {"setcitestyle", "citestyle", "citetext"}  # style options, and natbib's free text around citations
NOT_IN_KEYS = set("#={}")                       # a macro's argument (#1) or an option is no key
ENTRY_RE = re.compile(r"@(\w+)\s*[{(]\s*([^,\s]+)\s*,")       # @type{key, ...} and @type(key, ...)
FIELD_RE = re.compile(r"(?:^|[\s,])(?:doi|url)\s*=", re.IGNORECASE)
NON_ENTRIES = {"comment", "string", "preamble"}
# \input{x}, \include{x}, \subfile{x}, and TeX's braceless \input x
INPUT_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}|\\input\s+([^\s{}\\%]+)")
# \newcommand, \renewcommand or \providecommand (starred too) with a plain value, such as \papertables in a talk
# made by scaffold.py new-talk
DEF_RE = re.compile(r"\\(?:(?:re)?newcommand|providecommand)\*?\s*\{?\\([A-Za-z]+)\}?\s*\{([^{}\\]*)\}")
BIBRES_RE = re.compile(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\])?\{([^}]+)\}")
GRAPHICS_RE = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\]\s*)*\{([^}]+)\}")
GRAPHICSPATH_RE = re.compile(r"\\graphicspath\s*\{((?:\s*\{[^{}]*\})+)\s*\}")
GRAPHIC_EXTS = ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps", ".mps", ".svg", ".PDF", ".PNG", ".JPG", ".JPEG")
GPATH = "@graphicspath"        # where a root folder's \graphicspath is kept among its macros (no macro has an @)


class Manuscript(NamedTuple):
    files: list[Path]       # every file reached, each once
    bibs: set[Path]         # .bib files the files name
    missing_bibs: list[str]  # named .bib files that exist nowhere
    unresolved: list[str]   # \input names that resolve to no file
    graphics: list = []     # files \includegraphics names, each once
    included_at: dict = {}  # a reached file or graphic -> [(the file that includes it, line)]
    unresolved_graphics: list = []  # \includegraphics names that resolve to no file
    unresolved_at: list = []  # (name, the file naming it, line) for every include that resolves to no file
    bib_order: list = []    # the .bib files in the order the files name them (bibs as a list)


def strip_comments(text: str) -> str:
    """Cut each line at its first unescaped % (preceded by an even number of backslashes)."""
    out = []
    for line in text.splitlines():
        for m in re.finditer(r"%", line):
            i = m.start()
            n = len(line[:i]) - len(line[:i].rstrip("\\"))
            if n % 2 == 0:
                line = line[:i]
                break
        out.append(line)
    return "\n".join(out)


def read(path: Path) -> str:
    return strip_comments(path.read_text(encoding="utf-8", errors="replace"))


def resolve(name: str, dirs: list[Path], ext: str) -> Path | None:
    """First existing file for a LaTeX file argument, tried with and without its extension."""
    for d in dirs:
        for cand in (d / name, d / f"{name}{ext}"):
            if cand.is_file():
                return cand.resolve()
    return None


def kpsewhich(name: str) -> str | None:
    """Path of a file that comes with the TeX distribution (such as IEEEabrv.bib), or None."""
    if not shutil.which("kpsewhich"):
        return None
    proc = subprocess.run(["kpsewhich", name], capture_output=True, text=True)
    return proc.stdout.strip() or None


def manuscript(repo: Path, globs: list[str], skip_dirs: frozenset = frozenset()) -> Manuscript:
    """The glob-matched files and every file they \\input or \\include, recursively, with the .bib files
    they name. LaTeX resolves an \\input from the folder of the file being compiled, so each chain is
    resolved from its root file's folder first; a file reached from two roots is read from both.
    Plain path macros (\\papertables) are expanded in \\input names. The walk repeats until the macros
    known for each root folder stop changing, so a macro defined in a file read later still counts.
    skip_dirs: folder names (archive folders) whose files are never roots and whose includes aren't followed."""
    roots = sorted({p.resolve() for g in globs for p in repo.glob(g) if p.is_file()
                    and not in_dirs(p.relative_to(repo), skip_dirs)})
    defs: dict[Path, dict[str, str]] = {}  # root folder -> plain macros defined along its chains
    while True:
        before = {k: dict(v) for k, v in defs.items()}
        doc = walk(repo, roots, defs, skip_dirs)
        if defs == before:
            return doc


def in_dirs(rel: Path, names: frozenset) -> bool:
    return any(d.lower() in names for d in rel.parts[:-1])


def walk(repo: Path, roots: list[Path], defs: dict[Path, dict[str, str]],
         skip_dirs: frozenset = frozenset()) -> Manuscript:
    files, seen, bibs, missing, unresolved = {}, set(), {}, [], []
    graphics, at, bad_graphics, bad_at = {}, {}, [], []
    real = repo.resolve()
    stack = [(r, r.parent) for r in reversed(roots)]
    while stack:
        f, root_dir = stack.pop()
        if (f, root_dir) in seen:
            continue
        seen.add((f, root_dir))
        files[f] = None
        if skip_dirs and real in f.parents and in_dirs(f.relative_to(real), skip_dirs):
            continue                                   # an archived file: reached, but its includes aren't followed
        text = read(f)
        known = defs.setdefault(root_dir, {})
        known.update(DEF_RE.findall(text))
        for m in GRAPHICSPATH_RE.finditer(text):
            known[GPATH] = "\n".join(re.findall(r"\{([^{}]*)\}", m.group(1)))
        dirs = [root_dir, f.parent, repo]
        where = os.path.relpath(f, repo)

        def line_of(m) -> int:
            return text.count("\n", 0, m.start()) + 1

        def expand(name: str) -> str:
            return re.sub(r"\\([A-Za-z]+)", lambda d: known.get(d.group(1), d.group(0)), name)

        for m in INPUT_RE.finditer(text):
            name = (m.group(1) or m.group(2)).strip()
            target = resolve(expand(name), dirs, ".tex")
            if target:
                stack.append((target, root_dir))
                at.setdefault(target, []).append((f, line_of(m)))
            else:
                unresolved.append(f"{name} (in {where})")
                bad_at.append((name, f, line_of(m)))
        gdirs = [root_dir / g for g in known.get(GPATH, "").split("\n") if g] + dirs
        for m in GRAPHICS_RE.finditer(text):
            name = m.group(1).strip()
            target = next((c.resolve() for d in gdirs for e in GRAPHIC_EXTS if (c := d / (expand(name) + e)).is_file()),
                          None)
            if target:
                graphics[target] = None
                at.setdefault(target, []).append((f, line_of(m)))
            else:
                bad_graphics.append(f"{name} (in {where})")
                bad_at.append((name, f, line_of(m)))
        for m in BIBRES_RE.finditer(text):
            for name in (n.strip() for n in m.group(1).split(",")):
                if not name or "://" in name:  # remote resources are not checked
                    continue
                bib = resolve(name, dirs, ".bib")
                system = None if bib else kpsewhich(name if name.endswith(".bib") else f"{name}.bib")
                if bib or system:
                    bibs[bib or Path(system)] = None
                else:
                    missing.append(f"{name} (named in {where})")
    return Manuscript(list(files), set(bibs), missing, unresolved, list(graphics), at, bad_graphics, bad_at,
                      list(bibs))


def cite_lists(text: str):
    """Each citation command's key list, as stripped items. The braces of a style setting (\\setcitestyle), of free
    text (\\citetext), or that hold another command are searched for the citations inside them."""
    pos = 0
    while m := CITE_RE.search(text, pos):
        if m.group(1) in NOT_CITATIONS or "\\" in m.group(2):
            pos = m.start(2)
            continue
        yield [k.strip() for k in m.group(2).split(",") if k.strip()]
        pos = m.end()


def keys_in(text: str) -> set[str]:
    """The keys that one file's text cites, its comments stripped first, as cited_keys reads each file. The kit's
    citation reminder reads an edit's text before and after with it."""
    keys = set()
    for items in cite_lists(strip_comments(text)):
        keys.update(k for k in items if k != "*" and not NOT_IN_KEYS & set(k))
    return keys


def cited_keys(files: list[Path]) -> set[str]:
    keys = set()
    for tex in files:
        keys |= keys_in(tex.read_text(encoding="utf-8", errors="replace"))
    return keys


def cites_everything(files: list[Path]) -> bool:
    """\\nocite{*}: every entry of the .bib is cited."""
    return any("*" in items for tex in files for items in cite_lists(read(tex)))


def bib_entries(bibs: list[Path]) -> dict[str, bool]:
    """key -> has DOI or URL."""
    entries = {}
    for bib in bibs:
        text = bib.read_text(encoding="utf-8", errors="replace")
        matches = [m for m in ENTRY_RE.finditer(text) if m.group(1).lower() not in NON_ENTRIES]
        for k, m in enumerate(matches):
            end = matches[k + 1].start() if k + 1 < len(matches) else len(text)
            entries[m.group(2)] = bool(FIELD_RE.search(text, m.end(), end))
    return entries


FIELD_NAME_RE = re.compile(r"[\s,]*([A-Za-z][\w-]*)\s*=\s*")
BARE_RE = re.compile(r"[^\s,#{}()\"]+")                        # a number, or the name of an @string
LETTERS = {"ss": "\u00df", "ae": "\u00e6", "AE": "\u00c6", "oe": "\u0153", "OE": "\u0152", "o": "\u00f8", "O": "\u00d8",
           "l": "\u0142", "L": "\u0141", "aa": "\u00e5", "AA": "\u00c5", "i": "i", "j": "j"}      # TeX's own letters


def field_value(text: str, i: int) -> tuple[str, int]:
    """A field's value from text[i:], and where it ends: {...} or "..." with the braces inside matched, a bare word, or
    several of them joined by #. A value that never closes ends with the text."""
    out = []
    while i < len(text):
        if text[i] in '{"':
            quoted, start, depth = text[i] == '"', i + 1, 0 if text[i] == '"' else 1
            i += 1
            while i < len(text) and not (text[i] == '"' and quoted and depth == 0):
                depth += (text[i] == "{") - (text[i] == "}")
                if depth == 0 and not quoted:
                    break
                i += 1
            out.append(text[start:i])
            i += 1
        else:
            m = BARE_RE.match(text, i)
            if not m:
                break
            out.append(m.group())
            i = m.end()
        m = re.compile(r"\s*#\s*").match(text, i)
        if not m:
            break
        i = m.end()
    return "".join(out), min(i, len(text))


def bib_fields(bibs: list[Path]) -> dict[str, dict[str, str]]:
    """key -> the entry's fields by their names in lower case, as they are written (plain() reads one as text). A later
    file's entry wins, as in bib_entries."""
    entries = {}
    for bib in bibs:
        text = bib.read_text(encoding="utf-8", errors="replace")
        matches = [m for m in ENTRY_RE.finditer(text) if m.group(1).lower() not in NON_ENTRIES]
        for k, m in enumerate(matches):
            body, i, fields = text[m.end():matches[k + 1].start() if k + 1 < len(matches) else len(text)], 0, {}
            while name := FIELD_NAME_RE.match(body, i):
                value, i = field_value(body, name.end())
                fields.setdefault(name.group(1).lower(), " ".join(value.split()))
            entries[m.group(2)] = fields
    return entries


def plain(value: str) -> str:
    """A field's value without its TeX: braces and commands gone, an accented letter as the letter alone."""
    text = re.sub(r"\\([uvHtcdbrk])\s*\{\\?(\w+)\}", r"\2", value)                 # \v{s}, \c{c}
    text = re.sub(r"\\[`'\"^~=.]\s*\{?\s*\\?([A-Za-z])\s*\}?", r"\1", text)         # \"u, \'{e}, \'{\i}
    text = re.sub(r"\\(" + "|".join(sorted(LETTERS, key=len, reverse=True)) + r")(?![A-Za-z])(?:\s+|\{\})?",
                  lambda m: LETTERS[m.group(1)], text)
    text = re.sub(r"\\[A-Za-z]+\*?\s*", "", text).replace("~", " ")
    return " ".join(re.sub(r"[{}$\\]", "", text).split())


LIT_MISSING = ("check_bib: ERROR: the lookup needs the lit plugin (research-kit marketplace); install it, run "
               "<lit>/bin/lit setup, or set LIT_HOME")


def run_lit(lit_dir: Path, payload: dict) -> int:
    """Run `lit lookup` (lit spec §7) with the payload on stdin and lit's stderr passed through, then write lit's
    stdout here, so the order of lines is unchanged. lit's tests replace this function with an in-process call."""
    sys.stdout.flush()
    proc = subprocess.run([str(Path(lit_dir) / "bin" / "lit"), "lookup"], input=json.dumps(payload),
                          stdout=subprocess.PIPE, text=True, encoding="utf-8",
                          env={**os.environ, "LIT_PYTHON": sys.executable})
    sys.stdout.write(proc.stdout)
    sys.stdout.flush()
    return proc.returncode


def print_without_copy(project: Path, cited: set[str]) -> None:
    """One line when cited references have no stored copy (source library spec §6). It never changes the exit code, also
    when the library can't be read."""
    try:
        from source_refs import without_copy
        bare, unsure, why = without_copy(project, cited)
    except (KitError, OSError) as e:
        print(f"check_bib: warning: stored copies not checked: {e}", file=sys.stderr)
        return
    if n := len(bare):
        print(f"no stored copy: {n} cited reference{'' if n == 1 else 's'} (sources.py check lists them)")
    if n := len(unsure):
        print(f"stored copies not checked: {n} cited reference{'' if n == 1 else 's'} whose file can't be opened in "
              f"lit's collection: {why}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", type=Path, default=Path.cwd())
    ap.add_argument("--lookup", action="store_true",
                    help="also look the cited entries up in OpenAlex and arXiv, and in Crossref an entry's DOI "
                         "that OpenAlex answers with another DOI's record")
    ap.add_argument("--refresh", nargs="*", metavar="KEY", help="with --lookup: ignore the cache (for these keys)")
    ap.add_argument("--skip", action="extend", nargs="+", default=[], metavar="KEY",
                    help="with --lookup: never look this entry up")
    ap.add_argument("--list-uncited", action="store_true", help="with --lookup: list the entries nothing cites")
    ap.add_argument("-v", "--verbose", action="store_true", help="with --lookup: print verified entries' notes")
    a = ap.parse_args(argv)
    if not a.lookup and (a.refresh is not None or a.skip or a.list_uncited or a.verbose):
        ap.error("--refresh, --skip, --list-uncited and -v go with --lookup")
    try:
        cfg = load_config(a.project)
        paper = a.project / cfg["paper_dir"]
        paper_globs = cfg["lint"]["paper"]["globs"]
        doc = manuscript(paper, paper_globs) if paper.is_dir() else Manuscript([], set(), [], [])
        if paper.is_dir() and not doc.files:
            raise KitError(f"no files match lint.paper.globs {paper_globs} in {paper}")
        talks = manuscript(a.project, cfg["lint"]["slides"]["globs"])
        if doc.missing_bibs or talks.missing_bibs:
            raise KitError("named .bib not found: " + "; ".join(doc.missing_bibs + talks.missing_bibs))
        # none named: the .bib files beside the manuscript's own files; slides fall back to the paper's
        paper_bibs = doc.bibs or {b.resolve() for f in doc.files for b in f.parent.glob("*.bib")}
        slide_bibs = talks.bibs or paper_bibs
        cited_paper, cited_slides = cited_keys(doc.files), cited_keys(talks.files)
        for name in doc.unresolved + talks.unresolved:
            print(f"check_bib: warning: \\input {name} not found; citations in it are not checked",
                  file=sys.stderr)
        if not paper_bibs and not slide_bibs:
            if cited_paper or cited_slides:
                raise KitError(f"{len(cited_paper | cited_slides)} citation keys but no .bib file named by "
                               f"or beside the manuscript in {paper}")
            print("no citations, no .bib: ok")
            return 0
        if cited_slides and not slide_bibs:
            raise KitError(f"the slides cite {len(cited_slides)} keys but no .bib file is named or found")
        paper_entries, slide_entries = bib_entries(sorted(paper_bibs)), bib_entries(sorted(slide_bibs))
    except KitError as e:
        print(f"check_bib: ERROR: {e}", file=sys.stderr)
        return 2
    used = {**slide_entries, **paper_entries}
    for key in sorted(k for k, ok in used.items() if not ok):
        print(f"no DOI or URL: {key}")
    missing = [f"{k}" for k in sorted(cited_paper - paper_entries.keys())] + \
              [f"{k} (slides)" for k in sorted(cited_slides - slide_entries.keys())]
    for key in missing:
        print(f"missing from .bib: {key}")
    print_without_copy(a.project, cited_paper | cited_slides)
    code = 1 if missing else 0
    if not a.lookup:
        return code
    paper_order = doc.bib_order if doc.bibs else sorted(paper_bibs)
    slide_order = talks.bib_order if talks.bibs else paper_order
    try:
        lit = find_lit()
    except OSError as e:
        print(f"check_bib: ERROR: couldn't look for the lit plugin: {e}", file=sys.stderr)
        return 2
    if lit is None:
        print(LIT_MISSING, file=sys.stderr)
        return 2
    payload = {"project": str(Path(a.project).resolve()),
               "lists": [[str(f) for f in paper_order], [str(f) for f in slide_order]],
               "cited": sorted(cited_paper | cited_slides),
               "cite_all": cites_everything(doc.files) or cites_everything(talks.files),
               "skip": a.skip, "refresh": a.refresh, "list_uncited": a.list_uncited, "verbose": a.verbose}
    try:
        found = run_lit(lit, payload)
    except OSError as e:
        print(f"check_bib: ERROR: the lookup failed: {e}", file=sys.stderr)
        return 2
    if found not in (0, 1, 2):
        print(f"check_bib: ERROR: the lookup failed: lit exited {found}", file=sys.stderr)
        return 2
    return max(code, found)


if __name__ == "__main__":
    raise SystemExit(main())
