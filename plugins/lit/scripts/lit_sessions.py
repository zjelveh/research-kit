"""Claude Code's session files, read for `lit usage` (lit usage spec §3, §4, §7): one main or agent file becomes a
JSON-ready summary of numbers, ids and times. No message text is kept, and nothing is written anywhere.

Lines are read as bytes and prefiltered with plain substring checks; only lines that can matter are parsed. A line
that fails to parse, or a record that lacks a field lit needs (§7), is one bad line and is skipped. A file that
can't be read at all raises: lit_usage lists it as unreadable.

A main file's turns also carry Claude Code's own time for them (§4 "Time"): the durationMs of its `turn_duration`
system records, summed per turn. An AskUserQuestion call carries `answered`, its result's time (None until one comes),
so a load turn's working time can leave the person's answer out."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

FORMAT = 3                  # the summary's schema and the parse rules; bump only when either changes (plan point 13)
UTC = timezone.utc
KEEP = re.compile(rb'"type":\s?"(?:user|assistant)"')
DURATION = b'"turn_duration"'                                  # a system record lit reads (spec §3)
TOKENS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
SYNTHETIC = "<synthetic>"
SKILL_TEXT = "Base directory for this skill"
TOOL_USE_ID = re.compile(r"<tool-use-id>([^<]+)</tool-use-id>")
COMMAND_NAME = re.compile(r"<command-name>\s*([^<]*?)\s*</command-name>")
WORKFLOW_ID = re.compile(r"wf_[A-Za-z0-9_-]+")
AGENT_ID = re.compile(r"agentId\W{1,4}(a[0-9a-f]{6,})")
SLASH = re.compile(r"/[A-Za-z][\w:.-]*(?: [^\n]*)?")             # a built-in typed as plain text: /compact [args]
NEVER_START = ("result", "interrupt", "stdout", "compact", "slash")   # never a turn start, under either rule (§4)
TO_PREVIOUS = ("result", "interrupt")                            # before a marker: the previous turn waited for these
TO_NEW = ("notice", "peer")                                      # before a marker: part of the new turn's wait


class Bad(ValueError):
    """A record that lacks a field lit needs (spec §7)."""


def _time(d: dict) -> str:
    """The record's timestamp, as a UTC ISO string with milliseconds (these sort as times do)."""
    t = d.get("timestamp")
    if not isinstance(t, str):
        raise Bad("timestamp")
    dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="milliseconds")


def _number(v) -> int:
    """A token field: absent or null is 0; a bool or a string makes the record bad."""
    if v is None:
        return 0
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise Bad("token count")
    return int(v)


def _turn_index(d: dict):
    """turnPosition.turnIndex, or None when the record has no turnPosition; an index that isn't an int is bad."""
    tp = d.get("turnPosition")
    if tp is None:
        return None
    if not isinstance(tp, dict):
        raise Bad("turnPosition")
    ti = tp.get("turnIndex")
    if isinstance(ti, bool) or not isinstance(ti, int):
        raise Bad("turnIndex")
    return ti


def _str(v):
    return v if isinstance(v, str) else None


