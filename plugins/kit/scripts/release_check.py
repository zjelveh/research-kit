"""The clean rerun (release spec §5, §14): kit release.py check PACKAGE [--project P] [--work DIR] [--link-inputs].

Copies the package into a new folder outside any git repo, deletes its results (but those kept from an earlier run)
and the tracked files the pipeline makes, copies in the declared inputs that live inside the project (a folder
input: only the files its listing names; --link-inputs links them file by file instead, for inputs too big to
copy), restores the locked packages in a clean environment, runs each run-all, and compares what the run made with
the package's results: numbers.tex byte for byte (naming each macro that differs), each table byte for byte (or
but for % comment lines and line endings), each figure made or not. It then says what changed in the project while
it ran, and fails if a declared input's checksum changed. The report goes to <work>/release_check.md, the run's
output to <work>/release_check.log. Exit 0 when the run succeeded and numbers.tex and every table match, 1
otherwise, 2 on an error or an interruption. It publishes nothing and scans nothing: it compares.

Testing hook: KIT_RELEASE_CHECK_SKIP_RESTORE=1 skips the package restore (which needs the network) and runs
Python steps with this interpreter instead of `uv run --locked python`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import check_inputs
import kit_params
from kitlib import KitError, load_config

RECORD = "release.json"                                   # literal: what the build records for the check
LOG, REPORT = "release_check.log", "release_check.md"     # literal: the check's own files in <work>
COPY, CACHE = "package", ".cache"                         # literal: the copy and the caches inside <work>
MANIFEST = "analysis/inputs.yml"                          # literal: the declared inputs, in the package
LISTINGS = "analysis/inputs"                              # literal: the folder inputs' listings, in the package
SKIP_RESTORE = "KIT_RELEASE_CHECK_SKIP_RESTORE"
UV_PYTHON = ["uv", "run", "--locked", "python"]
FIGURE = (".pdf", ".png", ".jpg", ".jpeg", ".svg", ".eps", ".tif", ".tiff", ".gif")
MACRO = re.compile(r"\\newcommand\{\\([A-Za-z]+)\}\{(.*)\}% src=")
UNSET = ("PYTHONPATH", "R_PROFILE_USER", "VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONHOME", "R_LIBS", "R_ENVIRON_USER")
TOKENS = ("GITHUB_PAT", "GH_TOKEN", "GITHUB_TOKEN")      # a replicator lacks the author's tokens
GRACE = 10                                                # seconds between TERM and KILL for an interrupted run
MARGIN = 1.1                                              # free space needed: what is copied, plus a tenth
SPARE = 200 * 1024 * 1024                                 # literal: and 200 MB for the run's own files


class Interrupted(Exception):
    pass


@dataclass
class Run:
    script: str
    command: list[str]
    code: int | None = None           # None: not run
    minutes: float = 0.0


@dataclass
class Input:
    param: str
    path: Path                        # where the project (or the machine) has it
    rel: PurePosixPath | None         # its place in the package, for one inside the project; None: absolute
    files: list[str] | None           # a folder input's listed files, inside the folder; None: a file input
    entry: dict


@dataclass
class Report:
    package: Path
    work: Path
    record: dict
    restore: list[str] = field(default_factory=list)
    restore_ok: bool = True
    skipped_restore: bool = False
    runs: list[Run] = field(default_factory=list)
    numbers: str = ""                                        # "same", "differs", "not made", or "" (none)
    macros: list[str] = field(default_factory=list)
    tables: dict[str, str] = field(default_factory=dict)     # path -> same, same but for..., differs, not made
    figures: dict[str, str] = field(default_factory=dict)    # path -> made, not made
    kept: list[str] = field(default_factory=list)
    compared: bool = False
    input_changes: list[str] = field(default_factory=list)   # a declared input whose checksum the run changed
    project_notes: list[str] = field(default_factory=list)   # other changes in the project while the check ran
    notes: list[str] = field(default_factory=list)
    interrupted: str = ""
    error: str = ""

    def ran(self) -> bool:
        return self.restore_ok and bool(self.runs) and all(r.code == 0 for r in self.runs)

    def matches(self) -> bool:
        return self.compared and self.numbers in ("same", "") and \
            all(v.startswith("same") for v in self.tables.values())

    def ok(self) -> bool:
        return not self.interrupted and not self.error and self.ran() and self.matches() and not self.input_changes


# --- the package and the work folder ---------------------------------------------------------------------------

def read_record(package: Path) -> dict:
    path = package / RECORD
    if not path.is_file():
        raise KitError(f"{package} has no {RECORD}: build the package with kit release.py build first")
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise KitError(f"{path} is not JSON: {e}") from None
    if not isinstance(rec, dict) or rec.get("format") != 1:
        raise KitError(f"{path} is not in the format this kit reads (format 1); rebuild the package")
    for key, kind in (("results", list), ("kept", list), ("made_tracked", list), ("run_alls", list),
                      ("run_switches", list), ("inputs", list), ("numbers_tex", str)):
        if not isinstance(rec.get(key), kind):
            raise KitError(f"{path}: {key} is missing or not a {kind.__name__}; rebuild the package")
    for rel in rec["results"] + rec["kept"] + rec["made_tracked"] + [r.get("script", "") for r in rec["run_alls"]]:
        if not isinstance(rel, str) or not rel or PurePosixPath(rel).is_absolute() or ".." in PurePosixPath(rel).parts:
            raise KitError(f"{path}: {rel!r} is not a path inside the package")
    missing = [rel for rel in rec["results"] + [r["script"] for r in rec["run_alls"]] if not (package / rel).is_file()]
    if missing:
        raise KitError(f"the package lacks {', '.join(missing[:5])}{' ...' if len(missing) > 5 else ''}, which "
                       f"{RECORD} lists: rebuild it")
    return rec


def in_git_repo(folder: Path) -> Path | None:
    """The work tree that holds this folder (or its nearest existing parent), if any."""
    d = folder
    while not d.exists():
        d = d.parent
    proc = subprocess.run(["git", "-C", str(d), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                          env={k: v for k, v in os.environ.items() if k != "GIT_CEILING_DIRECTORIES"})
    return Path(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip() else None


def work_folder(package: Path, work: Path | None) -> Path:
    work = Path(os.path.abspath(work)) if work is not None else package.parent / f"{package.name}-check"
    if ":" in str(work):
        raise KitError(f"{work} has a ':' in it, which breaks R's and Python's search paths there; give --work a "
                       "folder without one")
    if work.exists() or work.is_symlink():
        raise KitError(f"{work} exists; give --work a new folder")
    if work == package or package in work.parents:
        raise KitError(f"{work} is inside the package; give --work a folder beside it")
    repo = in_git_repo(work.parent)
    if repo is not None:
        raise KitError(f"{work} would be inside the git repo at {repo}: a package has no history, so the rerun "
                       "must run outside any repo; give --work a folder elsewhere")
    return work


# --- the inputs -----------------------------------------------------------------------------------------------------

def declared_inputs(project: Path, package: Path, rec: dict) -> list[Input]:
    """Every declared input, from the package's own params.yml, manifest and listings, checked before anything is
    made: each is where the project or the machine has it, and none leaves the package or is in it."""
    if not rec["inputs"]:
        return []
    pipe, _, problems = kit_params.load(package)
    if problems:
        raise KitError("the package's analysis/params.yml: " + "; ".join(problems))
    try:
        manifest = {e["param"]: e for e in check_inputs.parse(
            (package / MANIFEST).read_text(encoding="utf-8-sig"))} if (package / MANIFEST).is_file() else {}
    except check_inputs.InputsError as e:
        raise KitError(f"the package's {MANIFEST}: {e}") from None
    out = []
    for entry in rec["inputs"]:
        param = entry.get("param")
        if param not in pipe or not isinstance(pipe[param][0], str):
            raise KitError(f"input {param}: the package's analysis/params.yml has no path for it")
        value = Path(pipe[param][0]).expanduser()
        files = None
        if entry.get("files"):
            listing = package / LISTINGS / f"{param}.sha256"
            if not listing.is_file():
                raise KitError(f"input {param}: the package has no {LISTINGS}/{param}.sha256; rebuild it")
            try:
                files = sorted(check_inputs.parse_listing(listing.read_text(encoding="utf-8"),
                                                          f"{LISTINGS}/{param}.sha256"))
            except check_inputs.InputsError as e:
                raise KitError(f"input {param}: {e}") from None
        if value.is_absolute():
            source, rel = value, None
        else:
            rel = PurePosixPath(*value.parts)
            if ".." in rel.parts:
                raise KitError(f"input {param}: its path ({value}) leaves the project; a package can't hold it "
                               "there: make it absolute, or move it inside the project")
            source = project / value
        where = "on this machine" if rel is None else f"in the project ({project})"
        if files is None and not source.is_file():
            raise KitError(f"input {param}: {value} isn't {where}; obtain it first")
        if files is not None:
            gone = [f for f in files if not (source / f).is_file()]
            if not source.is_dir() or gone:
                raise KitError(f"input {param}: {value}{'/' + gone[0] if gone else ''} isn't {where}; obtain it "
                               "first")
        if rel is not None:
            inside = [rel] if files is None else [rel / f for f in files]
            shipped = [str(r) for r in inside if (package / r).exists() or (package / r).is_symlink()]
            if shipped:
                raise KitError(f"input {param}: {shipped[0]} is in the package; a declared input must not ship")
        out.append(Input(param, source, rel, files, manifest.get(param, entry)))
    return out


def input_bytes(ins: list[Input]) -> int:
    total = 0
    for i in ins:
        if i.rel is None:
            continue
        paths = [i.path] if i.files is None else [i.path / f for f in i.files]
        total += sum(p.stat().st_size for p in paths)
    return total


def tree_bytes(d: Path) -> int:
    return sum(f.lstat().st_size for f in d.rglob("*") if f.is_file() and not f.is_symlink())


def free_space(work: Path, need: int) -> None:
    d = work.parent
    while not d.exists():
        d = d.parent
    free = shutil.disk_usage(d).free
    if free < need:
        raise KitError(f"{d} has {free / 1e9:.1f} GB free; the copy needs about {need / 1e9:.1f} GB. Free space, "
                       "give --work a folder elsewhere, or use --link-inputs for big inputs")


def place_inputs(ins: list[Input], copy: Path, link: bool, report: Report) -> None:
    """Each input inside the project, copied (or linked, file by file) into the copy at its place; a folder input
    becomes a real folder holding only its listed files. A copied file's checksum is compared with the declared one."""
    root = copy.resolve()
    for i in ins:
        if i.rel is None:
            report.notes.append(f"input {i.param} is read where it is, outside the package")
            continue
        pairs = [(i.path, copy / i.rel)] if i.files is None else [(i.path / f, copy / i.rel / f) for f in i.files]
        for source, target in pairs:
            d = target.parent
            while not d.exists():
                d = d.parent
            if d.resolve() != root and root not in d.resolve().parents:
                raise KitError(f"input {i.param}: {target} would be outside the copy")
            target.parent.mkdir(parents=True, exist_ok=True)
            if link:
                os.symlink(source.resolve(), target)
            else:
                shutil.copy2(source, target)
        how = "linked, file by file," if link else "copied"
        report.notes.append(f"input {i.param} {how} from the project ({i.rel}"
                            f"{'' if i.files is None else f', {len(i.files)} listed files'})")
        if not link:
            report.notes += [f"input {i.param}: {line}" for line in copied_differs(i, copy)]


