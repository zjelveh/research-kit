#!/usr/bin/env python3
"""The project's library of sources (source library spec): every document that is cited or relied on, downloaded by
Claude or given by the user, is kept in notes/lit/, never only in a temporary folder.

  sources.py where [--inbox [NAME]]
      make the folders and print the full path of notes/lit/sources/, the main checkout's in a linked worktree; with
      --inbox, of notes/lit/inbox/, and with a NAME a new, empty file there for a download, never one of the library's:
      f=$(kit sources.py where --inbox <name>.pdf) || exit 1; curl -fL -o "$f" <url> && kit sources.py add "$f" ...
  sources.py add <file> (--key K [--part P] | --name N) [--url U] [--title T] [--origin user] [--private] [--replace]
                 [--anyway]
      store a copy of a file: as notes/lit/pdfs/<key>.<ext> when a reference cites it, else as
      notes/lit/sources/<name>.<ext>; it never overwrites a file. One that is in either folder already is recorded
      there, and renamed. A download that `where --inbox` named goes once it is stored. --part: an appendix or a
      supplement of K.
      --private: no row in the committed index. --replace: K's file is set aside as <key>--old-<n>. --anyway: store it
      though it looks like an error page, can't be read, or doesn't show K's title
  sources.py index
      write a row for every file in the two folders that has none
  sources.py none <key> --why <text>
      record that a reference has no copy, and why (ask the user first); or, with a file's name such as
      sources/x.pdf, that a lost file is gone for good
  sources.py check [KEY ...]
      what has no stored copy, was lost, isn't in the index, or waits in the inbox; with keys, each one's copy
  sources.py needs
      write notes/lit/inbox/needs_download.md: the references without a copy, for the user to download there
  sources.py strays [--all] [--names] [--ignore <path>]
      documents that exist only in a temporary folder of this session, or of --all the project's sessions
  sources.py private
      print the SHA-256 of each file that this computer holds as private, one a line: what lit's collection leaves
      out (lit collection add --skip-list)

Every command takes --project P (default: the current folder, or one above it). None uses the network. The files stay
out of git; the index, notes/lit/sources.csv, is committed. Exit: 0 ok, 1 something to fix, 2 error. """
from __future__ import annotations

import argparse
import contextlib
import os
import re
import shlex
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_bib import plain  # noqa: E402
from kitlib import KitError, atomic_write, git  # noqa: E402
from source_files import (clean_url, extension, kind, left_out, page, private_link, refusal, sha256,  # noqa: E402
                          title_check)
from source_library import (COLUMNS, INBOX, INDEX, LIT, NAME_MAX, PDFS, SOURCES, Library, Refused,  # noqa: E402
                            NONE, git_env, is_main, new_row, placed, same_file, slug, today)
from source_refs import References, Shelf, entry_of, link, references  # noqa: E402

NEEDS = "needs_download.md"
DOWNLOAD = ".web-"                       # a download of Claude's in the inbox, named by `where --inbox`
LINK_HERE = ("a link in this worktree's own folder, not a stored copy: replace it with the file it leads to "
             "(`index` then moves that to the main checkout), or remove it")
UNFINISHED = (".crdownload", ".part", ".partial", ".download", ".tmp")       # a browser's download that isn't done


def shown(lib: Library, name: str) -> str:
    return f"{(LIT / name).as_posix()}" + (f" of the main checkout ({lib.home})" if lib.linked else "")


def ignored_index(lib: Library) -> None:
    """A warning when the project's own ignore rules keep the index out of git (an older project's *.csv)."""
    try:
        found = git(lib.project, "check-ignore", "-v", "--", (LIT / INDEX).as_posix(), check=False,
                    env=git_env()).strip()
    except (KitError, OSError):
        return
    if found and not found.split("\t")[0].rsplit(":", 1)[-1].startswith("!"):
        print(f"sources: warning: git ignores {(LIT / INDEX).as_posix()} ({found.split(chr(9))[0]}), so the index "
              f"isn't shared: add the line !{(LIT / INDEX).as_posix()} to .gitignore", file=sys.stderr)


# -- add (spec §4.2) -------------------------------------------------------------------------------------------------

def lit_run(lib: Library, path: Path) -> str:
    """lit:<run>/<W> for a file that /lit:retrieve filed, else ""."""
    there = path.resolve()
    for base in (lib.lit, lib.own):
        root = (base / "searches").resolve()
        if there.is_relative_to(root):
            parts = there.relative_to(root).parts
            if "pdfs" in parts[1:] and (m := re.match(r"W\d{4,}", there.name)):
                return f"lit:{'/'.join(parts[:parts.index('pdfs', 1)])}/{m.group()}"
    return ""


def in_inbox(lib: Library, path: Path) -> bool:
    return any(path.resolve().is_relative_to((base / INBOX).resolve()) for base in (lib.lit, lib.own))


def download(lib: Library, path: Path) -> bool:
    """Whether a file is a download of Claude's that `where --inbox` named, and no file of the user's."""
    return in_inbox(lib, path) and path.name.startswith(DOWNLOAD)


