#!/usr/bin/env python3
"""Cleaning up the code a paper runs, with proof that its results stay the same (cleanup spec).

  cleanup.py list --project P [--files F...]     what the code rules flag in the code the paper runs, by step of the
                                                 work: layout, comments, names and values, tables; or the findings
                                                 themselves in the files given
  cleanup.py layout --project P                  formats that code in one commit, once each file is shown to be the
                                                 same code
  cleanup.py same --project P [FILE...] [--base REV]
                                                 whether files changed since REV (default HEAD) are the same code,
                                                 layout and comments aside: then no result can change
  cleanup.py rerun --project P SCRIPT... [--base REV] [--copy PATH...] [--ignore GLOB...] [--ignore-printed]
                   [--network] [--keep]
                                                 runs scripts with the old code and with the new in two copies of the
                                                 project, compares what they write, and lists the changed statements
                                                 that didn't run (cleanup_run.py)

"The code the paper runs" is what the run-all scripts, the numbers scripts and the library reach, as the release audit
reads it. Exit: 0 the check passed, 1 it didn't, 2 an error.
"""
from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cleanup_read  # noqa: E402
import code_format  # noqa: E402
import kit_params  # noqa: E402
import lint_code  # noqa: E402
import release  # noqa: E402
import scaffold  # noqa: E402
from cleanup_copies import changes, relative  # noqa: E402
from code_scan import git_names  # noqa: E402
from kitlib import KitError, find_project, git  # noqa: E402

# The steps of the work (spec §3.1), and the kinds of finding each takes.
STEPS = (
    ("layout", ("not formatted",)),
    ("comments", ("comment history", "reference", "commented-out code", "missing description")),
    ("names and values", ("number", "date", "path", "settings word", "version suffix", "function", "near copy",
                          "nesting", "parameter use")),
    ("tables", ("table LaTeX",)),
)
PARAMS = (kit_params.PIPELINE.as_posix(), kit_params.EXPLORE.as_posix())
IGNORED_REVS = ".git-blame-ignore-revs"
NO_RUN_ALL = ("no run-all script: this is the code the numbers scripts and the library reach, and it may lack files "
              "(/kit:code, the run-all script)")


def paper_code(project: Path) -> tuple[list[str], bool]:
    """The R and Python files the paper runs, and whether a run-all script names them."""
    ctx = release.context(project)
    return [f for f in ctx.run if cleanup_read.readable(f)], bool(ctx.starts)


def uncommitted(project: Path) -> set[str]:
    """The files with staged or unstaged changes, and those git doesn't track."""
    return {*git_names(project, "diff", "--name-only", "-z", "HEAD"),
            *git_names(project, "ls-files", "--others", "--exclude-standard", "-z")}


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# --- list ------------------------------------------------------------------------------------------------------------

def step_of(kind: str) -> str:
    return next((step for step, kinds in STEPS if kind in kinds), "names and values")


def place(line: str) -> tuple[str, int]:
    rel, n = line.split(":", 2)[:2]
    return rel, int(n)


def listing(project: Path, files: list[str] | None = None) -> str:
    run, named = paper_code(project)
    only = set(run)
    if files:
        if outside := [f for f in files if f not in only]:
            raise KitError(f"not in the code the paper runs: {', '.join(outside)}")
        only = set(files)
    found, problems, notes = lint_code.all_findings(project, only)
    kinds = [(line, lint_code.kind_of_finding(line)) for line in found]
    busy = uncommitted(project)
    out = [*problems] if named else [NO_RUN_ALL, *problems]
    if files:
        for step, _ in STEPS:
            lines = sorted((line for line, kind in kinds if step_of(kind) == step), key=place)
            out += [f"{step}: {plural(len(lines), 'finding')}", *(f"  {line}" for line in lines)]
        return "\n".join(out)
    out.append(f"the code the paper runs: {plural(len(run), 'file')}, {plural(len(found), 'finding')}")
    for step, _ in STEPS:
        count = Counter(kind for _, kind in kinds if step_of(kind) == step)
        detail = f" ({', '.join(f'{k} {n}' for k, n in count.most_common())})" if count else ""
        out.append(f"  {step}: {sum(count.values())}{detail}")
    out += [f"  {n}" for n in notes]
    per_file = Counter(lint_code.FINDING.match(line).group(1) for line in found)
    out += [f"{n:6d}  {f}{'  (uncommitted changes)' if f in busy else ''}" for f, n in per_file.most_common()]
    return "\n".join(out)


# --- same ------------------------------------------------------------------------------------------------------------

def text_at(project: Path, rev: str, rel: str) -> bytes | None:
    """A file's bytes in a commit, or None when the commit lacks it."""
    proc = subprocess.run(["git", "-C", str(project), "cat-file", "blob", f"{rev}:{rel}"],
                          capture_output=True)
    return proc.stdout if proc.returncode == 0 else None


def commit_of(project: Path, rev: str) -> str:
    found = git(project, "rev-parse", "-q", "--verify", f"{rev}^{{commit}}", check=False).strip()
    if not found:
        raise KitError(f"no commit {rev}")
    return found


