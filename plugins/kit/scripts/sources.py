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
      there, and renamed. A download that `where --inbox` named goes once it is stored. <file> can also be a name of
      the library, a paper of a lit run (notes/lit/searches/<run>/pdfs/<W>.pdf) or a file of lit's collection. A link
      is followed: what counts is the place that its file is really in.
      --part: an appendix or a supplement of K.
      --private: no row in the committed index. --replace: K's file is set aside as <key>--old-<n>. --anyway: store it
      though it looks like an error page, can't be read, or doesn't show K's title
  sources.py index
      write a row for every file in the two folders that has none, and for one that an `add` stopped at
  sources.py none <key> --why <text>
      record that a reference has no copy, and why (ask the user first); or, with a file's name such as
      sources/x.pdf, that a lost file is gone for good, or that the file of an `add` that stopped isn't wanted
  sources.py check [KEY ... | --collection]
      what has no stored copy, was lost, isn't in the index, waits in the inbox, or isn't in lit's collection though the
      project uses it; with keys, each one's copy; with --collection, only the files that the collection lacks
  sources.py path [KEY or NAME ...]
      where each stored source can be opened here, one a line, and why one can't be; without a key or a name, all of
      them
  sources.py needs
      write notes/lit/inbox/needs_download.md: the references without a copy, for the user to download there
  sources.py strays [--all] [--names] [--ignore <path>]
      documents that exist only in a temporary folder of this session, or of --all the project's sessions
  sources.py private
      print the SHA-256 of each file that this computer holds as private, or that came from a project that isn't in
      lit's collection, one a line: what the collection leaves out (lit collection add --skip-list)
  sources.py collect [--delete [--yes]]
      put the library's files and the PDFs of the lit runs in notes/lit/searches/ in lit's collection when it lacks
      them, and say what stays in the project and why; it deletes no file. --delete: count the old copies in the
      project that can be deleted, their size, and what stays and why. --delete --yes: delete them, each one only when
      the collection has had the same bytes for 24 hours or more, checked just before its deletion; a private file, a
      file that git tracks and a file without a row stay. In the main checkout only
  sources.py restore [--all]
      copy the library's files of this computer's record and the lit runs' PDFs back out of lit's collection, each copy
      checked and never over another file, also when the project doesn't use the collection any more; with --all, also
      the files that only other computers' rows name

Every command takes --project P (default: the current folder, or one above it). None uses the network. The files stay
out of git; the index, notes/lit/sources.csv, is committed. In a project that uses lit's collection, `add` stores a PDF
or a Word file there and in no folder of the project: it counts as stored, and no command here changes it. A private
file, another kind, and one from a project that isn't in the collection stay in the project. Exit: 0 ok, 1 something to
fix, 2 error. """
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import os
import re
import shlex
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source_collection as collection  # noqa: E402
from check_bib import plain  # noqa: E402
from kitlib import CONFIG_REL, KitError, atomic_write, git  # noqa: E402
from source_files import (clean_url, extension, kind, left_out, page, private_link, refusal, sha256,  # noqa: E402
                          title_check)
from source_library import (COLUMNS, INBOX, INDEX, LIT, NAME_MAX, PDFS, SOURCES, Library, Refused,  # noqa: E402
                            NONE, git_env, is_main, new_row, placed, same_file, slug, today)
from source_refs import (UNSEEN, Copy, References, Shelf, entry_of, is_copy, link, references, said_of,  # noqa: E402
                         stem_for, two_files)

NEEDS = "needs_download.md"
DOWNLOAD = ".web-"                       # a download of Claude's in the inbox, named by `where --inbox`
LINK_HERE = ("a link in this worktree's own folder, not a stored copy: replace it with the file it leads to "
             "(`index` then moves that to the main checkout), or remove it")
GONE = "gone from lit's collection, or not synced back yet"
HERE_NOT, ELSEWHERE = "gone from this computer", "on another computer"
LATE_DAYS = 7                            # until a file that isn't synced here yet is one to look at
UNFINISHED = (".crdownload", ".part", ".partial", ".download", ".tmp")       # a browser's download that isn't done
KINDS = {"html": "web pages", "image": "images", "epub": "EPUB files", "word": "this kind of Word file"}
ALONE = "stored in the project only"
NOT_THERE = collection.Stored(collection.NO)


def shown(lib: Library, name: str) -> str:
    where = " (only in lit's collection)" if lib.apart(name) else \
        f" of the main checkout ({lib.home})" if lib.linked else ""
    return f"{(LIT / name).as_posix()}{where}"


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

class Given(NamedTuple):
    """What `add` was given: `path`, where its bytes are; `here`, its name when it is a file of the library; `origin`,
    where the path itself says that it came from; `collected`: `path` is in lit's collection."""
    path: Path
    here: str = ""
    origin: str = ""
    collected: bool = False


def run_of(lib: Library, path: Path) -> tuple[Path, str, str] | None:
    """(the run's folder, its name in searches/, the paper's ID) of a path in the pdfs/ of one of the project's lit
    runs."""
    there = path.resolve()
    for base in (lib.lit, lib.own):
        root = (base / "searches").resolve()
        if there.is_relative_to(root):
            parts = there.relative_to(root).parts
            if "pdfs" in parts[1:] and (m := re.match(r"W\d{4,}", there.name)):
                run = "/".join(parts[:parts.index("pdfs", 1)])
                return root / run, run, m.group()
    return None


def is_run(folder: Path) -> bool:
    """A lit run's folder, as lit tells one: it has its plan and its records."""
    return (folder / "plan.md").is_file() and (folder / "records.jsonl").is_file()


def lit_run(lib: Library, path: Path) -> str:
    """lit:<run>/<W> for a file that /lit:retrieve filed, else ""."""
    it = run_of(lib, path)
    return f"lit:{it[1]}/{it[2]}" if it else ""