def copied_differs(i: Input, copy: Path) -> list[str]:
    """The copied files whose checksum isn't the declared one (the project has a version the package doesn't)."""
    if i.files is None:
        want = i.entry.get("sha256")
        return [] if not want or digest(copy / i.rel) == want else [
            f"{i.rel} isn't the version the package declares (accepted {i.entry.get('accepted', '?')})"]
    try:
        listed = check_inputs.parse_listing((copy / LISTINGS / f"{i.param}.sha256").read_text(encoding="utf-8"), "")
    except (OSError, check_inputs.InputsError):
        return []
    return [f"{i.rel / f} isn't the version the package declares" for f in i.files
            if digest(copy / i.rel / f) != listed.get(f)]


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):  # literal: 1 MiB reads
            h.update(block)
    return h.hexdigest()


def reachable_state(ins: list[Input], link: bool) -> dict[str, str]:
    """The checksums of the input files the run can reach (absolute ones, and linked ones): the run must not change
    them."""
    out = {}
    for i in ins:
        if i.rel is not None and not link:
            continue
        paths = [i.path] if i.files is None else [i.path / f for f in i.files]
        for p in paths:
            out[f"{i.param}: {p}"] = digest(p) if p.is_file() else "missing"
    return out


# --- the copy and the environment ---------------------------------------------------------------------------------

