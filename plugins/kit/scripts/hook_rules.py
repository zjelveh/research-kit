#!/usr/bin/env python3
"""The kit's reminders (kit hooks spec §3): before a file edit, a web search or a skill (PreToolUse), and after a shell
command that may have downloaded a file (PostToolUse on Bash).

A rule that matches stops the action once (§3.2): Claude Code refuses the call with the rule's reason, and the rule is
marked as shown for that session and agent, so Claude's second attempt passes. A note arrives only after the tool has
run, so it could never keep an action from happening; a stop can. Run by `kit pre-tool` and `kit post-bash` with the
hook's JSON on stdin. It prints at most one JSON answer and always exits 0: a rule that breaks never stops an action
(§3.5). Whether the action is in a kit project is decided with the standard library alone, since this runs on every
edit; each rule imports the kit's modules only when it applies."""
from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

CONFIG_REL = Path(".claude") / "research.yml"
FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit"})
EVENTS = {"pre-tool": "PreToolUse", "post-bash": "PostToolUse"}
OUTPUT_MAX = 9500            # Claude Code cuts a hook's strings at 10,000 characters
KEEP_S = 7 * 86400           # marks of sessions this old are deleted
LOCK_WAIT_S = 3              # of the 10 s that hooks.json gives the hook

# The reasons Claude reads. They are public text: no person and no project.
PROSE = ("Paper prose: show it to the user and get approval before applying it (a section in context or a before/after, "
         "one section per ask; /kit:writing for drafting). If the user already approved this text, apply it again.")
NUMBERS = ("This adds a typed number to the paper ({found}). Paper numbers come from the numbers file (/kit:numbers); "
           "the commit check may refuse a typed one.")
CODE = ("New code file: run /kit:code first (reuse the project's library, thin drivers, typed values in the parameters "
        "file, the near-copy check), then write it again.")
CODE_RULES = ("This change breaks the kit's code rules (/kit:code, \"Comments and names\"):\n{found}\nIf it is a real "
              "exception, end the line with `# allowed: <reason>` (`# literal: <reason>` for a settings word) and make "
              "the change again.")
COPY = ("No stored copy of {key}: store the source with /kit:lit (sources.py add), or record why it can't be stored "
        "(sources.py none), then make the change again.")
DOWNLOAD = "You downloaded {path}. Store it now with /kit:lit (sources.py add), so the project keeps a copy."
SEARCH = ("Searches for sources (papers, laws, court opinions, reports) go through /lit:search; the deep-research skill "
          "runs only when the user asks for it by name. If this search isn't for sources, run it again.")
SETTING = ("A new or changed analysis setting needs a mark at the end of its comment, before the full stop: {found}. Use "
           "(D-NNN) for the decision whose text gives this value, or (proposed) for your own choice, which the user "
           "sees until they decide. /kit:code has the other marks. If the choice can change a result, ask the user "
           "first. Then make the change again.")
LAYOUT = ("Tables and figures start in /kit:tables or /kit:figures: read their idioms, agree the comparison and the "
          "message with the user, and let the user choose the idiom before drafting or changing a layout. If that's "
          "done, make the change again.")
BROKEN = "research-kit: the {rule} reminder couldn't run ({error}); the action went ahead without it."
UNSET = "research-kit: the reminders couldn't run ({error}); the action went ahead without them."
UNMARKED = " (research-kit couldn't record that this reminder was shown, so it may come again: {error})"


class ConfigProblem(Exception):
    """The project's .claude/research.yml can't be read: said once per session for all the rules that need it."""


def text_of(data: dict, key: str) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ""


def kit_project(start: Path) -> Path | None:
    """The kit project that holds a folder (symlinks resolved, as kitlib.find_project does), or None."""
    try:
        cur = start.resolve()
    except (OSError, RuntimeError):
        return None
    for folder in (cur, *cur.parents):
        if (folder / CONFIG_REL).is_file():
            return folder
    return None


def clean_id(value: object, empty: str) -> str:
    """An id as part of a file name: letters, digits, - and _ only, so it can't climb out of the marks folder."""
    return re.sub(r"[^A-Za-z0-9_-]", "", value if isinstance(value, str) else "") or empty


class Action:
    """One tool call, read from the hook's input, with what the rules ask of it worked out once."""

    def __init__(self, data: dict, event: str):
        self.event = event
        self.tool = text_of(data, "tool_name")
        given = data.get("tool_input")
        self.input = given if isinstance(given, dict) else {}
        self.cwd = text_of(data, "cwd") or os.environ.get("CLAUDE_PROJECT_DIR", "")
        self.session = clean_id(data.get("session_id"), "unknown")
        self.agent = clean_id(data.get("agent_id"), "unknown") if data.get("agent_id") else "main"
        self.path = self.file_path()
        start = self.start()
        self.project = kit_project(start) if start else None
        self._config: dict | ConfigProblem | None = None

    def file_path(self) -> Path | None:
        """The file that Edit, Write or MultiEdit changes, absolute."""
        name = text_of(self.input, "file_path") if self.tool in FILE_TOOLS else ""
        if not name:
            return None
        path = Path(name).expanduser()
        return path if path.is_absolute() else Path(self.cwd or os.getcwd()) / path

    def start(self) -> Path | None:
        """The folder that decides the project (§3.1): a changed file's folder, or the nearest one above it that
        exists; else the input's cwd, else the session's project."""
        if self.tool in FILE_TOOLS:
            if self.path is None:
                return None
            folder = self.path.parent
            while not folder.is_dir() and folder != folder.parent:
                folder = folder.parent
            return folder
        return Path(self.cwd) if self.cwd else None

    @property
    def config(self) -> dict:
        if self._config is None:
            from kitlib import KitError, load_config
            try:
                self._config = load_config(self.project)
            except KitError as e:
                self._config = ConfigProblem(str(e))
        if isinstance(self._config, ConfigProblem):
            raise self._config
        return self._config

    @cached_property
    def rel(self) -> str | None:
        """The changed file's path from the project's folder, or None for no file or one outside it."""
        return relative(self.path, self.project) if self.path and self.project else None

    @cached_property
    def library(self) -> list[str] | None:
        """The project's library folders, or None when one is missing: no rule refuses an edit for that."""
        from code_scan import library_folders
        from kitlib import KitError
        try:
            return library_folders(self.project, self.config)
        except KitError:
            return None

    @cached_property
    def paper(self) -> Path:
        return (self.project / self.config["paper_dir"]).resolve()

    @cached_property
    def paper_rel(self) -> str | None:
        """The changed file's path from paper_dir, or None for a file outside it."""
        return relative(self.path, self.paper) if self.path else None

    @cached_property
    def is_paper(self) -> bool:
        """Whether the changed file is one the paper gate reads: under paper_dir, matched by lint.paper.globs."""
        if self.rel is None or self.paper_rel is None:
            return False
        from kitlib import glob_to_regex
        return any(glob_to_regex(g).match(self.paper_rel) for g in self.config["lint"]["paper"]["globs"])

    @cached_property
    def texts(self) -> tuple[str, str] | None:
        return edit_texts(self.tool, self.input, self.path) if self.path else None

    @cached_property
    def lint(self) -> tuple[list, list] | None:
        """The number check's findings in a paper edit's before and after texts, or None when it can't scan either
        (often a half-made edit): rules 1 and 2 then say nothing, and the commit gate reads the file later."""
        from lint_numbers import LintParseError, lint_text
        before, after = self.texts
        try:
            return lint_text(before, self.paper_rel), lint_text(after, self.paper_rel)
        except LintParseError:
            return None


