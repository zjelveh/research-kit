"""lit ingest for find-copy agents (lit spec §6.3). An agent's file, agents/find-<n>.jsonl, holds {paper, url, note}
finds and, for every paper it was given, a final {paper, status: found|nothing|not-searched, searches_used}. Status
lines are logged (service web, purpose find; outcomes ok, not-found and deferred, the agent's word kept as
agent_status), so /lit:retrieve can send out again only the not-searched papers. Each URL is downloaded and checked
against every version of its paper: a PDF, or a page read for its citation_pdf_url, else up to 3 .pdf links on its
host. A success is `ok (agent link)`. A paper that already has a file is left alone, and so is one not
selected (in selected.txt, or forwarded by lit screen); at most 10 links a paper are tried, and a URL a past command
answered for good (a person's `confirm no` included) isn't asked again. A file over 2 MB is refused; a bad line is
skipped, and what was skipped is reported by line number or count, never by its URL or note (an agent's text is
data). No API is called. In a project that uses lit's collection a copy goes there, and while it can't be reached the
file isn't read: no line is logged, so it can be ingested again."""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_identity  # noqa: E402
import lit_pdf  # noqa: E402
import lit_where  # noqa: E402
from lit_download import Downloader  # noqa: E402
from lit_ingest import STATUS_OUTCOME, agent_file, agent_lines, parse_line  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_retrieval import recover, tried_before, try_url  # noqa: E402
from lit_store import PAPER_RE, has_file  # noqa: E402

FILE_RE = re.compile(r"find-\d+\.jsonl")
MAX_FILE = 2_000_000                  # bytes: an agent writes a few lines a paper
MAX_LINKS = 10                        # links tried a paper


def is_find_file(path: Path) -> bool:
    return FILE_RE.fullmatch(Path(path).name) is not None


def read_lines(store, path: Path, rel: str, works: dict) -> dict[str, list[str]]:
    """Log the status lines; return each paper's URLs, in order. Bad lines are skipped with their line number."""
    finds: dict[str, list[str]] = {}
    for n, line in agent_lines(path):
        obj = parse_line(line)
        where = f"lit: {path.name}:{n}: "
        if not isinstance(obj, dict) or not isinstance(obj.get("paper"), str) or not PAPER_RE.fullmatch(obj["paper"]):
            print(where + "not a find or status line with a paper ID; skipped", file=sys.stderr)
            continue
        wid = store.resolve(obj["paper"])
        if wid != obj["paper"]:
            print(where + f"{obj['paper']} merged into {wid}; using {wid}", file=sys.stderr)
        if wid not in works:
            print(where + f"{wid} is not a paper in works.csv; skipped", file=sys.stderr)
            continue
        if "status" in obj:
            if not isinstance(obj["status"], str) or obj["status"] not in STATUS_OUTCOME:
                print(where + "a status other than found, nothing or not-searched; skipped", file=sys.stderr)
                continue
            used = obj.get("searches_used")
            store.log_call(service="web", purpose="find", outcome=STATUS_OUTCOME[obj["status"]], paper=wid,
                           request=hashlib.sha256(f"{rel}\x1f{n}\x1f{line}".encode()).hexdigest(),
                           count=used if isinstance(used, int) and not isinstance(used, bool) else None,
                           agent_status=obj["status"])
            continue
        url = obj.get("url")
        if not isinstance(url, str) or not url.strip().startswith(("http://", "https://")):
            print(where + "a find without an http or https URL; skipped", file=sys.stderr)
            continue
        finds.setdefault(wid, []).append(url.strip())
    return finds


def ingest(store, client, plan: dict, path: Path) -> None:
    lit_pdf.need()
    lit_where.need(store)
    path, rel = agent_file(store, Path(path))
    if path.stat().st_size > MAX_FILE:
        raise LitError(f"{path.name} is over 2 MB ({path.stat().st_size} bytes), more than an agent writes; "
                       "it wasn't read")
    recover(store)
    works, records = store.works(), {r["id"]: r for r in store.records()}
    finds = read_lines(store, path, rel, works)
    selected = store.selected()
    dl = Downloader(store, "find")
    dl.answered.update(tried_before(store))
    over = unselected = 0
    for wid, urls in finds.items():
        urls = list(dict.fromkeys(urls))
        if wid not in selected:
            unselected += len(urls)
            continue
        if has_file(works[wid]["retrieval"]):
            print(f"find: {wid} already has a file ({works[wid]['retrieval']}); its links were not tried")
            continue
        over += max(0, len(urls) - MAX_LINKS)
        paper, value, last = lit_identity.paper_of(wid, works, records), None, None
        for url in urls[:MAX_LINKS]:
            value, last = try_url(store, dl, url, paper, page_ok=True, step="agent")
            if value:
                break
        if not value:
            value = f"missing: {last}"
            store.set_retrieval(wid, value)
        print(f"find: {wid}: {value}")
    skipped = ([f"{over} past the {MAX_LINKS} a paper may have"] if over else []) + \
        ([f"{unselected} for papers not selected: neither in selected.txt nor forwarded by lit screen"]
         if unselected else [])
    if skipped:
        print(f"find: {over + unselected} links not tried: " + "; ".join(skipped))