def stem_for(key: str, part: str | None) -> str:
    return slug(key) + (f"--{slug(part)}" if part else "")


def holders(shelf: Shelf, key: str, part: str | None) -> list[str]:
    """The files that are this key's copy now, or this part of it."""
    stem = stem_for(key, part).lower()
    out = []
    for name, row in shelf.known.items():
        base = Path(name).stem.lower()
        named = name.startswith(f"{PDFS}/") and re.fullmatch(re.escape(stem) + r"(-\d+)?", base)
        if row.get("key") == key and (named or not part and is_main(name, key)) or named and not row.get("key"):
            out.append(name)
    return out


def no_clash(lib: Library, shelf: Shelf, key: str, part: str | None) -> None:
    """Two keys that give one file name are refused: one's file would be read as the other's."""
    stem = stem_for(key, part).lower()
    for row in (*shelf.known.values(), *(lib.rows or ()), *lib.record.own.values()):
        if row.get("key") and row["key"] != key and row["file"].startswith(f"{PDFS}/") \
                and Path(row["file"]).stem.lower() == stem:
            raise Refused(f"the keys {row['key']} and {key} give one file name, {row['file']}: rename one of them in "
                          "the .bib")


def set_aside(lib: Library, name: str, key: str, part: str | None) -> str:
    """A key's file under the next free <stem>--old-<n>, with its own row: the bytes that are there (a row that has
    others, a coauthor's or one written before the file was annotated, is not theirs)."""
    taken = {Path(n).stem.lower() for n in (*lib.files(), *(r["file"] for r in lib.rows or ()),
                                             *(n for n, _ in lib.record.names))}
    stem = next(s for n in range(1, len(taken) + 2) if (s := f"{stem_for(key, part)}--old-{n}").lower() not in taken)
    path = lib.lit / name
    actual, size = lib.sha_of(path), path.stat().st_size
    known = lib.known(name, actual)
    row = {**(known or new_row(file=name, saved=today(), origin="found")), "bytes": str(size), "sha256": actual}
    note = "; ".join(x for x in (row["note"], f"set aside {today()}, when another file replaced it") if x)
    row = {**row, "file": f"{PDFS}/{stem}{Path(name).suffix}", "key": key, "note": note}
    lib.rename(name, row, private=is_private(lib, name, actual))
    return row["file"]


def is_private(lib: Library, name: str, sha: str) -> bool:
    """Whether this computer holds a file as private: its bytes, its key, or the key its name gives."""
    return lib.held_private(sha, [name])


def checked(path: Path, what: str, key: str | None, entry: dict, anyway: bool, here: bool) -> list[str]:
    """What has to be said of the file: that a person has to look at it, or what --anyway overrode. A file that isn't a
    document, or isn't the key's, is refused."""
    why, say = refusal(path, what), []
    if key and what == "pdf" and not why:
        ok, text = title_check(path, plain(entry.get("title", "")))
        why = text if ok is False else ""
        say = [text] if ok is None else []
    if why and not anyway:
        left = "Nothing was recorded; the file stays there until you replace or delete it" if here else \
            "Nothing was stored"
        raise Refused(f"{path}: {why}. {left}. "
                      "Look at the file: if it is the document all the same, add it with --anyway")
    return say + ([f"stored with --anyway, though {why}"] if why else [])


def add(lib: Library, a) -> int:
    path = Path(os.path.abspath(Path(a.file).expanduser()))
    if path.is_dir():
        raise KitError(f"{path} is a folder; add its files one by one")
    if not path.is_file():
        raise KitError(f"{path}: " + ("a link that leads to no file" if path.is_symlink() else "no such file"))
    url = clean_url(a.url or "")
    if a.url and not url and private_link(a.url):
        print("sources: a private share link: no link stored")
    elif a.url and not url:
        raise KitError(f"--url {a.url}: not an http or https link, or a DOI")
    elif a.url and left_out(a.url, url):
        print("sources: part of the link was left out: its fragment, or a query parameter that can carry a credential, "
              "a signature or an address")
    refs = references(lib, quiet=True)
    entry = entry_of(refs, a.key) if a.key else {}
    with lib.writing():
        what, sha = kind(path), sha256(path)
        say = checked(path, what, a.key, entry, a.anyway, bool(lib.name_of(path)))
        title = a.title or plain(entry.get("title", "")) or (page(path)[0] if what == "html" else "")
        name, how = settle(lib, a, path, sha, extension(path, what), {"title": title, "url": url}, say,
                           refs.entries)
    print(f"sources: {how} {shown(lib, name)}" + (" (--private: not in the index)" if is_private(lib, name, sha)
                                                  else f"; commit {(LIT / INDEX).as_posix()}"))
    for text in say:
        print(f"  {text}")
    ignored_index(lib)
    return 0


