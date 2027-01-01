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
import source_collection as collection  # noqa: E402
from check_bib import bib_fields, cited_keys, cites_everything, manuscript, plain  # noqa: E402
from kitlib import KitError, load_config, report_files  # noqa: E402
from source_files import clean_url  # noqa: E402
from source_library import PDFS, Library, Refused, is_main, is_reason, merged, slug  # noqa: E402

MAP_RE = re.compile(r"^\s*[-*+]\s+`([^`\s]+)`(.*)$", re.M)
STATUS_RE = re.compile(r"\b(unread|skimmed|read)\b", re.I)        # in an entry's last part
DASH_RE = re.compile(r"\s(?:\u2014|\u2013|--?)\s")
BIBLIOGRAPHY_RE = re.compile(r"^bibliography:[ \t]*(.*(?:\n[ \t]*-[ \t].*)*)", re.M)        # a report's front matter
NOT_ATTACHED = "{}/ isn't attached"
UNSEEN = "can't be opened in lit's collection"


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


def said_of(state: str, more: str) -> str:
    """What there is to say of a file that lit's collection has, or that couldn't be looked for there."""
    if state == "arriving":
        return f"in lit's collection since {more[:10]}, not synced here yet"
    return f"{UNSEEN}: {more}" if state == "unchecked" else "in lit's collection"


def two_files(found) -> str:
    """Why a name that two other computers gave to two files has no file here: each (sha256, its path or None, (its
    state, what there is to say of it)), named by its SHA-256 (collection wiring spec §4.2)."""
    return "the name of two files of two computers: " + "; ".join(
        f"{s}: {path or said_of(*it)}" for s, path, it in found)


class Copy(NamedTuple):
    """A reference's copy: `state` is here, elsewhere (another computer's), settled (its loss was settled, the reason in
    `what`), none (with the reason in `what`), lost, link, changed (its file here has other bytes than this computer
    stored), or "" when it never had one. Of lit's collection: collected (it is only there), arriving (not synced here
    yet; `more` is since when), gone (from there, or not synced back yet), unchecked (it couldn't be looked for; `more`
    says why), or two (its name is one that two other computers gave to two files, each of which would be its copy, and
    this computer has no file of that name: it has a copy, and no path; `more` names both). `path`: where it can be
    opened here."""
    state: str
    what: str = ""
    path: Path | None = None
    more: str = ""

    @property
    def settled(self) -> bool:
        return self.state in ("here", "elsewhere", "settled", "none", "collected", "arriving", "two")

    @property
    def wanted(self) -> bool:
        """Whether a file has to be got: not for one that is here with other bytes, or that couldn't be looked for."""
        return not self.settled and self.state not in ("changed", "unchecked")


def part(name: str) -> str:
    """What part of a key's file a name is (appendix, old-1), "" for the reference itself."""
    return Path(name).stem.lower().partition("--")[2]


def is_copy(name: str, its_key: str, key: str, part: str | None) -> bool:
    """Whether a file, by its name and the key in its rows, is a key's copy, or that part of it."""
    named = name.startswith(f"{PDFS}/") and re.fullmatch(re.escape(stem_for(key, part).lower()) + r"(-\d+)?",
                                                         Path(name).stem.lower())
    return bool(its_key == key and (named or not part and is_main(name, key)) or named and not its_key)


def stem_for(key: str, part: str | None) -> str:
    return slug(key) + (f"--{slug(part)}" if part else "")


