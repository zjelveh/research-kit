"""Skill runs, from one session's summaries (lit usage spec §4), for `lit usage`.

session_runs(main, agents) walks the main file's turns in order. A run starts at the first skill load in a turn no
run owns, from the load record on, and takes in every later notice turn whose opening batch names one of its tool
calls. Agents' segments then go to runs in one loop, repeated until a pass changes nothing, since each rule can wait
on another's answer: a first segment goes with the call that started its agent (or its workflow), a later segment
with the latest SendMessage to the agent before the segment began. Times and request counts come from lit_sessions'
summaries; no text is read here.

A run's working time (spec §4 "Time") is, for each of its turns, Claude Code's own time for the turn (its
turn_duration records), or the turn's span when it has none. The load turn leaves out the part before the load: its
time less the time from the turn's start to the load that wasn't spent waiting on the person's answer to a question
(turn_duration leaves that out already), or its span from the load record on. Its elapsed time is its spans, from the
load record on.

merge_runs(runs) merges copies of one run that a resumed or forked session wrote into several files (spec §3),
matched by the run's key (its load record's uuid), and counts a request found in different runs once. A turn's
working time is keyed by the turn's start, so that a turn copied into several files counts once: a copy that has
Claude Code's time for it beats one that estimates it from its span.

match_commands(commands, sessions) places a lit run's commands (commands.jsonl, spec §8) in the Bash calls that ran
them, and gives the turns and agent segments `lit usage --run` counts. probe(main, agents) reads what it reads from one
session, so that a session it can't use is left out before matching."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone

UNDECIDED = object()        # a segment's owner not known yet; None is "no run"


def _request(req: dict, side: str) -> dict:
    return {"model": req["model"], "in": req["in"], "cw": req["cw"], "cr": req["cr"], "out": req["out"],
            "side": side}


def _new_run(main: dict, load: dict) -> dict:
    return {"key": load["uuid"] or load["alt"], "alt": load["alt"], "skill": load["skill"], "also": [],
            "session": main["session"], "cwd": load["cwd"], "start": load["time"], "turns": [], "spans": [],
            "working": {}, "estimated": [], "working_estimated": 0, "segments": [], "agents": 0, "compactions": 0, "requests": {},
            "agent_spans": {}, "missing_agents": 0, "agent_calls": {}, "several": [], "unknown": False}


def _seconds(start: str | None, end: str | None) -> float:
    """The seconds from one summary time to another; 0 when either is unknown."""
    if start is None or end is None:
        return 0.0
    return max(0.0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def _answers(turn: dict, calls: list, load: str) -> float:
    """The seconds the person took to answer the turn's questions (AskUserQuestion, call to result) before the load,
    each clipped to the turn's start and the load."""
    return sum(_seconds(max(c["time"], turn["start"] or c["time"]), min(c["answered"], load)) for c in calls
               if c["name"] == "AskUserQuestion" and c.get("answered") and c["time"] < load)


def _working(run: dict, main: dict, turn: dict, load: str | None = None, answers: float = 0.0) -> None:
    """A turn's working time into its run (spec §4 "Time"): Claude Code's turn_duration for the turn, else the
    turn's span, counted in working_estimated. For the load turn (`load`, the load record's time) the part before
    the load is left out: the turn_duration less the time from the turn's start to the load less `answers` (the
    person's answer time before the load, which turn_duration leaves out), never below 0; or the span from the load
    on. A measured value never exceeds the turn's elapsed span (from the load, for the load turn): in turns that a
    notice or another session starts, turn_duration can include idle time before the turn (the Task 15 check: 303
    of 340 turns whose duration exceeded the span by over a minute, by a median of 17 minutes). Keyed by the
    turn's start, which its copies share."""
    ms = turn.get("working_ms")           # .get: a summary cached before working time was read has none
    key = turn["start"] or f"{main['session']}/{turn['i']}"
    elapsed = _seconds(load or turn["start"], turn["end"])
    if ms is None:
        run["estimated"].append(key)
        run["working_estimated"] += 1
        run["working"][key] = elapsed
    elif load:
        before = max(0.0, _seconds(turn["start"], load) - answers)
        run["working"][key] = min(elapsed, max(0.0, ms / 1000 - before))
    else:
        run["working"][key] = min(elapsed, ms / 1000)


