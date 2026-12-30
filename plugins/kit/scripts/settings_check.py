"""The project's analysis settings and the decisions behind them (decisions spec §3.2, §3.3).

A new or changed setting in analysis/params.yml has a mark in its comment: the decision that sets it, (D-012), or
(proposed), (look), (technical), (moved) or (fact). The commit check and the final check of a task (lint_code.py) refuse
one without; the reminder at an edit (hook_rules.py) says so earlier. The commit check also refuses a decision that
replaces or changes another while something that names the other is missing from its list.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_log  # noqa: E402
import kit_params  # noqa: E402
import references  # noqa: E402
from code_scan import CODE_SUFFIXES, FILE_EXT, git_names  # noqa: E402
from decision_log import DECISIONS, RULES, Log  # noqa: E402
from kit_params import PLAIN_TABLE_SETTINGS, STARS, TABLE_SETTINGS, is_label  # noqa: E402
from kitlib import KitError  # noqa: E402

PARAMS = kit_params.PIPELINE.as_posix()
PROPOSED, LOOK, TECHNICAL, MOVED, FACT = WORDS = ("proposed", "look", "technical", "moved", "fact")
LEFT_OUT = (LOOK, TECHNICAL, MOVED, FACT)                     # the package's build leaves these out of the comments
KITS = {*TABLE_SETTINGS, *PLAIN_TABLE_SETTINGS, *STARS, "numbers_tex"}
SOURCE = re.compile(r"\bsource:\s*\S", re.I)
WHOLE, PART_OF_ONE = r"\d+(?:_\d{3})*", r"(?:[eE][+-]?\d+)?(?!\w|\.\d)"
IN_CODE = re.compile(rf"(?<![\w.])-?(?:{WHOLE}(?:\.\d*)?|\.\d+){PART_OF_ONE}")
IN_TEXT = re.compile(rf"(?<![\w.])-?(?:(?:\d{{1,3}}(?:,\d{{3}})+|{WHOLE})(?:\.\d*)?|\.\d+){PART_OF_ONE}")   # 1,000 too
NOTE = re.compile(r"\b(?:D|CLM)-\d{3,}(?:-\w+)?")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
QUOTED = re.compile(r"\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'")
READER = references.Reader()
MARK = re.compile(rf"\s*\(({'|'.join(WORDS)})\)")
SETTINGS_ITEM = re.compile(r"\bsettings?\s(?P<rest>.*)", re.I | re.S)      # an item of the list that names settings
NAMES_LIST = re.compile(r"`?\w+`?(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)`?\w+`?)*")


@dataclass(frozen=True)
class Setting:
    """One analysis setting: its value, line and comment, and its marks."""
    name: str
    value: object
    line: int
    about: str
    decisions: tuple[str, ...]
    words: tuple[str, ...]

    @property
    def marked(self) -> bool:
        return bool(self.decisions or self.words)


def is_file(value: object, folders: frozenset[str] | set[str]) -> bool:
    """Whether a value is a path or a file's name, or a list of them. folders: the project's top folders."""
    if isinstance(value, list):
        return bool(value) and all(is_file(v, folders) for v in value)
    if not isinstance(value, str):
        return False
    if FILE_EXT.search(value):
        return "/" in value or not re.search(r"\s", value)
    return "/" in value and not re.search(r"\s", value) \
        and (value[0] in "/~" or value.removeprefix("./").split("/")[0] in folders)


def settings(text: str | None, folders: frozenset[str] | set[str]) -> dict[str, Setting]:
    """The analysis settings of a parameter file's text: its entries but for files, labels and the kit's own."""
    if text is None or not kit_params.kits(text):
        return {}
    lines, out = text.removeprefix("﻿").splitlines(), {}
    for name, (value, n, about) in kit_params.read_text(text, PARAMS)[0].items():
        if value is None or is_label(name) or name in KITS or is_file(value, folders):
            continue
        first = n - 1
        while first and lines[first - 1].startswith("#"):
            first -= 1
        decided, words = [], []
        for line in lines[first:n - 1]:
            comment = " " + line.lstrip("#").strip()
            for a, b in READER.brackets(comment):
                decided += decision_log.numbers(comment[a:b])
            words += [w for _, _, w in references.word_brackets(comment, WORDS)]
        out[name] = Setting(name, value, n, about, tuple(dict.fromkeys(decided)), tuple(dict.fromkeys(words)))
    return out


def as_numbers(text: str) -> set[float]:
    """The numbers in a text, 1,000 as one thousand, and a percentage as a share too. A decision's number isn't one, and
    neither are a date's month and day."""
    text, out = ISO.sub(r"\1", NOTE.sub(" ", text)), set()
    for m in IN_TEXT.finditer(text):
        v = float(m.group().replace(",", "").replace("_", ""))
        out.add(v)
        if re.match(r"\s?(?:%|percent\b|per cent\b)", text[m.end():]):
            out.add(round(v / 100, 12))
    return out


