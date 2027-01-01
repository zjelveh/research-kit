"""needs_download.md, the library list (lit spec §6.4): the selected papers (selected.txt's, and those that the
screening forwards) still without a file, in priority order,
then by year (unknown last), each with its title, authors, year, venue, DOI or ISBN, a link and what was tried (each
request by its last word, a person's included). A DOI's link (percent-encoded) goes through `library_proxy` when that
is set; a paper without a DOI gets `library_search` with its title. The list is generated and never edited; hand
notes about a paper go in notes.md. Scripts never use the proxy. The file is committed: no path goes in it. A paper that
waits for a file of lit's collection (lit_collection_fetch) is listed apart, not among those to download."""
from __future__ import annotations

import sys
import urllib.parse
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_paths  # noqa: E402
from lit_download import doi_url  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import DECISIONS, has_file, num  # noqa: E402

TRIES = ("download", "page", "inbox", "collection")
NO_SEARCH = "; set library_search in lit's settings for a catalogue link"


def link(row: dict, settings: dict) -> str:
    if row["doi"]:
        return settings["library_proxy"] + doi_url(row["doi"]) if settings["library_proxy"] else doi_url(row["doi"])
    if settings["library_search"]:
        return settings["library_search"].replace("{query}", urllib.parse.quote_plus(row["title"][:300]))
    return ""


def tried(store) -> dict[str, str]:
    """Each paper's tries (each URL once, by its last outcome) and the find-copy agents' last status."""
    retired = store.retired()
    last: dict[tuple, str] = {}
    agents: dict[str, tuple] = {}
    for c in store.calls():
        if not c.get("paper") or c["outcome"] in ("cached", "rate-limited"):
            continue
        wid = store.resolve(c["paper"], retired)
        if c["service"] == "collection" and c["outcome"] == "deferred":
            continue                                      # it waited for a file: no try
        if c["service"] in TRIES:                         # a person's confirm counts as the request's last word
            last[(wid, c.get("request") or c.get("url"))] = c["outcome"]
        elif c["service"] == "web" and c["purpose"] == "find" and c.get("agent_status"):
            agents[wid] = (c["agent_status"], c.get("count"))
    counts: dict[str, Counter] = {}
    for (wid, _), outcome in last.items():
        counts.setdefault(wid, Counter())[outcome] += 1
    out = {}
    for wid in set(counts) | set(agents):
        parts = []
        if wid in counts:
            n = sum(counts[wid].values())
            parts.append(f"{n} {'try' if n == 1 else 'tries'} (" + ", ".join(
                f"{k} {v}" for k, v in sorted(counts[wid].items())) + ")")
        if wid in agents:
            status, used = agents[wid]
            parts.append(f"find-copy agents: {status}" + (f" ({used} searches)" if used is not None else ""))
        out[wid] = "; ".join(parts)
    return out


def waiting(store, papers: list[str]) -> set[str]:
    """Those of these papers without a file that wait for one of lit's collection: the last answer about it was that it
    is still arriving, and it isn't gone since."""
    retired, last = store.retired(), {}
    for c in store.calls():
        if c.get("paper") and c["service"] == "collection":
            last[store.resolve(c["paper"], retired), c.get("sha256")] = c["outcome"]
    waits = [(w, sha) for (w, sha), outcome in last.items() if outcome == "deferred" and w in papers]
    if not waits:
        return set()
    import lit_where
    use = lit_where.of(store)
    return {w for w, sha in waits if use.state == lit_where.IN
            and use.answer(sha).state in (lit_where.ARRIVING, lit_where.HERE)}


def library_text(store) -> str:
    try:
        settings, error = lit_paths.settings(), None
    except LitError as e:                                 # its message names settings.toml and the key, no path
        why = str(e).replace(str(lit_paths.config_dir() / "settings.toml"), "settings.toml")
        settings, error = dict(lit_paths.SETTINGS_DEFAULTS), f"Links without the library settings: {why}"
    works, selected = store.works(), store.selected(warn=False)
    missing = sorted((w for w in selected if w in works and not has_file(works[w]["retrieval"])),
                     key=lambda w: (selected[w], int(works[w]["year"]) if works[w]["year"].isdigit() else 9999, num(w)))
    out = ["# Papers to download", "",
           "Download each paper below into this run's `inbox/` folder (any file name), then run `lit inbox <run>` to "
           "see where each file goes and `lit inbox <run> --apply` to file them. This list is generated: hand notes "
           "about a paper go in `notes.md`.", ""] + ([error, ""] if error else [])
    if (store.run / DECISIONS).exists():
        import lit_screen
        if why := lit_screen.load(store).error:
            out += [f"This list lacks the papers that the screening brought forward: {why}", ""]
            if not missing:
                return "\n".join(out)
    waits = waiting(store, missing)
    missing, later = [w for w in missing if w not in waits], [w for w in missing if w in waits]
    if later:
        later = ["## Not to download: in lit's collection already", "",
                 "Another computer stored these papers' files, and they weren't synced here at the last `lit fetch`. "
                 "Run `lit fetch` again later.", "",
                 *(f"- {w}: {works[w]['title'] or '(no title)'}" for w in later), ""]
        if not missing:
            return "\n".join(out + later)
    if not missing:
        return "\n".join(out + ["Nothing to download: every selected paper has a file." if selected
                                else "No papers are selected yet: none in selected.txt, and none forwarded by lit "
                                     "screen."]) + "\n"
    notes = tried(store)
    for n, w in enumerate(missing, 1):
        row = works[w]
        ident = f"DOI {row['doi']}" if row["doi"] else f"ISBN {row['isbn']}" if row["isbn"] else "no DOI"
        if row["doi"] and row["doi_source"] in ("known", "web"):
            ident += " (from known.csv or an agent, not checked by an index)"
        url = link(row, settings)
        where = f": {url}" if url else "" if row["doi"] else NO_SEARCH
        out += [f"## {n}. {w} (priority {selected[w]})", "",
                f"- {row['title'] or '(no title)'}",
                f"- {row['authors'] or '(no authors)'}; {row['year'] or 'no year'}"
                + (f"; {row['venue']}" if row["venue"] else ""),
                f"- {ident}{where}",
                f"- tried: {notes.get(w) or 'nothing yet (run lit fetch)'}"
                + (f"; {row['retrieval']}" if row["retrieval"] else ""), ""]
    return "\n".join(out + later)
