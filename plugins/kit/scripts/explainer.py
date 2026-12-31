#!/usr/bin/env python3
"""Interactive pages that explain an idea with formulas (explainer spec).

  explainer.py new NAME [--project P]              notes/explainers/NAME.html from the kit's template, and the script
                                                   that computes the same results without the page's code
  explainer.py check NAME --out DIR [--project P]  the page's file, its formulas against that script, and the page in a
                                                   browser: every control dragged by mouse and by touch. Without
                                                   findings, sheets of images go to DIR, for Claude to look at

A page has two parts: the kit's (look, steps, handles), between marker lines, and the page's own (the object PAGE).
The check needs Chrome or Chromium: KIT_CHROME, or the first usual name on the PATH.
Exit: 0 no finding, 1 findings, 2 a problem with the files, the project or a program.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import html
import itertools
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import browser  # noqa: E402
from kitlib import PLUGIN_ROOT, KitError, find_project, load_config  # noqa: E402
from numbers_build import command, script_env  # noqa: E402
from numbers_emit import NUMBER_BODY  # noqa: E402

FOLDER = Path("notes") / "explainers"
TEMPLATES = PLUGIN_ROOT / "templates" / "explainer"
STAMP = "@@STAMP@@"
NAME = re.compile(r"[a-z][a-z0-9-]*")
BEGIN, END = "/* kit part: begin", "/* kit part: end */"
VERSION = 1  # of window.explainer, what this script reads
SIZES = {1200: 800, 900: 760, 390: 844}  # window widths and heights
TOUCH = 600  # narrower windows are phones
NEAR = 2.0  # pixels: a handle is at a place, a drawing has visibly changed
CLOSE = 0.05  # share of a setting's range: what a drag may miss the value by
RELATIVE, ABSOLUTE = 1e-4, 1e-6  # results that differ by more than both are different
LIMIT = 600  # seconds for the check script
MOST_SETTINGS = 6
OUTSIDE = (
    (
        re.compile(
            r"<(?:script|img|iframe|source|video|audio|embed|object|image|use|link)\b[^>]*?"
            r"\b(?:src|href|data|srcset|poster)\s*=\s*[\"']?(?!data:|#|[\"'>\s])",
            re.I,
        ),
        "a tag that loads a file",
    ),
    (re.compile(r"@import\b", re.I), "@import"),
    (re.compile(r"\burl\(\s*[\"']?(?!data:|#|[\"')\s])", re.I), "url() of a file"),
    (
        re.compile(
            r"\b(?:fetch|importScripts|sendBeacon)\s*\(|\bnew\s+(?:XMLHttpRequest|WebSocket|EventSource|Worker)\b"
            r"|\bimport\s*\(|^\s*import\s*(?:[\w$*{},\s]+?\bfrom\s*)?[\"']",
            re.M,
        ),
        "a request from the script",
    ),
)
NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?")
NO_NUMBER = r"\b(NaN|undefined|Infinity)\b|^null$"  # what a script writes for a number that isn't there


def content(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise KitError(f"{path} isn't UTF-8 text") from None


# -- the file --------------------------------------------------------------------------------------------------------


def parts(text: str) -> tuple[str, list[str]]:
    """The first marker's stamp, and the kit's part: its styles and its script."""
    found = re.findall(re.escape(BEGIN) + r"([^\n]*?)\*/\n(.*?)" + re.escape(END), text, re.S)
    if len(found) != 2:
        raise KitError(
            f"the page needs the kit's part twice, in its styles and in its script, each between "
            f"'{BEGIN} ... */' and '{END}'; found {len(found)}"
        )
    return found[0][0].strip(), [body for _, body in found]


def fingerprint(bodies: list[str]) -> str:
    return hashlib.sha256("\n".join(bodies).encode()).hexdigest()[:16]


def stamped(text: str) -> str:
    version = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    return text.replace(STAMP, f"kit {version}, {fingerprint(parts(text)[1])}", 1)


def check_file(text: str) -> tuple[list[str], list[str]]:
    """Findings and notes that need no browser."""
    findings = []
    for rx, what in OUTSIDE:
        for m in rx.finditer(text):
            findings.append(f"line {text.count(chr(10), 0, m.start()) + 1}: {what}; the page has to work on its own")
    stamp, bodies = parts(text)
    here, ours = fingerprint(bodies), fingerprint(parts((TEMPLATES / "page.html").read_text(encoding="utf-8"))[1])
    notes = []
    if stamp in ("", STAMP):
        findings.append("the kit's part has no version: `explainer.py new` makes a page, not a copy of the template")
    elif not stamp.endswith(here):
        findings.append("the kit's part was edited: put it back, and write what this page needs in its own part")
    elif here != ours:
        notes.append(f"the kit's part is from another version of the kit ({stamp.split(',')[0]})")
    return findings, notes


# -- what the page says about itself ---------------------------------------------------------------------------------

DESCRIBE = """(() => {
  const p = explainer.page, bare = o => JSON.parse(JSON.stringify(o ?? null));
  const words = html => {
    const d = document.createElement('div');
    d.innerHTML = html;
    return d.textContent.replace(/\\s+/g, ' ').trim();
  };
  const views = s => [[720, false], [340, true]].flatMap(size => Object.keys(s.layout(...size).views));
  return {
    version: explainer.version, title: p.title, note: p.note, about: bare(p.about), settings: bare(p.settings),
    start: bare(explainer.start), results: Object.keys(p.results(explainer.start)), views: Object.keys(p.views),
    controls: Object.fromEntries(Object.entries(p.controls).map(([k, c]) => [k, { view: c.view, label: c.label }])),
    steps: p.steps.map(s => ({
      name: s.name, title: s.title, words: words(s.html), controls: bare(s.controls), views: [...new Set(views(s))],
    })),
  };
})()"""


def at_step(i: int, page: dict) -> str:
    return f"step {i + 1} ({page['steps'][i]['name']})"


def check_plan(page: dict) -> list[str]:
    """What the page's object leaves out: what the user agreed, sources, and what each control does."""
    out = [
        f"about.{k} is empty"
        for k in ("question", "takeaway", "reader")
        if not str((page["about"] or {}).get(k) or "").strip()
    ]
    if not str(page.get("note") or "").strip():
        out.append("note is empty: the line under the title says where the numbers come from")
    for k, s in page["settings"].items():
        out += [f"setting {k} has no {f}" for f in ("name", "start", "from", "to", "source") if s.get(f) in (None, "")]
        if (
            all(isinstance(s.get(f), (int, float)) for f in ("start", "from", "to"))
            and not s["from"] <= s["start"] <= s["to"]
        ):
            out.append(f"setting {k} starts outside its range")
    if len(page["settings"]) > MOST_SETTINGS:
        out.append(f"{len(page['settings'])} settings: a page explains one idea, with at most {MOST_SETTINGS}")
    for i, step in enumerate(page["steps"]):
        for name, use in step["controls"].items():
            where = f"{at_step(i, page)}, control {name}"
            if name not in page["controls"]:
                out.append(f"{where}: no such control")
                continue
            if page["controls"][name]["view"] not in step["views"]:
                out.append(f"{where}: its view, {page['controls'][name]['view']}, isn't in this step")
            sets, changes, same = use.get("sets") or [], use.get("changes"), use.get("same")
            if not isinstance(changes, list) or not isinstance(same, dict):
                out.append(f"{where}: needs changes, a list of views, and same, with a reason for each view in it")
                continue
            out += [f"{where}: no setting {k}" for k in sets if k not in page["settings"]]
            if not sets or use.get("drag") not in ("x", "y", "xy"):
                out.append(f"{where}: needs sets, and drag as x, y or xy")
            out += [
                f"{where}: {v} is in neither changes nor same"
                for v in step["views"]
                if v not in changes and v not in same
            ]
            out += [f"{where}: {v} is in both changes and same" for v in changes if v in same]
            out += [f"{where}: {v} isn't in this step" for v in changes if v not in step["views"]]
            for v, why in same.items():
                if v not in step["views"] and v not in page["results"]:
                    out.append(f"{where}: {v}, in same, is neither a view of this step nor a result")
                if not str(why or "").strip() or " ".join(str(why).split()) not in step["words"]:
                    out.append(f"{where}: the step's text doesn't say why {v} stays the same ({why!r})")
    last = {k for use in page["steps"][-1]["controls"].values() for k in use.get("sets") or []}
    out += [f"the last step has no control for {k}" for k in page["settings"] if k not in last]
    return out