def relative(path: Path, folder: Path) -> str | None:
    try:
        return path.resolve().relative_to(folder.resolve()).as_posix()
    except (ValueError, OSError, RuntimeError):
        return None


def edit_texts(tool: str, given: dict, path: Path) -> tuple[str, str] | None:
    """(before, after) of a file edit (§3.3): the file on disk, or empty for a new file; and the change applied in
    memory. None leaves the edit alone: a file that isn't UTF-8, or an Edit the tool will refuse anyway (old_string
    missing, or there more than once without replace_all). Line ends are read as \\n alone, as Claude sees the file,
    so an old_string of several lines is found in a file with \\r\\n ends."""
    try:
        if path.is_file():
            with path.open(encoding="utf-8", newline=None) as fh:
                before = fh.read()
        else:
            before = ""
    except (OSError, UnicodeDecodeError):
        return None
    if tool == "Write":
        content = given.get("content")
        return (before, content) if isinstance(content, str) else None
    edits = [given] if tool == "Edit" else given.get("edits")
    if not isinstance(edits, list):
        return None
    after = before
    for e in edits:
        old, new = (e.get("old_string"), e.get("new_string")) if isinstance(e, dict) else (None, None)
        if not isinstance(old, str) or not isinstance(new, str):
            return None
        every = e.get("replace_all") is True
        n = after.count(old)
        if n == 0 or (n > 1 and not every):
            return None
        after = after.replace(old, new) if every else after.replace(old, new, 1)
    return before, after


# -- rule 1's prose words --------------------------------------------------------------------------------------------

# The commands whose required arguments carry prose: name -> (how many required arguments, which of them are prose).
# Every other command's arguments are dropped, and so are optional arguments. \item takes none: the text after it is
# read as any text is. \href's second argument is prose too, but it is read with the inline code (lint_numbers'
# RAW_INLINE_CMDS), since its first, the link, is read literally: a % in a link starts no comment.
TEXT_COMMANDS: dict[str, tuple[int, frozenset]] = {
    **dict.fromkeys(["emph", "textbf", "textit", "textrm", "textsf", "texttt", "textsc", "textsl", "textup", "textmd",
                     "textnormal", "underline"], (1, frozenset({0}))),
    **dict.fromkeys(["part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph"],
                    (1, frozenset({0}))),
    "caption": (1, frozenset({0})), "footnote": (1, frozenset({0})), "title": (1, frozenset({0})),
    "text": (1, frozenset({0})), "mbox": (1, frozenset({0})),
    "item": (0, frozenset()),
}
_PROSE_STOP = re.compile(r"[%\\{}$]")
_CONTROL_WORD = re.compile(r"\\([A-Za-z]+)")
_COMMAND_OR_COMMENT = re.compile(r"[\\%]")
_WORD = re.compile(r"[^\W\d_]+")


