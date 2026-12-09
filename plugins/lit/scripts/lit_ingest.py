"""lit ingest for web strands (lit spec §5.2). An agent's file holds JSON lines: finds {strand, citation, url, kind,
note} and one status line {strand, status: found|nothing|not-searched, searches_used}. Status lines are logged
(outcomes ok, not-found and deferred, with the agent's own word as agent_status), so `not-searched` strands can be
sent out again. Each citation is resolved by Crossref's query.bibliographic, then OpenAlex (by a DOI in the citation
or URL, else, or when that DOI finds nothing, a title search); only a candidate the citation rule calls `verified`
confirms it. Anything else becomes a record of source `web`, flagged `unverified`, with its URL. A deferred citation
creates no record: the file is queued, and a rerun asks only what wasn't saved. So does a citation whose lookup
didn't answer (an error, a block, a timeout, another 4xx; lit spec §5.3), which also counts as a failure (exit 2)."""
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


def find_doi(text: str) -> str | None:
    """The first DOI in a citation or URL, without a URL's ?query, #fragment or trailing .pdf."""
    m = DOI_RE.search(text)
    if not m:
        return None
    doi = re.split(r"[?#]", m.group(), maxsplit=1)[0].rstrip(".,;)")
    return re.sub(r"\.pdf$", "", doi, flags=re.I).rstrip(".,;)").lower() or None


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


def ingest_file(store, client, plan: dict, path: Path) -> str:
    """Every line of one agent file (inside the run); the first deferral (else the first citation that got no answer)
    is raised at the end, after the other lines. Returns the file's path relative to the run, the queue's key."""
    if not path.is_file():
        raise LitError(f"{path}: no such file")
    path, run = path.resolve(), store.run.resolve()
    if not path.is_relative_to(run):
        raise LitError(f"{path} is outside the run folder; agents write their files into {run / 'agents'}")
    rel = path.relative_to(run).as_posix()
    web = {s["id"] for s in plan["strands"] if s["source"] == "web"}
    first = None
    for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):     # not splitlines(): U+2028
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        where = f"lit: {path.name}:{n}: "
        if not isinstance(obj, dict) or not isinstance(obj.get("strand"), str):
            print(where + "not a find or status line; skipped", file=sys.stderr)
            continue
        if obj["strand"] not in web:
            print(where + f"{obj['strand']} is not a web strand in plan.md; skipped", file=sys.stderr)
            continue
        if "status" in obj:
            if obj["status"] not in STATUS_OUTCOME:
                print(where + f"status {obj['status']!r} is not found, nothing or not-searched; skipped", file=sys.stderr)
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
    try:
        rel = ingest_file(store, client, plan, Path(path))
    except (Deferred, Stopped) as d:
        store.defer(d)
    else:
        store.settle({"command": "ingest", "file": rel})
    lit_merge.report(lit_merge.merge(store))


def resume(store, client, plan: dict, work: dict) -> None:
    ingest_file(store, client, plan, store.run / work["file"])
