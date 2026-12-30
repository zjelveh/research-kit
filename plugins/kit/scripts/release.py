#!/usr/bin/env python3
"""What stands in the way of a replication package (release spec §2).

  release.py audit [--project P]   every reason the project can't be released yet, one line each with its
                                   fix, under a heading per kind, then notes; "release: ready" when there is none
  release.py build --out DIR [--project P] [--draft]
                                   the replication package (release spec §3, §4; release_build.py): refused while
                                   the audit or REPLICATION.md has anything to fix, unless --draft
  release.py check PACKAGE [--project P] [--work DIR] [--link-inputs]
                                   the clean rerun (release spec §5; release_check.py): the package copied outside
                                   any repo, its results deleted, the packages restored, each run-all run, and
                                   numbers.tex and the tables compared with the paper's
  release.py read PACKAGE [--project P] [--model M] [--resume DIR] [--timeout MIN]
                                   the fresh reader (release reader spec §3.6; release_read.py): a second Claude,
                                   with only the package and the paper, lists each place it can't follow

Everything is read from text and git, nothing is run. A line about a credential names its file, line and kind,
never its value. A false line is cleared, with the user's approval, by ending its code line with
`# release-ok: <reason>` (`% release-ok:` in TeX), or for a file by `release_ok:` in .claude/research.yml.
Exit: 0 ready, 1 not ready, 2 error.
"""
from __future__ import annotations

import argparse
import bisect
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_inputs  # noqa: E402
import cleanup_read  # noqa: E402
import code_format  # noqa: E402
import frozen  # noqa: E402
import inputs  # noqa: E402
import kit_params  # noqa: E402
import pipeline  # noqa: E402
import references  # noqa: E402
import release_comments  # noqa: E402
import settings_check  # noqa: E402
from kit_params import is_label  # noqa: E402
from code_scan import ARCHIVE_DIRS, READER_FILES, git_names, library_folders, lines_of, own_path  # noqa: E402
from kitlib import PLUGIN_ROOT, KitError, find_project, load_config  # noqa: E402
from numbers_emit import HEADER as NUMBERS_HEADER  # noqa: E402
from pipeline import MARKUP, OK_LINE, TABLE_TEX, WRITER_HEADER  # noqa: E402

TREE, RUN_ALL, RESULTS, SETTINGS, DATA, CONTENTS, COMMENTS, ENV, READER, LEAKS = (
    "The tree", "The run-all", "The results", "The settings", "The data", "The package's contents", "The comments",
    "The environment", "The parameter reader", "Leaks")
HEADINGS = (TREE, RUN_ALL, RESULTS, SETTINGS, DATA, CONTENTS, COMMENTS, ENV, READER, LEAKS)
VANILLA = re.compile(r"--vanilla\b")
SHOWN = 8                                  # names listed in a grouped line before "and N more"
WORKING_TOP = (".claude", "slides")        # the kit's working material, at the top (release spec §3), any case
WORKING_ANY = references.FOLDERS            # docs, notes and state, at any depth
WORKING_FILES = ("claude.md", "agents.md")
REPLACED = ("readme.md", "replication.md")  # the package's README replaces them
CREDENTIAL_FILES = re.compile(r"(?i)^(?:\.renviron|\.netrc|\.pypirc|\.npmrc|\.envrc|id_rsa.*|id_ed25519.*|id_ecdsa.*|"
                              r".*\.pem|.*\.p12|.*\.pfx|.*\.key)$")   # standard credential files, left out by name
OK_COMMENT = re.compile(r"(?<![\w-])release-ok:\s*\S")      # in a parameter's comment line (params.yml)
ABSOLUTE = re.compile(r"(?:/(?!\.\.?/)[^/\s\"'$]+/|~/|[A-Za-z]:[\\/])")  # /seg/, ~/, C:\ (not "/", "~", "/../")
HOME = re.compile(r"(?<![\w.])(?:/[\w.-]+)*?/(?:home|Users)/[A-Za-z0-9._-]+(?:/|(?=[\"'\s)\]>,;`]|$))", re.M)
HOME_SHAPES = (HOME,                                         # a user's home, also under a mount, with or without /
               re.compile(r"(?i)\b[A-Z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/)[^\\/\"'\n]+(?:\\\\|\\|/)"),  # C:\Users\<u>\
               re.compile(r"\\/(?:home|Users)\\/[A-Za-z0-9._-]+\\/"))     # JSON-escaped
SECRET = re.compile(r"""(?i)(?:api_?key|access_key|secret|token|password|auth(?!or))[\w.-]*\\?["']?\s*"""
                    r"""(?:\(|=|:|<-)\s*\\?["']([A-Za-z0-9_+/=.-]{16,})\\?["']""")
VENDOR = re.compile(r"(?<![\w-])(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|olp_[A-Za-z0-9]{10,}|"
                    r"sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[a-z]-[A-Za-z0-9-]{10,}|"
                    r"hf_[A-Za-z0-9]{20,})|-----BEGIN [A-Z ]*PRIVATE KEY-----")
PATHLIKE = re.compile(r"/.*\.[A-Za-z0-9]{1,6}$")             # data/x.csv: a path, not a secret
EMAIL = re.compile(r"(?<![\w.%+-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[a-z]{2,6})(?![\w-])")
EMAIL_OK_FILES = ("renv.lock", "DESCRIPTION", "pyproject.toml", "README.md", "pkg/r/DESCRIPTION",
                  "pkg/python/pyproject.toml")       # at the root (and the kit's own package's): authors may be named
NOT_EMAIL = ("git", "noreply")                # an ssh remote (git@github.com), a commit trailer
LIB_CALL = re.compile(r"(?<![\w.])(?:library|require|requireNamespace|loadNamespace)\s*\(\s*[\"']?([A-Za-z][\w.]*)"
                      r"([^()]*)")
CHARACTER_ONLY = re.compile(r"character\.only\s*=\s*(?:TRUE|T)\b")   # library(p, character.only = TRUE): p is a variable
NAMESPACE = re.compile(r"(?<![\w.:])([A-Za-z][\w.]*):::?(?=[A-Za-z.`])")
BASE_R = {"base", "stats", "utils", "methods", "graphics", "grDevices", "datasets", "tools", "parallel", "compiler",
          "grid", "splines", "stats4", "tcltk"}
GIT_CALL = re.compile(r"""system2?\s*\(\s*["']git\b|["']git["']\s*[,\])]|(?:^|[;&|(`]\s*)git\s+[a-z]""")
ENV_FILES = ("renv.lock", ".Rprofile", "pyproject.toml", "uv.lock", ".python-version", ".gitignore", ".renvignore",
             ".Rbuildignore", "DESCRIPTION", "NAMESPACE", ".gitattributes")
KIT_DATA = ("analysis/params.yml", "analysis/inputs.yml", "analysis/frozen.yml")  # literal: the kit's own files
MAX_SCAN = 20 * 1024 * 1024                  # literal: bytes; a bigger file isn't scanned for leaks


@dataclass
class Audit:
    lines: dict = field(default_factory=lambda: defaultdict(list))   # heading -> [line]
    notes: list = field(default_factory=list)
    results: list = field(default_factory=list)   # project-relative paths of the paper's results
    kept: list = field(default_factory=list)      # paper files cleared by release-ok / release_ok:, kept as they are
    credentials: list = field(default_factory=list)   # (file, line) of each credential the package would hold
    writers: dict = field(default_factory=dict)   # result -> the pipeline files that write it
    included: dict = field(default_factory=dict)  # result or kept file -> [(including file, line)] in the manuscript
    doc: object = None                            # check_bib.manuscript's reading of the paper

    def count(self) -> int:
        return sum(len(v) for v in self.lines.values())


