"""lit inbox and lit confirm (lit spec §6.2, §6.5).

`lit inbox` files the PDFs a person downloaded. For each PDF in the folder (by default the run's inbox/), it ranks
the selected papers by the DOI printed on page 1, then whether the identity check passes, then a missing paper
ahead of one with a file, then the count of title words matched (so a generic title can't match every file), then
the author, and prints the top two. With --apply it files a PDF whose best match passes the identity check, or the
paper --as names; when --as names any file, --apply files only the named files, and reports what a run without --as
would do with the others, which no named file then sees as filed (lit 0.7.4). A best match is filed by itself only
when no other selected paper has as high a share of its title words found and as many of them (lit 0.7.4: a project's
inbox filed a paper whose author was probably found in the references over the right one, whose author line the text
layer garbled). Filing copies the file to pdfs/<W>.pdf (a file already there set aside as <W>.prev.pdf, or the next
free name) and sets the paper's retrieval to `ok (library)`. Without --as it never replaces a paper's `ok` file, and
skips a file whose SHA-256 was ever filed (or is a .prev copy); --as files it whatever the check says, and only sets
the retrieval when the bytes already are that paper's file. A scan, a `check`, a tie and a paper with a short title
are filed only with --as; an unreadable file is reported and left. A file that a person refused for a paper
(`confirm no`) is filed for it again only with --as, which undoes a mistaken no. The inbox is never modified: files are read and
copied, and lit never logs the names of files it didn't file. No network.

In a project that uses lit's collection a file is filed there and not in pdfs/ (lit_retrieval.placed), and
--apply stops first while the collection can't be reached. A file filed before is stored again when it is the paper's
file and can't be opened here now: only its bytes, so the paper's line and retrieval stay.

Whose a file is goes on its line, in every project, since a project can join the collection later (lit_places): `stays`
when its real path is in another project that isn't in the collection. Such a file is filed in pdfs/, and lit never puts
it in the collection (staying). `own` when it is a project's own file, such as a draft: `lit fetch` gives it to no other
project (owned). A copy of a file that a line marks is marked too.

`lit confirm <run> W yes|no` settles a `check` or a `scan`: yes makes it `ok`, by a person; no sets the file aside in
pdfs/rejected/ (`wrong-paper`, by a person), and the paper is missing again. A file that is only in the collection is
copied there: the collection keeps its own, which may be another paper's. No also takes out an `ok` file, when
reading it showed that it is another document (screening spec §5). To undo a mistaken no, the folder is pdfs/rejected/
and --as names the file."""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_identity  # noqa: E402
import lit_pdf  # noqa: E402
import lit_places  # noqa: E402
import lit_runfiles  # noqa: E402
import lit_where  # noqa: E402
from lit_download import MAX_BYTES  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_retrieval import (collected, decisions, examine, file_lines, finished, keep, make_text,  # noqa: E402
                           move_in, ok_value, placed, recover, refused, sha256, take_out, value_of)
from lit_store import PAPER_RE, has_file, num  # noqa: E402

AUTHOR_RANK = {True: 2, None: 1, False: 0}
STAYS = "it came from another project, which isn't in lit's collection or which lit can't tell"    # no name: git has it


def resolve(store, wid: str, works: dict, where: str) -> str:
    final = store.resolve(wid)
    if final != wid:
        print(f"lit: {where}: {wid} merged into {final}; using {final}", file=sys.stderr)
    if final not in works:
        raise LitError(f"{where}: {final}: no such paper in works.csv")
    return final


def named(store, pairs: list[str], folder: Path, works: dict) -> dict[str, str]:
    """--as <file.pdf>=W0012 ...: file name -> paper. A name that isn't a PDF file in the folder, or a paper not in
    works.csv, stops the command before anything is filed."""
    out = {}
    for pair in pairs:
        name, eq, wid = pair.rpartition("=")
        if not eq or not name or not PAPER_RE.fullmatch(wid):
            raise LitError(f"--as {pair}: write <file.pdf>=W0012")
        f = folder / name
        if f.parent != folder or not f.is_file() or f.suffix.lower() != ".pdf":
            raise LitError(f"--as {pair}: no PDF file {name} in {folder}")
        with f.open("rb") as fh:
            if fh.read(4) != b"%PDF":
                raise LitError(f"--as {pair}: {name} is not a PDF")
        out[name] = resolve(store, wid, works, f"--as {pair}")
    return out