def printed(tex: str) -> tuple[float, float] | None:
    """The number a macro prints, and half its last digit."""
    bare = re.sub(r"\\ |[$\s]", "", tex.replace(r"\ensuremath{-}", "-").replace("--", "-").replace("−", "-"))
    if not re.fullmatch(rf"[+-]?{NUMBER_BODY}", bare, re.ASCII):
        return None
    plain = re.sub(r"\{,\}|\\,|,|\\%", "", bare)
    digits, _, power = plain.lower().partition("e")
    return float(plain), 0.5 * 10.0 ** (int(power or 0) - len(digits.partition(".")[2]))


def check_macros(project: Path, page: dict, start: dict) -> list[str]:
    """The settings whose start is a number of the paper, against numbers.tex."""
    out, macros = [], None
    for k, s in page["settings"].items():
        source = s.get("source")
        if not isinstance(source, dict):
            continue
        if macros is None:
            path = project / load_config(project)["numbers_tex"]
            if not path.is_file():
                raise KitError(f"{path} doesn't exist, and setting {k} takes its start from it")
            macros = dict(re.findall(r"^\\newcommand\{\\([A-Za-z]+)\}\{(.*)\}%", content(path), re.M))
        name, what, times = str(source.get("macro", "")).lstrip("\\"), str(source.get("is", k)), source.get("times", 1)
        if name not in macros:
            out.append(f"setting {k}: numbers.tex has no macro \\{name}")
        elif not isinstance(start.get(what), (int, float)):
            out.append(f"setting {k}: its source names {what}, which is neither a setting nor a result with a number")
        elif not isinstance(times, (int, float)):
            out.append(f"setting {k}: times in its source is {times!r}, not a number")
        elif (number := printed(macros[name])) is None:
            out.append(f"setting {k}: \\{name} prints {macros[name]!r}, not one number")
        elif abs(number[0] * times - start[what]) > number[1] * abs(times) * (1 + 1e-9):
            out.append(
                f"setting {k}: the page starts at {what} = {start[what]:g}, and \\{name} now prints {macros[name]}"
            )
    return out


