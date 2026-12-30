"""A fresh reader for a replication package (release reader spec §3.6): a second Claude, with only the package and the
paper, reads every script the paper runs, says what each one does, and lists each place it can't follow.

read() copies the package's text and the paper's into a folder outside any git repository, divides the scripts into
groups, and starts one `claude -p` for each group in that folder. That Claude has the tools that read files and no
others, and can't read outside the folder. The answers go in notes/reviews/<YYYY-MM-DDTHHMM>-reader-<commit>/.

Exit: 0 complete; 2 usage or project error; 3 claude missing or not signed in; 4 timeout or interrupt; 5 claude failed,
its answer is invalid, or a script wasn't read to its end.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

import check_bib
import codex_review
import lint_tables
import pipeline
import release_build
import release_check
import release_comments
from code_scan import lines_of, own_path
from codex_review import Interrupted, ReviewExit, now_iso
from kitlib import PLUGIN_ROOT, KitError, load_config

BRIEF = PLUGIN_ROOT / "templates" / "release" / "reader.md"
SCHEMA = PLUGIN_ROOT / "templates" / "release" / "reader.schema.json"
TMP_PREFIX = "kit-reader-"
NAMED = 8                       # literal: how many unread files a line of the report names
GROUP = 240_000                 # literal: characters of code one reader gets, about a third of what it can have at once
NEAR = 3                        # literal: how far from the line given a place's text may be
TOOLS = "Read,Grep,Glob"
KINDS = {"term": "a term nobody explains", "reason": "no reason given", "reference": "a reference to look up",
         "vague": "a vague or figurative phrase", "name": "a name that doesn't say what it is",
         "number": "a number that doesn't match the paper", "contradiction": "the comment or the paper says otherwise",
         "wording": "a sentence that can't be read"}
SHOWN_LINE = re.compile(r"^\s*(\d+)[\t→:]", re.M)          # a line of a file as the Read tool gives it
END = re.compile(r"\\end\s*\{document\}")
COMMENT_MARK = re.compile(r"^\s*(?:#+'?|%+|//+)?\s*")
USAGE = {"input_tokens": "read", "cache_creation_input_tokens": "read", "cache_read_input_tokens": "reread",
         "output_tokens": "written"}
SESSION = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_MESSAGING_SOCKET",
           "CLAUDE_CODE_MESSAGING_TOKEN")                  # what a running Claude session tells its own programs
ACCOUNT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|\b[0-9a-f]{8}-[0-9a-f-]{27}\b|\b(?:org|user|acct|req)_\w+")


# --- the reading folder ---------------------------------------------------------------------------------------------

def without_draft_list(text: str) -> str:
    """A draft's README with empty lines where it lists what to fix: the reader isn't told what the audit found."""
    if not text.startswith("> **DRAFT"):
        return text
    head, _, rest = text.partition("\n\n")
    return "\n" * (head.count("\n") + 2) + rest


def plain_name(name: str) -> str:
    return name.encode("utf-8", "replace").decode("utf-8")


def package_files(package: Path) -> list[str]:
    """Every file of the package, links too, but the kit's record of the build."""
    found = (p.relative_to(package).as_posix() for p in package.rglob("*") if p.is_file() or p.is_symlink())
    return sorted(f for f in found if f != release_check.RECORD)


def manuscript(project: Path, cfg: dict) -> dict[str, str]:
    """The paper's .tex files as the audit follows them, the main file first, without comments, what \\iffalse hides,
    and what comes after \\end{document}. A file outside the paper's folder is in outside/."""
    paper, out = project / cfg["paper_dir"], {}
    for f in pipeline.paper_included(project, cfg, paper).doc.files:
        text = lint_tables.without_skipped(check_bib.read(f), {"comment"})
        text = text[:m.end()] if (m := END.search(text)) else text
        base = next((d.resolve() for d in (paper, project) if d.resolve() in f.parents), f.parent)
        rel = f.relative_to(base).as_posix()
        rel = rel if base == paper.resolve() else f"outside/{rel}"
        if rel in out:
            raise KitError(f"two files of the paper would be {rel} for the reader: rename one")
        out[rel] = "\n".join(line.rstrip() for line in text.split("\n")) + "\n"
    if not out:
        raise KitError(f"no .tex file of the paper was found in {paper}: attach the paper first, since the reader "
                       "compares the code with it")
    return out


