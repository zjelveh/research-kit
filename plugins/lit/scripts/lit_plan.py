"""The run's hand-written files (lit spec §4): plan.md's one toml block, known.csv and selected.txt, read and checked
here and never written; and `lit init`, which creates a run folder with their templates (only where none exists)."""
from __future__ import annotations

import csv
import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_paths import LitError  # noqa: E402

SOURCES = ("openalex", "crossref", "s2", "pubmed", "arxiv", "web", "collection")
TYPES = ("article", "book", "book-chapter", "report", "dissertation", "preprint", "conference-paper", "dataset",
         "review", "other")          # lit's types; each source's parser maps its own onto these
FIELDS = ("title_and_abstract", "fulltext")
SETTINGS = {"languages": [], "types": [], "years": "", "grey": True}
STRAND_KEYS = ("id", "source", "query", "filters", "cap", "allowance", "field")
KNOWN_COLUMNS = ("key", "citation", "doi", "title", "year", "first_author", "type")
RESERVED = ("verify", "abstracts", "ingest", "lookup", "merge", "link", "status", "search", "resume", "init", "setup",
            "fetch", "find", "inbox", "screen")     # commands' names, and their purposes in calls.jsonl
ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
LANG_RE = re.compile(r"[a-z]{2,3}")
YEARS_RE = re.compile(r"(\d{4})?-(\d{4})?|\d{4}")
SELECTED_RE = re.compile(r"(W\d{4,})(?:\s+([1-3]))?")
TOML_RE = re.compile(r"^```toml[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)
TOKEN_RE = re.compile("|".join((
    r'"""(?:\\.|[^\\])*?"""["]{0,2}', r"'''.*?'''[']{0,2}",           # TOML's texts over several lines, then on one
    r'"(?:\\.|[^"\\\n])*"', r"'[^'\n]*'", r"#[^\n]*", r"[\[\]{}\n]")), re.S)      # comments, brackets and line ends
TABLE_RE = re.compile(r"\s*(\[\[?)\s*([^\[\]]+?)\s*(\]\]?)\s*(?:#.*)?")     # [settings] or [[strand]], and a comment
PLAN_TEMPLATE = '''# Search plan

The question, the strands and why, in prose for people. lit reads only the toml block below. The user approves
this plan before the first search.

```toml
[settings]
languages = []      # ISO 639 codes such as ["en", "es"]; [] for all
types = []          # among article, book, book-chapter, report, dissertation, preprint, conference-paper, dataset,
                    # review, other; [] for all
years = ""          # "2010-2026", "2010-" or "2015"; "" for all
grey = true         # whether grey literature (reports, theses) is in scope

[[strand]]
id = "s1"
source = "openalex" # openalex, crossref, s2, pubmed, arxiv, web or collection
query = "replace with the search words"
filters = {}
cap = 500

# A web strand: agents search the web within an allowance; `lit ingest` records their files.
# [[strand]]
# id = "w1"
# source = "web"
# query = "the topic"
# filters = { kinds = ["report", "chapter", "book", "dissertation"] }
# allowance = 6
```
'''
KNOWN_TEMPLATE = "key,citation,doi,title,year,first_author,type\n"
SELECTED_TEMPLATE = "# One paper ID per line (W0012), optionally followed by a priority from 1 (first) to 3 (default 2).\n"
NOTES_TEMPLATE = "# Notes\n\nHand notes about the search and its papers.\n"
GITIGNORE = "responses/\npdfs/\ninbox/\n.lit.lock\n"


def outer_lines(body: str) -> list[str]:
    """A toml block's lines; one that starts inside a text or a list over several lines is "", since a table's name or
    a key in it is neither."""
    lines, inside, depth, n = body.split("\n"), set(), 0, 0
    for m in TOKEN_RE.finditer(body):
        token = m.group()
        depth += (token in ("[", "{")) - (token in ("]", "}"))
        for _ in range(token.count("\n")):
            n += 1
            if token != "\n" or depth:
                inside.add(n)
    return ["" if i in inside else line for i, line in enumerate(lines)]


def toml_block(path: Path):
    """A hand-written file's one ```toml block, parsed, and fail(key, why, header, nth), which stops lit with the
    file's line of `key` in the nth table named `header` (None: above the first table), or that table's own line."""
    name = path.name
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise LitError(f"{path}: {e.strerror or e}") from None
    except UnicodeDecodeError:
        raise LitError(f"{name}: not UTF-8 text; save it as UTF-8") from None
    blocks = list(TOML_RE.finditer(text))
    if len(blocks) != 1:
        raise LitError(f"{name}: needs exactly one ```toml block, found {len(blocks)}")
    body = blocks[0].group(1)
    first = text.count("\n", 0, blocks[0].start(1)) + 1             # the file's line of the block's first line
    lines = outer_lines(body)
    try:
        data = tomllib.loads(body)
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+)", str(e))
        raise LitError(f"{name}:{first + int(m.group(1)) - 1 if m else first}: {e}") from None
    tables = [(i, "".join(m.groups())) for i, ln in enumerate(lines) if (m := TABLE_RE.fullmatch(ln))]

    def fail(key, why, header="[settings]", nth=0):
        heads = [i for i, table in tables if table == header]
        lo = heads[nth] if nth < len(heads) else 0
        hi = next((i for i, _ in tables if i > lo or header is None), len(lines))
        at = next((i for i in range(lo, hi) if re.match(rf"\s*{re.escape(key)}\s*=", lines[i])), lo)
        raise LitError(f"{name}:{first + at}: {key}: {why}")
    return data, fail