def settle(lib: Library, a, path: Path, sha: str, ext: str, gives: dict, say: list[str],
           used: dict) -> tuple[str, str]:
    """Store, rename or complete a file that may come in; (its name, what was done). `gives` is what this command knows
    of it: what its row lacks is filled in, and when the file named is the library's own, replaced. `used`: the .bib's
    keys."""
    shelf = Shelf(lib)
    here = lib.name_of(path)
    mine = path if lib.linked and lib.name_of(path, lib.own) else None      # in the worktree's own folder: it moves
    twins = [n for n in lib.same_bytes(path, sha) if n != here]
    held = holders(shelf, a.key, a.part) if a.key else []
    if a.key:
        no_clash(lib, shelf, a.key, a.part)
    known = bool(here and here in shelf.stored)
    current = here if here and (known or not twins or here in held) else twin_for(lib, a, twins, held, used)
    freed: set[tuple[str, str]] = set()             # this computer's own pairs that --replace replaces
    if current in held or current and current != here and not a.key:
        target = current                                                    # it is where it should be
        its = extension(lib.lit / current, kind(lib.lit / current)) if a.name and current.startswith(f"{SOURCES}/") \
            else None                                                       # as `add <that file>` would take it
        if its is not None and current.lower() not in (f"{SOURCES}/{named(a.name, its)}{its}".lower(),
                                           lib.free_name(SOURCES, named(a.name, its), its, sha, but=current).lower()):
            say.append(f"{current} keeps its name: `sources.py add {shlex.quote(str(lib.lit / current))} "
                       f"--name={shlex.quote(a.name)}` gives it this one")     # such as a name the hook gave it
    else:
        stem = stem_for(a.key, a.part) if a.key else named(a.name, ext)
        wanted = f"{PDFS if a.key else SOURCES}/{stem}{ext}".lower()
        for (n, x), (st, m) in sorted(shelf.state.items()) if a.replace else ():
            if st == "moved" and n.lower() == wanted:   # its file renamed by hand, or set aside by a stopped --replace:
                if (m, x) not in lib.record.own:        # recorded where it is, as index would, before the name is freed
                    index_one(lib, m, x, keys_by_stem(used), used, say)
                if (m, x) in lib.record.own:
                    freed.add((n, x))
        for old in (n for n in held if n != current):
            if not a.replace:
                when = shelf.known[old].get("saved") or "at an unknown date"
                raise Refused(f"{a.key} has {'this part' if a.part else 'a file'} already, {shown(lib, old)} (saved "
                              f"{when}), with other bytes. Nothing was changed. --replace sets it aside as --old-<n> "
                              "and stores this one")
            freed |= {it for it in lib.record.own if it[0] == old}
            say.append(f"{old} is now {set_aside(lib, old, a.key, a.part)}")
        target = here if here and current == here and here.lower() == wanted else \
            lib.free_name(PDFS if a.key else SOURCES, stem, ext, sha, but=current, freed=frozenset(freed))
    row = row_for(lib, a, path, current, target, sha, gives, say)
    was = lib.known(current, sha).get("key") if current else ""
    if was and was != row["key"] and was in used:                      # renamed, or given to another key
        say.append(f"{was} has no stored copy now: this was its file")
    private = a.private or lib.record.private(row) or lib.held_private(sha, [*twins, *filter(None, (here, current))])
    replaced = sorted(it for it in freed if it[0].lower() == target.lower() and it in lib.record.own)
    if current:                                         # the bytes it stored there before: this add replaces them
        earlier = [(n, s) for n, s in sorted(lib.record.own) if n == current and s != sha]
        lib.rename(current, row, private, *earlier, *(it for it in replaced if it not in earlier))
        how = "recorded" if current == here == target else "stored already, as" if current == target else \
            f"{current} is now"
    else:
        lib.store(path, target, row, private, *replaced)
        how = "stored as"
    spare = path if here and here != current else mine
    if spare and spare_copy(lib, spare, target, sha, say):
        say.append(f"{spare} had the same bytes and was removed" if spare != mine else
                   f"moved from {spare}, which would go with the worktree")
    elif download(lib, path) and spare_copy(lib, path, target, sha, say):
        say.append(f"the download {path} was removed: its copy is stored")
    return target, how


def spare_copy(lib: Library, path: Path, target: str, sha: str, say: list[str]) -> bool:
    """Remove a second copy of a stored file: only when it isn't that file itself (through a link), git doesn't track
    it, and both have the bytes, each read again just now. Whether it was removed."""
    stored = lib.lit / target
    if not path.is_file() or same_file(path, stored) or path.is_symlink() and not path.exists():
        return False
    if lib.tracked(path):
        say.append(f"{path} has the same bytes, and stays: git tracks it")
        return False
    if sha256(stored) != sha or sha256(path) != sha:
        return False
    path.unlink()
    return True


def named(name: str, ext: str) -> str:
    """A given name as a file's, without the extension it may have."""
    stem = slug(name.strip())
    stem = stem[:-len(ext)] if ext and stem.lower().endswith(ext) else stem
    if not re.search(r"[A-Za-z0-9]", stem):
        raise KitError(f"--name {name!r}: give a name with letters or digits")
    return stem[:NAME_MAX]