def _walk(main: dict, notes: Counter) -> tuple[list, dict]:
    """Runs from the main file's turns (spec §4): (runs, call_run), where call_run maps a main call's id to the
    index of the run it belongs to. In a load turn only what comes after the load record, in file order, is the
    run's: its calls, and requests whose first record is after it."""
    by_turn = defaultdict(lambda: {"loads": [], "calls": [], "requests": []})
    for load in main["loads"]:
        by_turn[load["turn"]]["loads"].append(load)
    for call in main["calls"]:
        by_turn[call["turn"]]["calls"].append(call)
    for req in main["requests"]:
        by_turn[req["turn"]]["requests"].append(req)
    runs: list[dict] = []
    call_run: dict[str, int] = {}
    for turn in main["turns"]:
        here = by_turn[turn["i"]]
        owner, after = None, None
        if turn["kind"] == "notice":
            named = [call_run[c] for c in turn["notices"] if c in call_run]
            if named:
                owner = named[0]          # several runs named: the first notice's run (plan point 4)
                if len(set(named)) > 1:
                    notes["notice turns naming several runs"] += 1
                    runs[owner]["several"].append(turn["start"])
        for load in sorted(here["loads"], key=lambda x: x["seq"]):
            if owner is None:
                runs.append(_new_run(main, load))
                owner, after = len(runs) - 1, load["seq"]
            else:
                run = runs[owner]
                if load["skill"] != run["skill"] and load["skill"] not in run["also"]:
                    run["also"].append(load["skill"])
        if owner is None:
            continue
        run = runs[owner]
        run["turns"].append(turn["i"])
        start = run["start"] if after is not None else turn["start"]
        if start is not None and turn["end"] is not None:
            run["spans"].append([start, max(start, turn["end"])])
        if after is not None:
            _working(run, main, turn, run["start"], _answers(turn, here["calls"], run["start"]))
        else:
            _working(run, main, turn)
        run["compactions"] += turn["compactions"]
        for call in here["calls"]:
            if after is None or call["seq"] > after:
                call_run[call["id"]] = owner
        for req in here["requests"]:
            if after is None or req["seq"] > after:
                run["requests"].setdefault(req["id"], _request(req, "agent" if req["side"] else "main"))
    return runs, call_run


class _Places:
    """Where each call, Agent result, Workflow run id and SendMessage of the session is: a place is None for the
    main file, else (agent, segment number). Main first, then the agents in the order given."""

    def __init__(self, main: dict, agents: list):
        self.calls: dict[str, tuple | None] = {}
        self.results: dict[str, list] = defaultdict(list)     # agent id -> [(place, Agent call)]
        self.workflows: dict[str, list] = defaultdict(list)   # workflow run id -> [(place, Workflow call)]
        self.sends: dict[str, list] = defaultdict(list)       # agent id -> [(time, place, SendMessage call)]
        self._add(None, main)
        for a in agents:
            for seg in a["segments"]:
                self._add((a["agent"], seg["n"]), seg)

    def _add(self, place, part: dict) -> None:
        for call in part["calls"]:
            self.calls.setdefault(call["id"], place)
        for agent, call in part["agent_results"].items():
            self.results[agent].append((place, call))
        for wf in part["workflows"]:
            for run_id in wf["runs"]:
                self.workflows[run_id].append((place, wf["call"]))
        for send in part["sends"]:
            self.sends[send["to"]].append((send["time"], place, send["call"]))

    def latest_send(self, agent: str, start: str | None):
        """The latest SendMessage to `agent` sent before `start` (a segment's start), or None."""
        if start is None:
            return None
        found = [x for x in self.sends.get(agent, ()) if x[0] <= start]
        return max(found, key=lambda x: x[0]) if found else None


