"""The replication package (release spec §3, §4): kit release.py build --out DIR [--project P] [--draft].

The package is the code repo's tracked files at HEAD without the working material, plus the paper's results from
the paper clone's HEAD, a README made from the project's REPLICATION.md (its KIT parts written from the project's
files), numbers_sources.md and release.json (what `release.py check` needs). It is built in a folder beside --out,
every file written is scanned for leaks, and the folder becomes --out only when it is clean: a credential refuses
even a draft; a home folder path or an email address refuses a release build and is listed at a draft's top.
The build refuses on any audit line or README problem; --draft builds anyway and lists them at the README's top.
It writes nothing in the project, but REPLICATION.md from the template when it is missing (not in a draft).
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import check_inputs
import frozen
import pipeline
import release
import release_comments
from code_scan import READER_FILES, lines_of, own_path
from kitlib import PLUGIN_ROOT, KitError

KIT_PARTS = ("software", "inputs", "programs", "instructions", "outputs")
PLACEHOLDER = re.compile(r"<!--\s*KIT:\s*([A-Za-z_]+)\s*-->")
FILL = re.compile(r"<!--\s*fill:.*?-->", re.S)
KIT_NOTE = re.compile(r"<!--\s*research-kit:.*?-->[ \t]*\n?", re.S)
SOURCE = "REPLICATION.md"                       # literal: the README's source in the project (release spec §4)
TEMPLATE = PLUGIN_ROOT / "templates" / "release" / SOURCE
CRAN = ("CRAN", "RSPM", "PPM", "P3M")           # renv.lock repositories that are CRAN or its mirrors
FLOAT = re.compile(r"\\begin\{(table|figure|sidewaystable|sidewaysfigure)\*?\}")
FLOAT_END = re.compile(r"\\end\{(?:table|figure|sidewaystable|sidewaysfigure)\*?\}")
LABEL = re.compile(r"\\label\{([^}]+)\}")
MACRO = re.compile(r"\\newcommand\{\\([A-Za-z]+)\}\{(.*)\}\s*(?:%\s*src=(.*))?$")
LINK, SUBMODULE = "120000", "160000"            # git tree modes
CHUNK = 1 << 20                                 # literal: bytes read at a time from git
ENV_READ = re.compile(r"""(?:Sys\.getenv\s*\(\s*|os\.environ(?:\.get)?\s*[\[(]\s*|os\.getenv\s*\(\s*)["']([A-Za-z_]\w*)["']""")
SHELL_VAR = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
SHELL_SET = re.compile(r"(?:^|[;&|]\s*|\bexport\s+|\blocal\s+|\bfor\s+|\bread\s+(?:-\w+\s+)*)([A-Za-z_][A-Za-z0-9_]*)(?:=|\s+in\b|\s*$)",
                       re.M)
STANDARD_ENV = {"HOME", "PATH", "USER", "LOGNAME", "PWD", "OLDPWD", "SHELL", "TMPDIR", "TMP", "TEMP", "LANG",
                "LANGUAGE", "TERM", "HOSTNAME", "R_HOME", "R_LIBS", "R_LIBS_USER", "R_LIBS_SITE", "R_PROFILE_USER",
                "PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV", "IFS", "RANDOM", "SECONDS",
                "LINENO", "BASH_SOURCE", "FUNCNAME", "PIPESTATUS", "BASH", "OSTYPE", "PPID", "UID", "EUID"}


# --- git, streamed --------------------------------------------------------------------------------------------------

def tree(repo: Path, paths: list[str] | None = None) -> dict[str, tuple[str, str, str, int]]:
    """HEAD's entries: path -> (mode, type, sha, size), all of them or those named (paths from the repo's root)."""
    cmd = ["git", "-C", str(repo), "ls-tree", "-z", "-l", "--full-tree", "HEAD"]
    cmd += (["--", *paths] if paths is not None else ["-r"])
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode:
        raise KitError(f"git ls-tree HEAD failed in {repo}: {proc.stderr.decode('utf-8', 'replace').strip()}")
    out = {}
    for rec in proc.stdout.split(b"\0"):
        if rec:
            meta, path = rec.split(b"\t", 1)
            mode, kind, sha, size = meta.decode().split()
            out[path.decode("utf-8", "surrogateescape")] = (mode, kind, sha, int(size) if size.isdigit() else 0)
    return out


class Blobs:
    """git cat-file --batch over one repo, as a context manager: objects streamed or read whole. On an error the
    git process is killed first, so a half-read object can't leave it blocked on a full pipe."""

    def __init__(self, repo: Path):
        self.proc = subprocess.Popen(["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE)

    def __enter__(self) -> Blobs:
        return self

    def __exit__(self, kind, *_) -> None:
        self.close(failed=kind is not None)

    def _header(self, sha: str) -> int:
        self.proc.stdin.write(sha.encode() + b"\n")
        self.proc.stdin.flush()
        head = self.proc.stdout.readline().split()
        if len(head) != 3:
            raise KitError(f"git cat-file can't read {sha}")
        return int(head[2])

    def stream(self, sha: str):
        """The object's bytes, a chunk at a time (all of them must be read)."""
        left = self._header(sha)
        while left:
            chunk = self.proc.stdout.read(min(left, CHUNK))
            if not chunk:
                raise KitError(f"git cat-file ended early reading {sha}")
            left -= len(chunk)
            yield chunk
        self.proc.stdout.read(1)

    def read(self, sha: str) -> bytes:
        return b"".join(self.stream(sha))

    def close(self, failed: bool = False) -> None:
        if failed and self.proc.poll() is None:
            self.proc.kill()
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
        self.proc.wait()


# --- the README's source ----------------------------------------------------------------------------------------

def write_readme(project: Path) -> str:
    """REPLICATION.md from the template when the project has none (never over a file or a link); what to do next."""
    path = project / SOURCE
    if path.is_symlink() and not path.exists():
        return f"{SOURCE} is a link to nothing: replace it with a file (the kit never writes through a link)"
    if path.exists() or path.is_symlink():
        return f"{SOURCE} exists: the kit left it as it is"
    text = TEMPLATE.read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8")
    fills = len(FILL.findall(text))
    return (f"wrote {SOURCE} from the kit's template: write its {fills} sections marked <!-- fill: ... --> (with the "
            "user), delete each marker, keep the five <!-- KIT: ... --> placeholders, then commit it")


def readme_source(ctx: release.Ctx, draft: bool) -> tuple[str | None, str, list[str]]:
    """REPLICATION.md as HEAD has it (the working copy, or the template, in a draft), where it came from, and what
    stands in the way of reading it."""
    path = ctx.project / SOURCE
    if draft:
        if path.is_symlink() and not path.exists():
            return (TEMPLATE.read_text(encoding="utf-8"), "the template",
                    [f"{SOURCE} is a link to nothing: replace it with a file"])
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace"), SOURCE, []
        return TEMPLATE.read_text(encoding="utf-8"), "the template", []
    entry = tree(ctx.project, [SOURCE]).get(SOURCE)
    if entry is None:
        return None, "", []
    if entry[0] == LINK:
        return None, "", [f"{SOURCE} is a link in the last commit: commit the file itself"]
    blobs = Blobs(ctx.project)
    try:
        text = blobs.read(entry[2]).decode("utf-8", errors="replace")
    finally:
        blobs.close()
    return text, SOURCE, []


def readme_problems(text: str, name: str = SOURCE, reader=None) -> list[str]:
    """A section still to fill, a KIT placeholder missing, repeated or unknown, and a reference a replicator can't
    look up (reader: a references.Reader)."""
    out = []
    for m in FILL.finditer(text):
        n = text.count("\n", 0, m.start()) + 1
        what = " ".join(m.group(0)[4:-3].split()).removeprefix("fill:").strip()
        out.append(f"{name}:{n}: a section still to fill ({what[:80]}{'...' if len(what) > 80 else ''}): write it "
                   "and delete the marker")
    found = Counter(m.group(1) for m in PLACEHOLDER.finditer(text))
    for part in KIT_PARTS:
        if found[part] == 0:
            out.append(f"{name}: the placeholder <!-- KIT: {part} --> is missing: put it back where the kit should "
                       "write that part")
        elif found[part] > 1:
            out.append(f"{name}: the placeholder <!-- KIT: {part} --> is there {found[part]} times: keep one")
    for n, line in enumerate(lines_of(text), 1):
        if reader is not None and (hits := reader.references(line)):
            out.append(f"{name}:{n}: \"{hits[0].text}\": a replicator can't look it up: take it out")
    for part in sorted(set(found) - set(KIT_PARTS)):
        out.append(f"{name}: <!-- KIT: {part} --> is no part the kit writes ({', '.join(KIT_PARTS)})")
    return out


# --- small helpers ----------------------------------------------------------------------------------------------

def cell(s: object) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ").strip()


def code(s: object) -> str:
    """A table cell in backticks (a value with a backtick in it gets double ones)."""
    s = cell(s)
    return f"`` {s} ``" if "`" in s else f"`{s}`"


def size(n: int) -> str:
    for unit, k in (("GB", 1 << 30), ("MB", 1 << 20), ("kB", 1 << 10)):
        if n >= k:
            return f"{n / k:.1f} {unit}"
    return f"{n} bytes"


def launcher(ctx: release.Ctx, script: str) -> list[str]:
    """How the package runs a script from its root: the run's own launchers."""
    if script.endswith((".R", ".r")):
        return ["Rscript", script]
    if script.endswith(".py"):
        return (["uv", "run", "--locked", "python"] if "uv.lock" in ctx.head else ["python"]) + [script]
    if script.endswith(".sh"):
        return ["bash", script]
    if PurePosixPath(script).name in ("Makefile", "makefile", "GNUmakefile"):
        return ["make", "-f", script]
    return [f"./{script}"]


def command(ctx: release.Ctx, script: str) -> list[str]:
    """The command that runs a run-all from the package root, with its run_all_args (split as a shell would)."""
    args = ctx.cfg.get("run_all_args", {}).get(script, "")
    try:
        words = shlex.split(args)
    except ValueError:
        words = args.split()
    return launcher(ctx, script) + words


def shown_command(cmd: list[str]) -> str:
    return shlex.join(cmd)


def first_line(text: str, pattern: re.Pattern) -> int | None:
    for n, line in enumerate(text.split("\n"), 1):
        if pattern.search(line):
            return n
    return None


def checks(ctx: release.Ctx) -> list[str]:
    """The input checks the run-alls run (their role "check" steps), in order."""
    if not ctx.starts:
        return []
    steps = pipeline.run_all_steps(ctx.project, ctx.texts, ctx.starts, ctx.library)
    return list(dict.fromkeys(s.path for s in steps if s.role == "check"))


def run_switches(ctx: release.Ctx) -> list[str]:
    """The environment variables the pipeline's files read (not the standard ones, nor a shell file's own)."""
    out = set()
    for ra in dict.fromkeys([*(ctx.starts or []), *ctx.run]):
        text = ctx.texts.get(ra) or ""
        out |= set(ENV_READ.findall(text))
        if not ra.endswith((".R", ".r", ".py")):
            code_only = "\n".join(pipeline._code(ra, line, True) for line in lines_of(text))
            own = set(SHELL_SET.findall(code_only))
            out |= {v for v in SHELL_VAR.findall(code_only) if v not in own}
    return sorted(v for v in out if v not in STANDARD_ENV and not v.startswith(("LC_", "BASH_", "XDG_")))


# --- the README's kit parts ---------------------------------------------------------------------------------------

def part_software(ctx: release.Ctx, read) -> str:
    """read: a packaged file's text, or None (from the plan, before anything is written)."""
    out = []
    langs = ctx.cfg["languages"]
    if "r" in langs:
        lock = read("renv.lock")
        if lock is not None:
            data = json.loads(lock)
            pkgs = data.get("Packages", {}) if isinstance(data, dict) else {}
            version = (data.get("R") or {}).get("Version", "unknown") if isinstance(data, dict) else "unknown"
            own = (ctx.cfg.get("packages") or {}).get("r")
            other = []
            for name, p in sorted(pkgs.items()):
                if not isinstance(p, dict) or name == own:
                    continue
                src, repo = p.get("Source", ""), p.get("Repository", "")
                if src == "Repository" and repo in CRAN:
                    continue
                if src == "GitHub":
                    where = f"GitHub {p.get('RemoteUsername', '?')}/{p.get('RemoteRepo', '?')}@" \
                            f"{str(p.get('RemoteSha', ''))[:7]}"
                else:
                    where = repo or src or "unknown source"
                other.append(f"{name} {p.get('Version', '')} ({where})")
            out.append(f"- **R {version}**, with {len(pkgs)} packages locked in `renv.lock`"
                       + (f"; not from CRAN: {', '.join(other)}" if other else "") + ".")
            out.append("  Restore them from the package root: `Rscript -e 'renv::restore()'`.")
        else:
            out.append("- **R**: the project has no committed `renv.lock`, so its packages aren't recorded.")
    if "python" in langs:
        version = (read(".python-version") or "").strip()
        lock = read("uv.lock")
        if lock is not None:
            data = tomllib.loads(lock)
            pkgs = [p for p in data.get("package", []) if isinstance(p, dict)
                    and not {"virtual", "editable"} & set((p.get("source") or {}).keys())]
            req = data.get("requires-python", "")
            v = version or req
            out.append(f"- **Python{' ' + v if v else ''}**, with {len(pkgs)} packages locked in `uv.lock`"
                       + (f" (requires-python {req})" if req and version else "") + ".")
            out.append("  Restore them from the package root: `uv sync --locked`.")
        else:
            out.append("- **Python**: the project has no committed `uv.lock`, so its packages aren't recorded.")
    return "\n".join(out) or "The code needs no language packages."


def tracked_data(ctx: release.Ctx) -> list[tuple[str, str]]:
    """(file, its first reader) for the tracked data files the pipeline reads (as the audit counts a read) and no
    code writes."""
    # a table's plain numbers are left out already; another file that a name of theirs matches is data
    written = [m for u in ctx.g.uses.values() for m in u.loose if m not in u.numbers]
    out = []
    for rel, (f, n) in release.pipeline_reads(ctx).items():
        if rel in ctx.head and not release.left_out(rel, ctx) and rel not in release.KIT_DATA and \
                not any(pipeline.same(m, rel) for m in written):
            out.append((rel, f"{f}:{n}"))
    return out


def part_inputs(ctx: release.Ctx, read) -> str:
    """The dataset list: what the code reads that the package doesn't hold (declared inputs), and does hold (tracked
    data, frozen results)."""
    rows = []
    for e in ctx.inputs:
        path = release.no_home(ctx.params.get(e["param"], "(not in analysis/params.yml)"))
        notes = f"{cell(e['why'])}; parameter {code(e['param'])}"
        if "files" in e:
            listing = f"analysis/inputs/{e['param']}.sha256"
            try:
                text = read(listing)
                count = None if text is None else len(check_inputs.parse_listing(text, listing))
            except check_inputs.InputsError:
                count = None
            what = f"{count} files" if count is not None else "the files"
            rows.append(f"| {code(path)} (a folder: {what} matching {code(e['files'])}) | {cell(e['made_by'])}; "
                        f"{cell(e['access'])} | {notes}; {size(int(e['bytes']))}; each file's SHA-256 in "
                        f"{code(listing)} | No |")
        else:
            rows.append(f"| {code(path)} | {cell(e['made_by'])}; {cell(e['access'])} | {notes}; "
                        f"{size(int(e['bytes']))}; SHA-256 {code(e['sha256'])} | No |")
    for rel, by in tracked_data(ctx):
        rows.append(f"| {code(rel)} | in this package | read by {code(by)} | Yes |")
    for e in frozen.load(ctx.project):
        maker = e["made_by"]
        gone = maker not in ctx.head or bool(release.left_out(maker, ctx))
        rows.append(f"| {code(e['path'])} | made by {code(maker)}" + (" (not in the package)" if gone else "")
                    + f" | a result kept from an earlier run: {cell(e['why'])} | Yes |")
    if not rows:
        return "The code starts from no data files."
    return "\n".join(["| Data file | Source | Notes | Provided |", "|---|---|---|---|", *rows])


def part_programs(ctx: release.Ctx) -> str:
    if not ctx.starts:
        return "The project has no run-all script."
    out, named = [], set()
    for ra in ctx.starts:
        out.append(f"- `{ra}` runs, in order:")
        steps = pipeline.run_all_steps(ctx.project, ctx.texts, [ra], ctx.library)
        if not steps:
            out.append("  (its steps aren't read by the kit)" if not ra.endswith(pipeline.CODE) else "  (no step)")
        for i, s in enumerate(steps, 1):
            what = {"check": " (checks the inputs)", "numbers": " (writes numbers.tex)"}.get(s.role, "")
            gone = s.path not in ctx.head or bool(release.left_out(s.path, ctx))   # cleared by release_ok:
            out.append(f"  {i}. `{s.path}`{what}" + (" (not in the package)" if gone else ""))
            named.add(s.path)
    lib = tuple(x.rstrip("/") + "/" for x in ctx.library)
    also = sorted(f for f in ctx.run if f not in named and f not in ctx.starts and f not in READER_FILES
                  and not f.startswith(lib) and ctx.g.cls.get(f) != "library" and not release.left_out(f, ctx))
    if also:
        out.append("- Also run by the run-all (called by the steps): " + ", ".join(f"`{f}`" for f in also) + ".")
    out.append("- The library, the functions the steps call: "
               + (", ".join(f"`{x}`" for x in ctx.library) if ctx.library else "none") + ".")
    if "analysis/params.yml" in ctx.head:
        out.append("- `analysis/params.yml`: every path and setting the code uses, each with a comment.")
    return "\n".join(out)


def part_instructions(ctx: release.Ctx, a: release.Audit) -> str:
    steps, langs = [], ctx.cfg["languages"]
    if ctx.inputs:
        names = ", ".join(f"`{e['param']}`" for e in ctx.inputs)
        steps.append(f"Obtain the data files the package doesn't provide (the *Dataset list*) and set each one's "
                     f"path in `analysis/params.yml` ({names}).")
    restore = [c for lang, c in (("r", "`Rscript -e 'renv::restore()'`"), ("python", "`uv sync --locked`"))
               if lang in langs]
    if restore:
        steps.append(f"Restore the packages, from the package root: {' and '.join(restore)}.")
    found = checks(ctx)
    if found:
        steps.append("Check the data files: " + " and ".join(f"`{shown_command(launcher(ctx, c))}`" for c in found)
                     + " (the run-all also runs the check first).")
    for ra in ctx.starts or []:
        steps.append(f"From the package root, run `{shown_command(command(ctx, ra))}`.")
    folders = sorted({str(PurePosixPath(r).parent) for r in a.results})
    if folders:
        steps.append("The results land in " + ", ".join(f"`{f}/`" for f in folders)
                     + f", including `{ctx.cfg['numbers_tex']}`, the numbers the paper's text cites.")
    return "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))


def label_of(ctx: release.Ctx, a: release.Audit, rel: str) -> str:
    """The \\label of a result: in its own file (a table that is its own float), else in the float around its include
    (for a body, around its wrapper's)."""
    if rel.endswith(".tex"):
        try:
            if (m := LABEL.search((ctx.project / rel).read_text(encoding="utf-8", errors="replace"))):
                return m.group(1)
        except OSError:
            pass
    doc = a.doc
    if doc is None:
        return ""
    todo, seen = list(a.included.get(rel, [])), set()
    while todo:
        f, n = todo.pop(0)
        if (f, n) in seen:
            continue
        seen.add((f, n))
        try:
            lines = Path(f).read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            continue
        start = None
        for i in range(min(n, len(lines)) - 1, -1, -1):
            if FLOAT_END.search(lines[i]) and i < n - 1:
                break
            if FLOAT.search(lines[i]):
                start = i
                break
        if start is not None:
            for line in lines[start:]:
                if (m := LABEL.search(line)):
                    return m.group(1)
                if FLOAT_END.search(line):
                    break
        todo += doc.included_at.get(Path(f), [])          # a wrapper: look where it is included
    return ""


def writer_at(ctx: release.Ctx, writer: str, rel: str) -> str:
    """The writer and the line where it names the result; for the commands file, which no script names, the line of its
    first call to write_plain_table() for a table in that folder."""
    if pipeline.is_commands_file(ctx.project / rel) and (at := pipeline.commands_writers(ctx.g, [writer], rel)):
        return f"{writer}:{at[0][1]}"
    stem = re.escape(PurePosixPath(rel).stem)
    users = [n for n, v in ctx.params.items() if pipeline.same(v.removeprefix("./"), rel)]
    pats = [re.compile(r"[\"'](?:[^\"'\n]*/)?" + stem + r"(?:\.\w+)?[\"']")] + \
        [re.compile(r"[\"']" + re.escape(u) + r"[\"']") for u in users]
    text = ctx.texts.get(writer, "")
    for pat in pats:
        if (n := first_line(text, pat)):
            return f"{writer}:{n}"
    return writer


def numbers_summary(text: str) -> tuple[int, list[str]]:
    macros = sum(1 for line in text.split("\n") if line.startswith("\\newcommand"))
    scripts = [line[len("% from "):] for line in text.split("\n") if line.startswith("% from ")]
    return macros, scripts


def part_outputs(ctx: release.Ctx, a: release.Audit, numbers_text: str | None) -> str:
    numbers_rel = PurePosixPath(ctx.cfg["numbers_tex"]).as_posix().removeprefix("./")
    rows = []
    for rel in a.results:
        if rel == numbers_rel:
            continue
        writers = ", ".join(f"`{writer_at(ctx, w, rel)}`" for w in a.writers.get(rel, []))
        label = label_of(ctx, a, rel)
        rows.append(f"| `{cell(rel)}` | {f'`{cell(label)}`' if label else ''} | {writers} |")
    for rel in a.kept:
        reason = ctx.ok.get(rel, "cleared in the manuscript (release-ok)")
        label = label_of(ctx, a, rel)
        rows.append(f"| `{cell(rel)}` | {f'`{cell(label)}`' if label else ''} | kept from an earlier run: "
                    f"{cell(reason)} |")
    out = []
    if rows:
        out += ["| File | Label in the paper | Written by |", "|---|---|---|", *rows]
    if numbers_text is not None:
        macros, scripts = numbers_summary(numbers_text)
        out += ["", f"`{numbers_rel}` holds the {macros} numbers the paper's text cites, written by "
                + (", ".join(f"`{s}`" for s in scripts) or "the numbers scripts")
                + "; `numbers_sources.md` lists each one with its value and the file it comes from."]
    return "\n".join(out).strip("\n") or "The paper includes no table or figure the code writes."


def numbers_sources(text: str) -> str:
    out = ["# The numbers the paper's text cites", "",
           "Each macro in numbers.tex, its value as the paper prints it, the file it was computed from, and the "
           "script that wrote it.", "", "| Macro | Value | Source | Script |", "|---|---|---|---|"]
    script = ""
    for line in text.split("\n"):
        if line.startswith("% from "):
            script = line[len("% from "):].strip()
        elif (m := MACRO.match(line)):
            src = (m.group(3) or "").strip()
            out.append(f"| {code(chr(92) + m.group(1))} | {code(m.group(2))} | {code(src) if src else '—'} | "
                       f"{code(script) if script else '—'} |")
    return "\n".join(out) + "\n"


def draft_line(line: str) -> str:
    """A line for a draft's list: no home folder path, no credential, and a KIT placeholder shown, not hidden as a
    comment."""
    line = release.no_home(line)
    for m in sorted([*release.secrets(line)], key=lambda m: -m.start()):
        line = line[:m.start()] + "(a credential's shape)" + line[m.end():]
    return PLACEHOLDER.sub(lambda m: f"`{m.group(0)}`", line)


def readme(ctx: release.Ctx, a: release.Audit, source: str, read, numbers_text: str | None,
           draft_lines: list[str]) -> str:
    parts = {"software": part_software(ctx, read), "inputs": part_inputs(ctx, read), "programs": part_programs(ctx),
             "instructions": part_instructions(ctx, a), "outputs": part_outputs(ctx, a, numbers_text)}
    text = KIT_NOTE.sub("", source)
    text = PLACEHOLDER.sub(lambda m: parts.get(m.group(1), ""), text)
    text = FILL.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip("\n") + "\n"
    if draft_lines:
        head = ["> **DRAFT: not a release.** `kit release.py build` lists what stands in the way:", ">"]
        head += [f"> - {draft_line(line)}" for line in draft_lines]
        text = "\n".join(head) + "\n\n" + text
    return text


# --- the package --------------------------------------------------------------------------------------------------

@dataclass
class Item:
    """A file the package will hold: a git blob, a working-copy file (a draft's result HEAD lacks), a link, or a text
    the kit writes."""
    rel: str
    repo: Path | None = None
    sha: str = ""
    mode: str = ""
    size: int = 0
    src: Path | None = None
    target: str | None = None
    data: bytes | None = None


def safe_rel(rel: str) -> str:
    """A path inside the package, or a KitError: never absolute, never above it."""
    norm = posixpath.normpath(rel.replace("\\", "/"))
    if norm.startswith("/") or norm == ".." or norm.startswith("../") or re.match(r"^[A-Za-z]:", norm):
        raise KitError(f"{rel} would be written outside the package")
    return norm


@dataclass
class Plan:
    items: list = field(default_factory=list)
    left: Counter = field(default_factory=Counter)
    notes: list = field(default_factory=list)

    def get(self, rel: str) -> Item | None:
        return next((i for i in self.items if i.rel == rel), None)

    def text(self, rel: str) -> str | None:
        """A planned file's text (read from git or the working copy), None when the package won't hold it."""
        item = self.get(rel)
        if item is None or item.target is not None:
            return None
        if item.data is not None:
            return item.data.decode("utf-8", errors="replace")
        if item.src is not None:
            return item.src.read_text(encoding="utf-8", errors="replace")
        with Blobs(item.repo) as blobs:
            return blobs.read(item.sha).decode("utf-8", errors="replace")


def out_problem(out: Path, ctx: release.Ctx) -> str | None:
    if out.exists() or out.is_symlink():
        return f"{out} exists: give a new folder"
    for end, what in ((".unused.txt", "unused files"), (".comments.txt", "changed comments")):
        listing = Path(str(out) + end)
        if listing.exists() or listing.is_symlink():
            return f"{listing} exists (the build writes its list of {what} there): move it, or give another folder"
    real = Path(os.path.realpath(out))
    for what, d in (("the code repo", ctx.project), ("the paper clone", ctx.paper)):
        if d is None:
            continue
        r = d.resolve()
        if real == r or r in real.parents:
            return f"{out} is inside {what}: give a folder outside the project"
    return None


def plan_code(ctx: release.Ctx, plan: Plan) -> None:
    """The code repo's files at HEAD, blob by blob (no export-subst or export-ignore), without what the rules leave
    out; a link is planned with its target, and checked once written."""
    links = {}
    for path, (mode, kind, sha, size_) in tree(ctx.project).items():
        rule = release.left_out(path, ctx)
        if rule:
            plan.left[rule] += 1
        elif kind != "blob" or mode == SUBMODULE:
            plan.left["a submodule (only its commit is in the repo)"] += 1
        elif mode == LINK:
            links[path] = sha
        else:
            plan.items.append(Item(safe_rel(path), ctx.project, sha, mode, size_))
    kept = {i.rel for i in plan.items}
    folders = {str(PurePosixPath(r).parent) for r in kept}
    with Blobs(ctx.project) as blobs:
        for path, sha in links.items():
            target = blobs.read(sha).decode("utf-8", errors="replace")
            to = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            inside = not target.startswith("/") and not to.startswith("../") and to != ".."
            if inside and (to in kept or to in folders):
                plan.items.append(Item(safe_rel(path), target=target))
            else:
                plan.left["a link to a file left out, or outside the package"] += 1


def plan_comments(ctx: release.Ctx, plan: Plan) -> tuple[list[str], dict[str, release_comments.FileRead]]:
    """Give each planned code and settings file the text without its brackets of references (release reader spec
    §3.5), after checking that the code is the same. What stays to fix in the last commit's files, as the audit says
    it, and the files that changed."""
    reader = release.reference_reader(ctx)
    found, items = {}, {i.rel: i for i in plan.items if i.target is None and i.repo == ctx.project
                        and own_path(i.rel, ctx.cfg) and release_comments.reads(i.rel, i.size)}
    with Blobs(ctx.project) as blobs:
        for rel, item in items.items():
            data = blobs.read(item.sha)
            if not release_comments.kits_own(rel, data):
                found[rel] = data, release_comments.read_file(rel, data, reader)
    for rel in release_comments.same_code(found):
        found[rel] = found[rel][0], release_comments.as_it_is(rel, found[rel][0], reader)
    changed = {rel: new for rel, (_, new) in found.items() if new.changed}
    for rel, new in changed.items():
        items[rel].data, items[rel].size = new.data, len(new.data)
    return release.comment_lines(ctx, {rel: new for rel, (_, new) in found.items()}), changed


def comment_list(changed: dict[str, release_comments.FileRead]) -> str:
    """Each comment line the package has in another form than the project, as it was and as it is."""
    return "\n".join(f"{release.shown_path(rel)}:{n}\n  was: {a.strip()}\n  is:  {b.strip()}\n"
                     for rel, new in sorted(changed.items()) for n, a, b in new.changed)


def run_order(ctx: release.Ctx) -> list[str]:
    """The packaged R, Python and shell files the paper runs: the run-alls' steps in order, what else they run, then
    the library."""
    lib = tuple(x.rstrip("/") + "/" for x in ctx.library)
    steps = [s.path for s in pipeline.run_all_steps(ctx.project, ctx.texts, ctx.starts or [], ctx.library)]
    rest = sorted(ctx.run, key=lambda f: (f.startswith(lib), f)) if lib else sorted(ctx.run)
    return [f for f in dict.fromkeys([*(ctx.starts or []), *steps, *rest])
            if f in ctx.head and f in ctx.run and not release.left_out(f, ctx)]


def settings_read(ctx: release.Ctx) -> list[str]:
    """The packaged YAML files that the paper's pipeline reads."""
    unused = release.aside(ctx)
    return sorted(f for f in ctx.head if f.lower().endswith((".yml", ".yaml")) and f not in unused
                  and not release.left_out(f, ctx))


def paper_entries(ctx: release.Ctx, a: release.Audit) -> tuple[dict, list[str]]:
    """The results and kept files inside the paper clone: rel -> its HEAD entry (or None), and lines for those
    that are links there."""
    if ctx.paper is None:
        return {}, []
    pref = PurePosixPath(ctx.cfg["paper_dir"]).as_posix().rstrip("/") + "/"
    rels = [r for r in a.results + a.kept if r.startswith(pref)]
    try:
        head = tree(ctx.paper, [r[len(pref):] for r in rels]) if rels else {}
    except KitError:
        head = {}
    entries, problems = {}, []
    for rel in rels:
        entry = head.get(rel[len(pref):])
        entries[rel] = entry
        if entry is not None and entry[0] == LINK:
            problems.append(f"{rel}: a link in the paper clone, not the file: commit the file itself there")
    return entries, problems


def plan_results(ctx: release.Ctx, entries: dict, plan: Plan) -> None:
    """The results and kept files from the paper clone's HEAD (a draft takes the working copy of one HEAD lacks)."""
    for rel, entry in entries.items():
        if entry is not None and entry[0] == LINK:
            plan.notes.append(f"{rel}: a link in the paper clone: left out")
        elif entry is not None:
            plan.items.append(Item(safe_rel(rel), ctx.paper, entry[2], entry[0], entry[3]))
        else:
            src = ctx.project / rel
            if src.is_file() and not src.is_symlink():
                plan.items.append(Item(safe_rel(rel), src=src))
                plan.notes.append(f"{rel}: not in the paper clone's HEAD: the working copy is packaged (a draft only)")
            else:
                plan.notes.append(f"{rel}: not in the paper clone's HEAD nor on disk: left out")


def scan_plan(plan: Plan, found: release.Found) -> None:
    """Every planned file, read from git (or the working copy) and scanned before anything is written."""
    by_repo: dict = {}
    for item in plan.items:
        release.scan_name(item.rel, found)
        if item.target is not None:
            continue
        if item.data is not None:
            release.scan_bytes(item.rel, item.data, found)
        elif item.src is not None:
            release.scan_file(item.rel, item.src, found)
        else:
            by_repo.setdefault(item.repo, []).append(item)
    for repo, items in by_repo.items():
        with Blobs(repo) as blobs:
            for item in items:
                if item.size > release.MAX_SCAN:
                    release.scan_stream(item.rel, blobs.stream(item.sha), found)
                else:
                    release.scan_bytes(item.rel, blobs.read(item.sha), found)


def under(pkg_real: str, path: str) -> bool:
    return path == pkg_real or path.startswith(pkg_real + os.sep)


def write_plan(plan: Plan, pkg: Path) -> None:
    """Write every planned file into pkg, refusing a destination that resolves outside it."""
    pkg_real = os.path.realpath(pkg)

    def dest_of(rel: str) -> Path:
        dest = pkg / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not under(pkg_real, os.path.realpath(dest.parent)) or dest.is_symlink() or dest.exists():
            raise KitError(f"{rel} would be written outside the package, or over another file")
        return dest

    by_repo: dict = {}
    for item in plan.items:
        if item.target is not None:
            continue
        if item.data is not None:
            dest = dest_of(item.rel)
            dest.write_bytes(item.data)
            if item.mode == "100755":
                dest.chmod(0o755 & ~current_umask())
        elif item.src is not None:
            shutil.copyfile(item.src, dest_of(item.rel))
        else:
            by_repo.setdefault(item.repo, []).append(item)
    for repo, items in by_repo.items():
        with Blobs(repo) as blobs:
            for item in items:
                dest = dest_of(item.rel)
                with open(dest, "wb") as fh:
                    for chunk in blobs.stream(item.sha):
                        fh.write(chunk)
                if item.mode == "100755":
                    dest.chmod(0o755 & ~current_umask())
    links = [i for i in plan.items if i.target is not None]
    for item in links:
        os.symlink(item.target, dest_of(item.rel))
    changed = True
    while changed:                                     # a link removed can break another that went through it
        changed = False
        for item in links:
            link = pkg / item.rel
            if not link.is_symlink():
                continue
            real = os.path.realpath(link)
            parent = os.path.realpath(link.parent)
            ancestor = real == parent or parent.startswith(real.rstrip(os.sep) + os.sep)
            if not under(pkg_real, real) or real == pkg_real or ancestor or not os.path.exists(link):
                link.unlink()
                plan.left["a link that leaves the package, loops, or points at a folder above it"] += 1
                changed = True


def current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def commit_of(repo: Path | None) -> str | None:
    if repo is None:
        return None
    proc = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def kit_version() -> str:
    try:
        return json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "unknown"


def release_json(ctx: release.Ctx, a: release.Audit, draft: bool = False, changed: dict | None = None) -> dict:
    return {
        "format": 1,
        "draft": draft,
        "kit": kit_version(),
        "built_from": {"code": commit_of(ctx.project), "paper": commit_of(ctx.paper)},
        "paper_dir": PurePosixPath(ctx.cfg["paper_dir"]).as_posix(),
        "numbers_tex": PurePosixPath(ctx.cfg["numbers_tex"]).as_posix().removeprefix("./"),
        "results": list(a.results),
        "kept": list(a.kept),
        "made_tracked": release.made_tracked(ctx),
        "input_checks": [{"script": c, "command": launcher(ctx, c)} for c in checks(ctx)],
        "run_alls": [{"script": ra, "args": ctx.cfg.get("run_all_args", {}).get(ra, ""),
                      "command": command(ctx, ra)} for ra in ctx.starts or []],
        "run_switches": run_switches(ctx),
        "scripts": run_order(ctx),
        "settings": settings_read(ctx),
        "references_left_out": {rel: new.brackets for rel, new in sorted((changed or {}).items())},
        "inputs": [{"param": e["param"], "files": e.get("files"), "sha256": e["sha256"], "bytes": int(e["bytes"])}
                   for e in ctx.inputs],
    }


def size_of(d: Path) -> tuple[int, int]:
    n = total = 0
    for root, _, files in os.walk(d):
        for f in files:
            p = Path(root) / f
            if not p.is_symlink():
                n += 1
                total += p.stat().st_size
    return n, total


def places(found: release.Found) -> list[str]:
    return [f"{release.shown_path(f)}{'' if n == 0 else f':{n}'}: {kind}" for f, n, kind in found.others]


def unscanned_line(found: release.Found) -> list[str]:
    if not found.unscanned:
        return []
    return [f"not scanned for leaks, the scan couldn't read them ({len(found.unscanned)}): "
            + ", ".join(f"{release.shown_path(r)} ({why})" for r, why in found.unscanned)]


def sweep(out: Path) -> list[str]:
    """Remove the folders an interrupted build left beside --out; their names."""
    gone = []
    if out.parent.is_dir():
        for d in sorted(out.parent.glob(f".{out.name}.building-*")):
            if d.is_dir() and not d.is_symlink():
                shutil.rmtree(d, ignore_errors=True)
                gone.append(d.name)
    return gone


def write_beside(out: Path, end: str, text: str) -> Path:
    """A new file beside the package, never over another one or through a link."""
    listing = Path(str(out) + end)
    fd = os.open(listing, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o666)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return listing


def build(project: Path, out: Path, draft: bool) -> int:
    out = Path(os.path.abspath(out))
    if out.exists() or out.is_symlink():
        print(f"release: ERROR: {out} exists: give a new folder")
        return 2
    handlers = {}
    for sig in (signal.SIGTERM, signal.SIGHUP):    # a kill runs the cleanup too
        try:
            handlers[sig] = signal.signal(sig, _stop)
        except (ValueError, OSError):              # not the main thread: leave the signal as it is
            pass
    try:
        return _build(project, out, draft)
    finally:
        for sig, h in handlers.items():
            signal.signal(sig, h)


def _stop(signum, _frame):
    raise SystemExit(128 + signum)


def _build(project: Path, out: Path, draft: bool) -> int:
    for name in sweep(out):
        print(f"release: removed {out.parent / name}, left by a build that was stopped")
    ctx, a = release.run_audit(project)
    if (bad := out_problem(out, ctx)):
        print(f"release: ERROR: {bad}")
        return 2
    if a.credentials:
        print("release: build refused: the package would hold a credential (even a draft can't); revoke it, since "
              "git history keeps it:")
        print("\n".join(f"  {release.shown_path(f)}{'' if n == 0 else f':{n}'}" for f, n in sorted(set(a.credentials))))
        return 1
    lines = [line for h in release.HEADINGS for line in a.lines.get(h, [])]
    source, where, readme_lines = readme_source(ctx, draft)
    if source is None and not readme_lines:
        path = ctx.project / SOURCE
        if path.is_symlink() and not path.exists():
            readme_lines.append(f"{SOURCE} is a link to nothing: replace it with a file (the kit never writes "
                                "through a link)")
        elif path.exists() or path.is_symlink():
            readme_lines.append(f"{SOURCE} isn't committed: commit it (the build reads it from HEAD)")
        else:
            write_readme(ctx.project)
            readme_lines.append(f"{SOURCE} was missing, so the kit wrote it from its template: write the sections "
                                "it marks to fill, then commit it")
    elif source is not None:
        readme_lines += readme_problems(source, "the template" if where == "the template" else SOURCE,
                                        release.reference_reader(ctx))
        if not draft and SOURCE in release.dirty(ctx.project):
            readme_lines.append(f"{SOURCE} has uncommitted changes: commit them (the build reads it from HEAD)")
    entries, link_lines = paper_entries(ctx, a)
    if (lines or readme_lines or link_lines) and not draft:
        print(release.render(a), end="")
        if readme_lines or link_lines:
            print("\n## The README and the results\n" + "\n".join(readme_lines + link_lines))
        print(f"\nrelease: build refused ({len(lines) + len(readme_lines) + len(link_lines)} to fix); --draft builds "
              "anyway")
        return 1
    plan = Plan()
    plan_code(ctx, plan)
    comment_lines, changed = plan_comments(ctx, plan)
    plan_results(ctx, entries, plan)
    if (more := [line for line in comment_lines if line not in lines]) and not draft:
        print("release: build refused: the last commit's files have references a replicator can't follow:")
        print("\n".join(f"  {line}" for line in more))
        return 1
    lines += more
    found = release.Found()
    scan_plan(plan, found)                             # nothing is written until the scan has passed
    numbers_rel = PurePosixPath(ctx.cfg["numbers_tex"]).as_posix().removeprefix("./")
    numbers_text = plan.text(numbers_rel)
    generated = {"release.json": json.dumps(release_json(ctx, a, draft, changed), indent=2) + "\n"}
    if numbers_text is not None:
        generated["numbers_sources.md"] = numbers_sources(numbers_text)
    made = {"README.md": readme(ctx, a, source, plan.text, numbers_text, []),
            "numbers_sources.md": generated.get("numbers_sources.md", "")}
    reader = release.reference_reader(ctx)
    named = (check_inputs.WHERE, frozen.FROZEN)   # their reasons are in the README, so said once
    known = " ".join([*readme_lines, *(line for line in lines if line.startswith(named))])
    late = [f"{name}: \"{r.text}\", from the text the kit writes it from (an input's or a frozen result's reason, a "
            "table's caption, a number's source): a replicator can't look it up: take it out there"
            for name, text in made.items() for r in dict.fromkeys(
                r for row in lines_of(text) for r in reader.numbers(row)) if f'"{r.text}"' not in known]
    if late and not draft:
        print("release: build refused: the package's own files would have references a replicator can't follow:")
        print("\n".join(f"  {line}" for line in dict.fromkeys(late)))
        return 1
    readme_lines += dict.fromkeys(late)
    todo = (lines + readme_lines + link_lines + places(found) + unscanned_line(found)) if draft else []
    for _ in range(3):                                 # the README, rescanned once its draft list is added
        generated["README.md"] = readme(ctx, a, source, plan.text, numbers_text,
                                        todo or (["nothing: this draft has no problem; build without --draft"]
                                                 if draft else []))
        gen_found = release.Found()
        for rel, text in generated.items():
            release.scan_bytes(rel, text.encode("utf-8"), gen_found)
        new = [line for line in places(gen_found) if line not in todo]
        if gen_found.creds or not draft or not new:
            break
        todo += new
    creds = sorted(set(found.creds + gen_found.creds))
    if creds:
        print("release: build refused: the package would hold a credential (even a draft can't); revoke it, since "
              "git history keeps it:")
        print("\n".join(f"  {release.shown_path(f)}{'' if n == 0 else f':{n}'}" for f, n in creds))
        return 1
    if (found.others or gen_found.others) and not draft:
        print("release: build refused: the package would hold these; take them out, leave the file out "
              "(release_exclude:), or clear the line with release-ok: <reason>:")
        print("\n".join(f"  {line}" for line in places(found) + places(gen_found)))
        return 1
    for rel, text in generated.items():
        plan.items.append(Item(rel, data=text.encode("utf-8")))
    out.parent.mkdir(parents=True, exist_ok=True)
    pkg = Path(tempfile.mkdtemp(prefix=f".{out.name}.building-", dir=out.parent))
    try:
        write_plan(plan, pkg)
        os.rename(pkg, out)
    except BaseException:
        shutil.rmtree(pkg, ignore_errors=True)
        raise
    os.chmod(out, 0o777 & ~current_umask())            # as a plain mkdir would leave it, not mkdtemp's 0700
    count, total = size_of(out)
    print(f"release: {'draft ' if draft else ''}package written to {out}: {count} files, {size(total)}")
    print(f"  README from {where or SOURCE}" + (f"; DRAFT, with {len(todo)} things to fix at its top" if draft else ""))
    if plan.left:
        print("  left out by rule: " + "; ".join(f"{rule} ({k})" for rule, k in sorted(plan.left.items())))
    for note in plan.notes:
        print(f"  {note}")
    if found.unscanned:
        print(f"  not scanned for leaks, the scan couldn't read them ({len(found.unscanned)}):")
        print("\n".join(f"    {release.shown_path(r)} ({why})" for r, why in found.unscanned))
    if changed:
        listing = write_beside(out, ".comments.txt", comment_list(changed))
        rows = sum(len(new.changed) for new in changed.values())
        print(f"  references left out of {rows} comment line{'s' if rows > 1 else ''} in {len(changed)} "
              f"file{'s' if len(changed) > 1 else ''}, each as it was and as it is in {listing}")
    unused = release.unused_files(ctx)
    if unused:
        listing = write_beside(out, ".unused.txt", "".join(f"{release.shown_path(f)}\n" for f in unused))
        print(f"  {len(unused)} kept files no pipeline file runs or reads (candidates for release_exclude:), listed "
              f"in {listing}")
    return 0