def twin_for(lib: Library, a, twins: list[str], held: list[str], used: dict) -> str:
    """Which of the library's files with these bytes this command is about; "" for none. A key takes the one that is its
    own, else one that no reference in use has. Another reference's copy stays its own, and this key gets its own
    file."""
    if not a.key:
        return next(iter(twins), "")
    key = {n: lib.known(n, lib.sha_of(lib.lit / n)).get("key") for n in twins}
    own = [n for n in twins if n in held or key[n] == a.key]
    if own:
        return own[0]
    return next((n for n in twins if key[n] not in used), "")


def row_for(lib: Library, a, path: Path, current: str, target: str, sha: str, gives: dict, say: list[str]) -> dict:
    """The file's row: what was written of it, completed by this command."""
    old, before = lib.known(current, sha) if current else {}, lib.record.by_sha.get(sha)
    if not current and before and before["file"] not in lib.files():                                  # lost, and back
        old = {k: v for k, v in before.items() if k in ("title", "url", "note", "key")}
    if a.key and old.get("key") and old["key"] != a.key:                  # it was another reference's: not its title
        old = {**old, "title": ""}
    given = {k: v for k, v in (("url", gives["url"]), ("title", a.title)) if v}
    first = given if current and current == lib.name_of(path) else {}            # said of this very file: it replaces
    origin = a.origin or (old.get("origin") if current else "") \
        or ("user" if in_inbox(lib, path) and not download(lib, path) else "") or lit_run(lib, path) or "web"
    if current and old.get("origin") and current != lib.name_of(path):
        origin = old["origin"]                                                   # it was here before this command
    key = a.key or (old.get("key", "") if current == target else "")
    over = "; ".join(x for x in say if x.startswith("stored with --anyway"))
    note = "; ".join(x for x in (old.get("note"), over) if x and (x != over or over not in (old.get("note") or "")))
    return new_row(file=target, key=key, title=first.get("title") or old.get("title") or gives["title"],
                   url=first.get("url") or old.get("url") or gives["url"], origin=origin,
                   saved=old.get("saved") or today(), bytes=path.stat().st_size, sha256=sha, note=note)


# -- index, none (spec §4.3, §4.4) -----------------------------------------------------------------------------------

def keys_by_stem(entries: dict) -> dict[str, str]:
    """A file's stem -> the .bib key it stands for; a stem that two keys share is left out."""
    out: dict[str, str] = {}
    for key in entries:
        stem = slug(key).lower()
        out[stem] = "" if stem in out else key
    return out


def key_for(name: str, stems: dict[str, str]) -> str:
    """The key of a file in pdfs/, by its name: <key>.<ext>, or <key>--<part>.<ext>."""
    if not name.startswith(f"{PDFS}/"):
        return ""
    stem = Path(name).stem.lower()
    parts = stem.split("--")
    whole = ["--".join(parts[:n]) for n in range(len(parts), 0, -1)]
    return next((stems[s] for s in (*whole, re.sub(r"-\d+$", "", stem)) if stems.get(s)), "")      # smith2019-2.pdf too


def bring_home(lib: Library, say: list[str], left: list[str]) -> None:
    """The files in a linked worktree's own folders, moved to the main checkout's. One that git tracks stays (it is in
    the branch), and is named in `left` when the library lacks its bytes."""
    for name, path in lib.files(lib.own).items() if lib.linked else ():
        if path.is_symlink():
            left.append(f"{name}: {LINK_HERE}")
            continue
        if not path.is_file():
            continue
        sha = sha256(path)
        there = lib.same_bytes(path, sha)
        if lib.tracked(path):
            if not there:
                left.append(f"{name}: git tracks it in this worktree, so it stays there (it is in the branch); "
                            f"`git rm --cached {(LIT / name).as_posix()}` keeps it out of git, and `index` then moves "
                            "it")
            continue
        if not there:                                      # its name, unless the main checkout has other bytes there
            top, _, rest = name.partition("/")
            there = [lib.free_name(top, rest.removesuffix(path.suffix), path.suffix, sha)]
            lib.put(path, there[0], sha)
        if spare_copy(lib, path, there[0], sha, say):
            say.append(f"{name} was in this worktree, and is now {there[0]} in the main checkout")
        else:
            left.append(f"{name}: in this worktree, and not moved: it changed while it was copied, or is the main "
                        "checkout's own file; run this again")