def name_in(lib: Library, path: Path) -> str:
    """The name from notes/lit/ that a path has, whether a file is there or not; "" for a path outside it."""
    there = Path(placed(path))
    for base in (lib.lit, lib.own):
        if there.is_relative_to(base.resolve()):
            return there.relative_to(base.resolve()).as_posix()
    return ""


def given(lib: Library, shelf: Shelf, path: Path) -> Given:
    """Where the bytes are of what `add` was given: a file; and in a project that uses lit's collection, a file of its
    files/ folder, a name of the library or a paper of a lit run, whose file can be only there. A paper of a lit run
    (<run>/pdfs/<W>.pdf) is asked of `lit path` whenever lit is 0.8.0 or later, also when a file is there: that file
    can be one that the paper's line no longer names, such as one that another computer refused."""
    where = lib.shared.folder
    run = run_of(lib, path)
    if run and path.name == f"{run[2]}.pdf" and is_run(run[0]) and not collection.which_lit()[1]:
        at, now, why = collection.run_file(run[0], run[2])
        if at is None:
            raise Refused(f"{now} of the run {run[1]} {why}. Nothing was stored")
        if path.is_file() and sha256(at) != sha256(path):
            raise Refused(f"{path} isn't the file of {now} of the run {run[1]}: lit names {at}, which has other "
                          "bytes. Nothing was stored")
        if path.is_file():
            return Given(path, "", lit_run(lib, path))
        return Given(at, "", f"lit:{run[1]}/{now}", bool(where) and at.resolve().is_relative_to(where.resolve()))
    if path.is_file():
        here, real = lib.name_of(path), path.resolve()
        if here or where is None or not real.is_relative_to(where.resolve()):
            return Given(path, here, lit_run(lib, path))
        if real.parent != (where / "files").resolve() or real.stem != sha256(real):
            raise Refused(f"{path} is in lit's collection, and isn't one of its documents: those are in files/, and "
                          "the bytes of each match its name. Nothing was stored")
        return Given(real, "", "collection", True)
    name = name_in(lib, path)
    if name in shelf.apart:
        return Given(shelf.files[name], name, "", True)
    if any(n == name for n, _ in (*shelf.there, *shelf.collected)):
        raise Refused(f"{(LIT / name).as_posix()} can't be opened here: {named_file(shelf, name)[1]}. Nothing was "
                      "changed")
    raise KitError(f"{path}: " + ("a link that leads to no file" if path.is_symlink() else "no such file"))


def in_inbox(lib: Library, path: Path) -> bool:
    return any(path.resolve().is_relative_to((base / INBOX).resolve()) for base in (lib.lit, lib.own))


def download(lib: Library, path: Path) -> bool:
    """Whether a file is a download of Claude's that `where --inbox` named, and no file of the user's."""
    return in_inbox(lib, path) and path.name.startswith(DOWNLOAD)


def holders(shelf: Shelf, key: str, part: str | None) -> list[str]:
    """The files that are this key's copy now, or this part of it."""
    return [name for name, row in shelf.known.items() if is_copy(name, row.get("key", ""), key, part)
            and shelf.current(shelf.shas.get(name, ""), key, part)]


def in_the_way(lib: Library, shelf: Shelf, a, sha: str, current: str, held: list[str]) -> dict:
    """The (file, sha256) of the key's other files, each with its path: the ones that --replace sets aside. Without
    --replace, or when one can't be opened here, so that it can't be set aside, the command is refused."""
    out = {(n, shelf.shas.get(n, "")): shelf.files[n] for n in held if n != current}
    said = [f"{shown(lib, n)} (saved {shelf.known[n].get('saved') or 'at an unknown date'})" for n, _ in out]
    for (n, s), it in sorted(shelf.there.items()):
        if a.key and s != sha and is_copy(n, lib.known(n, s).get("key", ""), a.key, a.part) \
                and shelf.current(s, a.key, a.part):
            out[n, s] = shelf.collected.get((n, s))
            said.append(f"{(LIT / n).as_posix()} ({s[:12]}), {said_of(*it)}")
    if out and (not a.replace or None in out.values()):
        more = "can't set aside a file that can't be opened here" if None in out.values() else \
            "sets it aside as --old-<n> and stores this one"
        raise Refused(f"{a.key} has {'this part' if a.part else 'a file'} already, {'; '.join(said)}, with other "
                      f"bytes. Nothing was changed. --replace {more}")
    return out


def no_clash(lib: Library, shelf: Shelf, key: str, part: str | None) -> None:
    """Two keys that give one file name are refused: one's file would be read as the other's."""
    stem = stem_for(key, part).lower()
    for row in (*shelf.known.values(), *(lib.rows or ()), *lib.record.own.values()):
        if row.get("key") and row["key"] != key and row["file"].startswith(f"{PDFS}/") \
                and Path(row["file"]).stem.lower() == stem:
            raise Refused(f"the keys {row['key']} and {key} give one file name, {row['file']}: rename one of them in "
                          "the .bib")


def set_aside(lib: Library, name: str, path: Path, key: str, part: str | None) -> str:
    """A key's file under the next free <stem>--old-<n>, with its own row: the bytes that are there (a row that has
    others, a coauthor's or one written before the file was annotated, is not theirs). One that is only in lit's
    collection gets the name there; a name that it has already, by a --replace that stopped or another computer's, is
    its name here too."""
    actual, size = lib.sha_of(path), path.stat().st_size
    taken = {Path(n).stem.lower() for n in (*lib.files(), *(r["file"] for r in lib.rows or ()),
                                             *(n for n, _ in lib.record.names))}
    if lib.only_there(name, actual):
        taken -= {Path(n).stem.lower() for n, sha in lib.pairs() if sha == actual and (n, sha) not in lib.record.names}
    stem = next(s for n in range(1, len(taken) + 2) if (s := f"{stem_for(key, part)}--old-{n}").lower() not in taken)
    known = lib.known(name, actual)
    row = {**(known or new_row(file=name, saved=today(), origin="found")), "bytes": str(size), "sha256": actual}
    note = "; ".join(x for x in (row["note"], f"set aside {today()}, when another file replaced it") if x)
    row = {**row, "file": f"{PDFS}/{stem}{Path(name).suffix}", "key": key, "note": note}
    lib.rename(name, row, private=is_private(lib, name, actual))
    return row["file"]