def _text(content) -> str:
    """A user record's text: its string content, or its first text block (empty when it has none)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                return b["text"]
    return ""


def _classify(d: dict, rec: dict, content, text: str) -> str:
    """What a user record is, for turns (spec §4): result, compact, notice, interrupt, stdout, command, skilltext,
    peer, coordinator, meta, slash, prompt or other. `slash` is a record that isn't meta, has no origin, and whose
    whole text is one slash command line: a built-in as Claude Code writes it before a manual compaction, once its
    window shows that shape (_mark_builtins), else a typed prompt."""
    if rec["results"]:
        return "result"
    if d.get("isCompactSummary") is True:
        return "compact"
    t = text.lstrip()
    if t.startswith("<task-notification>"):
        return "notice"
    if t.startswith("[Request interrupted"):
        return "interrupt"
    if t.startswith("<local-command-stdout>"):
        return "stdout"
    if not rec["meta"] and t.startswith("<command-") and rec["command"]:
        return "command"
    if rec["meta"]:
        if t.startswith(SKILL_TEXT):
            return "skilltext"
        return rec["origin"] if rec["origin"] in ("peer", "coordinator") else "meta"
    if rec["origin"] is None and SLASH.fullmatch(text.strip()):
        return "slash"
    if isinstance(content, (str, list)) and not t.startswith("<"):
        return "prompt"                     # a typed prompt, known by its content (the fallback's test)
    return "other"


def _result_text(content) -> str:
    """A tool result's text: a string, or its text blocks joined."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _user_facts(d: dict, rec: dict) -> None:
    msg = d.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    origin = d.get("origin")
    rec["origin"] = _str(origin.get("kind")) if isinstance(origin, dict) else None
    blocks = content if isinstance(content, list) else []
    rec["results"] = [(b["tool_use_id"], b.get("is_error") is True, b.get("content")) for b in blocks
                      if isinstance(b, dict) and b.get("type") == "tool_result"
                      and isinstance(b.get("tool_use_id"), str)]
    text = _text(content)
    found = COMMAND_NAME.search(text) if text.lstrip().startswith("<command-") else None
    rec["command"] = found.group(1) if found and found.group(1) else None
    rec["cls"] = _classify(d, rec, content, text)
    rec["slash"] = text.strip().split(" ", 1)[0] if rec["cls"] == "slash" else None
    found = TOOL_USE_ID.search(text) if rec["cls"] == "notice" else None
    rec["notice"] = found.group(1).strip() if found else None
    rec["attachment"] = False
    tur = d.get("toolUseResult")
    rec["agent_id"] = _str(tur.get("agentId")) if isinstance(tur, dict) else None


def _attachment(d: dict, seq: int) -> dict | None:
    """A notice queued while Claude was busy (a queued_command attachment), or None for any other attachment."""
    a = d.get("attachment")
    if not (isinstance(a, dict) and a.get("type") == "queued_command" and a.get("commandMode") == "task-notification"):
        return None
    found = TOOL_USE_ID.search(_text(a.get("prompt")))
    return {"type": "attachment", "seq": seq, "time": _time(d), "uuid": _str(d.get("uuid")),
            "cwd": _str(d.get("cwd")), "side": d.get("isSidechain") is True, "meta": False, "index": None,
            "origin": None, "results": [], "command": None, "cls": "notice", "agent_id": None,
            "notice": found.group(1).strip() if found else None, "attachment": True}


def _duration(d: dict, seq: int) -> dict | None:
    """Claude Code's time for the turn that just ended (a system record whose subtype is turn_duration), or None for
    any other system record. A durationMs that isn't a non-negative number (a bool isn't one) makes the record bad."""
    if d.get("subtype") != "turn_duration":
        return None
    ms = d.get("durationMs")
    if isinstance(ms, bool) or not isinstance(ms, (int, float)) or not math.isfinite(ms) or ms < 0:
        raise Bad("durationMs")
    return {"type": "duration", "seq": seq, "ms": int(ms), "cwd": _str(d.get("cwd"))}


def _record(d: dict, seq: int) -> dict:
    """The facts lit reads from one user or assistant record, all checked before any state changes."""
    rec = {"type": d["type"], "seq": seq, "time": _time(d), "uuid": _str(d.get("uuid")),
           "cwd": _str(d.get("cwd")), "side": d.get("isSidechain") is True, "meta": d.get("isMeta") is True,
           "index": _turn_index(d), "request": None}
    if rec["type"] == "user":
        _user_facts(d, rec)
    else:
        msg = d.get("message")
        if not isinstance(msg, dict):
            raise Bad("message")
        rec["msg"] = _str(msg.get("id"))
        rec["attr_skill"] = _str(d.get("attributionSkill"))
        rec["attr_plugin"] = _str(d.get("attributionPlugin"))
        rec["tools"] = []
        for b in msg.get("content") if isinstance(msg.get("content"), list) else []:
            if (isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("id"), str)
                    and isinstance(b.get("name"), str)):
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                rec["tools"].append({"id": b["id"], "name": b["name"],
                                     "skill": _str(inp.get("skill")) if b["name"] == "Skill" else None,
                                     "to": _str(inp.get("to")) if b["name"] == "SendMessage" else None})
        model = _str(msg.get("model"))
        usage = msg.get("usage")
        if model != SYNTHETIC and d.get("isApiErrorMessage") is not True and usage is not None:
            if not isinstance(usage, dict) or not isinstance(msg.get("id"), str):
                raise Bad("request")
            rec["request"] = {"id": msg["id"], "model": model,
                              **dict(zip(("in", "cw", "cr", "out"), (_number(usage.get(k)) for k in TOKENS)))}
    return rec