@dataclass
class Ctx:
    project: Path
    cfg: dict
    library: list
    head: set
    texts: dict
    params: dict                  # name -> value (strings, not labels)
    pipe: dict                    # name -> (value, line, comment)
    starts: list | None
    g: pipeline.Graph
    run: list                     # the pipeline files: run, not tests or archived
    frozen_paths: list
    inputs: list
    ok: dict                      # release_ok: path -> reason
    excluded: set                 # release_exclude: tracked files it matches
    baselines: set
    paper: Path | None
    numbers: dict                 # the tables' plain numbers in HEAD (plain_numbers): file -> a pipeline file writes it
    remade: set                   # those at the path where a pipeline file writes them now
    in_the_way: set               # HEAD's other CSVs at such a path, where write_plain_table() stops
    raw: dict = field(default_factory=dict)

    def lines(self, rel: str) -> list[str]:
        if rel not in self.raw:
            try:
                self.raw[rel] = lines_of((self.project / rel).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                self.raw[rel] = []
        return self.raw[rel]

    def cleared(self, rel: str, n: int) -> bool:
        """The line ends with # release-ok: <reason> (or % in TeX)."""
        ls = self.lines(rel)
        return 0 < n <= len(ls) and bool(OK_LINE.search(ls[n - 1]))


def home_hits(text: str, home: str | None = None) -> list:
    """Matches of a home folder path (the home and Users folders' <user>/, also under a mount prefix, and this
    user's home),
    skipping a URL's (a token holding ://)."""
    home = home if home is not None else str(Path.home()).rstrip("/") + "/"
    hits = [m for shape in HOME_SHAPES for m in shape.finditer(text)]
    hits += [*re.finditer(re.escape(home), text)] if home not in ("/", "//") else []
    out = []
    for m in hits:
        start = max(text.rfind(c, 0, m.start()) for c in " \t\n\"'(<[`") + 1
        token = text[start:m.end()]
        if "://" not in token or "file://" in token.lower():     # a web address isn't a home path; file:// is
            out.append(m)
    return out


def name_problem(rel: str) -> str | None:
    """'a credential' or 'an email address' when a file's name has that shape."""
    name = PurePosixPath(rel).name
    if VENDOR.search(name) or secrets(name):
        return "a credential"
    if "@" in name and EMAIL.search(name):
        return "an email address"
    return None


def shown_path(rel: str) -> str:
    """A path as the kit prints it: a name shaped like a credential or an email address is never printed."""
    kind = name_problem(rel)
    if kind is None:
        return rel
    folder = str(PurePosixPath(rel).parent)
    return f"{'' if folder == '.' else folder + '/'}(a file whose name looks like {kind})"


def no_home(line: str) -> str:
    """A line with every home folder path written ~/ (for what the kit itself prints into a package)."""
    for m in sorted(home_hits(line), key=lambda m: -m.start()):
        line = line[:m.start()] + "~/" + line[m.end():]
    return line


def is_dir(p: Path) -> bool:
    """Path.is_dir(), False for a name the system can't take (a parameter holding prose, too long for a path)."""
    try:
        return p.is_dir()
    except OSError:
        return False


def is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except OSError:
        return False


def secrets(text: str) -> list:
    """The credential matches in a text: a secret's shape whose value isn't a path (data/x.csv), or a vendor key."""
    return [m for m in SECRET.finditer(text) if not PATHLIKE.search(m.group(1))] + [*VENDOR.finditer(text)]


def shown(names: list[str]) -> str:
    more = len(names) - SHOWN
    return ", ".join(names[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def left_out(rel: str, ctx: Ctx) -> str | None:
    """The rule that leaves a tracked file out of the package (release spec §3), or None."""
    parts = rel.split("/")
    dirs, name = parts[:-1], parts[-1]
    if dirs and dirs[0].lower() in WORKING_TOP:
        return f"{dirs[0].lower()}/, the kit's working material"
    if rel in ctx.baselines:
        return "a lint baseline"
    for d in dirs:
        if d.lower() in WORKING_ANY:
            return f"{d.lower()}/, working material"
        if d.lower() in ARCHIVE_DIRS:
            return f"{d.lower()}/, an archive folder"
        if d.lower().startswith(("explore", "scratch")):
            return f"{d.lower()}/, an explore folder"
    if CREDENTIAL_FILES.match(name):
        return "a credential file (by its name)"
    if name.lower() in WORKING_FILES or name.lower().endswith((".env", ".bak")):
        return f"{name}, a working file"
    if rel.lower() in REPLACED:
        return f"{rel}, replaced by the package's README"
    if rel in ctx.excluded:
        return "release_exclude:"
    if rel in ctx.numbers:
        return (f"{PurePosixPath(rel).parent}/, the tables' plain numbers" if ctx.numbers[rel] else
                "plain numbers no pipeline file writes")
    return None


def release_excluded(project: Path, globs: list[str]) -> set[str]:
    if not globs:
        return set()
    with tempfile.NamedTemporaryFile("w", suffix=".exclude", delete=False, encoding="utf-8") as fh:
        fh.write("\n".join(globs) + "\n")
    try:
        return set(git_names(project, "ls-files", "-c", "-i", "--with-tree=HEAD", f"--exclude-from={fh.name}",
                             "-z"))                           # HEAD's files too, though the index dropped them
    finally:
        os.unlink(fh.name)


def plain_numbers(project: Path, params: dict[str, str], g: pipeline.Graph, run: list[str], head: set[str],
                  frozen_paths: list[str], paper: Path) -> tuple[dict[str, bool], set[str], set[str]]:
    """HEAD's files with a table's plain numbers (plain tables spec section 4), each with whether a pipeline file writes
    it; those at the path where a pipeline file writes them now; and the other CSVs at such a path. A CSV has plain
    numbers when it has the line of a plain table's columns, in any folder, since a script can override the setting.
    A pipeline file writes one with the name of a table it writes. One no pipeline file writes is named in a note.
    Every other CSV is an ordinary file, as is a frozen one."""
    csvs = {f for f in head if f.endswith(".csv")} - set(frozen_paths)
    if pipeline.NUMBERS_FOLDER not in params or not csvs:      # a project without the kit's plain_tables file
        return {}, set(), set()
    root = str(project.resolve())
    line = f"^{','.join(pipeline.NUMBERS_COLUMNS)}$"
    proc = subprocess.run(["git", "-C", str(project), "grep", "-l", "-z", "-e", line, "HEAD", "--", "*.csv"],
                          capture_output=True)
    if proc.returncode > 1:                             # 1: no file has the line
        raise KitError(f"git grep failed in {project}: {proc.stderr.decode('utf-8', 'replace').strip()}")
    found = {os.fsdecode(x).removeprefix("HEAD:") for x in proc.stdout.split(b"\0")} & csvs
    callers = {f for f, _ in pipeline.table_callers(g, run)}
    sure = {n for f in callers for n in g.uses[f].sure}
    now = {f for f in found if f in sure or any(fnmatch.fnmatchcase(f, n) for n in sure if "*" in n)}
    unknown = defaultdict(set)         # a script that writes a table whose path the text doesn't give -> its folder
    for f in callers:
        if "" in g.uses[f].tables and len(g.uses[f].folders) == 1:
            unknown[PurePosixPath(f).name] |= set(g.uses[f].folders)
    if unknown and found - now:        # the table's file names the script
        tables = [(project / f, f) for f in head if f.endswith(".tex")]
        tables += [(t, t.relative_to(paper).as_posix()) for t in paper.rglob("*.tex")]
        for t, rel in tables:
            if not ARCHIVE_DIRS & set(rel.lower().split("/")):
                now |= {pipeline.numbers_file(t.name, x, root) for x in unknown.get(table_script(t), ())} & found
    made = set(now)
    if params[pipeline.NUMBERS_FOLDER]:
        names = {PurePosixPath(t).stem for f in callers for t in g.uses[f].tables if t}
        made |= {f for f in found if PurePosixPath(f).stem in names}
    return {f: f in made for f in sorted(found)}, now, (csvs - found) & sure


def table_script(table: Path) -> str | None:
    """The script a table file's first line names."""
    try:
        with open(table, encoding="utf-8", errors="replace") as fh:
            m = WRITER_HEADER.match(fh.readline())
    except OSError:
        return None
    return m.group(1).strip() if m else None


def context(project: Path) -> Ctx:
    cfg = load_config(project)
    library = library_folders(project, cfg)
    head = set(git_names(project, "ls-tree", "-r", "-z", "--name-only", "HEAD"))
    names = [f for f in git_names(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
             if (project / f).is_file()]
    files = pipeline.code_files(names, cfg)
    texts = {f: (project / f).read_text(encoding="utf-8", errors="replace") for f in files}
    pipe = kit_params.load(project)[0]
    params = {n: v for n, (v, *_) in pipe.items() if isinstance(v, str) and not is_label(n)}
    starts = pipeline.run_alls(cfg, files, library)
    numbers = [pipeline.NUMBERS[lang] for lang in cfg["languages"]]
    g = pipeline.graph(texts, starts or [], library, params, numbers, str(project.resolve()))
    run = sorted(f for f in g.run if g.cls.get(f) not in ("test", "archive"))
    paper = project / cfg["paper_dir"]
    frozen_paths = [e["path"] for e in frozen.load(project)]
    return Ctx(project, cfg, library, head, texts, params, pipe, starts, g, run,
               frozen_paths, inputs.load(project)[0], cfg.get("release_ok", {}),
               release_excluded(project, cfg.get("release_exclude", [])),
               {v["baseline"] for v in cfg.get("lint", {}).values() if isinstance(v, dict) and "baseline" in v},
               paper if (paper / ".git").exists() else None,
               *plain_numbers(project, params, g, run, head, frozen_paths, paper))


# --- 1 and 3: the tree and the results ---------------------------------------------------------------------------

def dirty(repo: Path) -> list[str]:
    return git_names(repo, "diff", "--name-only", "-z", "HEAD")


def results(ctx: Ctx, out: Audit) -> None:
    if ctx.paper is None:
        out.lines[RESULTS].append("no paper clone: attach the paper (scaffold.py attach-paper), whose tables, "
                                  "figures and numbers.tex are the results the package reproduces")
        return
    found = pipeline.paper_results(ctx.project, ctx.cfg, ctx.paper, ctx.g, ctx.run, ctx.texts, ctx.params)
    doc = out.doc = found.doc
    for x in found.files:
        f, rel, at, by, why = x.path, x.rel, x.at, x.writers, x.note
        where = f" (included at {at[0][0]}:{at[0][1]})" if at else ""
        if rel is None:
            out.lines[RESULTS].append(f"{f}{where}: in the paper, but outside the project and the paper clone, so "
                                      "the package can't hold it: move it into the paper")
            continue
        if f.name == pipeline.COMMANDS_FILE and not x.commands and (
                over := pipeline.commands_writers(ctx.g, by, rel)):
            out.lines[RESULTS].append(f"{rel}{where}: not the kit's file, so {pipeline.TABLE_CALL}() ({over[0][0]}:"
                                      f"{over[0][1]}), which writes its own file of that name there, stops: rename "
                                      "this file, take \\tabnotes and \\starlegend out of it, and load both in the "
                                      "manuscript")
            continue
        if by and f.suffix == ".tex" and not x.kept and not x.commands:
            try:
                body = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                body = ""
            if not WRITER_HEADER.match(body) and not TABLE_TEX.search(body) and not MARKUP.search(body):
                out.lines[RESULTS].append(
                    f"{rel}{where}: a pipeline file names it ({by[0]}), but it holds no table or figure, so it is "
                    "probably part of the text: add it to lint.paper.globs in .claude/research.yml; if a script "
                    "does write it, give it the table writer's header, or clear it with release_ok: <reason>")
                continue
        if by:
            out.results.append(rel)
            out.writers[rel] = by
            out.included[rel] = doc.included_at.get(f, [])
            continue
        if x.kept:
            out.kept.append(rel)
            out.included[rel] = doc.included_at.get(f, [])
            continue
        prose = ""
        if f.suffix == ".tex" and not x.commands:
            try:
                prose = "" if TABLE_TEX.search(f.read_text(encoding="utf-8", errors="replace")) else (
                    "; or, if it is part of the text, add it to lint.paper.globs in .claude/research.yml so the kit "
                    "reads it as manuscript")
            except OSError:
                pass
        out.lines[RESULTS].append(f"{rel}{where}: in the paper, but no pipeline file writes it"
                                  + (f" ({why})" if why else "") + ": make it in the pipeline, or clear it with "
                                  "release_ok: as a result kept from an earlier run" + prose)
    for name, where, n, kept in found.unfollowed:
        if not kept:
            out.lines[RESULTS].append(f"{where}:{n}: {name}: {pipeline.UNFOLLOWED}")
    numbers_tex = (ctx.project / ctx.cfg["numbers_tex"]).resolve()
    if numbers_tex.is_file():
        out.results.append(PurePosixPath(ctx.cfg["numbers_tex"]).as_posix().removeprefix("./"))
        head = numbers_tex.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        if head != NUMBERS_HEADER:
            out.lines[RESULTS].append(f"{ctx.cfg['numbers_tex']} was written before kit 0.9, so the numbers scripts "
                                      "can't rewrite it on their own: run scaffold.py add-numbers, then numbers_build")


def settings(ctx: Ctx, out: Audit) -> None:
    """The settings and decisions that still wait for the user (decisions spec §3.4), and a note on the settings without
    a mark."""
    if not is_file(ctx.project / settings_check.DECISIONS):
        return
    found, log, lines = settings_check.now(ctx.project)
    w, params = settings_check.waiting(found, log, lines), settings_check.PARAMS
    out.lines[SETTINGS] += [f"{params}:{s.line}: {s.name} = {s.value!r} is proposed: show it to the user, then name "
                            "the decision that sets it" for s in w.proposed]
    out.lines[SETTINGS] += [f"{what} {why}: apply the change, then name the later decision" for what, why in w.to_apply]
    out.lines[SETTINGS] += [f"{settings_check.DECISIONS}: {number} leaves {i.what} open: ask the user whether it stays"
                            for number, i in w.open]
    out.lines[SETTINGS] += [f"{params}:{s.line}: {s.name} names {d}, which {settings_check.DECISIONS} doesn't have"
                            for s in found.values() for d in s.decisions if d not in log.entries]
    if bare := [s for s in found.values() if not s.marked]:
        out.notes.append(f"{len(bare)} of {len(found)} analysis settings name no decision and have no other mark; they "
                         "are from before the kit asked for one")


def tree(ctx: Ctx, out: Audit) -> None:
    changed = sorted(f for f in dirty(ctx.project) if not left_out(f, ctx))
    if changed:
        out.lines[TREE].append(f"uncommitted changes to {len(changed)} file{'s' if len(changed) > 1 else ''} the "
                               f"package would hold (it is HEAD): {shown(changed)}: commit them or set them aside")
    for e in ctx.inputs:
        listing = f"{inputs.LISTING_DIR.as_posix()}/{e['param']}.sha256"
        if "files" in e and listing not in ctx.head:
            out.lines[TREE].append(f"{listing}, the folder input {e['param']}'s listing, isn't committed: commit it "
                                   "(the check needs it)")
    untracked = [f for f in ctx.run if f not in ctx.head]
    if untracked:
        out.lines[TREE].append(f"{len(untracked)} file{'s' if len(untracked) > 1 else ''} the pipeline runs "
                               f"that HEAD doesn't have: {shown(untracked)}: commit them")
    if ctx.paper is None or not (out.results or out.kept):
        return
    pref = PurePosixPath(ctx.cfg["paper_dir"]).as_posix().rstrip("/") + "/"
    try:
        paper_head = set(git_names(ctx.paper, "ls-tree", "-r", "-z", "--name-only", "HEAD"))
        paper_dirty = set(dirty(ctx.paper))
    except KitError:
        out.lines[TREE].append("the paper clone has no commits: commit its results there")
        return
    inside = [r.removeprefix(pref) for r in out.results + out.kept if r.startswith(pref)]
    new = [pref + r for r in inside if r not in paper_head]
    changed = [pref + r for r in inside if r in paper_head and r in paper_dirty]
    if new:
        out.lines[TREE].append(f"{len(new)} result{'s' if len(new) > 1 else ''} not committed in the paper clone: "
                               f"{shown(new)}: commit them there")
    if changed:
        out.lines[TREE].append(f"{len(changed)} result{'s' if len(changed) > 1 else ''} with uncommitted changes in "
                               f"the paper clone: {shown(changed)}: commit them there")


# --- 2: the run-all -----------------------------------------------------------------------------------------------

def run_all(ctx: Ctx, out: Audit) -> None:
    for key, args in sorted(ctx.cfg.get("run_all_args", {}).items()):
        if key not in (ctx.starts or []):
            out.lines[RUN_ALL].append(f"run_all_args: {key} is no run-all of the project, so its arguments reach "
                                      "nothing: name a run-all (its path from the project root)")
        else:
            try:
                shlex.split(args)
            except ValueError as e:
                out.lines[RUN_ALL].append(f"run_all_args: {key}'s arguments can't be split as a shell would ({e}): "
                                          "fix the quotes")
    if ctx.starts is None:
        out.lines[RUN_ALL].append("no run-all script: write one (/kit:code, the run-all bullet), so one command "
                                  "rebuilds every result")
        return
    old_numbers = any("written before kit 0.9" in line for line in out.lines[RESULTS])
    for line in pipeline.run_all_rules(ctx.project, ctx.cfg, ctx.texts, ctx.starts, ctx.library,
                                       (ctx.project / inputs.MANIFEST).is_file()):
        if old_numbers and "can't run on its own" in line:
            continue                                    # the results' numbers.tex line has the same fix
        out.lines[RUN_ALL].append(line)
    if (ctx.project / "renv.lock").is_file():          # --vanilla skips .Rprofile, so renv never activates
        for rel in sorted(set(ctx.run) | set(ctx.starts)):
            for n, line in enumerate(ctx.lines(rel), 1):
                if VANILLA.search(pipeline._code(rel, line)) and not ctx.cleared(rel, n):
                    out.lines[RUN_ALL].append(
                        f"{rel}:{n}: Rscript --vanilla skips renv's activation (the project's .Rprofile), so this "
                        "step would fail in a clean environment (release.py check): drop --vanilla, or clear the "
                        "line with # release-ok: <reason>")


# --- 4: the data ------------------------------------------------------------------------------------------------

SYSTEM = ("/dev/", "/bin/", "/sbin/", "/usr/bin/", "/usr/sbin/", "/usr/lib/", "/usr/local/bin/", "/usr/local/lib/",
          "/opt/homebrew/bin/", "/opt/local/bin/")   # devices, and interpreters and system programs


def _is_absolute(s: str) -> bool:
    return bool(ABSOLUTE.match(s)) and not s.startswith(SYSTEM)


def _declared_inside(ctx: Ctx, v: str) -> list[str]:
    """The declared file inputs whose files lie inside this folder."""
    q = Path(v).expanduser()
    folder = (q if q.is_absolute() else ctx.project / q).resolve()
    out = []
    for e in ctx.inputs:
        value = ctx.params.get(e["param"])
        if "files" in e or not isinstance(value, str):
            continue
        f = Path(value).expanduser()
        if folder in (f if f.is_absolute() else ctx.project / f).resolve().parents:
            out.append(e["param"])
    return out


def path_fix(v: str, where: str, param: str | None = None, ctx: Ctx | None = None) -> str:
    """The fix for a path on this machine only, by what it names (where: how release-ok is given there)."""
    if v.endswith(("/", "\\")) or is_dir(Path(v).expanduser()):
        if param and ctx is not None and (inside := _declared_inside(ctx, v)):
            return (f"a folder holding declared inputs ({', '.join(inside)}): if the paper reads nothing else from "
                    f"it, clear this line with release-ok: <reason> {where}; otherwise declare what else it reads")
        if param:
            return (f"a folder: declare the files in it the paper reads: inputs.py add {param} --files '<pattern>' "
                    "(folder inputs: /kit:code)")
        return ("a folder: move the path into analysis/params.yml, then declare the files in it the paper reads "
                "(inputs.py add <param> --files '<pattern>')")
    if pipeline.DATA.search(v):
        return (f"declare it (inputs.py add {param})" if param else
                "move the path into analysis/params.yml and declare the file (inputs.py add <param>)") + \
            ", or make it a path inside the project"
    return (f"a program or file on this machine only: make the code find it (on the PATH, or from the project), "
            f"or clear it with release-ok: <reason> {where}")


def folder_groups(ctx: Ctx, templates: dict[str, list]) -> dict[str, list]:
    """Template reads by the folder parameter their statements name (through variables too): param ->
    [(name, [(file, line)])]. A folder parameter is one whose value is a folder add would take (not '' or '.',
    not one holding the project or analysis/); of several, the one whose files on disk the read names."""
    root = ctx.project.resolve()
    fdirs: dict[str, tuple] = {}
    for n, v in ctx.params.items():
        if v.strip() in ("", ".", "./"):
            continue
        q = Path(v).expanduser()
        d = (q if q.is_absolute() else ctx.project / q)
        if not is_dir(d):
            continue
        real = d.resolve()
        if real == root or real in root.parents or real == root / "analysis" or (root / "analysis") in real.parents:
            continue
        fdirs[n] = (n, v.removeprefix("./").rstrip("/"), check_inputs.walk(d)[0], [])
    by_line: dict[str, dict] = {}
    out: dict[str, list] = defaultdict(list)
    for name, at in templates.items():
        named = set()
        for f, n in at:
            if f not in by_line:
                by_line[f] = inputs._folder_params_by_line(ctx.g.stmts.get(f, []), set(fdirs))
            named |= by_line[f].get(n, set())
        if named:
            on_disk = sorted(p for p in named if inputs.read_hits(fdirs[p], name))
            out[(on_disk or sorted(named))[0]].append((name, at))
    return out


def data(ctx: Ctx, out: Audit, said: set) -> None:
    root = ctx.project.resolve()
    declared = {e["param"] for e in ctx.inputs}
    declared_values = [ctx.params[p] for p in declared if p in ctx.params]
    paper_pref = PurePosixPath(ctx.cfg["paper_dir"]).as_posix().rstrip("/") + "/"
    loose = {m for f in ctx.g.run if ctx.g.cls.get(f) != "archive" and f in ctx.g.uses for m in ctx.g.uses[f].loose}
    run = set(ctx.run)
    folders = inputs.folder_entries(ctx.project, ctx.inputs, ctx.params)
    in_folders = inputs.declared_by_folders(ctx.project, ctx.g, ctx.inputs, ctx.params)

    def held(name: str, reader: str) -> bool:
        if any(pipeline.same(name, m) for m in loose) or any(pipeline.same(name, z) for z in ctx.frozen_paths):
            return True
        if name in in_folders or (folders and inputs.declares(folders, name)):
            return True                                 # in a declared folder (folder inputs spec §3)
        if any(pipeline.same(name, v.removeprefix("./")) for v in declared_values if not _is_absolute(v)):
            return True
        if "*" in name:
            return any(fnmatch.fnmatchcase(h, name) or fnmatch.fnmatchcase(h, "*/" + name) for h in ctx.head)
        return pipeline.resolve(ctx.project, reader, name) in ctx.head or name in ctx.head

    def params_of(name: str) -> list[str]:
        return sorted(n for n, v in ctx.params.items()
                      if (d := pipeline.data_name(v, str(root))) and pipeline.same(d, name))

    found: dict[str, list] = {}
    for name, at in pipeline.readers_of(ctx.g).items():
        at = sorted((f, n) for f, n in at if f in run and not ctx.cleared(f, n))
        if not at or name.startswith(paper_pref) or name in ctx.ok or held(name, at[0][0]):
            continue
        if "*" not in name and not (ctx.project / pipeline.resolve(ctx.project, at[0][0], name)).is_file():
            continue                                    # not on this machine: made at run time, or not a file
        found[name] = at
    for f in ctx.run:                                   # a parameter whose value is a data file on disk, used
        text = ctx.texts.get(f, "")
        for p, v in ctx.params.items():
            if p in declared or _is_absolute(v) or v.startswith(paper_pref) or v.removeprefix("./") in ctx.ok \
                    or OK_COMMENT.search(ctx.pipe[p][2] or ""):
                continue
            name = pipeline.data_name(v, str(root))
            if not name or "*" in name or not is_file(ctx.project / v) or held(name, f):
                continue
            m = re.search(r"[\"']" + re.escape(p) + r"[\"']", text)
            if not m:
                continue
            n = text.count("\n", 0, m.start()) + 1
            if not ctx.cleared(f, n) and not any(pipeline.same(name, k) for k in found):
                found[name] = [(f, n)]
    groups = folder_groups(ctx, {name: at for name, at in found.items() if "*" in name})
    grouped = {name for items in groups.values() for name, _ in items}
    for param, items in sorted(groups.items()):        # templates in one folder: one line, one command
        base = ctx.params[param].removeprefix("./").rstrip("/")
        at = sorted(a for _, ats in items for a in ats)
        more = f" and {len(at) - 1} more" if len(at) > 1 else ""
        where = f"{base}/: read by {at[0][0]}:{at[0][1]}{more} through filename templates"
        entry = next((e for e in ctx.inputs if e["param"] == param and "files" in e), None)
        if entry is not None:                           # declared already: say what keeps the reads out
            fe = next((x for x in folders if x[0] == param), None)
            stray = sorted({s for name, _ in items for s in inputs.strays(fe, name)}) if fe else []
            if fe is None:
                why = (f"the folder input {param} is declared, but its folder isn't on this machine, so the kit "
                       "can't tell whether its patterns cover these reads")
            elif stray:
                one = len(stray) == 1
                why = (f"{len(stray)} file{'' if one else 's'} there {'matches' if one else 'match'} the reads but "
                       f"not {param}'s patterns ('{entry['files']}'): {shown(stray)}: remove "
                       f"{'it' if one else 'them'}, or widen the patterns (inputs.py add {param} --files '...')")
            else:
                why = f"no file there matches {', '.join(n for n, _ in items)}: widen {param}'s patterns, or check the folder"
            out.lines[DATA].append(f"{where}; {why}")
            continue
        pats = [name[len(base) + 1:] if name.startswith(base + "/") else name for name, _ in items]
        pats = list(dict.fromkeys(re.sub(r"\*+", "*", x) for x in sorted(pats)))   # %s%d gives **: one *
        out.lines[DATA].append(f"{where}; the package won't have the files: declare the folder: inputs.py add "
                               f"{param} --files '{' | '.join(pats)}'")
    for name, at in sorted(found.items()):
        if name in grouped:
            continue
        f, n = at[0]
        ps = params_of(name)
        how = (f"declare it (inputs.py add {ps[0]}) or track it" if ps else
               "move its path into analysis/params.yml, then declare it (inputs.py add <param>), or track it")
        if "*" in name:
            how = ("a filename template: move its folder into analysis/params.yml, then declare the folder "
                   "(inputs.py add <param> --files '<pattern>'), or track the files")
        more = f" and {len(at) - 1} more" if len(at) > 1 else ""
        out.lines[DATA].append(f"{name}: read by {f}:{n}{more}; the package won't have it: {how}")
    # absolute paths: in pipeline code, and in params.yml
    emitters_missing = {f"numbers_emit{s}" for s in (".R", ".py")
                        if not (ctx.project / "analysis" / "numbers" / f"numbers_emit{s}").is_file()}
    by_file: dict[str, list] = defaultdict(list)
    for f in ctx.run:
        if f not in ctx.texts:
            continue
        shell = not f.endswith((".R", ".r", ".py"))
        text = pipeline.without_docstrings(ctx.texts[f]) if f.endswith(".py") else ctx.texts[f]
        for n, line in enumerate(lines_of(text), 1):
            c = pipeline._code(f, line, shell)
            values = ([w.replace("'", "").replace('"', "") for w in
                       pipeline.SHELL_WORD.findall(pipeline.SHELL_SUBST.sub("$CMD", c))] if shell else
                      [q[1:-1] for q in pipeline.QUOTED.findall(c)])
            if secrets(line):
                continue                                # a credential: Leaks names it, by place only
            for s in values:
                if (_is_absolute(s) and s not in declared_values and PurePosixPath(s).name not in emitters_missing
                        and not ctx.cleared(f, n)):
                    by_file[f].append((n, s))
                    said.add((f, n))
    for f, hits in sorted(by_file.items()):
        n, s = hits[0]
        more = f" (and {len(hits) - 1} more in this file)" if len(hits) > 1 else ""
        out.lines[DATA].append(f"{f}:{n}: {s} is on this machine only{more}: "
                               + path_fix(s, "at the end of the line"))
    params_rel = PurePosixPath(kit_params.PIPELINE).as_posix()
    rows = ctx.lines(params_rel)
    for p, (v, n, comment) in sorted(ctx.pipe.items(), key=lambda kv: kv[1][1]):
        if OK_COMMENT.search(comment or ""):
            said.add((params_rel, n))                   # cleared in its comment line, which the format requires
            continue
        if not isinstance(v, str) or not _is_absolute(v) or p in declared:
            continue
        if secrets(rows[n - 1] if 0 < n <= len(rows) else v) or secrets(f'{p} = "{v}"'):
            continue                                    # a credential: Leaks names it, by place only
        out.lines[DATA].append(f"{params_rel}:{n}: {p} = {v} is on this machine only: "
                               + ("name a folder inside the project, or '' to write no plain numbers"
                                  if p == pipeline.NUMBERS_FOLDER else path_fix(v, "in its comment line", p, ctx)))
        said.add((params_rel, n))
    out.lines[DATA] += inputs.maker_problems(   # a declared input's maker (input makers spec): no line is cleared
        ctx.project, ctx.cfg, ctx.library, ctx.texts, ctx.inputs, ctx.params,
        ctx.starts, lambda: ctx.g)


# --- 5: the package's contents ------------------------------------------------------------------------------------

def contents(ctx: Ctx, out: Audit) -> None:
    globs = ctx.cfg.get("release_exclude", [])
    before: set = set()
    for i, glob in enumerate(globs):
        now = release_excluded(ctx.project, globs[:i + 1])   # what the lines so far leave out, as git reads them
        if glob.startswith("!"):
            if not glob.endswith("/") and not before - now:   # '!dir/**/' reopens folders for later lines
                out.lines[CONTENTS].append(
                    f"release_exclude: '{glob}' brings back nothing an earlier line leaves out: check its spelling "
                    "(and, for a non-ASCII name, its Unicode form); a file in a folder an earlier line leaves out "
                    "can't be brought back, so leave out the folder's contents (folder/**) instead")
        elif not release_excluded(ctx.project, [glob]):
            out.lines[CONTENTS].append(f"release_exclude: '{glob}' matches no file in the last commit, so it leaves "
                                       "nothing out: check its spelling (and, for a non-ASCII name, its Unicode form)")
        before = now
    for f in ctx.run:
        if f in ctx.head and (rule := left_out(f, ctx)) and not ok_file(ctx, f):
            out.lines[CONTENTS].append(f"{f}: run by the pipeline, but the package leaves it out ({rule}): move "
                                       "it out of there, or change release_exclude:")
    seen = set()
    for name, at in pipeline.readers_of(ctx.g).items():
        at = sorted((f, n) for f, n in at if not ctx.cleared(f, n))
        if not at:
            continue
        rel = pipeline.resolve(ctx.project, at[0][0], name)
        if rel in ctx.numbers:
            continue                                    # below
        if rel in ctx.head and rel not in seen and (rule := left_out(rel, ctx)) and not ok_file(ctx, rel, name):
            seen.add(rel)
            out.lines[CONTENTS].append(f"{rel}: read by {at[0][0]}:{at[0][1]}, but the package leaves it out "
                                       f"({rule}): move it, or change release_exclude:")
    for rel, (gap, f, n) in numbers_read(ctx).items():
        may, delete = ("may be ", "delete it if the script doesn't read it; otherwise ") if gap else ("", "")
        out.lines[CONTENTS].append(f"{rel}: {may}read by {f}:{n}, but the package leaves it out "
                                   f"({left_out(rel, ctx)}): {delete}read the table's results instead, or the plain "
                                   "numbers where a pipeline file writes them")
    for rel in sorted(ctx.in_the_way):
        out.lines[CONTENTS].append(f"{rel}: not a table's plain numbers, so {pipeline.TABLE_CALL}(), which writes them "
                                   f"there, stops: rename this file, or change {pipeline.NUMBERS_FOLDER} in "
                                   f"{kit_params.PIPELINE}")


def numbers_read(ctx: Ctx) -> dict[str, tuple[bool, str, int]]:
    """The plain numbers a pipeline file reads that no pipeline file writes at their path now -> the first read, as
    (by a path with a gap in their folder, such as a loop's; file; line). A read is by name or through a parameter."""
    left = [f for f in ctx.numbers if f not in ctx.remade and not ok_file(ctx, f)]
    if not left:
        return {}
    reads = [(name, f, n) for name, at in pipeline.readers_of(ctx.g).items() if name not in ctx.ok for f, n in at]
    for f in ctx.run:                                  # a name that is all gap ({name}.csv) is no data name
        reads += [(name, f, n) for n, c in ctx.g.stmts.get(f, ()) if pipeline.READ.search(c)
                  for s in pipeline.literals(c) if (name := pipeline.TEMPLATE.sub("*", s)).endswith("/*.csv")]
    reads += [(name, *at) for name, at in pipeline_reads(ctx).items() if name in left]
    found = defaultdict(list)
    for name, f, n in reads:
        if ctx.cleared(f, n):
            continue
        rel = pipeline.resolve(ctx.project, f, name)
        folder = posixpath.dirname(rel)
        for x in left:
            if x == rel:
                found[x].append((False, f, n))
            elif "*" in rel and "*" not in folder and folder == posixpath.dirname(x) and fnmatch.fnmatchcase(x, rel):
                found[x].append((True, f, n))
    return {x: min(found[x]) for x in sorted(found)}


def ok_file(ctx: Ctx, rel: str, name: str | None = None) -> bool:
    """release_ok: clears a file: by its path, by the name the code writes, or by a path that ends it (as a run-all
    names a step from its own folder)."""
    keys = {k.removeprefix("./") for k in ctx.ok}
    return name in ctx.ok or any(rel == k or rel.endswith("/" + k) for k in keys if k)


# --- the comments ---------------------------------------------------------------------------------------------------

def reference_reader(ctx: Ctx) -> references.Reader:
    """What counts as a reference in this project: the kit's and its own marks, and the tracked files the package
    leaves out."""
    return references.Reader(ctx.cfg.get("code", {}).get("reference_marks", []),
                             release_comments.only_left_out(ctx.head, lambda f: left_out(f, ctx) is not None))


def aside(ctx: Ctx) -> set[str]:
    """The packaged files that the paper's pipeline doesn't run or read, tests among them."""
    return {*unused_files(ctx), *(f for f in ctx.head if ctx.g.cls.get(f) == "test" or "/tests/" in f"/{f}")}


def comment_lines(ctx: Ctx, found: dict[str, release_comments.FileRead]) -> list[str]:
    """What to fix in the packaged files' comments and printed text (release reader spec §3.4)."""
    return release_comments.said({rel: f for rel, f in found.items() if not ok_file(ctx, rel)}, aside(ctx), shown_path)


def comments(ctx: Ctx, out: Audit) -> None:
    reader, found = reference_reader(ctx), {}
    for rel in sorted(ctx.head):
        path = ctx.project / rel
        if left_out(rel, ctx) or not own_path(rel, ctx.cfg) or not is_file(path) or path.is_symlink() \
                or not release_comments.reads(rel, path.stat().st_size):
            continue
        data = path.read_bytes()
        if not release_comments.kits_own(rel, data):
            found[rel] = data, release_comments.read_file(rel, data, reader)
    for rel in release_comments.same_code(found):
        found[rel] = found[rel][0], release_comments.as_it_is(rel, found[rel][0], reader)
    out.lines[COMMENTS] += comment_lines(ctx, {rel: f for rel, (_, f) in found.items()})
    for rel, reason in sorted(ctx.ok.items()):
        if hits := reader.references(str(reason)):
            out.lines[COMMENTS].append(f".claude/research.yml: the reason for {rel} under release_ok: has "
                                       f"\"{hits[0].text}\", and the package's README prints it: take it out")


# --- 6: the environment -------------------------------------------------------------------------------------------

def environment(ctx: Ctx, out: Audit) -> None:
    own_r = ctx.cfg.get("packages", {}).get("r")
    r_files = [f for f in ctx.run if f.endswith((".R", ".r"))]
    lock_path = ctx.project / "renv.lock"
    if r_files:
        if not lock_path.is_file():
            out.lines[ENV].append("no renv.lock, so a replicator can't install the R packages the pipeline uses: "
                                  "run renv::snapshot() (scaffold.py add-language r sets renv up)")
        else:
            try:
                lock = json.loads(lock_path.read_text(encoding="utf-8"))
            except ValueError as e:
                raise KitError(f"renv.lock is not JSON: {e}") from None
            pkgs = lock.get("Packages", {}) if isinstance(lock, dict) else None
            if not isinstance(pkgs, dict):
                raise KitError("renv.lock isn't what renv writes (an object with a Packages object): run "
                               "renv::snapshot()")
            loaded: dict[str, tuple] = {}
            for f in r_files:
                for n, line in enumerate(lines_of(ctx.texts[f]), 1):
                    c = pipeline._code(f, line)
                    names = [m.group(1) for m in LIB_CALL.finditer(c) if not CHARACTER_ONLY.search(m.group(2))]
                    for name in names + NAMESPACE.findall(pipeline.QUOTED.sub('""', c)):
                        if name not in loaded and not ctx.cleared(f, n):
                            loaded[name] = (f, n)
            for name, (f, n) in sorted(loaded.items()):
                if name not in pkgs and name not in BASE_R and name != own_r:
                    out.lines[ENV].append(f"{f}:{n}: R package {name} isn't in renv.lock: install it and run "
                                          "renv::snapshot()")
            for name, rec in sorted(pkgs.items()):
                src = rec.get("Source", "unknown") if isinstance(rec, dict) else "unknown"
                if src in ("Local", "unknown") and name != own_r:
                    out.lines[ENV].append(f"renv.lock: {name} comes from {src}, which a replicator can't install: "
                                          "install it from CRAN, GitHub or r-universe, then renv::snapshot()")
            remote = sorted(n for n, rec in pkgs.items() if isinstance(rec, dict) and
                            (rec.get("RemoteType") in ("github", "gitlab", "bitbucket") or
                             "r-universe" in str(rec.get("Repository", "")) + str(rec.get("RemoteRepos", ""))))
            if remote:
                out.notes.append(f"renv.lock: {len(remote)} package{'s' if len(remote) > 1 else ''} from GitHub or "
                                 f"r-universe ({shown(remote)}): their sources must stay online")
    py_files = [f for f in ctx.run if f.endswith(".py")]
    if not py_files:
        return
    ours = {part.removesuffix(".py") for f in ctx.texts if f.endswith(".py") for part in f.split("/")}
    ours |= set(ctx.cfg.get("packages", {}).values())
    third: dict[str, tuple] = {}
    for f in py_files:
        for n, c in ctx.g.stmts.get(f, []):
            if ctx.cleared(f, n):
                continue
            for name, _ in pipeline.py_imports(c):          # a relative import (.m) gives "", skipped
                mod = name.split(".")[0]
                if mod and mod not in sys.stdlib_module_names and mod not in ours and mod != "__future__":
                    third.setdefault(mod, (f, n))
    if not third:
        return
    locked = locked_python(ctx.project)
    if not locked:
        mods = sorted(third)
        f, n = third[mods[0]]
        out.lines[ENV].append(f"the pipeline imports {len(mods)} module{'s' if len(mods) > 1 else ''} from outside "
                              f"the standard library and the project ({shown(mods)}; first at {f}:{n}), but "
                              "uv.lock locks no package other than the project's own: add them (uv add <package>) "
                              "so the environment is locked")


def locked_python(project: Path) -> list[str]:
    """The packages uv.lock locks other than the project's own (source editable or virtual "."), or []."""
    path = project / "uv.lock"
    if not path.is_file():
        return []
    out = []
    for block in path.read_text(encoding="utf-8", errors="replace").split("[[package]]")[1:]:
        m = re.search(r'^name\s*=\s*"([^"]+)"', block, re.M)
        own = re.search(r'^source\s*=\s*\{\s*(?:editable|virtual)\s*=\s*"\."', block, re.M)
        if m and not own:
            out.append(m.group(1))
    return out


# --- 7: the parameter reader --------------------------------------------------------------------------------------

# The sha256 of the readers the kit copied before its copies took the project's layout, with \n line ends. The reader
# that followed changes only their layout and comments, so a project holding one of these is current.
SHIPPED_READERS = {"analysis/params.R": "5f9b3538acb725dc3c862f18d4fc754c18824061eb3f3870219681a9ddd9472f",
                   "analysis/params.py": "286f873721c0346e06ef66ffed4764225d32b8dd4bbc912b4b93aefc479a786e"}


def only_comments_differ(rel: str, old: bytes, new: bytes) -> bool:
    try:
        return cleanup_read.compare([(rel, old, new)])[0].status == "same"
    except KitError:                                   # no R on this machine: the copy counts as another one
        return False


def reader(ctx: Ctx, out: Audit) -> None:
    """A kit reader that isn't the kit's copy, laid out by the project's settings as add-params writes it (one that
    differs only in its comments is), nor one the kit shipped before that."""
    for rel, tmpl in (("analysis/params.R", "params.R"), ("analysis/params.py", "params.py")):
        path = ctx.project / rel
        if not path.is_file():
            continue
        text = path.read_bytes().replace(b"\r\n", b"\n")
        if b"research-kit" not in b"\n".join(text.split(b"\n")[:5]) \
                or hashlib.sha256(text).hexdigest() == SHIPPED_READERS[rel]:
            continue
        lang = code_format.language(rel)
        if code_format.has_settings(ctx.project, lang) and (p := code_format.problem(lang)) is not None:
            out.lines[READER].append(f"{rel}: not compared with the kit's copy, which takes the project's layout: "
                                     f"{p}; {code_format.SETUP}")
            continue
        try:
            kit = code_format.as_copied(ctx.project, rel, (PLUGIN_ROOT / "templates" / "params" / tmpl)
                                        .read_text(encoding="utf-8"))
        except KitError as e:
            out.lines[READER].append(f"{rel}: not compared with the kit's copy: {e}")
            continue
        if text != kit.encode("utf-8") and not only_comments_differ(rel, text, kit.encode("utf-8")):
            out.lines[READER].append(f"{rel} is an older kit copy (a package has no .claude/ to find the project "
                                     "by): run scaffold.py add-params to refresh it")


# --- 8: leaks -----------------------------------------------------------------------------------------------------

def packaged(ctx: Ctx, out: Audit) -> list[tuple[str, Path]]:
    """(shown path, file) for every file the package would hold: the code repo's, then the results."""
    files = [(f, ctx.project / f) for f in sorted(ctx.head) if not left_out(f, ctx)]
    return files + [(r, ctx.project / r) for r in out.results + out.kept]


@dataclass
class Found:
    """What a leak scan found: credentials [(file, line)], home paths and email addresses [(file, line, kind)], and
    the files it couldn't read [(file, why)]. A file inside an archive is <archive>!<member>; line 0 is the name."""
    creds: list = field(default_factory=list)
    others: list = field(default_factory=list)
    unscanned: list = field(default_factory=list)


ARCHIVE_CAP = MAX_SCAN                         # bytes read from one archive member
STREAM = 1 << 20                               # literal: bytes per chunk when a big text file is streamed


def scan_name(rel: str, found: Found) -> None:
    kind = name_problem(rel)
    if kind == "a credential":
        found.creds.append((rel, 0))
    elif kind:
        found.others.append((rel, 0, "an email address in its name"))


def scan_text(rel: str, text: str, found: Found, said: frozenset = frozenset(), line0: int = 0,
              home: str | None = None) -> None:
    """Credentials (always), home paths and emails (unless the line is cleared) in a text; line0: lines before it."""
    home = home if home is not None else str(Path.home()).rstrip("/") + "/"
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    lines = lines_of(text)

    def at(m) -> int:
        return bisect.bisect_right(starts, m.start())

    found.creds += sorted({(rel, line0 + at(m)) for m in secrets(text)})
    emails = ([] if rel in EMAIL_OK_FILES or "@" not in text else
              [m for m in EMAIL.finditer(text) if m.group(1).lower() not in NOT_EMAIL
               and not m.group(2).endswith("noreply.github.com")])
    for kind, hits in (("a home folder path", home_hits(text, home)), ("an email address", emails)):
        for n in sorted({at(m) for m in hits}):
            line = lines[n - 1] if 0 < n <= len(lines) else ""
            above = lines[n - 2] if rel == "analysis/params.yml" and 1 < n <= len(lines) + 1 else ""
            if not OK_LINE.search(line) and not OK_COMMENT.search(above) and (rel, line0 + n) not in said:
                found.others.append((rel, line0 + n, kind))


def scan_bytes(rel: str, data: bytes, found: Found, said: frozenset = frozenset()) -> None:
    """A file's bytes: text (UTF-8, or UTF-16 with its mark), the members of a .gz or .zip as text up to a cap; what
    can't be read as text is listed."""
    import gzip
    import io
    import zipfile
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        scan_text(rel, data.decode("utf-16", errors="replace"), found, said)
        return
    if rel.lower().endswith(".gz") and data[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
                inner = gz.read(ARCHIVE_CAP + 1)
        except (OSError, EOFError):
            found.unscanned.append((rel, "a .gz it couldn't open"))
            return
        member = rel[:-3]
        if len(inner) > ARCHIVE_CAP:
            found.unscanned.append((rel, f"over {ARCHIVE_CAP // (1 << 20)} MB unpacked (its start was scanned)"))
        scan_bytes(member + " (in " + PurePosixPath(rel).name + ")", inner[:ARCHIVE_CAP], found, said)
        return
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for info in z.infolist():
                    if info.is_dir():
                        continue
                    name = f"{rel}!{info.filename}"
                    scan_name(name, found)
                    with z.open(info) as fh:
                        inner = fh.read(ARCHIVE_CAP + 1)
                    if len(inner) > ARCHIVE_CAP:
                        found.unscanned.append((name, f"over {ARCHIVE_CAP // (1 << 20)} MB unpacked (its start was "
                                                      "scanned)"))
                    scan_bytes(name, inner[:ARCHIVE_CAP], found, said)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError):
            found.unscanned.append((rel, "a .zip it couldn't open (or an encrypted one)"))
        return
    if b"\0" in data[:8192]:
        found.unscanned.append((rel, "binary"))
        return
    scan_text(rel, data.decode("utf-8", errors="replace"), found, said)


def scan_stream(rel: str, chunks, found: Found, said: frozenset = frozenset()) -> None:
    """A file too big to hold: text scanned chunk by chunk (whole lines each time); a binary one is listed."""
    carry, line0, first = b"", 0, True
    for chunk in chunks:
        if first:
            first = False
            if b"\0" in chunk[:8192] or chunk[:2] in (b"\xff\xfe", b"\xfe\xff") or chunk[:2] == b"\x1f\x8b" or \
                    chunk[:4] == b"PK\x03\x04":
                found.unscanned.append((rel, f"binary or an archive, over {MAX_SCAN // (1 << 20)} MB"))
                for _ in chunks:                            # drain, so a git stream stays in step
                    pass
                return
        data = carry + chunk
        cut = data.rfind(b"\n")
        if cut < 0 and len(data) < 16 * STREAM:
            carry = data
            continue
        cut = cut if cut >= 0 else len(data) - 1
        text = data[:cut + 1].decode("utf-8", errors="replace")
        scan_text(rel, text, found, said, line0)
        line0 += text.count("\n")
        carry = data[cut + 1:]
    if carry:
        scan_text(rel, carry.decode("utf-8", errors="replace"), found, said, line0)


def file_chunks(path: Path):
    with open(path, "rb") as fh:
        while chunk := fh.read(STREAM):
            yield chunk


def scan_file(rel: str, path: Path, found: Found, said: frozenset = frozenset()) -> None:
    scan_name(rel, found)
    if path.stat().st_size > MAX_SCAN:
        scan_stream(rel, file_chunks(path), found, said)
    else:
        scan_bytes(rel, path.read_bytes(), found, said)


def leaks(ctx: Ctx, out: Audit, said: set) -> None:
    """said: (file, line) already reported as a path on this machine only, or cleared in a parameter's comment."""
    found = Found()
    for rel, path in packaged(ctx, out):
        try:
            if path.is_file():
                scan_file(rel, path, found, frozenset(said))
        except OSError:
            found.unscanned.append((rel, "unreadable"))
    by: dict[tuple, list] = defaultdict(list)          # (file, kind) -> [line]
    for rel, n in found.creds:
        by[(rel, "a credential (revoke it: git history keeps it)")].append(n)
    out.credentials += found.creds
    for rel, n, kind in found.others:
        by[(rel, kind)].append(n)
    for (rel, kind), ns in sorted(by.items()):
        ns = sorted(set(ns))
        more = f" (and {len(ns) - 1} more lines)" if len(ns) > 1 else ""
        fix = ("take it out of the files" if kind.startswith("a credential") else
               "take it out, leave the file out (release_exclude:), or clear it with # release-ok: <reason>")
        where = shown_path(rel) if ns[0] == 0 else f"{shown_path(rel)}:{ns[0]}"
        out.lines[LEAKS].append(f"{where}: {kind}{more}: {fix}")
    if found.unscanned:
        out.notes.append(f"not scanned for leaks ({len(found.unscanned)}): "
                         + shown([f"{shown_path(r)} ({why})" for r, why in found.unscanned]))


# --- the notes ----------------------------------------------------------------------------------------------------

def notes(ctx: Ctx, out: Audit) -> None:
    for f in ctx.run:
        if f not in ctx.texts:
            continue
        for n, line in enumerate(lines_of(ctx.texts[f]), 1):
            c = pipeline._code(f, line, not f.endswith((".R", ".r", ".py")))
            if GIT_CALL.search(c):
                out.notes.append(f"{f}:{n} calls git: a package has no history, so the call gets nothing there")
                break
    unused = defaultdict(int)
    for f in unused_files(ctx):
        parts = f.split("/")
        unused["/".join(parts[:2]) + "/" if len(parts) > 2 else parts[0] + ("/" if len(parts) > 1 else "")] += 1
    if unused:
        items = [f"{t} ({k} files)" if t.endswith("/") else t for t, k in sorted(unused.items())]
        out.notes.append(f"kept, but no pipeline file runs or reads them (add working material to "
                         f"release_exclude:): {shown(items)}")
    read = numbers_read(ctx)
    if unmade := [f for f, made in ctx.numbers.items() if not made and f not in read]:
        out.notes.append(f"plain numbers no pipeline file writes with {pipeline.TABLE_CALL}(), left out of the package: "
                         f"{shown(unmade)}: delete the file, or have the run-all run the script that writes the table")
    made = made_tracked(ctx)
    if made:
        out.notes.append(f"{len(made)} tracked file{'s' if len(made) > 1 else ''} the pipeline makes, which the "
                         f"rerun will delete first: {shown(made)}")


def unused_files(ctx: Ctx) -> list[str]:
    """The files the package would keep that no pipeline file runs or reads (not the environment files, LICENSE,
    tests, the library or the kit's own), at any depth."""
    used = set(ctx.g.run) | kit_files_used(ctx)
    for name, at in pipeline.readers_of(ctx.g).items():
        used.add(pipeline.resolve(ctx.project, at[0][0], name))
    for f in ctx.run:                       # a .tex file given to a library function that writes a table may be read
        u = ctx.g.uses.get(f, pipeline.Uses())
        used |= {pipeline.resolve(ctx.project, f, name) for name in u.tables if name and name not in u.writes}
    for v in ctx.params.values():
        used.add(v.removeprefix("./"))
    lib = tuple(x.rstrip("/") + "/" for x in ctx.library)
    out = []
    for f in sorted(ctx.head):
        if f in used or left_out(f, ctx) or f in KIT_DATA or f.startswith(lib) or \
                f.startswith(("renv/", "pkg/", inputs.LISTING_DIR.as_posix() + "/")):
            continue
        name = PurePosixPath(f).name
        if name in ENV_FILES or name.upper().startswith(("LICENSE", "LICENCE")) or \
                ctx.g.cls.get(f) == "test" or "/tests/" in f"/{f}" or f.startswith(("tests/", "test/")):
            continue
        out.append(f)
    return out


def pipeline_reads(ctx: Ctx) -> dict[str, tuple[str, int]]:
    """The project files the pipeline reads, as the audit counts a read: a read call, or a pipeline file using a
    parameter whose value is an existing file outside the paper clone; file -> (first reader, line)."""
    paper_pref = PurePosixPath(ctx.cfg["paper_dir"]).as_posix().rstrip("/") + "/"
    run = set(ctx.run)
    out: dict[str, tuple[str, int]] = {}
    for name, at in pipeline.readers_of(ctx.g).items():
        at = sorted((f, n) for f, n in at if f in run)
        if at and "*" not in name:
            out.setdefault(pipeline.resolve(ctx.project, at[0][0], name), at[0])
    for f in ctx.run:
        text = ctx.texts.get(f, "")
        for p, v in ctx.params.items():
            rel = v.removeprefix("./")
            if _is_absolute(v) or rel.startswith(paper_pref) or not pipeline.DATA.search(rel) or \
                    not is_file(ctx.project / rel):
                continue
            if (m := re.search(r"[\"']" + re.escape(p) + r"[\"']", text)):
                out.setdefault(rel, (f, text.count("\n", 0, m.start()) + 1))
    return dict(sorted(out.items()))


def made_tracked(ctx: Ctx) -> list[str]:
    """The tracked data files the pipeline writes (strict writes only), which the rerun deletes first."""
    strict = {m for f in ctx.run if f in ctx.g.uses for m in ctx.g.uses[f].writes if m not in ctx.g.uses[f].sure}
    return sorted(f for f in ctx.head if pipeline.DATA.search(f) and not left_out(f, ctx)      # plain numbers are left out
                  and any(pipeline.same(m, f) for m in strict))


PARAM_CALL = re.compile(r"(?<![\w.])param(?:_path)?\(")


def kit_files_used(ctx: Ctx) -> set[str]:
    """The kit's files in the project that the pipeline loads by path (importlib, source of a built path): each
    language's emitter when its numbers script runs, its parameter reader when its code calls param(), and the
    input checks when a run-all runs one."""
    out = set()
    for lang, ext in (("r", ".R"), ("python", ".py")):
        if pipeline.NUMBERS[lang] in ctx.g.run:
            out.add(f"analysis/numbers/numbers_emit{ext}")
        if any(f.endswith(ext) and PARAM_CALL.search(ctx.texts.get(f, "")) for f in ctx.run):
            out.add(f"analysis/params{ext}")
    if ctx.starts:
        steps = pipeline.run_all_steps(ctx.project, ctx.texts, ctx.starts, ctx.library)
        out |= {s.path for s in steps if s.role == "check"}
        if any(s.role == "check" for s in steps):
            out |= {f for f in READER_FILES if PurePosixPath(f).name in pipeline.CHECKS}
    return out


def audit(project: Path) -> Audit:
    return run_audit(project)[1]


def run_audit(project: Path) -> tuple[Ctx, Audit]:
    """The audit, with the context it read (the build uses both)."""
    ctx = context(project)
    out, said = Audit(), set()
    results(ctx, out)
    settings(ctx, out)
    tree(ctx, out)
    run_all(ctx, out)
    data(ctx, out, said)
    contents(ctx, out)
    comments(ctx, out)
    environment(ctx, out)
    reader(ctx, out)
    leaks(ctx, out, said)
    notes(ctx, out)
    return ctx, out


def render(a: Audit) -> str:
    lines = []
    for h in HEADINGS:
        if a.lines.get(h):
            lines += [f"## {h}", *a.lines[h], ""]
    head = "release: ready" if not a.count() else f"release: {a.count()} to fix before a release"
    out = [head, ""] + lines
    if a.notes:
        out += ["## Notes", *a.notes]
    return "\n".join(out).rstrip("\n") + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit", help="what stands in the way of a release")
    a.add_argument("--project", type=Path, default=Path.cwd())
    a.add_argument("--write-readme", action="store_true",
                   help="write REPLICATION.md from the kit's template when the project has none (never overwrites)")
    b = sub.add_parser("build", help="write the replication package")
    b.add_argument("--out", type=Path, required=True, help="a new folder outside the project")
    b.add_argument("--project", type=Path, default=Path.cwd())
    b.add_argument("--draft", action="store_true", help="build anyway, listing what to fix at the README's top")
    c = sub.add_parser("check", help="rerun the package in a clean copy and compare its results with the paper's")
    c.add_argument("package", type=Path, help="a package written by release.py build")
    c.add_argument("--project", type=Path, default=Path.cwd(), help="the project it was built from")
    c.add_argument("--work", type=Path, help="a new folder outside any git repo (default: beside the package)")
    c.add_argument("--link-inputs", action="store_true",
                   help="link the declared inputs file by file instead of copying them (for inputs too big to copy)")
    d = sub.add_parser("read", help="have a second Claude, with only the package and the paper, list what it can't "
                                    "follow in the code")
    d.add_argument("package", type=Path, help="a package written by release.py build, a draft too")
    d.add_argument("--project", type=Path, default=Path.cwd(), help="the project it was built from")
    d.add_argument("--model", help="the reader's model (default: claude's own)")
    d.add_argument("--resume", type=Path, help="go on with a run that stopped: its folder in notes/reviews/")
    d.add_argument("--timeout", type=float, default=60.0, help="minutes for each group of scripts (default 60)")
    args = ap.parse_args(argv)
    try:
        project = find_project(Path(os.path.abspath(args.project)))
        if args.cmd == "build":
            import release_build
            return release_build.build(project, args.out, args.draft)
        if args.cmd == "check":
            import release_check
            return release_check.check(args.package, project, args.work, args.link_inputs)
        if args.cmd == "read":
            import release_read
            return release_read.read(args.package, project, args.model, args.resume, args.timeout)
        if args.write_readme:
            import release_build
            print(release_build.write_readme(project))
        report = audit(project)
    except (KitError, OSError) as e:
        print(f"release: ERROR: {e}", file=sys.stderr)
        return 2
    except (ValueError, TypeError, AttributeError, KeyError) as e:   # a file of an unexpected shape
        print(f"release: ERROR: a project file isn't in the shape the kit expects ({type(e).__name__}: {e})",
              file=sys.stderr)
        return 2
    print(render(report), end="")
    return 0 if not report.count() else 1


if __name__ == "__main__":
    sys.exit(main())