def contains(text: str, value: object) -> bool:
    """Whether a text contains a value: a number as a number, a date in either form, another string by its words, and a
    list when it contains each item."""
    if isinstance(value, list):
        return bool(value) and all(contains(text, v) for v in value)
    if isinstance(value, bool):
        return False                               # "true" in a sentence says nothing of this setting
    if isinstance(value, (int, float)):
        return float(value) in as_numbers(text.replace("\N{MINUS SIGN}", "-"))
    said = str(value)
    if m := ISO.fullmatch(said):
        month, day = MONTHS[(int(m[2]) - 1) % 12], int(m[3])
        name = rf"(?:{month}|{month[:3]}\.?)"
        written = rf"\b{name}\s+{day},?\s+{m[1]}\b|\b{day}\s+{name},?\s+{m[1]}\b"
        return said in text or re.search(written, text) is not None
    words = re.findall(r"\w+", said.replace("_", " ").lower())
    return bool(words) and re.search(r"\b" + r"[\W_]+".join(map(re.escape, words)) + r"\b", text.lower()) is not None


class Removed:
    """The lines of code that a change takes out, read once for all its (moved) settings."""

    def __init__(self, read: Callable[[], list[str]]):
        self.read = read

    @cached_property
    def lines(self) -> list[str]:
        return self.read()

    @cached_property
    def numbers(self) -> dict[float, str]:
        """Each number in the lines, without its sign, with the first line that has it."""
        out: dict[float, str] = {}
        for line in self.lines:
            for m in IN_CODE.finditer(re.sub(r"(?<=\d)L\b", "", line)):
                out.setdefault(abs(float(m.group().replace("_", ""))), line.strip())
        return out

    @cached_property
    def strings(self) -> list[tuple[str, str]]:
        return [((a or b).replace("\\\\", "\\"), line.strip())
                for line in self.lines for a, b in QUOTED.findall(line)]

    def line(self, value: object) -> str | None:
        """The first line that has a value: a list's first item, when the lines have every item."""
        if isinstance(value, list):
            found = [self.line(v) for v in value]
            if not found or None in found:
                return None
            shown = [str(v).removeprefix("0") for v in value]      # .05 and 0.05
            return next((line.strip() for line in self.lines if all(v in line for v in shown)), found[0])
        if isinstance(value, bool):
            words = re.compile(r"\b(?:TRUE|T|True|true)\b" if value else r"\b(?:FALSE|F|False|false)\b")
            return next((line.strip() for line in self.lines if words.search(line)), None)
        if isinstance(value, (int, float)):
            return self.numbers.get(abs(float(value)))
        return next((line for text, line in self.strings if str(value) in text), None)


def with_mark(about: str, mark: str) -> str:
    """The comment with a mark in its place, for a refusal to show."""
    said = MARK.sub("", about)                                  # one where it doesn't count
    said = said if len(said) <= 80 else "..." + said[-77:]
    end = re.search(r"[\s.;,:]*$", said).start()
    return f"# {said[:end] if re.search(r'[^\W_]', said) else 'What it is and why'} ({mark})."


HOW = ("end its comment with (D-NNN), the decision that sets it, or (proposed), (look), (technical), (moved) or "
       "(fact), before the full stop")


