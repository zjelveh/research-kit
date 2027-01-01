"""lit's generated views (lit spec §4, §5.3): status.md and recall.md, rebuilt from the store at the end of every
command that writes; their first line says so, and they are never edited by hand. `lit status` also prints the
OpenAlex budget, which changes on every run and so stays out of status.md. needs_download.md, the library list, is
lit_library's (lit spec §6.4). status.md's Time section reads commands.jsonl (lit usage spec §8), and its Screening
section says where the screening stands (screening spec §6); the PRISMA files, once there are decisions, are
lit_prisma's."""
from __future__ import annotations

import os
import sys
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_library  # noqa: E402
import lit_limits  # noqa: E402
import lit_match  # noqa: E402
import lit_plan  # noqa: E402
import lit_pubmed  # noqa: E402
import lit_s2  # noqa: E402
import lit_store  # noqa: E402
from lit_paths import LitError  # noqa: E402
from lit_store import has_file, num  # noqa: E402

PAGING_LIMITS = {"s2": ("Semantic Scholar", lit_s2.MAX),     # a search that stops here before its results end
                 "pubmed": ("PubMed", lit_pubmed.LIMIT)}


def _when(text) -> str:
    try:
        return f"{datetime.fromisoformat(text):%Y-%m-%d %H:%M} UTC"
    except (TypeError, ValueError):
        return str(text)


def _plan(store):
    try:
        return lit_plan.read_plan(store.run / "plan.md"), None
    except LitError as e:
        return {"settings": dict(lit_plan.SETTINGS), "strands": []}, str(e)


def _known(store):
    try:
        return lit_plan.read_known(store.run / "known.csv"), None
    except LitError as e:
        return [], str(e)


def _work(work: dict) -> str:
    return " ".join(str(work[k]) for k in ("command", "strand", "key", "file") if k in work)


def _strands_of(paper: dict, records: dict) -> list[str]:
    return sorted({s for rid in paper["records"].split() for s in records.get(rid, {}).get("strands", [])})


def last_outcomes(calls: list[dict]):
    """(service, purpose, outcome) counts, each request once by its last outcome other than cached or rate-limited;
    and the totals of cached answers and rate-limited attempts. An agent's file isn't a request: only its status is."""
    last, cached, limited = {}, 0, 0
    for i, c in enumerate(calls):
        if c["service"] == "web" and not c.get("agent_status"):
            continue
        if c["outcome"] == "cached":
            cached += 1
        elif c["outcome"] == "rate-limited":
            limited += 1
        else:
            last[c.get("request") or f"line {i}"] = c
    return Counter((c["service"], c["purpose"], c["outcome"]) for c in last.values()), cached, limited


def out_of_scope(row: dict, settings: dict) -> list[str]:
    """Why plan.md's settings put a paper out of scope (language, type, year); nothing is ever dropped."""
    why = []
    if settings["languages"] and row["language"] and row["language"] not in settings["languages"]:
        why.append("language")
    if settings["types"] and row["type"] and row["type"] not in settings["types"]:
        why.append("type")
    if settings["years"] and row["year"].isdigit():
        lo, dash, hi = settings["years"].partition("-")
        hi = hi if dash else lo
        year = int(row["year"])
        if (lo and year < int(lo)) or (hi and year > int(hi)):
            why.append("year")
    return why


def _paging_limit(strand: dict, mine: list[dict]) -> str:
    """A done strand whose service stops paging before its results end (Semantic Scholar at 1,000, PubMed at 9,999),
    when the last page reported more results than that and no cap stopped it first."""
    limit, cap = PAGING_LIMITS.get(strand["source"]), strand.get("cap")
    totals = [c["total"] for c in mine if isinstance(c.get("total"), int)]
    if not limit or not totals or totals[-1] <= limit[1] or (cap is not None and cap <= limit[1]):
        return ""
    return (f"; stopped at {limit[0]}'s limit of {limit[1]:,} results ({totals[-1]:,} reported), "
            "not at the end of the results")