class _Prose:
    """One pass over a LaTeX text that keeps its prose: the text outside commands, and the prose arguments of
    TEXT_COMMANDS. Comments, math, command names, optional arguments and every other command's arguments are
    dropped; so are the environments lint_numbers skips whole (math, code, drawings), the inline code and links it
    reads literally (`raw`), and what \\iffalse hides, as it skips it (`conditionals` are the TeX conditionals that
    nest inside)."""

    def __init__(self, text: str, whole: frozenset, raw: frozenset, conditionals: frozenset):
        self.t, self.n, self.whole, self.raw, self.out = text, len(text), whole, raw, []
        self.conditionals = conditionals

    def scan(self, i: int, closer: str = "") -> int:
        """Read prose from i until the closing brace (when `closer` is "}") or the end; the index past it."""
        t = self.t
        while i < self.n:
            m = _PROSE_STOP.search(t, i)
            if m is None:
                self.out.append(t[i:])
                return self.n
            self.out.append(t[i:m.start()])
            i, c = m.start(), m.group()
            if c == "%":
                i = self.eol(i)
            elif c == "{":
                i = self.scan(i + 1, "}")
            elif c == "}":
                if closer:
                    return i + 1
                i += 1
            elif c == "$":
                i = self.math_end(i)
            else:
                i = self.command(i)
        return self.n

    def command(self, i: int) -> int:
        t = self.t
        m = _CONTROL_WORD.match(t, i)
        if m is None:                                   # a control symbol: \%, \&, \\, \(, \[ ...
            nxt = t[i + 1:i + 2]
            if nxt == "(":
                return self.find(i + 2, "\\)")
            if nxt == "[":
                return self.find(i + 2, "\\]")
            if nxt == "\\":                             # a line break, with its own optional [2pt]
                return self.skip_options(i + 2 + (t[i + 2:i + 3] == "*"))
            return i + 2
        name, j = m.group(1), m.end()
        j += t[j:j + 1] == "*"
        if name in ("begin", "end"):
            return self.environment(name, j)
        if name in self.raw:
            return self.literal(name, j)
        if name == "iffalse":
            return self.skip_iffalse(j)
        if name in TEXT_COMMANDS:
            count, prose = TEXT_COMMANDS[name]
            j = self.skip_options(j)
            for k in range(count):
                g = self.skip_space(j)
                if t[g:g + 1] != "{":
                    break
                j = self.scan(g + 1, "}") if k in prose else self.skip_group(g)
            return j
        return self.skip_args(j)

    def literal(self, name: str, j: int) -> int:
        """Past inline code or a link, read literally as lint_numbers reads it: \\verb|..|, \\lstinline[..]|..| or
        {..}, \\mintinline{lang}|..| or {..}, \\Sexpr{..}, \\code{..}, \\url{..}, and \\href's link, whose second
        argument is prose."""
        t = self.t
        if name == "verb":
            return self.delimited(j)
        if name in ("Sexpr", "code"):
            g = self.skip_space(j)
            return self.braced(g) if t[g:g + 1] == "{" else j
        if name == "href":
            g = self.skip_space(self.skip_options(j))
            if t[g:g + 1] != "{":
                return j
            j = self.braced(g)
            g = self.skip_space(j)
            return self.scan(g + 1, "}") if t[g:g + 1] == "{" else j
        if name != "url":
            j = self.skip_options(j)
            if name == "mintinline":
                g = self.skip_space(j)
                j = self.skip_group(g) if t[g:g + 1] == "{" else j
        while j < self.n and t[j] in " \t":
            j += 1
        return self.braced(j) if t[j:j + 1] == "{" else self.delimited(j)

    def skip_iffalse(self, j: int) -> int:
        """Past the \\fi that closes an \\iffalse, nested conditionals counted. As in TeX, an \\else at its level ends
        the skip, since that branch is typeset."""
        t, depth = self.t, 0
        while True:
            m = _COMMAND_OR_COMMENT.search(t, j)
            if m is None:
                return self.n
            j = m.start()
            if t[j] == "%":
                j = self.eol(j)
                continue
            w = _CONTROL_WORD.match(t, j)
            if w is None:
                j += 2
                continue
            j, word = w.end(), w.group(1)
            if word == "fi":
                if depth == 0:
                    return j
                depth -= 1
            elif word == "else" and depth == 0:
                return j
            elif word == "newif":                       # \newif\ifdraft declares \ifdraft; it opens nothing
                declared = _CONTROL_WORD.match(t, self.skip_space(j))
                j = declared.end() if declared else j
            elif word in self.conditionals:
                depth += 1

    def braced(self, g: int) -> int:
        """From the { of a literal argument to past its matching }: only braces count, so a % is no comment."""
        depth = 0
        for k in range(g, self.n):
            c = self.t[k]
            depth += (c == "{") - (c == "}")
            if depth == 0:
                return k + 1
        return self.n

    def delimited(self, k: int) -> int:
        """Past |code| from its first delimiter, which closes on the same line."""
        if k >= self.n or self.t[k] in "\r\n":
            return k
        end = self.t.find(self.t[k], k + 1, self.eol(k))
        return end + 1 if end >= 0 else self.eol(k)

    def environment(self, name: str, j: int) -> int:
        g = self.skip_space(j)
        if self.t[g:g + 1] != "{":
            return j
        end = self.skip_group(g)
        env = self.t[g + 1:end - 1].strip()
        if name == "end":
            return self.n if env == "document" else end
        if env in self.whole:
            m = re.compile(r"\\end\s*\{" + re.escape(env) + r"\}").search(self.t, end)
            return m.end() if m else self.n
        return self.skip_args(end, next_line=env in ARGUMENT_ENVS, option_below=True)   # [htbp], {lcc}

    def skip_space(self, j: int) -> int:
        """Past spaces and at most one line break: a blank line ends a paragraph, and with it any argument."""
        k = j
        while k < self.n and self.t[k] in " \t":
            k += 1
        if self.t[k:k + 1] == "\n":
            k += 1
            while k < self.n and self.t[k] in " \t":
                k += 1
            if self.t[k:k + 1] == "\n":
                return j
        return k

    def skip_options(self, j: int) -> int:
        while True:
            k = self.skip_space(j)
            end = self.bracket_end(k) if self.t[k:k + 1] == "[" else -1
            if end < 0:
                return j
            j = end

    def skip_args(self, j: int, next_line: bool = False, option_below: bool = False) -> int:
        """Past every brace or bracket group right after a command that isn't a text command, on the command's line.
        A group on the next line is text of its own ({\\small ...} under \\noindent or \\label{t}), with two
        exceptions, where it continues the command: after an optional argument that no brace group has followed yet
        (\\includegraphics[width=...] then {file} below it), and, when next_line is true, the first group after an
        environment that takes arguments (\\begin{tabular} then {lcc} below it). With option_below, an optional argument
        on the next line continues it too (\\begin{figure} then [htbp] below it)."""
        optioned = braced = False
        while True:
            k = j
            while k < self.n and self.t[k] in " \t":
                k += 1
            if self.t[k:k + 1] == "\n":
                b = k + 1
                while b < self.n and self.t[b] in " \t":
                    b += 1
                below = self.t[b:b + 1]
                if (below in ("{", "[") and (next_line or (optioned and not braced))) or \
                        (below == "[" and option_below and not braced):
                    k, next_line = b, False
            c = self.t[k:k + 1]
            if c == "{":
                j, braced = self.skip_group(k), True
            elif c == "[" and (end := self.bracket_end(k)) >= 0:
                j, optioned = end, True
            else:
                return j

    def skip_group(self, g: int) -> int:
        """From a { to past its matching }; the end of the text when it is never closed."""
        depth, k, t = 0, g, self.t
        while k < self.n:
            c = t[k]
            if c == "\\":
                k += 2
                continue
            if c == "%":
                k = self.eol(k)
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return k + 1
            k += 1
        return self.n

    def bracket_end(self, k: int) -> int:
        """From a [ to past its ], braces skipped; -1 when there is none before a blank line (then [ is text)."""
        t, i = self.t, k + 1
        while i < self.n:
            c = t[i]
            if c == "]":
                return i + 1
            if c == "{":
                i = self.skip_group(i)
            elif c == "\\":
                i += 2
            elif c == "%":
                i = self.eol(i)
            elif c == "\n" and re.match(r"\n[ \t\r]*\n", t[i:]):
                return -1
            else:
                i += 1
        return -1

    def math_end(self, i: int) -> int:
        double = self.t.startswith("$$", i)
        k = i + (2 if double else 1)
        while k < self.n:
            c = self.t[k]
            if c == "\\":
                k += 2
            elif c == "%":
                k = self.eol(k)
            elif c == "$" and (not double or self.t.startswith("$$", k)):
                return k + (2 if double else 1)
            else:
                k += 1
        return self.n

    def find(self, k: int, closer: str) -> int:
        """Past \\) or \\]; comments and other commands are passed over."""
        while k < self.n:
            if self.t.startswith(closer, k):
                return k + len(closer)
            c = self.t[k]
            k = self.eol(k) if c == "%" else k + (2 if c == "\\" else 1)
        return self.n

    def eol(self, i: int) -> int:
        end = self.t.find("\n", i)
        return self.n if end < 0 else end