def filed_before(store) -> dict[str, str]:
    """Every digest ever filed in this run -> its paper: the sha256 of each kept download and filing in calls.jsonl
    (but a paper's last one whose file never came in, its command stopped between the line and the move), and each
    .prev copy in pdfs/. The line's own file is looked up, in the run and in lit's collection, not the paper's current
    one."""
    retired, calls, pdfs = store.retired(), store.calls(), store.run / "pdfs"
    never = {id(c) for w, c in decisions(store, calls).items()
             if c.get("sha256") and c["outcome"] == "ok" and not lit_runfiles.has_been(store, w, c["sha256"])}
    out = {c["sha256"]: store.resolve(c["paper"], retired) for c in calls
           if c.get("sha256") and c.get("paper") and c["outcome"] == "ok" and (c.get("identity") or c.get("by"))
           and id(c) not in never}
    for p in pdfs.glob("W*.prev*.pdf"):
        out.setdefault(sha256(p), p.name.split(".", 1)[0])
    return out


def staying(store, f: Path, digest: str) -> str:
    """Why a file of the inbox stays in the run and never goes into lit's collection, "" when it may go there: its real
    path is in another project that isn't in the collection (lit_places.other_project), or a line of a run near this one
    or near the file says that these bytes came from one. It is so whatever the run's own project says of the
    collection, and when none is set."""
    folder, run = f.resolve().parent, store.run.resolve()
    if (folder, "whose") not in store.looked:                       # once a command
        store.looked[folder, "whose"] = lit_places.other_project(folder, lit_places.home(run))
    return store.looked[folder, "whose"] or (
        "it was filed before from another project that isn't in lit's collection"
        if digest in _marked(store, folder, "stays") else "")


def owned(store, f: Path, digest: str) -> bool:
    """Whether a file of the inbox is a project's own, by its place or by a line about these bytes."""
    real = f.resolve()
    return lit_places.own_place(real, lit_places.home(store.run.resolve())) \
        or digest in _marked(store, real.parent, "own")


def _marked(store, folder: Path, mark: str) -> set[str]:
    if (folder, mark) not in store.looked:                          # once a command
        store.looked[folder, mark] = lit_places.marked([store.run.resolve(), folder], mark)
    return store.looked[folder, mark]


def missing(store, digest: str) -> lit_runfiles.PaperFile | None:
    """The file of a paper, when it is this one and can't be opened here, in a project that uses lit's collection."""
    if lit_where.of(store).state != lit_where.IN:
        return None
    named = store.cached("named", lambda: [(lit_runfiles.sha_on(lit_runfiles.line_of(store, w)), w)
                                           for w in store.works()])
    found = (lit_runfiles.paper_file(store, wid) for sha, wid in named if sha == digest)
    return next((f for f in found if f.sha == digest and f.where in lit_runfiles.MISSING), None)


def store_again(store, wid: str, digest: str, tmp: Path, stays: bool) -> None:
    """The bytes of a file that a line names already, from the inbox: into the collection, or into the run when they
    stay there or the collection has their name with other bytes. No line is written, and the retrieval changes only
    when the filing that wrote the line stopped before the file came."""
    if stays or not collected(store, wid, tmp, digest):
        move_in(store, wid, tmp)
    calls = store.calls()
    value = finished(store, wid, store.works()[wid], decisions(store, calls).get(wid),
                     file_lines(calls, store.retired()))
    if value:
        store.set_retrieval(wid, value)
    lit_runfiles.beside(store, wid)