class Shelf:
    """What the library has, worked out each time from the rows, this computer's record and the files (spec §3), never
    written. A file here is `stored` when a row has its (name, sha256), else new. Each (file, sha256) that this
    computer stored and neither settled nor replaced explicitly (record.own) is, in `state`: stored (those bytes are at
    that name); changed (other bytes are there); moved (the name is empty, and the bytes
    are at another name here); replaced (the bytes are nowhere here, but the same key and part has a file of this
    computer's stored here; a file without a key never is); dead (a link to nothing is there); or lost. A row
    of another (file, sha256) whose bytes aren't at its name here is settled (this computer settled it, or a reason row
    names it) or `elsewhere`, another computer's.

    Of a project that uses lit's collection (collection wiring spec §4.2), an own pair whose bytes no file in the
    folders has is collected (it is there, and counts as stored), arriving, gone (listed with the lost ones) or
    unchecked (it couldn't be looked for, so it is never called lost); another computer's row is the first two, or
    unchecked when the file is there and can't be read. `there` has these pairs, each with its state and what there is
    to say of it; `apart`: the names in `files` whose file is only in the collection."""

    def __init__(self, lib: Library):
        rec = lib.record
        self.files, self.odd = lib.files(), lib.odd_names
        self.pairs, self.collected, self.shared = lib.pairs(), lib.collected(), lib.shared
        only = {*self.collected.values()}
        self.apart = {n for n, p in self.files.items() if p in only}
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
        self.aside = self.set_aside_names()
        self.keyed = {it: lib.known(*it).get("key", "") for it in self.pairs} if self.aside else {}
        where: dict[str, list[str]] = {}
        for n, sha in sorted(self.shas.items()):
            where.setdefault(sha, []).append(n)
        self.state: dict[tuple[str, str], tuple[str, str]] = {}
        self.there: dict[tuple[str, str], tuple[str, str]] = {}
        for name, sha in own:
            if (n := at.get(fold(name))) and self.shas.get(n) == sha:
                self.state[name, sha] = ("collected" if n in self.apart else "stored", n)
        for name, sha in own:
            n = at.get(fold(name))
            if (name, sha) in self.state:
                continue
            if n in self.dead:
                self.state[name, sha] = ("dead", n)
            elif n and n not in self.apart:
                self.state[name, sha] = ("changed", n)
            elif sha in where:
                self.state[name, sha] = ("moved", where[sha][0])
            elif (found := self.in_collection(lib, name, sha))[0] in ("collected", "arriving", "unchecked"):
                self.state[name, sha], self.there[name, sha] = (found[0], name), found
            else:
                m = self.replacement(lib, name, sha)
                self.state[name, sha] = ("replaced", m) if m else (found[0] or "lost", name)
        self.lost = {it: lib.known(*it) for it, (st, _) in self.state.items() if st in ("lost", "gone")}
        self.changed = sorted({n for st, n in self.state.values() if st == "changed"})
        self.replaced = {it: m for it, (st, m) in self.state.items() if st == "replaced"}
        self.settled: dict[tuple[str, str], str] = {}
        self.elsewhere: dict[tuple[str, str], dict] = {}
        for it in sorted({*self.rows, *rec.dropped}):
            if it in rec.own or self.shas.get(it[0]) == it[1]:
                continue
            if (found := self.in_collection(lib, *it))[0] in ("collected", "arriving", "unchecked"):
                self.there[it] = found
            elif it in rec.dropped or it in self.reasons:
                self.settled[it] = self.reasons[it]["note"] if it in self.reasons else rec.dropped[it]
            else:
                self.elsewhere[it] = merged(self.rows[it])
        mine = {n for n, _ in rec.own}
        self.two: dict[str, list] = {}                      # other computers' pairs in `there`, by a name not of mine
        for (n, s), it in sorted(self.there.items()):
            if n not in mine:
                self.two.setdefault(n, []).append((s, self.collected.get((n, s)), it))
        self.copies: dict[str, Copy] = {}
        self.by_name: dict[str, tuple[str, Copy]] = {}
        for name, row in sorted(self.known.items(), key=lambda x: (
                x[0] in self.apart and 1 + ((x[0], self.shas[x[0]]) not in rec.own), x[0])):      # the nearest first
            sha = self.shas.get(name, row.get("sha256", ""))
            state = "lost" if name in self.dead else "link" if name in self.links else \
                "collected" if name in self.apart else "here"
            copy = Copy(state, name, None if name in self.dead else self.files[name])
            self.copy_of(lib, name, sha, copy)
            if name not in self.links and name not in self.changed:
                self.name_only(name, sha, row, copy)
        for kind, state in (("moved", "here"), ("changed", "changed")):
            for it, (st, n) in self.state.items():
                if st == kind:
                    self.copy_of(lib, *it, Copy(state, n, self.files[n]))
        for kind in ("collected", "arriving", "unchecked"):
            for (name, sha), (st, more) in self.there.items():
                if st == kind:
                    copy, theirs = Copy(st, name, self.collected.get((name, sha)), more), self.two.get(name, [])
                    self.copy_of(lib, name, sha, copy, theirs)
                    stem = Path(name).stem.lower()
                    self.name_only(name, sha, lib.known(name, sha), self.one_name(name, copy, [
                        x for x in theirs if not (ks := self.keys(lib, name, x[0])) or any(
                            slug(k).lower() == stem for k in ks)]))
        for kind in ("gone", "lost"):
            for it, (st, n) in self.state.items():
                if st == kind:
                    self.copy_of(lib, *it, Copy(st, n))
        for found, state in ((self.settled, "settled"), (self.elsewhere, "elsewhere")):
            for it, what in found.items():
                self.copy_of(lib, *it, Copy(state, what if state == "settled" else it[0]))
        for row in lib.rows or ():
            if is_reason(row) and not row["file"] and row["key"]:            # `none <key>`: a part's never counts
                self.copies.setdefault(row["key"], Copy("none", row["note"]))
        for key, why in sorted(rec.reasons.items()):                         # a private key's, in the record only
            self.copies.setdefault(key, Copy("none", why))

    def copy_of(self, lib: Library, name: str, sha: str, copy: Copy, theirs=()) -> None:
        """A file as the copy of each key that it is the main file of, unless the key has a copy already. `theirs`: the
        other computers' files of its name (two), when this computer has none of that name; when two of them would be
        the key's copy, by their rows' key or, without one, by the name (name_only), the key's copy has no file
        (one_name)."""
        for key in self.keys(lib, name, sha):
            if is_main(name, key) and self.current(sha, key):
                by_name = Path(name).stem.lower() == slug(key).lower()
                rivals = [x for x in theirs if self.current(x[0], key) and (
                    key in (ks := self.keys(lib, name, x[0])) or not ks and by_name)]
                self.copies.setdefault(key, self.one_name(name, copy, rivals))

    @staticmethod
    def one_name(name: str, copy: Copy, rivals: list) -> Copy:
        """The copy; or, when two files of two other computers that have its name would each be the copy, a copy
        without a path, whose reason names both, as a command that takes the name refuses it (collection wiring spec
        §4.2)."""
        return Copy("two", name, None, two_files(rivals)) if len(rivals) > 1 else copy

    def name_only(self, name: str, sha: str, row: dict, copy: Copy) -> None:
        """A file in pdfs/ whose rows have no key, by the key that its name can be."""
        if name.startswith(f"{PDFS}/") and not row.get("key"):
            self.by_name.setdefault(Path(name).stem.lower(), (sha, copy))

    def in_collection(self, lib: Library, name: str, sha: str) -> tuple[str, str]:
        """(collected, arriving, gone or unchecked, what there is to say) of a (file, sha256) whose bytes no file in the
        folders has; ("", "") when lit's collection has nothing to do with it. This computer's own that couldn't be
        looked for is unchecked: when its record says that it is in the collection, or when the collection's folder
        can't be reached, so that no one can say that it isn't there."""
        own = lib.record.own.get((name, sha))
        if (name, sha) not in self.pairs or sha in self.shared.had:
            return "", ""
        if self.shared.state != collection.IN:
            unsure = own and self.shared.state and (own.get("collected") or
                                                    self.shared.state == collection.UNREACHABLE)
            return ("unchecked", self.shared.why) if unsure else ("", "")
        found = self.shared.files.get(sha, collection.Stored(""))
        if found.state == collection.HERE:
            return "collected", ""
        if found.state == collection.ARRIVING:
            return "arriving", found.first
        if found.state in (collection.GONE, collection.NO):
            return ("gone", "") if own and (own.get("collected") or found.state == collection.GONE) else ("", "")
        return ("unchecked", "it is there, and can't be read here") if found.state else ("", "")

    def set_aside_names(self) -> dict[str, dict[str, int]]:
        """Each <stem> of the names <stem>--old-<n> that `--replace` gave, on any computer: its files by their sha256,
        each with its highest n. Only for a project that uses lit's collection: in another, a file set aside elsewhere
        is this computer's copy still."""
        out: dict[str, dict[str, int]] = {}
        for name, sha in self.pairs if self.shared.state == collection.IN else ():
            if m := re.fullmatch(r"(.+)--old-(\d+)", Path(name).stem.lower()):
                was = out.setdefault(m.group(1), {})
                was[sha] = max(was.get(sha, 0), int(m.group(2)))
        return out

    def current(self, sha: str, key: str, part: str | None = None) -> bool:
        """Whether a file of a key, or of a part of it, is its copy now: of the key's files, the one whose highest
        --old-<n> is the lowest, a file without one counting as 0 (collection wiring spec §4.2)."""
        old = self.aside.get(stem_for(key, part).lower(), {})
        return not old.get(sha) or old[sha] <= min(
            old.get(s, 0) for (n, s), its in self.keyed.items() if s == sha or is_copy(n, its, key, part))

    def keys(self, lib: Library, name: str, sha: str) -> list[str]:
        """Every key that the rows of a (file, sha256), or this computer's record of it, give it."""
        mine = lib.record.names.get((name, sha)) or lib.record.storing.get((name, sha)) or {}
        found = {r["key"] for r in self.rows.get((name, sha), ())} | {str(mine.get("key") or "")}
        return sorted(found - {""})

    def replacement(self, lib: Library, name: str, sha: str) -> str:
        """The file of this computer's, stored here, that replaces a (file, sha256) of a key whose bytes are nowhere
        here: one of the same key and part. A link is no identity: a file without a key is never replaced. "" for
        none."""
        keys = set(self.keys(lib, name, sha))
        for (m, s), (st, n) in sorted(self.state.items()):
            if keys and st in ("stored", "collected") and (m, s) != (name, sha) and keys & set(self.keys(lib, m, s)) \
                    and part(m) == part(name):
                return n
        return ""

    def copy(self, key: str) -> Copy:
        """A reference's copy: by the key in a row, else by a file in pdfs/ that has the key's name. A link in the
        library is no stored copy: `link` while it leads to a file, `lost` once it leads nowhere."""
        found, (sha, named) = self.copies.get(key, Copy("")), self.by_name.get(slug(key).lower(), ("", Copy("")))
        if not self.current(sha, key):
            return found
        nearest = ("here", "collected", "arriving", "unchecked")
        return min(found, named, key=lambda c: nearest.index(c.state) if c.state in nearest else len(nearest))


def without_copy(project: Path, keys: set[str]) -> tuple[list[str], list[str], str]:
    """(of some keys, those with neither a copy nor a reason; those whose copy couldn't be looked for in lit's
    collection; why it couldn't), for check_bib.py's line. It writes nothing."""
    lib = Library(project)
    lib.read_record()
    lib.read_index(save=False)
    shelf = Shelf(lib)
    unsure = {k: c.more for k in sorted(keys) if (c := shelf.copy(k)).state == "unchecked"}
    return sorted(k for k in keys if shelf.copy(k).wanted), list(unsure), next(iter(unsure.values()), "")