# Environments whose arguments may stand on the line after \begin{...}: column specs, widths, column counts.
ARGUMENT_ENVS = frozenset({"tabular", "tabular*", "tabularx", "tabulary", "longtable", "array", "minipage",
                           "multicols", "wrapfigure", "wraptable", "subfigure", "subtable", "adjustbox"})


def prose_words(text: str) -> list[str]:
    """The words of letters in a LaTeX file's prose (rule 1): in its body when it has \\begin{document}, as
    lint_numbers.lint_text reads it, else in the whole file."""
    import lint_numbers
    whole = frozenset(lint_numbers.MATH_ENVS) | lint_numbers.RAW_ENVS | lint_numbers.SKIPPED_ENVS
    conditionals = lint_numbers.TEX_CONDITIONALS | frozenset(lint_numbers._declared_conditionals(text))
    body = lint_numbers._document_body(text)
    reader = _Prose(text, whole, lint_numbers.RAW_INLINE_CMDS, conditionals)
    reader.scan(body[1] if body else 0)
    return _WORD.findall(" ".join(reader.out))


# -- the rules (§3.4) ------------------------------------------------------------------------------------------------

def prose(a: Action) -> list:
    """Rule 1: an edit of a paper file whose prose words differ before and after. Text the number check can't scan
    gives nothing, as in rule 2: the words of a half-made edit would be read wrong."""
    if not a.is_paper or a.texts is None or a.lint is None:
        return []
    before, after = a.texts
    return ["prose"] if prose_words(before) != prose_words(after) else []


def typed_numbers(a: Action) -> list:
    """Rule 2: an edit of a paper file that adds a number the paper gate refuses. A finding is new when its token comes
    more often after than before: tokens are compared, not lines, since lines shift. Text the check can't scan (often
    a half-made edit) gives nothing: the commit gate reads the file later."""
    if not a.is_paper or a.texts is None or a.lint is None:
        return []
    old, new = a.lint
    count = Counter(f.token for f in old)
    seen = {(f.line, f.token) for f in old}
    out = []
    for token, n in (Counter(f.token for f in new) - count).items():
        mine = [f for f in new if f.token == token]
        fresh = [f for f in mine if (f.line, f.token) not in seen]      # a line of its own first, where lines kept still
        out += (fresh + [f for f in reversed(mine) if f not in fresh])[:n]
    return sorted(out, key=lambda f: (f.line, new.index(f)))


def numbers_reason(found: list) -> str:
    return NUMBERS.format(found="; ".join(f"{f.token}, line {f.line}" for f in found))


def set_aside(rel: str) -> bool:
    """Whether a file is in the code map's test or archive class; the library folders don't matter here, and reading
    them would refuse a project whose library folder is missing."""
    from code_scan import classify
    return classify(rel, []) in ("test", "archive")


def new_code(a: Action) -> list:
    """Rule 3: a Write that creates an R or Python file in the project, outside the tests, the archive and the paper.
    It sends Claude to /kit:code without copying the skill's rules, so it follows the skill as that changes."""
    if a.tool != "Write" or a.rel is None or a.path.suffix not in (".py", ".R", ".r") or a.path.exists():
        return []
    if set_aside(a.rel) or a.paper_rel is not None:
        return []
    return ["code"]