def ranked(t: lit_identity.Text, papers: dict, works: dict) -> list[tuple[tuple, str, lit_identity.Score]]:
    """The selected papers for one PDF, best first: the DOI on page 1, a pass, a paper still missing, the count of
    title words matched, the author (found, unknown, not found); then the lower ID."""
    out = []
    for wid, paper in papers.items():
        s = lit_identity.score(t, paper)
        key = (s.doi, s.identity in ("doi", "pass"), not has_file(works[wid]["retrieval"]), s.matched,
               AUTHOR_RANK[s.am])
        out.append((key, wid, s))
    return sorted(out, key=lambda x: (tuple(-int(v) for v in x[0]), num(x[1])))


def decide(top: list, papers: dict, works: dict, every: list | None = None) -> tuple[str | None, str]:
    """(the paper to file, or None; why not). `every`: all the selected papers ranked (ranked()), for the doubt: a best
    match is filed by itself only when no other selected paper has as high a share of its title words found and at
    least as many of them (lit 0.7.4, lit spec §6.5); a match on the DOI printed on page 1 is never doubted."""
    if not top:
        return None, "no selected paper to match"
    key, wid, s = top[0]
    short = papers[wid].short and (s.doi or 0 < s.matched == s.words)
    if (short or s.identity in ("doi", "pass")) and len(top) > 1 and top[1][0] == key:
        return None, f"{wid} and {top[1][1]} match it equally: name one with --as"
    if short:
        return None, f"{wid} has a title of fewer than 3 words: name it with --as"
    rival = next((w for _, w, r in every or top[1:] if w != wid and r.matched >= s.matched and r.tm >= s.tm),
                 None) if s.identity == "pass" else None              # a match on the DOI is never doubted
    if rival is not None:
        return None, f"{wid} matches, but {rival} has as many of its title words found: name one with --as"
    if s.identity in ("doi", "pass") and works[wid]["retrieval"].startswith("ok"):
        return None, f"{wid} matches but has a file ({works[wid]['retrieval']}): name it with --as to replace it"
    if s.identity in ("doi", "pass"):
        return wid, ""
    if s.identity == "check":
        return None, f"{wid} matches by title words only: name it with --as if it is the paper"
    return None, "not matched"


