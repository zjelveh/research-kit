#!/usr/bin/env python3
"""Declared external inputs: the files the paper starts from that git doesn't hold (declared inputs spec §3).

  inputs.py add <param> [--files '<pattern> | ...'] --made-by <text> --why <text> --access <text> [--project P]
      add or replace <param>'s entry in analysis/inputs.yml, with its file's SHA-256, size and today's date, and
      copy the check script for each of the project's languages into analysis/; commits nothing. With --files,
      <param> names a folder: every file the patterns match is listed with its SHA-256 in
      analysis/inputs/<param>.sha256 (folder inputs spec)
  inputs.py accept (<param>... | --changed) [--project P]
      record the files' current SHA-256, size and date, after the user has agreed to take the new versions
  inputs.py check [--project P]
      the check the project's analysis/check_inputs.* runs: exit 0 all match, 1 a problem

Each path is the param's value in analysis/params.yml (relative to the project root, or absolute).
Exit: 0 ok, 1 an input doesn't match (check), 2 error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import posixpath
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frozen  # noqa: E402
import kit_params  # noqa: E402
import pipeline  # noqa: E402
from check_inputs import HEADER, KEYS, LISTINGS, MARKER, TEXT, InputsError, parse, problems, sha256  # noqa: E402
from check_inputs import lines as check_lines  # noqa: E402
from check_inputs import listing_sha256, listing_text, matching, parse_listing, patterns  # noqa: E402
from kitlib import KitError, find_project, git, load_config  # noqa: E402

MANIFEST = Path("analysis") / "inputs.yml"
LISTING_DIR = Path("analysis") / LISTINGS                  # the folder entries' listings
ATTRIBUTES = "analysis/inputs/*.sha256 text eol=lf"        # literal: so sha256sum -c works on a Windows checkout
CHECKS = {"r": "analysis/check_inputs.R", "python": "analysis/check_inputs.py"}
KIT = Path(__file__).resolve().parent


RAW = "_raw"                                       # an entry's text as read, kept when the entry doesn't change


def load(project: Path) -> tuple[list[dict], str]:
    """The manifest's entries, each with its text as read (RAW), and its text before the first entry (the kit's
    header when the file is new)."""
    path = project / MANIFEST
    if not path.is_file():
        return [], HEADER
    text = path.read_text(encoding="utf-8-sig")
    try:
        entries = parse(text)
    except InputsError as e:
        raise KitError(str(e)) from None
    rows = check_lines(text)
    starts = [n for n, line in enumerate(rows) if line.startswith("- ")]
    for e, a, b in zip(entries, starts, starts[1:] + [len(rows)]):
        block = rows[a:b]
        while block and not block[-1].strip():
            block.pop()
        e[RAW] = (dict(e), "\n".join(block))
    return entries, "\n".join(rows[:starts[0]]).rstrip("\n") + "\n" if starts else (text or HEADER)


def path_of(project: Path, pipe: dict):
    """param_path for the kit: the param's value, from the project root unless absolute."""
    def resolve(name: str) -> Path:
        if name not in pipe:
            raise KeyError(f"no parameter {name} in {kit_params.PIPELINE}")
        value = pipe[name][0]
        if not isinstance(value, str):
            raise TypeError(f"parameter {name} is {value!r}, not one path")
        p = Path(value).expanduser()
        return p if p.is_absolute() else project / p
    return resolve


def quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def dump(entries: list[dict], head: str) -> str:
    lines = [head.rstrip("\n")]
    for e in entries:
        was, block = e.get(RAW, (None, None))
        if was is not None and all(was[k] == e[k] for k in KEYS) and was.get("files") == e.get("files"):
            lines.append(block)                  # unchanged: as it was written
            continue
        lines.append(f"- param: {e['param']}")
        if e.get("files"):
            lines.append(f"  files: {quote(e['files'])}")   # always quoted: a plain *.csv is a YAML alias
        lines += [f"  {k}: {quote(e[k])}" for k in TEXT]
        lines += [f"  sha256: {e['sha256']}", f"  bytes: {e['bytes']}", f"  accepted: {quote(e['accepted'])}"]
    return "\n".join(lines) + "\n"