def code_rules_broken(a: Action) -> list:
    """Rule 9 (code rules spec §7.1): an edit of an R or Python file the commit check reads that adds a line one of its
    code rules refuses. The file after the edit is compared with the file before it, with the commit check's own
    functions (code_rules.py, which reads no parameter file and no pipeline). An edit that leaves Python unparsable,
    or R with a string that never closes or brackets that don't pair up, gives nothing: it is often half made. A
    function the edit renames is the old one, as in the commit check. Only this file is read, so a function moved here
    from another file counts as new."""
    if a.rel is None or a.texts is None or a.path.suffix not in (".py", ".R", ".r") or set_aside(a.rel):
        return []
    from code_scan import in_scope
    if not in_scope(a.rel, a.config):
        return []
    import code_rules
    before, after = a.texts
    src = code_rules.read(a.rel, after, quick=quick_question(a))
    if src is None or not (src.python or code_rules.r_complete(src)):
        return []
    return code_rules.findings(src, code_rules.added_lines(before, after), [before] if a.path.is_file() else [],
                               code_rules.gone([(a.rel, before, after)]), code_rules.lists(a.config),
                               writes_plain_tables(a))


def settings_unmarked(a: Action) -> list:
    """The analysis settings that an edit of analysis/params.yml leaves new or changed without a mark (decisions spec
    §3.2), in a project with a decisions file."""
    if a.rel != "analysis/params.yml" or a.texts is None or not (a.project / "state" / "DECISIONS.md").is_file():
        return []
    import settings_check
    return settings_check.unmarked(*a.texts, settings_check.top_folders(a.project))


def writes_plain_tables(a: Action) -> bool:
    """Whether the library has the kit's plain_tables file for the changed file's language, the commit check's own test
    for the rule on table LaTeX. When a library folder is missing, the rule is off."""
    from code_format import language
    from code_scan import plain_table_languages
    return a.library is not None and language(a.rel) in plain_table_languages(a.project, a.config, a.library)


def quick_question(a: Action) -> bool:
    """Whether the changed file is a quick question's script (the code map's explore class), whose header lines rules
    1 and 2 leave alone. When a library folder is missing, the library counts as empty, so the edit isn't refused."""
    from code_scan import classify
    return classify(a.rel, a.library or []) == "explore"


def code_rules_reason(found: list) -> str:
    import code_rules
    return CODE_RULES.format(found="\n".join(f"- line {f.line}: {code_rules.label(f.kind)}: {f.text}" for f in found))


def bib_keys(text: str) -> set[str]:
    """The entry keys of a .bib text, as check_bib reads them."""
    from check_bib import ENTRY_RE, NON_ENTRIES
    return {m.group(2) for m in ENTRY_RE.finditer(text) if m.group(1).lower() not in NON_ENTRIES}


def without_copy(project: Path, keys: set[str]) -> list[str]:
    """Of some keys, those that no index row names (a stored copy here or on another computer, or a recorded reason),
    nor this computer's record (a private copy or reason, which never reaches the index), nor a file in pdfs/ named
    for the key. The library is read as source_refs.without_copy reads it, but without its Shelf, which hashes every
    file, and never with the library's lock, which makes folders, may rewrite the record and waits up to a minute.
    Whether a stored copy is intact is `sources.py check`'s question, not the reminder's. lit isn't asked either: a
    file that can be only in its collection counts by its name, in the record, or in the index of a project that says
    it is in the collection."""
    from kitlib import KitError
    from source_collection import says_in
    from source_library import LIT, PDFS, Library, slug
    lib = Library(project)
    if not lib.lit.is_dir():
        raise KitError(f"no {LIT}/ folder in {lib.home}")
    lib.read_record()
    lib.read_index(save=False)
    named = {r["key"] for r in lib.rows or ()} | {str(x.get("key") or "") for x in lib.lines} | set(lib.record.reasons)
    names = [n for n, f in lib.in_folders().items() if not f.is_symlink()]
    names += [n for (n, _), x in lib.record.own.items() if x.get("collected")]
    names += [r["file"] for r in lib.rows or ()] if says_in(lib) else []
    files = {Path(n).stem.lower() for n in names if n.startswith(f"{PDFS}/")}
    return sorted(k for k in keys if k not in named and slug(k).lower() not in files)


def citations(a: Action) -> list:
    """Rule 4: an edit of a paper file, or of a .bib under paper_dir, that adds a key with no stored copy and no
    recorded reason. The library is read only when a key is new."""
    if a.rel is None or a.texts is None:
        return []
    if a.path.suffix == ".bib" and a.paper_rel is not None:
        keys = bib_keys
    elif a.is_paper:
        from check_bib import keys_in as keys
    else:
        return []
    before, after = a.texts
    new = keys(after) - keys(before)
    return without_copy(a.project, new) if new else []


def search(a: Action) -> list:
    """Rule 5: a web search, or the deep-research skill, in a kit project."""
    if a.tool == "WebSearch":
        return ["search"]
    skill = a.input.get("skill") if a.tool == "Skill" else None
    if isinstance(skill, str) and (skill == "deep-research" or skill.endswith(":deep-research")):
        return ["search"]
    return []


# -- rule 6's reading of a shell command ------------------------------------------------------------------------------

OPERATORS = set(";&|()\n")                  # what separates simple commands, outside quotes
OPERATOR = re.compile(r"\|\||&&|;;|\|&|[;&|()\n]")
PREFIXES = {"command", "nohup", "time", "sudo", "nice", "exec"}
# The programs that run the command after them, with their options that take a value; timeout's duration follows its
# options.
RUNNERS = {"env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
           "timeout": {"-s", "--signal", "-k", "--kill-after"}}
CURL_VALUE = set("AbCcDdEeFHhKmoPQrTtUuwXxYyz")           # curl's short options that take a value
CURL_LONG_VALUE = {"--output", "--output-dir", "--url", "--header", "--data", "--data-raw", "--data-binary",
                   "--data-urlencode", "--user", "--user-agent", "--referer", "--cookie", "--cookie-jar", "--form",
                   "--request", "--max-time", "--connect-timeout", "--retry", "--proxy", "--range", "--write-out",
                   "--config", "--dump-header", "--upload-file", "--limit-rate", "--retry-delay", "--resolve", "--cert",
                   "--key", "--cacert"}