def problems(before: dict[str, Setting], after: dict[str, Setting], log: Log,
             removed: Callable[[], list[str]]) -> dict[str, str]:
    """{setting: what is wrong} for the settings that are new or changed since `before`. removed: gives the code lines
    the same change takes out, called only when a mark needs them."""
    out, lines = {}, Removed(removed)
    gone = [s for n, s in before.items() if n not in after]
    for name, s in after.items():
        old = before.get(name)
        same = old is not None and old.value == s.value and type(old.value) is type(s.value)
        if same and (old.decisions, old.words) == (s.decisions, s.words):
            continue
        if not s.marked:
            if not same:
                out[name] = (f"{'is new' if old is None else f'changed from {old.value!r} to {s.value!r}'} and has no "
                             f"mark: {HOW}, as in \"{with_mark(s.about, PROPOSED)}\"{uncounted(s)}")
            elif old.decisions or PROPOSED in old.words:
                out[name] = (f"lost its mark ({', '.join(old.decisions) or PROPOSED}): name the decision that sets it "
                             f"now, or keep the mark{uncounted(s)}")
            continue
        wrong = wrong_marks(s, log, [] if same else gone, lines)
        if wrong is None and old is not None and not same and not s.words and set(s.decisions) <= set(old.decisions) \
                and not any(contains(log.entries[d].says(), s.value) for d in s.decisions):
            wrong = (f"changed from {old.value!r} to {s.value!r}, and {' and '.join(s.decisions)}, which it named "
                     f"before, doesn't say {s.value!r}: name the decision that does, or mark it (proposed) and ask the "
                     "user" + (". The kit can't look for true or false in a text, so mark it (proposed) in this commit "
                               "and name the decision in the next" if isinstance(s.value, bool) else ""))
        if wrong:
            out[name] = wrong
    return out


def uncounted(s: Setting) -> str:
    """What to say of a decision or a mark that the comment has where it doesn't count."""
    named = [d for d in decision_log.numbers(s.about) if d not in s.decisions] + \
        [w for w in MARK.findall(s.about) if w not in s.words]
    return f". ({named[0]}) counts only in brackets of its own, before the full stop and on the same line as the " \
           "word before it, which has to be one that can end the sentence" if named else ""


def wrong_marks(s: Setting, log: Log, gone: list[Setting], removed: Removed) -> str | None:
    """What is wrong with a setting's marks, or None."""
    for d in s.decisions:
        if d not in log.entries:
            return f"names {d}, which {DECISIONS} doesn't have"
        if log.replaced(d) and PROPOSED not in s.words:
            now = log.successors(d)
            return f"names {d}, {log.status(d)}: name {' or '.join(now) or 'the decision'} that sets it now, or mark " \
                   "it (proposed)"
    if FACT in s.words and not SOURCE.search(s.about):
        return "is marked (fact), and its comment doesn't say where the value comes from: write \"source: ...\" " \
               "before the mark"
    if MOVED in s.words and not any(g.value == s.value for g in gone) and removed.line(s.value) is None:
        return f"is marked (moved), and no line that this change takes out of the code has {s.value!r}: give it the " \
               "mark it needs"
    return None


# -- a decision that replaces or changes another (§3.3) --------------------------------------------------------------

@dataclass(frozen=True)
class Names:
    """What names a decision: settings, decisions in effect, and lines of "The design now"."""
    settings: tuple[str, ...]
    decisions: tuple[str, ...]
    design: tuple[str, ...]
    labels: tuple[str, ...] = ()                                # every design line's name

    def __bool__(self) -> bool:
        return bool(self.settings or self.decisions or self.design)


def naming(number: str, found: dict[str, Setting], log: Log, lines: list[decision_log.DesignLine] | None) -> Names:
    """What names a decision anywhere: in a setting's comment, a decision's text or title, or a design line."""
    return Names(tuple(n for n, s in found.items() if number in decision_log.numbers(s.about)),
                 tuple(e.id for e in log.in_effect() if e.id != number
                       and number in decision_log.numbers(f"{e.title}\n{e.text}")),
                 tuple(d.label for d in lines or [] if number in d.ids), tuple(d.label for d in lines or []))


def lines_named(what: str, labels) -> set[str]:
    """The design lines an item names: "Sample dates" isn't "Sample" too."""
    said, out = what.lower(), set()
    for label in sorted(filter(None, labels), key=len, reverse=True):
        if "design line" in what.lower() and label.lower() in said:
            out.add(label)
            said = said.replace(label.lower(), " ")
    return out


