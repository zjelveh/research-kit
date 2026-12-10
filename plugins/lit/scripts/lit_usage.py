"""`lit usage` (lit usage spec §5, §6, §7): time and tokens per skill run, read from Claude Code's session files.

Session files are in the `projects` folder of Claude Code's config folder (spec §3); LIT_CLAUDE_PROJECTS overrides it,
for tests. Each project folder holds `<session>.jsonl` and `<session>/subagents/...` agent files. A scan reads the
folders in scope through a cache: one JSON file per session file in lit's cache folder, holding lit_sessions'
summary (numbers, ids and times, no text), keyed by the file's size and modification time (and its meta.json's, for
an agent). An entry whose session file is gone is kept and still counted; one from an older format is kept and not
counted. Runs come from lit_runs, one session at a time, then merged across copies. lit usage never writes in Claude
Code's folder, opens no run and takes no lock; `--run` only reads the run's plan.md and commands.jsonl."""
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_paths  # noqa: E402
import lit_runs  # noqa: E402
import lit_sessions  # noqa: E402
import lit_store  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_views import counted, duration, tokens  # noqa: E402

HEAD = re.compile(rb'^\{"format":(-?\d+),"path":("(?:[^"\\]|\\.)*")')   # an entry's first keys, read without the rest


def projects_dir() -> Path:
    for var in ("LIT_CLAUDE_PROJECTS",):
        if os.environ.get(var):
            return Path(os.environ[var]).expanduser()
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        return Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / "projects"
    return Path.home() / ".claude" / "projects"