def comparable(f: str) -> bool:
    return cleanup_read.readable(f) or f in PARAMS


def other_values(f: str, before: bytes, after: bytes) -> list[str]:
    """What differs between two versions of a parameter file: the parameters' values, and the first of the lines the
    kit can't read a value from."""
    values, rest = cleanup_read.changed_values(f, before, after)
    out = [f"  {n}: {cleanup_read.shown(old)}, now {cleanup_read.shown(new)}" for n, (old, new) in values.items()]
    return out + ([f"  a line the kit can't read a value from: {rest[0]}", f"    now: {rest[1]}"] if rest else [])


def same(project: Path, files: list[str], base: str) -> tuple[list[str], bool]:
    """The report's lines, and whether every file compared is the same code."""
    commit = commit_of(project, base)
    moved = {new or old: (old, new) for old, new in changes(project, commit)}
    if files:
        jobs = [(f, *moved.get(f, (f, f))) for f in files]
    else:
        jobs = [(f, old, new) for f, (old, new) in sorted(moved.items()) if comparable(f)]
    out, pairs, ok, compared = [], [], True, 0
    for f, old, new in jobs:
        before = None if old is None else text_at(project, commit, old)
        after = (project / new).read_bytes() if new is not None and (project / new).is_file() else None
        if not comparable(f):
            why = "not R, Python or a parameter file"
        elif before is None:
            why = f"not in {base}" if after is not None else "no such file"
        elif after is None:
            why = "deleted"
        elif old != new:
            why = f"renamed from {old}, and code is loaded by its file's name"
        elif f in PARAMS:
            lines = other_values(f, before, after)
            out += [f"{f}: DIFFERS", *lines] if lines else [f"{f}: the same values"]
            ok = ok and not lines
            compared += 1
            continue
        else:
            pairs.append((f, before, after))
            compared += 1
            continue
        out.append(f"{f}: not compared: {why}")
        ok = False
    for (f, _, _), c in zip(pairs, cleanup_read.compare(pairs)):
        note = f" ({c.note})" if c.note else ""
        if c.status == "same":
            out.append(f"{f}: the same code{note}")
        elif c.status == "unreadable":
            out.append(f"{f}: not compared: {c.note}: {c.old}")
        else:
            out += [f"{f}: DIFFERS{note}", f"  old line {c.old_line}: {c.old}", f"  new line {c.new_line}: {c.new}"]
        ok = ok and c.status == "same"
    other = [] if files else [f for f in sorted(moved) if not comparable(f)]
    if not jobs:
        out.append(f"no R, Python or parameter file changed since {base}")
    if other:
        out.append(f"also changed, and not compared: {', '.join(other)}")
    if jobs:
        out.append(f"the same code: {plural(compared, 'file')} compared, layout and comments aside" if ok else
                   "NOT the same code in every file")
    return out, ok


# --- layout ----------------------------------------------------------------------------------------------------------

def refuse_unfinished(project: Path) -> None:
    """A commit made in the middle of a merge or a rebase would become part of it."""
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
        if Path(git(project, "rev-parse", "--path-format=absolute", "--git-path", name).strip()).exists():
            raise KitError("a merge, rebase, cherry-pick or revert is under way; finish it first")
    if not git(project, "symbolic-ref", "-q", "HEAD", check=False).strip():
        raise KitError("no branch is checked out (a detached HEAD); switch to a branch first")


