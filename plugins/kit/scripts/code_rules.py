"""The code rules for new code (code rules spec §3): what the commit check (lint_code.py) and the reminder while Claude
writes code (hook_rules.py) refuse in one file's text.

  history      a comment or docstring with an ISO date, a sign-off, a review, a numbered step or what changed
  commented    a # comment that reads as code
  suffix       a name first defined with a version suffix (_v2, _new, _final ...)
  settings     a unit of time typed where it sets a calculation's unit
  description  a new script or function without a comment saying what it is
  nesting      a line more than five levels deep
  markup       table LaTeX outside the kit's own table files

All but description read only the lines given, those a change adds; description reads only new scripts and new
functions. markup leaves out a function that had table LaTeX before the change, and applies only in a project with the
kit's plain_tables file, which the caller finds out (code_scan.plain_table_languages). `# allowed: <reason>` at a
line's end lets every rule but settings through, and `# literal: <reason>` settings. An escape covers the whole
statement it ends, a string over several lines that ends on its line, and anywhere on a definition's header the whole
header, since the formatters move trailing comments.
In R it never covers the lines inside the statement's { blocks: one after a definition's closing } covers only its own
line, and one between a statement's start and its first { covers those lines. Python is read with tokenize and its
syntax tree, R with the near-copy check's tokenizer, so a # inside a string is no comment. The rules and their lists
are in code_rules.yml.

Nothing here reads the parameter files or the pipeline: the reminder runs these functions on every edit of code.
"""
from __future__ import annotations

import ast
import difflib
import functools
import io
import re
import sys
import textwrap
import tokenize
from dataclasses import dataclass
from pathlib import Path

import yaml

import near_copy
from code_scan import kits_table_file, lines_of, parse_python
from kitlib import KitError
from references import Reader

RULES_FILE = Path(__file__).resolve().with_name("code_rules.yml")
KINDS = ("history", "reference", "commented", "suffix", "settings", "description", "nesting", "markup")
LISTS = ("short_forms", "settings_words", "frequency_codes", "version_suffixes")
RULE_KEYS = {"id", "name", "text", "source", "checked"}
LEVELS = 5                                      # how deep a line may be
MAX_BLOCK = 40                                  # the longest run of comment lines read as one statement
MAX_PARSES = 300                                # tries to finish a statement over several comment lines, per run

# An escape for the rules starts a comment (`# allowed: <reason>`), after the line's first # or a later one; the
# typed values take `literal:` anywhere in the comment, as they always have. A comment's text starts after its first #.
ALLOWED = re.compile(r"(?:^|#)\s*allowed:\s*\S")
LITERAL = re.compile(r"(?:^|#)\s*literal:\s*\S")
TYPED = re.compile(r"\bliteral:\s*\S")
RELEASE = re.compile(r"(?:^|#)\s*release-ok:\s*\S")
MARKERS = {"allowed": ALLOWED, "literal": LITERAL, "typed": TYPED, "release-ok": RELEASE}
ESCAPE_MARK = re.compile(r"(?:^|#)\s*(?:allowed|release-ok):|\b(?:literal|distinct):")   # its reason is read by itself
REASON = re.compile(r"(?:(?:^|#)\s*allowed|\bliteral|\bdistinct):.*", re.S)   # an escape and its reason, to the end
ESCAPE_REASON = re.compile(r"(?:(?:^|#)\s*(allowed)|\b(literal)):\s*(\S.*)")
F_STRING = (getattr(tokenize, "FSTRING_START", None), getattr(tokenize, "FSTRING_END", None))   # from Python 3.12
CODING = re.compile(r"[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")          # Python's encoding line (PEP 263)
HEADER = re.compile(r"#\s*(Question|Date|Commit):")
PACKAGE_LIST = re.compile(r"# /// [A-Za-z0-9-]+\s*$")            # the first line of a Python script's package list
HELP = ("description", "epilog", "usage", "help")               # arguments whose text is only shown as help
WRAPPED = re.compile(r"\s*# {2,}\S")                  # a header line's further lines

# rule 1: history. A date written with a month name ("January 1, 2016") describes the data, so only ISO dates count,
# inside a file name too.
DATE = re.compile(r"(?<!\d)\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)")
ACCESSED = re.compile(r"\baccessed(?:\s+on)?[\s,:]*$", re.I)
HISTORY_WORDS = re.compile(r"\b(?:approv(?:ed|al|es|ing)|referees?|reviewers?|review rounds?|previously|no longer|"
                           r"now uses|was changed|fixed the bug|R&R)\b", re.I)
STEP = re.compile(r"\b(?:Task|Step|Phase)\s*\d+\b")             # Step1_data.R is a file's name

# rule 2: commented-out code
DIRECTIVES = ("noqa", "type:", "fmt:", "pylint:", "pragma", "nolint", "styler:", "literal:", "allowed:", "distinct:",
              "num-ok", "input-ok:", "release-ok:")
DOES = (ast.Assign, ast.AugAssign, ast.Import, ast.ImportFrom, ast.Return, ast.Delete, ast.Raise, ast.Assert, ast.For,
        ast.AsyncFor, ast.While, ast.If, ast.With, ast.AsyncWith, ast.Try, ast.FunctionDef, ast.AsyncFunctionDef,
        ast.ClassDef) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())
R_NAME = r"[A-Za-z.][\w.]*"
R_ASSIGNS = re.compile(rf"{R_NAME}(?:\${R_NAME}|\[\[[^\]]*\]\]|\[[^\]]*\])*\s*<<?-\s*(?P<value>.+)")
WORD = r"[A-Za-z]+(?:['-][A-Za-z]+)*"
# two words or more; the spaces before a mark are read only with the mark, so wide spaces can't be split many ways
PLAIN = re.compile(rf"{WORD}(?:(?:\s*[,;:])?\s+{WORD})+\s*[.!?]?")
R_CALLS = re.compile(rf"(?:{R_NAME}::)?{R_NAME}(?:\${R_NAME})*\(")
R_STARTS = re.compile(r"(?:library|require|source|return)\(|(?:if|for|while|function)\s*\(")
R_ENDS = re.compile(r"(?:%>%|\|>)\s*$|(?:^|\s)[{}]\s*$")

# rule 3: a true or false value is named as a question (is_new), so a question word alone before a suffix is no version
QUESTIONS = {"is", "has", "was", "are", "were"}

# rule 4: settings words, at the unit argument of each function. R's: (the function's formals in order, up to the
# unit's, as R matches arguments to them; the formals that take a unit). lubridate's period() and duration() also
# read a unit from a string first argument ("2 weeks").
R_UNIT_ARGS = {"seq": (("from", "to", "by"), {"by"}), "cut": (("x", "breaks"), {"breaks"}),
               "floor_date": (("x", "unit"), {"unit"}), "ceiling_date": (("x", "unit"), {"unit"}),
               "round_date": (("x", "unit"), {"unit"}), "difftime": (("time1", "time2", "tz", "units"), {"units"}),
               "period": (("num", "units"), {"num", "units"}), "duration": (("num", "units"), {"num", "units"})}
R_PIPES = {"%>%", "|>"}                         # the left side becomes the call's first argument
# Text a reader sees, where "60 days" is a label and never a unit: these arguments, every argument of these calls, and
# in R the right side of a case_when() or case_match() formula.
LABELS = {"labels", "label", "levels", "xlabel", "ylabel", "zlabel", "title", "tick_label"}
R_LABEL_CALLS = {"labs", "xlab", "ylab", "ggtitle"}
R_CASES = {"case_when", "case_match"}
PY_LABEL_CALLS = {"xlabel", "ylabel", "zlabel", "title", "suptitle", "supxlabel", "supylabel", "set_xlabel",
                  "set_ylabel", "set_zlabel", "set_title", "text", "figtext", "annotate", "legend", "set_xticklabels",
                  "set_yticklabels", "xticks", "yticks", "set_xticks", "set_yticks"}

# rule 6: what opens a Python block, and the clauses that sit at their statement's level
BLOCKS = {"if", "elif", "else", "for", "while", "with", "try", "except", "finally", "def", "class"}
CLAUSES = {"elif", "else", "except", "finally"}

# rule 7: table LaTeX in a string's value. A command counts after an odd number of backslashes, since a pattern that
# searches for \toprule has two. Braces may be doubled, as a template for str.format() has them.
TABLE_COMMAND = (r"(\\(?:(?:toprule|midrule|bottomrule|cmidrule|hline|cline|addlinespace|multicolumn|multirow|makecell)"
                 r"(?![A-Za-z])"
                 r"|begin\s*\{{1,2}(?:tabular[*xy]?|longtable|table\*?|sidewaystable|threeparttable)\}{1,2}))")