def is_private(lib: Library, name: str, sha: str) -> bool:
    """Whether this computer holds a file as private: its bytes, its key, or the key its name gives."""
    return lib.held_private(sha, [name])


def checked(it: Given, what: str, key: str | None, entry: dict, anyway: bool) -> list[str]:
    """What has to be said of the file: that a person has to look at it, or what --anyway overrode. A file that isn't a
    document, or isn't the key's, is refused."""
    path = it.path
    why, say = refusal(path, what), []
    if key and what == "pdf" and not why:
        ok, text = title_check(path, plain(entry.get("title", "")))
        why = text if ok is False else ""
        say = [text] if ok is None else []
    if why and not anyway:
        left = "Nothing was stored" if not it.here else "Nothing was changed" if it.collected else \
            "Nothing was recorded; the file stays there until you replace or delete it"
        raise Refused(f"{path}: {why}. {left}. "
                      "Look at the file: if it is the document all the same, add it with --anyway")
    return say + ([f"stored with --anyway, though {why}"] if why else [])


def add(lib: Library, a) -> int:
    path = Path(os.path.abspath(Path(a.file).expanduser()))
    if path.is_dir():
        raise KitError(f"{path} is a folder; add its files one by one")
    if not path.is_file() and not name_in(lib, path):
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
        lib.shared = collection.need(lib, {sha256(path)} if path.is_file() else set())
        shelf = Shelf(lib)
        it = given(lib, shelf, path)
        what, sha = kind(it.path), sha256(it.path)
        say = checked(it, what, a.key, entry, a.anyway)
        title = a.title or plain(entry.get("title", "")) or (page(it.path)[0] if what == "html" else "")
        name, how, unread = settle(lib, shelf, a, it, sha, {"title": title, "url": url}, say, refs.entries)
        where = shown(lib, name)
    if unread and (why := collection.extract(sha)):             # without the lock: it can take a while
        say.append(f"lit's collection has no text of it to search: {why}")
    print(f"sources: {how} {where}" + (" (--private: not in the index)" if is_private(lib, name, sha)
                                       else f"; commit {(LIT / INDEX).as_posix()}"))
    for text in say:
        print(f"  {text}")
    ignored_index(lib)
    return 0


def suffix(name: str, path: Path) -> str:
    """The extension of a stored file: as `add <that file>` would give it, or its name's when only lit's collection has
    it, where a Word file has another."""
    return extension(path, kind(path)) if path.name == Path(name).name else Path(name).suffix


def settle(lib: Library, shelf: Shelf, a, it: Given, sha: str, gives: dict, say: list[str],
           used: dict) -> tuple[str, str, bool]:
    """Store, rename or complete a file that may come in; (its name, what was done, whether lit's collection has it
    only now). `gives` is what this command knows of it: what its row lacks is filled in, and when the file named is the
    library's own, replaced. `used`: the .bib's keys."""
    path, here = it.path, it.here
    ext = suffix(here, path) if here and it.collected else extension(path, kind(path))
    mine = path if lib.linked and lib.name_of(path, lib.own) else None      # in the worktree's own folder: it moves
    twins = [n for n in lib.same_bytes(path, sha) if n != here]
    held = holders(shelf, a.key, a.part) if a.key else []
    if a.key:
        no_clash(lib, shelf, a.key, a.part)
    known = bool(here and here in shelf.stored)
    current = here if here and (known or not twins or here in held) else twin_for(lib, a, twins, held, used)
    freed: set[tuple[str, str]] = set()             # this computer's own pairs that --replace replaces
    if it.collected and here not in held and (same := [n for n in twins if n in held]):
        current = same[0]                           # another name of the one file, which the key has already
        freed |= {(here, sha)} & {*lib.record.own}
    if current in held or current and current != here and not a.key:
        target = current                                                    # it is where it should be
        its = suffix(current, shelf.files[current]) if a.name and current.startswith(f"{SOURCES}/") else None
        if its is not None and current.lower() not in (
                f"{SOURCES}/{named(a.name, its)}{its}".lower(),
                lib.free_name(SOURCES, named(a.name, its), its, sha, but=current).lower()):
            say.append(f"{current} keeps its name: `sources.py add {shlex.quote(str(lib.lit / current))} "
                       f"--name={shlex.quote(a.name)}` gives it this one")     # such as a name the hook gave it
    else:
        others = in_the_way(lib, shelf, a, sha, current, held)
        stem = stem_for(a.key, a.part) if a.key else named(a.name, ext)
        wanted = f"{PDFS if a.key else SOURCES}/{stem}{ext}".lower()
        for (n, x), (st, m) in sorted(shelf.state.items()) if a.replace else ():
            if st == "moved" and n.lower() == wanted:   # its file renamed by hand, or set aside by a stopped --replace:
                if (m, x) not in lib.record.own:        # recorded where it is, as index would, before the name is freed
                    index_one(lib, m, shelf.files[m], x, keys_by_stem(used), used, say)
                if (m, x) in lib.record.own:
                    freed.add((n, x))
        for (old, x), at in others.items():
            freed |= {o for o in lib.record.own if o == (old, x) or o[0] == old and old in held}
            say.append(f"{old} is now {set_aside(lib, old, at, a.key, a.part)}")
        target = here if here and current == here and here.lower() == wanted else \
            lib.free_name(PDFS if a.key else SOURCES, stem, ext, sha, but=current, freed=frozenset(freed))
    row = row_for(lib, a, it, current, target, sha, gives, say)
    was = lib.known(current, sha).get("key") if current else ""
    if was and was != row["key"] and was in used:                      # renamed, or given to another key
        say.append(f"{was} has no stored copy now: this was its file")
    private = a.private or lib.record.private(row) or lib.held_private(sha, [*twins, *filter(None, (here, current))])
    replaced = sorted(o for o in freed if o[0].lower() == target.lower() and o in lib.record.own or o == (here, sha))
    there = bool(current and lib.only_there(current, sha))
    stopped = any(s == sha for _, s in lib.record.storing)             # an `add` of it stopped before its row
    if private and (it.collected or lib.shared.files.get(sha, NOT_THERE).state != collection.NO):
        say.append(f"lit's collection has these bytes all the same, and lit deletes no file there: `lit collection "
                   f"exclude {sha} --why <text>` takes them out of every search")
    if current and not there:
        lib.movable(current, target)                                   # refused before lit stores a file
    link = current if current and (lib.lit / current).is_symlink() else ""      # in the folders: no stored copy
    taken, stays = (False, "") if private or there else share(lib, it, row, "" if link else current, say, link)
    # the bytes that this computer stored under the name before: this add replaces them
    earlier = [(n, s) for n, s in sorted(lib.record.own) if n == current and s != sha] if current else []
    gone = [*earlier, *(o for o in replaced if o not in earlier)]
    if taken and (link or not current):
        lib.keep(row, *([(current, sha)] if link else []), *gone, link=link)
        how = "stored as"
        if link:
            say.append(f"the link {(LIT / link).as_posix()} was removed: the file that it led to is stored")
    elif current:
        lib.rename(current, row, private, *gone, stays=stays)
        how = "recorded" if current == here == target else "stored already, as" if current == target else \
            f"{current} is now"
    else:
        lib.store(path, target, row, private, *gone, stays=stays)
        how = "stored as"
    spare = path if here and here != current and not it.collected else mine
    if spare and spare_copy(lib, spare, target, sha, say):
        say.append(f"{spare} had the same bytes and was removed" if spare != mine else
                   f"moved from {spare}, which would go with the worktree")
    elif download(lib, path) and spare_copy(lib, path, target, sha, say):
        say.append(f"the download {path} was removed: its copy is stored")
    return target, how, taken or stopped and there