# -- the formulas ----------------------------------------------------------------------------------------------------


RESULT = """(v => {
  try {
    const all = Object.entries(explainer.page.results(v));
    return Object.fromEntries(all.map(([k, r]) => [k, Number.isFinite(r) ? r : String(r)]));
  } catch (error) { return String(error); }
})"""


def points(settings: dict) -> list[dict]:
    """The start, and all combinations of a few values of each setting, its ends included."""
    few = len(settings) > 4
    values = {}
    for k, s in settings.items():
        low, high = s["from"], s["to"]
        some = {low, high, s["start"]} | (set() if few else {low + (high - low) / 3, low + (high - low) * 3 / 4})
        values[k] = sorted({round(v) if s.get("whole") else v for v in some})
    return [dict(zip(values, v)) for v in itertools.product(*values.values())]


def computed(project: Path, script: Path, at: list[dict]) -> list[dict]:
    """The check script's results at these points."""
    with tempfile.TemporaryDirectory(prefix="kit-explainer-") as folder:
        given, made = Path(folder) / "points.csv", Path(folder) / "results.csv"
        with given.open("w", newline="", encoding="utf-8") as fh:
            rows = csv.DictWriter(fh, list(at[0]))
            rows.writeheader()
            rows.writerows(at)
        rel = script.relative_to(project).as_posix()
        if script.suffix == ".R":
            run = command("r", rel)
        elif "python" in load_config(project)["languages"]:
            run = command("python", rel)
        else:
            run = [sys.executable, rel]
        if shutil.which(run[0]) is None:
            raise KitError(f"{rel} needs {run[0]}, which isn't on the PATH")
        code, told = finished([*run, str(given), str(made)], project, rel)
        if code != 0:
            raise KitError(f"{rel} failed (exit {code}):\n" + "\n".join(told.splitlines()[-30:]))
        if not made.is_file():
            raise KitError(f"{rel} exited 0 and wrote no results to the file in its second argument")
        rows = list(csv.DictReader(content(made).splitlines()))
    if len(rows) != len(at):
        raise KitError(f"{rel} wrote {len(rows)} rows for {len(at)} points")
    return rows


def finished(run: list[str], project: Path, rel: str) -> tuple[int, str]:
    """The exit code of a script and what it wrote. When it is cut short, the programs it started end too."""
    with subprocess.Popen(
        run,
        cwd=project,
        env=script_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    ) as process:
        try:
            told, _ = process.communicate(timeout=LIMIT)
        except BaseException as e:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            if isinstance(e, subprocess.TimeoutExpired):
                raise KitError(f"{rel} didn't finish within {LIMIT} seconds") from None
            raise
    return process.returncode, told