def strand_lines(plan: dict, calls: list[dict], records: list[dict], queue: list[dict],
                 failed: list[dict]) -> list[str]:
    """One line per strand: queued (with why), failed after its tries, done or not run; whether it went past
    10,000 results and was paged again from the start by cursor; and whether a service's paging limit stopped it."""
    queued = {e["work"].get("strand"): e for e in queue if e["work"].get("command") == "search"}
    gave_up = {e["work"].get("strand"): e for e in failed if e["work"].get("command") == "search"}
    out = []
    for s in plan["strands"]:
        found = sum(s["id"] in r.get("strands", []) for r in records)
        if s["source"] == "web":
            said_by = {}
            for i, c in enumerate(calls):
                if c["service"] == "web" and c["purpose"] == s["id"] and c.get("agent_status"):
                    said_by[c.get("request") or f"line {i}"] = c      # a file ingested again: its status once
            said = Counter(c["agent_status"] for c in said_by.values())
            used = sum(c.get("count") or 0 for c in said_by.values())
            out.append(f"- {s['id']} (web): agents: {said['found']} found, {said['nothing']} nothing, "
                       f"{said['not-searched']} not searched ({used} searches), {found} records")
            continue
        mine = [c for c in calls if c["purpose"] == s["id"]                # a file for a paper isn't a strand's answer
                and not (c["service"] == "collection" and c.get("paper"))]
        requests = {c.get("request") for c in mine}
        last = mine[-1]["outcome"] if mine else None
        if s["id"] in queued:
            state = f"queued until {_when(queued[s['id']]['due'])} ({queued[s['id']]['reason']})"
        elif s["id"] in gave_up and last not in ("ok", "cached", "not-found"):
            e = gave_up[s["id"]]
            state = f"failed after {e['attempts']} tries ({e['reason']})"
        else:
            state = "done" if requests else "not run"
        note = ("; past 10,000 results, paged again from the start by cursor"
                if any("cursor=" in (c.get("url") or "") for c in mine) else "")
        if state == "done":
            note += _paging_limit(s, mine)
            if s["source"] == "collection" and mine and isinstance(mine[-1].get("held"), int):
                held = mine[-1]["held"]
                note += (f"; the collection held {held:,} paper{'' if held == 1 else 's'} on "
                         f"{lit_store.moment(mine[-1]['time']).astimezone(timezone.utc):%Y-%m-%d}")
        out.append(f"- {s['id']} ({s['source']}): {state}, {found} records, {len(requests)} requests{note}")
    return out or ["(none)"]


def call_lines(calls: list[dict]) -> list[str]:
    counts, cached, limited = last_outcomes(calls)
    out = []
    if counts:
        cols = [o for o in lit_store.OUTCOMES if o not in ("cached", "rate-limited") and any(k[2] == o for k in counts)]
        out += ["| service | purpose | " + " | ".join(cols) + " |", "|---|---|" + "---|" * len(cols)]
        for service, purpose in sorted({k[:2] for k in counts}):
            out.append(f"| {service} | {purpose} | " + " | ".join(str(counts[(service, purpose, o)]) for o in cols) + " |")
        out.append("")
    return out + [f"cached answers: {cached}; rate-limited attempts: {limited}"]


def identical_files(store, works: dict) -> list[tuple[str, str]]:
    """The pairs of papers whose PDFs are the same file, `lit link --distinct`'s left out: told by the SHA-256 on each
    paper's line in calls.jsonl, so this costs little on every command. A PDF is read only where a paper has no
    line."""
    from lit_retrieval import digest
    from lit_runfiles import line_of, sha_on
    same: dict[str, list[str]] = {}
    for w, row in works.items():
        if has_file(row["retrieval"]):
            sha, pdf = sha_on(line_of(store, w)), store.run / "pdfs" / f"{w}.pdf"
            if sha or pdf.is_file():
                same.setdefault(sha or digest(pdf), []).append(w)
    distinct = store.distinct() if any(len(ws) > 1 for ws in same.values()) else set()
    return sorted((p for ws in same.values() for p in combinations(sorted(ws, key=num), 2)
                   if frozenset(p) not in distinct), key=lambda p: (num(p[0]), num(p[1])))


def look_at(store, wid: str, retrieval: str) -> str:
    """What a person has to look at before `lit confirm`: the paper's file by its name in the run, or, where the
    project's PDFs can be in lit's collection, the command that says where it is."""
    import lit_where
    scan = retrieval == "scan"
    if lit_where.of(store).uses:
        return f"{'look at its page image' if scan else 'check its PDF'} (`lit path <run> {wid}`)"
    return f"look at pdfs/{wid}-p1.png" if scan else f"check pdfs/{wid}.pdf"