def make_folder(package: Path, project: Path, cfg: dict, folder: Path) -> dict[str, str]:
    """Write what the reader gets into `folder`; the text of each file in it, by its path there."""
    texts, listed = {}, []
    for rel in package_files(package):
        path = package / rel
        if path.is_symlink():
            listed.append(f"link\t{plain_name(rel)}\n")
            continue
        listed.append(f"{path.stat().st_size}\t{plain_name(rel)}\n")
        if own_path(rel, cfg) and release_comments.reads(rel, path.stat().st_size):
            text = path.read_bytes().decode("utf-8", errors="replace")
            texts[f"package/{plain_name(rel)}"] = without_draft_list(text) if rel == "README.md" else text
    texts["files.txt"] = "".join(listed)
    texts |= {f"paper/{rel}": text for rel, text in manuscript(project, cfg).items()}
    for rel, text in texts.items():
        dest = folder / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8", newline="")
    return texts


def groups_of(scripts: list[str], texts: dict[str, str], settings: list[str] = ()) -> list[list[str]]:
    """The scripts in order, in groups of at most GROUP characters, the settings counted with the first; a longer
    script is a group of its own."""
    out, size = [], sum(len(texts[f"package/{f}"]) for f in settings)
    for rel in scripts:
        n = len(texts[f"package/{rel}"])
        if not out or size + n > GROUP:
            size = 0 if out else size
            out.append([])
        out[-1].append(rel)
        size += n
    return out


def brief(scripts: list[str], settings: list[str], paper: str) -> str:
    """The reader's instructions. paper: the main file, in the reading folder."""
    text = BRIEF.read_text(encoding="utf-8")
    files = ", ".join(f"`package/{f}`" for f in settings)
    values = {"SCRIPTS": "\n".join(f"   - `package/{f}`" for f in scripts), "PAPER": paper,
              "SETTINGS": f"The README and the settings the scripts read: {files}." if settings else
                          "The settings the scripts read, in `package/`, as far as you need them."}
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


# --- one reader -----------------------------------------------------------------------------------------------------

def claude_path() -> str:
    found = shutil.which("claude")
    if not found:
        raise ReviewExit(3, "claude is not installed (not on PATH)")
    return os.path.abspath(found)


def reader_env() -> dict[str, str]:
    """The environment without the marks of a running Claude session."""
    return {k: v for k, v in os.environ.items() if k not in SESSION}


def said(text: str) -> str:
    """claude's own message, without an address or an account's number."""
    return ACCOUNT.sub("(left out)", " ".join(text.split()))[:500]


def claude_version(claude: str) -> str:
    """`claude --version`, once `claude auth status` says it is signed in. What the status prints isn't read."""
    try:
        for args, why in ((["auth", "status"], "claude is not signed in: run `claude auth login` in a terminal"),
                          (["--version"], "claude --version failed")):
            proc = subprocess.run([claude, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  env=reader_env(), timeout=codex_review.CHECK_TIMEOUT)
            if proc.returncode != 0:
                raise ReviewExit(3, why)
        return proc.stdout.strip()
    except subprocess.TimeoutExpired:
        raise ReviewExit(3, f"claude did not answer within {codex_review.CHECK_TIMEOUT:g} s") from None
    except OSError as e:
        raise ReviewExit(3, f"{claude} could not be run: {e}") from None


def command(claude: str, model: str | None, prompt: str) -> list[str]:
    """No CLAUDE.md, memory, plugin, hook, MCP server or setting of the user's; reads files in its own folder only."""
    schema = json.dumps(json.loads(SCHEMA.read_text(encoding="utf-8")))
    return [claude, "-p", "--safe-mode", "--restricted", "--strict-mcp-config", "--tools", TOOLS,
            "--no-session-persistence", "--output-format", "stream-json", "--verbose",
            *(["--model", model] if model else []), "--json-schema", schema, prompt]


def run_claude(cmd: list[str], folder: Path, log: Path, timeout_s: float) -> int | None:
    """claude's exit code, or None on timeout. It runs in its own process group, stopped as a whole."""
    with open(log, "wb") as out, open(f"{log}.err", "wb") as err:
        proc = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=reader_env(),
                                start_new_session=True)
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            codex_review.stop_group(proc)
            return None
        except BaseException:
            codex_review.stop_group(proc)
            raise
        codex_review.signal_group(proc, signal.SIGKILL)
        return proc.returncode