WGET_VALUE = set("oaeiBtOTwQPUlARDIX")                    # wget's short options that take a value
WGET_LONG_VALUE = {"--output-document", "--directory-prefix", "--output-file", "--append-output", "--execute",
                   "--input-file", "--tries", "--timeout", "--wait", "--user-agent", "--header", "--level", "--accept",
                   "--reject", "--domains", "--user", "--password", "--post-data", "--referer", "--base", "--quota",
                   "--load-cookies", "--save-cookies"}


def shell_items(command: str) -> list[list[str] | str]:
    """A shell command line as its simple commands' words, quotes removed, and the operators between them (;, &&, |,
    parentheses ...); ValueError when it can't be read. A backslash at a line's end joins the two lines, as the shell
    does."""
    import shlex
    lexer = shlex.shlex(command.replace("\\\n", ""), posix=True, punctuation_chars=";&|<>()\n")
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    out, words = [], []
    for token in lexer:
        if token and set(token) <= OPERATORS:
            out += ([words] if words else []) + OPERATOR.findall(token)
            words = []
        else:
            words.append(token)
    return out + [words] if words else out


def past_options(words: list[str], i: int, valued: set) -> int:
    """The index past a runner's options from words[i]: an option in `valued` takes the next word, unless it has its
    value after =."""
    while i < len(words) and words[i].startswith("-") and words[i] != "-":
        w = words[i]
        i += 1
        if w == "--":
            break
        if w in valued:
            i += 1
    return i


def program(words: list[str]) -> list[str]:
    """A simple command's words from its program on: leading VAR=value words, prefixes such as `nohup`, and runners
    with their options (`env -u NAME`, `timeout -s KILL 60`) go."""
    i = 0
    while i < len(words):
        w = words[i]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w, re.S) or w in PREFIXES:
            i += 1
        elif w in RUNNERS:
            i = past_options(words, i + 1, RUNNERS[w]) + (w == "timeout")
        else:
            break
    return words[i:]


def expand(word: str) -> str:
    home = str(Path.home())
    word = re.sub(r"^(\$HOME|\$\{HOME\})(?=/|$)", lambda m: home, word)
    return os.path.expanduser(word)


def redirected(words: list[str]) -> tuple[list[str], list[str]]:
    """(the words without their redirections, the files that > and >> write)."""
    args, targets, i = [], [], 0
    while i < len(words):
        w = words[i]
        if set(w) <= set("<>&|") and w:
            if ">" in w and not w.endswith("&") and i + 1 < len(words):
                targets.append(words[i + 1])
            i += 2
            continue
        args.append(w)
        i += 1
    return args, targets


def options(args: list[str], short_value: set, long_value: set, two_letter: str = ""):
    """(option, value) pairs and (None, positional) for a command's words; short options may be bundled (-sLo f,
    -sLof) and long ones take =value or the next word. A letter in `two_letter` starts a two-letter option (wget's
    -nv, -nc)."""
    i = 0
    while i < len(args):
        w = args[i]
        i += 1
        if w.startswith("--") and len(w) > 2:
            name, eq, value = w.partition("=")
            if name in long_value and not eq:
                value, i = (args[i], i + 1) if i < len(args) else ("", i)
            yield name, value
        elif w.startswith("-") and len(w) > 1:
            j = 1
            while j < len(w):
                c = w[j]
                j += 1
                if c in short_value:
                    if j < len(w):
                        yield "-" + c, w[j:]
                    else:
                        value, i = (args[i], i + 1) if i < len(args) else ("", i)
                        yield "-" + c, value
                    break
                if c in two_letter and j < len(w):
                    j += 1
                    continue
                yield "-" + c, ""
        else:
            yield None, w


def last_parts(url: str, query: bool = False) -> list[str]:
    """The names a download of a URL gets from its last part, as written and decoded; wget keeps the query too."""
    import urllib.parse
    parts = urllib.parse.urlsplit(url if "://" in url else "http://" + url)
    last = parts.path.rsplit("/", 1)[-1]
    names = list(dict.fromkeys([last, urllib.parse.unquote(last)]))
    if query and parts.query:
        names += [f"{n}?{parts.query}" for n in names]
    return [n for n in names if n not in ("", ".", "..")]


def curl_files(args: list[str], folder: Path) -> list[Path]:
    outputs, urls, remote, out_dir = [], [], False, ""
    for name, value in options(args, CURL_VALUE, CURL_LONG_VALUE):
        if name in ("-o", "--output"):
            outputs.append(value)
        elif name == "--output-dir":
            out_dir = value
        elif name in ("-O", "--remote-name", "--remote-name-all"):
            remote = True
        elif name in (None, "--url"):
            urls.append(value)
    base = folder / expand(out_dir) if out_dir else folder
    found = [base / expand(o) for o in outputs if o and o != "-"]
    return found + ([base / n for u in urls for n in last_parts(u)] if remote else [])


def wget_files(args: list[str], folder: Path) -> list[Path]:
    document, prefix, urls = "", "", []
    for name, value in options(args, WGET_VALUE, WGET_LONG_VALUE, two_letter="n"):
        if name in ("-O", "--output-document"):
            document = value
        elif name in ("-P", "--directory-prefix"):
            prefix = value
        elif name is None:
            urls.append(value)
    if document:
        return [folder / expand(document)] if document != "-" else []
    base = folder / expand(prefix) if prefix else folder
    return [base / n for u in urls for n in (last_parts(u, query=True) or ["index.html"])]