def copy_package(package: Path, copy: Path, rec: dict) -> None:
    """A real copy (links copied as links: the build kept only links into the package), then the results (but those
    kept) and the tracked files the pipeline makes deleted, so the run must make them again."""
    shutil.copytree(package, copy, symlinks=True)
    for rel in [r for r in rec["results"] if r not in rec["kept"]] + rec["made_tracked"]:
        target = copy / rel
        if target.is_symlink() or target.is_file():
            target.unlink()


def clean_env(work: Path, copy: Path, rec: dict) -> dict[str, str]:
    """The run's environment: no repo above it, no user site or library paths, fresh package caches, no git
    prompts, and none of the project's own run switches or inherited uv and renv settings."""
    env = {k: v for k, v in os.environ.items() if k not in UNSET and k not in rec["run_switches"]
           and not k.startswith(("UV_", "RENV_"))}
    cache = work / CACHE
    env.update({
        "GIT_CEILING_DIRECTORIES": str(work.parent),
        "GIT_TERMINAL_PROMPT": "0",
        "PYTHONNOUSERSITE": "1",
        "R_LIBS_USER": str(cache / "r-user-none"),        # a folder that doesn't exist: no user library
        "R_LIBS_SITE": str(cache / "r-site-none"),
        "R_ENVIRON_USER": str(copy / ".Renviron") if (copy / ".Renviron").is_file() else str(cache / "no-renviron"),
        "RENV_PATHS_ROOT": str(cache / "renv"),
        "RENV_PATHS_CACHE": str(cache / "renv" / "cache"),
        "UV_CACHE_DIR": str(cache / "uv"),
    })
    return env