def write(project: Path, entries: list[dict], head: str) -> None:
    (project / MANIFEST).write_text(dump(entries, head), encoding="utf-8")


def pipeline_params(project: Path) -> dict:
    pipe, _, found = kit_params.load(project)
    if found:
        raise KitError("fix the parameter files first: " + "; ".join(found))
    return pipe


def copy_checks(project: Path, languages: list[str]) -> list[str]:
    """The project's check scripts, copied from the kit where missing (a copy the project has is its own, never
    overwritten); the paths written."""
    out = []
    for lang in languages:
        rel, kit = CHECKS[lang], KIT / Path(CHECKS[lang]).name
        if (project / rel).exists():
            if (project / rel).read_bytes() != kit.read_bytes():
                print(f"inputs: kept {rel}: it differs from this kit's copy; to take this kit's, delete it and rerun "
                      "inputs.py add")
            continue
        shutil.copyfile(kit, project / rel)
        out.append(rel)
    return out


# Calls that only build a path: an input's path inside them is still the path (declared inputs spec §5).
PATH_CALLS = {"param_path", "param", "Path", "PurePath", "PurePosixPath", "file.path", "os.path.join", "str", "here",
              "here::here", "normalizePath", "path.expand", "expanduser", "resolve", "fs::path", "os.fspath"}
# Writers the pipeline reader doesn't list (its WRITE pattern covers the rest).
MORE_WRITERS = {"write_parquet", "write_csv", "write_table", "write_feather", "write_fst", "fst::write_fst", "qsave",
                "qs::qsave", "joblib.dump", "feather.write_feather", "pq.write_table", "os.replace", "os.rename",
                "file.rename"}
# Calls whose first argument is a source: an input there is read, and only a later argument is written.
MOVES = {"shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.copytree", "shutil.move", "copyfile", "file.copy",
         "os.replace", "os.rename", "file.rename"}
OPEN_MODE = re.compile(r",\s*(?:mode\s*=\s*|open\s*=\s*)?[\"'][wax]")
RECEIVER = re.compile(r"\s*\.(?:write_text|write_bytes|open\s*\(\s*[\"'][wax])")
PARAM_CALL = re.compile(r"(?<![\w.])param(?:_path)?\(\s*[\"']([^\"']+)[\"']\s*")
FUNCTION = re.compile(r"^\s*(?:async\s+)?def\s|(?:<-|=)\s*function\s*\(")
ALLOWED = "input-ok:"                                # a line ending # input-ok: <reason> may write an input


def _blank(c: str) -> str:
    """The statement with each string's contents blanked (quotes kept), so names and brackets in strings don't count."""
    return pipeline.QUOTED.sub(lambda m: m.group()[0] + " " * (len(m.group()) - 2) + m.group()[-1], c)


def _call_end(c: str, open_at: int) -> int:
    """The index just past the parenthesis that closes the one at c[open_at]."""
    depth = 0
    for j in range(open_at, len(c)):
        depth += (c[j] == "(") - (c[j] == ")")
        if depth == 0:
            return j + 1
    return len(c)


def _argument(c: str, open_at: int, pos: int) -> int:
    """Which argument (0 first) of the call opened at c[open_at] holds position pos."""
    depth, index = 0, 0
    for ch in c[open_at + 1:pos]:
        depth += (ch in "([{") - (ch in ")]}")
        index += ch == "," and depth == 0
    return index


def _target(c: str, cb: str, start: int, end: int) -> bool:
    """Whether the path at c[start:end] is what the statement writes: a path object written to, or inside a write call
    (a copy's destination) with nothing but path builders around it. cb is c with its strings blanked, for the
    brackets and names; the modes ("w") are read from c."""
    if RECEIVER.match(c, end):
        return True
    depth = 0
    for j in range(start - 1, -1, -1):
        ch = cb[j]
        if ch in ")]}":
            depth += 1
        elif ch in "([{":
            if depth:
                depth -= 1
                continue
            if ch != "(":
                return False                     # inside a list or a dict: held, not written to
            name = (m.group(1) if (m := re.search(r"([\w.$:]+)\s*$", cb[:j])) else "")
            base = name.rsplit(".", 1)[-1]
            if name in PATH_CALLS or base in PATH_CALLS:
                if RECEIVER.match(c, _call_end(cb, j)):
                    return True                  # Path(param_path("x")).write_text(...)
                continue
            if name in MOVES or base in ("copy", "copy2", "copyfile", "move", "rename", "replace") and \
                    name.startswith(("shutil.", "os.", "file.")):
                return _argument(cb, j, start) >= 1
            if base in ("open", "file"):         # open(path, "w") or R file(path, "w"): the mode says
                return bool(OPEN_MODE.search(c[j:_call_end(cb, j)]))
            if base == "cat":                    # cat(..., file = path)
                return bool(re.search(r"file\s*=\s*$", cb[j:start]))
            return bool(pipeline.WRITE.search(name + "(")) or name in MORE_WRITERS or base in MORE_WRITERS
    return False