def layout(project: Path) -> tuple[list[str], bool]:
    """Formats the paper's code in one commit, and names that commit in .git-blame-ignore-revs in a second."""
    refuse_unfinished(project)
    run, named = paper_code(project)
    out = [] if named else [NO_RUN_ALL]
    langs = sorted({code_format.language(f) for f in run})
    if off := [lang for lang in langs if not code_format.has_settings(project, lang)]:
        raise KitError(f"the layout check is off{code_format.for_languages(off, langs)}: "
                       f"{code_format.TURN_ON.format(what='it')}")
    for lang in langs:
        code_format.need(lang)
    busy = uncommitted(project)
    if IGNORED_REVS in busy:
        raise KitError(f"{IGNORED_REVS} has uncommitted changes; commit it first")
    scaffold.refuse_ignored(project, [IGNORED_REVS])
    out += [f"skipped, uncommitted changes: {f}" for f in run if f in busy]
    texts, new, ok, top = {}, {}, True, project.resolve()
    for f in run:
        if f in busy:
            continue
        if (project / f).resolve() != top / f:
            out.append(f"skipped, a link, or in a folder that is one: {f}")
            continue
        old = (project / f).read_bytes()
        try:
            text = code_format.formatted(project, f, old.decode("utf-8"))
        except UnicodeDecodeError:
            text = None
        if text is None:
            out.append(f"skipped, the formatter can't read it: {f}")
            ok = False
        elif text.encode("utf-8") != old:
            texts[f], new[f] = old, text.encode("utf-8")
    for f, c in zip(texts, cleanup_read.compare([(f, texts[f], new[f]) for f in texts])):
        if c.status != "same":
            out.append(f"left as it was, since formatting would change its code: {f}, line {c.old_line}: {c.old}")
            del new[f]
            ok = False
    for f in [f for f in new if (project / f).read_bytes() != texts[f]]:
        out.append(f"skipped, changed while it was being formatted: {f}")
        del new[f]
        ok = False
    if not new:
        return [*out, "layout: no file to format"], ok
    first = commit_files(project, new, f"Layout only: {plural(len(new), 'file')} formatted\n\nThe code is the same: "
                                       "each file was compared with its earlier version, layout and comments aside "
                                       "(kit cleanup.py layout).")
    if other := [f for f, data in new.items() if committed(project, first, f) != data]:
        return [*out, f"NOT the checked text in {first[:7]}: a commit hook changed {', '.join(other)}. Compare them "
                f"with cleanup.py same --base {first[:7]}~1, or undo the commit with git reset {first[:7]}~1"], False
    path = project / IGNORED_REVS
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    line = f"{old}{'' if not old or old.endswith(chr(10)) else chr(10)}# Layout only: the code is the same.\n{first}\n"
    try:
        commit_files(project, {IGNORED_REVS: line.encode("utf-8")}, "git blame skips the layout commit")
    except KitError as e:
        raise KitError(f"{plural(len(new), 'file')} formatted in {first[:7]}, but {IGNORED_REVS} can't be committed: "
                       f"{e}\nAdd this line to {IGNORED_REVS} and commit it: {first}") from None
    out += [f"layout: {plural(len(new), 'file')} formatted in {first[:7]}, the same code in each; {IGNORED_REVS} names "
            "the commit (not pushed)",
            f"for git blame on this machine: git config blame.ignoreRevsFile {IGNORED_REVS} (git blame then fails on "
            "a branch without that file)"]
    return out, ok


def committed(project: Path, rev: str, f: str) -> bytes:
    """A file in a commit, as git would check it out."""
    return subprocess.run(["git", "-C", str(project), "cat-file", "--filters", f"{rev}:{f}"],
                          capture_output=True).stdout


def commit_files(project: Path, new: dict[str, bytes], message: str) -> str:
    """Writes these files and commits them by name. When the commit fails, puts back those that nobody changed in the
    meantime. Returns its hash."""
    before = {f: (project / f).read_bytes() if (project / f).is_file() else None for f in new}
    try:
        for f, data in new.items():
            (project / f).write_bytes(data)
        git(project, "add", "--", *new)
        git(project, "commit", "-q", "-m", message, "--", *new)
    except BaseException as e:
        git(project, "reset", "-q", "--", *new, check=False)
        edited = []
        for f, data in before.items():
            now = (project / f).read_bytes() if (project / f).is_file() else None
            if now not in (data, new[f]):
                edited.append(f)
            elif data is None:
                (project / f).unlink(missing_ok=True)
            else:
                (project / f).write_bytes(data)
        if edited:
            raise KitError(f"{e}\nChanged while the commit ran, so left as it is now, in the new layout: "
                           f"{', '.join(edited)}") from e
        raise
    return git(project, "rev-parse", "HEAD").strip()


# --- the command -----------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kit cleanup.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    commands = {name: sub.add_parser(name) for name in ("list", "layout", "same", "rerun")}
    for p in commands.values():
        p.add_argument("--project", type=Path, required=True)
    commands["list"].add_argument("--files", nargs="+", default=[], metavar="F")
    commands["same"].add_argument("files", nargs="*", metavar="FILE")
    p = commands["rerun"]
    p.add_argument("scripts", nargs="*", metavar="SCRIPT", help="an R or Python script, quoted with its arguments")
    p.add_argument("--copy", nargs="+", default=[], metavar="PATH", help="large files to copy, not link")
    p.add_argument("--ignore", nargs="+", default=[], metavar="GLOB", help="files that contain times")
    p.add_argument("--ignore-printed", action="store_true", help="leave out what the scripts print, when it has times")
    p.add_argument("--network", action="store_true", help="let the scripts use the network")
    p.add_argument("--keep", action="store_true", help="keep the two copies")
    for name in ("same", "rerun"):
        commands[name].add_argument("--base", default="HEAD", metavar="REV")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(errors="backslashreplace")
    try:
        project = find_project(a.project)
        if a.command == "list":
            print(listing(project, relative(project, a.files)))
            return 0
        if a.command == "layout":
            out, ok = layout(project)
        elif a.command == "same":
            out, ok = same(project, relative(project, a.files), a.base)
        else:
            import cleanup_run
            out, ok = cleanup_run.rerun(project, [shlex.split(s) for s in a.scripts], commit_of(project, a.base),
                                        relative(project, a.copy), a.ignore, a.ignore_printed, a.network, a.keep)
    except (KitError, OSError) as e:
        print(f"cleanup: ERROR: {e}", file=sys.stderr)
        return 2
    print("\n".join(out))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