def norm(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", text)


def project_root(folder: Path) -> Path:
    folder = folder.resolve()
    for p in (folder, *folder.parents):
        if (p / ".git").exists():
            return p
    return folder


def folder_matches(name: str, root: Path) -> bool:
    """Whether a project folder may hold the root's sessions (spec §5): its normalized name is the root's normalized
    path, starts with it and `-` (a folder below, or a hash appended), or is the start of it followed by `-` (a
    folder above: a session started there can work in the root). The cwd check decides per run."""
    n, r = norm(name), norm(str(root))
    return n == r or n.startswith(r + "-") or r.startswith(n + "-")


def inside(cwd: str, root: Path) -> bool:
    try:
        return Path(cwd).resolve().is_relative_to(root)
    except (OSError, ValueError, RuntimeError, TypeError):     # RuntimeError: a symlink loop on 3.11; TypeError: no cwd
        return False


def scope_root(all_projects: bool, project: Path | None) -> Path | None:
    """The project the report covers (spec §5): None for --all, else the git root of --project's folder or of the
    current folder (the folder itself when there's no git root)."""
    if all_projects:
        return None
    return project_root(Path.cwd() if project is None else Path(project))


def midnight(day: date | None) -> datetime | None:
    """The start of a local date, timezone-aware (--since)."""
    return None if day is None else datetime(day.year, day.month, day.day).astimezone()


def when(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


# -- files ----------------------------------------------------------------------------------------------------------

def project_folders(root: Path | None) -> list[Path]:
    """The project folders in scope: every one for --all (root None), else those whose name matches the root."""
    found = projects_dir()
    return sorted(p for p in found.iterdir() if p.is_dir() and (root is None or folder_matches(p.name, root)))


def main_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.jsonl"))


def agent_files(main: Path) -> list[Path]:
    """A session's agent files: `<session>/subagents/agent-*.jsonl` and its workflows' agents."""
    sub = main.parent / main.stem / "subagents"
    return sorted([*sub.glob("agent-*.jsonl"), *sub.glob("workflows/*/agent-*.jsonl")])


def where(path: Path, projects: Path) -> tuple[str, str] | None:
    """(project folder name, session id) of a main or agent file under the projects folder, else None."""
    try:
        parts = path.relative_to(projects).parts
    except ValueError:
        return None
    if len(parts) == 2 and parts[1].endswith(".jsonl"):
        return parts[0], parts[1][:-len(".jsonl")]
    if len(parts) >= 4 and parts[2] == "subagents":
        return parts[0], parts[1]
    return None


# -- the cache (spec §6) --------------------------------------------------------------------------------------------

def cache_name(path: Path) -> str:
    return hashlib.sha256(str(path).encode("utf-8", "surrogateescape")).hexdigest()[:32] + ".json"


def _meta_stat(path: Path) -> list | None:
    try:
        st = path.with_name(path.stem + ".meta.json").stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


class Cache:
    """`<lit cache dir>/usage/`: one entry per session file, {format, path, gone, size, mtime_ns, meta, summary}.
    An entry is reused when its format, size and modification time (and, for an agent, its meta.json's) match;
    otherwise the file is read again and the entry replaced. A folder that can't be written gives one warning and
    the report still prints."""

    def __init__(self, folder: Path | None = None):
        self.folder = lit_paths.cache_dir() / "usage" if folder is None else folder
        self.used: set[str] = set()       # entries of the files scanned this time
        self.warned = False

    def _read(self, name: str) -> dict | None:
        try:
            entry = json.loads((self.folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return entry if isinstance(entry, dict) else None

    def _head(self, name: str) -> tuple | None:
        """(format, path) from an entry's first bytes; the whole entry when they don't match the pattern."""
        try:
            with open(self.folder / name, "rb") as f:
                found = HEAD.match(f.read(4096))
            if found:
                return int(found.group(1)), json.loads(found.group(2))
        except (OSError, ValueError):
            return None
        entry = self._read(name)
        if entry is None or not isinstance(entry.get("path"), str):
            return None
        return entry.get("format"), entry["path"]

    def _write(self, name: str, entry: dict) -> None:
        try:
            lit_store.atomic(self.folder / name, json.dumps(entry, separators=(",", ":")) + "\n")
        except OSError as e:
            if not self.warned:
                self.warned = True
                print(f"lit: warning: lit usage's cache can't be written ({type(e).__name__}); the report is "
                      "complete, and its files are read again next time", file=sys.stderr)

    def summary(self, path: Path, kind: str) -> dict:
        """A session file's summary, from its entry or read again. Raises when the file can't be read."""
        st = path.stat()                  # before the read: a file that grows meanwhile is read again next time
        meta = _meta_stat(path) if kind == "agent" else None
        name = cache_name(path)
        self.used.add(name)
        entry = self._read(name)
        if (entry and entry.get("format") == lit_sessions.FORMAT and entry.get("path") == str(path)
                and entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns
                and entry.get("meta") == meta and isinstance(entry.get("summary"), dict)):
            if entry.get("gone"):         # a file that came back
                self._write(name, {**entry, "gone": False})
            return entry["summary"]
        summary = (lit_sessions.parse_agent if kind == "agent" else lit_sessions.parse_main)(path)
        self._write(name, {"format": lit_sessions.FORMAT, "path": str(path), "gone": False, "size": st.st_size,
                           "mtime_ns": st.st_mtime_ns, "meta": meta, "summary": summary})
        return summary

    def leftovers(self, projects: Path, keep, since_ns: int | None) -> tuple[list, int]:
        """Entries of session files that are gone, in scope (`keep(folder, session)`): ([(path, summary)] of this
        format, each marked gone once; the count of older-format ones, kept on disk and not counted)."""
        try:
            names = sorted(p.name for p in self.folder.glob("*.json")) if self.folder.is_dir() else []
        except OSError:
            return [], 0
        out, old = [], 0
        for name in names:
            if name in self.used:
                continue
            head = self._head(name)
            if head is None:
                continue
            fmt, text = head
            path = Path(text)
            found = where(path, projects)
            if found is None or not keep(*found) or os.path.lexists(path):
                continue
            if fmt != lit_sessions.FORMAT:
                old += 1
                continue
            entry = self._read(name)
            if entry is None or not isinstance(entry.get("summary"), dict):
                continue
            if since_ns is not None and entry.get("mtime_ns", 0) < since_ns:
                continue
            if not entry.get("gone"):
                self._write(name, {**entry, "gone": True})
            out.append((path, entry["summary"]))
        return out, old


# -- a scan -----------------------------------------------------------------------------------------------------------

class Scan:
    """What a scan read. `sessions` maps (project folder name, session id) to {"main": summary or None, "agents":
    [summary], "gone": whether the main summary came from a gone file's entry}. `unreadable` lists (file name, why)
    for files that couldn't be read, or whose every user or assistant line was bad (spec §7), and for sessions whose
    summaries runs() couldn't use; `broken` holds those sessions' keys; `bad_lines` totals every summary's;
    `old_kept` counts gone files' entries from an older format."""

    def __init__(self):
        self.sessions: dict[tuple, dict] = {}
        self.unreadable: list[tuple] = []
        self.broken: set[tuple] = set()
        self.bad_lines = 0
        self.old_kept = 0

    def broke(self, key: tuple, name: str, exc: Exception) -> None:
        """A session whose summaries can't be used: listed as unreadable, once, with the error's type."""
        if key not in self.broken:
            self.broken.add(key)
            self.unreadable.append((name, type(exc).__name__))

    def group(self, folder: str, session: str) -> dict:
        return self.sessions.setdefault((folder, session), {"main": None, "agents": [], "gone": False})

    def took(self, path: Path, summary: dict) -> dict:
        self.bad_lines += summary.get("bad_lines", 0)
        if not summary.get("records") and summary.get("bad_lines"):
            self.unreadable.append((path.name, "no records read"))
        return summary

    def runs(self) -> tuple[list, dict]:
        """Every session's runs, merged across copies (lit_runs.merge_runs), each with `gone` when every copy came
        from a gone file; and each session's Notes counts, {session id: Counter}. A session whose summaries can't be
        used (a cache entry of another schema, say) is listed as unreadable, once, with the error's type, and left
        out."""
        found, notes, gone = [], {}, set()
        for key in sorted(self.sessions):
            g = self.sessions[key]
            if g["main"] is None or key in self.broken:
                continue
            try:
                runs, n = lit_runs.session_runs(g["main"], g["agents"])
                session = g["main"]["session"]
            except Exception as e:  # noqa: BLE001 - one bad entry doesn't stop the report (spec §7)
                self.broke(key, f"{key[1]}.jsonl", e)
                continue
            found += runs
            notes.setdefault(session, Counter()).update(n)
            if g["gone"]:
                gone.add(session)
        merged = lit_runs.merge_runs(found)
        for run in merged:
            run["gone"] = all(s in gone for s in run["sessions"])
        return merged, notes


def scan(mains: list[Path], keep, since: datetime | None = None, cache: Cache | None = None) -> Scan:
    """Reads the main files given, with their agents, through the cache; then adds the gone files' entries that
    `keep(folder, session)` accepts, and, for a session whose main file is gone, the agent files it still has. `since`
    skips a file last changed before it. A file that can't be read is listed, nothing is cached for it, and the scan
    goes on."""
    cache = Cache() if cache is None else cache
    projects = projects_dir()
    since_ns = None if since is None else int(since.timestamp()) * 10**9
    out = Scan()

    def read(path: Path, kind: str) -> dict | None:
        try:
            return out.took(path, cache.summary(path, kind))
        except Exception as e:  # noqa: BLE001 - any failure reading one file lists it (spec §7)
            out.unreadable.append((path.name, type(e).__name__))
            return None

    def recent(path: Path) -> bool:
        try:
            return since_ns is None or path.stat().st_mtime_ns >= since_ns
        except OSError:
            return True                   # read() lists it

    for main in mains:
        if not recent(main):
            continue
        g = out.group(main.parent.name, main.stem)
        g["main"] = read(main, "main")
        for agent in agent_files(main):
            if recent(agent):
                summary = read(agent, "agent")
                if summary is not None:
                    g["agents"].append(summary)
    left, out.old_kept = cache.leftovers(projects, keep, since_ns)
    for path, summary in left:
        g = out.group(*where(path, projects))
        if summary.get("kind") == "main":
            g["main"], g["gone"] = out.took(path, summary), True
        else:
            g["agents"].append(out.took(path, summary))
    for (folder, session), g in out.sessions.items():
        if g["gone"]:                     # its agents' files that remain: no main file found them above
            for agent in agent_files(projects / folder / f"{session}.jsonl"):
                if recent(agent):
                    summary = read(agent, "agent")
                    if summary is not None:
                        g["agents"].append(summary)
    return out


def collect(root: Path | None, since: date | None = None, skills=()) -> tuple[list, Scan, Counter]:
    """The runs the report covers (spec §5): the folders in scope scanned, their runs merged, then kept when their
    load's cwd is inside `root` (every run for --all, root None), started on or after `since` (a local date), and
    of a skill starting with one of `skills`. Returns (runs, scan, the Notes counts of the sessions that hold a run
    reported)."""
    found = projects_dir()
    if not found.is_dir():
        raise LitError(f"usage: no Claude Code projects folder at {found}")
    start = midnight(since)
    mains = [m for folder in project_folders(root) for m in main_files(folder)]
    keep = (lambda folder, session: True) if root is None else (lambda folder, session: folder_matches(folder, root))
    read = scan(mains, keep, since=start)
    merged, by_session = read.runs()
    skills = tuple(skills)
    runs = [r for r in merged
            if (root is None or inside(r["cwd"], root))
            and (start is None or when(r["start"]) >= start)
            and (not skills or r["skill"].startswith(skills))]
    notes: Counter = Counter()
    for session in {s for r in runs for s in r["sessions"]}:
        notes.update(by_session.get(session, ()))
    return runs, read, notes


# -- the report (spec §5) -------------------------------------------------------------------------------------------

SKILL_COLUMNS = (("Skill", "l"), ("Runs", "r"), ("Working (median)", "r"), ("Working (total)", "r"),
                 ("Elapsed (total)", "r"), ("New input (median)", "r"), ("Cache read (median)", "r"),
                 ("Output (median)", "r"), ("New input (total)", "r"), ("Cache read (total)", "r"),
                 ("Output (total)", "r"), ("Agents' output", "r"), ("Models", "l"))
RUN_COLUMNS = (("Start", "l"), ("Project", "l"), ("Skill", "l"), ("Working", "r"), ("Elapsed", "r"),
               ("Agent time", "r"), ("New input (main/agents)", "r"), ("Cache read (main/agents)", "r"),
               ("Output (main/agents)", "r"), ("Agents", "r"), ("Compactions", "r"))


def parse_since(text: str | None) -> date | None:
    """--since's date, YYYY-MM-DD."""
    if text is None:
        return None
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError(text)
        return date.fromisoformat(text)
    except ValueError:
        raise LitError("usage: --since takes a date as YYYY-MM-DD") from None


def local(iso: str, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """A summary's UTC time, in local time."""
    return when(iso).astimezone().strftime(fmt)


def seconds(spans) -> float:
    """The time in [start, end] spans of ISO strings, summed."""
    return sum((when(b) - when(a)).total_seconds() for a, b in spans)


def tally(requests) -> dict:
    """{"new", "cache", "out"} summed over requests (lit_sessions' or lit_runs' dicts): new input is input plus
    cache-creation tokens (spec §4 "Tokens")."""
    out = {"new": 0, "cache": 0, "out": 0}
    for r in requests:
        out["new"] += r["in"] + r["cw"]
        out["cache"] += r["cr"]
        out["out"] += r["out"]
    return out


def numbers(run: dict) -> dict:
    """A run's working, elapsed and agent time (spec §4 "Time"), and its tokens: totals, and main and agents apart
    (by each request's side)."""
    reqs = list(run["requests"].values())
    main = tally(r for r in reqs if r["side"] == "main")
    agents = tally(r for r in reqs if r["side"] != "main")
    return {"working": sum(run["working"].values()), "elapsed": seconds(run["spans"]),
            "agent_time": seconds(run["agent_spans"].values()), "main": main,
            "agents": agents, **{k: main[k] + agents[k] for k in main}, "unknown": run["unknown"],
            "models": {r["model"] for r in reqs if r.get("model")}}


def short_model(model: str) -> str:
    return model[len("claude-"):] if model.startswith("claude-") else model


def project_name(cwd: str | None) -> str:
    """A run's project, by name (plan point 14): the folder name of its cwd's git root when the cwd still exists,
    else of the cwd."""
    if not cwd:
        return "?"
    try:
        if Path(cwd).is_dir():
            return project_root(Path(cwd)).name
    except (OSError, RuntimeError):
        pass
    return Path(cwd).name


def table(columns, rows) -> list[str]:
    """A Markdown table; columns are (title, "l" or "r")."""
    out = ["| " + " | ".join(title for title, _ in columns) + " |",
           "|" + "|".join("---:" if align == "r" else "---" for _, align in columns) + "|"]
    return out + ["| " + " | ".join(row) + " |" for row in rows]


def skill_rows(runs: list) -> list[list[str]]:
    """One row per skill, sorted by total new input (most first). The working time's median is over all its runs;
    token medians are over the runs whose tokens are known; a skill with no known run shows ? for its tokens, and
    one with some unknown runs shows its known totals with +?."""
    groups: dict[str, list] = {}
    for run in runs:
        groups.setdefault(run["skill"], []).append(numbers(run))
    rows = []
    for skill, nums in groups.items():
        known = [n for n in nums if not n["unknown"]]
        more = "+?" if len(known) < len(nums) else ""

        def median(key):
            return tokens(statistics.median(n[key] for n in known)) if known else "?"

        def total(key):
            return tokens(sum(n[key] for n in known)) + more if known else "?"
        out = sum(n["out"] for n in known)
        share = "?" if not known else f"{int(100 * sum(n['agents']['out'] for n in known) / out + 0.5) if out else 0}%"
        models = ", ".join(sorted({short_model(m) for n in known for m in n["models"]})) or "?"
        working = [n["working"] for n in nums]
        rows.append((-sum(n["new"] for n in known), skill,
                     [skill, str(len(nums)), duration(statistics.median(working)), duration(sum(working)),
                      duration(sum(n["elapsed"] for n in nums)), median("new"), median("cache"), median("out"),
                      total("new"), total("cache"), total("out"), share, models]))
    return [row for _, _, row in sorted(rows)]


def run_row(run: dict) -> list[str]:
    """A run's --runs line: start (local), project, skill, working, elapsed and agent time, tokens as main/agents,
    agents, compactions."""
    n = numbers(run)

    def pair(key):
        return "?" if n["unknown"] else f"{tokens(n['main'][key])}/{tokens(n['agents'][key])}"
    return [local(run["start"]), project_name(run["cwd"]), run["skill"], duration(n["working"]),
            duration(n["elapsed"]), duration(n["agent_time"]), pair("new"), pair("cache"), pair("out"),
            str(run["agents"]), str(run["compactions"])]


def note_lines(read: Scan, counts) -> list[str]:
    """The Notes section (spec §5): the files in the folders read that couldn't be read (at most 5 named) and the
    bad lines skipped, then `- label: n` for each (label, n) in `counts` that isn't 0. Empty when there's nothing to
    note."""
    out = []
    parts = []
    if read.unreadable:
        names = [f"{name}: {why}" for name, why in read.unreadable[:5]]
        if len(read.unreadable) > 5:
            names.append(f"and {len(read.unreadable) - 5} more")
        parts.append(f"unreadable files: {len(read.unreadable)} ({', '.join(names)})")
    if read.bad_lines:
        parts.append(f"bad lines skipped: {read.bad_lines}")
    if parts:
        out.append("- in the folders read: " + "; ".join(parts))
    out += [f"- {label}: {n}" for label, n in counts if n]
    return ["", "## Notes", ""] + out if out else []


def report_counts(runs: list, read: Scan, notes) -> list[tuple[str, int]]:
    """The report's Notes counts, in order. Counts about runs are over the runs reported, merged across copies;
    counts about agent files and segments (`notes`) are over the sessions that hold a run reported."""
    return [("runs with missing agent files (their agents' tokens are a floor)",
             sum(1 for r in runs if r["missing_agents"])),
            ("agent files without meta.json", notes["agent files without meta.json"]),
            ("unattributed agent segments", notes["unattributed segments"]),
            ("notice turns naming several runs", sum(len(r["several"]) for r in runs)),
            ("runs from deleted session files, kept in lit's cache", sum(1 for r in runs if r["gone"])),
            ("cache entries of deleted session files kept from an older lit; not counted", read.old_kept),
            ("runs with tokens unknown", sum(1 for r in runs if r["unknown"])),
            ("runs whose working time uses a span for a turn without Claude Code's duration",
             sum(1 for r in runs if r["working_estimated"]))]


def scope_line(root: Path | None, since: date | None, skills) -> str:
    out = [f"Scope: {'all projects' if root is None else root.name or str(root)}."]
    if since is not None:
        out.append(f"Since {since.isoformat()}.")
    if skills:
        out.append(f"Skills {', '.join(skills)}.")
    return " ".join(out)


def report_text(runs: list, read: Scan, notes, root: Path | None, since: date | None = None, skills=(),
                show_runs: bool = False) -> str:
    """The report, in Markdown (spec §5)."""
    out = ["# Time and tokens by skill", "", scope_line(root, since, skills)]
    if not runs:
        out += ["", "No skill runs found."]
    else:
        days = sorted(local(r["start"], "%Y-%m-%d") for r in runs)
        sessions = len({r["session"] for r in runs})
        out.append(f"{counted(len(runs), 'run')} in {counted(sessions, 'session')}, {days[0]} to {days[-1]}.")
        out += [""] + table(SKILL_COLUMNS, skill_rows(runs))
        if show_runs:
            out += ["", "## Runs", ""] + table(RUN_COLUMNS, [run_row(r) for r in runs])
    out += note_lines(read, report_counts(runs, read, notes))
    return "\n".join(out) + "\n"


def report(all_projects: bool, project: Path | None, since: date | None, skills, show_runs: bool) -> int:
    """`lit usage` without --run: prints the report; 0, even when it's empty."""
    root = scope_root(all_projects, project)
    runs, read, notes = collect(root, since, skills)
    print(report_text(runs, read, notes, root, since, skills, show_runs), end="")
    return 0


# -- lit usage --run (spec §8) --------------------------------------------------------------------------------------

UNIT_COLUMNS = (("Date", "l"), ("Where", "l"), ("Skill run", "l"), ("Working", "r"), ("Elapsed", "r"),
                ("New input", "r"), ("Cache read", "r"), ("Output", "r"))
SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")        # a session id that can name a file: anything else isn't looked up


def holds(cwd, folder: Path) -> bool:
    """Whether a session's cwd is `folder` (resolved) or a folder above it: a command without a session id may have
    run in that session (spec §8)."""
    try:
        return folder.is_relative_to(Path(cwd).resolve())
    except (OSError, ValueError, RuntimeError, TypeError):     # RuntimeError: a symlink loop on 3.11; TypeError: no cwd
        return False


def _empty_main(session: str) -> dict:
    """A main summary with nothing in it, for a session whose main file couldn't be read but whose agents could."""
    return {"session": session, "turns": [], "requests": [], "calls": [], "sends": [], "workflows": [],
            "agent_results": {}, "notices": [], "bash": [], "last": None}


def run_sessions(folder: Path, ids: set) -> Scan:
    """The sessions `--run` reads (plan point 7): those of the run folder's project (its folders, by §5's filter),
    and any project folder's `<id>.jsonl` for the session ids its commands name."""
    found = projects_dir()
    if not found.is_dir():
        raise LitError(f"usage: no Claude Code projects folder at {found}")
    root = project_root(folder)
    ids = {i for i in ids if SESSION_ID.fullmatch(i)}
    mains = [m for f in project_folders(root) for m in main_files(f)]
    if ids:
        mains += sorted(p for f in found.iterdir() if f.is_dir() for i in ids for p in [f / f"{i}.jsonl"]
                        if p.is_file())
    return scan(list(dict.fromkeys(mains)), lambda name, session: folder_matches(name, root) or session in ids)


def unit_times(unit: dict) -> tuple:
    """A unit's (working, elapsed) seconds, None when unknown: elapsed is its span; working is a turn's
    turn_duration, else its span, and a segment's span (spec §8)."""
    elapsed = seconds([[unit["start"], unit["end"]]]) if unit["start"] and unit["end"] else None
    ms = unit.get("working_ms")
    return (elapsed if ms is None else ms / 1000), elapsed


def unit_row(unit: dict, skill: str | None) -> list[str]:
    n = tally(unit["requests"].values())
    times = ["?" if x is None else duration(x) for x in unit_times(unit)]
    cells = ["?"] * 3 if unit["unknown"] else [tokens(n["new"]), tokens(n["cache"]), tokens(n["out"])]
    return [local(unit["start"]) if unit["start"] else "?", unit["where"], skill or "(none)", *times, *cells]


def total_row(units: list) -> list[str]:
    known = [u for u in units if not u["unknown"]]
    n = tally(r for u in known for r in u["requests"].values())
    more = "+?" if len(known) < len(units) else ""
    times = [unit_times(u) for u in units]
    working = sum(w for w, _ in times if w is not None)
    elapsed = sum(e for _, e in times if e is not None)
    return ["Total", "", "", duration(working), duration(elapsed),
            *((tokens(n[k]) + more) if known else "?" for k in ("new", "cache", "out"))]


def run_text(name: str, commands: list, units: list, notes, read: Scan, runs: list, since: date | None) -> str:
    """`--run`'s report, in Markdown (spec §8): the units by date, each with the skill run it's in, then the totals
    and the Notes."""
    turn_of = {(s, i): r["skill"] for r in runs for s, i in r["turns"]}
    segment_of = {(a, n): r["skill"] for r in runs for a, n in r["segments"]}
    gone = {session for (_, session), g in read.sessions.items() if g["gone"]}
    missed = notes["commands not placed"]
    turns = sum(1 for u in units if u["where"] == "turn")
    out = [f"# Time and tokens for lit run {name}", "",
           (f"Since {since.isoformat()}. " if since else "")
           + f"{counted(len(commands) - missed, 'command')} placed in {counted(turns, 'turn')} and "
           f"{counted(len(units) - turns, 'agent segment')} ({counted(missed, 'command')} not placed)."]
    if units:
        rows = [unit_row(u, turn_of.get((u["session"], u["turn"])) if u["where"] == "turn"
                         else segment_of.get((u["agent"], u["n"]))) for u in units]
        out += [""] + table(UNIT_COLUMNS, rows + [total_row(units)])
    out += note_lines(read, [
        ("commands not placed", missed),
        ("commands more than one Bash call could hold (the latest-started was taken)",
         notes["commands more than one Bash call could hold"]),
        ("Bash calls with no result or notice (their window runs to the end of the file)",
         notes["Bash calls with no result or notice"]),
        ("turns and agent segments from deleted session files, kept in lit's cache",
         sum(1 for u in units if u["session"] in gone)),
        ("turns and agent segments with tokens unknown", sum(1 for u in units if u["unknown"]))])
    return "\n".join(out) + "\n"


def run_report(run: Path, since: date | None) -> int:
    """`lit usage --run RUN` (spec §8, plan Task 13): every turn and agent segment that ran the lit run's commands,
    whether or not it's in a skill run, each once. --since keeps the commands started on or after the date. 0, even
    when nothing is placed; 2 when the folder isn't a lit run or there's no projects folder."""
    folder = Path(run).resolve()
    name = folder.name or str(folder)
    if not (folder / "plan.md").is_file():
        raise LitError(f"usage: {name} isn't a lit run (no plan.md)")
    commands = lit_runs.pair_commands(lit_store.read_jsonl(folder / lit_store.COMMANDS_LOG))
    if not commands:
        print(f"# Time and tokens for lit run {name}\n\nNo command times in this run (made before lit 0.3.0).")
        return 0
    start = midnight(since)
    if start is not None:
        commands = [c for c in commands if c["start"] is not None and when(c["start"]) >= start]
    read = run_sessions(folder, {c["session"] for c in commands if c["session"]})
    runs, _ = read.runs()                 # first: it lists the sessions whose summaries can't be used
    sessions = []
    for key, g in sorted(read.sessions.items()):
        main = g["main"] or _empty_main(key[1])
        try:
            if key not in read.broken:    # then what only matching reads (spec §7)
                lit_runs.probe(main, g["agents"])
                sessions.append((main, g["agents"]))
        except Exception as e:  # noqa: BLE001 - one bad entry doesn't stop the report
            read.broke(key, f"{key[1]}.jsonl" if g["main"] else f"{key[1]}/subagents", e)

    root = project_root(folder)

    def near(main: dict) -> bool:
        """A session may hold a command without a session id when one of its turns ran in the run's project, at
        the run folder or above it (spec §8): not in a folder above the project, which B1's folders bring in."""
        return any(holds(cwd, folder) and inside(cwd, root) for cwd in {t["cwd"] for t in main["turns"]})
    units, notes = lit_runs.match_commands(commands, sessions, near)
    print(run_text(name, commands, units, notes, read, runs, since), end="")
    return 0