OP_PIECE = re.compile(r"\s*/\s*([\"'])((?:(?!\1)[^\\\n])*)\1")   # / "piece" after a path object


def _args(cb: str, open_at: int, close: int) -> list[tuple[int, int]]:
    """The spans of the call's top-level arguments (cb: the statement with strings blanked)."""
    out, depth, s = [], 0, open_at + 1
    for j in range(open_at + 1, close - 1):
        depth += (cb[j] in "([{") - (cb[j] in ")]}")
        if cb[j] == "," and depth == 0:
            out.append((s, j))
            s = j + 1
    out.append((s, close - 1))
    return out


def written_name(c: str, cb: str, start: int, end: int) -> str | None:
    """The name inside a folder input's folder that a write builds from its path at c[start:end], when literals
    spell it out: the path builder's later arguments around it, or / "piece" after it (Path(x) / "a.csv"); None
    when it can't be known (a template, a variable, or the folder's path itself)."""
    def pieces(j: int) -> tuple[list[str], int]:
        out = []
        while (m := OP_PIECE.match(c, j)):
            out.append(m.group(2))
            j = m.end()
        return out, j

    def done(parts: list[str], j: int) -> str | None:
        return None if not parts or re.match(r"\s*/", c[j:]) else "/".join(parts)

    parts, j = pieces(end)
    if parts:
        return done(parts, j)
    depth = 0
    for k in range(start - 1, -1, -1):
        ch = cb[k]
        if ch in ")]}":
            depth += 1
            continue
        if ch not in "([{":
            continue
        if depth:
            depth -= 1
            continue
        if ch != "(":
            return None
        name = (m.group(1) if (m := re.search(r"([\w.$:]+)\s*$", cb[:k])) else "")
        if name not in PATH_CALLS and name.rsplit(".", 1)[-1] not in PATH_CALLS:
            return None
        close = _call_end(cb, k)
        spans = _args(cb, k, close)
        at = next((i for i, (s, e) in enumerate(spans) if s <= start < e), None)
        rest = [c[s:e].strip() for s, e in spans[at + 1:]] if at is not None else []
        if any(not pipeline.QUOTED.fullmatch(r) for r in rest):
            return None
        more, j = pieces(close)
        return done([r[1:-1] for r in rest] + more, j)
    return None