def header_of(name: str, value) -> str | None:
    """How a block's entry is headed, for fail(): as a table, a list of tables, or (None) a value above them."""
    if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
        return f"[[{name}]]"
    return f"[{name}]" if isinstance(value, dict) else None


def read_plan(path: Path) -> dict:
    """{'settings': {...}, 'strands': [...]} from plan.md's one ```toml block. A bad value stops lit with its line in
    plan.md and its key."""
    name = path.name
    data, fail = toml_block(path)
    for key in data:
        if key not in ("settings", "strand"):
            fail(key, "not a table lit reads (use [settings] and [[strand]])", header_of(key, data[key]))
    settings = dict(SETTINGS)
    if not isinstance(data.get("settings", {}), dict):
        fail("settings", "write it as one [settings] table", header_of("settings", data["settings"]))
    for key, value in (data.get("settings") or {}).items():
        if key not in SETTINGS:
            fail(key, f"not a setting ({', '.join(SETTINGS)})")
        settings[key] = value
    if not isinstance(settings["languages"], list) or \
            not all(isinstance(x, str) and LANG_RE.fullmatch(x) for x in settings["languages"]):
        fail("languages", 'a list of ISO 639 codes, such as ["en", "es"]; [] for all')
    if not isinstance(settings["types"], list) or not all(x in TYPES for x in settings["types"]):
        fail("types", f"a list among {', '.join(TYPES)}; [] for all")
    if not isinstance(settings["years"], str) or (settings["years"] and not YEARS_RE.fullmatch(settings["years"])):
        fail("years", 'a span such as "2010-2026", "2010-" or "2015"; "" for all')
    if not isinstance(settings["grey"], bool):
        fail("grey", "true or false")
    raw = data.get("strand")
    if not isinstance(raw, list) or not raw:
        raise LitError(f"{name}: no [[strand]]; add one per search")
    strands, seen = [], set()
    for n, s in enumerate(raw):
        def bad(key, why, n=n):
            fail(key, why, "[[strand]]", n)
        for key in s:
            if key not in STRAND_KEYS:
                bad(key, f"not a strand key ({', '.join(STRAND_KEYS)})")
        sid = s.get("id")
        if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
            bad("id", "lower-case letters, digits, - and _")
        if sid in RESERVED:
            bad("id", f"{sid} is reserved: lit logs its own {sid} calls under that name, so a strand's calls would "
                      "be counted with them; choose another id")
        if sid in seen:
            bad("id", f"{sid} is used twice")
        seen.add(sid)
        source = s.get("source")
        if source not in SOURCES:
            bad("source", f"one of {', '.join(SOURCES)}")
        query = s.get("query")
        if not isinstance(query, str) or not query.strip():
            bad("query", "the search words (a web strand's topic); not empty")
        filters = s.get("filters", {})
        if not isinstance(filters, dict):
            bad("filters", 'a table of values, such as { from_publication_date = "2015-01-01" }')
        for key, value in filters.items():
            if source == "web" and key == "kinds":
                if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                    bad("filters", 'kinds: a list of kinds of document, such as ["report", "chapter"]')
            elif not isinstance(value, (str, int, bool)):
                bad("filters", f"{key}: one value (a string, a number, true or false), not a list or a table")
        if source == "collection" and filters:
            bad("filters", "a collection strand takes none")
        filters = {k: str(v).lower() if isinstance(v, bool) else v for k, v in filters.items()}   # true -> "true"
        cap = s.get("cap")
        if cap is not None and (not isinstance(cap, int) or isinstance(cap, bool) or cap < 1):
            bad("cap", "a whole number of records, 1 or more")
        allowance = s.get("allowance")
        if source == "web":
            if not isinstance(allowance, int) or isinstance(allowance, bool) or allowance < 1:
                bad("allowance", "a web strand's web searches: a whole number, 1 or more")
        elif allowance is not None:
            bad("allowance", "only web strands have an allowance")
        field = s.get("field")
        if field is not None and (source != "openalex" or field not in FIELDS):
            bad("field", f"an OpenAlex strand's search field: {' or '.join(FIELDS)}")
        strands.append({"id": sid, "source": source, "query": query.strip(), "filters": filters, "cap": cap,
                        "allowance": allowance, "field": field})
    return {"settings": settings, "strands": strands}