def check_formulas(project: Path, script: Path, page: dict, b: browser.Browser) -> list[str]:
    at = points(page["settings"])
    ours = b.js(f"{json.dumps(at)}.map({RESULT})")
    failed = [(v, r) for v, r in zip(at, ours) if isinstance(r, str)]
    if failed:
        return [f"results fails at {len(failed)} of {len(at)} points: at {told(failed[0][0])}, {failed[0][1]}"]
    out, theirs = [], computed(project, script, at)
    for name in page["results"]:
        broken = [(v, r.get(name, "undefined")) for v, r in zip(at, ours) if not isinstance(r.get(name), (int, float))]
        if broken:
            out.append(f"result {name} isn't a finite number at {told(broken[0][0])}: {broken[0][1]}")
            continue
        if name not in theirs[0]:
            out.append(f"{script.name} has no column for the result {name}")
            continue
        off = []
        for v, r, t in zip(at, ours, theirs):
            try:
                there = float(t[name])
            except (TypeError, ValueError):
                there = math.nan
            if not math.isfinite(there) or abs(r[name] - there) > max(ABSOLUTE, RELATIVE * abs(there)):
                off.append((v, r[name], t[name]))
        if off:
            v, r, t = off[0]
            out.append(
                f"result {name} differs from {script.name} at {len(off)} of {len(at)} points: at {told(v)} the page "
                f"has {r:g} and the script {t}"
            )
    return out


def told(values: dict) -> str:
    return ", ".join(f"{k} = {v:g}" for k, v in values.items())


# -- the page in a browser -------------------------------------------------------------------------------------------

CARD = "explainer.cards()[0]"
KNOB = """(id => {
  const c = explainer.cards()[0].handle(id).querySelector('.knob').getBoundingClientRect();
  return [c.x + c.width / 2, c.y + c.height / 2];
})"""
FRAME = """(() => {
  const r = document.querySelector('.card').getBoundingClientRect();
  return [r.x, r.y + scrollY, r.width, r.height];
})()"""
SHEET = """<!doctype html><meta charset="utf-8"><style>
body { margin: 12px; font: 20px sans-serif; width: max-content; }
body { display: grid; gap: 16px; align-items: start; grid-template-columns: repeat(ACROSS, max-content); }
figure { margin: 0; } figcaption { padding: 4px 0; }
</style>"""
SCROLL = "(y => { const top = scrollY; scrollBy(0, y - innerHeight / 2); return scrollY - top; })"
DRAWN = f"(views => Object.fromEntries(views.map(v => [v, {CARD}.drawing(v)])))"
SHOWN = f"(views => views.filter(v => {{ try {{ {CARD}.drawing(v); return true; }} catch {{ return false; }} }}))"
CLICK = "(q => document.querySelector(q).click())"
IDLE = "new Promise(r => { const t = setInterval(() => explainer.busy() || r(clearInterval(t) === undefined), 30); })"
PICTURE = """(() => {
  const r = document.querySelector('.stage svg').getBoundingClientRect();
  scrollBy(0, r.y + r.height / 2 - innerHeight / 2);
  const now = document.querySelector('.stage svg').getBoundingClientRect();
  return [now.x, now.y, now.width, now.height];
})()"""
TIP = "document.querySelector('.tip').hidden ? '' : document.querySelector('.tip').textContent"
RESULTS = f"""(names => {{
  const r = explainer.page.results({CARD}.values());
  return Object.fromEntries(names.map(k => [k, r[k]]));
}})"""
LOOK = """(start => {
  const card = explainer.cards()[0], svg = card.root.querySelector('svg'), frame = svg.getBoundingClientRect();
  const out = [], NOT_A_NUMBER = new RegExp(NO_NUMBER), place = e => e.getBoundingClientRect();
  const shown = e => {
    for (let n = e; n && n !== svg; n = n.parentNode) if (n.getAttribute('visibility') === 'hidden') return false;
    return true;
  };
  const all = q => [...svg.querySelectorAll(q)].filter(shown);
  const texts = all('text').map(e => ({ said: e.textContent, kind: e.classList, r: place(e) })).filter(t => t.said);
  const meet = (a, b, up = 3, down = 3) =>
    a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - down && b.top < a.bottom - up;
  texts.forEach((t, i) => {
    const { left, right, top, bottom } = t.r;
    if (left < frame.left - 1 || right > frame.right + 1 || top < frame.top - 1 || bottom > frame.bottom + 1)
      out.push(`the text "${t.said}" is partly outside its picture`);
    for (const o of texts.slice(i + 1)) if (meet(t.r, o.r)) out.push(`the texts "${t.said}" and "${o.said}" overlap`);
    if (NOT_A_NUMBER.test(t.said)) out.push(`the picture says "${t.said}"`);
    const within = r => left >= r.left && right <= r.right && top >= r.top - 3 && bottom <= r.bottom + 3;
    for (const r of all('rect.bar').map(place))
      if (r.width && meet(t.r, r) && !within(r))
        out.push(`the text "${t.said}" runs across the edge of a bar`);
    for (const e of all('.handle'))           // away from the start, a handle may cover the label of an axis
      if ((start || !t.kind.contains('tick')) && meet(place(e.querySelector('.knob')), t.r, 3, 1))
        out.push(`the handle "${e.getAttribute('aria-label')}" covers the text "${t.said}"`);
  });
  const { scrollWidth, clientWidth } = document.documentElement;        // on a phone, innerWidth grows with the page
  if (scrollWidth > clientWidth) out.push('the page is wider than the window');
  for (const [k, said] of Object.entries(card.say()))
    if (NOT_A_NUMBER.test(said)) out.push(`${k} is written as "${said}"`);
  const words = card.root.querySelector('.words').cloneNode(true);
  words.querySelectorAll('[data-v], .formula, .fixed').forEach(e => e.remove());
  return {
    out, say: Object.values(card.say()), title: card.root.querySelector('h2').textContent, words: words.textContent,
    pictures: texts.filter(t => !t.kind.contains('tick') && !t.kind.contains('fixed')).map(t => t.said),
  };
})""".replace("NO_NUMBER", json.dumps(NO_NUMBER))