def _lines(path: Path, agent: bool):
    """(seq, record dict) for each line that passes the prefilter and parses; (seq, None) for a bad line."""
    with open(path, "rb") as f:
        for seq, line in enumerate(f, 1):
            if not (KEEP.search(line) or b"queued_command" in line or DURATION in line
                    or (agent and b"fork-context-ref" in line)):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                yield seq, None
                continue
            yield seq, d if isinstance(d, dict) else None


def _work(turn: dict, ms: int) -> None:
    """Adds Claude Code's time for a turn (a turn_duration record's) to the turn's working_ms."""
    turn["working_ms"] = (turn["working_ms"] or 0) + ms


def _touch(item: dict, time: str) -> None:
    """Widens a turn's or a segment's span to take in `time` (timestamps aren't always in file order)."""
    if item["start"] is None or time < item["start"]:
        item["start"] = time
    if item["end"] is None or time > item["end"]:
        item["end"] = time


def _mark_builtins(window: list, markers: bool) -> None:
    """Flags built-in commands (/compact, /model) in a window: a command typed as plain text (`slash`) that the window
    later follows with that command's <command-name> record or a compaction summary, the shape of a typed /compact
    (spec §3), while a slash record without either becomes a typed prompt (an older file's "/tmp is full ..."); a
    command record without turnPosition that is followed by its output; or, once the file has turn markers, one that
    isn't a person's (plugin commands carry turnPosition and origin human there, spec §3). A built-in loads nothing,
    starts no turn, is in no span and makes no turn a person's."""
    for k, e in enumerate(window):
        markers = markers or e["index"] is not None
        shaped = any(w["cls"] == "compact" or (w["cls"] == "command" and w["command"] == e.get("slash"))
                     for w in window[k + 1:])
        if e["cls"] == "slash" and not shaped:
            e["cls"] = "prompt"
        e["builtin"] = e["cls"] == "slash" or (
            e["cls"] == "command" and e["index"] is None
            and (any(w["cls"] == "stdout" for w in window[k + 1:]) or (markers and e["origin"] != "human")))


def _eligible(e: dict) -> bool:
    """Under the marker rule, a record with a new turnIndex starts a turn when it's this (spec §4)."""
    return e["cls"] not in NEVER_START and (not e["meta"] or e["origin"] in ("peer", "task-notification"))


def _fallback_marker(e: dict) -> bool:
    """The fallback rule's turn starts (spec §4): a typed prompt or command, a notice, or a meta peer message."""
    if e["attachment"] or e["builtin"]:
        return False
    return e["cls"] in ("prompt", "command", "notice", "peer")