# -- into lit's collection (collection wiring spec §4.3) ------------------------------------------------------------

def share(lib: Library, it: Given, row: dict, current: str, say: list[str], link: str) -> tuple[bool, str]:
    """Put a file that isn't private in lit's collection, under the name that its row has, when the project uses it:
    (whether it is whole there now, why it has to stay out of it, for the record). `say` gets why a file is stored in
    the project only. `current`: its name when it is in the project's folders already; `link`: that of a link there to
    it.

    A file that is new gets a line in the record first (Record.storing). It stays out, whatever is said of it later,
    when the place it is really in is a project that isn't in the collection or has it as private: lit says so (put), or
    `foreign`. For any other trouble the command stops."""
    shared, sha = lib.shared, row["sha256"]
    uses = shared.state == collection.IN
    stays = "" if it.collected else foreign(lib, it.path, sha, asked=uses)
    if not uses:
        if shared.state == collection.LINKED:
            say.append(f"{shared.why}: {ALONE}")
        return False, stays
    if not collection.takes(it.path):
        say.append(f"the collection doesn't take {KINDS.get(kind(it.path), 'this kind of file')}: {ALONE}")
        return False, stays
    code = ""
    if not stays:
        if not current:
            lib.log({k: v for k, v in row.items() if k != "file"}, storing=row["file"], was=link)
        here = lib.lit / current if current else None
        # each place that the bytes are in has a say; a file of the collection is asked for by its bytes alone
        for src in dict.fromkeys([here] if it.collected else [it.path, *([here] if here else [])]):
            code, why = collection.put(lib, sha, row["file"], src, named=src == it.path)
            if code:
                break
        stays = why if code in (collection.PROJECT, collection.STAYS) else ""
    if stays:
        say.append(f"it stays out of lit's collection, {ALONE}: {stays}")
        return False, stays
    now = lib.shared.files[sha]
    if code == collection.KIND:
        say.append(f"the collection doesn't take it ({why}): {ALONE}")
    elif code and now.state != collection.UNREADABLE:
        if not current:
            lib.log({"sha256": sha, "storing": ""})                    # it isn't about to be stored any more
        raise Refused(f"{it.path} wasn't stored: {why}")
    elif now.path is None:
        say.append("lit's collection has another file under its name, one that is still arriving from another "
                   "computer, was changed or can't be read: a copy is stored in the project too")
    elif current:
        say.append("lit's collection has it too")
    return now.path is not None and not code, ""


def foreign(lib: Library, path: Path, sha: str, asked: bool) -> str:
    """Why a file has to stay out of lit's collection that lit doesn't tell (put). Of a file that lit is `asked` for: a
    kit project that it is really in has it as private, or its record can't be read. Of another: it is really in another
    project; this project can join the collection later, and no command can tell then where the file came from. A link
    that a person named is no reason: the place that its file is really in decides, as for any file (collection wiring
    spec §10, question 1)."""
    try:
        str(path).encode()
    except UnicodeEncodeError:
        return "lit can't take its path, which has bytes that are no text"
    real = path.resolve()
    for top in (d for d in real.parents if (d / CONFIG_REL).is_file()):
        try:
            its = Library(top)
            its.read_record()
            its.read_index(save=False)
            names = {n for n, s in its.pairs() if s == sha} | {its.name_of(real, base) for base in (its.lit, its.own)}
            if its.held_private(sha, names - {""}):
                return "this project has the same bytes as private, under another name" \
                    if its.home.resolve() == lib.home.resolve() else f"{top} has it as private"
        except (KitError, OSError) as e:
            return f"whether {top} has it as private can't be told ({e})"
    if asked:
        return ""
    return f"it came from another project, {real.parent}" if lib.outside(real) else ""