def index(lib: Library) -> int:
    say: list[str] = []
    refs = references(lib, quiet=True)
    stems, done = keys_by_stem(refs.entries), Counter()
    left: list[str] = []
    with lib.writing():
        bring_home(lib, say, left)
        own_odd = list(lib.odd.get(lib.own, [])) if lib.linked else []
        shas = {n: sha256(p) if p.is_file() else "" for n, p in lib.files().items()}
        for name, sha in shas.items():                     # every private byte known before any row is written
            if sha and sha not in lib.record.shas and is_private(lib, name, sha):
                lib.log({"sha256": sha}, private=True)
        for name, sha in shas.items():
            try:
                done[index_one(lib, name, sha, stems, refs.entries, left)] += 1
            except Refused as e:                                # this file only: the others are indexed
                left.append(f"{name}: {e}")
        total = sum(1 for r in lib.rows if r["file"])
        bare = any(r["file"].startswith(f"{PDFS}/") and not r["key"] for r in lib.rows)
    left += [f"{n}: left out: rename it, the index can't hold this name" for n in lib.odd_names]
    left += [f"{n}: in this worktree's own folder, and left out: rename it, the index can't hold this name; `index` "
             "then moves it" for n in own_odd]
    for text in [*say, *left]:
        print(f"  {text}")
    added, at = done["recorded"] + done["found"], (LIT / INDEX).as_posix()
    print(f"sources: {added} {'row' if added == 1 else 'rows'} added ({done['found']} of files found without a "
          f"record), {total} in {at}"
          + (f"; {done['private']} private, in this computer's record only" if done["private"] else "")
          + ("; commit it" if added else ""))
    if refs.gaps and bare:
        print(f"  some files in {PDFS}/ have no key: not read: {'; '.join(refs.gaps)}")
    ignored_index(lib)
    return 1 if left or refs.gaps and bare else 0


def index_one(lib: Library, name: str, sha: str, stems: dict[str, str], entries: dict, say: list[str]) -> str:
    """One file's row: recorded (this computer's record had it), found (new), private, or "" when there was nothing to
    write. No file is renamed, and no row changes or goes: a row is added when the file is new here (no (name, sha256)
    of this computer's own), or says what the rows of its (name, sha256) don't (a key that the .bib has only now). A
    new file takes what this computer wrote of the bytes it is a copy of: a file renamed or copied by hand. `sha` is ""
    for a dead link."""
    path = lib.lit / name
    if not sha:
        say.append(f"{name}: a link that leads to no file; left out: put the file in its place, or remove the link")
        return ""
    own = (name, sha) in lib.record.own
    if not own and any(n == name for n, _ in lib.record.own):
        say.append(f"{name} changed since it was saved; left as it is: if that is right, record it with add")
        return ""
    if path.is_symlink():                                  # a link in the folder becomes the file it points to
        lib.put_over(path, sha)
    first = next((it for it in sorted(lib.record.own) if it[1] == sha and it[0] != name), None)
    old = lib.known(name, sha) or (lib.known(*first) if first else {})
    key = (old.get("key") or key_for(name, stems)) if name.startswith(f"{PDFS}/") else ""
    title = old.get("title") or plain(entries.get(key, {}).get("title", ""))
    new = new_row(**{**{c: old.get(c, "") for c in COLUMNS}, "file": name, "key": key, "title": title,
                     "origin": old.get("origin") or "found", "saved": old.get("saved") or today(),
                     "bytes": path.stat().st_size, "sha256": sha})
    private = is_private(lib, name, sha) or lib.record.private(new)
    before, recorded = lib.rows, bool(own or first or (name, sha) in lib.record.names)
    lib.set_row(new, private=private)
    if not own:
        lib.log(new, private=private)
    return "private" if private else "" if lib.rows == before else "recorded" if recorded else "found"


def none(lib: Library, key: str, why: str) -> int:
    why = " ".join(why.split())
    if not why:
        raise KitError("--why: give the reason in words")
    name = key.removeprefix(f"{LIT.as_posix()}/")
    if name.startswith((f"{PDFS}/", f"{SOURCES}/")):
        return gone_for_good(lib, name, why)
    refs = references(lib, quiet=True)
    entry = refs.entries.get(key) or ({} if key in refs.cited else entry_of(refs, key))
    with lib.writing():
        shelf = Shelf(lib)
        copy = shelf.copy(key)
        if copy.state in ("here", "elsewhere"):
            raise Refused(f"{key} has a copy, {copy.what}"
                          + (" (on another computer)" if copy.state == "elsewhere" else ""))
        lost = [it for it in shelf.lost if key in shelf.keys(lib, *it) and is_main(it[0], key)]
        for n, sha in lost:                                 # this computer's own lost file of the reference
            settle_loss(lib, n, sha, why)
        if not lost:                                        # the reference itself has no copy
            reason(lib, new_row(key=key, title=plain(entry.get("title", "")), saved=today(), note=why, origin=NONE))
    print(f"sources: {key} has no copy: {why}" + ("" if key in lib.record.keys else
                                                  f"; commit {(LIT / INDEX).as_posix()}"))
    ignored_index(lib)
    return 0


def gone_for_good(lib: Library, name: str, why: str) -> int:
    with lib.writing():
        if name in lib.files():
            raise Refused(f"{shown(lib, name)} is there; `none` is for a file that is gone")
        lost = [it for it in Shelf(lib).lost if it[0] == name]
        if not lost:
            raise Refused(f"this computer never stored {name}, has its bytes still, or settled it already: `none` is "
                          "for this computer's own lost file")
        for it in lost:
            settle_loss(lib, *it, why)
    print(f"sources: {name} is gone for good: {why}; commit {(LIT / INDEX).as_posix()}")
    return 0