def to_check(store, works: dict) -> list[str]:
    import lit_merge
    sections = (
        ("Retractions", [f"- {w}: {r['retraction']}" for w, r in works.items() if r["retraction"]]),
        ("Disagreements", [f"- {w}: {r['disagree']}" for w, r in works.items() if r["disagree"]]),
        ("Possible versions", [f"- {w} and {v}: the same paper? `lit link <run> {w} {v}`, or "
                               f"`lit link <run> --distinct {w} {v}`"
                               for w, r in works.items() for v in r["possible_versions"].split() if num(w) < num(v)]),
        ("Links refused by --distinct", [f"- {b['record']} ({b['why']}) would link {' and '.join(b['papers'])}"
                                         for b in lit_merge.group(store).blocked]),
        ("PDFs to confirm", [f"- {w}: {r['retrieval']}: {look_at(store, w, r['retrieval'])}, "
                             f"then `lit confirm <run> {w} yes` or `no`"
                             for w, r in works.items() if r["retrieval"] in ("check", "scan")]),
        ("Identical files", [f"- {a} and {b} have the same file: one paper (`lit link <run> {a} {b}`), or two, with a "
                             "file that is wrong for one of them or holds both "
                             f"(`lit link <run> --distinct {a} {b}`)" for a, b in identical_files(store, works)]),
        ("DOIs answered with another DOI", [
            f"- {r['source_id']}: OpenAlex answered the row's DOI {r['fields'].get('doi')} with another DOI, "
            f"{r['verify']['other_doi']}: check that the row's DOI is its paper's"
            for r in store.records() if r["source"] == "known" and (r.get("verify") or {}).get("other_doi")]))
    out = []
    for title, lines in sections:
        if lines:
            out += [f"### {title}", "", *lines, ""]
    return out or ["Nothing to check."]


def flow(store, plan: dict, records: list[dict], works: dict) -> list[str]:
    """The flow counts. Identified: the records a strand found, not known.csv's rows or the lookups by verify and
    abstracts; duplicates: those records less the papers that hold them."""
    found = {r["id"]: r for r in records if r.get("strands")}
    by_source = Counter(r["source"] for r in found.values())
    holding = sum(1 for row in works.values() if any(rid in found for rid in row["records"].split()))
    scope = Counter(w for row in works.values() for w in out_of_scope(row, plan["settings"]))
    selected, forwarded = store.selected(), forwarded_by_screening(store)
    values = [works.get(w, {}).get("retrieval", "") for w in selected]
    retrieved = sum(map(has_file, values))                                     # as prisma.md counts them
    confirm = sum(v in ("check", "scan") for v in values)
    why = Counter(v.removeprefix("missing: ") or "not tried" for v in values if not has_file(v))
    sources = ", ".join(f"{s} {n}" for s, n in sorted(by_source.items()))
    return [f"- records identified: {len(found)}" + (f" ({sources})" if found else ""),
            f"- duplicates removed: {len(found) - holding}",
            f"- papers: {len(works)}",
            f"- out of scope: {scope['language']} by language, {scope['type']} by type, {scope['year']} by year",
            f"- selected: {len(selected)}" + (f" ({len(forwarded)} forwarded by the screening)" if forwarded else ""),
            f"- retrieved: {retrieved}" + (f" ({confirm} waiting for `lit confirm`)" if confirm else "")
            + f"; not retrieved: {len(selected) - retrieved}"
            + (" (" + ", ".join(f"{k} {n}" for k, n in sorted(why.items())) + ")" if why else ""),
            *rejected_line(store),
            *(["- `prisma.md` has the PRISMA flow. It counts each paper once, also one out of scope for two reasons, and "
               "counts the known papers that no search found."]
              if (store.run / lit_store.DECISIONS).exists() else [])]


def rejected_line(store) -> list[str]:
    """How many refused PDFs pdfs/rejected/ holds (source library spec §7); [] while there are none."""
    from lit_retrieval import REJECTED
    n = sum(1 for _ in (store.run / "pdfs" / REJECTED).glob("*.pdf"))
    return [f"- rejected files: {n}, in pdfs/{REJECTED}/: not their paper, or unreadable"] if n else []


def forwarded_by_screening(store) -> list[str]:
    if not (store.run / lit_store.DECISIONS).exists():
        return []
    import lit_screen
    return lit_screen.load(store).forwarded()


