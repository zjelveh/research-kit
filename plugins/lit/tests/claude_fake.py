"""Invented Claude Code session files for lit usage's tests (lit usage spec §3, §10): a main session file and its
agents' files, written record by record on one shared clock, in the shapes spec §3 pins ("Already pinned"). Lines
are compact JSON, as real files are. Every path, id and text here is invented.

    s = FakeSession(tmp_path)              # <tmp_path>/-work-town-study/s-0001.jsonl
    s.typed("/kit:review"); s.reply()
    ag = s.agent("a1b2c3d4e5")             # an Agent call and its result; ag.call is the call's id
    ag.reply(); s.notice(ag.call); s.reply()
    s.duration(4000)                       # Claude Code's turn_duration for the turn just ended
    s.write()

Every record method takes `dt=` (seconds the clock moves before the record; default 1) and returns the id it made:
a record's uuid, a reply's message id, a tool call's id. `agent()` and `workflow_agent()` return the FakeAgent.

Ids (uuids, message ids, tool_use ids and request ids) are numbered within the session and carry its id, so two
sessions never share one, as real ids don't: `u-s-0001-3`, `msg_s-0001_0002`, `toolu_s-0001_0001`. A test that
needs another session's ids, to rebuild a copy of it, passes `ids=` that session's id."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

UTC = timezone.utc
START = datetime(2026, 12, 1, 9, tzinfo=UTC)
VERSION = "2.1.330"
SKILL_TEXT = "Base directory for this skill: /x\n\n# Review"


def folder_name(project: str) -> str:
    """Claude Code's folder name for a project path, as the fixtures write it."""
    return re.sub(r"[^A-Za-z0-9]", "-", project)