def words_named(what: str) -> set[str]:
    """The words of an item that can be a setting's name: those after "setting", and those in backticks."""
    m = SETTINGS_ITEM.search(what)
    return {*(re.findall(r"\w+", m["rest"]) if m else ()), *re.findall(r"`(\w+)`", what)}


def missing(entry: decision_log.Entry, names: Names) -> list[str]:
    """What names a decision that the entry replaces or changes, and is in no item of the entry's list."""
    said = [i.what for i in entry.rested or []]
    ids = {d for what in said for d in decision_log.numbers(what)}
    words = {w for what in said for w in words_named(what)}
    lines = {n for what in said for n in lines_named(what, names.labels)}
    return [f"setting {n}" for n in names.settings if n not in words] + \
        [n for n in names.decisions if n not in ids and n != entry.id and n not in entry.links] + \
        [f"design line {n}" for n in names.design if n not in lines]


def unanswered(now: decision_log.Entry, then: decision_log.Entry | None) -> list[str]:
    """The open items that left an entry's list, when the list got shorter and no item names the same things. Another
    decision that took the number in a merge isn't the same entry."""
    if then is None or (then.title, then.date) != (now.title, now.date) \
            or len(now.rested or []) >= len(then.rested or []):
        return []
    said, out = [i.what for i in now.rested or []], []
    named_now = {x for what in said for x in (*decision_log.numbers(what), *words_named(what))}
    for i in then.rested:
        named = {*decision_log.numbers(i.what), *words_named(i.what)}
        if i.word == "open" and i.what not in said and not (named and named <= named_now):
            out.append(i.what)
    return out


def _passed(number: str, now: Log, before: list[Log]) -> bool:
    """Whether the change is the pass over old decisions (§3.7) reaching this one: an entry each parent has, after its
    marker and up to the marker now."""
    rank = decision_log.rank
    return now.checked is not None and rank(number) <= rank(now.checked) and all(
        number in b.entries and (b.checked is None or rank(b.checked) < rank(number)) for b in before)


def list_problems(now: Log, before: list[Log], names: Callable[[str], Names]) -> list[str]:
    """What is wrong with the links the change adds to the decisions file: one that no parent's version of the entry
    has. names: what names a decision, as HEAD has it. The links of a pass over old decisions are left out: those of
    entries after the marker of each parent and up to the marker now. An open item can't leave its list unanswered."""
    out = []
    for e in now.entries.values():
        gone = unanswered(e, before[0].entries.get(e.id)) if before and not now.replaced(e.id) else []
        out += [f"{DECISIONS}:{e.line}: {e.id}: \"{what}\" was open and left the list: put it back with stays or "
                "changes, as the user says" for what in gone]
        new = [old for old in e.links if not any(b.entries.get(e.id) and old in b.entries[e.id].links for b in before)]
        if not new or _passed(e.id, now, before):
            continue
        where = f"{DECISIONS}:{e.line}: {e.id}"
        lacks = list(dict.fromkeys(m for old in new for m in missing(e, names(old))))
        if e.rested is None:
            what = f"; these name {'it' if len(new) == 1 else 'them'}: {', '.join(lacks)}" if lacks else \
                " (write \"- none found\" when the search finds nothing)"
            out.append(f"{where} {'replaces' if new[0] in e.replaces else 'changes'} {', '.join(new)} without a list "
                       f"\"**What rested on it:**\"{what}")
        elif lacks:
            out.append(f"{where}: \"What rested on it\" lacks {', '.join(lacks)}: show each to the user, and write "
                       "stays, changes or open")
    return out


@dataclass(frozen=True)
class Waiting:
    """What waits for the user or for Claude (§3.4). proposed: settings; to_apply: (what, why) for each setting,
    decision or design line that a later decision still has to reach; open: (decision, item)."""
    proposed: tuple[Setting, ...]
    to_apply: tuple[tuple[str, str], ...]
    open: tuple[tuple[str, decision_log.Item], ...]

    def __bool__(self) -> bool:
        return bool(self.proposed or self.to_apply or self.open)