def screening_lines(store, works: dict) -> list[str]:
    """Where the screening stands: what it decided, what is open, and what waits for the user. [] for a run that has
    no screening."""
    if not store.criteria_log():
        return []
    import lit_screen
    scr = lit_screen.load(store)
    states = {w: scr.state(w) for w in scr.papers()}
    kinds = Counter(s.kind for s in states.values())
    left = scr.not_screened()
    parts = [f"{left[k]} {what}" for k, what in (("in_batches", "in open batches"),
                                                 ("pilot", "waiting for the user in the pilot")) if left[k]]
    second = sum(s.waiting for s in states.values() if s.kind == "exclude")          # prisma.md's Waiting for the user
    out = [f"- title and abstract: {kinds['forward']} forwarded, {kinds['exclude'] - second} excluded, "
           + (f"{second} excluded but brought forward by a second pass, " if second else "")
           + f"{counted(kinds['review'], 'review')} set aside, {kinds['undecided']} not screened yet"
           + (f" ({', '.join(parts)})" if parts else "")]
    out += full_text_line(scr)
    opened = [f"{bid} ({lit_screen.role(b)}, {counted(len(b['papers']), 'paper')})" for bid, b in scr.batches.items()
              if not b["closed"]]
    out += [f"- open batches: {', '.join(opened)}"] if opened else []
    waiting = scr.waiting()
    if waiting:
        out.append(f"- waiting for the user: {len(waiting)} ({lit_screen.by_why(scr, waiting)}): `lit screen <run> "
                   "review`")
    if scr.pilot:
        out.append(f"- pilot: the user has judged {len(scr.pilot) - len(scr.pilot_left())} of "
                   f"{counted(len(scr.pilot), 'paper')}")
    out += [f"- sample: {x}" for x in lit_screen.sample_lines(scr, "<run>")]
    if scr.population("fulltext"):
        out += [f"- sample at full text: {x}" for x in lit_screen.sample_lines(scr, "<run>", "fulltext")]
    for stage, what, at in (("abstract", "screened", ""), ("fulltext", "read", " at full text")):
        stale, old = scr.stale(stage), scr.older(stage)
        if stale:
            out.append(f"- {what}{at} under earlier criteria, and stale: {counted(len(stale), 'paper')}; count them with "
                       f"`lit screen <run> batch --stage {stage} --again stale --count`")
        out += [f"- decided by the user{at} under earlier criteria: {', '.join(old)}"] if old else []
    mine = dict.fromkeys(store.resolve(w) for w in lit_plan.read_selected(store.run / "selected.txt"))
    mine = [w for w in mine if w in states and states[w].why != "pilot"]               # blind until the user judges it
    out_of = [w for w in mine if states[w].kind == "out"]
    if out_of:
        out.append(f"- in selected.txt but out of scope: {', '.join(out_of)}; they are retrieved, and screened only when the "
                   "settings in plan.md take them in")
    bare = [w for w in mine if states[w].kind == "undecided"]
    if bare:
        out.append(f"- in selected.txt but not screened: {', '.join(bare)}; `lit screen <run> decide include <W> --stage "
                   "abstract` brings one into the review")
    gone = [w for w in mine if states[w].kind == "exclude"]
    out += [f"- in selected.txt but excluded: {', '.join(gone)}"] if gone else []
    return out


def full_text_line(scr) -> list[str]:
    """Where the forwarded papers with a file stand at full text, as prisma.md counts them; [] while there is none."""
    import lit_fulltext
    import lit_prisma
    c = lit_prisma.full_text(scr)
    left = [f"{c['unsettled'][k]} {what}" for k, what in lit_fulltext.LEFT.items() if c["unsettled"][k]]
    return [f"- full text: {c['included']['total']} included, {c['excluded']['total']} excluded, "
            f"{counted(c['reviews']['total'], 'review')} set aside, {c['waiting']['total']} waiting for the user, "
            f"{c['unsettled']['total']} still to be read or checked" + (f" ({', '.join(left)})" if left else "")] \
        if c["assessed"] or c["unsettled"]["total"] else []