def inbox(store, folder: Path | None, apply: bool, pairs: list[str]) -> None:
    lit_pdf.need()
    if folder is None:
        folder = store.run / "inbox"
        folder.mkdir(exist_ok=True)                       # a run made before lit 0.2.0 has none
    folder = Path(folder)
    if not folder.is_dir():
        raise LitError(f"no inbox folder at {folder}")
    if apply:
        lit_where.need(store)
    recover(store)                                        # first: what it finishes, the rest of the command sees
    works, records = store.works(), {r["id"]: r for r in store.records()}
    by_name = named(store, pairs, folder, works)
    papers = {w: lit_identity.paper_of(w, works, records) for w in store.selected() if w in works}
    pdfs = store.run / "pdfs"
    pdfs.mkdir(exist_ok=True)
    seen, no = filed_before(store), refused(store)
    would: dict[str, str] = {}      # what a run without --as would file the files --as leaves out as: they see it
    counts = {"filed": 0, "left": 0, "later": 0}
    for f in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"):
        print(f"{f.name}:")
        try:
            data = f.read_bytes() if f.stat().st_size <= MAX_BYTES else b""
        except OSError as e:
            print(f"  can't be read ({e.strerror or e}); left in place")
            counts["left"] += 1
            continue
        digest = hashlib.sha256(data).hexdigest()
        if not data.startswith(b"%PDF"):
            print("  not a PDF, or over 100 MB; left in place")
            counts["left"] += 1
            continue
        held = bool(by_name) and f.name not in by_name      # with --as, only the named files are filed (lit 0.7.4)
        lost = None if f.name in by_name else missing(store, digest)
        if lost is None and f.name not in by_name and (digest in seen or digest in would):
            print(f"  filed before (as {seen.get(digest) or would[digest]}); skipped")
            continue
        if lost is not None:
            print(f"  filed before (as {lost.wid}), and {lost.why}")
            stays = bool(lost.line.get("stays"))
            if not stays and staying(store, f, digest):
                print("  left in place: this copy is in a project that isn't in lit's collection: name it with --as to "
                      "file it in the run")
                counts["left"] += 1
                continue
            if not apply or held:
                print("  would be stored again " + ("by a run without --as" if held else "with --apply"))
                counts["later" if held else "filed"] += 1
                continue
        if (by_name.get(f.name), digest) in no:
            print(f"  a person said that this file isn't {by_name[f.name]} (lit confirm no); --as files it all the same")
        if lost is None and seen.get(digest) not in (None, "", by_name.get(f.name)) \
                and (seen[digest], digest) not in no:
            print(f"  warning: filed before as {seen[digest]}, which keeps that file and its retrieval until a person "
                  "corrects it")
        fd, tmp = tempfile.mkstemp(dir=pdfs, prefix=".inbox-", suffix=".part")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)                     # checked and filed from this copy: the inbox file is never touched
        tmp = Path(tmp)
        try:
            if lost is not None:
                store_again(store, lost.wid, digest, tmp, stays)
                works[lost.wid]["retrieval"] = store.works()[lost.wid]["retrieval"]
                print("  stored again")
                counts["filed"] += 1
                continue
            wid = file_one(store, f, digest, len(data), tmp, by_name, papers, works, records, apply and not held,
                           held)
        finally:
            tmp.unlink(missing_ok=True)
            tmp.with_suffix(".png").unlink(missing_ok=True)
        counts["later" if wid and held else "filed" if wid else "left"] += 1
        if wid:                         # a file held back is never filed by this command: no named file sees it
            (would if held else seen)[digest] = wid
    print(f"inbox: {counts['filed']} {'filed' if apply else 'would be filed'}, {counts['left']} left in place"
          + ("" if apply else " (no --apply)")
          + (f"; {counts['later']} would be filed by a run without --as" if counts["later"] else ""))


def file_one(store, f, digest, size, tmp, by_name, papers, works, records, apply, held=False) -> str | None:
    """Examine one inbox file's copy and file it, or say why not; the paper it was filed as (or, without --apply,
    would be), or None. `held`: a file --as doesn't name, which only a run without --as would file."""
    name, t = f.name, examine(tmp)
    if t is None:
        print("  unreadable (poppler can't read it); left in place")
        return None
    person = name in by_name
    if person:
        wid = by_name[name]
    elif t.chars < lit_identity.SCAN_CHARS:
        print("  left in place: a scan (no text layer): name its paper with --as, then confirm")
        return None
    else:
        every = ranked(t, papers, works)
        top = every[:2]
        for n, (_, w, s) in enumerate(top, 1):
            print(f"  {n}. {w} ({works[w]['retrieval'] or 'not tried'}): {s.identity}; {s.line()}")
        wid, why = decide(top, papers, works, every)
        if wid is None:
            print(f"  left in place: {why}")
            return None
    s = lit_identity.score(t, lit_identity.paper_of(wid, works, records))
    value = ("scan" if s.scan else ok_value("inbox")) if person else value_of(s, "inbox")
    current = lit_runfiles.paper_file(store, wid)
    same = current.path is not None and current.sha == digest        # else it is stored again from this copy
    stays = staying(store, f, digest)
    said = f"  it stays in the run: {stays}" if stays and lit_where.of(store).state != lit_where.UNSET else ""
    if not apply:                 # this command's copy of works.csv: later files see what --apply would have done
        print(f"  would be filed as {wid} ({value}) " + ("by a run without --as" if held else "with --apply")
              + (" (it is that file already)" if same else ""))
        if said:
            print(said)
        works[wid]["retrieval"] = value
        return wid
    in_place = not same and placed(store, wid, tmp, digest, bool(stays))                      # before the line
    store.log_call(service="inbox", purpose="inbox", outcome="ok", request=digest, paper=wid,      # before the move
                   identity=s.identity if s.kept else None, by="person" if person else "script",
                   sha256=digest, size=size, file=name, note=s.line(), stays=STAYS if stays else None,
                   own=True if owned(store, f, digest) else None)
    if not same and not in_place:
        keep(store, wid, tmp, s.scan)
    store.set_retrieval(wid, value)
    if in_place:
        make_text(store, wid, digest)
    works[wid]["retrieval"] = value
    print(f"  filed as {wid} ({value})" + (" (it was that file already)" if same else ""))
    if said:
        print(said)
    return wid