def settle_loss(lib: Library, name: str, sha: str, why: str) -> None:
    """This computer's own lost (file, sha256), settled: a reason row of that file and those bytes joins the index (not
    a private one's), and its record says so. No row goes: each computer reads the pair for itself (spec §3)."""
    was = lib.known(name, sha)
    reason(lib, new_row(key=was.get("key"), file=name, title=was.get("title"), saved=today(), note=why,
                        sha256=sha, origin=NONE))
    lib.log({**was, "file": name, "sha256": sha}, dropped=why)


def reason(lib: Library, row: dict) -> None:
    """A reason row, added to the index unless it is private, then logged (a private one is in the record only)."""
    private = lib.record.private(row)
    lib.set_row(row, private=private)
    lib.log(row, private=private)


# -- check, needs (spec §4.5, §4.6) ----------------------------------------------------------------------------------

def waiting(lib: Library, shas: set[str]) -> list[Path]:
    """The inbox's files whose bytes the library lacks, a worktree's own inbox too, Claude's downloads included."""
    out = []
    for base in dict.fromkeys((lib.lit, lib.own)):
        for path in sorted((base / INBOX).rglob("*")) if (base / INBOX).is_dir() else ():
            hidden = path.name.startswith(".") and not path.name.startswith(DOWNLOAD)
            if path.is_file() and not hidden and path.name != NEEDS \
                    and path.suffix.lower() not in UNFINISHED and sha256(path) not in shas:
                out.append(path)
    return out


def describe(refs: References, key: str) -> str:
    entry = refs.entries.get(key, {})
    title = plain(entry.get("title", ""))
    at = link(entry)
    return f"{key} ({refs.cited.get(key, 'asked for')})" + (f': "{title}"' if title else "") + (f", {at}" if at else "")


def check_keys(lib: Library, keys: list[str]) -> int:
    with lib.writing():
        shelf = Shelf(lib)
    said = {"here": "{}", "elsewhere": "{}, on another computer", "settled": "settled: {}", "none": "no copy: {}",
            "lost": "lost: {} is gone from this computer", "changed": "{}: its bytes changed since it was saved; if "
            "that is right, `add` it again", "link": "{} is a link, not a stored copy; `index` puts the "
            "file it leads to in its place", "": "no stored copy, and no reason"}
    copies = {k: shelf.copy(k) for k in keys}
    for key, copy in copies.items():
        print(f"{key}: {said[copy.state].format(copy.what)}")
    return 0 if all(c.settled for c in copies.values()) else 1


def check(lib: Library, keys: list[str]) -> int:
    if keys:
        return check_keys(lib, keys)
    refs = references(lib)
    with lib.writing():
        shelf = Shelf(lib)
        shas = set(shelf.shas.values())
        inbox = waiting(lib, shas)
        strayed = strays_of(lib, lib.own, shas) if lib.linked else []
        own_odd = list(lib.odd.get(lib.own, [])) if lib.linked else []
        others = [(wt, strays_of(lib, wt / lib.prefix / LIT, shas)) for wt in worktrees(lib)]
    bare = [k for k in refs.cited if not shelf.copy(k).settled and shelf.copy(k).state != "changed"]
    dead = {n for n in shelf.dead if shelf.known.get(n)}                 # stored once, now a link to nothing
    rowless = [n for n in shelf.files if n not in shelf.stored and n not in shelf.changed and n not in dead
               and n not in shelf.links - shelf.dead and not is_private(lib, n, shelf.shas.get(n, ""))]
    twice = Counter(n for n, _ in shelf.lost)
    lists = [
        ("no stored copy", "add one, or `needs` lists them for the user, or `none` records why there is none",
         [describe(refs, k) for k in sorted(bare)]),
        ("lost", "put the same file back, or get it again and `add` it; `none` when it is gone for good",
         [f"{n}: gone from {lib.home}" + (f" ({sha[:12]})" if twice[n] > 1 else "")
          + (f"; it came from {r['url']}" if r.get("url") else f"; its origin is {r.get('origin')}, without a link")
          + same_link(shelf, lib, n, r) for (n, sha), r in sorted(shelf.lost.items())]
         + [f"{n}: a link that leads to no file" + (f"; it came from {r['url']}" if (r := shelf.known.get(n) or {})
                                                     .get("url") else "") for n in sorted(dead)]
         + [f"{n}: its bytes changed since it was saved; if that is right, `add` it again"
            for n in sorted(shelf.changed)]),
        ("not in the index", "`index` writes their rows",
         [n + unindexed(lib, shelf, n, shelf.shas.get(n, "")) for n in sorted(rowless)]
         + [f"{n}: a link, not a stored copy; `index` puts the file it leads to in its place"
            for n in sorted(shelf.links - shelf.dead)]
         + [f"{n}: {LINK_HERE}" if (lib.own / n).is_symlink() else
            f"{n}: in this worktree's own folder, and lost with it; `index` moves it to the main checkout"
            for n in strayed]
         + [f"{n}: in this worktree's own folder, and lost with it; rename it (the index can't hold this name), then "
            "`index` moves it" for n in own_odd]
         + [f"{n}: in the worktree {wt}, and lost with it; run `index` there" for wt, names in others for n in names]
         + [f"{n}: rename it, the index can't hold this name" for n in shelf.odd]),
        ("waiting in the inbox", "read each one's first page, then `add` it with --key or --name, and --origin user; "
         "a download of yours (.web-) that `add` refused: delete it",
         [str(p) for p in inbox])]
    for head, what, items in lists:
        if items:
            print(f"{head} ({len(items)}): {what}")
            print("".join(f"  {x}\n" for x in items), end="")
    private = sum(1 for n in shelf.files if is_private(lib, n, shelf.shas.get(n, "")))
    if shelf.replaced:
        n = len(shelf.replaced)
        print(f"{n} {'file' if n == 1 else 'files'} of this computer's replaced by another version here, not lost:")
        print("".join(f"  {name}: replaced by {m}\n" for (name, _), m in sorted(shelf.replaced.items())), end="")
    if shelf.elsewhere:
        n = len(shelf.elsewhere)
        print(f"{n} {'file is' if n == 1 else 'files are'} on another computer")
    if shelf.settled:
        n = len(shelf.settled)
        print(f"{n} lost {'file' if n == 1 else 'files'} settled with `none`")
    if private:
        print(f"{private} private, not in the index")
    for gap in refs.gaps:
        print(f"not checked: {gap}")
    ignored_index(lib)
    if any(items for _, _, items in lists) or refs.gaps:
        return 1
    print(f"ok: {len(refs.cited)} references have a stored copy or a reason; {len(shelf.files)} files in the library")
    return 0