TABLE_LATEX = re.compile(r"(?<!\\)(?:\\\\)*" + TABLE_COMMAND)
TYPED_COMMAND = re.compile(TABLE_COMMAND)       # the same in the file's own text, where a string may double them
MARKS = re.compile(r"\W+")
TYPED_MARKS = re.compile(r"[^\w\s]+")            # the same without a space, which a list of what to join has: " & "
# what separates two cells: \& prints an &, and an & before a relation (&=, &\sim) aligns an equation
CELL = re.compile(r"(?<!\\)&(?!=|\\(?:sim|simeq|approx|cong|equiv|propto|leq?|geq?|neq?|in)(?![A-Za-z]))")
# the end of a table row: \\ or \tabularnewline, an optional [length] (an f-string's part may end inside it), and space
ROW_END = re.compile(r"(?<!\\)(?:\\\\|\\tabularnewline)\s*(?:\[[^\]]*\]?\s*)?\Z")
# Text that is searched for, compared with or shown in an error or a warning writes no table: a string at the first
# argument of these methods in Python; in R at the last of these formals, or at the second argument of a stringr search.
PY_SEARCHES = {"count", "find", "rfind", "index", "rindex", "split", "rsplit", "partition", "rpartition", "startswith",
               "endswith", "strip", "lstrip", "rstrip", "removeprefix", "removesuffix", "replace"}
R_SEARCHES = {"grep": ("pattern",), "grepl": ("pattern",), "sub": ("pattern",), "gsub": ("pattern",),
              "regexpr": ("pattern",), "gregexpr": ("pattern",), "regexec": ("pattern",), "fixed": ("pattern",),
              "strsplit": ("x", "split"), "startsWith": ("x", "prefix"), "endsWith": ("x", "suffix")}
R_STRINGR = re.compile(r"str_(?:count|detect|ends|extract|locate|match|remove|replace|split|starts|subset|which)"
                       r"(?:_[a-z0-9]+)?")
R_EQUALS = {"==", "!=", "%in%"}
R_JOINS = {"c", "paste", "paste0"}              # what a searched text may be put together with
R_MOVES = {"|>", "<-", "<<-", "->", "->>"}      # these, and every %op%, may take a string elsewhere
# R functions that write a LaTeX table whatever their arguments; and those that write one when their output, the last
# of these formals, is LaTeX.
R_LATEX_TABLES = {"xtable", "texreg", "esttex", "as_latex"}
R_TABLE_OUTPUT = {"modelsummary": ("models", "output"), "msummary": ("models", "output"),
                  "datasummary": ("formula", "data", "output"), "datasummary_balance": ("formula", "data", "output"),
                  "datasummary_correlation": ("data", "output"), "datasummary_df": ("data", "output"),
                  "datasummary_crosstab": ("formula", "statistic", "data", "output"),
                  "datasummary_skim": ("data", "output"), "gtsave": ("data", "filename"), "save_tt": ("x", "output")}
LATEX_OUTPUT = re.compile(r"latex\w*|(?:.*\.)?tex", re.I | re.S)         # a format's name, or a file's or its extension
FILE_NAME = re.compile(r".*\.[A-Za-z]\w*", re.S)                         # text that ends in a file's extension
R_TEMPLATES = {"sprintf", "glue"}               # their first argument is the text, the others fill it
R_CONSTANTS = near_copy.R_BOOL | {"NULL", "NA"}
R_ESCAPE = re.compile(r"\\(?:x([0-9A-Fa-f]{1,2})|u\{?([0-9A-Fa-f]{1,4})\}?|U\{?([0-9A-Fa-f]{1,8})\}?"
                      r"|([0-7]{1,3})|(.))", re.S)
R_CONTROL = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}

REFERENCE_FIX = ("\"{ref}\" goes in round brackets of its own, right after the reason and on the same line: "
                 "\"the later start dates (D-125)\"")
NEEDED_FIX = "\"{ref}\" is in brackets, but the comment needs it: write the comment so that it makes sense without them"
HELP_FIX = "\"{ref}\" would be in the function's help page: put it in a comment inside the function, after the reason"
PROGRAM_FIX = "\"{ref}\" is on a line that a program reads: put it in a comment above, after the reason"
DOCSTRING_FIX = "\"{ref}\" is in a docstring that the code or a test reads: put it in a comment, after the reason"
HISTORY_FIX = "\"{hit}\" belongs in the commit message, not in a comment"
COMMENTED_FIX = "delete it, since git keeps the old version, or write it as a sentence"
SUFFIX_FIX = "{name}: name it for what it is, and make a variant an argument or a parameter"
SETTINGS_FIX = "{value!r} sets a unit of time: put it in the parameter file and read it with param()"
SCRIPT_FIX = ("say in comment lines at the top what the script reads, what it writes and which tables and figures it "
              "makes")
FUNCTION_FIX = ("{name}(): add a comment directly above it, or a docstring, giving what goes in, what comes out and "
                "the units")
NESTING_FIX = "a sixth level opens here: move the inner part into a function of its own"
MARKUP_INSIDE = "; an exception's comment goes after the closing quotes"      # on a line inside a string
MARKUP_FIX = "{what}: build a plain table and its layout, and let write_plain_table() write the LaTeX (/kit:tables)"


# -- the rule file and the lists (§5) ---------------------------------------------------------------------------------

def _rules_problem(data) -> str | None:
    if not isinstance(data, dict):
        return "expected a mapping at the top level"
    rules = data.get("rules")
    if not isinstance(rules, list) or not rules or not all(
            isinstance(r, dict) and set(r) == RULE_KEYS and all(isinstance(v, str) and v.strip() for v in r.values())
            and r["checked"] in ("commit", "review") for r in rules):
        return "'rules' must be a list of rules, each with id, name, text, source and checked (commit or review)"
    checked = [r["id"] for r in rules if r["checked"] == "commit"]
    if checked != list(KINDS):
        return f"the rules checked at commit must be {', '.join(KINDS)}, in that order; found {checked}"
    for key in LISTS:
        v = data.get(key)
        if not isinstance(v, list) or not v or not all(isinstance(x, str) and x.strip() for x in v):
            return f"'{key}' must be a non-empty list of strings"
    if not all(s.startswith("_") for s in data["version_suffixes"]):
        return "each of 'version_suffixes' starts with _"
    return None


@functools.lru_cache(maxsize=1)
def kit_rules() -> dict:
    """code_rules.yml, checked: a KitError when it can't be read or isn't as the rules need it."""
    try:
        data = yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise KitError(f"{RULES_FILE}: cannot read it: {e}") from None
    problem = _rules_problem(data)
    if problem:
        raise KitError(f"{RULES_FILE}: {problem}")
    return data


def label(kind: str) -> str:
    """The name a rule's findings print, from the rule file."""
    return next(r["name"] for r in kit_rules()["rules"] if r["id"] == kind)


def review_rules() -> list[str]:
    """The texts of the rules left to review."""
    return [r["text"] for r in kit_rules()["rules"] if r["checked"] == "review"]


@dataclass(frozen=True)
class Lists:
    """The kit's lists with the project's additions, and the patterns made from them."""
    short_forms: tuple
    units: tuple
    codes: tuple
    fixed: frozenset
    suffix_py: re.Pattern           # a version suffix at a name's end
    suffix_r: re.Pattern            # the same, where a dot works like the underscore
    unit: re.Pattern                # a settings word, alone or after a number ("month", "2 weeks")
    code: re.Pattern                # a pandas frequency code, with a number before or an anchor after ("2W", "Q-DEC")
    timed: re.Pattern               # a number and a settings word ("60 days")
    references: Reader   # what counts as a reference to a decision, a plan or a note


def lists(cfg: dict | None = None) -> Lists:
    """The lists for a project: the kit's, and what research.yml's `code:` adds (cfg None: the kit's alone)."""
    k = kit_rules()
    own = (cfg or {}).get("code") or {}
    units = tuple(dict.fromkeys(k["settings_words"] + own.get("settings_words", [])))
    words = "|".join(re.escape(u) for u in sorted(units, key=len, reverse=True))
    codes = "|".join(re.escape(c) for c in sorted(k["frequency_codes"], key=len, reverse=True))
    ends = "|".join(r"v\d+" if s == "_v<number>" else re.escape(s[1:]) for s in k["version_suffixes"])
    return Lists(tuple(dict.fromkeys(k["short_forms"] + own.get("short_forms", []))), units,
                 tuple(k["frequency_codes"]), frozenset(own.get("fixed_names", [])),
                 re.compile(rf"_(?:{ends})$", re.I), re.compile(rf"[_.](?:{ends})$", re.I),
                 re.compile(rf"\s*(?:\d+(?:\.\d+)?\s*)?(?:{words})s?\s*", re.I),
                 re.compile(rf"\d*(?:{codes})(?:-[A-Za-z]+)?"),
                 re.compile(rf"\s*\d+(?:\.\d+)?\s*(?:{words})s?\s*", re.I),
                 Reader(own.get("reference_marks", [])))


# -- findings ---------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    line: int
    kind: str                       # one of KINDS
    text: str                       # what to do

    def show(self, rel: str) -> str:
        return f"{rel}:{self.line}: {label(self.kind)}: {self.text}"


@dataclass(frozen=True)
class Gone:
    """The functions that left their files in a change, by name and by tokens (near_copy's): one that turns up in
    another file was moved there, and one whose tokens turn up under another name was renamed. Neither is new, but a
    name its body defines that the function that left didn't define (its `defined`) is read as new. `markup` has the
    names and the tokens of those with table LaTeX, which the tokens alone can't tell: they have no string's text."""
    names: frozenset = frozenset()
    tokens: frozenset = frozenset()
    defined: frozenset = frozenset()
    markup: frozenset = frozenset()


