"""lit ingest for web strands (lit spec §5.2). An agent's file holds JSON lines: finds {strand, citation, url, kind,
note} and one status line {strand, status: found|nothing|not-searched, searches_used}. Each file is logged for its
strand before any record of it, so calls.jsonl says which strands agents ran also when a file has no status line; only
a call with an agent_status is counted. Status lines are logged (outcomes ok, not-found and deferred, with the agent's
own word as agent_status), so `not-searched` strands can be sent out again. Each citation is resolved by Crossref's
query.bibliographic, then OpenAlex (by a DOI in the citation or URL, else, or when that DOI finds nothing, a title
search); only a candidate the citation rule calls `verified` confirms it. Anything else becomes a record of source
`web`, flagged `unverified`, with its URL. A deferred citation creates no record: the file is queued, and a rerun asks
only what wasn't saved. So does a citation whose lookup didn't answer (an error, a block, a timeout, another 4xx; lit
spec §5.3), which also counts as a failure (exit 2)."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_crossref  # noqa: E402
import lit_merge  # noqa: E402
import lit_openalex  # noqa: E402
from lit_http import Deferred, Stopped  # noqa: E402
from lit_match import citation_verdict  # noqa: E402
from lit_paths import LitError  # noqa: E402

STATUS_OUTCOME = {"found": "ok", "nothing": "not-found", "not-searched": "deferred"}
KINDS = {"article": "article", "report": "report", "working paper": "report", "chapter": "book-chapter",
         "book chapter": "book-chapter", "book": "book", "dissertation": "dissertation", "thesis": "dissertation",
         "conference paper": "conference-paper"}
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+")


def find_dois(text: str) -> list[str]:
    """Every DOI in a text (a citation, a URL, a file's pages), each without a URL's ?query, #fragment or trailing
    .pdf, lower case; each once, in the order found."""
    out = []
    for m in DOI_RE.finditer(text):
        doi = re.split(r"[?#]", m.group(), maxsplit=1)[0].rstrip(".,;)")
        doi = re.sub(r"\.pdf$", "", doi, flags=re.I).rstrip(".,;)").lower()
        if doi and doi not in out:
            out.append(doi)
    return out


def find_doi(text: str) -> str | None:
    """The first DOI in a citation or URL, without a URL's ?query, #fragment or trailing .pdf."""
    found = find_dois(text)
    return found[0] if found else None


def confirm(citation: str, cands: list[dict]) -> dict | None:
    return next((c for c in cands if (citation_verdict(citation, c["fields"]) or (None,))[0] == "verified"), None)


def web_record(obj: dict, citation: str) -> dict:
    url = obj.get("url") if isinstance(obj.get("url"), str) and obj["url"].startswith(("http://", "https://")) else None
    fields = {"citation": citation, "url": url, "type": KINDS.get(str(obj.get("kind") or "").strip().lower(), "other"),
              "note": obj.get("note") if isinstance(obj.get("note"), str) else None}
    return {"source": "web", "source_id": hashlib.sha256(f"{citation}\x1f{url or ''}".encode()).hexdigest()[:16],
            "flags": ["unverified"], "fields": {k: v for k, v in fields.items() if v}}


def ingest_find(store, client, obj: dict) -> None:
    citation = " ".join(obj["citation"].split())
    best = confirm(citation, lit_crossref.bibliographic(client, citation, obj["strand"], strict=True))
    if best is None:
        doi = find_doi(f"{citation} {obj.get('url') or ''}")
        rec = lit_openalex.by_doi(client, doi, obj["strand"], strict=True) if doi else None
        cands = [rec] if rec else lit_openalex.search_title(client, citation[:300], obj["strand"], strict=True)
        best = confirm(citation, cands)
    store.add_records([best or web_record(obj, citation)], strand=obj["strand"])


def agent_lines(path: Path):
    """An agent's file, line by line: (line number, text) for each line that isn't blank. Lines end at a newline (or
    a carriage return), never at U+2028 as str.splitlines() would. A line that isn't UTF-8 is skipped, and counted in
    one warning at the end, so one bad line doesn't stop the file."""
    bad = 0
    for n, raw in enumerate(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n"), 1):
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:
            bad += 1
            continue
        if line.strip():
            yield n, line
    if bad:
        print(f"lit: {path.name}: {bad} line{'' if bad == 1 else 's'} not in UTF-8; skipped", file=sys.stderr)


def parse_line(line: str):
    """A line's JSON, or None when it isn't JSON, nests too deep to read, or holds text that can't be written back as
    UTF-8 (a lone surrogate escape, \\ud800, would stop lit when the line is hashed or logged)."""
    try:
        obj = json.loads(line)
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):                  # UnicodeEncodeError is a ValueError
        return None
    return obj


def agent_file(store, path: Path, folder: str = "agents") -> tuple[Path, str]:
    """An agent's file, which must be inside the run: its resolved path, and its path relative to the run. `folder` is
    where the run's agents of this kind write."""
    if not path.is_file():
        raise LitError(f"{path}: no such file")
    path, run = path.resolve(), store.run.resolve()
    if not path.is_relative_to(run):
        raise LitError(f"{path} is outside the run folder; agents write their files into {run / folder}")
    return path, path.relative_to(run).as_posix()


def ingest_file(store, client, plan: dict, path: Path) -> str:
    """Every line of one agent file (inside the run); the first deferral (else the first citation that got no answer)
    is raised at the end, after the other lines. Returns the file's path relative to the run, the queue's key."""
    path, rel = agent_file(store, path)
    web = {s["id"] for s in plan["strands"] if s["source"] == "web"}
    first, logged = None, set()
    for n, line in agent_lines(path):
        obj = parse_line(line)
        where = f"lit: {path.name}:{n}: "
        if not isinstance(obj, dict) or not isinstance(obj.get("strand"), str):
            print(where + "not a find or status line; skipped", file=sys.stderr)
            continue
        if obj["strand"] not in web:
            print(where + f"{obj['strand']} is not a web strand in plan.md; skipped", file=sys.stderr)
            continue
        if obj["strand"] not in logged:
            logged.add(obj["strand"])
            store.log_call(service="web", purpose=obj["strand"], outcome="ok", file=rel)
        if "status" in obj:
            if not isinstance(obj["status"], str) or obj["status"] not in STATUS_OUTCOME:
                print(where + "a status other than found, nothing or not-searched; skipped", file=sys.stderr)
                continue
            used = obj.get("searches_used")
            store.log_call(service="web", purpose=obj["strand"], outcome=STATUS_OUTCOME[obj["status"]],
                           request=hashlib.sha256(f"{rel}\x1f{n}\x1f{line}".encode()).hexdigest(),
                           count=used if isinstance(used, int) and not isinstance(used, bool) else None,
                           agent_status=obj["status"])
            continue
        if not isinstance(obj.get("citation"), str) or not obj["citation"].strip():
            print(where + "a find without a citation; skipped", file=sys.stderr)
            continue
        try:
            ingest_find(store, client, obj)
        except (Deferred, Stopped) as d:
            d.work = {"command": "ingest", "file": rel}
            if isinstance(d, Stopped):
                print(where + f"no answer from {d.service} ({d.reason}); the file is queued", file=sys.stderr)
            if first is None or (isinstance(d, Deferred) and isinstance(first, Stopped)):
                first = d
    if first:
        raise first
    return rel


def ingest(store, client, plan: dict, path: Path) -> None:
    """A web strand's file, or a find-copy agents' file (agents/find-<n>.jsonl, lit spec §6.3)."""
    import lit_find
    if lit_find.is_find_file(path):
        lit_find.ingest(store, client, plan, path)
        return
    try:
        rel = ingest_file(store, client, plan, Path(path))
    except (Deferred, Stopped) as d:
        store.defer(d)
    else:
        store.settle({"command": "ingest", "file": rel})
    lit_merge.report(lit_merge.merge(store))


def resume(store, client, plan: dict, work: dict) -> None:
    ingest_file(store, client, plan, store.run / work["file"])