class _Reader:
    """What main and agent files share: the record loop, requests, tool calls and their results, notices and Bash
    windows. Lists go to `self.sink` (the summary for a main file, the current segment for an agent's)."""

    TYPES = ("user", "assistant", "attachment")

    def __init__(self):
        self.bad = self.records = 0
        self.last = None
        self.by_id: dict[str, dict] = {}       # message id -> its request, file-wide
        self.calls: dict[str, dict] = {}       # call id -> its call, file-wide (a result can come in a later segment)
        self.bash: dict[str, dict] = {}        # call id -> its Bash window
        self.sink: dict = {}

    def line(self, seq: int, d: dict | None) -> None:
        if d is None:
            self.bad += 1
            return
        kind = d.get("type")
        if kind not in self.TYPES:
            return
        try:
            if kind == "fork-context-ref":
                rec = {"type": kind, "seq": seq}
            elif kind == "system":
                rec = _duration(d, seq)
            else:
                rec = _record(d, seq) if kind != "attachment" else _attachment(d, seq)
        except Exception:
            self.bad += 1
            return
        if rec is None:
            return
        try:
            self._apply(rec)
        except Exception:                     # a record this code can't place: one bad line, as spec §7 says
            self.bad += 1
            return
        if kind in ("user", "assistant"):
            self.records += 1
            if self.last is None or rec["time"] > self.last:
                self.last = rec["time"]

    def _apply(self, rec: dict) -> None:
        raise NotImplementedError

    def _request(self, rec: dict, **fields) -> None:
        req = rec["request"]
        known = self.by_id.get(req["id"])
        if known is None:
            self.by_id[req["id"]] = entry = {**req, **fields}
            self.sink["requests"].append(entry)
        else:                                   # a later block of the same response: its usage is the latest
            known.update({k: req[k] for k in ("in", "cw", "cr", "out")})

    def _tool_uses(self, rec: dict, **fields) -> None:
        """An assistant record's tool calls, SendMessage targets and Bash windows."""
        for t in rec["tools"]:
            if t["id"] in self.calls:
                continue
            call = {"id": t["id"], "name": t["name"], **fields, "time": rec["time"], "error": False,
                    "_sink": self.sink}       # its result's workflow ids and agent id go beside it
            if t["name"] == "AskUserQuestion":
                call["answered"] = None       # its result's time: the person's answer
            self.calls[t["id"]] = call
            self.sink["calls"].append(call)
            if t["name"] == "SendMessage" and t["to"]:
                self.sink["sends"].append({"call": t["id"], "to": t["to"], "time": rec["time"],
                                           **{k: v for k, v in fields.items() if k == "turn"}})
            elif t["name"] == "Bash":
                window = {"call": t["id"], "start": rec["time"], "result": None, "notice": None,
                          **{k: v for k, v in fields.items() if k == "turn"}}
                self.bash[t["id"]] = window
                self.sink["bash"].append(window)

    def _arrived(self, rec: dict) -> None:
        """A user record's tool results, and a notice's time on the Bash window it names, as they arrive. A
        Workflow's run ids and an Agent call's agent id go to the segment that holds the call."""
        for call_id, error, content in rec["results"]:
            call = self.calls.get(call_id)
            if call is None or call.get("_result"):
                continue
            call["_result"] = True
            call["error"] = error
            if call["name"] == "AskUserQuestion":
                call["answered"] = rec["time"]
            elif call["name"] == "Bash":
                self.bash[call_id]["result"] = rec["time"]
            elif call["name"] == "Workflow":
                runs = list(dict.fromkeys(WORKFLOW_ID.findall(_result_text(content))))
                if runs:
                    call["_sink"]["workflows"].append({"call": call_id, "runs": runs})
            elif call["name"] == "Agent":
                agent = rec["agent_id"] if len(rec["results"]) == 1 else None
                if not agent:
                    found = AGENT_ID.search(_result_text(content))   # the first only: a report can quote others
                    agent = found.group(1) if found else None
                if agent:
                    call["_sink"]["agent_results"][agent] = call_id
        if rec["cls"] == "notice" and rec["notice"] in self.bash and self.bash[rec["notice"]]["notice"] is None:
            self.bash[rec["notice"]]["notice"] = rec["time"]

    @staticmethod
    def _clean(items: list) -> list:
        return [{k: v for k, v in x.items() if not k.startswith("_")} for x in items]