def differs(a: str, b: str) -> bool:
    """Whether two drawings of a view differ visibly: in a text, in their parts, or by some pixels."""
    said, number = re.compile(r">([^<]+)<"), re.compile(r"-?\d+(?:\.\d+)?")
    if said.findall(a) != said.findall(b) or number.sub("#", a) != number.sub("#", b):
        return True
    return any(abs(float(x) - float(y)) >= NEAR for x, y in zip(number.findall(a), number.findall(b)))


class Tour:
    """One page in one browser, at each width: what is wrong with it, by the widths where it is."""

    def __init__(self, b: browser.Browser, address: str, page: dict, widths: tuple[int, ...] = tuple(SIZES)):
        self.b, self.address, self.page, self.widths = b, address, page, widths
        self.found: dict[str, list[int]] = {}
        self.where = ""  # what the check is doing, for an error of the page's script

    def add(self, what: str, width: int) -> None:
        if width not in self.found.setdefault(what, []):
            self.found[what].append(width)

    def findings(self) -> list[str]:
        return [f"{what} (at {', '.join(map(str, widths))} pixels)" for what, widths in self.found.items()]

    def run(self) -> list[str]:
        for width in self.widths:
            for i in range(len(self.page["steps"])):
                self.step(i, width)
        for i in range(len(self.page["steps"])):
            self.move(i, self.widths[0])
        return self.findings()

    def load(self, i: int, width: int, still: bool = True) -> bool:
        """Opens the page at this step. False when its script didn't get to its end."""
        self.where = at_step(i, self.page)
        self.b.open(f"{self.address}#{i + 1}", width, SIZES[width], still=still)
        there = self.b.js("typeof explainer === 'object'")
        if not self.heard(width) and not there:
            self.add(f"{self.where}: the page's script didn't get to its end", width)
        return there

    def heard(self, width: int) -> bool:
        """Adds what the page's script threw and asked for since the last time."""
        errors, requests, self.b.errors, self.b.requests = self.b.errors, self.b.requests, [], []
        for e in errors:
            self.add(f"{self.where}: the page's script failed: {e}", width)
        for url in requests:
            self.add(f"{self.where}: the page asked for {url[:200]}; it has to work on its own", width)
        return bool(errors)

    def step(self, i: int, width: int) -> None:
        if not self.load(i, width):
            return
        uses = self.page["steps"][i]["controls"]
        try:
            self.look(width, start=True)
            if width >= TOUCH:
                self.hover(width)
            elif uses:
                name = next(iter(uses))
                if self.b.js(f"{KNOB}({json.dumps(name)})")[1] + 13 > SIZES[width]:
                    self.add(f"{self.where}: the reader has to scroll to see its first handle, {name}", width)
        except browser.PageError as e:
            self.add(f"{self.where}: the page's script failed: {e}", width)
        self.heard(width)
        for name, use in uses.items():
            try:
                self.control(i, name, use, width)
            except browser.PageError as e:
                self.add(f"{self.where}: the page's script failed: {e}", width)
                self.load(i, width)
            self.heard(width)

    def look(self, width: int, start: bool = False) -> None:
        """The words and numbers on the screen now."""
        seen = self.b.js(f"{LOOK}({json.dumps(start)})")
        for what in seen["out"]:
            self.add(f"{self.where}: {what}", width)
        given = {n for said in seen["say"] for n in NUMBER.findall(said)}
        for said in seen["pictures"]:
            for n in NUMBER.findall(said):
                if n not in given:
                    self.add(
                        f'{self.where}: the picture says "{said}", and {n} is no setting or result as `show` writes '
                        "it; a number that no setting changes needs { fixed: true }",
                        width,
                    )
        if not start:  # the words are the same whatever the settings
            return
        for n in NUMBER.findall(seen["title"]):
            self.add(f"{self.where}: the title has {n} in it; write it in words, or put it in the text", width)
        for n in NUMBER.findall(seen["words"]):
            self.add(
                f'{self.where}: the text has {n} typed in it; write it as <b data-v=...>, or in class="fixed" when no '
                "setting changes it",
                width,
            )

    def hover(self, width: int) -> None:
        """The mouse over the whole picture, for the views that write the numbers at a place."""
        x, y, w, h = self.b.js(PICTURE)
        for i, j in itertools.product(range(1, 12), range(1, 8)):
            self.b.point(x + w * i / 12, y + h * j / 8)
            said = self.b.js(TIP)
            if re.search(NO_NUMBER, said):
                self.add(f'{self.where}: with the mouse over it, the picture says "{said}"', width)
        self.b.js("scrollTo(0, 0)")

    def move(self, i: int, width: int) -> None:
        """From this step's settings at their far ends to the next step, or back to the start, with motion on."""
        ends = {}
        for use in self.page["steps"][i]["controls"].values():
            for k in use["sets"]:
                s = self.page["settings"][k]
                ends[k] = s["to"] if s["start"] != s["to"] else s["from"]
        if not ends or not self.load(i, width, still=False):
            return
        last = i == len(self.page["steps"]) - 1
        self.where += ", on the way back to the start" if last else ", on the way to the next step"
        try:
            self.b.js(f"{CARD}.use({json.dumps(ends)})")
            self.b.js(f"{CLICK}({json.dumps('.undo' if last else '.next')})")
            self.b.js(IDLE)
            if self.b.js(f"{CARD}.values()") != self.page["start"]:
                self.add(f"{self.where}: the settings don't get there", width)
        except browser.PageError as e:
            self.add(f"{self.where}: the page's script failed: {e}", width)
        self.heard(width)

    def control(self, i: int, name: str, use: dict, width: int) -> None:
        b, page, me = self.b, self.page, json.dumps(name)
        where = self.where = f"{at_step(i, page)}, control {name}"
        shown = b.js(f"{SHOWN}({json.dumps(page['steps'][i]['views'])})")  # a layout may leave a view out
        drawings = f"{DRAWN}({json.dumps(shown)})"
        results = f"{RESULTS}({json.dumps([k for k in use['same'] if k in page['results']])})"
        back = f"{CARD}.use(explainer.start)"
        b.js(back)
        first, steady, moved = b.js(drawings), b.js(results), set()
        for k in use["sets"]:
            s = page["settings"][k]
            for target in (s["from"], (s["from"] + s["to"]) / 2, s["to"]):
                self.where = f"{where}, {k} = {target:g}"
                b.js(f"{CARD}.use({json.dumps({k: target})})")
                goal, value = b.js(f"{KNOB}({me})"), b.js(f"{CARD}.values()[{json.dumps(k)}]")
                b.js(back)
                if value == page["start"][k]:
                    continue
                here = b.js(f"{KNOB}({me})")
                scrolled = b.js(f"{SCROLL}({(here[1] + goal[1]) / 2})")  # both ends of the drag on the screen
                here, goal, top = [here[0], here[1] - scrolled], [goal[0], goal[1] - scrolled], b.js("scrollY")
                b.drag(here, goal, touch=width < TOUCH)
                self.where = f"{at_step(i, page)}, {name} dragged to {k} = {value:g}"
                self.heard(width)
                at, got = b.js(f"{KNOB}({me})"), b.js(f"{CARD}.values()[{json.dumps(k)}]")
                if b.js("scrollY") != top:
                    self.add(f"{where}: dragging it scrolls the page", width)
                elif math.dist(at, goal) > NEAR:
                    self.add(
                        f"{where}: dragged to where {k} is {value:g}, the handle is {math.dist(at, goal):.0f} pixels "
                        "away (its `set` and `at` don't match)",
                        width,
                    )
                elif abs(got - value) > CLOSE * (s["to"] - s["from"]):
                    self.add(f"{where}: dragged to where {k} is {value:g}, {k} is {got:g}: it doesn't set {k}", width)
                self.look(width)
                now = b.js(drawings)
                moved |= {v for v in shown if differs(now[v], first[v])}
                for v in shown:
                    if v in use["same"] and now[v] != first[v]:
                        self.add(f"{where}: {v} should stay the same and changes", width)
                for r, value_now in b.js(results).items():
                    if not math.isclose(value_now, steady[r], rel_tol=1e-9, abs_tol=1e-12):
                        self.add(f"{where}: the result {r} should stay the same and changes", width)
                b.js(back)
        self.where = where
        for v in use["changes"]:
            if v in shown and v not in moved:
                self.add(f"{where}: {v} should change and doesn't, at either end of the range or halfway", width)
        self.key(name, use, where, width)
        b.js(back)

    def key(self, name: str, use: dict, where: str, width: int) -> None:
        """An arrow key changes a setting, and the opposite one changes it back. Up and down are for the second one."""
        across, up = ("ArrowRight", "ArrowLeft"), ("ArrowUp", "ArrowDown")
        sets = use["sets"]
        keys = (
            [(sets[0], across), (sets[1], up)] if len(sets) > 1 else [(sets[0], up if use["drag"] == "y" else across)]
        )
        values = f"{CARD}.values()"
        self.b.js(f"{CARD}.handle({json.dumps(name)}).focus({{preventScroll: true}})")
        for k, (there, again) in keys:
            was, s = self.b.js(values), self.page["settings"][k]
            one = s.get("step") or (s["to"] - s["from"]) / 50
            if was[k] + (max(1, round(one)) if s.get("whole") else one) > s["to"]:  # it would stop at the end
                there, again = again, there
            self.b.key(there)
            now = self.b.js(values)
            self.b.key(again)
            if now[k] == was[k] or any(abs(v - was[n]) > 1e-9 for n, v in self.b.js(values).items()):
                self.add(f"{where}: an arrow key doesn't change {k} and back", width)

    def images(self, out: Path, name: str) -> list[Path]:
        """Sheets to look at: the whole page, light and dark; each step on a phone; each control at both ends."""
        for old in out.glob(f"{name}-*.png"):
            if re.fullmatch(r"(page|dark|phone|ends)(-\d+)?", old.stem.removeprefix(f"{name}-")):
                old.unlink()
        sheets = []
        with tempfile.TemporaryDirectory(prefix="kit-explainer-") as folder:
            phone, ends = [], []
            for width in (1200, 390):
                for i, step in enumerate(self.page["steps"]):
                    self.b.open(f"{self.address}#{i + 1}", width, SIZES[width])
                    if width == 390:
                        phone.append((at_step(i, self.page), self.card(Path(folder) / f"{len(phone)}-phone.png")))
                        continue
                    for control, use in step["controls"].items():
                        for k, end in itertools.product(use["sets"], ("from", "to")):
                            value = self.page["settings"][k][end]
                            self.b.js(f"{CARD}.use({json.dumps({k: value})})")
                            label = f"{at_step(i, self.page)}: {control}, {k} = {value:g}"
                            ends.append((label, self.card(Path(folder) / f"{len(ends)}.png")))
                            self.b.js(f"{CARD}.use(explainer.start)")
            for kind, dark in (("page", False), ("dark", True)):
                self.b.open(f"{self.address}#all", 1200, SIZES[1200], dark=dark)
                sheets.append(out / f"{name}-{kind}.png")
                self.b.image(sheets[-1], whole=True)
            for kind, pictures, across, most in (("phone", phone, 5, 5), ("ends", ends, 2, 6)):
                for n in range(0, len(pictures), most):
                    sheets.append(out / f"{name}-{kind}{f'-{n // most + 1}' if len(pictures) > most else ''}.png")
                    self.sheet(sheets[-1], pictures[n : n + most], across, Path(folder) / "sheet.html")
        return sheets

    def card(self, path: Path) -> Path:
        self.b.image(path, clip=self.b.js(FRAME))
        return path

    def sheet(self, path: Path, pictures: list[tuple[str, Path]], across: int, page: Path) -> None:
        cells = "".join(
            f'<figure><figcaption>{html.escape(label)}</figcaption><img src="{p.as_uri()}"></figure>'
            for label, p in pictures
        )
        page.write_text(SHEET.replace("ACROSS", str(across)) + cells, encoding="utf-8")
        self.b.open(page.as_uri(), 1200, 800)
        size = self.b.js("[0, 0, document.body.offsetWidth + 24, document.body.offsetHeight + 24]")
        self.b.image(path, clip=size)