def waiting(found: dict[str, Setting], log: Log, lines: list[decision_log.DesignLine] | None) -> Waiting:
    proposed = tuple(s for s in found.values() if PROPOSED in s.words)
    apply: dict[str, str] = {}
    for s in found.values():
        if PROPOSED not in s.words and (gone := [d for d in s.decisions if log.replaced(d)]):
            apply[f"setting {s.name}"] = f"names {gone[0]}, {log.status(gone[0])}"
    for d in lines or []:
        if gone := [i for i in d.ids if log.replaced(i)]:
            apply[f"design line {d.label}"] = f"names {gone[0]}, {log.status(gone[0])}"
    for e in log.in_effect():
        for item in e.rested or []:
            if item.word == "changes":
                for what in unapplied(e, item, found, log, lines or []):
                    apply.setdefault(what, f"{e.id} says it changes, and it doesn't show {e.id} yet")
    opened = tuple((e.id, i) for e in log.in_effect() for i in e.rested or [] if i.word == "open")
    return Waiting(proposed, tuple(apply.items()), opened)


def unapplied(e: decision_log.Entry, item: decision_log.Item, found: dict[str, Setting], log: Log,
              lines: list[decision_log.DesignLine]) -> list[str]:
    """The settings, design lines and decisions of a "changes" item that don't show the change yet. A setting or a
    design line shows it when it names this decision or a later one, and so does a decision that one of those changes or
    replaces. A proposed setting is on the user's list already."""
    since = decision_log.rank(e.id)

    def older(ids) -> bool:
        return max(map(decision_log.rank, ids), default=0) < since
    out = [f"design line {d.label}" for d in lines
           if d.label in lines_named(item.what, [x.label for x in lines]) and older(d.ids)]
    m = SETTINGS_ITEM.search(item.what)
    names = re.findall(r"\w+", n.group()) if m and (n := NAMES_LIST.match(m["rest"])) else []
    out += [f"setting {n}" for n in dict.fromkeys([*names, *re.findall(r"`(\w+)`", item.what)])
            if (s := found.get(n)) and PROPOSED not in s.words and older(s.decisions)]
    if re.match(r"(?:decisions?\s+)?D-\d", item.what, re.I):
        out += [f"decision {d}" for d in decision_log.numbers(item.what) if d in log.entries and d != e.id
                and not log.replaced(d) and older(who for who, _, _ in log.by.get(d, []))]
    return out


def now(project: Path) -> tuple[dict[str, Setting], Log, list[decision_log.DesignLine] | None]:
    """The settings, the decisions and the design lines on disk."""
    def text(rel: Path | str) -> str | None:
        path = project / rel
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    return settings(text(PARAMS), top_folders(project)), decision_log.read(project), \
        decision_log.design(text(RULES) or "")


# -- the change that git shows ---------------------------------------------------------------------------------------

REMOVED_FROM = (*(f"*{e}" for e in CODE_SUFFIXES), "*.sh")       # where a typed value can have been
NO_MARK = " and has no mark: "
GITHEAD = re.compile(r"GITHEAD_([0-9a-f]{40,64})")


def show(project: Path, spec: str) -> str | None:
    """The text git has at `rev:path` (":path" for the index), or None when it has none."""
    proc = subprocess.run(["git", "-C", str(project), "show", spec], capture_output=True)
    return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else None


def has_rev(project: Path, rev: str) -> bool:
    return subprocess.run(["git", "-C", str(project), "rev-parse", "-q", "--verify", f"{rev}^{{tree}}"],
                          capture_output=True).returncode == 0


def parents_of_the_commit(project: Path) -> list[str]:
    """HEAD, when there is a commit, and each branch the commit merges. A merge that commits on its own has no
    MERGE_HEAD yet when git runs its hook, but git names each branch in a variable, GITHEAD_<commit>."""
    merged = ["MERGE_HEAD"] if has_rev(project, "MERGE_HEAD") else \
        [m[1] for name in os.environ if (m := GITHEAD.fullmatch(name))]
    return [r for r in ("HEAD", *merged) if has_rev(project, r)]