def of_the_library(lib: Library, real: Path) -> bool:
    """Whether a real path is a file of the library's folders, or a PDF of one of the project's lit runs
    (notes/lit/searches/<run>/pdfs/): a link that leads to one is judged by that file's own place."""
    for base in {lib.lit.resolve(), lib.own.resolve()}:
        if real.is_relative_to(base / PDFS) or real.is_relative_to(base / SOURCES) \
                or real.parent.name == PDFS and real.parent.parent.parent == base / "searches":
            return True
    return False

def spare_copy(lib: Library, path: Path, target: str, sha: str, say: list[str]) -> bool:
    """Remove a second copy of a stored file: only when it isn't that file itself (through a link), git doesn't track
    it, and both have the bytes, each read again just now. Whether it was removed. A stored file that is only in lit's
    collection is the copy there that lit named: files() leaves its name out while the folders have its bytes under
    another name, as the second copy does."""
    stored = lib.files().get(target) or lib.shared.files.get(sha, NOT_THERE).path
    if stored is None or not path.is_file() or same_file(path, stored) or path.is_symlink() and not path.exists():
        return False
    if lib.tracked(path):
        say.append(f"{path} has the same bytes, and stays: git tracks it")
        return False
    if sha256(stored) != sha or sha256(path) != sha:
        return False
    lib.own_path(path).unlink()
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
    files = lib.files()
    key = {n: lib.known(n, lib.sha_of(files[n])).get("key") for n in twins}
    own = [n for n in twins if n in held or key[n] == a.key]
    if own:
        return own[0]
    return next((n for n in twins if key[n] not in used), "")


def row_for(lib: Library, a, it: Given, current: str, target: str, sha: str, gives: dict, say: list[str]) -> dict:
    """The file's row: what was written of it, completed by this command."""
    old, before = lib.known(current, sha) if current else {}, lib.record.by_sha.get(sha)
    if not current and before and before["file"] not in lib.files():                                  # lost, and back
        old = {k: v for k, v in before.items() if k in ("title", "url", "note", "key")}
    if a.key and old.get("key") and old["key"] != a.key:                  # it was another reference's: not its title
        old = {**old, "title": ""}
    said = {k: v for k, v in (("url", gives["url"]), ("title", a.title)) if v}
    first = said if current and current == it.here else {}                       # said of this very file: it replaces
    origin = a.origin or (old.get("origin") if current else "") \
        or ("user" if in_inbox(lib, it.path) and not download(lib, it.path) else "") or it.origin or "web"
    if current and old.get("origin") and current != it.here:
        origin = old["origin"]                                                   # it was here before this command
    key = a.key or (old.get("key", "") if current == target else "")
    over = "; ".join(x for x in say if x.startswith("stored with --anyway"))
    note = "; ".join(x for x in (old.get("note"), over) if x and (x != over or over not in (old.get("note") or "")))
    return new_row(file=target, key=key, title=first.get("title") or old.get("title") or gives["title"],
                   url=first.get("url") or old.get("url") or gives["url"], origin=origin,
                   saved=old.get("saved") or today(), bytes=it.path.stat().st_size, sha256=sha, note=note)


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
    for name, path in lib.in_folders(lib.own).items() if lib.linked else ():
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
            say.append(f"{name} was in this worktree, and is " + (
                f"in lit's collection already, as {there[0]}: this copy was removed" if lib.apart(there[0]) else
                f"now {there[0]} in the main checkout"))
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
        done["recorded"] += finish(lib, left)
        own_odd = list(lib.odd.get(lib.own, [])) if lib.linked else []
        files, apart = lib.files(), {*lib.collected().values()}
        shas = {n: lib.sha_of(p) if p.is_file() else "" for n, p in files.items()}
        for name, sha in shas.items():                     # every private byte known before any row is written
            if sha and sha not in lib.record.shas and is_private(lib, name, sha):
                lib.log({"sha256": sha}, private=True)
        for name, sha in shas.items():
            if files[name] in apart and (name, sha) not in lib.record.own:
                continue                                    # another computer's, only in the collection: it has its row
            try:
                done[index_one(lib, name, files[name], sha, stems, refs.entries, left)] += 1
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


def finish(lib: Library, left: list[str]) -> int:
    """The files that an `add` had stored in lit's collection when it stopped (Record.storing): the name there, the row
    and the record's line, as `add` writes them. How many there were. Bytes that are private, or that have to stay out
    (another project put them there), get no name."""
    done = 0
    for (name, sha), line in sorted(lib.record.storing.items()):
        if (name, sha) not in lib.collected() or is_private(lib, name, sha) or sha in lib.record.stays:
            continue
        _, why = collection.put(lib, sha, name)
        if why:
            left.append(f"{name}: {why}")
            continue
        link = str(line.get("was") or "")
        at = lib.lit / link
        led = at.is_symlink() and at.is_file() and lib.sha_of(at) == sha
        lib.keep(lib.known(name, sha), *([(link, sha)] if link else []), link=link if led else "")
        done += 1
    return done


