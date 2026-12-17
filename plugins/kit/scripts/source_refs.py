"""The references whose sources the library should have (source library spec §4.5): the keys that the manuscript, the
slides and the reports cite, as check_bib.py reads them; what their .bib entries say; the entries of notes/lit/map.md
that were read; and, against the library's files, index and record, where each one's copy is. What can't be read is
named: a check that missed the manuscript never says ok."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_bib import bib_fields, cited_keys, cites_everything, manuscript, plain  # noqa: E402
from kitlib import KitError, load_config, report_files  # noqa: E402
from source_files import clean_url  # noqa: E402
from source_library import PDFS, Library, Refused, is_main, is_reason, merged, slug  # noqa: E402

MAP_RE = re.compile(r"^\s*[-*+]\s+`([^`\s]+)`(.*)$", re.M)
STATUS_RE = re.compile(r"\b(unread|skimmed|read)\b", re.I)        # in an entry's last part
DASH_RE = re.compile(r"\s(?:\u2014|\u2013|--?)\s")
BIBLIOGRAPHY_RE = re.compile(r"^bibliography:[ \t]*(.*(?:\n[ \t]*-[ \t].*)*)", re.M)        # a report's front matter
NOT_ATTACHED = "{}/ isn't attached"


class References(NamedTuple):
    cited: dict[str, str]           # key -> where: cited, or its status in map.md
    entries: dict[str, dict]        # key -> its .bib entry's fields
    gaps: list[str]                 # what couldn't be read
    unattached: str                 # the paper folder that isn't there, or ""


def paper_of(lib: Library, cfg: dict) -> Path:
    """The paper's folder: here, or the main checkout's, since a linked worktree has none."""
    here = lib.project / cfg["paper_dir"]
    return here if here.is_dir() else lib.home / cfg["paper_dir"]


def report_bibs(project: Path, report: Path, text: str) -> list[Path]:
    """The .bib files a Markdown report names in its front matter (`bibliography:`), else those beside it."""
    head = text.split("\n---", 1)[0] if text.startswith("---") else ""
    m = BIBLIOGRAPHY_RE.search(head)
    names = re.findall(r"[^\s,\[\]\"']+\.bib", m.group(1)) if m else []
    found = [d / n for n in names for d in (report.parent, project) if (d / n).is_file()]
    return found or sorted(report.parent.glob("*.bib"))


def read_map(lib: Library) -> dict[str, str]:
    """notes/lit/map.md's entries with their status: skimmed or read. An unread one needs no copy yet."""
    path = lib.own / "map.md"
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    found = ((key, STATUS_RE.search(DASH_RE.split(rest)[-1])) for key, rest in MAP_RE.findall(text))
    return {key: m.group(1).lower() for key, m in found if m and m.group(1).lower() != "unread"}


def references(lib: Library, quiet: bool = False) -> References:
    """Every reference that should have a copy, and every .bib entry in use. In a linked worktree the manuscript is the
    main checkout's, and the slides are both checkouts'."""
    cfg = load_config(lib.project)
    paper, gaps, keys, bibs, docs = paper_of(lib, cfg), [], set(), {}, []
    unattached = "" if paper.is_dir() else cfg["paper_dir"]
    if unattached:
        gaps.append(f"the manuscript's references ({NOT_ATTACHED.format(unattached)})")
    else:
        doc = manuscript(paper, cfg["lint"]["paper"]["globs"])
        if not doc.files:
            gaps.append(f"the manuscript's references (no file matches lint.paper.globs in {paper})")
        beside = {b.resolve(): None for f in doc.files for b in sorted(f.parent.glob("*.bib"))}
        bibs.update(dict.fromkeys(doc.bib_order) or beside)
        docs.append((doc, True))
    for base in dict.fromkeys((lib.home, lib.project)):
        talks = manuscript(base, cfg["lint"]["slides"]["globs"])
        bibs.update(dict.fromkeys(talks.bib_order))
        docs.append((talks, base == lib.home))
    for doc, whole in docs:                        # a worktree's slides name the paper's .bib, which isn't there
        keys |= cited_keys(doc.files)
        gaps += [f"the entries of a .bib that isn't there: {name}" for name in doc.missing_bibs if whole]
        for name in doc.unresolved if whole and not quiet else ():
            print(f"sources: warning: \\input {name} not found; citations in it are not checked", file=sys.stderr)
    entries = bib_fields(list(bibs))
    if any(cites_everything(doc.files) for doc, _ in docs):
        keys |= entries.keys()                     # \nocite{*}
    for report in report_files(lib.project, cfg):
        text = report.read_text(encoding="utf-8", errors="replace")
        mine = bib_fields(report_bibs(lib.project, report, text))
        entries = {**mine, **entries}
        keys |= {k for k in mine if re.search(rf"@\{{?{re.escape(k)}(?![\w-]|[:.#$%&+?<>~/]\w)", text)}
    return References({**read_map(lib), **dict.fromkeys(keys, "cited")}, entries, gaps, unattached)


