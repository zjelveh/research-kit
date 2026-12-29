"""kit cleanup.py rerun (cleanup spec §3.4): runs scripts with the old code and with the new in two copies of the
project (cleanup_copies.py), compares what they write (cleanup_compare.py), and lists the changed statements that didn't
run (cleanup_read.py reads the code)."""
from __future__ import annotations

import datetime
import fnmatch
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cleanup_compare as compared  # noqa: E402
import cleanup_names as names_  # noqa: E402
import cleanup_read as reader  # noqa: E402
import kit_params  # noqa: E402
import pipeline  # noqa: E402
import release  # noqa: E402
from cleanup_copies import (CODE, SKIPPED, Copies, Copy, Sandbox, change, relative, remove, snapshot,  # noqa: E402
                            write_blob)
from code_scan import classify, lines_of, split_comment, top_level_definitions  # noqa: E402
from kitlib import KitError, git  # noqa: E402

COUNT = Path(__file__).resolve().with_name("cleanup_count")
PARAMS = (kit_params.PIPELINE.as_posix(), kit_params.EXPLORE.as_posix())
READ_ONLY = "Read-only file system"
QUOTED_PATH = re.compile(r"(?<!\w)'([^']+)'(?!\w)|\"([^\"]+)\"|‘([^’]+)’")
TAIL = 25                                                       # literal: lines of a failed script's output shown
SHOWN = 100                                                     # literal: characters shown of a line of code
CHECKS = "state/checks"
NAMED = 10                                                      # literal: files named in one line of the report
PACKAGE = "pkg/r/"
# The mark's definition in an R package's files: a package is loaded from what was installed, without the site profile.
IN_PACKAGE = ('.kit_ran <- function(n) if (exists(".kit_ran", envir = globalenv())) '
              'get(".kit_ran", envir = globalenv())(n) else invisible(); ')
# And in a script's files, for an R process that was started without the site profile.
IN_SCRIPT = ('if (!exists(".kit_ran")) .kit_ran <- function(n) { cat(sprintf("R\\t%d\\n", n), '
             'file = Sys.getenv("KIT_RAN_LOG"), append = TRUE); invisible() }; ')


OLD_NEW = {"before": "old", "after": "new"}
SHOWN_LINES = 5                                                 # literal: lines shown about writes that failed
HOW_TO_WRITE = ("A script can write only inside the project, and not to a file over 5 MB or through a link to a folder "
                "elsewhere, unless --copy names it: give the file or the folder with --copy")


@dataclass
class Script:
    rel: str
    args: list[str]
    old: str = ""                                               # its path in the base commit, when it was renamed
    new: bool = False                                           # a script of the paper's that the base commit lacks

    def path(self, c: Copy) -> str:
        return self.old if self.old and c.name == "before" else self.rel

    def __str__(self) -> str:
        return " ".join([self.rel, *self.args])


class Interrupted(Exception):
    pass


def _interrupt(signum, frame):
    raise Interrupted(signal.Signals(signum).name)