def index_one(lib: Library, name: str, path: Path, sha: str, stems: dict[str, str], entries: dict,
              say: list[str]) -> str:
    """One file's row: recorded (this computer's record had it), found (new), private, or "" when there was nothing to
    write. No file is renamed, and no row changes or goes: a row is added when the file is new here (no (name, sha256)
    of this computer's own), or says what the rows of its (name, sha256) don't (a key that the .bib has only now). A
    new file takes what this computer wrote of the bytes it is a copy of: a file renamed or copied by hand. `sha` is ""
    for a dead link."""
    if not sha:
        say.append(f"{name}: a link that leads to no file; left out: put the file in its place, or remove the link")
        return ""
    own = (name, sha) in lib.record.own
    if not own and any(n == name for n, _ in lib.record.own):
        say.append(f"{name} changed since it was saved; left as it is: if that is right, record it with add")
        return ""
    if path.is_symlink():                                  # a link in the folder becomes the file it points to
        real = path.resolve()                                   # lit follows no link that no one named
        lib.mark(sha, stays=foreign(lib, path, sha, asked=False)
                 or ("" if of_the_library(lib, real) else f"it came through a link, from {real}"))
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
        if copy.state in ("collected", "arriving"):
            raise Refused(f"{key} has a copy, {copy.what}, {said_of(copy.state, copy.more)}")
        if copy.state == "unchecked":
            raise Refused(f"{key} may have a copy, {copy.what}, {said_of(copy.state, copy.more)}")
        if copy.state == "two":
            raise Refused(f"{key} has a copy, {in_words(copy)}")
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
        shelf = Shelf(lib)
        lost = [it for it in shelf.lost if it[0] == name]
        stopped = [sha for n, sha in lib.record.storing if n == name]
        for sha in stopped:
            lib.log({"sha256": sha, "storing": ""})
        if stopped and not lost:
            print(f"sources: {name} isn't about to be stored any more")
            return 0
        if not lost and (there := [it for (n, _), it in sorted(shelf.there.items()) if n == name]):
            raise Refused(f"{name} is {said_of(*there[0])}; `none` is for a file that is gone")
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

def waiting(lib: Library, shas: set[str]) -> tuple[list[Path], list[Path]]:
    """The inbox's files whose bytes the library lacks, a worktree's own inbox too, Claude's downloads included; and,
    apart, the links there that lead to such bytes: a link is no stored copy, nor a file to add, and `add` follows one
    only when the user names it."""
    files, links = [], []
    for base in dict.fromkeys((lib.lit, lib.own)):
        for path in sorted((base / INBOX).rglob("*")) if (base / INBOX).is_dir() else ():
            hidden = path.name.startswith(".") and not path.name.startswith(DOWNLOAD)
            if path.is_file() and not hidden and path.name != NEEDS \
                    and path.suffix.lower() not in UNFINISHED and sha256(path) not in shas:
                (links if path.is_symlink() else files).append(path)
    return files, links


def describe(refs: References, key: str) -> str:
    entry = refs.entries.get(key, {})
    title = plain(entry.get("title", ""))
    at = link(entry)
    return f"{key} ({refs.cited.get(key, 'asked for')})" + (f': "{title}"' if title else "") + (f", {at}" if at else "")


def check_keys(lib: Library, keys: list[str]) -> int:
    with lib.writing():
        shelf = Shelf(lib)
    copies = {k: shelf.copy(k) for k in keys}
    for key, copy in copies.items():
        print(f"{key}: {in_words(copy)}")
    return 0 if all(c.settled for c in copies.values()) else 1


def in_words(copy: Copy) -> str:
    if copy.state in ("collected", "arriving"):
        return f"{copy.what}, {said_of(copy.state, copy.more)}"
    said = {"here": "{}", "elsewhere": "{}, on another computer", "settled": "settled: {}", "none": "no copy: {}",
            "lost": "lost: {} is gone from this computer", "changed": "{}: its bytes changed since it was saved; if "
            "that is right, `add` it again", "link": "{} is a link, not a stored copy; `index` puts the "
            "file it leads to in its place", "gone": f"{{}} is {GONE}", "unchecked": f"{{}}: {UNSEEN}: {copy.more}",
            "two": f"{{}}: {copy.more}",
            "": "no stored copy, and no reason"}
    return said[copy.state].format(copy.what)


def uncollected(lib: Library) -> list[str]:
    """The files in the library's folders that lit's collection takes and doesn't have. Left out: a private file (by its
    bytes, under any name), one from a project that isn't in the collection (`stays`), and a link. `lib.shared` has the
    answer for each of them."""
    out, held = [], lib.private_shas()
    for name, path in lib.in_folders().items():
        if path.is_symlink() or not path.is_file():
            continue
        sha = lib.sha_of(path)
        found = lib.shared.files.get(sha)
        if found and found.state in (collection.NO, collection.GONE) and sha not in lib.record.stays \
                and sha not in held and collection.takes(path):
            out.append(name)
    return out


def not_in_collection(names: list[str]) -> tuple[str, str, list[str]]:
    return "not in the collection", "`collect` adds them", names


def show(head: str, what: str, items: list[str]) -> None:
    if items:
        print(f"{head} ({len(items)}): {what}")
        print("".join(f"  {x}\n" for x in items), end="")


def check_collection(lib: Library) -> int:
    """The files that lit's collection lacks, and no other list: for a quick look before a commit."""
    lib.read_record()
    lib.read_index(save=False)
    lib.shared = collection.ask(lib, "here")
    left, state, why = uncollected(lib), lib.shared.state, lib.shared.why
    show(*not_in_collection(left))
    if state == collection.UNREACHABLE or state in (collection.NO_LIT, collection.OLD_LIT) and collection.says_in(lib):
        print(f"not checked: which files lit's collection has: {why}")
        return 1
    if not left:
        print("ok: lit's collection has every file here that it takes" if state in ("", collection.IN) else
              f"ok: this project doesn't use lit's collection: {why}")
    return 1 if left else 0


def late(first: str) -> bool:
    """Whether a file was first stored so long ago that it should have been synced here."""
    try:
        return dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(first) > dt.timedelta(days=LATE_DAYS)
    except (ValueError, TypeError):
        return True


