"""lit_runs (lit usage spec §3 "Counting each request once", §4): skill runs from one session's summaries, and
copies of a run merged across files. Every session file here is invented by claude_fake."""
from datetime import timedelta

import pytest

import claude_fake
from claude_fake import FakeSession


def at(seconds):
    return (claude_fake.START + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def _parse(s):
    import lit_sessions
    main = lit_sessions.parse_main(s.write())
    agents = [lit_sessions.parse_agent(s.agent_path(a)) for a in s.agents]
    return main, agents


def _runs(s):
    import lit_runs
    main, agents = _parse(s)
    return lit_runs.session_runs(main, agents)


def _ids(summary, turn):
    return {r["id"] for r in summary["requests"] if r["turn"] == turn and not r["side"]}


# -- Task 6: runs in one session (spec §4 "Start", "The run's turns") -----------------------------------------------

def test_a_skill_load_starts_a_run_and_earlier_requests_in_its_turn_dont_count(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # t1
    before = s.reply()                   # t2
    call = s.skill("kit:review")         # t3 (u-s-0001-3): the Skill call's own response; its result t4
    after = s.reply(inp=3, cw=120, cr=9000, out=45)      # t5
    s.human()                            # t6: the person's next prompt ends the run
    later = s.reply()                    # t7
    runs, notes = _runs(s)
    assert len(runs) == 1 and not notes
    run = runs[0]
    assert {k: run[k] for k in ("key", "alt", "skill", "also", "session", "cwd", "start", "turns", "spans",
                                "compactions", "unknown")} == {
        "key": "u-s-0001-3", "alt": call, "skill": "kit:review", "also": [], "session": "s-0001",
        "cwd": "/work/town-study", "start": at(3), "turns": [0], "spans": [[at(3), at(5)]], "compactions": 0,
        "unknown": False}
    assert run["requests"] == {after: {"model": "claude-opus-5-5", "in": 3, "cw": 120, "cr": 9000, "out": 45,
                                       "side": "main"}}
    assert before not in run["requests"] and later not in run["requests"]


def test_a_typed_load_starts_a_run_at_its_command(tmp_path):
    s = FakeSession(tmp_path)
    uid = s.typed("/kit:review")         # t1, its skill text t2
    first = s.reply()                    # t3
    s.builtin("/compact")                # a built-in starts nothing
    s.compact()
    s.human()
    s.reply()
    runs, _ = _runs(s)
    assert [(r["key"], r["skill"], r["start"], r["turns"]) for r in runs] == [(uid, "kit:review", at(1), [0])]
    assert first in runs[0]["requests"] and runs[0]["spans"][0][0] == at(1)


def test_a_second_load_in_the_run_is_also_loaded(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply()
    s.skill("superpowers:brainstorming")
    s.skill("kit:review")                # the run's own skill again: not listed
    s.skill("superpowers:brainstorming")     # listed once
    s.skill("kit:writing")
    s.reply()
    runs, _ = _runs(s)
    assert len(runs) == 1
    assert runs[0]["skill"] == "kit:review"
    assert runs[0]["also"] == ["superpowers:brainstorming", "kit:writing"]


def test_a_load_in_a_persons_later_turn_starts_another_run(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply()
    s.human()
    s.reply()
    s.skill("lit:search")
    s.reply()
    runs, _ = _runs(s)
    assert [(r["skill"], r["turns"]) for r in runs] == [("kit:review", [0]), ("lit:search", [1])]


def test_a_notice_for_the_runs_agent_call_joins_after_a_persons_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, skill text t2
    s.reply()                            # t3
    ag = s.agent("a1b2c3d4e5")           # the call t4, the agent's first record t5, the result t6
    s.reply()                            # t7
    s.human()                            # t8: turn 1, the person's
    s.reply()                            # t9
    s.notice(ag.call)                    # t10: turn 2
    s.reply()                            # t11
    runs, _ = _runs(s)
    main, _ = _parse(s)
    run = runs[0]
    assert run["turns"] == [0, 2]
    assert run["spans"] == [[at(1), at(7)], [at(10), at(11)]]
    assert set(run["requests"]) == _ids(main, 0) | _ids(main, 2)
    assert not _ids(main, 1) & set(run["requests"])


@pytest.mark.parametrize("marker", [True, False])
def test_a_typed_compact_keeps_the_next_notice_turn_and_stretches_no_span(tmp_path, marker):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")                   # t1, skill text t2
    ag = s.agent("a1b2c3d4e5")               # t3, the agent's first record t4, the result t5
    s.reply()                                # t6
    s.duration(5000)
    s.builtin("/compact", raw=True, dt=600)  # t606 "/compact" ... t610 its stdout
    s.notice(ag.call, turn=marker, dt=400)   # t1010
    s.reply(out=777)                         # t1011
    s.duration(1000)
    run = _runs(s)[0][0]
    assert run["turns"] == [0, 1]
    assert run["spans"] == [[at(1), at(6)], [at(1010), at(1011)]]
    assert sum(r["out"] for r in run["requests"].values()) >= 777


def test_an_old_files_prompt_starting_with_a_slash_word_is_the_persons_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human("please review the draft", turn=False, origin=False)     # t1
    s.skill("kit:review")                                             # t2, its result t3
    s.reply(out=10)                                                   # t4
    s.human("/tmp is full, clean it up", turn=False, origin=False, dt=300)
    s.reply(out=900)
    run = _runs(s)[0][0]
    assert run["turns"] == [0] and sum(r["out"] for r in run["requests"].values()) == 10


def test_a_notice_for_a_call_made_in_a_joined_turn_joins_too(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5")
    s.human()                            # turn 1
    s.reply()
    s.notice(ag.call)                    # turn 2 joins
    b = s.bash(background=True)          # a call made in the joined turn
    s.human()                            # turn 3
    s.reply()
    s.notice(b)                          # turn 4 joins through b
    s.reply()
    runs, _ = _runs(s)
    assert runs[0]["turns"] == [0, 2, 4]


def test_a_notice_for_another_runs_call_does_not_join_this_run(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # run A, turn 0
    x = s.bash(background=True)
    s.human()                            # turn 1
    s.skill("lit:search")                # run B
    y = s.bash(background=True)
    s.notice(y)                          # turn 2: B's
    s.reply()
    s.notice(x)                          # turn 3: A's
    s.reply()
    runs, notes = _runs(s)
    assert [(r["skill"], r["turns"]) for r in runs] == [("kit:review", [0, 3]), ("lit:search", [1, 2])]
    assert not notes


def test_a_notice_turn_naming_two_runs_joins_the_first_notices_run(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    x = s.bash(background=True)
    s.human()
    s.skill("lit:search")
    y = s.bash(background=True)
    s.notice(y, turn=False)              # batched with the next notice: the turn's first notice
    s.notice(x)
    s.reply()
    runs, notes = _runs(s)
    assert [(r["skill"], r["turns"]) for r in runs] == [("kit:review", [0]), ("lit:search", [1, 2])]
    assert notes == {"notice turns naming several runs": 1}


def test_a_notice_without_an_id_joins_no_run(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.bash(background=True)
    s.human()
    s.reply()
    s.notice(None)                       # an older notice: a task id only
    s.reply()
    runs, _ = _runs(s)
    main, _ = _parse(s)
    assert [t["kind"] for t in main["turns"]] == ["person", "person", "notice"]
    assert runs[0]["turns"] == [0]


def test_a_skill_load_in_a_joined_notice_turn_is_also_loaded(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5")
    s.human()
    s.reply()
    s.notice(ag.call)
    s.skill("superpowers:verification-before-completion")
    s.reply()
    runs, _ = _runs(s)
    assert len(runs) == 1
    assert runs[0]["turns"] == [0, 2] and runs[0]["also"] == ["superpowers:verification-before-completion"]


def test_a_compaction_inside_the_run_counts_and_does_not_split_it(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply()
    s.compact()
    s.reply()
    s.compact(new_turn=True)
    last = s.reply()
    runs, _ = _runs(s)
    assert len(runs) == 1
    assert runs[0]["turns"] == [0] and runs[0]["compactions"] == 2 and last in runs[0]["requests"]


def test_a_run_with_no_requests_is_unknown(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply(synthetic=True)              # "No response requested.": not a request
    s.human()
    s.reply()
    s.typed("/kit:sim")
    s.reply()
    runs, _ = _runs(s)
    assert [(r["skill"], r["unknown"], len(r["requests"])) for r in runs] == [("kit:review", True, 0),
                                                                               ("kit:sim", False, 1)]


def test_inline_side_requests_go_to_the_runs_agents(tmp_path):
    s = FakeSession(tmp_path)
    s.human(turn=False)                  # an older file: the fallback rule
    s.reply()
    early = s.side()                     # in the load turn, before the load: no run's
    s.skill("kit:review")
    inside = s.side()
    main_req = s.reply()
    s.human(turn=False)
    s.reply()
    outside = s.side()
    runs, _ = _runs(s)
    reqs = runs[0]["requests"]
    assert reqs[inside]["side"] == "agent" and reqs[main_req]["side"] == "main"
    assert early not in reqs and outside not in reqs


# -- Task 7: agents and segments (spec §4 "Agents and segments", "Tokens"; plan point 5) ----------------------------

def _segments(run):
    return sorted(tuple(x) for x in run["segments"])


def test_an_agents_first_segment_counts_whole_after_the_runs_turn_ends(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, skill text t2
    s.reply()                            # t3
    ag = s.agent("a1b2c3d4e5")           # the call t4, the agent's first record t5, the result t6
    s.reply()                            # t7
    s.human()                            # t8: the run's turn has ended
    s.reply()                            # t9
    first = ag.reply(out=7)              # t10
    last = ag.reply(out=9)               # t11
    runs, notes = _runs(s)
    run = runs[0]
    assert run["segments"] == [["a1b2c3d4e5", 0]] and run["agents"] == 1
    assert run["agent_spans"] == {"a1b2c3d4e5/0": [at(5), at(11)]}
    assert run["requests"][first]["side"] == "agent" and run["requests"][last]["out"] == 9
    assert run["missing_agents"] == 0 and not notes


def test_nested_agents_including_one_started_in_its_parents_second_segment(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5")
    ag.reply()
    early = ag.agent("a2b3c4d5e6")       # started in the parent's first segment
    early.reply()
    s.send("a1b2c3d4e5")                 # from the run's turn
    ag.coordinator()
    ag.reply()
    late = ag.agent("a3c4d5e6f7")        # started in the parent's second segment
    inner = late.agent("a4d5e6f7a8")     # and one level deeper
    inner.reply()
    s.reply()
    s.human()
    s.reply()
    runs, notes = _runs(s)
    assert _segments(runs[0]) == [("a1b2c3d4e5", 0), ("a1b2c3d4e5", 1), ("a2b3c4d5e6", 0), ("a3c4d5e6f7", 0),
                                  ("a4d5e6f7a8", 0)]
    assert runs[0]["agents"] == 4 and not notes


def test_workflow_agents_go_with_their_workflow_call(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.workflow("wf_ab12-cd3")
    s.workflow_agent("wf_ab12-cd3", "a3c4d5e6f7").reply()
    s.workflow_agent("wf_ab12-cd3", "a4d5e6f7a8").reply()
    ag = s.agent("a1b2c3d4e5")
    ag.workflow("wf_cd34-ef5")           # a workflow started by one of the run's agents
    s.workflow_agent("wf_cd34-ef5", "a5e6f7a8b9").reply()
    s.reply()
    s.human()
    s.workflow("wf_zz99-x1")             # from the person's turn: no run's
    s.workflow_agent("wf_zz99-x1", "a6f7a8b9c0").reply()
    s.reply()
    runs, notes = _runs(s)
    assert _segments(runs[0]) == [("a1b2c3d4e5", 0), ("a3c4d5e6f7", 0), ("a4d5e6f7a8", 0), ("a5e6f7a8b9", 0)]
    assert not notes


def test_a_continuation_goes_to_the_run_that_sent_it_and_a_persons_send_takes_it_out(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # run A, turn 0
    ag = s.agent("a1b2c3d4e5")
    first = ag.reply()
    s.reply()
    s.human()                            # turn 1
    s.reply()
    s.typed("/lit:search")               # run B, turn 2
    s.send("a1b2c3d4e5")
    ag.coordinator()
    cont = ag.reply()
    nested = ag.agent("a2b3c4d5e6")      # started in a segment B owns
    nested.reply()
    s.reply()
    s.human()                            # turn 3, the person's
    s.send("a1b2c3d4e5")
    ag.coordinator()
    idle = ag.reply()
    late = ag.agent("a3c4d5e6f7")        # started in a segment no run owns
    late.reply()
    s.reply()
    runs, notes = _runs(s)
    a, b = runs
    assert a["segments"] == [["a1b2c3d4e5", 0]]
    assert b["segments"] == [["a1b2c3d4e5", 1], ["a2b3c4d5e6", 0]]
    assert first in a["requests"] and cont in b["requests"]
    assert idle not in a["requests"] and idle not in b["requests"]
    assert not notes


def test_the_idle_gap_is_not_agent_time(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # t3, its first record t4, the result t5
    ag.reply()                           # t6
    s.send("a1b2c3d4e5", dt=3600)        # t3606, its result t3607
    ag.coordinator()                     # t3608
    ag.reply()                           # t3609
    run = _runs(s)[0][0]
    assert run["agent_spans"] == {"a1b2c3d4e5/0": [at(4), at(6)], "a1b2c3d4e5/1": [at(3608), at(3609)]}


def test_a_segment_with_no_send_is_unattributed(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5")
    ag.reply()
    s.reply()
    ag.coordinator(dt=60)                # no SendMessage to the agent anywhere
    lost = ag.reply()
    runs, notes = _runs(s)
    assert runs[0]["segments"] == [["a1b2c3d4e5", 0]] and lost not in runs[0]["requests"]
    assert notes == {"unattributed segments": 1}


def test_agent_calls_with_no_agent_file(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.agent("a1b2c3d4e5")                                # its file is never written
    failed = s.agent("a2b3c4d5e6", result=False)
    s.result(failed.call, error=True)                    # an errored call with no file isn't counted
    s.agent("a3c4d5e6f7").reply()
    s.reply()
    s.human()
    s.agent("a4d5e6f7a8")                                # no run's call: not counted
    s.reply()
    for gone in ("a1b2c3d4e5", "a2b3c4d5e6", "a4d5e6f7a8"):
        del s.agents[gone]
    runs, notes = _runs(s)
    assert runs[0]["missing_agents"] == 1 and runs[0]["agents"] == 1
    assert notes == {"agent calls with no agent file": 1}


def test_an_agent_without_tool_use_id_is_linked_through_the_agent_calls_result(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    old = s.agent("a1b2c3d4e5", tool_use_id=False)       # an older agent: its meta has no toolUseId
    old.reply()
    nested = old.agent("a3c4d5e6f7", tool_use_id=False)
    nested.parent = None                                 # older still: neither toolUseId nor parentAgentId
    nested.reply()
    s.reply()
    s.human()
    s.agent("a2b3c4d5e6", tool_use_id=False).reply()     # from the person's turn: no run's
    s.reply()
    runs, notes = _runs(s)
    assert _segments(runs[0]) == [("a1b2c3d4e5", 0), ("a3c4d5e6f7", 0)]
    assert runs[0]["missing_agents"] == 0 and not notes


def test_a_send_from_another_agents_later_segment_decides_the_owner(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # run A
    x = s.agent("a9f8e7d6c5")            # read before y, though its continuation depends on y's
    y = s.agent("a1b2c3d4e5")
    x.reply()
    y.reply()
    s.reply()
    s.human()
    s.reply()
    s.typed("/lit:search")               # run B
    s.send(y.id)
    y.coordinator()
    y.send(x.id)                         # from y's second segment, which B owns
    x.coordinator()
    moved = x.reply()
    s.reply()
    main, agents = _parse(s)
    runs, notes = lit_runs.session_runs(main, agents)
    a, b = runs
    assert _segments(a) == [("a1b2c3d4e5", 0), ("a9f8e7d6c5", 0)]
    assert _segments(b) == [("a1b2c3d4e5", 1), ("a9f8e7d6c5", 1)]
    assert moved in b["requests"] and not notes
    assert lit_runs.session_runs(main, list(reversed(agents))) == (runs, notes)


def test_a_cycle_or_an_unknown_parent_leaves_an_agent_with_no_run(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5")
    nested = ag.agent("a2b3c4d5e6")
    call = nested.bash()                 # a call in the nested agent's file
    lost = s.agent("a3c4d5e6f7")         # its file is never written
    child = lost.agent("a4d5e6f7a8")     # so its child's parent is unknown
    child.reply()
    s.reply()
    del s.agents["a3c4d5e6f7"]
    main, agents = _parse(s)
    looped = next(a for a in agents if a["agent"] == "a1b2c3d4e5")
    looped["tool_use_id"], looped["parent"] = call, "a2b3c4d5e6"     # a1 names a call in a2, a2 one in a1
    runs, notes = lit_runs.session_runs(main, agents)
    assert runs[0]["segments"] == [] and runs[0]["missing_agents"] == 1
    assert notes == {"agent calls with no agent file": 1}


def test_a_fork_of_an_agent_does_not_count_its_copy_of_the_parents_response(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    parent = s.agent("a1b2c3d4e5")
    said = parent.reply(out=50)
    fork = parent.agent("a2b3c4d5e6")
    fork.fork_copy(said)                 # the copy carries other usage numbers
    own = fork.reply()
    main, agents = _parse(s)
    for order in (agents, list(reversed(agents))):
        run = lit_runs.session_runs(main, order)[0][0]
        assert run["requests"][said]["out"] == 50 and own in run["requests"]
        assert _segments(run) == [("a1b2c3d4e5", 0), ("a2b3c4d5e6", 0)]


def test_an_agent_file_without_meta_json_is_noted(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5", meta=False)
    ag.reply()
    runs, notes = _runs(s)
    assert runs[0]["segments"] == [["a1b2c3d4e5", 0]]        # placed through the Agent call's result
    assert notes == {"agent files without meta.json": 1}


def test_a_fork_copy_of_a_main_response_is_not_counted_twice(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    said = s.reply(out=50)               # before the load: no run's
    s.skill("kit:review")
    ag = s.agent("a1b2c3d4e5")
    ag.fork_copy(said)
    own = ag.reply()
    in_run = s.reply(out=30)
    other = s.agent("a2b3c4d5e6")
    other.fork_copy(in_run, out=3)
    run = _runs(s)[0][0]
    assert said not in run["requests"] and own in run["requests"]
    assert run["requests"][in_run]["side"] == "main" and run["requests"][in_run]["out"] == 30


# -- Task 8: copies across files (spec §3 "Counting each request once") ---------------------------------------------

def _copy(s, session, upto=None):
    """A second session file holding a copy of `s`'s records (its first `upto` lines), as a resume or a fork
    writes one. Its new records continue from the copy's clock and get new ids (the fake's carry the session's)."""
    c = FakeSession(s.root, project=s.project, session=session)
    c.lines = list(s.lines if upto is None else s.lines[:upto])
    c.shared.now = s.shared.now
    c.turn_index, c.prompt_index, c.last_uuid = s.turn_index, s.prompt_index, s.last_uuid
    return c


def _all_runs(*sessions):
    out = []
    for s in sessions:
        out += _runs(s)[0]
    return out


def _run(key, start, **fields):
    run = {"key": key, "alt": f"toolu_{key}", "skill": "kit:review", "also": [], "session": "s-0001",
           "cwd": "/work/town-study", "start": start, "turns": [0], "spans": [[start, start]], "segments": [],
           "agents": 0, "compactions": 0, "requests": {}, "agent_spans": {}, "missing_agents": 0, "agent_calls": {},
           "several": [], "unknown": True, "working": {start: 0.0}, "estimated": [], "working_estimated": 0}
    run.update(fields)
    return run


def _req(side="main", out=10):
    return {"model": "claude-opus-5-5", "in": 1, "cw": 100, "cr": 1000, "out": out, "side": side}


def test_a_session_copied_whole_into_a_second_file_is_counted_once(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5")
    ag.reply()
    s.reply()
    s.human()
    s.reply()
    copy = _copy(s, "s-0002")            # the copy's folder has no agent files: its run misses the agent
    original = _runs(s)[0][0]
    copied = _runs(copy)[0][0]
    assert copied["key"] == original["key"] and copied["missing_agents"] == 1
    merged = lit_runs.merge_runs([copied, original])
    assert len(merged) == 1
    run = merged[0]
    assert run["requests"] == original["requests"] and run["spans"] == original["spans"]
    assert run["segments"] == [["a1b2c3d4e5", 0]] and run["agents"] == 1 and run["missing_agents"] == 0
    assert run["session"] == "s-0001" and run["sessions"] == ["s-0001", "s-0002"]
    assert run["turns"] == [["s-0001", 0], ["s-0002", 0]] and run["unknown"] is False


def test_a_resumed_copy_that_continues_past_the_copy_adds_its_new_turn(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, skill text t2
    ag = s.agent("a1b2c3d4e5")           # t3, the agent's first record t4, the result t5
    s.reply()                            # t6
    s.human()                            # t7
    s.reply()                            # t8
    copy = _copy(s, "s-0002")
    copy.notice(ag.call, dt=60)          # t68: the agent's notice arrives in the resumed session
    new = copy.reply()                   # t69
    original = _runs(s)[0][0]
    merged = lit_runs.merge_runs(_all_runs(s, copy))
    assert len(merged) == 1
    run = merged[0]
    assert run["spans"] == [[at(1), at(6)], [at(68), at(69)]]
    assert set(run["requests"]) == set(original["requests"]) | {new}


def test_a_forked_copy_where_both_files_carry_on(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, t2
    x = s.bash(background=True)          # t3, its result t4
    y = s.bash(background=True)          # t5, t6
    s.reply()                            # t7
    s.human()                            # t8
    s.reply()                            # t9
    copy = _copy(s, "s-0002")
    s.notice(x, dt=10)                   # t19, in the original
    here = s.reply()                     # t20
    copy.notice(y, dt=600)               # t609, in the fork
    there = copy.reply()                 # t610
    original, forked = _runs(s)[0][0], _runs(copy)[0][0]
    merged = lit_runs.merge_runs([original, forked])
    assert len(merged) == 1
    run = merged[0]
    assert set(run["requests"]) == set(original["requests"]) | set(forked["requests"])
    assert here in run["requests"] and there in run["requests"]
    assert run["spans"] == [[at(1), at(7)], [at(19), at(20)], [at(609), at(610)]]      # the shared turn once


def test_a_copy_whose_spans_partly_overlap_the_originals(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, t2 (lines 1-2)
    s.reply()                            # t3 (line 3)
    copy = _copy(s, "s-0002")            # copied in the middle of the turn
    s.reply()                            # t4
    s.reply()                            # t5
    copy.reply(dt=10)                    # t13: the copy carries the same turn on
    s.human()
    copy.human()
    merged = lit_runs.merge_runs(_all_runs(s, copy))
    assert [r["spans"] for r in merged] == [[[at(1), at(13)]]]


def test_spans_union_intervals_and_agent_spans_stay_per_segment():
    import lit_runs
    a = _run("u-1", at(0), spans=[[at(0), at(10)], [at(40), at(50)]],
             segments=[["a1b2c3d4e5", 0]], agent_spans={"a1b2c3d4e5/0": [at(0), at(30)]}, compactions=1)
    b = _run("u-1", at(0), session="s-0002", spans=[[at(5), at(20)], [at(20), at(25)], [at(50), at(55)]],
             segments=[["a2b3c4d5e6", 0], ["a1b2c3d4e5", 0]],
             agent_spans={"a2b3c4d5e6/0": [at(1), at(30)], "a1b2c3d4e5/0": [at(0), at(35)]}, compactions=2,
             also=["superpowers:x", "kit:review"])
    run = lit_runs.merge_runs([a, b])[0]
    assert run["spans"] == [[at(0), at(25)], [at(40), at(55)]]          # overlapping and touching become one
    assert run["agent_spans"] == {"a1b2c3d4e5/0": [at(0), at(35)], "a2b3c4d5e6/0": [at(1), at(30)]}
    assert run["segments"] == [["a1b2c3d4e5", 0], ["a2b3c4d5e6", 0]] and run["agents"] == 2
    assert run["compactions"] == 2 and run["also"] == ["superpowers:x"]


def test_a_main_entry_wins_and_missing_agents_are_recounted():
    import lit_runs
    a = _run("u-1", at(0), requests={"m1": _req("agent", out=3), "m2": _req()},
             agent_calls={"toolu_a": False, "toolu_b": False}, missing_agents=2, unknown=False)
    b = _run("u-1", at(0), session="s-0002", requests={"m1": _req("main", out=9)},
             agent_calls={"toolu_a": True}, missing_agents=0, unknown=False)
    run = lit_runs.merge_runs([a, b])[0]
    assert run["requests"] == {"m1": _req("main", out=9), "m2": _req()}
    assert run["missing_agents"] == 1 and run["agent_calls"] == {"toolu_a": True, "toolu_b": False}


def test_a_notice_turn_naming_several_runs_is_counted_once_across_copies(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    x = s.bash(background=True)
    s.human()
    s.skill("lit:search")
    y = s.bash(background=True)
    s.notice(y, turn=False)
    s.notice(x)                          # the turn naming both runs joins lit:search, the first notice's
    s.reply()
    copy = _copy(s, "s-0002")            # the copy repeats that turn; the session notes count it twice
    copy.human()
    copy.reply()
    runs = _all_runs(s, copy)
    assert sum(len(r["several"]) for r in runs) == 2
    merged = lit_runs.merge_runs(runs)
    assert [(r["skill"], len(r["several"])) for r in merged] == [("kit:review", 0), ("lit:search", 1)]


def test_two_different_runs_never_merge(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply()
    s.human()
    s.typed("/kit:review")               # the same skill again: another run
    s.reply()
    runs = lit_runs.merge_runs(_runs(s)[0])
    assert len(runs) == 2 and runs[0]["key"] != runs[1]["key"]
    assert not set(runs[0]["requests"]) & set(runs[1]["requests"])


def test_a_request_in_two_different_runs_counts_in_the_earliest_started():
    import lit_runs
    late = _run("u-9", at(50), requests={"m2": _req(), "m3": _req()}, unknown=False)
    early = _run("u-1", at(0), requests={"m1": _req(), "m2": _req()}, unknown=False)
    last = _run("u-12", at(90), requests={"m3": _req()}, unknown=False)
    runs = lit_runs.merge_runs([late, last, early])
    assert [(r["key"], sorted(r["requests"])) for r in runs] == [("u-1", ["m1", "m2"]), ("u-9", ["m3"]),
                                                                  ("u-12", [])]
    assert [r["unknown"] for r in runs] == [False, False, False]      # its tokens are known, counted earlier
    assert late["requests"] == {"m2": _req(), "m3": _req()}            # the input isn't changed


# -- Task 16: working time (spec §4 "Time") ----------------------------------------------------------------------------

def test_working_time_uses_turn_durations_and_falls_back_to_the_span(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # t1: turn 0
    s.reply()                            # t2
    s.skill("kit:review")                # t3, its result t4
    s.reply()                            # t5
    x = s.bash(background=True)          # t6, its result t7
    s.reply()                            # t8
    s.duration(6500)                     # turn 0's: less the 2 s from the turn's start (t1) to the load (t3)
    s.human()                            # t9: turn 1, the person's, no run's
    s.reply()                            # t10
    s.duration(1000)
    s.notice(x, dt=20)                   # t30: turn 2 joins the run, with no turn_duration
    s.reply(dt=4)                        # t34
    s.human()                            # t35
    s.reply()
    run = _runs(s)[0][0]
    assert run["turns"] == [0, 2] and run["spans"] == [[at(3), at(8)], [at(30), at(34)]]
    assert run["working"] == {at(1): 4.5, at(30): 4.0}       # keyed by the turn's start
    assert run["working_estimated"] == 1


def test_a_load_turn_without_a_duration_counts_its_span_from_the_load(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # t1
    s.reply(dt=10)                       # t11
    s.skill("kit:review")                # t12, its result t13
    s.reply()                            # t14
    run = _runs(s)[0][0]
    assert run["spans"] == [[at(12), at(14)]] and run["working"] == {at(1): 2.0}
    assert run["working_estimated"] == 1


def test_a_skill_loaded_late_in_a_measured_turn_leaves_out_the_time_before_the_load(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # t1
    s.reply(dt=1200)                     # t1201: twenty minutes of work before the load
    s.skill("kit:review")                # t1202, its result t1203
    s.reply()                            # t1204
    s.duration(1203000)                  # Claude Code's time for the whole turn
    s.human()
    s.reply()
    run = _runs(s)[0][0]
    assert run["spans"] == [[at(1202), at(1204)]]
    assert run["working"] == {at(1): 2.0} and run["working_estimated"] == 0      # 1203 s less the 1201 s before


@pytest.mark.parametrize("wait", [1, 120, 600])
def test_a_question_answered_before_the_load_is_not_taken_out_of_the_skills_time(tmp_path, wait):
    s = FakeSession(tmp_path)
    s.human()                            # t1
    s.reply(tools=[{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}])   # t2
    s.result("toolu_ask", dt=wait)       # the person's answer, at t2 + wait
    s.skill("kit:review")                # the load, t3 + wait; its result t4 + wait
    for _ in range(30):                  # 30 s of the skill's own work
        s.reply()
    s.duration(33000)                    # 1 s to the question, the answer left out, 1 s to the load, 31 s after it
    run = _runs(s)[0][0]
    assert run["start"] == at(3 + wait)
    assert run["working"] == {at(1): 31.0}                   # 33 s less the 2 s before the load not spent waiting
    assert run["spans"] == [[at(3 + wait), at(34 + wait)]]


def test_a_question_asked_after_the_load_is_the_skills_own(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # t1
    s.reply(dt=9)                        # t10
    s.skill("kit:review")                # t11, its result t12
    s.reply(tools=[{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}])   # t13
    s.result("toolu_ask", dt=300)        # t313
    s.reply()                            # t314
    s.duration(20000)                    # the answer left out
    run = _runs(s)[0][0]
    assert run["working"] == {at(1): 10.0}                   # 20 s less the 10 s before the load


def test_a_question_to_the_person_is_elapsed_time_not_working_time(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, skill text t2
    s.reply()                            # t3
    s.reply(tools=[{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}])   # t4
    s.result("toolu_ask", dt=300)        # t304: the person answers after five minutes
    s.reply()                            # t305
    s.duration(5000)                     # Claude Code's turn time leaves the answer time out
    s.human()
    s.reply()
    run = _runs(s)[0][0]
    assert run["spans"] == [[at(1), at(305)]]               # elapsed: 304s
    assert run["working"] == {at(1): 5.0} and run["working_estimated"] == 0


def test_working_time_of_a_copied_turn_counts_once(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # t3, the agent's first record t4, the result t5
    s.reply()                            # t6
    s.duration(5000)
    s.human()                            # t7
    s.reply()                            # t8
    copy = _copy(s, "s-0002")            # a resumed copy holds turn 0 and its turn_duration too
    copy.notice(ag.call, dt=60)          # t68: a turn of the copy's own, with no turn_duration
    copy.reply()                         # t69
    original = _runs(s)[0][0]
    copied = _runs(copy)[0][0]
    assert original["working"] == {at(1): 5.0} and copied["working"] == {at(1): 5.0, at(68): 1.0}
    run = lit_runs.merge_runs([copied, original])[0]
    assert run["working"] == {at(1): 5.0, at(68): 1.0} and run["working_estimated"] == 1


def test_working_is_unioned_by_turn_a_measured_copy_beats_an_estimate_else_the_largest():
    import lit_runs
    a = _run("u-1", at(0), working={at(0): 10.0, at(40): 3.0, at(60): 400.0, at(80): 5.0},
             estimated=[at(40), at(60), at(80)], working_estimated=3)
    b = _run("u-1", at(0), session="s-0002", working={at(0): 12.0, at(60): 6.0, at(80): 9.0, at(90): 2.0},
             estimated=[at(80)], working_estimated=1)
    run = lit_runs.merge_runs([a, b])[0]
    assert run["working"] == {at(0): 12.0, at(40): 3.0, at(60): 6.0, at(80): 9.0, at(90): 2.0}
    assert list(run["working"]) == [at(0), at(40), at(60), at(80), at(90)]
    assert run["estimated"] == [at(40), at(80)] and run["working_estimated"] == 2
    assert a["working"] == {at(0): 10.0, at(40): 3.0, at(60): 400.0, at(80): 5.0}     # the input isn't changed
    assert lit_runs.merge_runs([b, a])[0]["working"] == run["working"]


def test_a_copy_without_the_turn_durations_does_not_beat_the_measured_original(tmp_path):
    import lit_runs
    s = FakeSession(tmp_path)
    s.typed("/kit:review")               # t1, skill text t2
    ask = s.reply(tools=[{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}])  # t3
    s.result("toolu_ask", dt=400)        # t403: the person answers
    s.reply()                            # t404
    s.duration(6000)                     # Claude Code: 6 s of work
    s.human()
    s.reply()
    s.duration(1000)
    copy = _copy(s, "s-0002")            # a resumed copy without the system records
    copy.lines = [line for line in copy.lines if '"turn_duration"' not in line]
    original, copied = _runs(s)[0][0], _runs(copy)[0][0]
    assert ask and original["working"] == {at(1): 6.0} and original["working_estimated"] == 0
    assert copied["working"] == {at(1): 403.0} and copied["estimated"] == [at(1)]
    for order in ([original, copied], [copied, original]):
        run = lit_runs.merge_runs(order)[0]
        assert run["working"] == {at(1): 6.0} and run["estimated"] == [] and run["working_estimated"] == 0


def test_working_time_never_exceeds_the_turns_elapsed_span(tmp_path):
    """In a turn a notice starts, Claude Code's turn_duration can include idle time before the turn (the Task 15
    check: a median of 17 minutes over the span); a measured working time is capped at the turn's span."""
    s = FakeSession(tmp_path)
    s.human()                            # t1
    s.skill("kit:review")                # t2, its result t3
    ag = s.agent("a1b2c3d4e5")           # t4, its result t5
    s.duration(4000)
    s.notice(ag.call)                    # t7 (the agent's first record took t6): a turn that joins the run
    s.reply()                            # t8
    s.reply()                            # t9
    s.duration(1800000)                  # thirty minutes, for a turn whose records span 2 s
    run = _runs(s)[0][0]
    assert run["working"] == {at(1): 3.0, at(7): 2.0}       # the load turn's 4 s less the 1 s before the load
    assert run["working_estimated"] == 0