class _Main(_Reader):
    """One main session file, read in order. User records (and queued notices) collect in a window until the next
    main assistant record, or the end of the file; the window is then resolved into the turn it opens, if any. A
    turn_duration record goes to the turn open when it's read, in file order: read while a window is waiting, it's
    placed with the window, by the window records before it."""

    TYPES = ("user", "assistant", "attachment", "system")

    def __init__(self, session: str):
        super().__init__()
        self.session = session
        self.sink = {"requests": [], "calls": [], "sends": [], "workflows": [], "agent_results": {},
                     "notices": [], "bash": []}
        self.turns: list[dict] = []
        self.cur: dict | None = None          # the turn records go to now
        self.window: list[dict] = []          # user records and queued notices since the last assistant record
        self.durations: list[tuple] = []      # (window records before it, turn_duration) read while a window waits
        self.last_index = None                # the last-seen turnIndex
        self.markers = False                  # whether a record with turnPosition has been seen
        self.count = 0                        # the next turn's number
        self.loads: list[dict] = []           # skill loads, and typed commands that may be loads
        self.open_typed: list[dict] = []      # typed commands of the current turn, collecting evidence
        self.awaiting: list[dict] = []        # loads waiting for the next assistant record's attributionPlugin
        self.tally: dict[tuple, int] = {}     # (turn, attributionSkill) -> assistant records

    def _apply(self, rec: dict) -> None:
        if rec["type"] == "duration":
            if self.window:
                self.durations.append((len(self.window), rec))
            else:
                _work(self._current(rec), rec["ms"])
            return
        if rec["type"] != "assistant":
            if not rec["side"]:               # inline agents' records never join a batch
                self._arrived(rec)
                self.window.append(rec)
            return
        if rec["side"]:                       # an inline agent's: its request goes to the current turn
            if rec["request"]:
                self._request(rec, turn=self._current(rec)["i"], seq=rec["seq"], side=True)
            return
        self._resolve()
        turn = self._current(rec)
        _touch(turn, rec["time"])
        if rec["request"]:
            self._request(rec, turn=turn["i"], seq=rec["seq"], side=False)
        for load in [x for x in self.awaiting if x["_msg"] != rec["msg"]]:
            load["_next_plugin"] = rec["attr_plugin"]
            self.awaiting.remove(load)
        if rec["attr_skill"]:
            for c in self.open_typed:
                c["_evidence"] = True
            key = (turn["i"], rec["attr_skill"])
            self.tally[key] = self.tally.get(key, 0) + 1
        self._tool_uses(rec, turn=turn["i"], seq=rec["seq"])
        for t in rec["tools"]:
            if t["name"] == "Skill" and t["skill"]:
                load = {"uuid": rec["uuid"], "alt": t["id"], "skill": t["skill"], "turn": turn["i"],
                        "seq": rec["seq"], "time": rec["time"], "how": "tool", "cwd": rec["cwd"],
                        "_msg": rec["msg"], "_next_plugin": None}
                self.loads.append(load)
                self.awaiting.append(load)

    # -- turns ------------------------------------------------------------------------------------------------------
    def _turn(self, i: int, first: dict) -> dict:
        turn = {"i": i, "kind": "other", "start": None, "end": None, "first_seq": first["seq"], "cwd": first["cwd"],
                "notices": [], "compactions": 0, "working_ms": None}
        self.turns.append(turn)
        return turn

    def _current(self, first: dict) -> dict:
        """The turn records go to now; before the first turn, turn -1 (kind other), made when its first record
        (`first`) needs it."""
        if self.cur is None:
            self.cur = self._turn(-1, first)
        return self.cur

    def _starts(self, window: list) -> list:
        """Where in the window turns start, as (position, how): the marker rule, the fallback (one turn per
        window), and the hybrid rule for a fallback marker without turnPosition in a window with no marker (a
        prompt or command only with origin human)."""
        starts, hybrid, allow = [], [], False
        for k, e in enumerate(window):
            idx = e["index"]
            if idx is not None:
                self.markers = True
                if e["cls"] == "compact":
                    continue                  # a compaction summary never changes the last-seen index
                if allow:                     # a new index after a typed command stays in the command's turn
                    self.last_index = idx
                    continue
                if idx != self.last_index and _eligible(e):
                    self.last_index = idx
                    starts.append((k, "marker"))
                    allow = e["cls"] == "command"
                continue
            if not _fallback_marker(e):
                continue
            if self.markers:
                if e["cls"] not in ("prompt", "command") or e["origin"] == "human":
                    hybrid.append(k)
            elif not starts:
                starts.append((k, "fallback"))
                allow = e["cls"] == "command"
        if not starts and hybrid:
            starts.append((hybrid[0], "hybrid"))
        return starts

    def _resolve(self) -> None:
        window, self.window = self.window, []
        durations, self.durations = self.durations, []
        if not window:
            return
        _mark_builtins(window, self.markers)
        starts = self._starts(window)
        if not starts:                        # no turn opens: the window joins the current turn
            turn = self._current(window[0])
            for e in window:
                self._join(turn, e)
                self._placed(e, turn, batch=False)
            for _, d in durations:
                _work(turn, d["ms"])
            return
        self._finish_typed()                  # a new turn: earlier typed commands have all their evidence
        pre = window[:starts[0][0]]
        waited = [e for e in pre if e["cls"] in TO_PREVIOUS]
        if waited:
            self._current(waited[0])          # the previous turn waited for these
        for d in [d for before, d in durations if before <= starts[0][0]]:
            _work(self._current(d), d["ms"])  # read before the window's first turn opened: the previous turn's
        prev = self.cur
        for n, (k, how) in enumerate(starts):
            stop = starts[n + 1][0] if n + 1 < len(starts) else len(window)
            own = window[k:stop]
            batch = (pre if n == 0 else []) + own
            opener = next((e for e in batch if e["cwd"]), own[0])
            turn = self._turn(self.count, {"seq": own[0]["seq"], "cwd": opener["cwd"]})
            self.count += 1
            if n > 0:
                self._finish_typed()
            if n == 0:
                notice = next((e for e in pre if e["cls"] == "notice"), None)
                if notice is not None:
                    turn["first_seq"] = notice["seq"]
                for e in pre:                 # before the marker: kind and notices, and spans by kind
                    if e["cls"] in TO_PREVIOUS:
                        _touch(prev, e["time"])
                    elif e["cls"] in TO_NEW and not (e["attachment"] or e["builtin"]):
                        _touch(turn, e["time"])
                    if e["cls"] == "compact":     # counted, but its time is in no span (a /compact between turns)
                        turn["compactions"] += 1
                    self._placed(e, turn, batch=True)
            for e in own:
                self._join(turn, e)
                self._placed(e, turn, batch=True)
            for before, d in durations:       # read after this turn's marker and before the next one's
                if k < before <= stop:
                    _work(turn, d["ms"])
            turn["kind"] = self._kind(batch, how)
            for e in batch:
                if e["cls"] == "notice" and e["notice"] and e["notice"] not in turn["notices"]:
                    turn["notices"].append(e["notice"])
            self.cur = turn

    @staticmethod
    def _join(turn: dict, e: dict) -> None:
        if not (e["attachment"] or e["builtin"] or e["cls"] == "stdout"):
            _touch(turn, e["time"])
        if e["cls"] == "compact":
            turn["compactions"] += 1

    @staticmethod
    def _kind(batch: list, how: str) -> str:
        """person: a record with origin human, or (in a file without turn markers yet) a typed prompt or command;
        notice: otherwise any notice; other: anything else (spec §4)."""
        people = [e for e in batch if not e["builtin"]]
        if any(e["origin"] == "human" for e in people) or (
                how == "fallback" and any(e["cls"] in ("prompt", "command") for e in people)):
            return "person"
        if any(e["cls"] == "notice" for e in batch):
            return "notice"
        return "other"

    # -- what a placed user record adds ------------------------------------------------------------------------------
    def _placed(self, e: dict, turn: dict, batch: bool) -> None:
        """A window's record, once its turn is known: its notice, and a typed command's load and evidence."""
        if e["cls"] == "notice" and e["notice"]:
            self.sink["notices"].append({"call": e["notice"], "time": e["time"], "turn": turn["i"], "batch": batch,
                                         "attachment": e["attachment"]})
        elif e["cls"] == "command" and not e["builtin"]:
            cand = {"uuid": e["uuid"], "skill": e["command"], "turn": turn["i"], "seq": e["seq"], "time": e["time"],
                    "how": "typed", "cwd": e["cwd"], "_msg": None, "_next_plugin": None, "_evidence": False}
            self.loads.append(cand)
            self.open_typed.append(cand)
            self.awaiting.append(cand)
        elif e["cls"] == "skilltext":
            for c in self.open_typed:
                if c["turn"] == turn["i"] and c["seq"] < e["seq"]:
                    c["_evidence"] = True

    def _finish_typed(self) -> None:
        """Typed commands whose turn has ended: a load when they had a marker (skill text or attributionSkill) or,
        failing both, a plugin prefix (spec §4 "Start")."""
        for c in self.open_typed:
            c["_is_load"] = c["_evidence"] or ":" in c["skill"].lstrip("/")
        self.open_typed = []

    def _loads(self) -> list:
        out = []
        for load in self.loads:
            if load["how"] == "typed" and not load.get("_is_load"):
                continue
            name = load["skill"].lstrip("/")
            from_attr = ":" not in name and bool(load["_next_plugin"])
            if from_attr:
                name = f"{load['_next_plugin']}:{name}"
            alt = load.get("alt") or f"typed:{name}@{load['time']}"
            out.append({"uuid": load["uuid"], "alt": alt, "skill": name, "plugin_from_attr": from_attr,
                        "turn": load["turn"], "seq": load["seq"], "time": load["time"], "how": load["how"],
                        "cwd": load["cwd"]})
        return out

    def summary(self) -> dict:
        self._resolve()
        self._finish_typed()
        attribution = [{"turn": t, "skill": skill, "count": n} for (t, skill), n in self.tally.items()]
        return {"kind": "main", "format": FORMAT, "session": self.session, "bad_lines": self.bad,
                "records": self.records, "turns": self.turns, "loads": self._loads(),
                "requests": self.sink["requests"], "calls": self._clean(self.sink["calls"]),
                "sends": self.sink["sends"], "workflows": self.sink["workflows"],
                "agent_results": self.sink["agent_results"], "notices": self.sink["notices"],
                "bash": self.sink["bash"], "last": self.last, "attribution": attribution}