def find_lines(store, works: dict) -> list[str]:
    """The find-copy agents' last word on each paper (lit spec §6.3): /lit:retrieve resends only the not-searched,
    and of those only the selected papers still without a file."""
    last, retired = {}, store.retired()
    for c in store.calls():
        if c["service"] == "web" and c["purpose"] == "find" and c.get("agent_status") and c.get("paper"):
            last[store.resolve(c["paper"], retired)] = c
    if not last:
        return ["(none)"]
    said = Counter(c["agent_status"] for c in last.values())
    used = sum(c.get("count") or 0 for c in last.values())
    selected = store.selected(warn=False)
    waiting = sorted((w for w, c in last.items() if c["agent_status"] == "not-searched" and w in selected
                      and not has_file(works.get(w, {}).get("retrieval", ""))), key=num)
    return [f"- agents: {said['found']} found, {said['nothing']} nothing, {said['not-searched']} not searched "
            f"({used} searches)", f"- not searched: {', '.join(waiting) or '(none)'}"]


def duration(seconds: float) -> str:
    """A time as lit writes it (lit usage plan point 11): 42s below a minute, 4m 05s below an hour, else 1h 03m."""
    s = int(max(0.0, seconds) + 0.5)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {s % 3600 // 60:02d}m"


def counted(n: int, noun: str) -> str:
    """A count and its noun, plural unless the count is 1: `1 run`, `2 runs`, `0 agent segments`."""
    return f"{n} {noun if n == 1 else noun + 's'}"


def tokens(n: float) -> str:
    """A token count as lit writes it (lit usage plan point 11): 812 below a thousand, 45.3k below a million, else
    1.25M. A median can be a half: it's rounded up. A count that would round to 1000 or 1000.0k takes the next unit."""
    whole = int(max(0.0, n) + 0.5)
    if whole < 1000:
        return str(whole)
    k = f"{n / 1e3:.1f}"
    if float(k) < 1000:
        return f"{k}k"
    return f"{n / 1e6:.2f}M"


def _time(text) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _seconds(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def time_lines(store, calls: list[dict] | None = None) -> list[str]:
    """status.md's Time section (lit usage spec §8), from commands.jsonl's start and end lines paired by id: per
    command name its runs, time and waiting; the starts without an end (killed?); the total; a note when calls.jsonl,
    retired.csv or distinct.csv hold a line from before the first start (to the second), or any line at all and there
    are no commands; and where the tokens are. Tokens aren't written here: the turn running the command hasn't
    ended."""
    lines = store.commands()
    starts = [x for x in lines if x.get("event") == "start"]
    ends = {x.get("id"): x for x in lines if x.get("event") == "end"}
    out = []
    if starts:
        runs, took, waited, unfinished = Counter(), Counter(), Counter(), []
        for start in starts:
            end = ends.get(start.get("id"))
            if end is None:
                unfinished.append(start)
                continue
            name = str(start.get("command"))
            runs[name] += 1
            took[name] += _seconds(end.get("seconds"))
            waited[name] += _seconds(end.get("waited"))
        out += [f"- {name}: {counted(runs[name], 'run')}, {duration(took[name])}, "
                f"of which waiting {duration(waited[name])}" for name in sorted(runs)]
        out += [f"- unfinished (killed?): {x.get('command')} started {_when(x.get('start'))}" for x in unfinished]
        out.append(f"- total: {counted(sum(runs.values()), 'command')}, {duration(sum(took.values()))}, "
                   f"of which waiting {duration(sum(waited.values()))}")
    rows = [*(store.calls() if calls is None else calls), *lit_store.read_csv(store.run / lit_store.RETIRED),
            *lit_store.read_csv(store.run / lit_store.DISTINCT)]
    if starts:
        first = _time(starts[0].get("start"))
        times = [t for t in (_time(r.get("time")) for r in rows) if t is not None]
        if first is not None and any(t < first.replace(microsecond=0) for t in times):
            out.append(f"- commands before {_when(starts[0].get('start'))} have no times")
    elif rows:
        out.append("- commands before lit 0.3.0 have no times")
    return (out or ["(none yet)"]) + ["- tokens: `lit usage --run <run>`"]


def status_text(store) -> str:
    plan, error = _plan(store)
    calls, queue, records, works = store.calls(), store.queue(), store.records(), store.works()
    out = ["# Status", ""] + ([error, ""] if error else [])
    out += ["## Strands", ""] + strand_lines(plan, calls, records, queue, store.queue_failed())
    out += ["", "## Calls", ""] + call_lines(calls)
    out += ["", "## Queued calls", ""]
    out += [f"- {e['id']} {e['service']}: {_work(e['work'])}, due {_when(e['due'])} ({e['reason']})"
            for e in queue] or ["(none)"]
    out += ["", "## To check", ""] + to_check(store, works)
    out += ["", "## Flow", ""] + flow(store, plan, records, works)
    screening = screening_lines(store, works)
    out += ["", "## Screening", "", *screening] if screening else []
    out += ["", "## Time", ""] + time_lines(store, calls)
    out += ["", "## Find-copy agents", ""] + find_lines(store, works)
    return "\n".join(out) + "\n"


def citation_match(row: dict, works: dict, records: dict, exclude: str | None) -> str | None:
    """For an unresolved known row: a paper of the run that the citation rule matches (lit spec §5.3)."""
    text = row["citation"] or " ".join(str(x) for x in (row["first_author"], row["year"], row["title"]) if x)
    for w, paper in works.items():
        if w == exclude or "unverified" in paper["flags"]:
            continue
        fields = {"title": paper["title"], "authors": paper["authors"].split("; ") if paper["authors"] else [],
                  "year": int(paper["year"]) if paper["year"].isdigit() else None}
        got = lit_match.citation_verdict(text, fields)
        if got and got[0] in ("verified", "partial"):
            return f"{', '.join(_strands_of(paper, records)) or 'a lookup'} found {w} by the citation rule ({got[0]})"
    return None


def recall_text(store) -> str:
    rows, error = _known(store)
    out = ["# Recall of known papers", ""] + ([error, ""] if error else [])
    if not rows:
        return "\n".join(out + ["No known papers (known.csv has no rows)."]) + "\n"
    records = {r["id"]: r for r in store.records()}
    known = {r["source_id"]: r for r in records.values() if r["source"] == "known"}
    works = store.works()
    paper_of = {rid: w for w, row in works.items() for rid in row["records"].split()}
    queued = {e["work"].get("key") for e in store.queue() if e["work"].get("command") == "verify"}
    for row in rows:
        rec = known.get(row["key"])
        if rec is None:
            out.append(f"- {row['key']}: " + ("waiting for the queue" if row["key"] in queued
                                              else "not verified yet (run lit verify)"))
            continue
        v = rec.get("verify") or {}
        verdict = v.get("verdict", "?") + (f" ({'; '.join(v['differs'])})" if v.get("differs") else "")
        w = paper_of.get(rec["id"])
        paper = works.get(w, {"records": "", "flags": ""})
        strands = _strands_of(paper, records) if w else []
        line = (f"- {row['key']}: {verdict}; {w}" + (" (unverified)" if "unverified" in paper["flags"] else "")
                + f"; {'found by ' + ', '.join(strands) if strands else 'missed'}")
        if "unverified" in rec.get("flags", []):
            other = paper_of.get(v.get("candidate_record") or "")
            if other and other != w:                    # a search's partial, kept apart (lit spec §5.3, §1)
                line += (f"; candidate {other}" + (f" ({'; '.join(v['differs'])})" if v.get("differs") else "")
                         + f": `lit link <run> {w} {other}` joins them")
            else:
                match = citation_match(row, works, records, w)
                if match:
                    line += f"; {match}"
        out.append(line)
    return "\n".join(out) + "\n"


VIEWS = {"status.md": status_text, "recall.md": recall_text, "needs_download.md": lit_library.library_text}


def rebuild(store) -> None:
    for name, render in VIEWS.items():
        lit_store.atomic(store.run / name, f"{lit_store.HEADER}\n{render(store)}")
    if (store.run / lit_store.DECISIONS).exists():
        import lit_prisma
        lit_prisma.build(store)


def print_status(store) -> None:
    """`lit status`: the OpenAlex budget for this key (never the key), the limit, and the queue."""
    key = os.environ.get("OPENALEX_API_KEY") or None
    tag, b = lit_limits.key_tag(key), lit_limits.budget(key)
    if b:
        resets = _when(b["reset"]) if b.get("reset") else "at an unknown time"
        print(f"OpenAlex budget (key {tag}): {b.get('remaining')} of {b.get('limit') or '?'} left; resets {resets} "
              f"(as of {_when(b.get('checked'))})")
    else:
        print(f"OpenAlex budget (key {tag}): unknown until a call")
    until = lit_limits.sentinel(key)
    print(f"OpenAlex limit: until {until:%Y-%m-%d %H:%M} UTC" if until else "OpenAlex limit: none")
    print(f"queued calls: {len(store.queue())}")