def written_files(command: str, start: Path) -> list[list[Path]]:
    """The files that the curl and wget commands of a command line may have written, by their words alone, with those
    of a tee that their output is piped into, each as its places in the order to try. A `cd` before them moves the
    folder they write in; one inside parentheses moves it only until the closing one. Since the shell keeps a cd, the
    folder the hook is given (`start`) may already be the one the command moved to, so a relative path after a
    relative cd is tried from the moved folder first and from `start` second: the caller takes the first place where
    a file exists, so an older file of the same name in `start` isn't noted when the command wrote the other."""
    try:
        items = shell_items(command)
    except ValueError:
        return []
    found, outer, feeding = [], [], False             # outer: the folders to go back to; feeding: a download pipes on
    folder, moved = start, False                       # moved: a relative cd has run, so start may be its folder
    for item in items:
        if isinstance(item, str):
            if item == "(":
                outer.append((folder, moved))
            elif item == ")" and outer:
                folder, moved = outer.pop()
            feeding = feeding and item in ("|", "|&")
            continue
        words, targets = redirected(program(item))
        name = os.path.basename(words[0]) if words else ""
        if name == "cd" and len(words) > 1:
            target = expand(words[1])
            moved = moved or not os.path.isabs(target)
            folder = folder / target
        paths = []
        if name in ("curl", "wget"):
            paths = (curl_files if name == "curl" else wget_files)(words[1:], folder) + \
                [folder / expand(t) for t in targets]
        elif name == "tee" and feeding:
            paths = [folder / expand(w) for w in words[1:] if not w.startswith("-")] + \
                [folder / expand(t) for t in targets]
        for path in paths:
            places = [path]
            if moved and folder != start and path.is_relative_to(folder):
                places.append(start / path.relative_to(folder))
            found.append(places)
        feeding = name in ("curl", "wget") or (name == "tee" and feeding)
    return found


def downloads(a: Action) -> list:
    """Rule 6: a shell command whose curl or wget wrote a PDF or a web page (by its first bytes, whatever the URL)
    that now exists outside the project's notes/lit/. A note: the download has happened, so nothing is left to stop."""
    command = a.input.get("command")
    if not isinstance(command, str) or not re.search(r"curl|wget", command):
        return []
    from source_files import kind
    lit = (a.project / "notes" / "lit").resolve()
    found = []
    for places in written_files(command, Path(a.cwd) if a.cwd else a.project):
        try:
            path = next((q.resolve() for q in places if q.is_file()), None)
            if path is not None and not path.is_relative_to(lit) and kind(path) in ("pdf", "html"):
                found.append(str(path))
        except OSError:
            continue
    return list(dict.fromkeys(found))


# A path from the project's folder that names tables, figures or plots, in any case (the kit's tex_tables.py and .R
# match, and so does Figures/); the text of code or LaTeX that draws one; and the files whose text is code or LaTeX,
# since a note or a log that names ggplot( draws nothing.
LAYOUT_PATH = re.compile(r"(^|/|_|-)(tables?|figures?|figs?|plots?)(/|_|-|\.)", re.IGNORECASE)
DRAWING = ("matplotlib", "plt.", "ggplot(", "\\begin{tabular}", "\\begin{longtable}", "tex_table(",
           "plain_table(")                      # write_plain_table( too
DRAWING_IN = frozenset({".py", ".R", ".r", ".tex", ".qmd", ".Rmd"})


def layout(a: Action) -> list:
    """Rule 8: an edit of a file in the project, but for tests and the archive, whose path names tables, figures or
    plots, or, for code and LaTeX, whose after text adds a line that draws one."""
    if a.rel is None or set_aside(a.rel) or a.texts is None:
        return []
    if LAYOUT_PATH.search(a.rel):
        return ["layout"]
    if a.path.suffix not in DRAWING_IN:
        return []
    before, after = a.texts
    had = set(before.splitlines())
    return ["layout"] if any(m in line for line in after.splitlines() if line not in had for m in DRAWING) else []


@dataclass(frozen=True)
class Rule:
    """One reminder (§3.6). `check` returns its findings, empty when it doesn't apply; `key` gives each finding's mark,
    so a rule whose findings share one key is shown once per session and agent."""
    name: str                                   # in the note of a rule that breaks
    tools: frozenset
    stops: bool                                 # a stop (PreToolUse deny), or else a note
    check: Callable[[Action], list]
    reason: Callable[[list], str]
    key: Callable[[object], str]


RULES = [
    Rule("paper prose", FILE_TOOLS, True, prose, lambda found: PROSE, lambda f: "prose"),
    Rule("typed numbers", FILE_TOOLS, True, typed_numbers, numbers_reason, lambda f: "numbers"),
    Rule("new code file", frozenset({"Write"}), True, new_code, lambda found: CODE, lambda f: "code"),
    Rule("code rules", FILE_TOOLS, True, code_rules_broken, code_rules_reason, lambda f: f"code:{f.kind}"),
    Rule("setting", FILE_TOOLS, True, settings_unmarked, lambda found: SETTING.format(found=", ".join(found)),
         lambda f: "setting"),
    Rule("citation", FILE_TOOLS, True, citations, lambda found: COPY.format(key=", ".join(found)),
         lambda f: f"cite:{f}"),
    Rule("web search", frozenset({"WebSearch", "Skill"}), True, search, lambda found: SEARCH, lambda f: "search"),
    Rule("download", frozenset({"Bash"}), False, downloads,
         lambda found: " ".join(DOWNLOAD.format(path=f) for f in found), lambda f: f"download:{f}"),
    Rule("table and figure", FILE_TOOLS, True, layout, lambda found: LAYOUT, lambda f: "layout"),
]


# -- the marks (§3.2) ------------------------------------------------------------------------------------------------

def marks_folder() -> Path:
    from kitlib import data_dir
    return data_dir() / "hooks"