def strays_of(lib: Library, base: Path, shas: set[str]) -> list[str]:
    """The files in a worktree's own folders that go with it: in this worktree, all but those git tracks whose bytes
    the library has (`index` moves them); in another one, those git doesn't track whose bytes the library lacks. Odd
    names are in lib.odd[base]."""
    out = []
    if base.is_symlink() or any((base / t).is_symlink() for t in (PDFS, SOURCES)):
        return out
    files = lib.files(base)
    tracked = lib.tracked_in(base.parent.parent) if base != lib.own and files else set()
    for name, path in files.items():
        with contextlib.suppress(OSError):
            if base == lib.own and path.is_symlink():
                out.append(name)                                    # a link: no stored copy, said as such
                continue
            if not path.is_file() or path.is_symlink():
                continue
            if base == lib.own and not (lib.tracked(path) and sha256(path) in shas) or \
                    base != lib.own and placed(path) not in tracked and sha256(path) not in shas:
                out.append(name)
    return out


def worktrees(lib: Library) -> list[Path]:
    """The project's linked worktrees, from its main checkout; none from a worktree, or without git."""
    if lib.linked or lib.common is None:
        return []
    try:
        listed = git(lib.home, "worktree", "list", "--porcelain", env=git_env())
        top = Path(git(lib.home, "rev-parse", "--show-toplevel", env=git_env()).strip()).resolve()
    except (KitError, OSError):
        return []
    roots = [Path(x.removeprefix("worktree ")) for x in listed.splitlines() if x.startswith("worktree ")]
    return [r for r in roots if r.resolve() != top and (r / lib.prefix / LIT).is_dir()]


def unindexed(lib: Library, shelf: Shelf, name: str, sha: str) -> str:
    """Why a file has no row here, when this computer's record knows it. Another name is called the same file only
    while it holds these very bytes: never an invitation to delete the only copy."""
    if not sha:
        return ": a link that leads to no file"
    x = lib.record.by_sha.get(sha)
    if not x:
        return ""
    if x["file"] == name:
        return ": its row isn't in this index (it is on another branch, or another computer's command removed it)"
    return f": the same bytes as {x['file']}" if shelf.shas.get(x["file"]) == sha else f": it was {x['file']}"


def same_link(shelf: Shelf, lib: Library, name: str, row: dict) -> str:
    """For a lost file without a key: a stored file of the same cleaned link, which may be another document (a link
    loses its document's id when it is cleaned), and the command that settles the loss when it is a version of it."""
    url = row.get("url")
    if row.get("key") or not url:
        return ""
    found = sorted(n for (m, s), (st, n) in shelf.state.items() if st == "stored" and lib.known(m, s).get("url") == url)
    return (f"; {found[0]} came from the same link: if it is a version of this document, `sources.py none "
            f"{shlex.quote(name)} --why {shlex.quote('replaced by ' + found[0])}` settles the loss") if found else ""


def needs(lib: Library) -> int:
    refs = references(lib)
    with lib.writing():
        shelf = Shelf(lib)
        bare = sorted(k for k in refs.cited if not shelf.copy(k).settled and shelf.copy(k).state != "changed")
        path = lib.lit / INBOX / NEEDS
        if bare:
            atomic_write(path, needs_text(lib, refs, bare))
        elif path.exists() and not refs.gaps:
            path.unlink()
    for gap in refs.gaps:
        print(f"not checked: {gap}")
    if bare:
        print(f"sources: {len(bare)} {'reference' if len(bare) == 1 else 'references'} to download, in {path}")
    else:
        print("sources: nothing to download" + (", as far as could be checked" if refs.gaps else ""))
    return 1 if refs.gaps else 0