def gone(changed: list[tuple[str, str, str]]) -> Gone:
    """For each (path, text before, text after) of a change's R and Python files, the functions the text before
    defines under a name the text after doesn't ("" for a deleted file)."""
    names, tokens, defined, markup = set(), set(), set(), set()
    for rel, before, after in changed:
        if not rel.endswith((".py", ".R", ".r")):
            continue
        now = {b.name for b in near_copy.bodies(rel, after)}
        left = [b for b in near_copy.bodies(rel, before) if b.name not in now]
        names.update(b.name for b in left)
        tokens.update(tuple(b.tokens) for b in left)
        if left and (src := read(rel, before)) is not None:
            defined.update(name for name, n in defined_names(src) if any(b.line <= n <= b.end for b in left))
            drawing = _drawing(src)
            markup.update(x for b in left if b.name in drawing for x in (b.name, tuple(b.tokens)))
    return Gone(frozenset(names), frozenset(tokens), frozenset(defined), frozenset(markup))


def added_lines(before: str, after: str) -> set[int]:
    """The lines of `after` that an edit from `before` adds or changes, as a line diff finds them."""
    out = set()
    matcher = difflib.SequenceMatcher(None, lines_of(before), lines_of(after), autojunk=False)
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            out.update(range(j1 + 1, j2 + 1))
    return out


def findings(src: Source, lines: set[int] | None = None, before: list[str] | tuple = (), moved: Gone = Gone(),
             lst: Lists | None = None, markup: bool = True) -> list[Finding]:
    """The commit rules' findings in one file, on the lines given (None: every line). before: the file's earlier texts
    ([] for a new file); moved: the functions that left other files in the same change; markup: whether the
    rule on table LaTeX applies."""
    lst = lst or lists()
    added = (lambda n: True) if lines is None else lines.__contains__
    allowed = src.escaped("allowed")
    out = [*_history(src, added, lst.references), *_commented(src, added, allowed),
           *_suffixes(src, added, before, moved, lst), *_descriptions(src, lines, before, moved, allowed),
           *_nesting(src, added), *(_markup(src, added, before, moved) if markup else [])]
    out = [f for f in out if f.line not in allowed]
    literal = src.escaped("literal")
    out += [Finding(n, "settings", SETTINGS_FIX.format(value=v)) for n, v in _settings(src, added, lst)
            if n not in literal]
    out += _references(src, added, lst.references)
    return sorted(dict.fromkeys(out), key=lambda f: (f.line, KINDS.index(f.kind), f.text))


def escape_reasons(src: Source, lines: set[int] | None = None) -> list[tuple[int, str, str]]:
    """(line, allowed or literal, reason) for each escape on the lines given (None: every line)."""
    out = []
    for n, c in sorted(src.comments.items()):
        if lines is None or n in lines:
            out += [(n, m.group(1) or m.group(2), m.group(3).strip()) for m in ESCAPE_REASON.finditer(c.text)]
    return out


# -- reading a file ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Comment:
    text: str                       # after the #
    whole: bool                     # the line holds nothing else
    roxygen: bool                   # an R #' line


@dataclass(frozen=True)
class Logical:
    """A Python logical line: a statement, or a compound statement's header."""
    first: int
    last: int
    level: int                      # its indentation, in blocks
    kw: str                         # its first word (the one after async)
    colon: bool                     # it ends with :, opening a block below


class Source:
    """One file's text as the rules read it; made by read()."""

    def __init__(self, rel: str, text: str, quick: bool = False):
        self.rel, self.text, self.python, self.quick = rel, text, rel.endswith(".py"), quick
        self.body = text.removeprefix("\ufeff")
        self.lines = lines_of(self.body)
        self.comments: dict[int, Comment] = {}
        self.statements: list[tuple[int, int]] = []     # each statement's first and last line, if it holds no block
        self.blocks: list[tuple[int, int]] = []         # R: a statement holding a { block, to the line of its first {
        self.braced: list[tuple[int, set[int]]] = []    # R: such a statement's last line, and its lines outside its
                                                        # { blocks (none for a definition)
        self.headers: list[tuple[int, int]] = []        # a definition's header, to the line that opens its body
        self.openers: set[int] = set()                  # lines that end by opening a block ({ or :)
        self.long_strings: list[tuple[int, int]] = []   # the first and last line of each string over several lines
        self.header_lines = quick_question_header(self.lines, self.python) if quick else set()
        self.tree: ast.Module | None = None
        self.logical: list[Logical] = []
        self.docstrings: list[tuple[int, list[str]]] = []
        self.toks: list[tuple[str, str, int]] = []      # R tokens, comments left out
        self.spans: list[tuple[int, int]] = []          # R: each statement's first and last token
        self.starts: set[int] = set()                   # R: the token that starts each statement
        self._escaped: dict[str, set[int]] = {}

    def escaped(self, name: str) -> set[int]:
        """The lines an escape covers (`allowed` and `literal` for the rules, `typed` for the typed values, whose
        `literal:` may sit anywhere in the comment): its own line; every statement without a block that ends
        on it; every string over several lines that ends on it; in R, the lines of a statement with a block that ends
        on it, outside its { blocks, unless it is a definition; the header of a statement with a block (from its start
        to the line of its first {) when it is anywhere on it; a definition's whole header when it is anywhere on it;
        and, when it stands alone right below a line that opens a block (where Air moves a trailing comment), that line
        and the header that line ends."""
        if name in self._escaped:
            return self._escaped[name]
        mark = MARKERS[name]
        marks = {n for n, c in self.comments.items() if mark.search(c.text)}
        out = set(marks)
        for a, b in self.statements + self.long_strings:
            if b in marks:
                out.update(range(a, b + 1))
        for b, lines in self.braced:
            if b in marks:
                out.update(lines)
        for a, b in self.blocks + self.headers:
            if any(a <= m <= b for m in marks):
                out.update(range(a, b + 1))
        for m in marks:
            c = self.comments[m]
            if c.whole and c.text.lstrip().startswith(("literal" if name == "typed" else name) + ":") \
                    and m - 1 in self.openers:
                out.add(m - 1)
                out.update(n for a, b in self.headers if b == m - 1 for n in range(a, b + 1))
        self._escaped[name] = out
        return out


def read(rel: str, text: str, quick: bool = False) -> Source | None:
    """The file read for the rules; None for Python that doesn't parse (the code check refuses it already). quick: the
    file is a quick question's script (the explore class), whose header lines rules 1 and 2 leave alone."""
    src = Source(rel, text, quick)
    return src if (_read_python(src) if src.python else _read_r(src)) else None


def opening(lines: list[str], python: bool) -> int:
    """The number of lines before a script's own opening: a #! line, and in Python an encoding line."""
    k = 1 if lines and lines[0].startswith("#!") else 0
    return k + (python and k < len(lines) and bool(CODING.match(lines[k])))


def r_complete(src: Source) -> bool:
    """Whether R text is whole as R's parser needs it: every string and quoted name closes, and the brackets pair up.
    A half-made edit often isn't, and its comments can't be told from its strings."""
    stack = []
    for kind, t, _ in src.toks:
        if kind == "op" and t in ("\"", "'", "`"):
            return False
        if kind == "op" and t in near_copy.OPEN:
            stack.append(near_copy.CLOSE[near_copy.OPEN.index(t)])
        elif kind == "op" and t in near_copy.CLOSE and (not stack or stack.pop() != t):
            return False
    return not stack


def quick_question_header(lines: list[str], python: bool) -> set[int]:
    """The lines of a quick question's header (`# Question:`, `# Date:`, `# Commit:`): each such line in the file's
    opening run of comment lines, after any #! line and Python's encoding line. Other comment lines may sit between. A
    question wrapped over several lines goes on in lines indented further than its first."""
    k = opening(lines, python)
    out, question = set(), False
    while k < len(lines) and lines[k].lstrip().startswith("#"):
        m = HEADER.match(lines[k])
        if m or (question and WRAPPED.match(lines[k])):
            out.add(k + 1)
        question = m.group(1) == "Question" if m else question and bool(WRAPPED.match(lines[k]))
        k += 1
    return out


def _read_python(src: Source) -> bool:
    src.tree = parse_python(src.text)
    if src.tree is None:
        return False
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src.body).readline))
    except (tokenize.TokenError, SyntaxError):
        return False
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER}
    level, start, words, last, opened = 0, None, [], None, []
    for tok in toks:
        if tok.type == tokenize.COMMENT:
            row, col = tok.start
            src.comments[row] = Comment(tok.string[1:], not src.lines[row - 1][:col].strip(), False)
        elif tok.type == F_STRING[0]:
            opened.append(tok.start[0])
        elif tok.type in (tokenize.STRING, F_STRING[1]):
            first = tok.start[0] if tok.type == tokenize.STRING else opened.pop()
            if first < tok.end[0]:
                src.long_strings.append((first, tok.end[0]))
        elif tok.type == tokenize.INDENT:
            level += 1
        elif tok.type == tokenize.DEDENT:
            level -= 1
        elif tok.type == tokenize.NEWLINE:
            if start is not None:
                kw = words[1] if words[0] == "async" and len(words) > 1 else words[0]
                src.logical.append(Logical(start[0], tok.start[0], start[1], kw,
                                           last.type == tokenize.OP and last.string == ":"))
            start, words = None, []
        if tok.type not in skip and tok.type != tokenize.NEWLINE:
            if start is None:
                start = (tok.start[0], level)
            if len(words) < 2:
                words.append(tok.string)
            last = tok
    for lg in src.logical:
        src.statements.append((lg.first, lg.last))
        if lg.kw == "def":
            src.headers.append((lg.first, lg.last))
        if lg.colon:
            src.openers.add(lg.last)
    for node in ast.walk(src.tree):
        if (doc := docstring_of(node)) is not None:
            src.docstrings.append((doc.lineno, (ast.get_source_segment(src.body, doc) or "").split("\n")))
    return True