def read_marks(path: Path) -> set[str]:
    """The keys in a marks file; a file that isn't a list of keys counts as empty, and is written anew."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, UnicodeDecodeError):
        return set()
    return {k for k in found if isinstance(k, str)} if isinstance(found, list) else set()


class locked:
    """An exclusive lock on the .lock file beside a marks file, waited for LOCK_WAIT_S at most."""

    def __init__(self, path: Path):
        self.lock = path.with_name(path.name + ".lock")

    def __enter__(self):
        end = time.monotonic() + LOCK_WAIT_S
        while True:
            self.fh = self.lock.open("a")
            try:
                while True:
                    try:
                        fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() > end:
                            raise OSError(f"{self.lock} stayed locked for {LOCK_WAIT_S} s") from None
                        time.sleep(0.02)
                # The sweep may have deleted this lock file between our open and our lock; a lock on a file that no
                # longer has the name guards nothing, since the next call makes and locks a new one. Then try again.
                if self._still_named():
                    # A lock in use is never taken for a week-old one: the open file is touched, not its name.
                    os.utime(self.fh.fileno())
                    return self
            except BaseException:
                self.fh.close()
                raise
            self.fh.close()
            if time.monotonic() > end:
                raise OSError(f"{self.lock} kept being deleted while it was locked")

    def _still_named(self) -> bool:
        try:
            return os.stat(self.lock).st_ino == os.fstat(self.fh.fileno()).st_ino
        except FileNotFoundError:
            return False

    def __exit__(self, *exc):
        self.fh.close()


def record(path: Path, keys: set[str]) -> set[str]:
    """Add keys to a marks file; the keys it held before. The write goes through a temporary file with a name of its
    own, then a rename, so parallel calls never share a half-written file; the lock keeps both their keys."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(path):
        new = not path.exists()
        held = read_marks(path)
        if keys - held:
            fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(sorted(held | keys), fh)
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        if new:
            forget_old(path.parent)
    return held


def forget_old(folder: Path) -> None:
    """Delete the marks folder's files of sessions that ended long ago. A .lock file goes only under its own lock,
    taken without waiting, so one that a call holds is never deleted: a second call would then lock a new file of the
    same name, and both would write the marks."""
    now = time.time()
    for f in folder.iterdir():
        try:
            if not f.is_file() or now - f.stat().st_mtime <= KEEP_S:
                continue
            if f.name.endswith(".lock"):
                with f.open("a") as fh:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)     # held by a call: BlockingIOError, and it stays
                    f.unlink()
            else:
                f.unlink()
        except OSError:
            continue


def forget(session_id: str) -> None:
    """Delete a session's marks, every agent's (SessionStart on compact and clear): the reminders may have been
    summarized away, so each rule stops once more."""
    folder = marks_folder()
    prefix = clean_id(session_id, "unknown") + "-"
    if not folder.is_dir():
        return
    for f in sorted(folder.glob(f"{prefix}*.json")):
        with locked(f):
            f.unlink(missing_ok=True)


# -- answering -------------------------------------------------------------------------------------------------------

def log(project: Path, line: str, session: str, once: bool) -> None:
    """A rule that broke, in the project's state/.hook.log, as the other hooks write it, with the session it broke in.
    `once`: the marks can't be written, so the log itself says whether this session logged the line already; else a
    broken data folder would add the line on every call."""
    entry = f" reminders, session {session}\n{line}\n"
    path = project / "state" / ".hook.log"
    try:
        if not path.parent.is_dir():
            return
        if once and path.is_file() and entry in path.read_text(encoding="utf-8", errors="replace"):
            return
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"--- {dt.datetime.now().isoformat(timespec='seconds')}{entry}")
    except OSError:
        pass


def cap(text: str) -> str:
    return text if len(text) <= OUTPUT_MAX else text[:OUTPUT_MAX - 3] + "..."


def answer(data: dict, event: str) -> dict | None:
    """The hook's answer to one tool call, or None to say nothing."""
    try:
        a = Action(data, event)
    except Exception:  # noqa: BLE001 - input whose folder can't be looked up (a null byte): no kit project is known
        return None
    if a.project is None:
        return None
    try:
        import kitlib  # noqa: F401 - a broken environment: session start already says so
    except ImportError:
        return None
    found, notes = [], {}                                         # notes: mark key -> what Claude and the log are told
    for rule in RULES:
        if a.tool not in rule.tools:
            continue
        try:
            items = rule.check(a)
        except ConfigProblem as e:
            notes["error:config"] = UNSET.format(error=e)
            continue
        except Exception as e:  # noqa: BLE001 - whatever it is, the action goes ahead, and Claude and the log are told
            notes[f"error:{rule.name}"] = BROKEN.format(rule=rule.name, error=f"{type(e).__name__}: {e}")
            continue
        if items:
            found.append((rule, items))
    if not found and not notes:
        return None
    keys = {rule.key(x) for rule, items in found for x in items} | set(notes)
    problem = ""
    try:
        shown = record(marks_folder() / f"{a.session}-{a.agent}.json", keys)
    except Exception as e:  # noqa: BLE001 - a stop that can't be remembered would stop every time
        shown, problem = set(), f"{type(e).__name__}: {e}"
    stops, said = [], []
    for rule, items in found:
        fresh = [x for x in items if rule.key(x) not in shown]
        if fresh:
            (stops if rule.stops else said).append(rule.reason(fresh))
    for key, line in notes.items():
        if key not in shown:
            said.append(line)
            log(a.project, line, a.session, once=bool(problem))
    if not stops and not said:
        return None
    if stops and not problem and event == "PreToolUse":         # only a call that hasn't run yet can be refused
        return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                       "permissionDecisionReason": cap("\n".join(stops + said))}}
    words = "\n".join(stops + said) + (UNMARKED.format(error=problem) if problem else "")
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": cap(words)}}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    event = EVENTS.get(argv[0] if argv else "", "PreToolUse")
    stream = sys.stdin
    try:
        if stream is None or stream.isatty():
            return 0
        raw = stream.buffer.read().decode("utf-8", "replace") if hasattr(stream, "buffer") else stream.read()
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return 0
    if not isinstance(data, dict):
        return 0
    try:
        out = answer(data, event)
    except Exception as e:  # noqa: BLE001 - the frame itself broke: the action goes ahead, and Claude is told
        out = {"hookSpecificOutput": {"hookEventName": event,
                                      "additionalContext": UNSET.format(error=f"{type(e).__name__}: {e}")}}
    if out is not None:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