def _place_segments(agents: list, places: _Places, call_run: dict) -> dict:
    """Each agent segment's run (an index into runs, or None), found in one loop repeated until a pass changes
    nothing (spec §4 "Agents and segments"). Owners still undecided at the end (a cycle) are no run's."""
    owner: dict[tuple, object] = {(a["agent"], seg["n"]): UNDECIDED for a in agents for seg in a["segments"]}

    def owner_of(place, call):
        return call_run.get(call) if place is None else owner.get(place)

    def first(a: dict):
        if a["workflow"]:
            found = places.workflows.get(a["workflow"])
            return owner_of(*found[0]) if found else None
        tid = a["tool_use_id"]
        if tid and tid in places.calls:
            return owner_of(places.calls[tid], tid)
        found = places.results.get(a["agent"], [])
        if a["parent"]:                   # the parent agent's segment whose Agent result names this agent
            found = [x for x in found if x[0] is not None and x[0][0] == a["parent"]]
        return owner_of(*found[0]) if found else None

    def later(a: dict, seg: dict):
        send = places.latest_send(a["agent"], seg["start"])
        return owner_of(send[1], send[2]) if send else None

    changed = True
    while changed:
        changed = False
        for a in agents:
            for seg in a["segments"]:
                key = (a["agent"], seg["n"])
                if owner[key] is not UNDECIDED:
                    continue
                found = first(a) if seg["n"] == 0 else later(a, seg)
                if found is not UNDECIDED:
                    owner[key] = found
                    changed = True
    return {k: (None if v is UNDECIDED else v) for k, v in owner.items()}


def _segment_requests(main: dict, agents: list) -> dict:
    """Each agent segment's requests that count, keyed by (agent, segment number): not one the main file holds (its
    copy counts), and not a fork's copy of a response another agent file of the session holds (plan point 5)."""
    main_ids = {r["id"] for r in main["requests"]}
    holders: dict[str, set] = defaultdict(set)              # message id -> agents whose files hold it
    for a in agents:
        for seg in a["segments"]:
            for r in seg["requests"]:
                holders[r["id"]].add(a["agent"])
    return {(a["agent"], seg["n"]): [r for r in seg["requests"] if not (
                r["id"] in main_ids or (r["fork_copy"] and holders[r["id"]] - {a["agent"]}))]
            for a in agents for seg in a["segments"]}


def _add_agents(runs: list, main: dict, agents: list, call_run: dict, notes: Counter) -> None:
    """Agents' segments, requests and spans into their runs; Agent calls without an agent file; Notes, counted once
    after the loop."""
    places = _Places(main, agents)
    owner = _place_segments(agents, places, call_run)
    kept = _segment_requests(main, agents)
    for a in agents:
        for seg in a["segments"]:
            k = owner[(a["agent"], seg["n"])]
            if k is None:
                continue
            run = runs[k]
            run["segments"].append([a["agent"], seg["n"]])
            if seg["start"] is not None:
                run["agent_spans"][f"{a['agent']}/{seg['n']}"] = [seg["start"], seg["end"]]
            for r in kept[(a["agent"], seg["n"])]:
                run["requests"].setdefault(r["id"], _request(r, "agent"))
        if not a["meta"]:
            notes["agent files without meta.json"] += 1
        for seg in a["segments"]:
            if seg["n"] > 0 and places.latest_send(a["agent"], seg["start"]) is None:
                notes["unattributed segments"] += 1
    by_id = {a["agent"] for a in agents}
    named = {a["tool_use_id"] for a in agents if a["tool_use_id"]}
    named |= {call for agent, found in places.results.items() if agent in by_id for _, call in found}
    agent_calls = [(call_run.get(c["id"]), c) for c in main["calls"]]
    agent_calls += [(owner[(a["agent"], seg["n"])], c) for a in agents for seg in a["segments"]
                    for c in seg["calls"]]
    for k, call in agent_calls:
        if k is not None and call["name"] == "Agent" and not call["error"]:
            runs[k]["agent_calls"][call["id"]] = call["id"] in named
    for run in runs:
        run["segments"].sort(key=lambda x: (run["agent_spans"].get(f"{x[0]}/{x[1]}", [""])[0], x[0], x[1]))
        run["agents"] = len({x[0] for x in run["segments"]})
        run["missing_agents"] = sum(1 for v in run["agent_calls"].values() if not v)
        if run["missing_agents"]:
            notes["agent calls with no agent file"] += run["missing_agents"]