def reads_docstrings(tree: ast.Module) -> tuple[bool, bool]:
    """Whether code shows a docstring as a program's help, and whether it uses one in another way."""
    shown = {id(k.value) for n in ast.walk(tree) if isinstance(n, ast.Call) for k in n.keywords if k.arg in HELP}
    reads = [id(n) in shown for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in ("__doc__", "getdoc")
             or isinstance(n, ast.Attribute) and n.attr in ("__doc__", "getdoc")
             or isinstance(n, ast.Constant) and n.value == "__doc__"]
    return any(reads), not all(reads)


def fixed_docstrings(src: Source) -> set[int]:
    """The first lines of the docstrings whose text must stay as it is: all of them when the code reads one for more
    than a program's help, and those with an example that a test can run (`>>>`)."""
    used = src.tree is not None and reads_docstrings(src.tree)[1]
    return {first for first, rows in src.docstrings if used or any(">>>" in row for row in rows)}


def program_lines(src: Source) -> set[int]:
    """The comment lines that a program reads, whose text must stay as it is: the `#!` line, and in Python the line
    with the file's encoding and the package list, from `# /// script` to `# ///`."""
    out, start = {1} if src.lines and src.lines[0].startswith("#!") else set(), None
    for n, line in enumerate(src.lines if src.python else (), 1):
        if n <= 2 and CODING.match(line):                         # Python reads it in the first two lines
            out.add(n)
        if start is None:
            start = n if PACKAGE_LIST.match(line) else None
        elif line.rstrip() == "# ///":
            out.update(range(start, n + 1))
            start = None
        elif not line.startswith("#"):
            start = None
    return out


def docstring_of(node) -> ast.Constant | None:
    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body \
            and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) \
            and isinstance(node.body[0].value.value, str):
        return node.body[0].value
    return None


def _read_r(src: Source) -> bool:
    every = near_copy._r_tokens(src.body, comments=True)
    before = "nl"
    for kind, t, line in every:
        if kind == "comment":
            src.comments[line] = Comment(t[1:], before == "nl", t.startswith("#'"))
        before = kind
    src.toks = toks = [x for x in every if x[0] != "comment"]
    src.long_strings = [(x[2], _last_line(x)) for x in toks if x[0] == "str" and "\n" in x[1]]
    spans, todo = [], [(0, len(toks))]
    while todo:                                     # each braced block's statements, as well as the top level's
        i, end = todo.pop()
        while i < end:
            kind, t, _ = toks[i]
            if kind == "nl" or (kind == "op" and t == ";"):
                i += 1
                continue
            j = min(near_copy._expression_end(toks, i), end - 1)
            spans.append((i, j))
            k = i
            while k <= j:
                if toks[k][0] == "op" and toks[k][1] == "{":
                    close = min(near_copy._close(toks, k), j)
                    todo.append((k + 1, close))
                    k = close + 1
                else:
                    k += 1
            i = j + 1
    for i, j in spans:
        brace = next((k for k in range(i, j + 1) if toks[k][:2] == ("op", "{")), None)
        if brace is None:
            src.statements.append((toks[i][2], _last_line(toks[j])))
        else:
            src.blocks.append((toks[i][2], toks[brace][2]))
            if _r_function_at(toks, i) is None:
                src.braced.append((_last_line(toks[j]), _outside_braces(toks, i, j)))
    src.spans, src.starts = spans, {i for i, _ in spans}
    for i in sorted(src.starts):
        if (h := _r_header(toks, i)) is not None:
            src.headers.append(h)
    src.openers = {line for k, (kind, t, line) in enumerate(toks)
                   if kind == "op" and t == "{" and (k + 1 == len(toks) or toks[k + 1][0] == "nl")}
    return True


def _outside_braces(toks: list, i: int, j: int) -> set[int]:
    """The lines of the statement from token i to j that aren't inside one of its { blocks: a block's own { and } lines
    count as the statement's."""
    out, k = set(range(toks[i][2], _last_line(toks[j]) + 1)), i
    while k <= j:
        if toks[k][:2] == ("op", "{"):
            close = min(near_copy._close(toks, k), j)
            out -= set(range(toks[k][2] + 1, toks[close][2]))
            k = close
        k += 1
    return out


def _last_line(tok: tuple[str, str, int]) -> int:
    return tok[2] + tok[1].count("\n")


def _next(toks: list, i: int) -> int:
    """The index of the first token at or after i that isn't a line break."""
    while i < len(toks) and toks[i][0] == "nl":
        i += 1
    return i


def _r_function_at(toks: list, i: int) -> int | None:
    """The index of the `(` of a `name <- function(` or `name <- \\(` that starts at token i, else None."""
    if toks[i][0] != "id" or i + 1 >= len(toks) or toks[i + 1][1] not in ("<-", "=", "<<-"):
        return None
    j = _next(toks, i + 2)
    return j + 1 if j + 1 < len(toks) and toks[j][1] in ("function", "\\") and toks[j + 1][1] == "(" else None


def _r_header(toks: list, i: int) -> tuple[int, int] | None:
    """A definition's header from its name to the line of the `{` that opens its body (or the formals' end)."""
    paren = _r_function_at(toks, i)
    if paren is None:
        return None
    close = near_copy._close(toks, paren)
    b = _next(toks, close + 1)
    return toks[i][2], toks[b][2] if b < len(toks) and toks[b][1] == "{" else toks[close][2]


def _without_reason(text: str) -> str:
    return REASON.sub("", text, count=1)


# -- rule 1: history in comments --------------------------------------------------------------------------------------

def history_hit(text: str) -> str | None:
    """The first piece of history in a comment's text: an ISO date (not one right after "accessed"), a word or a
    phrase of the list, or Task, Step or Phase with a number."""
    hits = [m for m in DATE.finditer(text) if not ACCESSED.search(text[:m.start()])][:1]
    hits += [m for m in (HISTORY_WORDS.search(text), STEP.search(text)) if m]
    return min(hits, key=lambda m: m.start()).group() if hits else None


def _history(src: Source, added, reader: Reader) -> list[Finding]:
    return [Finding(n, "history", HISTORY_FIX.format(hit=hit)) for n, hit in history_lines(src, reader) if added(n)]


def history_lines(src: Source, reader: Reader) -> list[tuple[int, str]]:
    """(line, the first piece of history) for each comment line and docstring row that has one. The text of a reference
    isn't read: a plan's file name often has a date in it."""
    rows = [(n, c.text[1:] if c.roxygen else c.text) for n, c in src.comments.items() if n not in src.header_lines]
    rows += [(n, row) for first, doc in src.docstrings for n, row in enumerate(doc, first)]
    return [(n, hit) for n, row in rows if (hit := history_hit(reader.rest(_without_reason(row))))]


# -- a reference to a decision, a plan or a note -----------------------------------------------------------------------

def comment_parts(text: str) -> list[tuple[int, int]]:
    """A comment's text in parts that are read one by one, as (start, end): what it says, and the reason after the
    mark of an exception (`allowed:`, `literal:`)."""
    m = ESCAPE_MARK.search(text)
    return [(0, m.start()), (m.end(), len(text))] if m else [(0, len(text))]


def _references(src: Source, added, reader: Reader) -> list[Finding]:
    """A reference that isn't in brackets of its own after the reason. An exception clears a line, but not a reference
    in the exception's own reason. A quick question's script is exempt: a package leaves it out."""
    if src.quick:
        return []
    cleared, out = src.escaped("allowed") | src.escaped("release-ok"), []
    programs, fixed = program_lines(src), fixed_docstrings(src)

    def find(n: int, text: str, stays: str) -> None:
        """stays: the advice for text that the build can't change, in which brackets don't help."""
        hits = [r.text for r in reader.references(text)] if stays else reader.problems(text)
        if hits:
            advice = stays or (NEEDED_FIX if f"({hits[0]})" in text else REFERENCE_FIX)
            out.append(Finding(n, "reference", advice.format(ref=hits[0])))
    for n, c in src.comments.items():
        for k, (a, b) in enumerate(comment_parts(c.text) if added(n) else ()):
            if k or n not in cleared:
                find(n, c.text[a:b], HELP_FIX if c.roxygen else PROGRAM_FIX if n in programs else "")
    for first, rows in src.docstrings:
        for n, row in enumerate(rows, first):
            if added(n) and n not in cleared:
                find(n, row, DOCSTRING_FIX if first in fixed else "")
    return out


# -- rule 2: commented-out code ---------------------------------------------------------------------------------------