def came(store, wid: str, value: str, answer: str = "no") -> tuple[dict, str | None]:
    """The line in calls.jsonl that brought the file which a person decides on, and the file's SHA-256: an `ok` file's
    own line, or the last that kept one with this retrieval. lit takes out no file that it has no line for. A file of
    the collection that isn't here now is still the one that its line names. A no copies it out of the collection, so
    it stops while that can't be reached."""
    f, calls, retired = lit_runfiles.paper_file(store, wid), store.calls(), store.retired()
    if f.where == lit_runfiles.UNREACHABLE:
        lit_where.need(store)
    digest = f.sha or None
    if value.startswith("ok"):
        last = file_lines(calls, retired)(wid)
        logged = last and (last.get("sha256") or last.get("file_sha256"))
        last, digest = last if digest in (None, logged) else None, digest or logged
    else:
        kept = [c for c in calls if c.get("paper") and store.resolve(c["paper"], retired) == wid
                and c.get("identity") == value and c["outcome"] == "ok"]
        last = next((c for c in reversed(kept) if digest and c.get("sha256") == digest), None)    # this file's line
        if last is None and kept and not (digest and answer == "no" and kept[-1].get("sha256")):
            last = kept[-1]                           # its file is gone, or a person says yes to the one that is there
    if last is None:
        raise LitError(f"{wid}: calls.jsonl doesn't say how its file came" + (
            "; file it again with lit inbox --as" if answer == "yes" or digest and f.path is None else
            f", so lit leaves it alone: take pdfs/{wid}.pdf "
            "out of the run yourself, and run this again"))
    return last, digest


def confirm(store, wid: str, answer: str) -> None:
    recover(store)              # first: a filing or a confirm that stopped part-way, so this one sees the file there
    works = store.works()
    wid = resolve(store, wid, works, "confirm")
    value = works[wid]["retrieval"]
    last = decisions(store).get(wid)
    said = "ok" if answer == "yes" else "wrong-paper"
    if value not in ("check", "scan") and last and last.get("by") == "person" and not last.get("sha256") \
            and last["outcome"] == said and has_file(value) == (answer == "yes"):
        print(f"confirm: {wid}: {value} (confirmed already)")     # run again, after it finished or recover did
        return
    out = answer == "no" and value.startswith("ok")               # a wrong document, found by reading it
    f = lit_runfiles.paper_file(store, wid)
    if not (out or value in ("check", "scan") and (f.path is not None or answer == "no")):
        raise LitError(f"{wid} has no file waiting for a person (retrieval: {value or 'not tried'})"
                       + (f": {f.why}" if has_file(value) and f.why else ""))
    last, digest = came(store, wid, value, answer)
    line = {"service": last["service"], "purpose": last["purpose"], "request": last.get("request"),
            "url": last.get("url"), "paper": wid, "identity": last.get("identity"), "by": "person",
            "file_sha256": digest}               # the file decided on (not `sha256`, which marks a filing)
    kept = ""
    if answer == "yes":
        new = ok_value(last["purpose"])
        store.log_call(outcome="ok", **line)
    else:                       # the line first: a no that stopped part-way (the file perhaps gone) can be run again
        new = "missing: wrong-paper"
        store.log_call(outcome="wrong-paper", **line)
        kept = take_out(store, wid, digest)
    store.set_retrieval(wid, new)
    print(f"confirm: {wid}: {new}" + (f" (the file is kept as {kept})" if kept else ""))
