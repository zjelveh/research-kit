#!/usr/bin/env python3
"""Declared external inputs: the files the paper starts from that git doesn't hold (declared inputs spec §3).

  inputs.py add <param> --made-by <text> --why <text> --access <text> [--project P]
      add or replace <param>'s entry in analysis/inputs.yml, with its file's SHA-256, size and today's date, and
      copy the check script for each of the project's languages into analysis/; commits nothing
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
from check_inputs import HEADER, KEYS, TEXT, InputsError, parse, problems, sha256  # noqa: E402
from check_inputs import lines as check_lines  # noqa: E402
from kitlib import KitError, find_project, git, load_config  # noqa: E402

MANIFEST = Path("analysis") / "inputs.yml"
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
        if was is not None and all(was[k] == e[k] for k in KEYS):
            lines.append(block)                  # unchanged: as it was written
            continue
        lines.append(f"- param: {e['param']}")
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


def add(project: Path, param: str, made_by: str, why: str, access: str) -> tuple[dict, list[str]]:
    say = {"--made-by": "what writes the file", "--why": "what the paper uses it for",
           "--access": "how a replicator gets it, or restricted: <reason>"}
    for flag, text in (("--made-by", made_by), ("--why", why), ("--access", access)):
        t = " ".join(text.split())
        if not t or (t.startswith("<") and t.endswith(">")):
            raise KitError(f"{flag} is empty or the placeholder; say {say[flag]}")
    pipe = pipeline_params(project)
    try:
        path = path_of(project, pipe)(param)
    except (KeyError, TypeError) as e:
        raise KitError(e.args[0]) from None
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
            raise KitError(f"the project's .gitignore doesn't ignore {rel}, so a commit (or a coauthor's) could take "
                           "in data it must not hold; add it, or its folder, to .gitignore first")
    entries, head = load(project)
    entry = {"param": param, "made_by": " ".join(made_by.split()), "why": " ".join(why.split()),
             "access": " ".join(access.split()), "sha256": sha256(path), "bytes": path.stat().st_size,
             "accepted": today()}
    if any(e["param"] == param for e in entries):
        entries = [entry if e["param"] == param else e for e in entries]
    else:
        entries.append(entry)
    write(project, entries, head)
    return entry, copy_checks(project, load_config(project)["languages"])


def accept(project: Path, params: list[str], changed: bool) -> tuple[list[str], list[str]]:
    entries, head = load(project)
    if not entries:
        raise KitError(f"{MANIFEST} has no entries; declare an input with inputs.py add")
    resolve = path_of(project, pipeline_params(project))
    names = {e["param"] for e in entries}
    unknown = sorted(set(params) - names)
    if unknown:
        raise KitError(f"not in {MANIFEST}: {', '.join(unknown)}")
    skipped = []
    if changed:                                    # a missing file or a gone param has no new version: named, skipped
        found = {e["param"]: problems([e], resolve) for e in entries}
        params = [n for n, p in found.items() if p and ": missing (" not in p[0] and "no path parameter" not in p[0]]
        skipped = [p[0] for n, p in found.items() if p and n not in params]
    done = []
    for e in entries:
        if e["param"] not in params:
            continue
        try:
            path = resolve(e["param"])
        except (KeyError, TypeError) as err:
            raise KitError(err.args[0]) from None
        if not path.is_file():
            raise KitError(f"{e['param']}: {path} is missing, so there is no new version to accept")
        e.update(sha256=sha256(path), bytes=path.stat().st_size, accepted=today())
        done.append(e["param"])
    if done:
        write(project, entries, head)
    return done, skipped


def check(project: Path) -> list[str]:
    entries, _ = load(project)
    return problems(entries, path_of(project, pipeline_params(project)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_ = sub.add_parser("add")
    a_.add_argument("param")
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
            e, copied = add(project, a.param, a.made_by, a.why, a.access)
            print(f"inputs: {a.param} recorded in {MANIFEST} (sha256 {e['sha256'][:12]}, {e['bytes']} bytes, accepted "
                  f"{e['accepted']}). Commit {MANIFEST}{''.join(', ' + c for c in copied)}; the run-all script runs "
                  f"{' or '.join(CHECKS[lang] for lang in load_config(project)['languages'])} first.")
        elif a.cmd == "accept":
            if bool(a.params) == a.changed:
                raise KitError("name the inputs to accept, or give --changed")
            done, skipped = accept(project, a.params, a.changed)
            for line in skipped:
                print(f"inputs: not accepted: {line}")
            if done:
                print(f"inputs: accepted {', '.join(done)} in {MANIFEST}; commit it, saying why the new versions were "
                      "taken")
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