def _candidate(src: Source, n: int, c: Comment) -> bool:
    """A comment rule 2 reads: a whole line (a comment after code annotates it), and not the header block, a roxygen
    line, a tool's directive or one of the kit's marks."""
    return c.whole and n not in src.header_lines and not c.roxygen \
        and not c.text.lstrip().lower().startswith(DIRECTIVES) and bool(_without_reason(c.text).strip())


def _commented(src: Source, added, allowed: set[int]) -> list[Finding]:
    spans = _python_code_comments(src, added) if src.python else [
        (n, n) for n, c in src.comments.items() if _candidate(src, n, c) and r_reads_as_code(_without_reason(c.text))]
    out = []
    for a, b in sorted(set(spans)):
        rows = [n for n in range(a, b + 1) if added(n)]
        if rows and not any(n in allowed for n in range(a, b + 1)):
            out.append(Finding(rows[0], "commented", COMMENTED_FIX))
    return out


def _python_code_comments(src: Source, added) -> list[tuple[int, int]]:
    """The line spans of commented-out Python that hold an added line: consecutive comment lines read as one block,
    then from each line that starts an unfinished statement, and each line alone. Only the runs of comment lines that
    hold an added line are read."""
    texts = {n: _without_reason(c.text) for n, c in src.comments.items() if _candidate(src, n, c)}
    spans, run = [], []
    for n in sorted(texts) + [None]:
        if run and (n is None or n != run[-1] + 1):
            if any(added(m) for m in run):
                spans += _block_spans(run, [texts[m] for m in run], added)
            run = []
        if n is not None:
            run.append(n)
    return spans


def _block_spans(run: list[int], texts: list[str], added) -> list[tuple[int, int]]:
    """A run's spans of commented-out Python. A line alone is tried only when it is added, and a statement over several
    lines only from a line with an added line at most MAX_BLOCK lines below it, at most MAX_PARSES times a run."""
    out = _doing_spans(run, texts)
    near = set()                                    # the lines a statement holding an added line can start from
    for k, n in enumerate(run):
        if added(n):
            near.update(range(max(0, k - MAX_BLOCK + 1), k + 1))
    i, budget = 0, MAX_PARSES
    while i < len(run):
        t = texts[i].strip()
        if added(run[i]) and _doing(t):
            out.append((run[i], run[i]))
        elif i in near and budget > 0 and _unfinished(t) and _could_start(t):
            for j in range(i + 1, min(len(run), i + MAX_BLOCK)):
                budget -= 1
                if parse_python(textwrap.dedent("\n".join(texts[i:j + 1]))) is not None:
                    out += _doing_spans(run[i:j + 1], texts[i:j + 1])
                    i = j
                    break
                if budget <= 0:
                    break
        i += 1
    return out


def _doing_spans(run: list[int], texts: list[str]) -> list[tuple[int, int]]:
    block = textwrap.dedent("\n".join(texts))
    tree = parse_python(block)
    return [] if tree is None else [(run[s.lineno - 1], run[s.end_lineno - 1]) for s in tree.body if _does(s, block)]


def _doing(text: str) -> bool:
    tree = parse_python(text) if text else None
    return tree is not None and any(_does(s, text) for s in tree.body)


def _could_start(text: str) -> bool:
    """Whether a line left open could start a statement: it parses once its trailing comma or backslash is dropped, a
    value is put where an operator waits for one, its open brackets are closed, and a compound statement's header is
    given a body. Prose fails here in a few parses, so the tries to finish a statement go to lines that look like
    code."""
    line = text.rstrip().removesuffix("\\").rstrip().removesuffix(",")
    shut = []
    for ch in line:
        if ch in "([{":
            shut.append(")]}"["([{".index(ch)])
        elif shut and ch == shut[-1]:
            shut.pop()
    closers = "".join(reversed(shut))
    return any(parse_python(textwrap.dedent(core + closers + body)) is not None
               for core in (line, line + " 0") for body in ("", " pass", ": pass"))


def _unfinished(text: str) -> bool:
    """A line that a statement continues below: a compound statement's header, or an open bracket."""
    return text.endswith((":", "\\", ",")) or sum(map(text.count, "([{")) > sum(map(text.count, ")]}"))


def _does(stmt: ast.stmt, text: str) -> bool:
    """A statement that does something: an assignment with a value, an import, a return and the like, a compound
    statement, or an expression that is a call (its name followed directly by `(`), a subscript or a method call."""
    if isinstance(stmt, ast.AnnAssign):
        return stmt.value is not None
    if isinstance(stmt, DOES):
        return True
    if isinstance(stmt, ast.Expr):
        v = stmt.value
        if isinstance(v, ast.Subscript) or (isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute)):
            return True
        if isinstance(v, ast.Call):
            row = text.split("\n")[v.func.end_lineno - 1].encode()
            return row[v.func.end_col_offset:v.func.end_col_offset + 1] == b"("
    return False


def r_reads_as_code(text: str) -> bool:
    """An R comment that reads as code: an assignment of more than plain words, a call that fills the comment, a line
    that starts as code does, or one that ends in a pipe or a lone brace. `name = ` is prose here."""
    t = text.strip()
    if R_STARTS.match(t) or R_ENDS.search(t):
        return True
    if (m := R_ASSIGNS.fullmatch(t)) and not PLAIN.fullmatch(m.group("value").strip()):
        return True
    return bool(m := R_CALLS.match(t)) and _closes_last(t, m.end() - 1)


def _closes_last(text: str, k: int) -> bool:
    """Whether the bracket at k closes at the text's last character; quoted text is skipped."""
    depth, quote, i = 0, None, k
    while i < len(text):
        c = text[i]
        if quote:
            i += c == "\\"
            quote = None if c == quote else quote
        elif c in "\"'":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i == len(text) - 1
        i += 1
    return False


# -- rule 3: version suffixes -----------------------------------------------------------------------------------------

def defined_names(src: Source) -> list[tuple[str, int]]:
    """(name, line) of each name the file defines: functions and their arguments, names assigned to, and the columns
    a line creates."""
    return _python_names(src.tree) if src.python else _r_names(src.toks, src.starts)


def _python_names(tree: ast.Module) -> list[tuple[str, int]]:
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append((n.name, n.lineno))
        elif isinstance(n, ast.arg):
            out.append((n.arg, n.lineno))
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.append((n.id, n.lineno))
        elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store) and isinstance(n.slice, ast.Constant) \
                and isinstance(n.slice.value, str):
            out.append((n.slice.value, n.slice.lineno))          # df["col"] = ...
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "assign":
            out += [(k.arg, k.lineno) for k in n.keywords if k.arg]
    return out


def _r_names(toks: list, starts: set[int]) -> list[tuple[str, int]]:
    out = []
    for i, (kind, t, line) in enumerate(toks):
        if kind == "id" and i in starts:
            k = i
            while k + 2 < len(toks) and toks[k + 1][1] == "$" and toks[k + 2][0] == "id":
                k += 2                                            # df$col <-
            op = toks[k + 1][1] if k + 1 < len(toks) else ""
            if op in ("<-", "<<-") or (k == i and _r_function_at(toks, i) is not None):
                out.append((toks[k][1].strip("`"), toks[k][2]))
        if kind == "id" and i + 2 < len(toks) and toks[i + 1][1] == ":" and toks[i + 2][1] == "=":
            out.append((t.strip("`"), line))                     # data.table's col :=
        if t in ("function", "\\") and i + 1 < len(toks) and toks[i + 1][1] == "(":     # formals
            out += [(toks[a[0]][1].strip("`"), toks[a[0]][2]) for _, a in _r_args(toks, i + 1)
                    if toks[a[0]][0] == "id"]
        if kind == "id" and t in ("mutate", "transmute") and i + 1 < len(toks) and toks[i + 1][1] == "(" \
                and (i == 0 or toks[i - 1][1] not in ("$", "@")):
            out += [(name, toks[a[0]][2]) for name, a in _r_args(toks, i + 1) if name is not None]
    return out


def _r_args(toks: list, paren: int) -> list[tuple[str | None, list[int]]]:
    """The arguments of the call whose `(` is at `paren`, line breaks left out: (its name, the token indices of the
    name, the = and the value) for a named one, (None, the value's token indices) for one by position. A formal
    without a default is (None, [its index])."""
    out, cur, depth = [], [], 0
    for k in range(paren + 1, near_copy._close(toks, paren) + 1):
        kind, t, _ = toks[k]
        if kind == "op" and t in near_copy.CLOSE and depth == 0:
            break
        if kind == "op" and t in near_copy.OPEN:
            depth += 1
        elif kind == "op" and t in near_copy.CLOSE:
            depth -= 1
        elif kind == "op" and t == "," and depth == 0:
            out.append(cur)
            cur = []
            continue
        if kind != "nl":
            cur.append(k)
    out.append(cur)
    return [(toks[a[0]][1].strip("`") if _named(toks, a) else None, a) for a in out if a]


def _named(toks: list, arg: list[int]) -> bool:
    """An argument written `name = value`."""
    return len(arg) >= 2 and toks[arg[0]][0] == "id" and toks[arg[1]][:2] == ("op", "=")


def _value(toks: list, name: str | None, arg: list[int]) -> list[int]:
    return arg[2:] if name is not None else arg