def input_writes(project: Path, texts: dict[str, str], entries: list[dict], params: dict[str, str]) -> list[tuple]:
    """(file, line, param) where a code file writes a declared input (declared inputs spec §5): the input's path,
    as param_path("<param>"), a variable assigned from a path expression of it (until it is reassigned or a function
    starts), or a literal equal to its path, is the target of a write; the file its entry's made_by names may write
    it, and a line ending # input-ok: <reason> is allowed."""
    root = project.resolve()
    by_path = {}                                 # resolved path -> param
    for e in entries:
        value = params.get(e["param"])
        if isinstance(value, str):
            q = Path(value).expanduser()
            by_path[(q if q.is_absolute() else root / q).resolve()] = e["param"]
    names = {q.name for q in by_path}            # a literal is resolved only when its file name is an input's
    declared = {e["param"] for e in entries}
    made_by = {e["param"]: posixpath.normpath(e["made_by"]) for e in entries}
    from check_inputs import pattern_regex
    folder_rx = {}                               # a folder entry: a write counts when its name matches or is unknown
    for e in entries:
        if e.get("files"):
            try:
                folder_rx[e["param"]] = [pattern_regex(x) for x in patterns(e["files"])]
            except InputsError:
                folder_rx[e["param"]] = []
    out = []
    for f, text in sorted(texts.items()):
        if not f.endswith((".R", ".r", ".py")):
            continue
        raw = text.splitlines()
        body = pipeline.without_docstrings(text) if f.endswith(".py") else text
        held: dict[str, str] = {}                # variable -> the input param its path expression names
        for n, c in pipeline.statements(f, body):
            if FUNCTION.search(c):
                held = {}
            cb = _blank(c)
            strings = [(m.start(), m.end()) for m in pipeline.QUOTED.finditer(c)]
            spots = [(m.start(), _call_end(cb, cb.index("(", m.start())), m.group(1)) for m in PARAM_CALL.finditer(c)
                     if m.group(1) in declared and not any(s < m.start() < e for s, e in strings)]
            for m in pipeline.QUOTED.finditer(c):
                text_ = m.group()[1:-1]
                if text_ and PurePosixPath(text_).name in names:
                    lit = Path(text_).expanduser()
                    if hit := by_path.get((lit if lit.is_absolute() else root / lit).resolve()):
                        spots.append((m.start(), m.end(), hit))
            target = (m.group(1) if (m := pipeline.ASSIGN.match(cb)) else None)
            if target is not None:
                rhs_at = m.end()
                named = {p for st, _, p in spots if st >= rhs_at}
                calls = set(pipeline.CALL.findall(cb[rhs_at:]))
                if len(named) == 1 and all(x in PATH_CALLS or x.rsplit(".", 1)[-1] in PATH_CALLS for x in calls):
                    held[target] = named.pop()
                    continue
                held.pop(target, None)           # reassigned: it no longer holds an input's path
            for var, param in held.items():
                spots += [(m.start(), m.end(), param)
                          for m in re.finditer(r"(?<![\w.$])" + re.escape(var) + r"(?![\w.])(?!\s*=(?!=))", cb)
                          if m.start() != (cb.index(var) if target == var else -1)]
            if n <= len(raw) and ALLOWED in raw[n - 1]:
                continue
            for start, end, param in spots:
                if _target(c, cb, start, end) and made_by[param] != f:
                    if param in folder_rx and (name := written_name(c, cb, start, end)) is not None \
                            and not any(r.fullmatch(name) for r in folder_rx[param]):
                        continue                 # a file the folder input's patterns don't take
                    out.append((f, n, param))
    return sorted(set(out))


def ignored(project: Path, rel: str) -> bool:
    """True when the project's .gitignore files ignore the path: .git/info/exclude and a global excludes file don't
    count, since a coauthor's clone has neither."""
    out = subprocess.run(["git", "-C", str(project), "ls-files", "-o", "-i", "--exclude-per-directory=.gitignore",
                          "--", rel], capture_output=True, text=True)
    return out.returncode == 0 and bool(out.stdout.strip())


def today() -> str:
    return dt.date.today().isoformat()


def _texts_ok(made_by: str, why: str, access: str) -> None:
    say = {"--made-by": "what writes the file", "--why": "what the paper uses it for",
           "--access": "how a replicator gets it, or restricted: <reason>"}
    for flag, text in (("--made-by", made_by), ("--why", why), ("--access", access)):
        t = " ".join(text.split())
        if not t or (t.startswith("<") and t.endswith(">")):
            raise KitError(f"{flag} is empty or the placeholder; say {say[flag]}")


def _git_set(project: Path, *args: str) -> set[str]:
    out = subprocess.run(["git", "-C", str(project), *args], capture_output=True)
    text = out.stdout.decode("utf-8", "surrogateescape")   # a name that isn't UTF-8 comes back as os.listdir gives it
    return {x for x in text.split("\0") if x} if out.returncode == 0 else set()