@dataclass
class Answer:
    """One reader's answer. shown: the line numbers it was given of each file, by the file's path in the folder."""
    scripts: list[dict]
    places: list[dict]
    shown: dict[str, set[int]]
    usage: Counter
    cost: float
    model: str | None


def messages(log: Path) -> list[dict]:
    out = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        out += [m] if isinstance(m, dict) else []
    return out


def in_folder(name: str, folder: Path) -> str:
    """A path as the reader wrote it, as a path in its folder."""
    path = os.path.normpath(os.path.join(folder, name))
    return os.path.relpath(path, folder).replace(os.sep, "/")


def lines_shown(found: list[dict], folder: Path) -> dict[str, set[int]]:
    """The line numbers of each file that the Read tool gave the reader."""
    asked, out = {}, {}
    for m in found:
        content = m["message"].get("content") if isinstance(m.get("message"), dict) else None
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("name") == "Read" and isinstance(part.get("input"), dict):
                asked[part.get("id")] = in_folder(str(part["input"].get("file_path", "")), folder)
            elif part.get("type") == "tool_result" and part.get("tool_use_id") in asked and not part.get("is_error"):
                text = part.get("content")
                if isinstance(text, list):
                    text = "\n".join(str(x.get("text", "")) for x in text if isinstance(x, dict))
                out.setdefault(asked[part["tool_use_id"]], set()).update(
                    int(n) for n in SHOWN_LINE.findall(str(text or "")))
    return out


def problems(data) -> list[str]:
    """What is wrong with the answer's form; [] when it follows the schema."""
    if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in ("scripts", "places")):
        return ["the answer lacks its list of scripts or of places"]
    out = []
    for k, s in enumerate(data["scripts"], 1):
        if not (isinstance(s, dict) and isinstance(s.get("file"), str) and isinstance(s.get("what"), str)
                and isinstance(s.get("makes"), list) and all(isinstance(x, str) for x in s["makes"])):
            out.append(f"script {k} lacks its file, its sentence or what it makes")
    for k, p in enumerate(data["places"], 1):
        if not (isinstance(p, dict) and all(isinstance(p.get(x), str) for x in ("file", "text", "kind", "unclear"))
                and isinstance(p.get("line"), int) and p["kind"] in KINDS):
            out.append(f"place {k} lacks its file, line, text, kind or explanation")
    return out


def ask(claude: str, model: str | None, prompt: str, folder: Path, log: Path, timeout_s: float) -> Answer:
    """One reader's answer. An answer marked as an error is a failure, whatever claude's exit code."""
    code = run_claude(command(claude, model, prompt), folder, log, timeout_s)
    if code is None:
        raise ReviewExit(4, f"the reader timed out after {timeout_s / 60:g} minutes")
    try:
        return answer_of(code, messages(log), folder, log)
    except (TypeError, ValueError, AttributeError, KeyError) as e:
        raise ReviewExit(5, f"claude's output isn't in the form the kit reads ({type(e).__name__}: {e})") from None