def _moved_lines(src: Source, moved: Gone) -> tuple[set[int], set[tuple[str, int]]]:
    """The lines of the functions that came from other files, or were renamed, in this change; and (name, line) of
    each such function's own name when the function that left had another name, so that a new name is still read."""
    if not moved.names and not moved.tokens:
        return set(), set()
    lines, renamed = set(), set()
    for b in near_copy.bodies(src.rel, src.text):
        if b.name in moved.names or tuple(b.tokens) in moved.tokens:
            lines.update(range(b.line, b.end + 1))
            if b.name not in moved.names:
                renamed.add((b.name.rsplit(".", 1)[-1] if src.python else b.name, b.line))
    return lines, renamed


def _suffixes(src: Source, added, before, moved: Gone, lst: Lists) -> list[Finding]:
    pattern = lst.suffix_py if src.python else lst.suffix_r
    old = {name for text in before if (b := read(src.rel, text)) is not None for name, _ in defined_names(b)}
    skip, renamed = _moved_lines(src, moved)
    first = {}
    for name, n in defined_names(src):
        if added(n) and (n not in skip or (name, n) in renamed or name not in moved.defined) \
                and (name not in first or n < first[name]):
            first[name] = n
    return [Finding(n, "suffix", SUFFIX_FIX.format(name=name)) for name, n in sorted(first.items(), key=lambda x: x[1])
            if name not in old and name not in lst.fixed and (m := pattern.search(name))
            and name[:m.start()].lower() not in QUESTIONS]


# -- rule 4: settings words -------------------------------------------------------------------------------------------

def _settings(src: Source, added, lst: Lists) -> list[tuple[int, str]]:
    found = _python_settings(src.tree, lst) if src.python else _r_settings(src.toks, lst)
    return sorted((n, v) for n, v in found if added(n))


def _python_call_name(call: ast.Call) -> str:
    """The name a call is made by: a method's or a function's ("" for any other call)."""
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _python_unit_args(call: ast.Call) -> list[ast.expr]:
    method = isinstance(call.func, ast.Attribute)
    name = _python_call_name(call)
    named = {k.arg: k.value for k in call.keywords if k.arg}
    first = call.args[:1]
    if method and name == "resample":
        found = [named.get("rule"), *first]
    elif method and name in ("to_period", "asfreq", "floor", "ceil", "round"):
        found = [named.get("freq"), *first]
    elif name in ("Grouper", "date_range", "period_range"):
        found = [named.get("freq")]
    else:
        found = []
    return [x for x in found if x is not None]


def _python_settings(tree: ast.Module, lst: Lists) -> list[tuple[int, str]]:
    """A string that is only a number and a settings word, outside docstrings and labels; and a settings word or a
    frequency code at a listed function's unit argument."""
    docs = {id(d) for n in ast.walk(tree) if (d := docstring_of(n)) is not None}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    labels = {id(x) for c in calls for k in c.keywords if k.arg in LABELS for x in ast.walk(k.value)}
    labels |= {id(x) for c in calls if _python_call_name(c) in PY_LABEL_CALLS
               for a in [*c.args, *(k.value for k in c.keywords)] for x in ast.walk(a)}
    hits, skip = {}, docs | labels
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip \
                and lst.timed.fullmatch(n.value):
            hits[id(n)] = n
    for c in calls:
        for n in _python_unit_args(c):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) \
                    and (lst.unit.fullmatch(n.value) or lst.code.fullmatch(n.value)):
                hits[id(n)] = n
    return [(n.lineno, n.value) for n in hits.values()]


def r_string(token: str) -> str:
    """The text of an R string token, raw strings included."""
    m = re.fullmatch(r"[rR]([\"'])(-*)[(\[{](.*)[)\]}]\2\1", token, re.S)
    return m.group(3) if m else token[1:-1]


def _r_labels(toks: list) -> set[int]:
    """The tokens of text a reader sees: the values of label arguments, every argument of a label call, and the right
    side of a case_when() or case_match() formula and its .default; a ggplot scale's name."""
    out = set()
    for k, (kind, t, _) in enumerate(toks):
        if kind != "op" or t != "(":
            continue
        call = toks[k - 1][1] if k and toks[k - 1][0] == "id" else ""
        for name, a in _r_args(toks, k):
            if name in LABELS or call in R_LABEL_CALLS or (name == "name" and call.startswith("scale_")) \
                    or (name == ".default" and call in R_CASES):
                out.update(_value(toks, name, a))
            elif call in R_CASES:
                tilde = next((j for j, i in enumerate(a) if toks[i][:2] == ("op", "~")), None)
                out.update(a[tilde + 1:] if tilde is not None else ())
    return out


def _r_settings(toks: list, lst: Lists) -> list[tuple[int, str]]:
    """A string that is only a number and a settings word, outside labels; and a settings word at a listed function's
    unit argument."""
    labels, hits = _r_labels(toks), {}
    for k, (kind, t, line) in enumerate(toks):
        if kind == "str" and k not in labels and lst.timed.fullmatch(r_string(t)):
            hits[k] = (line, r_string(t))
        if kind == "id" and t in R_UNIT_ARGS and k + 1 < len(toks) and toks[k + 1][1] == "(" \
                and (k == 0 or toks[k - 1][1] not in ("$", "@")):
            formals, units = R_UNIT_ARGS[t]
            for formal, a in _r_matched(toks, k, formals).items():
                if formal in units and len(a) == 1 and toks[a[0]][0] == "str" \
                        and lst.unit.fullmatch(r_string(toks[a[0]][1])):
                    hits[a[0]] = (toks[a[0]][2], r_string(toks[a[0]][1]))
    return list(hits.values())


def _r_matched(toks: list, k: int, formals: tuple) -> dict[str, list[int]]:
    """The value tokens of the call at k (its name) that R matches to each of these formals: names exactly, then by a
    unique prefix, then the arguments by position in order. Behind a pipe the left side is the first argument by
    position, unless magrittr's `.` or the native pipe's `_` stands for it among the arguments."""
    args = _r_args(toks, k + 1)
    bound, plain = {}, []
    for name, a in args:
        if name is None:
            plain.append(a)
            continue
        prefix = [f for f in formals if f.startswith(name)]
        target = name if name in formals else prefix[0] if len(prefix) == 1 else None
        if target is not None and target not in bound:
            bound[target] = _value(toks, name, a)
    if _r_piped(toks, k) and not any(len(v) == 1 and toks[v[0]][1] in (".", "_")
                                     for name, a in args for v in [_value(toks, name, a)]):
        plain.insert(0, [])
    free = [f for f in formals if f not in bound]
    bound.update((f, a) for f, a in zip(free, plain) if a)
    return bound


def _r_piped(toks: list, k: int) -> bool:
    """Whether the call whose name is at k is the right side of a pipe (`pkg::` before the name allowed)."""
    j = k - 1
    if j >= 1 and toks[j][1] in ("::", ":::") and toks[j - 1][0] == "id":
        j -= 2
    while j >= 0 and toks[j][0] == "nl":
        j -= 1
    return j >= 0 and toks[j][0] == "op" and toks[j][1] in R_PIPES


# -- rule 5: a script or function without a description ---------------------------------------------------------------

def _descriptions(src: Source, lines: set[int] | None, before, moved: Gone, allowed: set[int]) -> list[Finding]:
    out = []
    if not before and (n := _undescribed_script(src, allowed)) is not None:
        out.append(Finding(n, "description", SCRIPT_FIX))
    old = {b.name for text in before for b in near_copy.bodies(src.rel, text)}
    for name, line, top, documented, tokens in _functions(src):
        if (lines is not None and line not in lines) or name in old or name in moved.names or tokens in moved.tokens:
            continue
        above = [c for c in (src.comments.get(top - 1), src.comments.get(line - 1)) if c and c.whole]
        if not documented and not above:
            out.append(Finding(line, "description", FUNCTION_FIX.format(name=name)))
    return out


def _functions(src: Source):
    """(name, definition line, the line it starts on (its first decorator's, if any), whether it has a docstring, its
    tokens) for each top-level function and method; nested functions, lambdas, Python's __double__ methods and a
    function named main (a script's entry point) are exempt."""
    bodies = {(b.name, b.line): tuple(b.tokens) for b in near_copy.bodies(src.rel, src.text)}
    if not src.python:
        yield from ((b.name, b.line, b.line, False, bodies[(b.name, b.line)])
                    for b in near_copy.r_bodies(src.rel, src.text) if b.name != "main")
        return
    for node in src.tree.body:
        inner = [(m, f"{node.name}.{getattr(m, 'name', '')}") for m in node.body] if isinstance(node, ast.ClassDef) \
            else [(node, getattr(node, "name", ""))]
        for fn, name in inner:
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name != "main" and \
                    not (fn.name.startswith("__") and fn.name.endswith("__")):
                top = min([d.lineno for d in fn.decorator_list] + [fn.lineno])
                yield name, fn.lineno, top, docstring_of(fn) is not None, bodies.get((name, fn.lineno))