def _folder_files(project: Path, param: str, folder: Path, pats: list[str]) -> list[str]:
    """The files a new folder entry lists (folder inputs spec §1, §2): every pattern matches one, no dangling link,
    no name the listing can't hold; inside the project, each one git ignores and doesn't track."""
    from check_inputs import pattern_regex
    files, dangling = matching(folder, pats)
    for pat in pats:
        rx = pattern_regex(pat)
        if not any(rx.fullmatch(f) for f in files + dangling):
            raise KitError(f"--files: {pat!r} matches no file in {folder}")
    names_ok(folder, files, dangling)
    root = project.resolve()
    real = folder.resolve()
    if root in real.parents:                          # inside the project: git must never take them in
        rel = real.relative_to(root).as_posix()
        tracked = _git_set(project, "ls-files", "-z", "--", f":(literal){rel}")
        ignored_ = _git_set(project, "ls-files", "-z", "-o", "-i", "--exclude-per-directory=.gitignore", "--",
                            f":(literal){rel}")
        frozen_ = {e["path"] for e in frozen.load(project)}
        for f in files:
            frel = f"{rel}/{f}"
            if frel in tracked:
                raise KitError(f"git tracks {frel}; a declared input is data git doesn't hold")
            if frel in frozen_:
                raise KitError(f"{frel} is declared frozen in {frozen.FROZEN}; a file is frozen or an input, not both")
            if frel not in ignored_:
                raise KitError(f"the project's .gitignore doesn't ignore {frel}, so a commit (or a coauthor's) could "
                               "take in data it must not hold; add its folder to .gitignore first")
    return files


def names_ok(folder: Path, files: list[str], dangling: list[str]) -> None:
    """Refuse what a listing can't hold: a matching link that points nowhere, a name with a newline or CR, a name
    that is exactly -, a name that isn't UTF-8."""
    if dangling:
        raise KitError(f"a link that points nowhere matches: {dangling[0]!r} in {folder}; fix it or narrow the pattern")
    for f in files:
        try:
            f.encode("utf-8")
        except UnicodeEncodeError:
            raise KitError(f"{f.encode('utf-8', 'surrogateescape')!r} in {folder}: a name that isn't UTF-8, which the "
                           "listing can't hold; rename it") from None
        if "\n" in f or "\r" in f or f == "-":
            raise KitError(f"{f!r} in {folder}: a name the listing can't hold (a newline, or exactly -); rename it")


def _checks_predate(project: Path, languages: list[str]) -> list[str]:
    """The project's check scripts that can't read a folder entry (an older kit's copy, without the marker line)."""
    return [CHECKS[lang] for lang in languages if (project / CHECKS[lang]).is_file()
            and MARKER not in (project / CHECKS[lang]).read_text(encoding="utf-8", errors="replace").splitlines()]


def write_listing(project: Path, param: str, folder: Path, files: list[str],
                  hashes: dict[str, str] | None = None) -> tuple[str, int]:
    """Write analysis/inputs/<param>.sha256 for these files (hashing them unless given); its SHA-256 and the files'
    total size."""
    hashes = hashes if hashes is not None else {f: sha256(folder / f) for f in files}
    text = listing_text(hashes)
    out = project / LISTING_DIR / f"{param}.sha256"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))
    return listing_sha256(text), sum((folder / f).stat().st_size for f in hashes)


def _attributes(project: Path) -> bool:
    """The .gitattributes line that keeps the listings LF on any checkout; True when it was added."""
    path = project / ".gitattributes"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if ATTRIBUTES in text.splitlines():
        return False
    path.write_text(text + ("" if not text or text.endswith("\n") else "\n") + ATTRIBUTES + "\n", encoding="utf-8")
    return True