# -- the commands ----------------------------------------------------------------------------------------------------


def files(project: Path, name: str) -> tuple[Path, Path]:
    if not NAME.fullmatch(name):
        raise KitError(f"{name!r}: a page's name has lower-case letters, digits and hyphens, and starts with a letter")
    folder = project / FOLDER
    page, scripts = folder / f"{name}.html", [folder / f"{name}_check{s}" for s in (".py", ".R")]
    there = [s for s in scripts if s.is_file()]
    if len(there) == 2:
        raise KitError(f"two check scripts for {name}: keep one of {there[0].name} and {there[1].name}")
    language = "r" if load_config(project)["languages"] == ["r"] else "python"
    return page, there[0] if there else scripts[language == "r"]


def new(project: Path, name: str) -> int:
    page, script = files(project, name)
    for path in (page, script):
        if path.exists():
            raise KitError(f"{path} exists")
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(stamped((TEMPLATES / "page.html").read_text(encoding="utf-8")), encoding="utf-8")
    shutil.copyfile(TEMPLATES / f"page_check{script.suffix}", script)
    print(f"{page.relative_to(project)}\n{script.relative_to(project)}")
    print(f"A finished page to read first: {TEMPLATES / 'example.html'}")
    return 0


def check(project: Path, name: str, out: Path) -> int:
    page, script = files(project, name)
    for path in (page, script):
        if not path.is_file():
            raise KitError(f"{path} doesn't exist")
    out = out.resolve()
    if out.is_relative_to(project.resolve()):
        raise KitError(f"--out {out} is inside the project: the images are only to look at, so give a scratch folder")
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise KitError(f"--out {out}: {e.strerror}") from None
    if not os.access(out, os.W_OK | os.X_OK):
        raise KitError(f"--out {out}: no permission to write there")
    allowed = load_config(project).get("publish_pages", True)
    findings, notes = check_file(content(page))
    images: list[Path] = []
    stopped = None
    try:
        images = in_browser(project, page, script, out, findings)
    except Exception as e:  # also a mistake in this script: what was found so far is printed first
        stopped = e
    if findings:
        print("\n".join(findings))
    elif stopped:
        print("nothing found before the check stopped")
    else:
        print(f"{name}: no findings. Look at each image:\n" + "\n".join(map(str, images)))
    for n in notes:
        print("note:", n)
    off = "turned off in .claude/research.yml (publish_pages)"
    print("publishing:", "only when the user asks" if allowed else off)
    if isinstance(stopped, KitError):
        raise KitError(f"the check stopped, and the page is not fully checked: {stopped}")
    if stopped:
        raise stopped
    return 1 if findings else 0