def check(lib: Library, keys: list[str]) -> int:
    if keys:
        return check_keys(lib, keys)
    refs = references(lib)
    with lib.writing():
        links = {lib.sha_of(f) for f in lib.in_folders().values() if f.is_symlink() and f.is_file()}
        lib.shared = collection.ask(lib, "all", given=links or None)
        shelf = Shelf(lib)
        shas = {*shelf.shas.values(), *(sha for _, sha in shelf.collected)}
        lacking = uncollected(lib)
        inbox, inbox_links = waiting(lib, shas)
        strayed = strays_of(lib, lib.own, shas) if lib.linked else []
        own_odd = list(lib.odd.get(lib.own, [])) if lib.linked else []
        others = [(wt, strays_of(lib, wt / lib.prefix / LIT, shas)) for wt in worktrees(lib)]
    bare = [k for k in refs.cited if shelf.copy(k).wanted]
    dead = {n for n in shelf.dead if shelf.known.get(n)}                 # stored once, now a link to nothing
    half = {n for n, sha in lib.record.storing if (n, sha) in lib.collected() and sha not in lib.record.stays}
    rowless = [n for n in shelf.files if n not in shelf.stored and n not in shelf.changed and n not in dead | half
               and n not in shelf.links - shelf.dead and not is_private(lib, n, shelf.shas.get(n, ""))]
    twice = Counter(n for n, _ in shelf.lost)
    unseen = [f"{n}: {more}" for (n, _), (st, more) in sorted(shelf.there.items()) if st == "unchecked"]
    coming = {f"{n} (since {more[:10]})": late(more) for (n, _), (st, more) in sorted(shelf.there.items())
              if st == "arriving"}
    lists = [
        ("no stored copy", "add one, or `needs` lists them for the user, or `none` records why there is none",
         [describe(refs, k) for k in sorted(bare)]),
        ("lost", "put the same file back, or get it again and `add` it; `none` when it is gone for good",
         [f"{n}: " + (GONE if shelf.state[n, sha][0] == "gone" else f"gone from {lib.home}")
          + (f" ({sha[:12]})" if twice[n] > 1 else "")
          + (f"; it came from {r['url']}" if r.get("url") else f"; its origin is {r.get('origin')}, without a link")
          + same_link(shelf, lib, n, r) for (n, sha), r in sorted(shelf.lost.items())]
         + [f"{n}: a link that leads to no file" + (f"; it came from {r['url']}" if (r := shelf.known.get(n) or {})
                                                     .get("url") else "") for n in sorted(dead)]
         + [f"{n}: its bytes changed since it was saved; if that is right, `add` it again"
            for n in sorted(shelf.changed)]),
        ("not stored", "an `add` stopped before it had stored the file: run it again with the same file, or `none` "
         "with this name when it isn't wanted",
         sorted(n for n, sha in lib.record.storing if (n, sha) not in lib.collected() or sha in lib.record.stays)),
        ("not in the index", "`index` writes their rows",
         [f"{n}: an `add` stopped before it had written its row and this computer's record" for n in sorted(half)]
         + [n + unindexed(lib, shelf, n, shelf.shas.get(n, "")) for n in sorted(rowless)]
         + [f"{n}: a link, not a stored copy; " + (
             "`add` it by this name, and lit's collection gets the file it leads to; `index` puts a copy in its place "
             "that stays out of the collection" if lib.shared.state == collection.IN else
             "`index` puts the file it leads to in its place")
            for n in sorted(shelf.links - shelf.dead - half)]
         + [f"{n}: {LINK_HERE}" if (lib.own / n).is_symlink() else
            f"{n}: in this worktree's own folder, and lost with it; `index` moves it to the main checkout"
            for n in strayed]
         + [f"{n}: in this worktree's own folder, and lost with it; rename it (the index can't hold this name), then "
            "`index` moves it" for n in own_odd]
         + [f"{n}: in the worktree {wt}, and lost with it; run `index` there" for wt, names in others for n in names]
         + [f"{n}: rename it, the index can't hold this name" for n in shelf.odd]),
        ("waiting in the inbox", "read each one's first page, then `add` it with --key or --name, and --origin user; "
         "a download of yours (.web-) that `add` refused: delete it",
         [str(p) for p in inbox]),
        ("links in the inbox", "`add` one only when the user names it: the file that it leads to is stored",
         [f"{p}: a link, not a stored copy" for p in inbox_links]),
        not_in_collection(lacking),
        (UNSEEN, "they can be there all the same: don't download them again", unseen),
        (f"not synced here for over {LATE_DAYS} days", "in lit's collection since then: look whether its folder syncs "
         "on this computer, and on the one that stored them", [text for text, old in coming.items() if old])]
    for head, what, items in lists:
        show(head, what, items)
    private = sum(1 for n in shelf.files if is_private(lib, n, shelf.shas.get(n, "")))
    if shelf.replaced:
        n = len(shelf.replaced)
        print(f"{n} {'file' if n == 1 else 'files'} of this computer's replaced by another version here, not lost:")
        print("".join(f"  {name}: replaced by {m}\n" for (name, _), m in sorted(shelf.replaced.items())), end="")
    if recent := [text for text, old in coming.items() if not old]:
        n = len(recent)
        print(f"{n} {'file is' if n == 1 else 'files are'} in lit's collection, and not synced here yet:")
        print("".join(f"  {text}\n" for text in recent), end="")
    if shelf.elsewhere:
        n = len(shelf.elsewhere)
        print(f"{n} {'file is' if n == 1 else 'files are'} on another computer")
    if shelf.settled:
        n = len(shelf.settled)
        print(f"{n} lost {'file' if n == 1 else 'files'} settled with `none`")
    if private:
        print(f"{private} private, not in the index")
    gaps = refs.gaps + ([f"which files lit's collection has: {lib.shared.why}"]
                        if lib.shared.state == collection.UNREACHABLE else [])
    for gap in gaps:
        print(f"not checked: {gap}")
    ignored_index(lib)
    if any(items for _, _, items in lists) or gaps:
        return 1
    print(f"ok: {len(refs.cited)} references have a stored copy or a reason; {len(shelf.files)} files in the library"
          + (f", {len(shelf.apart)} of them only in lit's collection" if shelf.apart else ""))
    return 0