def add(project: Path, param: str, made_by: str, why: str, access: str,
        files: str | None = None) -> tuple[dict, list[str]]:
    """Add or replace param's entry; the entry, and the other files written (the folder listing, .gitattributes,
    the check scripts copied)."""
    _texts_ok(made_by, why, access)
    pipe = pipeline_params(project)
    try:
        path = path_of(project, pipe)(param)
    except (KeyError, TypeError) as e:
        raise KitError(e.args[0]) from None
    cfg = load_config(project)
    written: list[str] = []
    entries, head = load(project)
    entry = {"param": param, "made_by": " ".join(made_by.split()), "why": " ".join(why.split()),
             "access": " ".join(access.split())}
    if files is not None:
        try:
            pats = patterns(files)
        except InputsError as e:
            raise KitError(f"--files: {e}") from None
        if not path.is_dir():
            raise KitError(f"{param} names {path}, which isn't a folder; --files is for a folder of inputs")
        root, real = project.resolve(), path.resolve()
        if real == root or real in root.parents or real == root / "analysis" or (root / "analysis") in real.parents:
            raise KitError(f"{param} names {path}, which holds the project or its analysis/ folder; a folder input "
                           "is a folder of data")
        old = _checks_predate(project, cfg["languages"])
        if old:
            raise KitError(f"{', '.join(old)} can't read a folder entry (an older kit's copy): delete it and rerun "
                           "inputs.py add (if the project edited it, merge this kit's copy into it)")
        listed = _folder_files(project, param, path, pats)
        sha, size = write_listing(project, param, path, listed)
        written.append((LISTING_DIR / f"{param}.sha256").as_posix())
        if _attributes(project):
            written.append(".gitattributes")
        was = next((e for e in entries if e["param"] == param), None)
        if was is not None and was.get("files") and was["files"] != " | ".join(pats):
            print(f"inputs: {param}'s files were {was['files']!r}; now {' | '.join(pats)!r}")
        entry = {"param": param, "files": " | ".join(pats)} | entry | {"sha256": sha, "bytes": size}
    else:
        if path.is_dir():
            raise KitError(f"{param} names {path}, a folder: declare it with --files '<pattern>', the files in it the "
                           "paper reads")
        if not path.is_file():
            raise KitError(f"{param} names {path}, which isn't a file; a declared input is a file the pipeline reads")
        root = project.resolve()
        if root in path.resolve().parents:            # inside the project: git must never take it in
            rel = path.resolve().relative_to(root).as_posix()
            if git(project, "ls-files", "-z", "--", f":(literal){rel}").strip("\0"):
                raise KitError(f"git tracks {rel}; a result the repo holds is declared frozen (frozen.py add), not an "
                               "input")
            if any(e["path"] == rel for e in frozen.load(project)):
                raise KitError(f"{rel} is declared frozen in {frozen.FROZEN}; a file is frozen or an input, not both")
            if not ignored(project, rel):
                raise KitError(f"the project's .gitignore doesn't ignore {rel}, so a commit (or a coauthor's) could "
                               "take in data it must not hold; add it, or its folder, to .gitignore first")
        entry |= {"sha256": sha256(path), "bytes": path.stat().st_size}
    entry["accepted"] = today()
    if any(e["param"] == param for e in entries):
        entries = [entry if e["param"] == param else e for e in entries]
    else:
        entries.append(entry)
    write(project, entries, head)
    return entry, written + copy_checks(project, cfg["languages"])


def _listed(project: Path, param: str) -> tuple[dict, str | None]:
    """A folder entry's listing as {path: sha256}, and its text (None when it is missing or unreadable)."""
    try:
        text = (project / LISTING_DIR / f"{param}.sha256").read_text(encoding="utf-8")
        return parse_listing(text, f"{LISTING_DIR.as_posix()}/{param}.sha256"), text
    except (OSError, InputsError):
        return {}, None


