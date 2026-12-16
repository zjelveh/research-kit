"""criteria.md, the screening rules (screening spec §3): hand-written with the user, read and checked here, and never
written after `lit screen <run> init`. Only `lit screen`'s batch, review, apply and decide read the file, through
sync(), which logs the block to criteria.jsonl whenever anything in it changed (batch --count through peek(), which
logs nothing); everything else reads the rules from there (current(),
by_version()), so a mistake in criteria.md never stops a search or a fetch.

A version is the rules alone: the [[include]], [[exclude]] and [[quote]] tables, in their order. Prose, the question
and the settings make no new version. affected() says which decisions a change of version makes stale (§6)."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_paths import LitError  # noqa: E402
from lit_plan import header_of, toml_block  # noqa: E402

FILE = "criteria.md"
STAGES = ("abstract", "fulltext")
SETTINGS = {"readers": 1, "pilot": 50, "sample": 50, "sample_fulltext": 10, "max_errors": 2}
RULES = ("include", "exclude", "quote")             # what makes a version
BLOCK = ("question", "settings", *RULES)
RESERVED_CODES = ("include", "unsure", "exclude", "review", "duplicate", "wrong-document", "no-abstract")
CODE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
NAME_MAX = 40
TEMPLATE = '''# Screening criteria

Why these rules, in prose for people. lit reads only the toml block below. The user approves the rules before any
screening. Changing a rule makes a new version: `lit screen <run> batch --stage abstract --again stale --count` then
says which decisions it makes out of date.

```toml
question = "replace with the review's question"

[settings]
readers = 1         # full text: 1 reader with a checker on every exclusion, or 2 independent readers
pilot = 50          # papers screened by you and by the agents before the full run; 0 for no pilot
sample = 50         # exclusions on title and abstract drawn at random for you to judge
sample_fulltext = 10  # the same at full text, where each one means reading a PDF
max_errors = 2      # more wrong exclusions than this in the sample: lit advises a second pass

[[include]]         # every one must hold
what = "replace with a condition"

[[exclude]]         # checked in this order; the first that applies is the reason
code = "not-empirical"
what = "No data and no estimates: theory, commentary, a protocol."
stage = "both"      # abstract, fulltext, or both: both for every reason that the full text can show too
examples = []
exceptions = []     # for example: "a protocol whose results were published is unsure"
from_title = false  # true when the title alone can establish it

[[quote]]           # what a full-text reader quotes from each paper it includes
field = "design"
what = "how the comparison group was formed"
```
'''


class Affected(NamedTuple):
    """What a change of version makes stale at one stage (§6)."""
    everyone: bool              # an [[include]] was added, removed or changed
    codes: dict                 # exclusions by these codes: code -> what happened to it
    others: dict                # papers not excluded, because of these codes: code -> added or changed
    quotes: tuple               # full text, every included paper: the [[quote]] fields added or changed


def _tables(data: dict, fail, name: str, keys: tuple):
    """Each [[name]] table with a bad(key, why) for it: only the known keys, and `what` given."""
    raw = data.get(name, [])
    if not isinstance(raw, list) or not all(isinstance(t, dict) for t in raw):
        fail(name, f"write each one as a [[{name}]] table", header_of(name, raw))
    for n, table in enumerate(raw):
        def bad(key, why, n=n):
            fail(key, why, f"[[{name}]]", n)
        for key in table:
            if key not in keys:
                bad(key, f"not a key of [[{name}]] ({', '.join(keys)})")
        if not isinstance(table.get("what"), str) or not table["what"].strip():
            bad("what", "the rule in words; not empty")
        yield table, bad


def _settings(data: dict, fail) -> dict:
    given = data.get("settings", {})
    if not isinstance(given, dict):
        fail("settings", "write it as one [settings] table", header_of("settings", given))
    for key, value in given.items():
        if key not in SETTINGS:
            fail(key, f"not a setting ({', '.join(SETTINGS)})")
        whole = isinstance(value, int) and not isinstance(value, bool)
        if key == "readers" and not (whole and value in (1, 2)):
            fail(key, "1 (one reader, and a checker on every exclusion) or 2 (two independent readers)")
        if not whole or value < 0:
            fail(key, "a whole number, 0 or more")
    return {**SETTINGS, **given}


def _exclude(data: dict, fail) -> list[dict]:
    out, seen = [], set()
    for t, bad in _tables(data, fail, "exclude", ("code", "what", "stage", "examples", "exceptions", "from_title")):
        code = t.get("code")
        if not isinstance(code, str) or not CODE_RE.fullmatch(code):
            bad("code", "lower-case letters, digits and -, at most 40 characters")
        if code in RESERVED_CODES:
            bad("code", f"{code} is reserved (it is one of lit's own words); choose another code")
        if code in seen:
            bad("code", f"{code} is used twice")
        seen.add(code)
        if t.get("stage") not in (*STAGES, "both"):
            bad("stage", "abstract, fulltext or both")
        for key in ("examples", "exceptions"):
            if not isinstance(t.get(key, []), list) or not all(isinstance(x, str) for x in t.get(key, [])):
                bad(key, 'a list of texts, such as ["an editorial"]; [] for none')
        if not isinstance(t.get("from_title", False), bool):
            bad("from_title", "true or false")
        out.append({"code": code, "what": t["what"].strip(), "stage": t["stage"],
                    "examples": [x.strip() for x in t.get("examples", [])],
                    "exceptions": [x.strip() for x in t.get("exceptions", [])],
                    "from_title": t.get("from_title", False)})
    return out


def _quote(data: dict, fail) -> list[dict]:
    out, seen = [], set()
    for t, bad in _tables(data, fail, "quote", ("field", "what")):
        field = t["field"].strip() if isinstance(t.get("field"), str) else ""
        if not field or len(field) > NAME_MAX:
            bad("field", "a name of at most 40 characters")
        if field == "exclude":
            bad("field", "exclude is the quote that establishes an exclusion; choose another name")
        if field in seen:
            bad("field", f"{field} is used twice")
        seen.add(field)
        out.append({"field": field, "what": t["what"].strip()})
    return out


def read(path: Path) -> dict:
    """{question, settings, include, exclude, quote, version} from criteria.md's one ```toml block, the defaults
    filled in. A bad value stops lit with its line in the file and its key."""
    if not path.exists():
        raise LitError(f"no {path.name} in {path.parent}; write its template with: lit screen {path.parent} init")
    data, fail = toml_block(path)
    for key, value in data.items():
        if key not in BLOCK:
            fail(key, f"not something lit reads ({', '.join(BLOCK)})", header_of(key, value))
    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        fail("question", "the review's question; not empty", header_of("question", question))
    out = {"question": question.strip(), "settings": _settings(data, fail),
           "include": [{"what": t["what"].strip()} for t, _ in _tables(data, fail, "include", ("what",))],
           "exclude": _exclude(data, fail), "quote": _quote(data, fail)}
    for name in ("include", "exclude"):
        if not out[name]:
            raise LitError(f"{path.name}: no [[{name}]]; add at least one")
    return {**out, "version": version_of(out)}


def version_of(block: dict) -> str:
    """The rules' version: the first 12 hex digits of the SHA-256 of their tables as sorted JSON."""
    text = json.dumps({k: block[k] for k in RULES}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def peek(store) -> tuple[dict, bool]:
    """criteria.md's rules as they are now, and whether anything in the block differs from the log's last line. Writes
    nothing."""
    block, last = read(store.run / FILE), current(store)
    new = last is None or any(block[k] != last.get(k) for k in BLOCK)
    return (block if new else last), new


def sync(store) -> dict:
    """Read criteria.md and log it when anything in the block differs from the log's last line; the last line."""
    block, new = peek(store)
    if new:
        store.add_criteria(block)
        return current(store)
    return block


def log(store) -> list[dict]:
    """criteria.jsonl's lines, a setting that an earlier lit didn't have at its default."""
    return [{**line, "settings": {**SETTINGS, **line["settings"]}} for line in store.criteria_log()]


def current(store) -> dict | None:
    """The rules now in force, from the store: criteria.jsonl's last line."""
    return (log(store) or [None])[-1]


def by_version(store) -> dict[str, dict]:
    """Each version's rules, with the question and settings it was last used with."""
    return {line["version"]: line for line in log(store)}


def wordings(log: list[dict]) -> dict[str, str]:
    """What each code says, the ones gone since included: as the latest rules that have it put it."""
    return {c["code"]: c["what"] for line in log for c in line["exclude"]}


def codes(criteria: dict, stage: str) -> list[dict]:
    """This stage's exclusion codes, in the criteria's order."""
    return [c for c in criteria["exclude"] if c["stage"] in (stage, "both")]


def affected(old: dict, new: dict, stage: str) -> Affected:
    """Which decisions at `stage`, made under `old`, the rules `new` make stale (§6). A code under another name with
    the same rule is renamed: its exclusions are stale, and nothing was added for the papers not excluded. The order
    of the includes or of the codes makes nothing stale."""
    def rule(code: dict) -> str:
        return json.dumps({k: v for k, v in code.items() if k not in ("code", "stage")}, sort_keys=True)

    before, after = ({c["code"]: rule(c) for c in codes(x, stage)} for x in (old, new))
    anywhere = {c["code"] for c in new["exclude"]}
    names = {r: code for code, r in after.items() if code not in before}
    gone, others = {}, {}
    for code, r in before.items():
        if code not in after:
            gone[code] = ("moved out of this stage" if code in anywhere
                          else f"renamed {names[r]}" if r in names else "removed")
        elif after[code] != r:
            gone[code] = others[code] = "changed"
    renamed = {names[r] for code, r in before.items() if code not in after and code not in anywhere and r in names}
    others.update({code: "added" for code in after if code not in before and code not in renamed})
    quotes = {q["field"]: q["what"] for q in old["quote"]}
    includes = [sorted(x["what"] for x in c["include"]) for c in (old, new)]
    return Affected(includes[0] != includes[1], gone, others,
                    tuple(q["field"] for q in new["quote"] if quotes.get(q["field"]) != q["what"])
                    if stage == "fulltext" else ())