def _undescribed_script(src: Source, allowed: set[int]) -> int | None:
    """The first line of code of a script with no comment or docstring above it (after any #! line and Python's
    encoding line), unless an escape is on that line or on the file's first comment; else None."""
    rows = src.lines
    k = opening(rows, src.python)
    doc = docstring_of(src.tree) if src.python else None
    for n in range(k + 1, len(rows) + 1):
        if not rows[n - 1].strip():
            continue
        c = src.comments.get(n)
        if (c and c.whole) or (doc is not None and doc.lineno == n):
            return None
        first = sorted(m for m, c in src.comments.items() if c.whole and m > k)[:1]
        return None if n in allowed or (first and ALLOWED.search(src.comments[first[0]].text)) else n
    return None


# -- rule 6: nesting --------------------------------------------------------------------------------------------------

def _nesting(src: Source, added) -> list[Finding]:
    """A finding at the line that opens the sixth level, for each sixth level with an added line in it."""
    found = _python_nesting(src, added) if src.python else _r_nesting(src.toks, added)
    return [Finding(n, "nesting", NESTING_FIX) for n in dict.fromkeys(found)]


def _python_nesting(src: Source, added) -> list[int]:
    """Levels from the indentation of the lines that open blocks; an elif, else, except or finally sits at its
    statement's level and counts as its opener (the syntax tree can't tell elif from else: if)."""
    soft = set()                                    # match and case are words only where they open a block
    for n in ast.walk(src.tree):
        if isinstance(n, getattr(ast, "Match", ())):
            soft |= {n.lineno} | {c.pattern.lineno for c in n.cases}
    stack, out = [], []                             # (indentation, the line that opened the level)
    for lg in src.logical:
        same = None
        while stack and stack[-1][0] >= lg.level:
            popped = stack.pop()
            same = popped[1] if popped[0] == lg.level else same
        if lg.kw in BLOCKS or (lg.kw in ("match", "case") and lg.first in soft):
            stack.append((lg.level, same if lg.kw in CLAUSES and same is not None else lg.first))
        if len(stack) > LEVELS and any(added(n) for n in range(lg.first, lg.last + 1)):
            out.append(stack[LEVELS][1])
    return out


def _r_double_braces(toks: list) -> set[int]:
    """The inner { and } of each {{ ... }}: a { right after a {, whose } comes right before the outer one's }."""
    out = set()
    for k in range(1, len(toks)):
        if toks[k][:2] == toks[k - 1][:2] == ("op", "{"):
            close, outer = near_copy._close(toks, k), near_copy._close(toks, k - 1)
            if close + 1 == outer and toks[close][1] == "}":
                out |= {k, close}
    return out


def _r_nesting(toks: list, added) -> list[int]:
    """Levels are the open braces before a token; an else's brace counts as the opener of the brace before it, and
    tidy evaluation's {{ x }} counts once."""
    inner = _r_double_braces(toks)
    stack, closed, pending, out = [], {}, None, []  # pending: an else's (depth, opener), for its brace
    for k, (kind, t, line) in enumerate(toks):
        if kind == "nl" or k in inner:
            continue
        deep = len(stack) > LEVELS and any(added(n) for n in range(line, _last_line(toks[k]) + 1))
        if kind == "op" and t == "{":
            if deep:
                out.append(stack[LEVELS])
            opener = pending[1] if pending and pending[0] == len(stack) else line
            pending = None
            stack.append(opener)
            continue
        if kind == "op" and t == "}":
            if stack:
                opener = stack.pop()
                closed[len(stack)] = opener
            deep = len(stack) > LEVELS and added(line)
        elif kind == "id" and t == "else":
            j = k - 1
            while j >= 0 and toks[j][0] == "nl":
                j -= 1
            if j >= 0 and toks[j][1] == "}" and len(stack) in closed:
                pending = (len(stack), closed[len(stack)])
        if deep:
            out.append(stack[LEVELS])
    return out


# -- rule 7: table LaTeX ----------------------------------------------------------------------------------------------

def _markup(src: Source, added, before, moved: Gone) -> list[Finding]:
    """Table LaTeX on an added line, one finding a line, unless the function around it had table LaTeX before the
    change: in one of the file's earlier texts, or as a function that left its file. Code outside functions counts as
    one function. The kit's own table files are left out."""
    if kits_table_file(src.rel, src.text):
        return []
    hits: dict[int, str] = {}
    for lines, what in _table_latex(src):
        if (n := next((n for n in lines if added(n)), None)) is not None:
            hits.setdefault(n, what)
    if not hits:
        return []
    old = {name for text in before if (b := read(src.rel, text)) is not None for name in _drawing(b)}
    funcs, out = near_copy.bodies(src.rel, src.text), []
    for n, what in hits.items():
        f = _function_at(funcs, n)
        if (f.name if f else None) not in old and not (f and {f.name, tuple(f.tokens)} & moved.markup):
            inside = any(a <= n < b for a, b in src.long_strings)
            out.append(Finding(n, "markup", MARKUP_FIX.format(what=what) + (MARKUP_INSIDE if inside else "")))
    return out


def _drawing(src: Source) -> set[str | None]:
    """The names of the functions and methods with table LaTeX in them; None stands for the code outside them."""
    funcs = near_copy.bodies(src.rel, src.text)
    found = [_function_at(funcs, lines[0]) for lines, _ in _table_latex(src)]
    return {f.name if f else None for f in found}


def _function_at(funcs: list[near_copy.Body], n: int) -> near_copy.Body | None:
    """The top-level function or the method line n is in, so that a nested function is part of the one around it."""
    return next((f for f in funcs if f.line <= n <= f.end), None)


def _table_latex(src: Source) -> list[tuple[list[int], str]]:
    """Each piece of table LaTeX in a file: the lines a finding may name, in order, and what it is."""
    out = []
    for strings in _python_strings(src.tree) if src.python else _r_strings(src):
        for value, first, last in strings:
            out += [([n], f"{command} in a string") for n, command in _command_lines(src, value, first, last)]
        if row := _row_lines(src, strings):
            out.append((row, "a table row built by hand"))
    calls = _python_table_calls(src.tree) if src.python else _r_table_calls(src.toks)
    return out + [(list(range(first, last + 1)), f"{name}() can write a LaTeX table here")
                  for name, first, last in calls]


def _python_strings(tree: ast.Module) -> list[list[tuple[str, int, int]]]:
    """Each statement's strings as (value, first line, last line), an f-string's parts among them; docstrings, the
    strings of a search, and the marks a text is escaped for left out: a dictionary's keys without a letter or a digit,
    and a list or a tuple of nothing but such strings. The statements inside a block are statements of their own."""
    skip = {id(d) for n in ast.walk(tree) if (d := docstring_of(n)) is not None}
    out: dict[int, list] = {}
    todo = [(tree, 0)]
    while todo:
        node, statement = todo.pop()
        if isinstance(node, ast.stmt):
            statement = id(node)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            out.setdefault(statement, []).append((node.value, node.lineno, node.end_lineno))
        skip.update(map(id, _python_searched(node)))                 # read before the nodes inside it
        if isinstance(node, ast.Dict):
            skip.update(id(k) for k in node.keys if isinstance(k, ast.Constant) and MARKS.fullmatch(str(k.value)))
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)) and all(
                isinstance(x, ast.Constant) and TYPED_MARKS.fullmatch(str(x.value)) for x in node.elts):
            skip.update(map(id, node.elts))
        todo += [(child, statement) for child in ast.iter_child_nodes(node)]
    return list(out.values())


def _python_searched(node: ast.AST) -> list[ast.AST]:
    """The strings of a node that write no text: an operand of in, not in, == or !=, the first argument of a method that
    searches, and all of an error's or a warning's message. The text a replacement puts in isn't one of them."""
    if isinstance(node, ast.Compare):
        sides = [node.left, *node.comparators]
        return [x for k, op in enumerate(node.ops) if isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq))
                for side in sides[k:k + 2] for x in _python_text(side)]
    if isinstance(node, ast.Raise) or (isinstance(node, ast.Assert) and node.msg is not None):
        return list(ast.walk(node if isinstance(node, ast.Raise) else node.msg))
    if isinstance(node, ast.Call):
        owner = node.func.value if isinstance(node.func, ast.Attribute) else None
        name = _python_call_name(node)
        if owner is not None and name in PY_SEARCHES:
            given = node.args[:1] + [k.value for k in node.keywords if k.arg in ("sep", "pat")]
            return [x for value in given for x in _python_text(value)]
        if name == "warn" and (owner is None or (isinstance(owner, ast.Name) and owner.id == "warnings")):
            return list(ast.walk(node))
    return []


def _python_text(node: ast.expr) -> list[ast.expr]:
    """The strings of a text typed in place: alone, in an f-string, joined with +, filled with %, or several in a
    bracket. A string given to a call or to a name inside it isn't one of them."""
    if isinstance(node, ast.Constant):
        return [node]
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        parts = [node.left, node.right]
    else:
        parts = node.values if isinstance(node, ast.JoinedStr) else getattr(node, "elts", [])
    return [x for part in parts for x in _python_text(part)]