# --- running ----------------------------------------------------------------------------------------------------------

def _interrupt(signum, frame):
    raise Interrupted(signal.Signals(signum).name)


def stop_group(proc: subprocess.Popen) -> None:
    """The run's own process group: TERM, then KILL after a grace period."""
    for sig, wait in ((signal.SIGTERM, GRACE), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_logged(cmd: list[str], cwd: Path, env: dict, log: Path, title: str) -> tuple[int, float]:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n===== {title}: {' '.join(cmd)} =====\n")
        fh.flush()
        start = time.monotonic()
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            fh.write(f"could not start: {e}\n")
            return 127, 0.0
        try:
            code = proc.wait()
        except BaseException:
            stop_group(proc)
            fh.write("===== interrupted: the run's processes were stopped =====\n")
            raise
        minutes = (time.monotonic() - start) / 60
        fh.write(f"===== exit {code} after {minutes:.1f} min =====\n")
    return code, minutes


def restore(copy: Path, env: dict, log: Path, report: Report) -> None:
    if os.environ.get(SKIP_RESTORE) == "1":
        report.skipped_restore = True
        report.restore.append(f"skipped ({SKIP_RESTORE}=1): the packages this machine has were used")
        return
    renv = {k: v for k, v in env.items() if k not in TOKENS}
    if any(k in env for k in TOKENS):
        report.notes.append("the restore ran without GITHUB_PAT, GH_TOKEN and GITHUB_TOKEN, as a replicator would")
    if (copy / "renv.lock").is_file():
        code, minutes = run_logged(["Rscript", "-e", "renv::restore(prompt = FALSE)"], copy, renv, log,
                                   "restore R packages")
        report.restore.append(f"R packages (renv::restore): {'done' if code == 0 else f'FAILED, exit {code}'} "
                              f"({minutes:.1f} min)")
        report.restore_ok &= code == 0
    if (copy / "uv.lock").is_file():
        code, minutes = run_logged(["uv", "sync", "--locked"], copy, renv, log, "restore Python packages")
        report.restore.append(f"Python packages (uv sync --locked): {'done' if code == 0 else f'FAILED, exit {code}'}"
                              f" ({minutes:.1f} min)")
        report.restore_ok &= code == 0
    if not report.restore:
        report.restore.append("no renv.lock or uv.lock: nothing to restore")


def runnable(cmd: list[str]) -> list[str]:
    """The recorded command; without a restore, Python runs with this interpreter (no project environment)."""
    if os.environ.get(SKIP_RESTORE) == "1" and cmd[:len(UV_PYTHON)] == UV_PYTHON:
        return [sys.executable, *cmd[len(UV_PYTHON):]]
    if os.environ.get(SKIP_RESTORE) == "1" and cmd[:1] == ["python"]:
        return [sys.executable, *cmd[1:]]
    return list(cmd)


def run_all(copy: Path, env: dict, log: Path, rec: dict, report: Report) -> None:
    report.runs = [Run(ra["script"], list(ra.get("command") or [])) for ra in rec["run_alls"]]
    for run in report.runs:
        if not run.command:
            continue
        run.code, run.minutes = run_logged(runnable(run.command), copy, env, log, f"run-all {run.script}")
        if run.code != 0:
            break


# --- comparing ----------------------------------------------------------------------------------------------------

def macros(text: str) -> dict[str, str]:
    return {m.group(1): m.group(2) for m in map(MACRO.match, text.splitlines()) if m}


def without_comments(data: bytes) -> list[str]:
    text = data.decode("utf-8", errors="replace")
    return [line for line in text.splitlines() if not line.lstrip().startswith("%")]


def compare(package: Path, copy: Path, rec: dict, report: Report) -> None:
    report.compared = True
    numbers = rec["numbers_tex"]
    for rel in rec["results"]:
        if rel in rec["kept"]:
            report.kept.append(rel)
            continue
        ref, new = package / rel, copy / rel
        made = new.is_file() and new.stat().st_size > 0
        if rel == numbers:
            if not made:
                report.numbers = "not made"
            elif new.read_bytes() == ref.read_bytes():
                report.numbers = "same"
            else:
                report.numbers = "differs"
                old_m = macros(ref.read_text(encoding="utf-8", errors="replace"))
                new_m = macros(new.read_text(encoding="utf-8", errors="replace"))
                for name in sorted(set(old_m) | set(new_m)):
                    if name not in new_m:
                        report.macros.append(f"\\{name}: {old_m[name]} in the paper, not made by the run")
                    elif name not in old_m:
                        report.macros.append(f"\\{name}: {new_m[name]} made by the run, not in the paper")
                    elif old_m[name] != new_m[name]:
                        report.macros.append(f"\\{name}: {old_m[name]} in the paper, {new_m[name]} from the run")
                if not report.macros:
                    report.macros.append("every macro has the same value; the file differs in its layout or "
                                         "sources (compare the two files)")
        elif rel.lower().endswith(FIGURE):
            report.figures[rel] = "made" if made else "not made"
        elif not made:
            report.tables[rel] = "not made"
        else:
            a, b = ref.read_bytes(), new.read_bytes()
            report.tables[rel] = "same" if a == b else \
                "same but for comments or line endings" if without_comments(a) == without_comments(b) else "differs"


# --- the project, before and after ------------------------------------------------------------------------------

def repo_state(repo: Path) -> dict[str, str]:
    """Each changed path in git status, with its status and its content's hash (so a second change to a file
    already changed is seen)."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    proc = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "-z"], capture_output=True, env=env)
    if proc.returncode != 0:
        return {"(git status failed)": proc.stderr.decode("utf-8", "replace").strip()}
    out, entries = {}, proc.stdout.decode("utf-8", "surrogateescape").split("\0")
    i = 0
    while i < len(entries):
        item = entries[i]
        i += 1
        if len(item) < 4:
            continue
        status, path = item[:2], item[3:]
        if status[0] in "RC":
            i += 1                                          # a rename's source follows
        target = repo / path
        content = ""
        if target.is_file() and not target.is_symlink():
            h = subprocess.run(["git", "-C", str(repo), "hash-object", "--", path], capture_output=True, env=env)
            content = h.stdout.decode().strip()
        out[path] = f"{status} {content}"
    return out


def project_state(project: Path) -> dict[str, dict[str, str]]:
    out = {}
    for name, repo in (("code repo", project), ("paper clone", project / load_config(project)["paper_dir"])):
        if (repo / ".git").exists():
            out[name] = repo_state(repo)
    return out


def project_notes(before: dict, after: dict) -> list[str]:
    out = []
    for name in sorted(set(before) | set(after)):
        b, a = before.get(name, {}), after.get(name, {})
        for path in sorted(set(b) | set(a)):
            if path not in b:
                out.append(f"{name}: {path} changed")
            elif path not in a:
                out.append(f"{name}: {path} changed back, or was committed")
            elif a[path] != b[path]:
                out.append(f"{name}: {path} changed again")
    return out


# --- the report -----------------------------------------------------------------------------------------------------

def verdict(report: Report) -> str:
    caveats = (["restore skipped"] if report.skipped_restore else []) + \
              (["draft package"] if report.record.get("draft") else [])
    prefix = f"Not a clean rerun ({'; '.join(caveats)}). " if caveats else ""
    if report.interrupted:
        return prefix + f"Interrupted ({report.interrupted}): the run was stopped, and this report is partial."
    if report.error:
        return prefix + f"Stopped by an error: {report.error}"
    if report.ok():
        return prefix + "The run succeeded, and numbers.tex and every table match the paper's."
    why = ([] if report.ran() else ["the run didn't succeed"]) + \
          ([] if report.matches() or not report.compared else ["results differ from the paper's"]) + \
          (["the run changed a declared input"] if report.input_changes else [])
    return prefix + "Not reproduced: " + "; ".join(why) + "."


def render(report: Report) -> str:
    rec = report.record
    built = rec.get("built_from") or {}
    out = ["# Clean rerun of the replication package", "",
           f"- Package: `{report.package}`, built by research-kit {rec.get('kit', '?')} from code commit "
           f"`{(built.get('code') or '?')[:12]}` and paper commit `{(built.get('paper') or '?')[:12]}`"
           + (" (a draft)" if rec.get("draft") else ""),
           f"- Rerun in: `{report.work / COPY}` (log: `{report.work / LOG}`)", "",
           "## Verdict", "", verdict(report), "", "## Packages", ""]
    out += [f"- {line}" for line in report.restore] or ["- not reached"]
    out += ["", "## The run", ""]
    for r in report.runs:
        state = ("no command recorded" if not r.command else
                 "not run" + (" (the run was interrupted)" if report.interrupted else " (an earlier run-all failed)")
                 if r.code is None else
                 f"exit {r.code} after {r.minutes:.1f} min" + ("" if r.code == 0 else ": FAILED, see the log"))
        out.append(f"- `{r.script}`: {state}")
    if not report.runs:
        out.append("- nothing ran" + ("" if report.restore_ok else ": the package restore failed, see the log"))
    out += ["", "## Results", ""]
    if not report.compared:
        out.append("- not compared: " + ("interrupted" if report.interrupted else "stopped by an error"
                                          if report.error else "nothing ran"))
    else:
        if report.numbers:
            out.append(f"- numbers.tex (`{rec['numbers_tex']}`): {report.numbers}")
            out += [f"  - {line}" for line in report.macros]
        out += [f"- table `{rel}`: {state}" for rel, state in sorted(report.tables.items())]
        out += [f"- figure `{rel}`: {state}" for rel, state in sorted(report.figures.items())]
        out += [f"- `{rel}`: kept from an earlier run, not remade or compared" for rel in report.kept]
    if report.input_changes:
        out += ["", "## Declared inputs the run changed", ""] + [f"- {c}" for c in report.input_changes]
    if report.project_notes:
        out += ["", "## Changed in the project while the check ran", "",
                "By the run, or by your own work meanwhile:", ""] + [f"- {c}" for c in report.project_notes]
    if report.notes:
        out += ["", "## Notes", ""] + [f"- {n}" for n in report.notes]
    if any(state == "differs" for state in report.tables.values()):
        out += ["", "A table that differs is stale in the paper (the code now makes something else), or the code "
                    "isn't deterministic: rerun its script and commit the result, or find what varies."]
    return "\n".join(out) + "\n"


def check(package: Path, project: Path, work: Path | None, link: bool = False) -> int:
    package = Path(os.path.abspath(package))
    rec = read_record(package)
    work = work_folder(package, work)
    ins = declared_inputs(project, package, rec)                 # every input checked before anything is made
    free_space(work, int((tree_bytes(package) + (0 if link else input_bytes(ins))) * MARGIN) + SPARE)
    report = Report(package, work, rec)
    old = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    for s in old:
        signal.signal(s, _interrupt)
    work.mkdir(parents=True)
    copy, log = work / COPY, work / LOG
    try:
        copy_package(package, copy, rec)
        place_inputs(ins, copy, link, report)
        built = (rec.get("built_from") or {}).get("code")
        head = subprocess.run(["git", "-C", str(project), "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        if built and head and head != built:
            report.notes.append(f"the project has moved on since the build (built from {built[:12]}, now {head[:12]})")
        env = clean_env(work, copy, rec)
        before, inputs_before = project_state(project), reachable_state(ins, link)
        restore(copy, env, log, report)
        if report.restore_ok:
            run_all(copy, env, log, rec, report)
            compare(package, copy, rec, report)
        inputs_after = reachable_state(ins, link)
        report.input_changes = [f"{k} ({'now missing' if inputs_after.get(k) == 'missing' else 'its checksum changed'})"
                                for k in inputs_before if inputs_after.get(k) != inputs_before[k]]
        report.project_notes = project_notes(before, project_state(project))
    except Interrupted as e:
        report.interrupted = str(e)
    except KitError as e:
        report.error = str(e)
        raise
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        text = render(report)
        (work / REPORT).write_text(text, encoding="utf-8")
    print(text, end="")
    print(f"\nrelease check: report written to {work / REPORT}; {work} takes {tree_bytes(work) / 1e6:.1f} MB "
          f"({COPY}/ and {CACHE}/ in it can be deleted once you've read the report)")
    if report.interrupted:
        return 2
    return 0 if report.ok() else 1