def answer_of(code: int, found: list[dict], folder: Path, log: Path) -> Answer:
    last = next((m for m in reversed(found) if m.get("type") == "result"), None)
    if last is None:
        why = codex_review.log_tail(Path(f"{log}.err"), 5) or "it printed no answer"
        raise ReviewExit(5, f"claude exited {code}: {said(why)}")
    if code != 0 or last.get("is_error") or last.get("subtype") != "success":
        why = str(last.get("result") or last.get("subtype") or "no message")
        raise ReviewExit(5, f"claude stopped with an error (exit {code}): {said(why)}")
    data = last.get("structured_output")
    if bad := problems(data):
        raise ReviewExit(5, "the reader's answer isn't in the form asked for: " + "; ".join(bad[:5]))
    data = json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"))      # no half of a character
    usage: Counter = Counter()
    for key, name in USAGE.items():
        usage[name] += int((last.get("usage") or {}).get(key) or 0)
    return Answer(data["scripts"], data["places"], lines_shown(found, folder), usage,
                  float(last.get("total_cost_usd") or 0),
                  next((m["model"] for m in found if isinstance(m.get("model"), str)), None))


# --- the answers ----------------------------------------------------------------------------------------------------

def missing(rel: str, texts: dict[str, str], shown: dict[str, set[int]]) -> list[int]:
    """The lines of a file in the reading folder that a reader wasn't given."""
    rows = lines_of(texts[rel])
    n = len(rows) - (1 if rows and not rows[-1] else 0)
    return sorted(set(range(1, n + 1)) - shown.get(rel, set()))


@dataclass
class Group:
    """What the readers of one group gave. readings: for each script, what one reader said it does and makes and the
    lines that reader wasn't given, from the reader that did best, since two halves by two readers aren't a reading.
    places: the places, `found` when their words are in their file. unread: the paper's files, the README and the
    settings that the first reader wasn't given to their end."""
    scripts: list[str]
    readings: dict[str, dict] = field(default_factory=dict)
    places: list[dict] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    cost: float = 0.0

    def take(self, answer: Answer, texts: dict[str, str], folder: Path, background: list[str]) -> None:
        def name(file: str) -> str:
            rel = in_folder(file, folder)
            return rel if rel in texts or f"package/{rel}" not in texts else f"package/{rel}"
        if not self.readings:
            self.unread = [f for f in background if missing(f, texts, answer.shown)]
        gave = {name(s["file"]): s for s in answer.scripts}
        for s in self.scripts:
            told = gave.get(f"package/{s}", {"what": "", "makes": []})
            new = {"what": one_line(told["what"]), "makes": [one_line(x) for x in told["makes"]],
                   "missing": missing(f"package/{s}", texts, answer.shown)}
            if s not in self.readings or rank(new) > rank(self.readings[s]):
                self.readings[s] = new
        before = {same_place(p) for p in self.places}
        for p in answer.places:
            file = name(p["file"])
            at = place_line(texts.get(file, ""), p["text"], p["line"])
            path = PurePosixPath(file)
            if at is None and p["kind"] == "name" and p["text"].strip() in (
                    file, file.removeprefix("package/"), path.name, path.stem):
                at = 1                                         # a file's own name
            new = {"file": file.removeprefix("package/"), "line": p["line"] if at is None else at,
                   "text": one_line(p["text"]), "kind": p["kind"], "unclear": one_line(p["unclear"]),
                   "found": at is not None, "is_file": file in texts}
            if new not in self.places and same_place(new) not in before:
                self.places.append(new)
        self.usage = dict(Counter(self.usage) + answer.usage)
        self.cost += answer.cost

    def lacking(self) -> list[str]:
        return [s for s in self.scripts if not (s in self.readings and rank(self.readings[s])[0])]


def rank(reading: dict) -> tuple:
    """How good a reading is: whether it is whole, whether it says what the script does, how few lines it lacks."""
    return bool(reading["what"]) and not reading["missing"], bool(reading["what"]), -len(reading["missing"])


def same_place(p: dict) -> tuple:
    return p["file"], p["line"], p["kind"], p["text"]


def one_line(text: str) -> str:
    return " ".join(text.split())