def in_browser(project: Path, page: Path, script: Path, out: Path, findings: list[str]) -> list[Path]:
    """Adds to the findings what needs the page's script; the images, when there are no findings at all."""
    program = browser.find()
    if program is None:
        raise KitError(
            "no Chrome or Chromium on the PATH (or in KIT_CHROME), so the formulas, the controls and the look "
            "of the page were not checked"
        )
    with browser.Browser(program) as b:
        address = page.resolve().as_uri()
        b.open(f"{address}#1", 1200, SIZES[1200])
        if b.errors or not b.js("typeof explainer === 'object'"):
            findings.append("the page's script failed: " + (b.errors[0] if b.errors else "it didn't get to its end"))
            return []
        try:
            about = b.js(DESCRIBE)
            if about["version"] != VERSION:
                raise KitError(
                    f"the page was made for another version of this check ({about['version']}, not {VERSION})"
                )
            plan = check_plan(about)
            findings += plan
            if plan:
                return []
            start = b.js("({...explainer.start, ...explainer.page.results(explainer.start)})")
            findings += check_macros(project, about, start)
            findings += check_formulas(project, script, about, b)
            tour = Tour(b, address, about)
            try:
                tour.run()
            finally:
                findings += tour.findings()
        except browser.PageError as e:
            findings.append(f"the page's script failed: {e}")
        return [] if findings else tour.images(out, page.stem)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    for c in ("new", "check"):
        p = sub.add_parser(c)
        p.add_argument("name")
        p.add_argument("--project", type=Path, default=Path("."))
        if c == "check":
            p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        return new(project, a.name) if a.command == "new" else check(project, a.name, a.out)
    except KitError as e:
        print(f"explainer: {e}", file=sys.stderr)
        return 2
    except Exception:  # a mistake in this script is no finding about the page
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # stopped from outside: the browser and the folders go too
    sys.exit(main())