def removed_lines(project: Path, *against: str) -> list[str]:
    """The lines that `git diff <against>` takes out of the project's code."""
    proc = subprocess.run(["git", "-C", str(project), "diff", "--no-ext-diff", "--no-color", "--no-textconv", "--text",
                           "-U0", "--no-renames", *against, "--", *REMOVED_FROM], capture_output=True)
    if proc.returncode != 0:
        raise KitError(f"git diff failed in {project}: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return [line[1:] for line in proc.stdout.decode("utf-8", "replace").split("\n")
            if line.startswith("-") and not line.startswith("--- ")]


def folders_of(names: list[str]) -> set[str]:
    return {n.split("/", 1)[0] for n in names if "/" in n}


def located(found: dict[str, str], after: dict[str, Setting]) -> list[str]:
    return [f"{PARAMS}:{after[n].line}: setting {n} {what}" for n, what in found.items()]


def staged(project: Path) -> list[str]:
    """What the commit check refuses in the staged settings and decisions. In a merge, only what is wrong against each
    parent. A project without a decisions file isn't checked."""
    touched = set(git_names(project, "diff", "--cached", "--name-only", "--no-renames", "-z"))
    if not touched & {PARAMS, DECISIONS.as_posix()}:
        return []
    decisions = show(project, f":{DECISIONS.as_posix()}")
    if decisions is None:
        return []
    log, out = Log(decisions), []
    parents = parents_of_the_commit(project)
    folders = folders_of(git_names(project, "ls-files", "-z")) | top_folders(project)
    if PARAMS in touched:
        after = settings(show(project, f":{PARAMS}"), folders)
        each = [problems(settings(show(project, f"{rev}:{PARAMS}"), folders), after, log,
                         lambda rev=rev: removed_lines(project, "--cached", rev)) for rev in parents] \
            or [problems({}, after, log, list)]
        out += located({n: what for n, what in each[0].items() if all(n in e for e in each[1:])}, after)
    if DECISIONS.as_posix() in touched:
        then = [Log(show(project, f"{rev}:{DECISIONS.as_posix()}") or "") for rev in parents]
        known = {_unplaced(p) for b in then for p in b.problems}
        out += [p for p in log.problems if _unplaced(p) not in known]
        if parents:
            had = settings(show(project, f"HEAD:{PARAMS}"), folders)
            lines = decision_log.design(show(project, f"HEAD:{RULES}") or "")
            out += list_problems(log, then, lambda d: naming(d, had, then[0], lines))
    return out


def _unplaced(problem: str) -> str:
    return re.sub(r":\d+: ", ": ", problem, count=1)


def changed(project: Path, base: str | None) -> list[str]:
    """The same for the settings on disk that changed since `base`. base None: only the marks that name a decision the
    file doesn't have, or a replaced one."""
    if not (project / DECISIONS).is_file() or not (project / PARAMS).is_file():
        return []
    log, folders = decision_log.read(project), top_folders(project)
    after = settings((project / PARAMS).read_text(encoding="utf-8", errors="replace"), folders)
    if base is None:
        found = {n: w for n, s in after.items() if s.decisions
                 and (w := wrong_marks(s, log, [], Removed(list))) and w.startswith("names ")}
    else:
        found = problems(settings(show(project, f"{base}:{PARAMS}"), folders), after, log,
                         lambda: removed_lines(project, base))
        found = {n: w for n, w in found.items() if not was_proposed(project, base, after[n], folders)}
    return located(found, after)


def was_proposed(project: Path, base: str, s: Setting, folders: set[str]) -> bool:
    """A true or false setting that names a decision now and that a commit since `base` had with this value, proposed:
    the two commits that `problems` asks for."""
    if not isinstance(s.value, bool) or not s.decisions:
        return False
    commits = git_names(project, "log", "-z", "--format=%H", f"{base}..HEAD", "--", PARAMS)
    then = (settings(show(project, f"{c}:{PARAMS}"), folders).get(s.name) for c in commits)
    return any(t is not None and t.value is s.value and PROPOSED in t.words for t in then)


def top_folders(project: Path) -> set[str]:
    return {p.name for p in project.iterdir() if p.is_dir()}


def unmarked(before: str, after: str, folders: set[str]) -> list[str]:
    """The settings that an edit of the parameter file leaves new or changed without a mark (hook_rules.py)."""
    found = problems(settings(before, folders), settings(after, folders), Log(""), list)
    return [n for n, what in found.items() if NO_MARK in what]