def read_known(path: Path) -> list[dict]:
    """known.csv's rows: key (required, unique), citation, and optional doi, title, year, first_author, type."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames or []
        for col in ("key", "citation"):
            if col not in header:
                raise LitError(f"{path.name}:1: {col}: missing column (columns: {', '.join(KNOWN_COLUMNS)})")
        for col in header:
            if col not in KNOWN_COLUMNS:
                raise LitError(f"{path.name}:1: {col}: not a column ({', '.join(KNOWN_COLUMNS)})")
        rows, keys = [], set()
        for raw in reader:
            n = reader.line_num
            row = {c: (raw.get(c) or "").strip() for c in KNOWN_COLUMNS}
            if not row["key"]:
                raise LitError(f"{path.name}:{n}: key: every row needs a key")
            if row["key"] in keys:
                raise LitError(f"{path.name}:{n}: key: {row['key']} is used twice")
            keys.add(row["key"])
            if not row["citation"] and not row["title"]:
                raise LitError(f"{path.name}:{n}: citation: give a citation or a title")
            if row["year"] and not re.fullmatch(r"\d{4}", row["year"]):
                raise LitError(f"{path.name}:{n}: year: a four-digit year, not {row['year']!r}")
            row["year"] = int(row["year"]) if row["year"] else None
            row["doi"] = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", row["doi"], flags=re.I).lower()
            rows.append(row)
    return rows


def read_selected(path: Path) -> dict[str, int]:
    """selected.txt: paper ID -> priority (1 first, 3 last, 2 by default); `#` starts a comment."""
    if not path.exists():
        return {}
    out: dict[str, int] = {}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        text = line.split("#", 1)[0].strip()
        if not text:
            continue
        m = SELECTED_RE.fullmatch(text)
        if not m:
            raise LitError(f"{path.name}:{n}: {text!r}: write a paper ID (W0012), optionally followed by a "
                           "priority from 1 to 3")
        prio = int(m.group(2) or 2)
        out[m.group(1)] = min(prio, out.get(m.group(1), prio))
    return out


def init_run(run: Path) -> None:
    """Create the run folder with the hand-written files' templates and .gitignore, never overwriting a file."""
    run.mkdir(parents=True, exist_ok=True)
    (run / "agents").mkdir(exist_ok=True)
    (run / "inbox").mkdir(exist_ok=True)                  # where a person downloads papers (lit inbox); not committed
    for name, text in (("plan.md", PLAN_TEMPLATE), ("known.csv", KNOWN_TEMPLATE), ("selected.txt", SELECTED_TEMPLATE),
                       ("notes.md", NOTES_TEMPLATE), (".gitignore", GITIGNORE)):
        if not (run / name).exists():
            (run / name).write_text(text, encoding="utf-8")