class _Agent(_Reader):
    """One agent's file, in segments: a segment starts at the first record and at each SendMessage continuation (a
    meta user record with origin coordinator). An assistant record right after a fork-context-ref record is the
    parent's response, copied: marked fork_copy, left out of the span, and its tool calls aren't the agent's."""

    TYPES = ("user", "assistant", "attachment", "fork-context-ref")

    def __init__(self):
        super().__init__()
        self.segments: list[dict] = []
        self.fork_seq = None                  # the line right after a fork-context-ref record
        self.fork_msgs: set[str] = set()      # message ids of fork copies (a copy can span several records)

    def _segment(self) -> None:
        self.sink = {"n": len(self.segments), "start": None, "end": None, "requests": [], "calls": [], "sends": [],
                     "bash": [], "notices": [], "workflows": [], "agent_results": {}}
        self.segments.append(self.sink)

    def _apply(self, rec: dict) -> None:
        if rec["type"] == "fork-context-ref":
            self.fork_seq = rec["seq"] + 1
            return
        continuation = rec["type"] == "user" and rec["meta"] and rec["origin"] == "coordinator"
        if not self.segments or (continuation and self.sink["_used"]):
            self._segment()
        seg = self.sink
        seg["_used"] = True
        if rec["type"] == "assistant":
            if rec["seq"] == self.fork_seq and rec["msg"]:
                self.fork_msgs.add(rec["msg"])
            fork = rec["seq"] == self.fork_seq or rec["msg"] in self.fork_msgs
            if rec["request"]:
                self._request(rec, fork_copy=fork)
            if not fork:
                _touch(seg, rec["time"])
                self._tool_uses(rec)
            return
        self._arrived(rec)
        if rec["cls"] == "notice" and rec["notice"]:
            seg["notices"].append({"call": rec["notice"], "time": rec["time"], "attachment": rec["attachment"]})
        if not rec["attachment"]:
            _touch(seg, rec["time"])

    def segments_out(self) -> list:
        out = []
        for seg in self.segments:
            seg = {k: v for k, v in seg.items() if not k.startswith("_")}
            seg["calls"] = self._clean(seg["calls"])
            out.append(seg)
        return out