def place_line(text: str, words: str, line: int) -> int | None:
    """The line where these words are: the nearest within NEAR lines of the one given, or the only one in the file.
    Spacing, comment marks and line ends don't count."""
    def plain(s: str) -> list[list[str]]:
        return [COMMENT_MARK.sub("", row, count=1).split() for row in lines_of(s)]
    want = " ".join(w for row in plain(words) for w in row).removesuffix("...").removesuffix("…").strip()
    if not want:
        return None
    whole, starts, rows = "", [], []
    for n, row in enumerate(plain(text), 1):
        if row:
            whole += " " if whole else ""
            starts.append(len(whole))
            rows.append(n)
            whole += " ".join(row)
    left, right = (r"(?<!\w)" if want[0].isalnum() else ""), (r"(?!\w)" if want[-1].isalnum() else "")
    hits = [rows[bisect.bisect_right(starts, m.start()) - 1]
            for m in re.finditer(f"{left}(?={re.escape(want)}{right})", whole)]
    near = [n for n in hits if abs(n - line) <= NEAR]
    if near:
        return min(near, key=lambda n: (abs(n - line), n))
    return hits[0] if len(set(hits)) == 1 else None


# --- the report -----------------------------------------------------------------------------------------------------

def code_span(text: str) -> str:
    return f"`` {text} ``" if "`" in text else f"`{text}`" if text else "(no words)"


def all_places(groups: list[Group]) -> list[dict]:
    """The places of every group, each once."""
    out = {}
    for g in groups:
        for p in g.places:
            out.setdefault((*same_place(p), p["unclear"]), p)
    return list(out.values())


def report(meta: dict, groups: list[Group]) -> str:
    every = all_places(groups)
    places, apart = [p for p in every if p["found"]], [p for p in every if not p["found"]]
    lines = [f"# A fresh reader's report: {meta['folder']}", ""]
    if meta["status"] == "running":
        lines += ["**Still running.**", ""]
    elif meta["status"] != "complete":
        lines += ["**Incomplete.** " + " ".join(one_line(n) for n in meta["notes"]), ""]
    if meta["newer"]:
        lines += [f"The project has changed since the package was built: {meta['newer']}.", ""]
    kinds = Counter(p["kind"] for p in places)
    read_whole = sum(len(g.scripts) - len(g.lacking()) for g in groups)
    lines += [f"The reader ({meta['model_used'] or 'no model answered'}) had the {'draft ' if meta['draft'] else ''}"
              f"package and the paper, and no other file. It read {read_whole} of "
              f"{sum(len(g.scripts) for g in groups)} scripts and couldn't follow {len(places)} "
              f"place{'' if len(places) == 1 else 's'}"
              + (": " + ", ".join(f"{KINDS[k]} ({n})" for k, n in kinds.most_common()) if places else "") + ".", ""]
    for k, g in enumerate(groups, 1):
        if g.unread:
            who = "It" if len(groups) == 1 else f"The reader of group {k} (from `{g.scripts[0]}` on)"
            some = ", ".join(f"`{f}`" for f in g.unread[:NAMED]) + (
                f" and {len(g.unread) - NAMED} more" if len(g.unread) > NAMED else "")
            lines += [f"{who} didn't read these to their end: {some}.", ""]
    lines += ["## What each script does, as the reader understood it", ""]
    for g in groups:
        for s in g.scripts:
            r = g.readings.get(s)
            if r is None:
                lines.append(f"- `{s}`: **not read.**")
                continue
            lines.append(f"- `{s}`: {r['what'] or '(no sentence)'}"
                         + (f" Makes: {', '.join(r['makes'])}." if r["makes"] else "")
                         + (f" **Not read: {ranges(r['missing'])}.**" if r["missing"] else ""))
    lines += ["", "## Places the reader couldn't follow", ""]
    order = {s: k for k, s in enumerate(s for g in groups for s in g.scripts)}
    for f in sorted({p["file"] for p in places}, key=lambda f: (order.get(f, -1), f)):
        lines += [f"### `{f}`", ""]
        lines += [f"- Line {p['line']}, {KINDS[p['kind']]}: {code_span(p['text'])} {p['unclear']}"
                  for p in sorted((p for p in places if p["file"] == f), key=lambda p: p["line"])] + [""]
    if not places:
        lines += ["None.", ""]
    if apart:
        lines += ["## Places the kit couldn't find", "",
                  "The reader quoted words that aren't at that line of the file, or named a file it didn't have.", ""]
        lines += [f"- `{p['file']}`{'' if p['is_file'] else ' (no such file)'}, line {p['line']}, {KINDS[p['kind']]}: "
                  f"{code_span(p['text'])} {p['unclear']}" for p in apart] + [""]
    usage = sum((Counter(g.usage) for g in groups), Counter())
    lines += [f"Tokens: {usage['read']:,} read, {usage['reread']:,} read again from the cache, {usage['written']:,} "
              f"written, in {len(groups)} group{'' if len(groups) == 1 else 's'} of scripts."]
    return "\n".join(lines) + "\n"