def session_runs(main: dict, agents=()) -> tuple[list, Counter]:
    """One session's skill runs (plan "Data shapes"), from its main summary and its agents' summaries, with a
    Counter of Notes. Each run also has `agent_calls`, {Agent call id: whether an agent file names it}, for its
    calls whose result isn't an error, so that merge_runs can recount missing agents across copies; `several`, the
    start times of its notice turns that named several runs, so that a copied turn is noted once; `working`, {turn
    start: seconds} for its turns (see _working); `estimated`, the keys of `working` whose turn has no Claude Code
    turn_duration, so its working time is its span; and `working_estimated`, their count."""
    notes: Counter = Counter()
    agents = list(agents)
    runs, call_run = _walk(main, notes)
    _add_agents(runs, main, agents, call_run, notes)
    for run in runs:
        run["unknown"] = not run["requests"]
    return runs, notes


def _union(spans) -> list:
    """Intervals [start, end] as a sorted union: overlapping or touching ones become one."""
    out: list[list] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _merge(copies: list) -> dict:
    """One run from its copies: the earliest-started copy's names (copies of one load record start together, so
    then the lowest session id's, whatever order the files were read in), the union of the rest."""
    copies = sorted(copies, key=lambda r: (r["start"], r["session"]))
    base = copies[0]
    agent_spans: dict[str, list] = {}
    for c in copies:                      # keyed by segment: agents running at the same time each add their time
        for k, (a, b) in c["agent_spans"].items():
            old = agent_spans.get(k)
            agent_spans[k] = [min(old[0], a), max(old[1], b)] if old else [a, b]
    segments = [list(x) for x in dict.fromkeys(tuple(x) for c in copies for x in c["segments"])]
    segments.sort(key=lambda x: (agent_spans.get(f"{x[0]}/{x[1]}", [""])[0], x[0], x[1]))
    working: dict[str, float] = {}
    measured: dict[str, bool] = {}
    for c in copies:                      # keyed by turn start: a copied turn counts once, a measured copy first
        estimated = set(c["estimated"])
        for k, v in c["working"].items():
            m = k not in estimated
            if k not in working or (m and not measured[k]) or (m == measured[k] and v > working[k]):
                working[k], measured[k] = v, m
    estimated = sorted(k for k, m in measured.items() if not m)
    requests: dict[str, dict] = {}
    for c in copies:
        for rid, r in c["requests"].items():
            if rid not in requests or (r["side"] == "main" and requests[rid]["side"] != "main"):
                requests[rid] = dict(r)
    agent_calls: dict[str, bool] = {}
    for c in copies:
        for call, named in c["agent_calls"].items():
            agent_calls[call] = agent_calls.get(call, False) or named
    return {"key": base["key"], "alt": base["alt"], "skill": base["skill"],
            "also": list(dict.fromkeys(x for c in copies for x in c["also"] if x != base["skill"])),
            "session": base["session"], "sessions": list(dict.fromkeys(c["session"] for c in copies)),
            "cwd": base["cwd"], "start": base["start"],
            "turns": [list(x) for x in dict.fromkeys((c["session"], i) for c in copies for i in c["turns"])],
            "spans": _union(s for c in copies for s in c["spans"]), "working": dict(sorted(working.items())),
            "estimated": estimated, "working_estimated": len(estimated), "segments": segments,
            "agents": len({x[0] for x in segments}), "compactions": max(c["compactions"] for c in copies),
            "requests": requests, "agent_spans": agent_spans,
            "missing_agents": sum(1 for named in agent_calls.values() if not named), "agent_calls": agent_calls,
            "several": list(dict.fromkeys(t for c in copies for t in c["several"])), "unknown": not requests}