def stamp(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def notice_text(call: str | None) -> str:
    lines = ["<task-notification>", "<task-id>t1</task-id>"]
    if call:
        lines.append(f"<tool-use-id>{call}</tool-use-id>")
    return "\n".join(lines + ["<status>completed</status>", "</task-notification>"])


class _Shared:
    """What a session and its agents share: the clock, the counters behind ids, the session id the ids carry, and
    the agents made."""

    FORMS = {"u": "u-{ids}-{n}", "msg": "msg_{ids}_{n:04d}", "call": "toolu_{ids}_{n:04d}", "req": "req_{ids}_{n:04d}"}

    def __init__(self, start: datetime, ids: str):
        self.now = start
        self.ids = ids
        self.counts = dict.fromkeys(self.FORMS, 0)
        self.agents: dict[str, FakeAgent] = {}

    def next(self, kind: str) -> str:
        """The next id of a kind: u (a record's uuid), msg (a message id), call (a tool_use id) or req (a request
        id)."""
        self.counts[kind] += 1
        return self.FORMS[kind].format(ids=self.ids, n=self.counts[kind])


class _Writer:
    """Records of one file. FakeSession writes the main file, FakeAgent an agent's."""

    sidechain = False
    agent_id: str | None = None

    def __init__(self, shared: _Shared, session: str, project: str):
        self.shared, self.session, self.project = shared, session, project
        self.lines: list[str] = []
        self.last_uuid = None
        self.turn_index, self.prompt_index = -1, -1
        self.attribution = None            # (skill, plugin) carried by later assistant records in the turn
        self.texts: dict[str, str] = {}    # call id -> the text its result gives
        self.extras: dict[str, dict] = {}  # call id -> extra fields of its result record (toolUseResult)

    # -- plumbing -------------------------------------------------------------------------------------------------
    def _emit(self, rec: dict, spaced: bool = False) -> None:
        self.lines.append(json.dumps(rec, ensure_ascii=False) if spaced
                          else json.dumps(rec, ensure_ascii=False, separators=(",", ":")))

    def _base(self, type_: str, dt: float = 1, sidechain: bool | None = None) -> dict:
        self.shared.now += timedelta(seconds=dt)
        uid = self.shared.next("u")
        rec = {"parentUuid": self.last_uuid, "isSidechain": self.sidechain if sidechain is None else sidechain,
               "userType": "external", "cwd": self.project, "sessionId": self.session, "version": VERSION,
               "entrypoint": "cli"}
        if self.agent_id:
            rec["agentId"] = self.agent_id
        rec.update({"type": type_, "uuid": uid, "timestamp": stamp(self.shared.now)})
        self.last_uuid = uid
        return rec

    def _position(self, new: bool, prompt: bool = False) -> dict:
        if new:
            self.turn_index += 1
            if prompt:
                self.prompt_index += 1
        return {"promptIndex": max(self.prompt_index, 0), "turnIndex": max(self.turn_index, 0)}

    def _user(self, content, dt: float = 1, sidechain: bool | None = None, **fields) -> dict:
        rec = self._base("user", dt, sidechain)
        rec["message"] = {"role": "user", "content": content}
        rec.update(fields)
        return rec

    # -- records --------------------------------------------------------------------------------------------------
    def human(self, text: str = "please go", turn: bool = True, origin: bool = True, dt: float = 1) -> str:
        rec = self._user(text, dt)
        if origin:
            rec["origin"] = {"kind": "human"}
        if turn:
            rec["turnPosition"] = self._position(True, prompt=True)
        self.attribution = None
        self._emit(rec)
        return rec["uuid"]

    def typed(self, name: str = "/kit:review", skill_text: bool = True, attribution: bool = True,
              turn: bool = True, plugin: str | None = None, dt: float = 1) -> str:
        """A typed command. `plugin` sets attributionPlugin for a name without a prefix."""
        bare = name.lstrip("/")
        rec = self._user(f"<command-message>{bare}</command-message>\n<command-name>{name}</command-name>\n"
                         f"<command-args></command-args>", dt, origin={"kind": "human"})
        if turn:
            rec["turnPosition"] = self._position(True, prompt=True)
        self._emit(rec)
        if skill_text:
            self._emit(self._user([{"type": "text", "text": SKILL_TEXT}], dt, isMeta=True))
        prefix = plugin or (bare.split(":", 1)[0] if ":" in bare else None)
        self.attribution = (bare, prefix) if attribution else None
        return rec["uuid"]

    def builtin(self, name: str = "/compact", stdout: bool = False, raw: bool = False, dt: float = 1) -> str:
        """A built-in command: its <command-name> record (no origin, no turnPosition), then its stdout when
        `stdout`. `raw` writes what Claude Code writes for a manual compaction, five records: the typed text as a
        plain-string user record (not meta, no origin, no turnPosition), the compaction summary (a new turnIndex),
        a caveat meta record, the command record and its stdout. Only the first record moves the clock by `dt`.
        Returns the first record's uuid."""
        bare = name.lstrip("/")
        first = None
        if raw:
            typed = self._user(name, dt)
            self._emit(typed)
            first, dt, stdout = typed["uuid"], 1, True
            self.compact(new_turn=True)
            self._emit(self._user("<local-command-caveat>Caveat: the messages below came from local commands."
                                  "</local-command-caveat>", 1, isMeta=True))
        rec = self._user(f"<command-name>{name}</command-name>\n<command-message>{bare}</command-message>\n"
                         f"<command-args></command-args>", dt)
        self._emit(rec)
        if stdout:
            self._emit(self._user("<local-command-stdout>Done.</local-command-stdout>", 1 if raw else dt))
        return first or rec["uuid"]

    def reply(self, out: int = 10, inp: int = 1, cw: int = 100, cr: int = 1000, model: str = "claude-opus-5-5",
              blocks: int = 1, tools=(), msg: str | None = None, synthetic: bool = False, api_error: bool = False,
              side: bool = False, dt: float = 1) -> str:
        """One response: max(blocks, len(tools)) assistant records sharing a message id; the last len(tools) of
        them carry the tool_use blocks. Earlier records carry out // 2 output tokens, the last one `out`."""
        mid = msg or self.shared.next("msg")
        rid = self.shared.next("req")
        n = max(blocks, len(tools), 1)
        content = [{"type": "text", "text": "Working on it."}] * (n - len(tools)) + list(tools)
        for k, block in enumerate(content):
            usage = {"input_tokens": inp, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr,
                     "output_tokens": out if k == n - 1 else out // 2, "service_tier": "standard",
                     "cache_creation": {"ephemeral_1h_input_tokens": cw, "ephemeral_5m_input_tokens": 0},
                     "server_tool_use": {"web_search_requests": 0}}
            rec = self._base("assistant", dt, sidechain=True if side else None)
            rec["requestId"] = rid
            rec["message"] = {"id": mid, "type": "message", "role": "assistant",
                              "model": "<synthetic>" if synthetic else model, "content": [block],
                              "stop_reason": None, "usage": usage}
            if api_error:
                rec["isApiErrorMessage"] = True
            if self.attribution and not side:
                rec["attributionSkill"] = self.attribution[0]
                if self.attribution[1]:
                    rec["attributionPlugin"] = self.attribution[1]
            self._emit(rec)
        return mid

    def _call(self, name: str, input_: dict, text: str, result: bool = True, error: bool = False,
              dt: float = 1, extra: dict | None = None, **reply) -> str:
        cid = self.shared.next("call")
        self.reply(tools=[{"type": "tool_use", "id": cid, "name": name, "input": input_}], dt=dt, **reply)
        self.texts[cid] = text
        if extra:
            self.extras[cid] = extra
        if result:
            self.result(cid, error=error)
        return cid

    def result(self, call: str, error: bool = False, dt: float = 1, as_blocks: bool = False,
               text: str | None = None) -> str:
        """A call's tool result (the call methods write it unless result=False; call this to delay one)."""
        text = self.texts.get(call, "ok") if text is None else text
        content = [{"type": "text", "text": text}] if as_blocks else text
        rec = self._user([{"type": "tool_result", "tool_use_id": call, "content": content, "is_error": error}],
                         dt, **self.extras.get(call, {}))
        self._emit(rec)
        return rec["uuid"]

    def skill(self, skill: str = "kit:review", **kw) -> str:
        cid = self._call("Skill", {"skill": skill}, f"Launching skill: {skill}", **kw)
        bare = skill.lstrip("/")
        self.attribution = (bare, bare.split(":", 1)[0] if ":" in bare else None)
        return cid

    def agent(self, agent: str = "a1b2c3d4e5", background: bool = True, tool_use_id: bool = True,
              meta: bool = True, result: bool = True, dt: float = 1, **reply) -> "FakeAgent":
        """An Agent call, the agent's first record, and the call's result. The agent's meta names the call unless
        tool_use_id=False (older agents, whose result then carries the id only in its text)."""
        cid = self.shared.next("call")
        self.reply(tools=[{"type": "tool_use", "id": cid, "name": "Agent",
                           "input": {"description": "a task", "prompt": "Do the task.",
                                     "subagent_type": "general-purpose", "run_in_background": background}}],
                   dt=dt, **reply)
        ag = FakeAgent(self.shared, self.session, self.project, agent, call=cid, tool_use_id=tool_use_id,
                       parent=self.agent_id, meta=meta)
        self.texts[cid] = (f"Async agent launched. agentId: {agent}" if background
                           else f"Done.\nagentId: {agent} (use SendMessage to continue this agent)")
        if tool_use_id:
            self.extras[cid] = {"toolUseResult": {"status": "async_launched" if background else "completed",
                                                  "agentId": agent}}
        if result:
            self.result(cid)
        return ag

    def bash(self, background: bool = False, **kw) -> str:
        return self._call("Bash", {"command": "lit status run", "description": "a command",
                                   "run_in_background": background},
                          "Command running in background with ID: b1" if background else "done", **kw)

    def send(self, to: str = "a1b2c3d4e5", **kw) -> str:
        return self._call("SendMessage", {"to": to, "message": "Carry on."}, "Message sent.", **kw)

    def workflow(self, run: str = "wf_ab12-cd3", as_blocks: bool = False, result: bool = True, **kw) -> str:
        cid = self._call("Workflow", {"script": "steps"}, f"Workflow started. runId: {run}", result=False, **kw)
        if result:
            self.result(cid, as_blocks=as_blocks)
        return cid

    def notice(self, call: str | None, attachment: bool = False, turn: bool = True, origin: bool = True,
               dt: float = 1) -> str:
        text = notice_text(call)
        if attachment:
            rec = self._base("attachment", dt)
            rec["attachment"] = {"type": "queued_command", "commandMode": "task-notification", "prompt": text}
        else:
            rec = self._user(text, dt)
            if origin:
                rec["origin"] = {"kind": "task-notification"}
            if turn:
                rec["turnPosition"] = self._position(True)
            self.attribution = None
        self._emit(rec)
        return rec["uuid"]

    def peer(self, turn: bool = True, dt: float = 1) -> str:
        rec = self._user('<cross-session-message from="x">hi</cross-session-message>', dt, isMeta=True,
                         origin={"kind": "peer"})
        if turn:
            rec["turnPosition"] = self._position(True)
        self.attribution = None
        self._emit(rec)
        return rec["uuid"]

    def side(self, prompt: bool = True, dt: float = 1, **reply) -> str:
        """An inline agent's records in the main file (older files): a plain prompt, then one reply."""
        if prompt:
            self._emit(self._user("Look into it.", dt, sidechain=True))
        return self.reply(side=True, dt=dt, **reply)

    def compact(self, new_turn: bool = False, dt: float = 1) -> str:
        rec = self._user("This session is being continued from a previous conversation.", dt,
                         isCompactSummary=True, isVisibleInTranscriptOnly=True)
        rec["turnPosition"] = self._position(new_turn)
        self._emit(rec)
        return rec["uuid"]

    def interrupt(self, dt: float = 1) -> str:
        rec = self._user([{"type": "text", "text": "[Request interrupted by user]"}], dt)
        self._emit(rec)
        return rec["uuid"]

    def system(self, subtype: str = "away_summary", late: float = 180) -> str:
        """A system record timestamped `late` seconds after the clock, which doesn't move."""
        uid = self.shared.next("u")
        self._emit({"parentUuid": self.last_uuid, "isSidechain": self.sidechain, "type": "system",
                    "subtype": subtype, "content": "While you were away.", "level": "info",
                    "timestamp": stamp(self.shared.now + timedelta(seconds=late)), "uuid": uid,
                    "sessionId": self.session, "cwd": self.project, "version": VERSION})
        return uid

    def duration(self, ms) -> str:
        """Claude Code's turn_duration record, written when a turn ends: `ms` is its durationMs, written as given
        (a bad value too). It's at the clock, which doesn't move."""
        uid = self.shared.next("u")
        self._emit({"parentUuid": self.last_uuid, "isSidechain": self.sidechain, "userType": "external",
                    "cwd": self.project, "sessionId": self.session, "version": VERSION, "type": "system",
                    "subtype": "turn_duration", "durationMs": ms, "timestamp": stamp(self.shared.now), "uuid": uid,
                    "isMeta": False})
        return uid

    def record(self, fields: dict | None = None, drop=(), type_: str = "user", spaced: bool = False,
               dt: float = 1) -> str:
        """Any record: the common fields, then `fields`, without the keys in `drop`. `spaced` writes it with
        json's default separators."""
        rec = self._base(type_, dt)
        rec.update(fields or {})
        for key in drop:
            rec.pop(key, None)
        self._emit(rec, spaced=spaced)
        return rec["uuid"]

    def raw(self, text: str) -> None:
        self.lines.append(text)

    def meta_only(self) -> None:
        self._emit({"type": "queue-operation", "operation": "enqueue", "timestamp": stamp(self.shared.now),
                    "sessionId": self.session, "content": "later"})

    def back(self, seconds: float) -> None:
        """Moves the shared clock back (out-of-order timestamps); a negative value moves it on."""
        self.shared.now -= timedelta(seconds=seconds)


class FakeAgent(_Writer):
    """An agent's file. Its records carry agentId and isSidechain; its meta names the call that started it."""

    sidechain = True

    def __init__(self, shared, session, project, agent_id, call=None, tool_use_id=True, parent=None,
                 workflow=None, meta=True):
        super().__init__(shared, session, project)
        self.agent_id = self.id = agent_id
        self.call = call                   # the Agent call that started it (None for a workflow's agent)
        self.tool_use_id = tool_use_id     # whether the meta names that call
        self.parent, self.workflow_run, self.meta = parent, workflow, meta
        shared.agents[agent_id] = self
        self._emit(self._user("Do the task.", 1))

    def coordinator(self, dt: float = 1) -> str:
        """A SendMessage continuation: a meta record with origin coordinator, which starts a segment."""
        rec = self._user("Carry on with the next part.", dt, isMeta=True, origin={"kind": "coordinator"})
        self._emit(rec)
        return rec["uuid"]

    def fork_copy(self, msg: str, dt: float = 1, **reply) -> str:
        """A fork's copy of its parent's last response: a fork-context-ref record, then that assistant record
        (`reply` sets its usage numbers)."""
        self._emit({"type": "fork-context-ref", "parentUuid": self.last_uuid, "sessionId": self.session,
                    "timestamp": stamp(self.shared.now)})
        return self.reply(msg=msg, dt=dt, **reply)

    def meta_json(self) -> dict:
        meta = {"agentType": "workflow-step" if self.workflow_run else "general-purpose"}
        if self.call and self.tool_use_id:
            meta["toolUseId"] = self.call
        if self.parent:
            meta["parentAgentId"] = self.parent
        return meta

    def folder(self, subagents: Path) -> Path:
        return subagents / "workflows" / self.workflow_run if self.workflow_run else subagents


class FakeSession(_Writer):
    """A main session file, `root/<folder>/<session>.jsonl`, and its agents under `<session>/subagents/`. `ids`
    names the session whose ids the records carry (this one's by default), to rebuild a copy of another session."""

    def __init__(self, root: Path, project: str = "/work/town-study", session: str = "s-0001",
                 start: datetime = START, folder: str | None = None, ids: str | None = None):
        super().__init__(_Shared(start, ids or session), session, project)
        self.root = Path(root)
        self.dir = self.root / (folder or folder_name(project))
        self.path = self.dir / f"{session}.jsonl"

    @property
    def agents(self) -> dict:
        return self.shared.agents

    def workflow_agent(self, run: str, agent: str, meta: bool = True) -> FakeAgent:
        """An agent of workflow run `run`: its file is under subagents/workflows/<run>/, its meta has no
        toolUseId."""
        return FakeAgent(self.shared, self.session, self.project, agent, workflow=run, meta=meta)

    def agent_path(self, agent: str) -> Path:
        ag = self.shared.agents[agent]
        return ag.folder(self.dir / self.session / "subagents") / f"agent-{agent}.jsonl"

    def write(self) -> Path:
        """Writes every file (again, if called again); returns the main file's path."""
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text("".join(line + "\n" for line in self.lines), encoding="utf-8")
        for agent_id, ag in self.shared.agents.items():
            path = self.agent_path(agent_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(line + "\n" for line in ag.lines), encoding="utf-8")
            if ag.meta:
                path.with_name(f"agent-{agent_id}.meta.json").write_text(json.dumps(ag.meta_json()),
                                                                         encoding="utf-8")
        return self.path