def ranges(rows: list[int]) -> str:
    """Line numbers as ranges: lines 4-9, 12."""
    out: list[list[int]] = []
    for n in rows:
        if out and out[-1][1] == n - 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ("line " if len(rows) == 1 else "lines ") + ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


# --- the run --------------------------------------------------------------------------------------------------------

def newer_commits(rec: dict, project: Path, cfg: dict) -> str:
    built = rec.get("built_from") or {}
    paper = project / cfg["paper_dir"]
    now = {"code": release_build.commit_of(project),
           "paper": release_build.commit_of(paper if (paper / ".git").exists() else None)}
    return "; ".join(f"its {k} is at {str(v)[:7]}, the package's at {str(built.get(k))[:7]}"
                     for k, v in now.items() if v != built.get(k))


def digests(texts: dict[str, str], scripts: list[str], settings: list[str], paper: str) -> dict[str, str]:
    """What a stopped run may be gone on with: the same files and the same brief."""
    def of(parts: list[str]) -> str:
        return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()
    return {"files": of([x for rel in sorted(texts) for x in (rel, texts[rel])]),
            "brief": of([brief(scripts, settings, paper), SCHEMA.read_text(encoding="utf-8"), str(GROUP)])}


def stopped_run(folder: Path, out: Path, model: str | None) -> dict:
    """The record of the run in this folder of notes/reviews/, checked: a reader's, not complete, by the same model."""
    folder = folder if folder.is_absolute() or folder.is_dir() else out / folder
    if folder.resolve().parent != out.resolve():
        raise ReviewExit(2, f"--resume {folder}: not a folder in {out}")
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ReviewExit(2, f"--resume {folder}: its meta.json can't be read ({e})") from None
    if not isinstance(meta, dict) or meta.get("reviewer") != "reader" or \
            not {"digests", "status", "model", "model_used", "pid", "started"} <= set(meta):
        raise ReviewExit(2, f"--resume {folder}: not a reader's folder")
    if meta["status"] == "complete":
        raise ReviewExit(2, f"--resume {folder}: that run is complete")
    if meta["status"] == "running" and codex_review.pid_alive(meta["pid"]):
        raise ReviewExit(2, f"--resume {folder}: that run is still going (process {meta['pid']})")
    if model and model not in (meta["model"], meta["model_used"]):
        raise ReviewExit(2, f"--resume {folder}: that run used {meta['model_used'] or meta['model'] or 'the default'}, "
                            f"not {model}")
    return {**meta, "_path": folder.resolve()}