def merge_runs(runs: list) -> list:
    """The runs of every session read, with copies of one run (the same key) merged into one, sorted by start.

    A merged run keeps the earliest copy's key, alt, skill, session, cwd and start; `sessions` lists every copy's
    session, and `turns` holds [session, turn] pairs. Requests are unioned by id (a main entry wins over an agent
    entry); spans are a union of intervals; working is a union by turn start, where a copy with Claude Code's time
    for the turn beats a copy's estimate, and then the largest value wins; `estimated` lists the turns no copy has
    Claude Code's time for, and working_estimated counts them; agent_spans are keyed by segment; compactions are the
    largest copy's count (a copy repeats the turns it copied); missing agents are recounted from every copy's Agent
    calls; `several` is a union by turn start. Then a
    request found in different runs counts in the earliest-started run only; `unknown` is decided before that,
    since such a run's tokens are known, only counted elsewhere. The runs given aren't changed."""
    groups: dict[str, list] = {}
    for run in runs:
        groups.setdefault(run["key"], []).append(run)
    merged = sorted((_merge(g) for g in groups.values()), key=lambda r: (r["start"], r["key"]))
    seen: set[str] = set()
    for run in merged:
        for rid in [rid for rid in run["requests"] if rid in seen]:
            del run["requests"][rid]
        seen.update(run["requests"])
    return merged


# -- lit usage --run: a lit run's commands in the Bash calls that ran them (spec §8) ---------------------------------

ENDS = {"result": 0, "notice": 1, "open": 2}    # how a window ends, in order of preference (spec §8)


def _utc(text) -> str | None:
    """A commands.jsonl time in the summaries' form (UTC, milliseconds), so that the two compare as strings; None
    when it isn't a time."""
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def pair_commands(lines: list) -> list:
    """commands.jsonl's start and end lines paired by id: one {"id", "command", "start", "end", "session"} per start
    line, in file order. `end` is None for an unfinished command (killed?), `session` None when the line has none;
    `start` is None when it isn't a time."""
    ends = {x.get("id"): x for x in lines if isinstance(x, dict) and x.get("event") == "end"}
    out = []
    for x in lines:
        if not isinstance(x, dict) or x.get("event") != "start":
            continue
        end = ends.get(x.get("id"))
        out.append({"id": x.get("id"), "command": x.get("command"), "start": _utc(x.get("start")),
                    "end": _utc(end.get("end")) if end else None,
                    "session": x.get("session") if isinstance(x.get("session"), str) and x["session"] else None})
    return out