def needs_text(lib: Library, refs: References, keys: list[str]) -> str:
    """The download list: each reference with its link."""
    out = ["<!-- generated by `kit sources.py needs`, which writes it anew: never edit it -->", "# To download", "",
           f"Save each file in this folder, under any name: `{lib.lit / INBOX}`. Then tell Claude, who reads each "
           "one's first page and stores it. A reference that has no file to download: tell Claude why.", ""]
    for key in keys:
        entry = refs.entries.get(key, {})
        who = plain(entry.get("author", "")).replace(" and ", "; ")
        year, at = plain(entry.get("year", "") or entry.get("date", "")), link(entry)
        text = ". ".join(x for x in (f"{who} ({year})".strip() if year else who, plain(entry.get("title", ""))) if x)
        out.append(f"- `{key}`: {text or 'no entry in the .bib'}. "
                   + (f"<{at}>" if at else "No DOI or URL in the .bib."))
    return "\n".join(out) + "\n"


# -- the command line ------------------------------------------------------------------------------------------------

def private(lib: Library) -> int:
    """The SHA-256 of each file that this computer holds as private, one a line, for lit's collection to leave out
    (lit collection add --skip-list). It reads the record, the index and the files, and writes nothing."""
    lib.read_record()
    lib.read_index(save=False)
    shas = set(lib.record.shas)
    for name, path in lib.files().items():
        sha = lib.sha_of(path)
        if is_private(lib, name, sha):
            shas.add(sha)
    print("".join(f"{s}\n" for s in sorted(shas)), end="")
    return 0


def where(lib: Library, inbox: str | None) -> int:
    """The folder that holds the sources; with --inbox, the inbox, and with a name a new, empty file there for a
    download: a name that no file has, so that a download never replaces one, and never one of the library's."""
    lib.prepare()
    if inbox is None:
        print(lib.lit / SOURCES)
        return 0
    if not inbox:
        print(lib.lit / INBOX)
        return 0
    stem, ext = os.path.splitext(slug(Path(inbox.strip()).name).lstrip("-.") or "download")
    for n in range(1, 10000):
        path = lib.lit / INBOX / f"{DOWNLOAD}{stem}{'' if n == 1 else f'-{n}'}{ext}"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
        except FileExistsError:
            continue
        print(path)
        return 0
    raise KitError(f"no free name for {inbox} in {lib.lit / INBOX}: delete the old downloads (.web-*) there")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("where")
    p.add_argument("--inbox", nargs="?", const="", metavar="NAME",
                   help="the inbox; with a name, a new, empty file there for a download")
    out = [p]
    p = sub.add_parser("add")
    p.add_argument("file")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--key", help="the reference's key in the .bib")
    which.add_argument("--name", help="a descriptive name, for a source that isn't cited")
    p.add_argument("--part", help="with --key: what part of it this is, such as appendix")
    p.add_argument("--url", help="where it came from")
    p.add_argument("--title")
    p.add_argument("--origin", choices=("user",), help="user: the user gave it, or downloaded it")
    p.add_argument("--private", action="store_true", help="keep it out of the committed index")
    p.add_argument("--replace", action="store_true", help="set the key's file aside, and store this one")
    p.add_argument("--anyway", action="store_true", help="store it though it doesn't look like the document")
    out += [p, sub.add_parser("index")]
    p = sub.add_parser("none")
    p.add_argument("key")
    p.add_argument("--why", required=True)
    out.append(p)
    p = sub.add_parser("check")
    p.add_argument("keys", nargs="*", metavar="KEY")
    out += [p, sub.add_parser("needs"), sub.add_parser("private")]
    p = sub.add_parser("strays")
    p.add_argument("--all", action="store_true", help="every session of this project, not only this one")
    p.add_argument("--names", action="store_true", help="every name, not the first 20 of each folder")
    p.add_argument("--ignore", metavar="PATH", help="remember that a file or a folder holds no source")
    out.append(p)
    for p in out:
        p.add_argument("--project", type=Path, default=Path.cwd())
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = parser()
    a = ap.parse_args(argv)
    if a.cmd == "add" and a.part and not a.key:
        ap.error("--part goes with --key")
    if a.cmd == "add" and a.replace and not a.key:
        ap.error("--replace goes with --key")
    try:
        lib = Library(a.project)
        if a.cmd == "strays":
            from source_strays import strays
            return strays(lib, every=a.all, names=a.names, ignore=a.ignore)
        run = {"where": lambda: where(lib, a.inbox), "add": lambda: add(lib, a), "index": lambda: index(lib),
               "none": lambda: none(lib, a.key, a.why), "check": lambda: check(lib, a.keys),
               "needs": lambda: needs(lib), "private": lambda: private(lib)}
        return run[a.cmd]()
    except Refused as e:
        print(f"sources: {e}", file=sys.stderr)
        return 1
    except (KitError, OSError) as e:
        print(f"sources: ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")          # a file's name can have bytes that are no text
    raise SystemExit(main())