def stopped_groups(folder: Path, groups: list[list[str]]) -> list[Group]:
    """The groups of a run, with what the run in this folder had of them."""
    out = []
    for k, scripts in enumerate(groups, 1):
        path = folder / f"group-{k}.json"
        try:
            out.append(Group(**json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else Group(scripts))
        except (OSError, ValueError, TypeError) as e:
            raise ReviewExit(2, f"--resume {folder}: {path.name} can't be read ({e})") from None
    return out


def sweep() -> None:
    """Remove the reading folders of runs that died."""
    for d in codex_review.tmp_root().glob(TMP_PREFIX + "*"):
        if d.is_dir() and codex_review.run_is_dead(d):
            shutil.rmtree(d, ignore_errors=True)


def read(package: Path, project: Path, model: str | None = None, resume: Path | None = None,
         timeout_min: float = 60.0) -> int:
    """`kit release.py read`: its exit code."""
    replaced = codex_review.catch_signals()
    try:
        return _read(Path(os.path.abspath(package)), project, model, resume, timeout_min)
    except (KeyboardInterrupt, Interrupted):
        print("release: the reader was interrupted", file=sys.stderr)
        return 4
    except ReviewExit as e:
        print(f"release: {e}", file=sys.stderr)
        return e.code
    finally:
        for sig, handler in replaced.items():
            if handler is not None:
                signal.signal(sig, handler)


def _read(package: Path, project: Path, model: str | None, resume: Path | None, timeout_min: float) -> int:
    rec, cfg = release_check.read_record(package), load_config(project)
    if not all(isinstance(rec.get(k), list) for k in ("scripts", "settings")):
        raise KitError(f"{package / release_check.RECORD} has no list of scripts and settings: rebuild the package "
                       "with this kit")
    out = codex_review.out_dir(project, None)
    before = stopped_run(resume, out, model) if resume else None
    sweep()
    if (repo := release_check.in_git_repo(codex_review.tmp_root())) is not None:
        raise ReviewExit(2, f"the folder for temporary files, {codex_review.tmp_root()}, is inside the git repository "
                            f"{repo}: set KIT_REVIEW_TMP to a folder outside any repository")
    tmp = Path(tempfile.mkdtemp(prefix=TMP_PREFIX, dir=codex_review.tmp_root())).resolve()
    try:
        write_file(tmp / "pid", f"{os.getpid()}\n")
        folder = tmp / "reading"
        folder.mkdir()
        texts = make_folder(package, project, cfg, folder)
        scripts, left = [], []
        for s in rec["scripts"]:
            if f"package/{s}" not in texts:
                left.append(f"{s} ({'a link' if (package / s).is_symlink() else 'too long'})")
            elif not release_comments.kits_own(s, texts[f"package/{s}"].encode("utf-8")):
                scripts.append(s)
        if not scripts:
            raise ReviewExit(2, "the package has no script of the project's that the paper runs")
        settings = [f for f in ["README.md", *rec["settings"]] if f"package/{f}" in texts]
        paper = next(f for f in texts if f.startswith("paper/"))
        same = digests(texts, scripts, settings, paper)
        if before and (changed := [k for k in same if same[k] != before["digests"].get(k)]):
            raise ReviewExit(2, f"--resume {before['_path'].name}: the reader's {' and '.join(changed)} changed since "
                                "that run: start a new one")
        divided = groups_of(scripts, texts, settings)
        built = str((rec.get("built_from") or {}).get("code") or "unknown")
        path = before["_path"] if before else codex_review.new_folder(out, built, reviewer="reader")
        groups = stopped_groups(path, divided) if before else [Group(g) for g in divided]
        meta = {"reviewer": "reader", "folder": path.name, "package": str(package), "draft": bool(rec.get("draft")),
                "built_from": rec.get("built_from"), "newer": newer_commits(rec, project, cfg),
                "model": before["model"] if before else model, "model_used": before["model_used"] if before else None,
                "claude_version": None, "digests": same, "groups": divided, "pid": os.getpid(),
                "started": before["started"] if before else now_iso(), "finished": None, "duration_s": None,
                "status": "running", "notes": []}
        print(f"release: the reader's folder is {path}", flush=True)
        return Run(path, meta, groups, texts, settings, paper, left, tmp, timeout_min * 60).go()
    finally:
        codex_review.hold_signals()
        shutil.rmtree(tmp, ignore_errors=True)


def write_file(path: Path, text: str) -> None:
    """Write a file whole: a run that is killed leaves the old one or the new one."""
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8")
    os.replace(part, path)


@dataclass
class Run:
    path: Path                      # the report's folder
    meta: dict
    groups: list[Group]
    texts: dict[str, str]
    settings: list[str]
    paper: str
    left: list[str]                 # scripts the reader can't be given, each with why
    tmp: Path
    timeout_s: float

    def go(self) -> int:
        meta, t0 = self.meta, time.monotonic()
        self.save()
        try:
            claude = claude_path()
            meta["claude_version"] = claude_version(claude)
            for k in range(1, len(self.groups) + 1):
                self.read_group(k, claude)
            if lacking := [s for g in self.groups for s in g.lacking()]:
                meta["notes"].append("Asked twice, the reader didn't read these to their end and say what they do: "
                                     + ", ".join(lacking) + ".")
            if self.left:
                meta["notes"].append("The reader wasn't given these: " + ", ".join(self.left) + ".")
            meta["status"] = "incomplete" if lacking or self.left else "complete"
        except (KeyboardInterrupt, Interrupted):
            meta["notes"].append("Interrupted.")
            raise
        except Exception as e:
            meta["notes"].append(str(e) if isinstance(e, (ReviewExit, KitError)) else f"{type(e).__name__}: {e}")
            raise
        finally:
            codex_review.hold_signals()
            if stopped := meta["status"] == "running":
                meta["status"] = "stopped"
            meta["finished"], meta["duration_s"] = now_iso(), round(time.monotonic() - t0, 1)
            self.save()
            if stopped:
                print(f"release: the reader stopped; go on with --resume {self.path}", file=sys.stderr)
        n = sum(p["found"] for p in all_places(self.groups))
        apart = len(all_places(self.groups)) - n
        print(f"release: the reader is {meta['status']}: {n} place{'' if n == 1 else 's'} it couldn't follow"
              + (f", and {apart} the kit couldn't find" if apart else "") + f": {self.path / 'report.md'}")
        return 0 if meta["status"] == "complete" else 5

    def read_group(self, k: int, claude: str) -> None:
        """Ask for the scripts of a group, and once more for those the reader left out."""
        group, meta = self.groups[k - 1], self.meta
        todo, turns = group.lacking(), 1 if self.groups[k - 1].readings else 2
        if not todo:
            print(f"release: group {k} of {len(self.groups)}: read by the run before", flush=True)
            return
        print(f"release: group {k} of {len(self.groups)}: {len(todo)} script{'' if len(todo) == 1 else 's'} (up to "
              f"{self.timeout_s / 60:g} minutes)", flush=True)
        for turn in range(turns):
            settings = self.settings if k == 1 and not group.readings else []
            answer = ask(claude, meta["model_used"] or meta["model"], brief(todo, settings, self.paper),
                         self.tmp / "reading", self.tmp / f"group-{k}-{turn}.log", self.timeout_s)
            if meta["model_used"] and answer.model != meta["model_used"]:
                raise ReviewExit(5, f"{answer.model} answered, and the reader of the other scripts was "
                                    f"{meta['model_used']}: start a new run")
            meta["model_used"] = answer.model
            self.save_meta()                                   # before the group's file: whose answer it has
            background = [f for f in self.texts if f.startswith("paper/")] + [f"package/{f}" for f in settings]
            group.take(answer, self.texts, self.tmp / "reading", background)
            write_file(self.path / f"group-{k}.json", json.dumps(asdict(group), indent=2) + "\n")
            self.save()
            todo = group.lacking()
            if not todo:
                break

    def save_meta(self) -> None:
        write_file(self.path / "meta.json", json.dumps(self.meta, indent=2) + "\n")

    def save(self) -> None:
        """The report, then the record, so that a run that is "complete" there has its report."""
        write_file(self.path / "places.json", json.dumps(all_places(self.groups), indent=2) + "\n")
        write_file(self.path / "report.md", report(self.meta, self.groups))
        self.save_meta()