def entry_of(refs: References, key: str) -> dict:
    """A key's .bib entry. Without one, the paper that isn't attached is an error (exit 2); else the key is refused."""
    if key in refs.entries:
        return refs.entries[key]
    if refs.unattached:
        raise KitError(f"{key}: {NOT_ATTACHED.format(refs.unattached)}, so the manuscript's .bib can't be read; attach "
                       "it (scaffold.py attach-paper, in the main checkout) and run this again, or store the file with "
                       "--name until then")
    raise Refused(f"{key} is in no .bib that the manuscript, the slides or a report uses: add its entry first, or "
                  "store the file with --name")


def link(entry: dict) -> str:
    """Where an entry says its source is: its DOI's link, else its URL."""
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", plain(entry.get("doi", "")), flags=re.I)
    return clean_url(doi) or clean_url(entry.get("url", "").replace("\\", ""))


class Copy(NamedTuple):
    """A reference's copy: `state` is here, elsewhere (another computer's), settled (its loss was settled, the reason in
    `what`), none (with the reason in `what`), lost, link, changed (its file here has other bytes than this computer
    stored), or "" when it never had one."""
    state: str
    what: str = ""

    @property
    def settled(self) -> bool:
        return self.state in ("here", "elsewhere", "settled", "none")


def part(name: str) -> str:
    """What part of a key's file a name is (appendix, old-1), "" for the reference itself."""
    return Path(name).stem.lower().partition("--")[2]