class _Session:
    """One session's files, indexed for match_commands: its Bash windows, and where each call, agent and workflow
    run is."""

    def __init__(self, k: int, main: dict, agents: list):
        self.k, self.main, self.agents = k, main, {a["agent"]: a for a in agents}
        self.turns = {t["i"]: t for t in main["turns"]}
        self.kept = _segment_requests(main, agents)
        parts = [main] + [seg for a in agents for seg in a["segments"]]
        self.names = {c["id"]: c["name"] for part in parts for c in part["calls"]}
        self.sends = {s["call"]: s for part in parts for s in part["sends"]}
        self.runs_of = defaultdict(list)          # Workflow call -> its workflow run ids
        self.started = defaultdict(list)          # Agent call -> the agents it started
        by_result = {}                            # agent id -> the Agent call whose result names it
        for part in parts:
            for wf in part["workflows"]:
                self.runs_of[wf["call"]] += wf["runs"]
            by_result.update(part["agent_results"])
        self.of_workflow = defaultdict(list)      # workflow run id -> its agents
        for a in agents:
            if a["workflow"]:
                self.of_workflow[a["workflow"]].append(a["agent"])
            elif a["tool_use_id"] or a["agent"] in by_result:
                self.started[a["tool_use_id"] or by_result[a["agent"]]].append(a["agent"])
        self.windows = [self._window(b, main["last"], ("turn", k, b["turn"])) for b in main["bash"]]
        self.windows += [self._window(b, a["last"], ("agent", k, a["agent"], seg["n"]))
                         for a in agents for seg in a["segments"] for b in seg["bash"]]

    @staticmethod
    def _window(bash: dict, last: str | None, unit: tuple) -> dict:
        """A Bash call's window (spec §8): from the call to its notice, else its result, else the file's end."""
        end, ends = ((bash["notice"], "notice") if bash["notice"] else (bash["result"], "result") if bash["result"]
                     else (last, "open"))
        return {"call": bash["call"], "start": bash["start"], "end": end, "ends": ends, "unit": unit}

    def first(self, agent: str, after: str | None = None) -> list:
        """The unit of an agent's first segment, or of its first segment starting at or after `after`."""
        a = self.agents.get(agent)
        segs = [] if a is None else [s for s in a["segments"]
                                     if (s["n"] == 0 if after is None else (s["start"] or "") >= after)]
        return [("agent", self.k, agent, min(s["n"] for s in segs))] if segs else []

    def launched(self, calls: list) -> list:
        """The first segments of the agents these calls started: Agent calls' agents, and Workflow calls' runs'."""
        out = []
        for c in calls:
            if c["name"] == "Agent":
                out += [u for agent in self.started.get(c["id"], ()) for u in self.first(agent)]
            elif c["name"] == "Workflow":
                out += [u for run in self.runs_of.get(c["id"], ()) for agent in self.of_workflow.get(run, ())
                        for u in self.first(agent)]
        return out

    def reported(self, call: str) -> list:
        """The segments a notice for `call` reports: an Agent call's agent's first segment; the segment a SendMessage
        started (the agent's first one starting at or after it); a Workflow run's agents' first segments."""
        name = self.names.get(call)
        if name == "SendMessage" and call in self.sends:
            return self.first(self.sends[call]["to"], after=self.sends[call]["time"])
        return self.launched([{"id": call, "name": name}])

    def _segment(self, unit: tuple) -> dict:
        return next(s for s in self.agents[unit[2]]["segments"] if s["n"] == unit[3])

    def grows(self, unit: tuple) -> list:
        """What a counted unit brings in: the first segments of the agents it started (nested ones in turn, as
        their own first segments are counted), and, for a main turn, the segments its notices report."""
        if unit[0] == "agent":
            return self.launched(self._segment(unit)["calls"])
        out = self.launched([c for c in self.main["calls"] if c["turn"] == unit[2]])
        for n in self.main["notices"]:
            if n["turn"] == unit[2]:
                out += self.reported(n["call"])
        return out

    def numbers(self, unit: tuple) -> dict:
        """A unit's span, working_ms and requests: a turn's working_ms is Claude Code's time for it (None without a
        turn_duration; always None for a segment); a turn's requests are all the main file's requests in it (an
        inline agent's as the agents'); a segment's are its own, less the main file's copies and forks' copies.
        `unknown`: the unit holds no request at all."""
        if unit[0] == "turn":
            t = self.turns.get(unit[2], {"start": None, "end": None})
            own = [r for r in self.main["requests"] if r["turn"] == unit[2]]
            return {"where": "turn", "session": self.main["session"], "turn": unit[2], "start": t["start"],
                    "end": t["end"], "working_ms": t.get("working_ms"),
                    "requests": {r["id"]: _request(r, "agent" if r["side"] else "main") for r in own},
                    "unknown": not own}
        seg = self._segment(unit)
        return {"where": "agent", "session": self.main["session"], "agent": unit[2], "n": unit[3],
                "start": seg["start"], "end": seg["end"], "working_ms": None,
                "requests": {r["id"]: _request(r, "agent") for r in self.kept[(unit[2], unit[3])]},
                "unknown": not seg["requests"]}