def _r_strings(src: Source) -> list[list[tuple[str, int, int]]]:
    """The same for R, where the keys are the names in a call, and the list is a c(). The statements inside a { block
    are statements of their own."""
    searched = _r_searched(src.toks)
    statement = [-1] * len(src.toks)
    for i, j in sorted(src.spans, key=lambda s: s[0] - s[1]):        # the longest first, so the innermost one stays
        statement[i:j + 1] = [i] * (j + 1 - i)
    out: dict[int, list] = {}
    for k, tok in enumerate(src.toks):
        if tok[0] == "str" and k not in searched:
            value, named = r_value(tok[1]), k + 1 < len(src.toks) and src.toks[k + 1][:2] == ("op", "=")
            if not (named and MARKS.fullmatch(value)):
                out.setdefault(statement[k], []).append((value, tok[2], _last_line(tok)))
    return list(out.values())


def _r_searched(toks: list) -> set[int]:
    """The strings that write no text, as in Python: an operand of ==, != or %in%, the pattern of a function that
    searches, a c() of nothing but marks, all of stop()'s and warning()'s message and stopifnot()'s names."""
    out = set()
    for k, (kind, t, _) in enumerate(toks):
        if kind == "op" and t in R_EQUALS:
            out.update(_r_compared(toks, k))
        if kind != "id" or k + 1 >= len(toks) or toks[k + 1][1] != "(" or (k and toks[k - 1][1] in ("$", "@")):
            continue
        inside = range(k + 2, near_copy._close(toks, k + 1))
        if t == "c" and all(toks[i][0] == "nl" or toks[i][1] == "," or (
                toks[i][0] == "str" and TYPED_MARKS.fullmatch(r_value(toks[i][1]))) for i in inside):
            out.update(inside)
        elif t in ("stop", "warning"):
            out.update(i for i in inside if toks[i][0] == "str")
        elif t == "stopifnot":
            out.update(a[0] for _, a in _r_args(toks, k + 1) if len(a) > 1 and toks[a[1]][:2] == ("op", "="))
        elif formals := R_SEARCHES.get(t) or (R_STRINGR.fullmatch(t) and ("string", "pattern")):
            out.update(_r_text(toks, _r_matched(toks, k, formals).get(formals[-1], [])))
    return out


def _r_compared(toks: list, k: int) -> list[int]:
    """The strings on both sides of the comparison at k; none on its right when a pipe or another operator may take
    them on."""
    left = k - 1
    while left > 0 and toks[left][0] == "nl":
        left -= 1
    out = [left] if left >= 0 and toks[left][0] == "str" else []
    first = _next(toks, k + 1)
    if first < len(toks) and (toks[first][0] == "str" or toks[first][1] == "c"):
        call = toks[first][0] != "str" and first + 1 < len(toks) and toks[first + 1][1] == "("
        last = near_copy._close(toks, first + 1) if call else first
        after = _next(toks, last + 1)
        if after == len(toks) or not _r_moves(toks[after]):
            out += _r_text(toks, [i for i in range(first, last + 1) if toks[i][0] != "nl"])
    return out


def _r_text(toks: list, value: list[int]) -> list[int]:
    """The strings of a text typed in place: alone, or put together with c(), paste() or paste0(). A named string inside
    c() is what a replacement puts in, so it isn't one of them, nor is a string given to another call or to a name."""
    if any(_r_moves(toks[i]) for i in value):
        return []
    out, calls = [], []
    for j, i in enumerate(value):
        kind, t, _ = toks[i]
        if kind == "op" and t in near_copy.OPEN:
            calls.append(toks[i - 1][1])
        elif kind == "op" and t in near_copy.CLOSE:
            calls.pop()
        elif kind == "str" and set(calls) <= R_JOINS and (j == 0 or toks[value[j - 1]][:2] != ("op", "=")):
            out.append(i)
    return out


def _r_moves(tok: tuple[str, str, int]) -> bool:
    """Whether a token is a pipe, an assignment or a %op%, which may take the string beside it elsewhere."""
    return tok[0] == "op" and (tok[1] in R_MOVES or tok[1].startswith("%"))


def r_value(token: str) -> str:
    """The value of an R string token: its escapes decoded, except in a raw string, which has none."""
    text = r_string(token)
    return text if token[0] in "rR" else R_ESCAPE.sub(_r_character, text)


def _r_character(m: re.Match) -> str:
    """What one escape of an R string stands for."""
    hexed, octal, other = m.group(1) or m.group(2) or m.group(3), m.group(4), m.group(5)
    if other is not None:
        return R_CONTROL.get(other, other)
    code = int(hexed, 16) if hexed else int(octal, 8)
    return chr(code) if code <= sys.maxunicode else "\ufffd"


def _command_lines(src: Source, value: str, first: int, last: int) -> list[tuple[int, str]]:
    """(line, command) for each line of a string with one of the table commands its value has."""
    found = dict.fromkeys(_command(m) for m in TABLE_LATEX.finditer(value))
    if not found:
        return []
    lines = [(n, _command(m)) for n, line in enumerate(src.lines[first - 1:last], first)
             for m in TYPED_COMMAND.finditer(line) if _command(m) in found]
    return lines or [(first, next(iter(found)))]


def _command(m: re.Match) -> str:
    return m.group(1).replace("{{", "{").replace("}}", "}")


def _row_lines(src: Source, strings: list[tuple[str, int, int]]) -> list[int]:
    """The lines of a table row built from one statement's strings, those with an & between two cells and those with the
    row's end; none when the strings make no row."""
    cells = [(first, last) for value, first, last in strings if CELL.search(value)]
    ends = {last for value, _, last in strings if ROW_END.search(value)}
    if not cells or not ends:
        return []
    return sorted(ends.union(n for first, last in cells
                             for n, line in enumerate(src.lines[first - 1:last], first) if CELL.search(line)))


def _python_table_calls(tree: ast.Module) -> list[tuple[str, int, int]]:
    """(name, the name's line, the last line) of each Python call that writes a LaTeX table."""
    return [(_python_call_name(n), n.func.end_lineno, n.end_lineno) for n in ast.walk(tree)
            if isinstance(n, ast.Call) and _python_draws(n)]


def _python_draws(call: ast.Call) -> bool:
    name = _python_call_name(call)
    if name in ("to_latex", "as_latex"):
        return isinstance(call.func, ast.Attribute)
    if name == "tabulate":
        return _typed_argument(call, "tablefmt", 2).startswith("latex")
    return name == "Stargazer" or (name == "etable" and _typed_argument(call, "type", 1) == "tex")


def _typed_argument(call: ast.Call, name: str, place: int) -> str:
    """The string typed for an argument, by its name or at its place; "" for any other value."""
    given = [k.value for k in call.keywords if k.arg == name] or call.args[place:place + 1]
    return given[0].value if given and isinstance(given[0], ast.Constant) and isinstance(given[0].value, str) else ""


def _r_table_calls(toks: list) -> list[tuple[str, int, int]]:
    """(name, the name's line, the last line) of each R call that writes a LaTeX table."""
    return [(t, line, toks[near_copy._close(toks, k + 1)][2]) for k, (kind, t, line) in enumerate(toks)
            if kind == "id" and k + 1 < len(toks) and toks[k + 1][1] == "("
            and (k == 0 or toks[k - 1][1] not in ("$", "@")) and _r_draws(toks, k)]


def _r_draws(toks: list, k: int) -> bool:
    """Whether the R call whose name is at k writes a LaTeX table."""
    call = toks[k][1]
    if call in R_LATEX_TABLES:
        return True
    if call in R_TABLE_OUTPUT:
        formals = R_TABLE_OUTPUT[call]
        return _r_latex_output(toks, _r_matched(toks, k, formals).get(formals[-1], []))
    if call in ("kable", "kbl"):
        return _r_typed(toks, _r_matched(toks, k, ("x", "format")).get("format")) == "latex"
    if call not in ("stargazer", "etable"):
        return False
    named = {name: _value(toks, name, a) for name, a in _r_args(toks, k + 1) if name is not None}
    if call == "stargazer":
        return _r_typed(toks, named.get("type")) not in ("text", "html") or _r_latex_output(toks, named.get("out", []))
    is_text = [toks[i][1] for i in named.get("tex", [])] in (["FALSE"], ["F"])
    return not is_text and ("tex" in named or "file" in named)


def _r_latex_output(toks: list, value: list[int]) -> bool:
    """Whether an output or a path with these tokens may be LaTeX. One that isn't a single string counts, since it may
    be a .tex file, unless the text it ends in has another extension (file.path(folder, "rates.html")) and no string in
    it is LaTeX's."""
    if len(value) == 1:
        kind, t = toks[value[0]][:2]
        typed = kind == "str"
        return LATEX_OUTPUT.fullmatch(r_value(t)) is not None if typed else kind != "num" and t not in R_CONSTANTS
    strings = {i: r_value(toks[i][1]) for i in value if toks[i][0] == "str"}
    if not strings or any(LATEX_OUTPUT.fullmatch(x) for x in strings.values()):
        return bool(value)
    end = last = max(strings)
    for i in strings:
        if toks[i - 1][1] == "(" and toks[i - 2][1] in R_TEMPLATES:
            end, last = i, near_copy._close(toks, i - 1)
    goes_on = any(toks[i][1] not in near_copy.CLOSE for i in value if i > last)
    return goes_on or FILE_NAME.fullmatch(strings[end]) is None


def _r_typed(toks: list, value: list[int] | None) -> str | None:
    """The value of an argument that is one string; None for any other."""
    return r_value(toks[value[0]][1]) if value and len(value) == 1 and toks[value[0]][0] == "str" else None
