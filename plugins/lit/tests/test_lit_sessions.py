"""lit_sessions (lit usage spec §3, §4, §7): one Claude Code session file, main or agent, read into a summary of
numbers, ids and times. Every session file here is invented by claude_fake."""
import json

import pytest

import claude_fake
from claude_fake import FakeSession


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def test_builder_writes_real_shapes(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.typed("/kit:review")
    s.builtin("/compact")
    msg = s.reply(blocks=3, out=10)
    s.skill("kit:review")
    ag = s.agent("a1b2c3d4e5")
    ag.reply()
    ag.bash()
    ag.send("a2b3c4d5e6")
    ag.coordinator()
    ag.fork_copy("msg_parent")
    nested = ag.agent("a2b3c4d5e6")
    nested.reply()
    s.bash(background=True)
    s.send("a1b2c3d4e5")
    s.workflow("wf_ab12-cd3")
    wf = s.workflow_agent("wf_ab12-cd3", "a3c4d5e6f7")
    wf.reply()
    call = s.bash(result=False)
    s.result(call, error=True)
    s.notice(call)
    s.notice(call, attachment=True)
    s.peer()
    s.side()
    s.compact()
    s.interrupt()
    s.system()
    s.raw("{not json")
    s.meta_only()
    s.back(30)
    main = s.write()

    assert main == tmp_path / "-work-town-study" / "s-0001.jsonl"
    lines = _lines(main)
    records = [json.loads(line) for line in lines if line != "{not json"]
    assert len(records) == len(lines) - 1
    assert all(", " not in line.split('"message"')[0] for line in lines)       # compact JSON, as real files are
    for r in records:
        if r["type"] in ("user", "assistant"):
            for key in ("sessionId", "cwd", "timestamp", "uuid", "parentUuid", "version", "isSidechain",
                        "userType", "entrypoint"):
                assert key in r
    three = [r for r in records if r["type"] == "assistant" and r["message"]["id"] == msg]
    assert [r["message"]["usage"]["output_tokens"] for r in three] == [5, 5, 10]
    assert {"service_tier", "cache_creation", "server_tool_use"} <= set(three[0]["message"]["usage"])
    typed = [r for r in records if r["type"] == "user" and "<command-name>/kit:review" in str(r["message"])]
    assert typed[0]["origin"] == {"kind": "human"} and "turnIndex" in typed[0]["turnPosition"]
    queued = [r for r in records if r["type"] == "attachment"]
    assert queued[0]["attachment"]["type"] == "queued_command"

    sub = tmp_path / "-work-town-study" / "s-0001" / "subagents"
    meta = json.loads((sub / "agent-a1b2c3d4e5.meta.json").read_text())
    agent_calls = [b["id"] for r in records if r["type"] == "assistant" for b in r["message"]["content"]
                   if b.get("type") == "tool_use" and b["name"] == "Agent"]
    assert meta["toolUseId"] == agent_calls[0] == ag.call
    agent_records = [json.loads(line) for line in _lines(sub / "agent-a1b2c3d4e5.jsonl")]
    assert all(r.get("agentId") == "a1b2c3d4e5" and r.get("isSidechain") for r in agent_records
               if r["type"] in ("user", "assistant"))
    assert any(r["type"] == "fork-context-ref" for r in agent_records)
    nested_meta = json.loads((sub / "agent-a2b3c4d5e6.meta.json").read_text())
    assert nested_meta["parentAgentId"] == "a1b2c3d4e5"
    wf_meta = json.loads((sub / "workflows" / "wf_ab12-cd3" / "agent-a3c4d5e6f7.meta.json").read_text())
    assert "toolUseId" not in wf_meta
    assert claude_fake.folder_name("/work/café v1.2") == "-work-caf--v1-2"


def _ids(s):
    """Every uuid, message id, tool_use id and request id in a session's files (main and agents)."""
    found = set()
    for text in [*s.lines, *(line for ag in s.agents.values() for line in ag.lines)]:
        r = json.loads(text)
        found |= {r[k] for k in ("uuid", "requestId") if r.get(k)}
        msg = r.get("message") if isinstance(r.get("message"), dict) else {}
        found |= {msg["id"]} if msg.get("id") else set()
        found |= {b["id"] for b in msg.get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use"}
    return found


def _busy(s):
    s.typed("/kit:review")
    s.reply(blocks=2)
    s.agent("a1b2c3d4e5").reply()
    s.bash()
    s.system()
    return s


def test_two_sessions_never_share_an_id(tmp_path):
    one = _busy(FakeSession(tmp_path))
    two = _busy(FakeSession(tmp_path, session="s-0002"))
    assert len(_ids(one)) > 10 and not _ids(one) & _ids(two)
    requests = {json.loads(t)["requestId"] for t in one.lines if json.loads(t)["type"] == "assistant"}
    assert len(requests) == 3                          # one per response, shared by its blocks


def test_a_session_can_repeat_another_sessions_ids_on_request(tmp_path):
    one = _busy(FakeSession(tmp_path))
    copy = _busy(FakeSession(tmp_path, session="s-0002", ids="s-0001"))
    assert _ids(copy) == _ids(one)


# -- Task 2: records and requests (spec §3 "Counting each request once", §7) ---------------------------------------

def _main(s):
    import lit_sessions
    return lit_sessions.parse_main(s.write())


def _requests(summary):
    return {r["id"]: r for r in summary["requests"]}


def test_one_request_per_message_id_last_usage_wins(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    msg = s.reply(blocks=3, out=10, inp=2, cw=30, cr=400)
    summary = _main(s)
    assert [r["id"] for r in summary["requests"]] == [msg]
    req = summary["requests"][0]
    assert (req["in"], req["cw"], req["cr"], req["out"]) == (2, 30, 400, 10)
    assert req["model"] == "claude-opus-5-5" and req["side"] is False
    assert req["seq"] == 2                             # the first of its three records
    assert summary["records"] == 4 and summary["bad_lines"] == 0
    assert summary["kind"] == "main" and summary["session"] == "s-0001"


def test_synthetic_and_api_error_are_not_requests(tmp_path):
    import lit_sessions
    s = FakeSession(tmp_path)
    s.human()
    s.reply(synthetic=True)
    s.reply(api_error=True)
    kept = s.reply()
    summary = _main(s)
    assert list(_requests(summary)) == [kept]
    assert summary["records"] == 4 and summary["format"] == lit_sessions.FORMAT


def test_usage_in_an_attachment_is_ignored(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.record({"attachment": {"type": "hook_result", "message": {"id": "msg_x", "role": "assistant",
                                                                 "usage": {"output_tokens": 99}}}},
             type_="attachment")
    s.record({"message": {"id": "msg_y", "usage": {"output_tokens": 98}, "type": "assistant"}},
             type_="progress")
    kept = s.reply()
    summary = _main(s)
    assert list(_requests(summary)) == [kept]
    assert summary["bad_lines"] == 0


def test_bad_line_counted_and_skipped(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.raw('{"type":"assistant","message":{"id":"msg_cut"')       # a line cut short
    s.raw('["type":"user"]')
    kept = s.reply()
    s.raw("not json at all")                                      # the prefilter skips it: not a bad line
    summary = _main(s)
    assert list(_requests(summary)) == [kept]
    assert summary["bad_lines"] == 2 and summary["records"] == 2


def test_metadata_only_file_is_not_unreadable(tmp_path):
    s = FakeSession(tmp_path)
    s.meta_only()
    s.system()
    s.record({"attachment": {"type": "hook_result"}}, type_="attachment")
    summary = _main(s)
    assert summary["records"] == 0 and summary["bad_lines"] == 0 and summary["requests"] == []


def test_inline_sidechain_request_marked_side(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    main = s.reply()
    side = s.side()
    reqs = _requests(_main(s))
    assert reqs[main]["side"] is False and reqs[side]["side"] is True


def test_record_missing_fields_is_a_bad_line(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.record({"message": {"role": "user", "content": "hello"}}, drop=("timestamp",))
    s.record({"message": {"role": "user", "content": "hello"}, "timestamp": "yesterday"})
    s.record({"message": {"id": "msg_bad", "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": {"input_tokens": 1, "output_tokens": "ten"}}}, type_="assistant")
    s.record({"message": {"id": "msg_bool", "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": {"input_tokens": True}}}, type_="assistant")
    s.record({"message": {"id": 7, "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": {"input_tokens": 1}}}, type_="assistant")
    s.record({"message": {"id": "msg_list", "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": [1, 2]}}, type_="assistant")
    s.record({"message": {"role": "user", "content": "hi"}, "origin": {"kind": "human"},
              "turnPosition": {"promptIndex": 3, "turnIndex": "3"}})
    kept = s.reply()
    summary = _main(s)
    assert list(_requests(summary)) == [kept]
    assert summary["bad_lines"] == 7 and summary["records"] == 2


def test_absent_or_null_token_fields_count_zero_and_no_usage_is_no_request(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.record({"message": {"id": "msg_null", "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": {"input_tokens": None, "output_tokens": 4}}}, type_="assistant")
    s.record({"message": {"id": "msg_none", "model": "claude-opus-5-5", "role": "assistant", "content": []}},
             type_="assistant")
    summary = _main(s)
    reqs = _requests(summary)
    assert list(reqs) == ["msg_null"]
    assert (reqs["msg_null"]["in"], reqs["msg_null"]["cw"], reqs["msg_null"]["cr"], reqs["msg_null"]["out"]) == \
        (0, 0, 0, 4)
    assert summary["bad_lines"] == 0 and summary["records"] == 3


def test_spaced_json_still_read(tmp_path):
    s = FakeSession(tmp_path)
    s.record({"message": {"role": "user", "content": "please go"}, "origin": {"kind": "human"}}, spaced=True)
    s.record({"message": {"id": "msg_sp", "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": {"input_tokens": 1, "output_tokens": 2}}}, type_="assistant", spaced=True)
    summary = _main(s)
    assert '"type": "user"' in s.path.read_text()
    assert list(_requests(summary)) == ["msg_sp"] and summary["records"] == 2


def test_usage_extra_keys_ignored(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.record({"message": {"id": "msg_x", "model": "claude-opus-5-5", "role": "assistant", "content": [],
                          "usage": {"input_tokens": 1, "output_tokens": 2, "service_tier": "standard",
                                    "cache_creation": {"ephemeral_1h_input_tokens": 3},
                                    "server_tool_use": {"web_search_requests": 0}, "speed": "fast"}}},
             type_="assistant")
    summary = _main(s)
    assert list(_requests(summary)) == ["msg_x"] and summary["bad_lines"] == 0


# -- Task 3: turns (spec §4 "Turns"; plan point 12) ----------------------------------------------------------------

def at(seconds):
    from datetime import timedelta
    return (claude_fake.START + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def _kinds(summary):
    return [t["kind"] for t in summary["turns"]]


def _span(turn):
    return turn["start"], turn["end"]


def test_turn_position_turns(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                    # 1
    a = s.reply()                # 2
    s.notice("toolu_x")          # 3
    b = s.reply()                # 4
    s.peer()                     # 5
    c = s.reply()                # 6
    summary = _main(s)
    turns = summary["turns"]
    assert [t["i"] for t in turns] == [0, 1, 2]
    assert _kinds(summary) == ["person", "notice", "other"]
    assert [t["notices"] for t in turns] == [[], ["toolu_x"], []]
    assert [_span(t) for t in turns] == [(at(1), at(2)), (at(3), at(4)), (at(5), at(6))]
    assert [t["first_seq"] for t in turns] == [1, 3, 5]
    assert {t["cwd"] for t in turns} == {"/work/town-study"} and {t["compactions"] for t in turns} == {0}
    assert {r["id"]: r["turn"] for r in summary["requests"]} == {a: 0, b: 1, c: 2}


def test_the_fallback_without_turn_position(tmp_path):
    s = FakeSession(tmp_path)
    s.human(turn=False)
    s.reply()
    s.bash()                             # a tool call and its result start no turn
    s.reply()
    s.notice("toolu_y", turn=False)
    s.reply()
    s.typed("/kit:review", turn=False)
    s.reply()
    s.peer(turn=False)
    s.reply()
    s.human(turn=False)
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "notice", "person", "other", "person"]
    assert summary["turns"][1]["notices"] == ["toolu_y"]


def test_records_before_the_first_turn_are_turn_minus_one(tmp_path):
    s = FakeSession(tmp_path)
    early = s.reply()
    s.human()
    s.reply()
    summary = _main(s)
    assert [(t["i"], t["kind"]) for t in summary["turns"]] == [(-1, "other"), (0, "person")]
    assert {r["id"]: r["turn"] for r in summary["requests"]}[early] == -1


def test_a_compaction_mid_turn_starts_no_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.compact()
    s.reply()
    s.compact(new_turn=True)             # a new turnIndex on a compaction summary: no turn, index unchanged
    s.reply()
    s.record({"message": {"role": "user", "content": "next"}, "origin": {"kind": "human"},
              "turnPosition": {"promptIndex": 1, "turnIndex": 1}})       # the compaction's index: still a turn
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "person"]
    assert [t["compactions"] for t in summary["turns"]] == [2, 0]


def test_an_interrupt_starts_no_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                    # 1
    s.reply()                    # 2
    s.interrupt()                # 3
    s.human()                    # 4
    s.reply()                    # 5
    summary = _main(s)
    assert _kinds(summary) == ["person", "person"]
    assert [_span(t) for t in summary["turns"]] == [(at(1), at(3)), (at(4), at(5))]


def test_a_peer_turn_is_other(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.peer()
    s.reply()
    assert _kinds(_main(s)) == ["person", "other"]


def test_a_notice_batched_with_a_peer_marker_makes_a_notice_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # 1
    s.reply()                            # 2
    s.notice("toolu_a", turn=False)      # 3: before the marker, in the batch
    s.peer(dt=5)                         # 8: the marker
    s.reply()                            # 9
    turn = _main(s)["turns"][1]
    assert turn["kind"] == "notice" and turn["notices"] == ["toolu_a"]
    assert turn["first_seq"] == 3 and _span(turn) == (at(3), at(9))


def test_a_notice_batched_with_a_prompt_makes_a_person_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.notice("toolu_a", turn=False)
    s.human()
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "person"]
    assert summary["turns"][1]["notices"] == ["toolu_a"]


def test_an_attachment_notice_counts_in_the_batch_but_not_the_span(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                        # 1
    call = s.bash(background=True)                   # 2, 3
    s.notice(call, attachment=True)                  # 4: queued mid-turn, joins turn 0
    s.reply()                                        # 5
    s.notice("toolu_q", attachment=True, dt=10)      # 6 (t15): queued, then delivered with the next notice
    s.notice("toolu_b", dt=10)                       # 7 (t25)
    s.reply()                                        # 8 (t26)
    summary = _main(s)
    turns = summary["turns"]
    assert _kinds(summary) == ["person", "notice"]
    assert turns[0]["notices"] == [] and turns[1]["notices"] == ["toolu_q", "toolu_b"]
    assert turns[1]["first_seq"] == 6 and _span(turns[1]) == (at(25), at(26))


def test_a_typed_command_keeps_its_turn_across_a_new_index(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.human()                    # a new turnIndex before any reply: still the command's turn
    s.reply()
    s.human()
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "person"]
    assert [t["first_seq"] for t in summary["turns"]] == [1, 5]


def test_a_late_system_record_does_not_stretch_a_span(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.system("away_summary", late=180)
    turn = _main(s)["turns"][0]
    assert _span(turn) == (at(1), at(2))


def test_out_of_order_timestamps_give_the_minimum(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                    # t1
    s.reply()                    # t2
    s.back(30)
    s.reply()                    # t-27
    turn = _main(s)["turns"][0]
    assert _span(turn) == (at(-27), at(2))


def test_a_builtin_command_starts_no_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # 1
    s.reply()                            # 2
    s.builtin("/compact", stdout=True)   # 3, 4
    s.compact()                          # 5
    s.human(dt=60)                       # 6 (t65)
    s.reply()                            # 7
    summary = _main(s)
    assert _kinds(summary) == ["person", "person"]
    assert _span(summary["turns"][0]) == (at(1), at(2))
    assert _span(summary["turns"][1]) == (at(65), at(66))


def test_a_builtin_command_in_an_old_file_doesnt_make_a_notice_turn_a_persons(tmp_path):
    s = FakeSession(tmp_path)
    s.human(turn=False)
    s.reply()
    s.builtin("/model", stdout=True)
    s.notice("toolu_q", turn=False)
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "notice"]
    assert summary["turns"][1]["notices"] == ["toolu_q"]


def test_the_fake_writes_a_typed_compact_as_claude_code_does(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    first = s.builtin("/compact", raw=True)
    records = [json.loads(line) for line in _lines(s.write())][2:]
    assert [r["uuid"] for r in records][0] == first and len(records) == 5
    typed, summary, caveat, command, stdout = records
    assert typed["message"]["content"] == "/compact"
    assert not {"origin", "turnPosition", "isMeta"} & set(typed)
    assert summary["isCompactSummary"] is True and summary["turnPosition"]["turnIndex"] == 1
    assert caveat["isMeta"] is True and caveat["message"]["content"].startswith("<local-command-caveat>")
    assert command["message"]["content"].startswith("<command-name>/compact</command-name>")
    assert stdout["message"]["content"].startswith("<local-command-stdout>")


@pytest.mark.parametrize("marker", [True, False])
def test_a_typed_compact_in_plain_text_is_a_builtin(tmp_path, marker):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")                   # t1, skill text t2: turn 0
    s.reply()                                # t3
    s.builtin("/compact", raw=True, dt=600)  # t603 "/compact", t604 summary, t605 caveat, t606 command, t607 stdout
    s.notice("toolu_q", turn=marker, dt=400)  # t1007
    s.reply()                                # t1008
    summary = _main(s)
    assert _kinds(summary) == ["person", "notice"]
    assert summary["turns"][1]["notices"] == ["toolu_q"]
    assert [_span(t) for t in summary["turns"]] == [(at(1), at(3)), (at(1007), at(1008))]
    assert [x["skill"] for x in summary["loads"]] == ["kit:review"]


def test_a_slash_command_in_plain_text_is_a_builtin_only_in_a_compactions_shape_in_an_old_file(tmp_path):
    s = FakeSession(tmp_path)
    s.human(turn=False)                                               # t1
    s.reply()                                                         # t2
    s.record({"message": {"role": "user", "content": "/compact keep the tables"}}, dt=300)    # t302
    s.record({"isCompactSummary": True, "isVisibleInTranscriptOnly": True,
              "message": {"role": "user", "content": "This session is being continued."}})  # t303, no turnPosition
    s.builtin("/compact", stdout=True)                                # t304, t305
    s.reply()                                                         # t306
    s.human("/tmp is full, clean it up", turn=False, origin=False, dt=300)    # t606: a person's prompt
    s.reply()                                                         # t607
    s.record({"message": {"role": "user", "content": "/model"}})      # t608: no command record follows
    s.builtin("/compact", stdout=True)                                # t609, t610: another command's
    s.reply()                                                         # t611
    summary = _main(s)
    assert _kinds(summary) == ["person", "person", "person"]
    assert [_span(t) for t in summary["turns"]] == [(at(1), at(306)), (at(606), at(607)), (at(608), at(611))]


def test_an_origin_less_prompt_in_a_marker_file_is_no_persons_and_no_span(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                                         # t1
    s.reply()                                                         # t2
    s.record({"message": {"role": "user", "content": "carry on"}}, dt=300)    # t302: no origin, no turnPosition
    s.notice("toolu_q", dt=100)                                       # t402, a marker
    s.reply()                                                         # t403
    s.record({"message": {"role": "user", "content": "carry on"}}, dt=300)    # t703
    s.notice("toolu_r", turn=False)                                   # t704: the hybrid rule
    s.reply()                                                         # t705
    summary = _main(s)
    assert _kinds(summary) == ["person", "notice", "notice"]
    assert [_span(t) for t in summary["turns"][1:]] == [(at(402), at(403)), (at(704), at(705))]


def test_an_interrupt_before_a_peer_marker_extends_the_previous_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                    # t1
    s.reply()                    # t2
    s.interrupt(dt=5)            # t7
    s.peer(dt=100)               # t107
    s.reply()                    # t108
    summary = _main(s)
    assert [_span(t) for t in summary["turns"]] == [(at(1), at(7)), (at(107), at(108))]


def test_a_cancelled_tool_result_extends_the_previous_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                # t1
    call = s.bash(result=False)              # t2
    s.result(call, error=True, dt=600)       # t602
    s.interrupt()                            # t603
    s.human(dt=30)                           # t633
    s.reply()                                # t634
    summary = _main(s)
    assert [_span(t) for t in summary["turns"]] == [(at(1), at(603)), (at(633), at(634))]


def test_a_notice_without_turn_position_alone_in_its_batch_starts_a_turn(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                # 1
    call = s.bash(result=False)              # 2
    s.result(call)                           # 3: goes to turn 0
    s.reply()                                # 4
    s.notice("toolu_h", turn=False, dt=50)   # 5 (t54): no marker in its batch
    s.reply()                                # 6
    s.peer(turn=False)                       # 7: the same, for a peer message
    s.reply()                                # 8
    summary = _main(s)
    assert _kinds(summary) == ["person", "notice", "other"]
    assert summary["turns"][1]["notices"] == ["toolu_h"]
    assert _span(summary["turns"][1]) == (at(54), at(55))


def test_an_ineligible_meta_record_leaves_the_last_seen_index(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                                    # turnIndex 0
    s.reply()
    s.record({"isMeta": True, "message": {"role": "user", "content": "<system-reminder>x</system-reminder>"},
              "turnPosition": {"promptIndex": 0, "turnIndex": 1}})
    s.reply()
    s.record({"message": {"role": "user", "content": "next"}, "origin": {"kind": "human"},
              "turnPosition": {"promptIndex": 1, "turnIndex": 1}})
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "person"]
    assert summary["turns"][1]["first_seq"] == 5


def test_a_notice_without_an_id_is_in_the_batch_but_not_in_notices(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.notice(None)
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "notice"] and summary["turns"][1]["notices"] == []


def test_an_inline_agent_prompt_starts_no_turn_in_an_old_file(tmp_path):
    s = FakeSession(tmp_path)
    s.human(turn=False)
    s.reply()
    side = s.side()
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person"]
    req = {r["id"]: r for r in summary["requests"]}[side]
    assert req["turn"] == 0 and req["side"] is True


def test_inline_agent_records_count_toward_no_span(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                    # t1
    s.reply()                    # t2
    s.side(dt=100)               # t102, t202
    turn = _main(s)["turns"][0]
    assert _span(turn) == (at(1), at(2))


def test_a_file_that_gains_turn_position_partway(tmp_path):
    s = FakeSession(tmp_path)
    s.human(turn=False)                          # fallback: turn 0
    s.reply()
    s.human(turn=False, origin=False)            # fallback, a typed prompt known by its content: turn 1
    s.reply()
    s.human()                                    # the first turnPosition: turn 2
    s.reply()
    s.record({"message": {"role": "user", "content": "again"}, "origin": {"kind": "human"},
              "turnPosition": {"promptIndex": 0, "turnIndex": 0}})   # the same index: no turn under markers
    s.reply()
    s.notice("toolu_w", turn=False)              # no turnPosition, alone in its batch: turn 3
    s.reply()
    summary = _main(s)
    assert _kinds(summary) == ["person", "person", "person", "notice"]


# -- Task 4: loads, calls, notices, sends, workflows, Bash windows (spec §3, §4 "Start", §8) ------------------------

def test_a_skill_load(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # 1 (u-s-0001-1)
    s.reply()                            # 2
    call = s.skill("kit:review")         # 3 (u-s-0001-3), its result 4
    s.reply()                            # 5
    loads = _main(s)["loads"]
    assert loads == [{"uuid": "u-s-0001-3", "alt": call, "skill": "kit:review", "plugin_from_attr": False,
                      "turn": 0, "seq": 3, "time": at(3), "how": "tool", "cwd": "/work/town-study"}]


def test_a_skill_load_without_a_prefix_takes_the_next_replys_plugin(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.skill("review")
    s.attribution = ("review", "kit")
    s.reply()
    load = _main(s)["loads"][0]
    assert load["skill"] == "kit:review" and load["plugin_from_attr"] is True


def test_a_typed_load_with_skill_text(tmp_path):
    s = FakeSession(tmp_path)
    uid = s.typed("/kit:review", attribution=False)      # 1, and its skill text 2
    s.reply()
    loads = _main(s)["loads"]
    assert loads == [{"uuid": uid, "alt": f"typed:kit:review@{at(1)}", "skill": "kit:review",
                      "plugin_from_attr": False, "turn": 0, "seq": 1, "time": at(1), "how": "typed",
                      "cwd": "/work/town-study"}]


def test_a_typed_load_known_only_by_attribution(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/review", skill_text=False)                 # no prefix, no skill text: attributionSkill marks it
    s.reply()
    s.human()
    s.reply()
    s.typed("/notes", skill_text=False, attribution=False)   # neither marker and no prefix: not a load
    s.reply()
    s.typed("/kit:sim", skill_text=False, attribution=False)  # neither marker, but a prefix: a load
    s.reply()
    assert [(x["skill"], x["turn"]) for x in _main(s)["loads"]] == [("review", 0), ("kit:sim", 3)]


def test_a_typed_name_without_a_prefix_gains_the_plugin_from_attribution(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/review", plugin="kit")
    s.reply()
    load = _main(s)["loads"][0]
    assert load["skill"] == "kit:review" and load["plugin_from_attr"] is True
    assert load["alt"] == f"typed:kit:review@{at(1)}"


def test_a_builtin_is_not_a_load(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply()                            # attributed to kit:review
    s.builtin("/compact")
    s.compact()
    s.human()
    s.reply()
    s.builtin("/model", stdout=True)
    s.human()
    s.attribution = ("kit:review", "kit")    # attribution carried into a later turn doesn't make /model a load
    s.reply()
    assert [x["skill"] for x in _main(s)["loads"]] == ["kit:review"]


def test_a_skill_call_in_an_inline_agent_is_not_a_load(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.side(tools=[{"type": "tool_use", "id": "toolu_side", "name": "Skill", "input": {"skill": "kit:review"}}])
    summary = _main(s)
    assert summary["loads"] == [] and summary["calls"] == []


def test_an_agent_calls_error_flag_comes_from_its_result(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                    # 1
    ok = s.agent("a1b2c3d4e5")                   # Agent call 2 (t2); the agent's first record (t3); result 3 (t4)
    bad = s.agent("a2b3c4d5e6", result=False)    # 4 (t5)
    s.result(bad.call, error=True)
    waiting = s.bash(result=False)
    calls = _main(s)["calls"]
    assert calls == [{"id": ok.call, "name": "Agent", "turn": 0, "seq": 2, "time": at(2), "error": False},
                     {"id": bad.call, "name": "Agent", "turn": 0, "seq": 4, "time": at(5), "error": True},
                     {"id": waiting, "name": "Bash", "turn": 0, "seq": 6, "time": at(8), "error": False}]


def test_a_question_to_the_person_keeps_its_answer_time_beside_the_call(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                                                         # t1
    s.reply(tools=[{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}])   # t2
    s.result("toolu_ask", dt=300)                                                     # t302: the person's answer
    s.reply(tools=[{"type": "tool_use", "id": "toolu_open", "name": "AskUserQuestion", "input": {}}])  # t303
    s.bash()                                                                          # t304, its result t305
    main = _main(s)
    calls = {c["id"]: c for c in main["calls"]}
    assert calls["toolu_ask"] == {"id": "toolu_ask", "name": "AskUserQuestion", "turn": 0, "seq": 2, "time": at(2),
                                  "error": False, "answered": at(302)}
    assert calls["toolu_open"]["answered"] is None                                   # not answered yet
    assert "answered" not in [c for c in main["calls"] if c["name"] == "Bash"][0]


def test_send_message_target_read(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.human()                            # turn 1
    call = s.send("a1b2c3d4e5")          # t4
    assert _main(s)["sends"] == [{"call": call, "to": "a1b2c3d4e5", "time": at(4), "turn": 1}]


def test_workflow_run_ids_read_from_its_result(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    w1 = s.workflow("wf_ab12-cd3")
    w2 = s.workflow("wf_ef34_gh5", as_blocks=True)
    assert _main(s)["workflows"] == [{"call": w1, "runs": ["wf_ab12-cd3"]}, {"call": w2, "runs": ["wf_ef34_gh5"]}]


def test_bash_windows_and_notices(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                    # t1
    b1 = s.bash()                                # t2, result t3
    b2 = s.bash(background=True)                 # t4, result t5
    b3 = s.bash(background=True)                 # t6, result t7
    b4 = s.bash(result=False)                    # t8
    s.notice(b3, attachment=True)                # t9: queued mid-turn
    s.reply()                                    # t10
    s.notice(b2)                                 # t11: opens turn 1
    s.notice(None, turn=False)                   # t12: no id, in no list
    s.reply()                                    # t13
    summary = _main(s)
    assert summary["bash"] == [
        {"call": b1, "start": at(2), "result": at(3), "notice": None, "turn": 0},
        {"call": b2, "start": at(4), "result": at(5), "notice": at(11), "turn": 0},
        {"call": b3, "start": at(6), "result": at(7), "notice": at(9), "turn": 0},
        {"call": b4, "start": at(8), "result": None, "notice": None, "turn": 0}]
    assert summary["notices"] == [
        {"call": b3, "time": at(9), "turn": 0, "batch": False, "attachment": True},
        {"call": b2, "time": at(11), "turn": 1, "batch": True, "attachment": False}]


def test_a_notice_queued_before_a_marker_is_in_the_batch(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    b = s.bash(background=True)
    s.reply()                                    # t4
    s.notice(b, attachment=True)                 # t5
    s.notice(b)                                  # t6
    s.reply()
    summary = _main(s)
    assert [(n["turn"], n["batch"], n["attachment"]) for n in summary["notices"]] == [(1, True, True),
                                                                                    (1, True, False)]
    assert summary["bash"][0]["notice"] == at(5)                 # the first notice naming the call


def test_agent_results_map_an_agent_id_to_its_call(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    old = s.agent("a1b2c3d4e5", tool_use_id=False)       # the id only in the result's text
    new = s.agent("a2b3c4d5e6")                          # toolUseResult.agentId
    fg = s.agent("a3c4d5e6f7", background=False, tool_use_id=False, result=False)
    s.result(fg.call, as_blocks=True, text="Report: see agentId: a3c4d5e6f7 (to continue). Also agentId: a9999999")
    assert _main(s)["agent_results"] == {"a1b2c3d4e5": old.call, "a2b3c4d5e6": new.call,
                                         "a3c4d5e6f7": fg.call}


def test_last_is_the_latest_timestamp(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()                            # t2
    s.back(30)
    s.reply()
    s.system(late=500)
    assert _main(s)["last"] == at(2)


def test_the_attribution_tally(tmp_path):
    s = FakeSession(tmp_path)
    s.typed("/kit:review")
    s.reply()
    s.reply(blocks=2)
    s.human()
    s.reply()
    assert _main(s)["attribution"] == [{"turn": 0, "skill": "kit:review", "count": 3}]


def test_a_fork_record_in_a_main_file_is_ignored(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.raw('{"type":"fork-context-ref","ref":{"type":"user"}}')          # passes the prefilter, then ignored
    s.reply()
    summary = _main(s)
    assert summary["bad_lines"] == 0 and summary["records"] == 2


# -- Task 5: agent files (spec §3 "The source", §4 "Agents and segments"; plan point 5) -----------------------------

def _agent(s, agent):
    import lit_sessions
    s.write()
    return lit_sessions.parse_agent(s.agent_path(agent))


def test_coordinator_records_split_an_agent_into_segments(tmp_path):
    import lit_sessions
    s = FakeSession(tmp_path)
    s.human()                                # t1
    ag = s.agent("a1b2c3d4e5")               # the call t2; the agent's first record t3; the result t4
    m1 = ag.reply()                          # t5
    b = ag.bash(background=True)             # t6, its result t7
    ag.coordinator(dt=3600)                  # t3607: a SendMessage continuation
    ag.notice(b)                             # t3608: the background command's notice, in segment 1
    m2 = ag.reply()                          # t3609
    c = ag.send("a2b3c4d5e6")                # t3610, its result t3611
    ag.coordinator(dt=600)                   # t4211
    m3 = ag.reply()                          # t4212
    summary = _agent(s, "a1b2c3d4e5")
    assert {k: summary[k] for k in ("kind", "format", "agent", "session", "tool_use_id", "parent", "workflow",
                                    "meta", "bad_lines", "records", "last")} == {
        "kind": "agent", "format": lit_sessions.FORMAT, "agent": "a1b2c3d4e5", "session": "s-0001",
        "tool_use_id": ag.call, "parent": None, "workflow": None, "meta": True, "bad_lines": 0, "records": 11,
        "last": at(4212)}
    segs = summary["segments"]
    assert [(g["n"], g["start"], g["end"]) for g in segs] == [(0, at(3), at(7)), (1, at(3607), at(3611)),
                                                              (2, at(4211), at(4212))]
    assert [[r["id"] for r in g["requests"]] for g in segs][0][0] == m1
    assert m2 in [r["id"] for r in segs[1]["requests"]] and [r["id"] for r in segs[2]["requests"]] == [m3]
    assert {k for g in segs for r in g["requests"] for k in r} == {"id", "model", "in", "cw", "cr", "out",
                                                                    "fork_copy"}
    assert segs[0]["calls"] == [{"id": b, "name": "Bash", "time": at(6), "error": False}]
    assert segs[0]["bash"] == [{"call": b, "start": at(6), "result": at(7), "notice": at(3608)}]
    assert segs[1]["notices"] == [{"call": b, "time": at(3608), "attachment": False}]
    assert segs[1]["sends"] == [{"call": c, "to": "a2b3c4d5e6", "time": at(3610)}]
    assert segs[2]["calls"] == [] and segs[2]["sends"] == []


def test_a_fork_copy_is_marked_and_left_out_of_the_span(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                                # t1
    parent = s.reply()                       # t2: the response the fork copies
    ag = s.agent("a1b2c3d4e5")               # t3, its first record t4, the result t5
    s.back(3600)
    ag.fork_copy(parent, dt=1)               # the copy, an hour before
    s.back(-3600)
    own = ag.reply()                         # t7
    summary = _agent(s, "a1b2c3d4e5")
    seg = summary["segments"][0]
    assert (seg["start"], seg["end"]) == (at(4), at(7))
    assert [(r["id"], r["fork_copy"]) for r in seg["requests"]] == [(parent, True), (own, False)]
    assert summary["bad_lines"] == 0


def test_a_fork_copys_tool_calls_are_not_the_agents(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    ag = s.agent("a1b2c3d4e5")
    ag.raw('{"type":"fork-context-ref","sessionId":"s-0001"}')
    ag.record({"message": {"id": "msg_p", "model": "claude-opus-5-5", "role": "assistant",
                           "content": [{"type": "tool_use", "id": "toolu_parent", "name": "Agent", "input": {}}],
                           "usage": {"output_tokens": 3}}}, type_="assistant")
    ag.reply()
    seg = _agent(s, "a1b2c3d4e5")["segments"][0]
    assert seg["calls"] == [] and seg["requests"][0]["fork_copy"] is True


def test_missing_and_broken_meta_json(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.agent("a1b2c3d4e5", meta=False).reply()
    s.agent("a2b3c4d5e6").reply()
    s.agent("a3c4d5e6f7").reply()
    s.write()
    s.agent_path("a2b3c4d5e6").with_name("agent-a2b3c4d5e6.meta.json").write_text("{not json")
    s.agent_path("a3c4d5e6f7").with_name("agent-a3c4d5e6f7.meta.json").write_text("[1, 2]")
    import lit_sessions
    for agent in ("a1b2c3d4e5", "a2b3c4d5e6", "a3c4d5e6f7"):
        summary = lit_sessions.parse_agent(s.agent_path(agent))
        assert (summary["meta"], summary["tool_use_id"], summary["parent"]) == (False, None, None)
        assert len(summary["segments"]) == 1


def test_an_older_agents_meta_without_tool_use_id(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.agent("a1b2c3d4e5", tool_use_id=False).reply()
    summary = _agent(s, "a1b2c3d4e5")
    assert (summary["meta"], summary["tool_use_id"]) == (True, None)


def test_a_workflow_agents_run_id_comes_from_its_folder(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.workflow("wf_ab12-cd3")
    wf = s.workflow_agent("wf_ab12-cd3", "a3c4d5e6f7")
    wf.reply()
    summary = _agent(s, "a3c4d5e6f7")
    assert s.agent_path("a3c4d5e6f7").parent.name == "wf_ab12-cd3"
    assert (summary["workflow"], summary["session"], summary["tool_use_id"], summary["meta"]) == \
        ("wf_ab12-cd3", "s-0001", None, True)


def test_a_nested_agents_parent(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    ag = s.agent("a1b2c3d4e5")
    ag.reply()
    nested = ag.agent("a2b3c4d5e6")
    nested.reply()
    inner = _agent(s, "a2b3c4d5e6")
    assert (inner["parent"], inner["tool_use_id"]) == ("a1b2c3d4e5", nested.call)
    outer = _agent(s, "a1b2c3d4e5")["segments"][0]
    assert [c["id"] for c in outer["calls"]] == [nested.call]
    assert outer["agent_results"] == {"a2b3c4d5e6": nested.call}


def test_an_agent_files_bad_lines_and_workflows(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    ag = s.agent("a1b2c3d4e5")
    ag.raw('{"type":"assistant","message":')
    w = ag.workflow("wf_9z8y-x7")
    ag.notice(w, attachment=True)
    summary = _agent(s, "a1b2c3d4e5")
    seg = summary["segments"][0]
    assert summary["bad_lines"] == 1
    assert seg["workflows"] == [{"call": w, "runs": ["wf_9z8y-x7"]}]
    assert seg["notices"] == [{"call": w, "time": seg["notices"][0]["time"], "attachment": True}]
    assert seg["end"] < seg["notices"][0]["time"]                # a queued notice is in no span


def test_an_empty_agent_file_has_no_segments(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.agent("a1b2c3d4e5")
    s.write()
    s.agent_path("a1b2c3d4e5").write_text("")
    import lit_sessions
    summary = lit_sessions.parse_agent(s.agent_path("a1b2c3d4e5"))
    assert summary["segments"] == [] and summary["records"] == 0 and summary["last"] is None


def test_a_result_after_a_continuation_stays_with_its_calls_segment(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    ag = s.agent("a1b2c3d4e5")
    w = ag.workflow("wf_late-1", result=False)
    nested = ag.agent("a2b3c4d5e6", background=False, result=False)
    ag.coordinator(dt=60)
    ag.result(w)
    ag.result(nested.call)
    segs = _agent(s, "a1b2c3d4e5")["segments"]
    assert segs[0]["workflows"] == [{"call": w, "runs": ["wf_late-1"]}]
    assert segs[0]["agent_results"] == {"a2b3c4d5e6": nested.call}
    assert segs[1]["workflows"] == [] and segs[1]["agent_results"] == {}


# -- Task 16: working time, from Claude Code's turn_duration records (spec §3, §4 "Time") ----------------------------

def test_the_fake_writes_a_turn_duration_at_the_clock(tmp_path):
    s = FakeSession(tmp_path)
    s.human()                            # t1
    s.duration(1234)
    s.reply()                            # t2
    recs = [json.loads(line) for line in _lines(s.write())]
    assert {k: recs[1][k] for k in ("type", "subtype", "durationMs")} == {
        "type": "system", "subtype": "turn_duration", "durationMs": 1234}
    assert recs[1]["timestamp"] == recs[0]["timestamp"] and recs[2]["timestamp"] > recs[1]["timestamp"]


def test_working_ms_is_summed_per_turn_and_none_without_a_record(tmp_path):
    import lit_sessions
    s = FakeSession(tmp_path)
    s.human()                            # turn 0
    s.reply()
    s.duration(4000)
    s.human()                            # turn 1: no turn_duration (an older Claude Code, say)
    s.reply()
    s.notice("toolu_x")                  # turn 2: two records, summed; a float is kept whole
    s.reply()
    s.duration(1500)
    s.duration(250.0)
    ag = s.agent("a1b2c3d4e5")
    ag.reply()
    ag.duration(900)                     # an agent's file has no turns: not read, and not a bad line
    summary = _main(s)
    assert [t["working_ms"] for t in summary["turns"]] == [4000, None, 1750]
    assert summary["records"] == 8 and summary["bad_lines"] == 0 and summary["last"] == at(9)
    agent = lit_sessions.parse_agent(s.agent_path("a1b2c3d4e5"))
    assert agent["bad_lines"] == 0 and agent["records"] == 2


def test_a_bad_turn_duration_is_a_bad_line(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.duration("ten")
    s.duration(True)
    s.duration(-5)
    s.duration(None)
    s.record({"subtype": "turn_duration"}, type_="system")                            # no durationMs
    s.raw('{"type":"system","subtype":"turn_duration","durationMs":NaN}')
    s.raw('{"type":"system","subtype":"turn_duration","durationMs":Infinity}')
    s.raw('{"type":"system","subtype":"turn_duration","durationMs":')                # cut short
    s.duration(3000)
    s.record({"subtype": "informational", "content": "turn_duration"}, type_="system")   # another subtype
    summary = _main(s)
    assert summary["turns"][0]["working_ms"] == 3000
    assert summary["bad_lines"] == 8 and summary["records"] == 2


def test_a_turn_duration_goes_to_the_turn_open_when_it_is_read(tmp_path):
    s = FakeSession(tmp_path)
    s.duration(100)                      # before the first turn: turn -1
    s.human()                            # turn 0
    s.reply()
    s.interrupt()                        # in the next batch, but the previous turn's
    s.duration(2000)                     # read with only turn 0's records waiting: turn 0
    s.human()                            # turn 1's marker
    s.duration(300)                      # read after it, before turn 1's first reply: turn 1
    s.reply()
    s.interrupt()
    s.duration(50)                       # at the end of the file, after a record that opens no turn: turn 1
    summary = _main(s)
    assert [(t["i"], t["working_ms"]) for t in summary["turns"]] == [(-1, 100), (0, 2000), (1, 350)]
    assert [t["kind"] for t in summary["turns"]] == ["other", "person", "person"]


def test_a_turn_duration_spaced_or_in_a_spaced_file_is_read(tmp_path):
    s = FakeSession(tmp_path)
    s.human()
    s.reply()
    s.raw('{"type": "system", "subtype": "turn_duration", "durationMs": 700}')
    assert _main(s)["turns"][0]["working_ms"] == 700


def test_summaries_are_json_and_hold_no_text(tmp_path):
    import lit_sessions
    s = FakeSession(tmp_path)
    s.human("ZEBRA-7731 please")
    call = s.bash(result=False)
    s.result(call, text="ZEBRA-7731 output")
    s.record({"message": {"id": "msg_z", "model": "claude-opus-5-5", "role": "assistant",
                          "content": [{"type": "text", "text": "ZEBRA-7731 reply"}], "usage": {"output_tokens": 1}}},
             type_="assistant")
    ag = s.agent("a1b2c3d4e5", result=False)
    s.result(ag.call, text="ZEBRA-7731 report agentId: a1b2c3d4e5")
    ag.record({"message": {"role": "user", "content": "ZEBRA-7731 task"}})
    ag.reply()
    main = s.write()
    for summary in (lit_sessions.parse_main(main), lit_sessions.parse_agent(s.agent_path("a1b2c3d4e5"))):
        text = json.dumps(summary)
        assert "ZEBRA" not in text and '"_sink"' not in text and '"_result"' not in text