def accept(project: Path, params: list[str], changed: bool) -> tuple[list[str], list[str]]:
    entries, head = load(project)
    if not entries:
        raise KitError(f"{MANIFEST} has no entries; declare an input with inputs.py add")
    resolve = path_of(project, pipeline_params(project))
    names = {e["param"] for e in entries}
    unknown = sorted(set(params) - names)
    if unknown:
        raise KitError(f"not in {MANIFEST}: {', '.join(unknown)}")
    skipped: list[str] = []
    hashed: dict[str, dict] = {}                   # a folder's files, hashed once for --changed
    if changed:                                    # a missing file or a gone param has no new version: named, skipped
        params = []
        for e in entries:
            if "files" not in e:
                p = problems([e], resolve)
                if p and ": missing (" not in p[0] and "no path parameter" not in p[0]:
                    params.append(e["param"])
                elif p:
                    skipped.append(p[0])
                continue
            try:
                folder = resolve(e["param"])
            except (KeyError, TypeError) as err:
                skipped.append(f"{e['param']}: no path parameter of that name ({err.args[0]})")
                continue
            if not folder.is_dir():
                skipped.append(f"{e['param']}: missing ({folder})")
                continue
            listed, text = _listed(project, e["param"])
            if text is None:
                skipped.append(f"{e['param']}: its listing {LISTING_DIR.as_posix()}/{e['param']}.sha256 is missing or "
                               f"unreadable; to write it afresh, accept it by name: inputs.py accept {e['param']}")
                continue
            now, dangling = matching(folder, patterns(e["files"]))
            try:
                names_ok(folder, now, dangling)
            except KitError as err:
                skipped.append(f"{e['param']}: {err}")
                continue
            if not now:
                skipped.append(f"{e['param']}: nothing in {folder} matches {e['files']!r}")
                continue
            gone = sorted(set(listed) - set(now))
            if gone:
                skipped.append(f"{e['param']}: {gone[0]} missing ({folder})"
                               + (f", and {len(gone) - 1} more" if len(gone) > 1 else "")
                               + f"; to drop it, accept it by name: inputs.py accept {e['param']}")
                continue
            hashes = {f: sha256(folder / f) for f in now}
            if hashes != listed or listing_sha256(text) != e["sha256"]:
                params.append(e["param"])
                hashed[e["param"]] = hashes
    done = []
    for e in entries:
        if e["param"] not in params:
            continue
        try:
            path = resolve(e["param"])
        except (KeyError, TypeError) as err:
            raise KitError(err.args[0]) from None
        if "files" in e:
            if not path.is_dir():
                raise KitError(f"{e['param']}: {path} is missing, so there is no new version to accept")
            hashes = hashed.get(e["param"])
            if hashes is not None:
                files = list(hashes)
            else:
                files, dangling = matching(path, patterns(e["files"]))
                names_ok(path, files, dangling)
            if not files:
                raise KitError(f"{e['param']}: nothing in {path} matches {e['files']!r}")
            sha, size = write_listing(project, e["param"], path, files, hashes)
            e.update(sha256=sha, bytes=size, accepted=today())
        else:
            if not path.is_file():
                raise KitError(f"{e['param']}: {path} is missing, so there is no new version to accept")
            e.update(sha256=sha256(path), bytes=path.stat().st_size, accepted=today())
        done.append(e["param"])
    if done:
        write(project, entries, head)
    return done, skipped


# --- which reads a folder entry declares (folder inputs spec §3) -----------------------------------------------------

def _folder_params_by_line(stmts: list, folder_params: set[str]) -> dict[int, set[str]]:
    """For each statement (by its first line), the folder params it names: in param()/param_path() directly, or
    through a variable assigned, earlier in the file, from an expression naming one (a function body sees the
    file's variables, so nothing is dropped there: generous, since the files on disk decide)."""
    held: dict[str, set[str]] = {}
    out: dict[int, set[str]] = {}
    for n, c in stmts:
        names = {m for m in pipeline.PARAM.findall(c) if m in folder_params}
        for var, ps in held.items():
            if re.search(r"(?<![\w.$])" + re.escape(var) + r"(?![\w.])", c):
                names |= ps
        out[n] = names
        if (m := pipeline.ASSIGN.match(c)):
            if names:
                held[m.group(1)] = set(names)
            else:
                held.pop(m.group(1), None)
    return out


def folder_entries(project: Path, entries: list[dict], params: dict) -> list[tuple]:
    """(param, the folder as params.yml names it, every file under it, the patterns' regexes) for each folder entry
    whose folder is on this machine."""
    from check_inputs import pattern_regex, walk
    out, root = [], project.resolve()
    for e in entries:
        value = params.get(e["param"])
        if "files" not in e or not isinstance(value, str):
            continue
        q = Path(value).expanduser()
        folder = q if q.is_absolute() else root / q
        if not folder.is_dir():
            continue
        try:
            rx = [pattern_regex(p) for p in patterns(e["files"])]
        except InputsError:
            continue
        out.append((e["param"], value.removeprefix("./").rstrip("/"), walk(folder)[0], rx))
    return out