class Shelf:
    """What the library has, worked out each time from the rows, this computer's record and the files (spec §3), never
    written. A file here is `stored` when a row has its (name, sha256), else new. Each (file, sha256) that this
    computer stored and neither settled nor replaced explicitly (record.own) is, in `state`: stored (those bytes are at
    that name); changed (other bytes are there); moved (the name is empty, and the bytes
    are at another name here); replaced (the bytes are nowhere here, but the same key and part has a file of this
    computer's stored here; a file without a key never is); dead (a link to nothing is there); or lost. A row
    of another (file, sha256) whose bytes aren't at its name here is settled (this computer settled it, or a reason row
    names it) or `elsewhere`, another computer's."""

    def __init__(self, lib: Library):
        rec = lib.record
        self.files, self.odd = lib.files(), lib.odd_names
        self.links = {n for n, p in self.files.items() if p.is_symlink()}      # no stored copy, whatever they lead to
        self.dead = {n for n in self.links if not self.files[n].exists()}
        self.shas = {n: lib.sha_of(p) for n, p in self.files.items() if n not in self.dead}
        self.rows: dict[tuple[str, str], list[dict]] = {}
        for r in lib.rows or ():
            if not is_reason(r):
                self.rows.setdefault((r["file"], r["sha256"]), []).append(r)
        self.reasons = {}
        for r in lib.rows or ():
            if is_reason(r) and r["file"]:
                self.reasons.setdefault((r["file"], r["sha256"]), r)
        fold = str.lower if lib.caseless else str                              # cases apart, where the disk tells them
        at = {fold(n): n for n in self.files}
        own = sorted(rec.own)
        self.known = {n: lib.known(n, sha) for n, sha in self.shas.items()}
        self.known |= {n: lib.known(*it) for it in own if (n := at.get(fold(it[0]))) in self.dead}   # a link to nothing
        self.stored = {n for n, sha in self.shas.items() if (n, sha) in self.rows}
        where: dict[str, list[str]] = {}
        for n, sha in sorted(self.shas.items()):
            where.setdefault(sha, []).append(n)
        self.state: dict[tuple[str, str], tuple[str, str]] = {}
        for name, sha in own:
            if (n := at.get(fold(name))) and self.shas.get(n) == sha:
                self.state[name, sha] = ("stored", n)
        for name, sha in own:
            n = at.get(fold(name))
            if (name, sha) in self.state:
                continue
            if n in self.dead:
                self.state[name, sha] = ("dead", n)
            elif n:
                self.state[name, sha] = ("changed", n)
            elif sha in where:
                self.state[name, sha] = ("moved", where[sha][0])
            else:
                m = self.replacement(lib, name, sha)
                self.state[name, sha] = ("replaced", m) if m else ("lost", name)
        self.lost = {it: lib.known(*it) for it, (st, _) in self.state.items() if st == "lost"}
        self.changed = sorted({n for st, n in self.state.values() if st == "changed"})
        self.replaced = {it: m for it, (st, m) in self.state.items() if st == "replaced"}
        self.settled: dict[tuple[str, str], str] = {}
        self.elsewhere: dict[tuple[str, str], dict] = {}
        for it in sorted({*self.rows, *rec.dropped}):
            if it in rec.own or self.shas.get(it[0]) == it[1]:
                continue
            if it in rec.dropped or it in self.reasons:
                self.settled[it] = self.reasons[it]["note"] if it in self.reasons else rec.dropped[it]
            else:
                self.elsewhere[it] = merged(self.rows[it])
        self.copies: dict[str, Copy] = {}
        self.by_name: dict[str, str] = {}
        for name, row in sorted(self.known.items()):
            for key in self.keys(lib, name, self.shas.get(name, row.get("sha256", ""))):
                if is_main(name, key):
                    state = "lost" if name in self.dead else "link" if name in self.links else "here"
                    self.copies.setdefault(key, Copy(state, name))
        for kind, state in (("moved", "here"), ("changed", "changed"), ("lost", "lost")):
            for it, (st, n) in self.state.items():
                for key in self.keys(lib, *it) if st == kind else ():
                    if is_main(it[0], key):
                        self.copies.setdefault(key, Copy(state, n))
        for found, state in ((self.settled, "settled"), (self.elsewhere, "elsewhere")):
            for it, what in found.items():
                for key in self.keys(lib, *it):
                    if is_main(it[0], key):
                        self.copies.setdefault(key, Copy(state, what if state == "settled" else it[0]))
        for row in lib.rows or ():
            if is_reason(row) and not row["file"] and row["key"]:            # `none <key>`: a part's never counts
                self.copies.setdefault(row["key"], Copy("none", row["note"]))
        for key, why in sorted(rec.reasons.items()):                         # a private key's, in the record only
            self.copies.setdefault(key, Copy("none", why))
        for name, row in self.known.items():
            if name.startswith(f"{PDFS}/") and not row.get("key") and name not in self.links and \
                    name not in self.changed:
                self.by_name.setdefault(Path(name).stem.lower(), name)

    def keys(self, lib: Library, name: str, sha: str) -> list[str]:
        """Every key that the rows of a (file, sha256), or this computer's record of it, give it."""
        mine = lib.record.names.get((name, sha)) or {}
        found = {r["key"] for r in self.rows.get((name, sha), ())} | {str(mine.get("key") or "")}
        return sorted(found - {""})

    def replacement(self, lib: Library, name: str, sha: str) -> str:
        """The file of this computer's, stored here, that replaces a (file, sha256) of a key whose bytes are nowhere
        here: one of the same key and part. A link is no identity: a file without a key is never replaced. "" for
        none."""
        keys = set(self.keys(lib, name, sha))
        for (m, s), (st, n) in sorted(self.state.items()):
            if keys and st == "stored" and (m, s) != (name, sha) and keys & set(self.keys(lib, m, s)) \
                    and part(m) == part(name):
                return n
        return ""

    def copy(self, key: str) -> Copy:
        """A reference's copy: by the key in a row, else by a file in pdfs/ that has the key's name. A link in the
        library is no stored copy: `link` while it leads to a file, `lost` once it leads nowhere."""
        found = self.copies.get(key, Copy(""))
        name = self.by_name.get(slug(key).lower())
        return Copy("here", name) if name and found.state != "here" else found


def without_copy(project: Path, keys: set[str]) -> list[str]:
    """Of some keys, those with neither a copy nor a reason, for check_bib.py's line. It writes nothing."""
    lib = Library(project)
    lib.read_record()
    lib.read_index(save=False)
    shelf = Shelf(lib)
    return sorted(k for k in keys if not shelf.copy(k).settled and shelf.copy(k).state != "changed")