def probe(main: dict, agents: list) -> None:
    """Reads what match_commands reads from one session's summaries, in one pass: its index (Bash windows, calls,
    sends, workflows, agents), then the first turn's and each agent's first segment's growth and numbers, which read
    every call, notice and request of the main file. Raises where a key is missing or of another shape (a cache entry
    from another build), so that `--run` can leave the session out (spec §7)."""
    found = _Session(0, main, agents)
    units = [("turn", 0, t["i"]) for t in main["turns"][:1]]
    units += [("agent", 0, a["agent"], a["segments"][0]["n"]) for a in agents if a["segments"]]
    for unit in units:
        found.grows(unit)
        found.numbers(unit)


def match_commands(commands: list, sessions: list, near=None) -> tuple[list, Counter]:
    """The turns and agent segments that ran a lit run's commands (spec §8, plan Task 13).

    `commands` are pair_commands' dicts; `sessions` is [(main summary, [agent summaries])] for every session read;
    `near(main)` says whether a session may hold a command that has no session id (lit_usage's cwd check; every
    session when None). A command is placed in the Bash call whose window holds its start and, when it finished, its
    end: windows ending at a result beat those ending at a notice, which beat open ones (ending at the file's end);
    then the latest-started call wins. The same call found in several files (a copy) counts once.

    Counted: the main turn or agent segment holding each chosen call; the first segment of every agent started in a
    counted turn or segment, which takes in nested agents and workflow runs' agents; the segment each notice in a
    counted main turn reports. Each once; a request counts once, in the earliest unit that holds it.

    Returns (units, notes): units sorted by start, each {"where": "turn" or "agent", "session", "turn" or "agent"
    and "n", "start", "end", "working_ms": a turn's turn_duration total (None without one, and for a segment),
    "requests": {id: {model, in, cw, cr, out, side}}, "unknown": no request at all,
    "commands": the commands placed in it}; notes counts "commands not placed", "commands more than one Bash call
    could hold" and "Bash calls with no result or notice" (those chosen, ending at their file's end)."""
    notes: Counter = Counter()
    found = [_Session(k, main, agents) for k, (main, agents) in enumerate(sessions)]
    by_id = defaultdict(list)
    for s in found:
        by_id[s.main["session"]].append(s)
    nearby = None                         # the sessions near() accepts, found when a command needs them
    placed: Counter = Counter()
    open_calls = set()
    for cmd in commands:
        if not cmd["session"] and nearby is None:
            nearby = [s for s in found if near is None or near(s.main)]
        here = by_id.get(cmd["session"], []) if cmd["session"] else nearby
        until = cmd["end"] or cmd["start"]
        held = [w for s in here for w in s.windows if cmd["start"] is not None and w["start"] is not None
                and w["end"] is not None and w["start"] <= cmd["start"] and w["end"] >= until]
        if not held:
            notes["commands not placed"] += 1
            continue
        best = min(ENDS[w["ends"]] for w in held)
        latest = max(w["start"] for w in held if ENDS[w["ends"]] == best)
        chosen = next(w for w in held if ENDS[w["ends"]] == best and w["start"] == latest)
        if len({w["call"] for w in held}) > 1:
            notes["commands more than one Bash call could hold"] += 1
        if chosen["ends"] == "open":
            open_calls.add(chosen["call"])
        placed[chosen["unit"]] += 1
    notes["Bash calls with no result or notice"] = len(open_calls)
    units, queue = list(placed), list(placed)
    counted = set(units)
    while queue:
        unit = queue.pop(0)
        for more in found[unit[1]].grows(unit):
            if more not in counted:
                counted.add(more)
                units.append(more)
                queue.append(more)
    out = [{**found[unit[1]].numbers(unit), "commands": placed.get(unit, 0)} for unit in units]
    out.sort(key=lambda u: (u["start"] or "", u["where"] != "turn", u["session"], str(u.get("agent")),
                            u.get("turn", u.get("n"))))
    seen: set = set()
    for u in out:                         # a request in several units (copies) counts in the earliest
        for rid in [rid for rid in u["requests"] if rid in seen]:
            del u["requests"][rid]
        seen.update(u["requests"])
    return out, notes