def declared_by_folders(project: Path, g: pipeline.Graph, entries: list[dict], params: dict) -> set[str]:
    """The data names the pipeline reads that a folder entry declares: the files on disk in the folder that the read
    names all match the entry's patterns, and at least one does. A read's folder is the folder param its statement
    names (through variables too); when it names none, any folder entry may declare it."""
    folders = folder_entries(project, entries, params)
    if not folders:
        return set()
    fparams = {x[0] for x in folders}
    readers = pipeline.readers_of(g)
    by_line = {f: _folder_params_by_line(g.stmts.get(f, []), fparams)
               for f in {f for ats in readers.values() for f, _ in ats}}
    return {name for name, ats in readers.items()
            if declares(folders, name, set().union(*(by_line[f].get(n, set()) for f, n in ats)))}


def read_hits(folder: tuple, name: str) -> list[str]:
    """The files in a folder entry's folder (from folder_entries) that a read names: a name from the project root
    in that folder, or a name in the folder (a bare name or template at its top); * and ? within one name."""
    _, base, files, _ = folder
    rel = name.removeprefix("./")
    rel = rel[len(base) + 1:] if rel.startswith(base + "/") else rel
    read = re.compile("".join("[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch) for ch in rel))
    return [f for f in files if read.fullmatch(f)]


def strays(folder: tuple, name: str) -> list[str]:
    """The files a read names in a folder entry's folder that its patterns don't match."""
    return [f for f in read_hits(folder, name) if not any(r.fullmatch(f) for r in folder[3])]


def declares(folders: list[tuple], name: str, named: set[str] = frozenset()) -> str | None:
    """The folder entry's param that declares a data name (folders from folder_entries; named: the folder params
    the reading statement names, which narrow the candidates), or None: the files the read names there all match
    the entry's patterns, and at least one does."""
    for x in [x for x in folders if x[0] in named] or folders:
        hits = read_hits(x, name)
        if hits and all(any(r.fullmatch(f) for r in x[3]) for f in hits):
            return x[0]
    return None


def check(project: Path) -> list[str]:
    entries, _ = load(project)
    return problems(entries, path_of(project, pipeline_params(project)), listings=project / LISTING_DIR)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_ = sub.add_parser("add")
    a_.add_argument("param")
    a_.add_argument("--files", help="for a folder: the files in it the paper reads, as patterns separated by ' | '")
    a_.add_argument("--made-by", required=True)
    a_.add_argument("--why", required=True)
    a_.add_argument("--access", required=True)
    c_ = sub.add_parser("accept")
    c_.add_argument("params", nargs="*")
    c_.add_argument("--changed", action="store_true")
    k_ = sub.add_parser("check")
    for p in (a_, c_, k_):
        p.add_argument("--project", type=Path, default=Path.cwd())
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        if a.cmd == "add":
            e, copied = add(project, a.param, a.made_by, a.why, a.access, a.files)
            what = (f"{len(parse_listing((project / LISTING_DIR / (a.param + '.sha256')).read_text(encoding='utf-8'), a.param))} "
                    f"files listed in {LISTING_DIR.as_posix()}/{a.param}.sha256, " if a.files is not None else "")
            print(f"inputs: {a.param} recorded in {MANIFEST} ({what}sha256 {e['sha256'][:12]}, {e['bytes']} bytes, "
                  f"accepted {e['accepted']}). Commit {MANIFEST}{''.join(', ' + c for c in copied)}; the run-all "
                  f"script runs {' or '.join(CHECKS[lang] for lang in load_config(project)['languages'])} first.")
        elif a.cmd == "accept":
            if bool(a.params) == a.changed:
                raise KitError("name the inputs to accept, or give --changed")
            done, skipped = accept(project, a.params, a.changed)
            for line in skipped:
                print(f"inputs: not accepted: {line}")
            if done:
                listings = [f"{LISTING_DIR.as_posix()}/{p}.sha256" for p in done
                            if (project / LISTING_DIR / f"{p}.sha256").is_file()]
                print(f"inputs: accepted {', '.join(done)} in {MANIFEST}; commit it{''.join(', ' + x for x in listings)}, "
                      "saying why the new versions were taken")
            elif not skipped:
                print("inputs: nothing to accept: every input matches")
        else:
            found = check(project)
            if found:
                print("inputs: these don't match " + str(MANIFEST) + ":\n  " + "\n  ".join(found), file=sys.stderr)
                return 1
            print(f"inputs: {len(load(project)[0])} match {MANIFEST}")
    except KitError as e:
        print(f"inputs: ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