def _meta(path: Path) -> dict | None:
    """An agent's meta.json, or None when it's missing or isn't a JSON object."""
    try:
        meta = json.loads(path.with_name(path.stem + ".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def parse_agent(path) -> dict:
    """An agent file's summary (plan "Data shapes"): `<session>/subagents/agent-<id>.jsonl`, or
    `<session>/subagents/workflows/<run id>/agent-<id>.jsonl` for a workflow's agent. Raises when the file can't be
    read."""
    path = Path(path)
    workflow = None
    if path.parent.parent.name == "workflows":
        workflow = path.parent.name
        session = path.parent.parent.parent.parent.name
    else:
        session = path.parent.parent.name
    meta = _meta(path)
    a = _Agent()
    for seq, d in _lines(path, agent=True):
        a.line(seq, d)
    agent = path.stem[len("agent-"):] if path.stem.startswith("agent-") else path.stem
    return {"kind": "agent", "format": FORMAT, "agent": agent, "session": session,
            "tool_use_id": _str(meta.get("toolUseId")) if meta else None,
            "parent": _str(meta.get("parentAgentId")) if meta else None, "workflow": workflow,
            "meta": meta is not None, "bad_lines": a.bad, "records": a.records, "last": a.last,
            "segments": a.segments_out()}


def parse_main(path) -> dict:
    """A main session file's summary (plan "Data shapes"). Raises when the file can't be read."""
    path = Path(path)
    m = _Main(path.stem)
    for seq, d in _lines(path, agent=False):
        m.line(seq, d)
    return m.summary()