def end_of(done: subprocess.CompletedProcess) -> list[str]:
    text = (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace")
    return [f"  {line}" for line in text.splitlines() if line.strip()][-TAIL:]


def few(names: list[str]) -> str:
    more = len(names) - NAMED
    return ", ".join(names[:NAMED]) + (f" and {more} more" if more > 0 else "")


class Runner:
    """Runs the scripts in a copy, and notes what each wrote."""

    def __init__(self, project: Path, box: Sandbox, cfg: dict, scripts: list[Script], package: bool) -> None:
        self.project, self.box, self.cfg, self.scripts, self.package = project, box, cfg, scripts, package
        self.r = any(not s.rel.endswith(".py") for s in scripts) or "r" in cfg["languages"]
        self.python = project / ".venv" / "bin" / "python"
        if any(s.rel.endswith(".py") for s in scripts) and not self.python.exists():
            raise KitError("no .venv/bin/python in the project: run uv sync first")
        self.libs = self._r_folders() if self.r else []

    def _r_folders(self) -> list[str]:
        """Where the project's R finds its packages."""
        done = self.box.run(self.project, ["Rscript", "-e", 'cat(paste0("KITLIB:", .libPaths(), "\\n"), sep = "")'],
                            {"RENV_CONFIG_SANDBOX_ENABLED": "FALSE"})
        found = [line.removeprefix("KITLIB:") for line in done.stdout.decode("utf-8", "replace").splitlines()
                 if line.startswith("KITLIB:")]
        if not found:
            raise KitError("R doesn't start in the project:\n" + "\n".join(end_of(done)))
        return found

    def env(self, c: Copy, marked: bool) -> dict[str, str]:
        log = self.box.work / "log"
        own = [str(self.project / "pkg" / "python" / "src")] if "python" in self.cfg["packages"] else []
        paths = [str(COUNT), *own, *filter(None, [os.environ.get("PYTHONPATH")])]
        lib = self.box.work / "libs" / f"{c.name}{'-marked' if marked else ''}"
        env = {"PYTHONPATH": os.pathsep.join(paths), "KIT_RAN_LOG": str(log / c.name),
               "KIT_RAN_FILES": str(self.box.work / f"{c.name}-files"),
               "RENV_CONFIG_AUTOLOADER_ENABLED": "FALSE",
               "R_LIBS": os.pathsep.join([*([str(lib)] if self.package else []), *self.libs]),
               "R_LIBS_USER": str(self.box.work / "none"), "R_LIBS_SITE": str(self.box.work / "none")}
        if marked:
            env |= {"R_PROFILE": str(COUNT / "Rprofile.R"), "KIT_R_PROFILE": self._site_profile()}
        return env

    def _site_profile(self) -> str:
        if "R_PROFILE" in os.environ:
            return os.path.expanduser(os.environ["R_PROFILE"])
        home = subprocess.run(["R", "RHOME"], capture_output=True, text=True).stdout.strip()
        return f"{home}/etc/Rprofile.site"

    def install(self, c: Copy, marked: bool) -> list[str]:
        """Installs the copy's own R package into a library of the copy; an R package runs from its installed files."""
        lib = self.box.work / "libs" / f"{c.name}{'-marked' if marked else ''}"
        lib.mkdir(parents=True)
        done = self.box.run(c.root, ["R", "CMD", "INSTALL", "--no-docs", "--no-test-load", "-l", str(lib),
                                     str(self.project / "pkg" / "r")], self.env(c, marked))
        return end_of(done) if done.returncode != 0 else []

    def run(self, c: Copy, marked: bool = False) -> list[str]:
        """Runs every script in a copy; the lines that say what failed, if one did."""
        if self.package and (failed := self.install(c, marked)):
            return [f"{c.name}: the project's R package can't be installed from the copy:", *failed]
        now = snapshot(c.root)
        for s in self.scripts:
            if s.new and c.name == "before":
                c.printed.setdefault(str(s), b"")
                c.wrote.setdefault(str(s), set())
                continue
            program = [str(self.python)] if s.rel.endswith(".py") else ["Rscript"]
            done = self.box.run(c.root, [*program, s.path(c), *s.args], self.env(c, marked))
            if done.returncode != 0:
                return failure(c, s, done, marked)
            if not marked and (refused := self.refused(done)):
                return [f"{s}, with the {OLD_NEW[c.name]} code: a write failed, and the script went on without it:",
                        *refused, HOW_TO_WRITE]
            was, now = now, snapshot(c.root)
            if not marked:
                c.printed[str(s)] = c.printed.get(str(s), b"") + done.stdout
                c.wrote[str(s)] = c.wrote.get(str(s), set()) | {f for f in {*was, *now} if was.get(f) != now.get(f)}
        return []

    def refused(self, done: subprocess.CompletedProcess) -> list[str]:
        """The output's lines about a write that failed, those outside the project aside."""
        out = []
        for line in (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace").splitlines():
            if READ_ONLY in line:
                paths = [Path(next(filter(None, m))) for m in QUOTED_PATH.findall(line)]
                if not paths and (m := re.search(rf"(\S+?):?\s+{READ_ONLY}", line)):
                    paths = [Path(m[1])]                        # sh: 1: cannot create output/x: Read-only file system
                if not paths or any(not q.is_absolute() or self.project in q.parents for q in paths):
                    out.append(f"  {line.strip()}")
        return out[:SHOWN_LINES]


def failure(c: Copy, s: Script, done: subprocess.CompletedProcess, marked: bool) -> list[str]:
    code = OLD_NEW[c.name]
    when = ", in the run that counts which statements run" if marked else ""
    out = [f"{s} stopped with exit code {done.returncode} on the {code} code{when}. The end of its output:",
           *end_of(done)]
    if READ_ONLY in "\n".join(out):
        out.append(HOW_TO_WRITE)
    return out


def keep_results(copies: Copies, c: Copy) -> None:
    """Moves aside what the scripts wrote in a copy: results/<copy>/<file>, or None for a file they removed."""
    folder = copies.work / "results" / c.name
    for f in sorted(set().union(*c.wrote.values())):
        path = c.root / f
        if not (path.is_symlink() or path.exists()):
            if f in c.sources:
                c.written[f] = None
            continue
        target = folder / f
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path, target)
        c.written[f] = target


# --- the comparison --------------------------------------------------------------------------------------------------

def reference(copies: Copies, f: str) -> tuple[Path | None, str]:
    """Today's version of a result: the committed one where git tracks it, else the file on disk; and a note when the
    file on disk isn't the committed one."""
    project, target = copies.project, copies.work / "today" / f
    target.parent.mkdir(parents=True, exist_ok=True)
    disk = project / f
    if f in copies.ch.in_base:
        repo, name, rev = project, f, copies.ch.base
    else:
        repo = next((p for p in disk.parents if p != project and project in p.parents and (p / ".git").exists()), None)
        if repo is None:
            return (disk, "") if disk.is_file() else (None, "")
        name, rev = disk.relative_to(repo).as_posix(), "HEAD"
        if not git(repo, "ls-tree", "--name-only", rev, "--", f":(literal){name}", check=False).strip():
            return (disk, "") if disk.is_file() else (None, "")
    write_blob(repo, f"{rev}:{name}", target)
    changed = not disk.is_file() or compared.judge(f, target, disk).kind != compared.SAME
    return target, "the file on disk has changes that aren't committed" if changed else ""


def check_old(copies: Copies, ignored) -> tuple[list[str], list[str]]:
    """Whether the old code gives today's results: the report, and the results it gives otherwise."""
    out, wrong, n = [], [], 0
    for f, result in copies.before.written.items():
        if ignored(f):
            continue
        today, note = reference(copies, f)
        if result is None:
            out.append(f"  {f}: the old code removes it")
        elif today is None:
            out.append(f"  {f}: the project doesn't have it, so only the two versions of the code are compared")
        else:
            v = compared.judge(f, today, result)
            n += 1
            if v.kind not in (compared.SAME, compared.COMMENTS):
                wrong.append(f)
                out += [f"  {f}: {v.kind}{f' ({note})' if note else ''}", *(f"    {d}" for d in v.detail)]
    if wrong:
        return ["The old code does not give today's results, so the new code can't be checked against them:",
                *out], wrong
    return [f"the old code gives today's results: {n} compared", *out], []


def why_not_today(copies: Copies, wrong: list[str]) -> list[str]:
    """What to do when the old code doesn't give today's results, once the new code has run too."""
    def from_new(f: str) -> bool:
        today, new = reference(copies, f)[0], copies.after.written.get(f)
        return new is not None and today is not None and compared.judge(f, today, new).kind in (
            compared.SAME, compared.COMMENTS)
    changed = [f for f in wrong if from_new(f)]
    out = []
    if changed:
        out.append(f"The change alters {few(changed)}: today's version is what the new code gives, and the old code "
                   "gives another. A cleanup changes no result, so find what altered it")
    if len(changed) < len(wrong):
        out.append(f"Neither version of the code gives today's {few([f for f in wrong if f not in changed])}. With the "
                   "change set aside, rerun these scripts and commit their results; then make the change again. If two "
                   "reruns differ, the script isn't repeatable: find what varies, or leave a file that contains times "
                   "out with --ignore")
    return out


def as_it_was(copies: Copies, f: str) -> Path | None:
    """A file as the new code found it, or None when it wasn't there."""
    if f not in copies.after.sources:
        return None
    found = Copy("found", copies.work / "found", sources=copies.after.sources)
    copies.place(found, f)
    return found.root / f


def check_new(copies: Copies, scripts: list[Script], ignored, printed: bool) \
        -> tuple[list[str], dict[str, compared.Verdict], list[str], bool]:
    """How the new code's results compare with the old code's; the scripts that wrote files and printed other lines;
    and whether each script gave results, or the same printed output."""
    old, new = copies.before, copies.after
    verdicts: dict[str, compared.Verdict] = {}
    for f in sorted({*old.written, *new.written}):
        if ignored(f):
            continue
        a, b = old.written.get(f), new.written.get(f)
        if a is None and b is None:
            both = f in old.written and f in new.written
            verdicts[f] = compared.Verdict(compared.SAME, ["both remove it"]) if both else \
                compared.Verdict(compared.DIFFERENT, ["only one of the two removes it"])
        elif b is None:
            verdicts[f] = compared.Verdict(compared.LOST)
        elif a is None and f in old.written:
            verdicts[f] = compared.Verdict(compared.DIFFERENT, ["the old code removes it, and the new code writes it"])
        elif a is None and (was := as_it_was(copies, f)) is None:
            verdicts[f] = compared.Verdict(compared.NEW)
        elif a is None:
            v = compared.judge(f, was, b)
            verdicts[f] = compared.Verdict(v.kind, ["only the new code writes it; compared with the version that was "
                                                    "there", *v.detail])
        else:
            verdicts[f] = compared.judge(f, a, b)
    out = [f"  {f}: {v.kind}" + "".join(f"\n    {d}" for d in v.detail) for f, v in verdicts.items()]
    ok, said = True, []
    for s in dict.fromkeys(map(str, scripts)):
        a, b = old.printed[s], new.printed[s]
        files = any(not ignored(f) for f in old.wrote[s] | new.wrote[s])
        if printed and (a.strip() or b.strip()):
            v = compared.Verdict(compared.SAME) if a == b else compared.lines(a, b)
            out.append(f"  what {s} printed: {v.kind}" + "".join(f"\n    {d}" for d in v.detail))
            if v.kind != compared.SAME:
                ok = ok and files
                said.append(s)
                out.append("    If these are times or temporary paths, use --ignore-printed")
        elif not files:
            out.append(f"  {s}: it wrote no file and printed no output, so there was nothing to compare")
            ok = False
    return ["the new code's results against the old code's:", *out], verdicts, said, ok


# --- the statements that ran -----------------------------------------------------------------------------------------

@dataclass
class Code:
    """The changed code files' statements in one copy."""
    copy: Copy
    texts: dict[str, bytes] = field(default_factory=dict)       # each file without marks
    files: dict[str, list[reader.Statement]] = field(default_factory=dict)
    unread: dict[str, str] = field(default_factory=dict)
    hits: reader.Hits = field(default_factory=reader.Hits)
    installed: bool = False                                     # whether the project's R package was installed from it

    def ran(self, f: str, s: reader.Statement) -> bool | None:
        """Whether a statement ran, or None when the count can't show it. A package's own statements run when it is
        installed."""
        if self.installed and f.startswith(f"{PACKAGE}R/") and s.kind == "top":
            return True
        return reader.ran(s, self.hits, f)

    def where(self, f: str, s: reader.Statement) -> str:
        """A statement's place and its first line."""
        line = lines_of(self.texts[f].decode("utf-8", "replace"))[s.line - 1].strip()
        what = f"{s.text}, a default: " if s.kind == "default" else ""
        return f"  {f}:{s.line}{f', in {s.fun}()' if s.fun else ''}: {what}{line[:SHOWN]}{'…' * (len(line) > SHOWN)}"


def marked_copy(copies: Copies, c: Copy, f: str) -> Path:
    """Where a file's version with marks goes."""
    out = copies.work / "marked" / c.name / f
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def read_code(copies: Copies, code: Code, files: list[str], first: int = 0) -> None:
    """Adds files to what was read of a copy's code. first: the number that their marks start after."""
    c = code.copy
    code.texts |= {f: (c.root / f).read_bytes() for f in files}
    for f, found in reader.statements([(f, c.root / f, marked_copy(copies, c, f)) for f in files], first).items():
        if isinstance(found, str):
            code.unread[f] = found
        else:
            code.files[f] = found


def list_python(copies: Copies, code: Code) -> None:
    """Writes the list of the Python files to count, for the trace function."""
    lines = []
    for f in code.texts:
        if f.endswith(".py"):
            path = str(copies.project / f)
            lines += [path, *sorted({f"{path}\t{s.called[0]}\t{s.called[1]}" for s in code.files.get(f, ())
                                     if s.default})]
    (copies.work / f"{code.copy.name}-files").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def put_marks(copies: Copies, c: Copy) -> bool:
    """Puts the marked R files into a copy; whether there were any."""
    marked, found = copies.work / "marked" / c.name, False
    for path in sorted(p for p in marked.rglob("*") if p.is_file()):
        target = c.root / path.relative_to(marked)
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(marked).as_posix()
        target.write_text((IN_PACKAGE if rel.startswith(PACKAGE) else IN_SCRIPT) + text, encoding="utf-8")
        found = True
    return found


def read_log(copies: Copies, code: Code) -> None:
    log = copies.work / "log" / code.copy.name
    if not log.is_file():
        return
    root, h = f"{copies.project}/", code.hits
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        kind, *rest = line.split("\t")
        if kind == "R":
            h.marks.add(int(rest[0]))
            continue
        f = rest[0].removeprefix(root)
        if kind == "L":
            h.lines.add((f, int(rest[1])))
        elif kind == "C":
            h.calls.add((f, rest[1], int(rest[2])))
        elif kind == "D":
            h.defaults.add((f, rest[1], int(rest[2]), rest[3]))


def functions(found: list[reader.Statement]) -> dict[tuple, range]:
    """Each named function of a file, by its statements, with where they are in the list."""
    out = {}
    for i, s in enumerate(found):
        if s.kind != "function":
            continue
        end = next((j for j in range(i + 1, len(found)) if found[j].depth <= s.depth), len(found))
        start = i - 1 if s.mark and i and found[i - 1].depth == s.depth and found[i - 1].text.endswith("<-") else i
        out[tuple((t.depth - s.depth, t.kind, t.text) for t in found[start:end])] = range(start, end)
    return out


@dataclass
class Moved:
    """A function that the old code has in one file and the new code, unchanged, in another."""
    source: str
    target: str
    header: reader.Statement                                    # in the new code
    body: list[tuple[reader.Statement, reader.Statement]]       # its statements in the old code and in the new


Files = dict[str, list[reader.Statement]]


def set_moved_aside(old: Code, new: Code) -> tuple[list[Moved], Files, Files]:
    """The functions that only moved, or were deleted for an identical one in another file; and the statements of both
    versions without them."""
    was = {f: functions(s) for f, s in old.files.items()}
    now = {f: functions(s) for f, s in new.files.items()}
    drop, out = (defaultdict(set), defaultdict(set)), []
    for a, found in was.items():
        for k in found.keys() - now.get(a, {}).keys():
            homes = [f for f in now if f != a and k in now[f]]
            if not homes:
                continue
            b = next((f for f in homes if k not in was.get(f, {})), homes[0])       # where it is new, if it is new
            pairs = [(old.files[a][i], new.files[b][j]) for i, j in zip(found[k], now[b][k])]
            header = next(s for _, s in pairs if s.kind == "function")
            out.append(Moved(a, b, header, [(s, u) for s, u in pairs if u is not header]))
            drop[0][a] |= set(found[k])
            if k not in was.get(b, {}):
                drop[1][b] |= set(now[b][k])
    rest = [{f: [s for i, s in enumerate(found) if i not in at[f]] for f, found in code.files.items()}
            for code, at in zip((old, new), drop)]
    return sorted(out, key=lambda m: (m.target, m.header.line, m.source)), *rest


@dataclass
class Counted:
    lines: list[str]
    ok: bool
    changed: tuple[int, int]                                    # changed statements in the old code and in the new
    names: set[str]                                             # the library's functions and names the change is in
    moved: list[Moved]
    judged: set[int]                                            # the new code's changed statements, by id()


def count(pairs: list[tuple[str | None, str | None]], old: Code, new: Code, library: list[str],
          no_count: str) -> Counted:
    """The changed statements that didn't run."""
    unread = [f"  {f}, the {'old' if code is old else 'new'} version: can't be read: {why}"
              for code in (old, new) for f, why in code.unread.items()]
    moved, rest_old, rest_new = set_moved_aside(old, new)
    missed: dict[str, list[str]] = {"old": [], "new": []}
    unknown, names, total, judged = [], set(), {"old": 0, "new": 0}, set()

    def note(word: str, code: Code, f: str, s: reader.Statement, why: str = "") -> None:
        ran = code.ran(f, s)
        if not ran:
            unsure = ran is None or no_count and s.mark
            (unknown if unsure else missed[word]).append(code.where(f, s) + why)

    for m in moved:
        names.add(m.header.fun)
        if id(m.header) not in judged:
            total["new"] += 1
            judged.add(id(m.header))
            note("new", new, m.target, m.header, f" (moved from {m.source})")
    touched, alone = {f for m in moved for f in (m.source, m.target)}, set()       # alone: compared as a whole
    for a, b in pairs:
        x, y = rest_old.get(a, []) if a else [], rest_new.get(b, []) if b else []
        gone, come, under = reader.changed(x, y)
        for word, code, f, found in (("old", old, a, gone), ("new", new, b, come)):
            total[word] += len(found)
            judged |= {id(s) for s in found}
            for s in found:
                if classify(f, library) == "library":
                    names |= {s.fun} if s.fun else s.assigns
                note(word, code, f, s)
        for s, u in under:
            if {old.ran(a, s), new.ran(b, u)} == {True, False}:
                word, code, f, one = ("new", new, b, u) if old.ran(a, s) else ("old", old, a, s)
                note(word, code, f, one, f" (it ran in the {'old' if word == 'new' else 'new'} code; a line above it "
                                         "changed)")
        if a in old.files and b in new.files:
            if not gone and not come and not touched & {a, b}:
                alone |= {a, b}
                silent = reader.compare([(b, old.texts[a], new.texts[b])])[0]
            else:
                silent = reader.beside_the_code(b, old.texts[a], new.texts[b])
            if silent.status == "differs":
                unknown.append(f"  {b}:{silent.new_line}: {silent.new}{f' ({silent.note})' if silent.note else ''}")
                total["new"] += 1
        if b and b.endswith(".py") and b in new.texts:
            before = reader.undefined_names(old.texts[a]) if a in old.texts else {}
            missed["new"] += [f"  {b}:{n}: {name}, which the file doesn't define or import"
                              for name, n in reader.undefined_names(new.texts[b]).items() if name not in before]
    sides = [{f: code.texts[f] for pair in pairs if (f := pair[i]) in code.files and f not in alone}
             for i, code in enumerate((old, new))]
    for f, n, line in reader.changed_tags(*sides):
        unknown.append(f"  {f}:{n}: {line} (a tag that writes the package's NAMESPACE changed)")
        total["new"] += 1
    out = [f"changed statements: {total['old']} in the old code, {total['new']} in the new"]
    for word, found in missed.items():
        if found:
            out += [f"{len(found)} of the {word} code's didn't run, so this check says nothing about them:", *found]
    if unknown:
        out += [f"{len(unknown)} can't be counted{f' ({no_count})' if no_count else ''}, so they may not have run:",
                *unknown]
    ok = not (missed["old"] or missed["new"] or unknown or unread)
    return Counted([*out, *unread], ok, (total["old"], total["new"]), names, moved, judged)


# --- what else uses the change ---------------------------------------------------------------------------------------

WORD = re.compile(r"[A-Za-z.][\w.]*")


def words(f: str, text: str) -> dict[str, int]:
    """Each name in a file's code, with the line where it first is, comments aside."""
    out: dict[str, int] = {}
    for n, line in enumerate((pipeline.without_docstrings(text) if f.endswith(".py") else text).split("\n"), 1):
        for w in WORD.findall(split_comment(line)[0]):
            for part in {w, *w.split(".")} if f.endswith(".py") else (w,):
                out.setdefault(part, n)
    return out


def users(ctx: release.Ctx, names: set[str], files: set[str]) -> list[str]:
    """The pipeline scripts that use the change: the changed ones, those that load one, and those that name a changed
    library function or parameter, or a library function that names one, and so on."""
    used = {f: words(f, ctx.texts[f]) for f in ctx.run}
    bodies = []                                                     # (function, the names in it) for the library
    for f in ctx.run:
        if ctx.g.cls.get(f) == "library" and reader.readable(f):
            text = ctx.texts[f].split("\n")
            starts = top_level_definitions(f, ctx.texts[f])
            for (n, name), (end, _) in zip(starts, [*starts[1:], (len(text) + 1, "")]):
                bodies.append((name, words(f, "\n".join(text[n - 1:end - 1]))))
    wanted = {n for n in names if n}
    while more := {name for name, body in bodies if name not in wanted and wanted & body.keys()}:
        wanted |= more
    scripts = [f for f in ctx.run if ctx.g.cls.get(f) != "library" and not pipeline.is_run_all(f, ctx.cfg)]
    loaded = {PurePosixPath(f).stem if f.endswith(".py") else PurePosixPath(f).name for f in files & set(scripts)}
    return [f for f in scripts if f in files or (wanted | loaded) & used[f].keys()]


def left_behind(job: Job, codes: list[Code], counted: Counted, removed: set[str]) -> names_.Found:
    """The lines that didn't run and whose names, calls, parameters or files are other ones in the new code."""
    old, new = codes
    moved = {(m.source, m.target, m.header.fun) for m in counted.moved}
    ch = names_.Changes(*job.versions(codes), job.now_at, moved, new.ran)
    sources = defaultdict(list)
    for m in counted.moved:
        for s, u in m.body:
            sources[id(u)].append((m.source, s, bool(old.ran(m.source, s))))
    gone = {a for a, b in job.pairs if a and a != b and a not in job.ctx.texts}
    out = names_.Look(ch, new.ran, new.where, sources, counted.judged, removed, gone)()
    now = {*ch.new.texts, *job.ctx.texts} - gone
    for f, text in job.ctx.texts.items():                       # these name scripts, and don't run here
        if not (pipeline.is_run_all(f, job.ctx.cfg) or f in job.ctx.run and not reader.readable(f)):
            continue
        for n, line in enumerate(lines_of(text), 1):
            code = split_comment(line)[0]
            for a in sorted(gone):
                if how := names_.names_file(code, a, now):
                    side = out.sure if how == "sure" else out.maybe
                    side.append(f"  {f}:{n}: {line.strip()[:SHOWN]} ({a} is gone)")
    return out


@dataclass
class Values:
    """The parameters the change changes."""
    pairs: dict[str, tuple[object, object]] = field(default_factory=dict)    # name -> old and new, None: not there
    unread: list[str] = field(default_factory=list)

    def other(self) -> set[str]:
        """Those with another value."""
        return {n for n, (a, b) in self.pairs.items() if a is not None and b is not None}


def changed_params(copies: Copies) -> Values:
    out = Values()
    for p in PARAMS:
        texts = [(c.root / p).read_bytes() if (c.root / p).is_file() else b"" for c in (copies.before, copies.after)]
        values, rest = reader.changed_values(p, *texts)
        for n, pair in values.items():
            first = out.pairs.get(n, (None, None))                  # a parameter can move between the two files
            out.pairs[n] = tuple(x if x is not None else y for x, y in zip(pair, first))
        out.unread += [f"  {p}: {rest[0]}, now {rest[1]}"] if rest else []
    out.pairs = {n: (a, b) for n, (a, b) in out.pairs.items() if (type(a), a) != (type(b), b)}
    return out


def check_values(values: Values, codes: list[Code], reads: names_.Parameters) -> tuple[list[str], bool]:
    """The changed parameters; and whether a statement that reads each one with another value ran in both copies."""
    out, ok = [], True
    if values.pairs:
        out += ["changed parameters:", *(f"  {n}: {reader.shown(a)}, now {reader.shown(b)}"
                                         for n, (a, b) in values.pairs.items())]
    for n in sorted(values.other()):
        for code in codes:
            if not any(reads.reads(f, s.text, n) == "sure" and code.ran(f, s)
                       for f, found in code.files.items() for s in found):
                out.append(f"  {n}: no statement that reads it is known to have run in the {OLD_NEW[code.copy.name]} "
                           "code")
                ok = False
    if values.unread:
        out += ["changed lines of a parameter file that the kit can't read, so this check says nothing about them:",
                *values.unread]
    return out, ok and not values.unread


# --- the command -----------------------------------------------------------------------------------------------------

def scripts_of(project: Path, given: list[list[str]], cfg: dict) -> list[Script]:
    out = []
    for words_ in given:
        rel = relative(project, words_[:1])[0]
        if not (project / rel).is_file():
            raise KitError(f"no script {rel}")
        if not reader.readable(rel):
            raise KitError(f"{rel} isn't an R or Python script")
        out.append(Script(rel, words_[1:]))
    return out


@dataclass
class Job:
    """What a rerun is about: the project's map, the scripts, and the changed code they may run."""
    ctx: release.Ctx
    scripts: list[Script]
    copies: Copies
    pairs: list[tuple[str | None, str | None]] = field(default_factory=list)
    other: list[str] = field(default_factory=list)              # changed code that isn't the paper's
    uncounted: list[str] = field(default_factory=list)          # changed code whose statements can't be counted
    data: list[str] = field(default_factory=list)               # other changed files: each copy has its own version

    def __post_init__(self) -> None:
        """A file the scripts may run is one the paper runs, or the scripts reach; a deleted one may have been."""
        named = [s.rel for s in self.scripts]
        mine = {*self.ctx.run, *named, *(pipeline.follow(self.ctx.texts, named, self.ctx.library) if named else ())}
        for a, b in self.copies.ch.files:
            f = b or a
            if f in self.copies.both or f in PARAMS or SKIPPED & set(f.split("/")) or f.startswith(f"{CHECKS}/"):
                continue
            gone = b is None and classify(a, self.ctx.library) in ("library", "pipeline")
            if not f.endswith(CODE):
                self.data.append(f)
            elif not reader.readable(f) or pipeline.is_run_all(f, self.ctx.cfg):
                self.uncounted.append(f)
            elif f in mine or gone:
                self.pairs.append((a, b))
            else:
                self.other.append(f)
        for repo in self.copies.repositories:
            lines = git(self.copies.project / repo, "status", "--porcelain", "-uall", check=False).splitlines()
            self.uncounted += [f"{repo}/{line[3:]}" for line in lines if line.strip('"').endswith(CODE)]

    @property
    def now_at(self) -> dict[str, str]:
        """Each old file's path in the new code; a deleted one has none."""
        changed = {f for pair in self.pairs for f in pair if f}
        return {f: f for f in self.ctx.texts if f not in changed} | {a: b for a, b in self.pairs if a and b}

    def versions(self, codes: list[Code]) -> list[names_.Version]:
        """Both versions of the paper's code."""
        ctx, changed = self.ctx, {f for pair in self.pairs for f in pair if f}
        rest = {f: t for f, t in ctx.texts.items() if f not in changed and reader.readable(f)
                and (f in ctx.run or f in codes[1].files)}
        named = re.search(r"(?m)^Package:\s*([\w.]+)", text(ctx.project / PACKAGE / "DESCRIPTION"))
        run_alls = frozenset(f for f in ctx.texts if pipeline.is_run_all(f, ctx.cfg))
        return [names_.Version(rest | {f: t.decode("utf-8", "replace") for f, t in c.texts.items()}, c.files,
                               ctx.library, named[1] if named else "", run_alls) for c in codes]

    def read(self, values: Values) -> list[Code]:
        """The statements of the changed files, of the scripts that are run, and of the paper's files that name what
        changed: a parameter, a name that the changed files define in another way, or a file that is gone."""
        sides = [[f for f in side if f] for side in zip(*self.pairs)] or [[], []]
        both = (self.copies.before, self.copies.after)
        for c, side in zip(both, sides):
            for f in side:
                if not (c.root / f).exists():
                    self.copies.place(c, f)
        codes = [Code(c) for c in both]
        for code, side in zip(codes, sides):
            read_code(self.copies, code, side)
        wanted = names_.changed_names(*self.versions(codes), self.now_at) | values.pairs.keys()
        gone = [PurePosixPath(a).name for a, b in self.pairs if a and a != b]
        naming = [f for f in self.ctx.run if reader.readable(f) and not pipeline.is_run_all(f, self.ctx.cfg)
                  and (wanted & words(f, self.ctx.texts[f]).keys() or any(name in self.ctx.texts[f] for name in gone))]
        naming = [f for f in dict.fromkeys([*naming, *(s.rel for s in self.scripts)])
                  if f not in sides[1] and f in both[1].sources]
        for c in both:
            for f in naming:
                if f in c.sources and not (c.root / f).exists():
                    self.copies.place(c, f)
        old, new = codes
        marks = max((s.mark for code in codes for found in code.files.values() for s in found), default=0)
        read_code(self.copies, new, naming, marks)
        for f in (f for f in naming if f in both[0].sources and f not in sides[0]):     # the same file in both copies
            old.texts[f] = new.texts[f]
            old.files |= {f: new.files[f]} if f in new.files else {}
            if (path := marked_copy(self.copies, both[1], f)).is_file():
                shutil.copyfile(path, marked_copy(self.copies, both[0], f))
        for code in codes:
            list_python(self.copies, code)
        return codes


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def rerun(project: Path, given: list[list[str]], base: str, whole: list[str], ignore: list[str],
          ignore_printed: bool, network: bool, keep: bool) -> tuple[list[str], bool]:
    ctx = release.context(project)
    scripts, note = scripts_of(project, given, ctx.cfg), ""
    if alls := [s.rel for s in scripts if pipeline.is_run_all(s.rel, ctx.cfg)]:
        scripts, note = [], f"{alls[0]} runs every script, and what they run can't be counted from it. "
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    for s in old:
        signal.signal(s, _interrupt)
    work = Path(tempfile.mkdtemp(prefix="kit-cleanup-")).resolve()
    try:
        ch = change(project, base)
        renamed = {b: a for a, b in ch.files if a and b and a != b}
        for s in scripts:
            s.old = renamed.get(s.rel, "")
            s.new = s.rel not in ch.in_base and not s.old and not is_test(s.rel, ctx.library)
        tests = {s.rel for s in scripts if s.rel not in ch.in_base and not s.old and not s.new}
        copies = Copies(project, work, ch, tests, whole, writes(ctx))
        job = Job(ctx, scripts, copies)
        if not job.pairs and not set(PARAMS) & copies.ch.touched():
            raise KitError(f"none of the paper's code and parameters differs from {base[:7]}, so there is no change to "
                           "check: give the commit before the change with --base")
        if not scripts:
            raise KitError(f"{note}{choose(job)}")
        copies.build()
        return check(job, ignore, not ignore_printed, network)
    except Interrupted as e:
        raise KitError(f"interrupted ({e})") from None
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        if keep:
            print(f"the two copies are kept: {work}")
        else:
            remove(work)


def is_test(rel: str, library: list[str]) -> bool:
    """Whether a script tests the code and isn't the paper's: then it runs with the old code too."""
    return rel.startswith(f"{CHECKS}/") or classify(rel, library) in ("test", "explore")


def choose(job: Job) -> str:
    """Which scripts to give, when none was."""
    for c in (job.copies.before, job.copies.after):
        for f in (p for p in PARAMS if p in c.sources):
            job.copies.place(c, f)
    values = changed_params(job.copies)
    names = count(job.pairs, *job.read(values), job.ctx.library, "").names | values.pairs.keys()
    found = users(job.ctx, names, {b for _, b in job.pairs if b})
    return "Give the scripts to run. These use the change:\n" + "\n".join(f"  {f}" for f in found) if found else \
        "Give the scripts to run. No script of the pipeline names the change"


def writes(ctx: release.Ctx):
    names = {n for f in ctx.run if f in ctx.g.uses for n in ctx.g.uses[f].writes}
    return lambda f: any(pipeline.same(n, f) for n in names)


def about(job: Job) -> list[str]:
    """The report's first lines: what changed, and what each copy has of it."""
    ch, copies = job.copies.ch, job.copies
    params = sorted(set(PARAMS) & ch.touched())
    out = [f"compared with {ch.base[:7]}: {', '.join([*(b or a for a, b in job.pairs), *params])}"]
    out += [f"{a} is now {b}: the old code runs the first and the new code the second" for a, b in job.pairs
            if a and b and a != b]
    if only := [s.rel for s in job.scripts if s.new]:
        out.append(f"new, so only the new code has them (a test of both goes in {CHECKS}/): {few(only)}")
    if copies.both:
        out.append(f"in both copies, since {ch.base[:7]} lacks them: {few(copies.both)}")
    if job.data:
        out.append(f"also changed, so the two copies have different versions: {few(job.data)}")
    if job.other:
        out.append(f"also changed, and not the paper's code, so not checked: {few(job.other)}")
    if job.uncounted:
        out.append(f"also changed, and this check can't tell what ran in them: {few(job.uncounted)}"
                   + (" (for a run-all script: release.py check)" if any(
                       pipeline.is_run_all(f, job.ctx.cfg) for f in job.uncounted) else ""))
    if copies.links:
        out.append(f"over 5 MB, so read-only for the scripts: {few(sorted(copies.links))}")
    return out


def check(job: Job, ignore: list[str], printed: bool, network: bool) -> tuple[list[str], bool]:
    ctx, copies, scripts = job.ctx, job.copies, job.scripts
    before, after = copies.before, copies.after
    used: set[str] = set()

    def ignored(f: str) -> bool:
        hit = any(fnmatch.fnmatchcase(f, g) or fnmatch.fnmatchcase(f, f"*/{g}") for g in ignore)
        used.update([f] if hit else [])
        return hit

    out, values = about(job), changed_params(copies)
    codes = job.read(values)
    package = "r" in ctx.cfg["packages"] and any(f.startswith(PACKAGE) for f in copies.ch.touched())
    for c in codes:
        c.installed = package
    runner = Runner(copies.project, Sandbox(copies.project, copies.work, network), ctx.cfg, scripts, package)
    what = ", ".join(map(str, scripts))
    if failed := runner.run(before):
        return [*out, *failed, f"NOT PASSED: {what}"], False
    keep_results(copies, before)
    lines, wrong = check_old(copies, ignored)
    out += lines
    failed = runner.run(after)
    if wrong and not failed:
        keep_results(copies, after)
        return [*out, *why_not_today(copies, wrong), f"NOT PASSED: {what}"], False
    if failed:
        return [*out, *failed, f"NOT PASSED: {what}"], False
    keep_results(copies, after)
    lines, verdicts, said, printed_ok = check_new(copies, scripts, ignored, printed)
    out += lines
    if used or not printed:
        out.append(f"left out: {', '.join([*sorted(used), *([] if printed else ['what the scripts printed'])])}")
    no_count = ""
    for c in (before, after):
        if put_marks(copies, c):
            copies.reset(c)
            if failed := runner.run(c, marked=True):
                no_count = "the scripts stop with the marks that count R statements"
                out += failed
                break
    for c in codes:
        read_log(copies, c)
    lines, values_ok = check_values(values, codes, names_.Parameters(job.versions(codes)[1].texts))
    counted = count(job.pairs, *codes, ctx.library, no_count)
    out += [*lines, *counted.lines]
    rest_ok = printed_ok and counted.ok and values_ok
    removed = {n for n, (_, b) in values.pairs.items() if b is None}
    left = left_behind(job, codes, counted, removed)
    if left.sure:
        out += ["didn't run, and what they use changed:", *left.sure]
        rest_ok = False
    if left.maybe:
        out += ["didn't run, and may use what changed, unless the word is a column or another object's:", *left.maybe]
    ran = {s.rel for s in scripts}
    others = [f for f in users(ctx, counted.names | values.pairs.keys(), {b for _, b in job.pairs if b})
              if f not in ran]
    if others:
        out += [f"these use the change too, and weren't run: {', '.join(others)}"]
    differ = [v.kind for v in verdicts.values() if v.kind not in (compared.SAME, compared.COMMENTS)]
    if differ:
        out += keep_versions(copies, verdicts)
    line, ok = verdict(what, verdicts, said, values, counted, len(left.maybe), rest_ok)
    line += f"; not run: {', '.join(others)}" if others else ""
    line += f"; not counted: {few(job.uncounted)}" if job.uncounted else ""
    return [*out, line], ok


def verdict(what: str, verdicts: dict[str, compared.Verdict], said: list[str], values: Values, counted: Counted,
            maybe: int, rest_ok: bool) -> tuple[str, bool]:
    """The report's last line, and whether the check passed. said: the scripts that printed other lines; maybe: how
    many lines that didn't run may use what changed; rest_ok: whether all but these and the results' versions is in
    order."""
    old, new = counted.changed
    ran_all = f"every changed statement ran ({old} old, {new} new)" if old + new else "no statement changed"
    kinds = Counter(v.kind for v in verdicts.values())
    if not rest_ok or kinds.keys() - {compared.SAME, compared.COMMENTS, compared.LAYOUT, compared.NEW}:
        return f"NOT PASSED: {what}", False
    see = [f"{n} {'table has' if n == 1 else 'tables have'} another layout" for n in [kinds[compared.LAYOUT]] if n]
    see += [f"{n} {'file is' if n == 1 else 'files are'} new" for n in [kinds[compared.NEW]] if n]
    see += [f"what {s} printed changed" for s in said]
    see += [f"{n} is now {reader.shown(values.pairs[n][1])}" for n in sorted(values.other())]
    see += [f"{maybe} {'line' if maybe == 1 else 'lines'} that didn't run may use what changed"] if maybe else []
    if see:
        return f"FOR THE USER TO SEE: {what}: no number in the files changed, but {', '.join(see)}; {ran_all}", False
    return f"PASSED: {what}: {len(verdicts)} results the same, and {ran_all}", True


def keep_versions(copies: Copies, verdicts: dict[str, compared.Verdict]) -> list[str]:
    """Keeps both versions of each result that differs in the project's checks folder, for the user to see."""
    project = copies.project
    name = f"{datetime.date.today().isoformat()}-cleanup"
    folder = next(p for p in (project / CHECKS / f"{name}{n}" for n in ["", *(f"-{i}" for i in range(2, 1000))])
                  if not p.exists())
    rel = folder.relative_to(project).as_posix()
    if subprocess.run(["git", "-C", str(project), "check-ignore", "-q", f"{rel}/before/x"]).returncode != 0:
        return [f"both versions of the results that differ aren't kept, since git doesn't ignore {CHECKS}/: add it to "
                ".gitignore, or use --keep"]
    for f, v in verdicts.items():
        if v.kind in (compared.SAME, compared.COMMENTS):
            continue
        for c in (copies.before, copies.after):
            if (path := c.written.get(f)) is not None:
                target = folder / c.name / f
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
    return [f"both versions of each result that differs: {rel}/before and {rel}/after"]