def strays_of(lib: Library, base: Path, shas: set[str]) -> list[str]:
    """The files in a worktree's own folders that go with it: in this worktree, all but those git tracks whose bytes
    the library has (`index` moves them); in another one, those git doesn't track whose bytes the library lacks. Odd
    names are in lib.odd[base]."""
    out = []
    if base.is_symlink() or any((base / t).is_symlink() for t in (PDFS, SOURCES)):
        return out
    files = lib.in_folders(base)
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
    found = sorted(n for (m, s), (st, n) in shelf.state.items()
                   if st in ("stored", "collected") and lib.known(m, s).get("url") == url)
    return (f"; {found[0]} came from the same link: if it is a version of this document, `sources.py none "
            f"{shlex.quote(name)} --why {shlex.quote('replaced by ' + found[0])}` settles the loss") if found else ""


def needs(lib: Library) -> int:
    refs = references(lib)
    with lib.writing():
        shelf = Shelf(lib)
        bare = sorted(k for k in refs.cited if shelf.copy(k).wanted)
        unseen = [c.more for k in refs.cited if (c := shelf.copy(k)).state == "unchecked"]
        what = "reference" if len(unseen) == 1 else "references"
        gaps = refs.gaps + ([f"{len(unseen)} {what} whose file {UNSEEN}: {unseen[0]}"] if unseen else [])
        path = lib.lit / INBOX / NEEDS
        if bare:
            atomic_write(path, needs_text(lib, refs, bare))
        elif path.exists() and not gaps:
            lib.own_path(path).unlink()
    for gap in gaps:
        print(f"not checked: {gap}")
    if bare:
        print(f"sources: {len(bare)} {'reference' if len(bare) == 1 else 'references'} to download, in {path}")
    else:
        print("sources: nothing to download" + (", as far as could be checked" if gaps else ""))
    return 1 if gaps else 0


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
    """The SHA-256 of each file that this computer holds as private or that has to stay out for where it came from, one
    a line, for lit's collection to leave out (lit collection add --skip-list). It reads the record, the index and the
    files in the folders, writes nothing, and doesn't ask lit."""
    lib.read_record()
    lib.read_index(save=False)
    shas = lib.private_shas() | lib.record.stays
    print("".join(f"{s}\n" for s in sorted(shas)), end="")
    return 0


def paths(lib: Library, asked: list[str]) -> int:
    """Where each source can be opened here: a key's copy, or a file of the library by its name; all of them when none
    is asked for. One that can't be opened is named with the reason (exit 1 when it was asked for). It writes
    nothing."""
    lib.read_record()
    lib.read_index(save=False)
    shelf, good = Shelf(lib), True
    if not asked:
        found = [(n, str(p)) for n, p in shelf.files.items() if n not in shelf.dead]
        found += [(n, str(shelf.collected.get((n, s)) or said_of(*it))) for (n, s), it in shelf.there.items()]
        found += [(n, GONE if shelf.state[n, s][0] == "gone" else HERE_NOT) for n, s in shelf.lost]
        found += [(n, ELSEWHERE) for n, _ in shelf.elsewhere]
        print("".join(f"{n}: {what}\n" for n, what in sorted(found)), end="")
    for text in asked:
        name = text.removeprefix(f"{LIT.as_posix()}/")
        if name.startswith((f"{PDFS}/", f"{SOURCES}/")):
            path, words = named_file(shelf, name)
        else:
            copy = shelf.copy(text)
            path, words = copy.path, in_words(copy)
        print(f"{text}: {path or words}")
        good = good and path is not None
    return 0 if good else 1


def named_file(shelf: Shelf, name: str) -> tuple[Path | None, str]:
    """(where the library's file of a name can be opened here, or why it can't be): this computer's own file, else the
    one that another computer gave that name. Two files of two other computers are both named, by their sha256."""
    if name in shelf.files and name not in shelf.dead:
        return shelf.files[name], ""
    own = [(it, st, m) for it, (st, m) in sorted(shelf.state.items()) if it[0] == name]
    for it, st, m in own:
        if st == "moved":
            return shelf.files[m], ""
        if st == "replaced":
            return None, f"replaced by {m}"
        return None, said_of(*shelf.there[it]) if it in shelf.there else GONE if st == "gone" else HERE_NOT
    found = [(s, shelf.collected.get((n, s)), it) for (n, s), it in sorted(shelf.there.items()) if n == name]
    if len(found) > 1:
        return None, two_files(found)
    if found:
        return found[0][1], said_of(*found[0][2])
    settled = next((why for (n, _), why in sorted(shelf.settled.items()) if n == name), None)
    if settled is not None:
        return None, f"settled: {settled}"
    return None, ELSEWHERE if any(n == name for n, _ in shelf.elsewhere) else "no such file in the library"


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
    p.add_argument("--collection", action="store_true", help="only the files that lit's collection lacks")
    out.append(p)
    p = sub.add_parser("path")
    p.add_argument("names", nargs="*", metavar="KEY or NAME")
    out += [p, sub.add_parser("needs"), sub.add_parser("private")]
    p = sub.add_parser("collect")
    p.add_argument("--delete", action="store_true",
                   help="count the old copies in the project that can be deleted, and say what stays and why")
    p.add_argument("--yes", action="store_true", help="with --delete: delete them")
    out.append(p)
    p = sub.add_parser("restore")
    p.add_argument("--all", action="store_true", help="also the files that only other computers' rows name")
    out.append(p)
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
    if a.cmd == "check" and a.collection and a.keys:
        ap.error("--collection takes no key")
    if a.cmd == "collect" and a.yes and not a.delete:
        ap.error("--yes goes with --delete")
    try:
        lib = Library(a.project)
        if a.cmd == "strays":
            from source_strays import strays
            return strays(lib, every=a.all, names=a.names, ignore=a.ignore)
        if a.cmd in ("collect", "restore"):
            import source_collect
            return source_collect.collect(lib, a.delete, a.yes) if a.cmd == "collect" else \
                source_collect.restore(lib, a.all)
        run = {"where": lambda: where(lib, a.inbox), "add": lambda: add(lib, a), "index": lambda: index(lib),
               "none": lambda: none(lib, a.key, a.why), "path": lambda: paths(lib, a.names),
               "check": lambda: check_collection(lib) if a.collection else check(lib, a.keys),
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
