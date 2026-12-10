"""`lit usage --run` (lit usage spec §8, plan Task 13): a lit run's commands matched to the Bash calls that ran them,
and the turns and agent segments counted. Every session file here is invented by claude_fake under tmp_path;
LIT_CLAUDE_PROJECTS points at it."""
import json
import os
import time
from datetime import timedelta

import pytest

import claude_fake
from claude_fake import FakeSession

HEAD = "| Date | Where | Skill run | Working | Elapsed | New input | Cache read | Output |"


@pytest.fixture
def projects(tmp_path, monkeypatch):
    root = tmp_path / "claude-projects"
    root.mkdir()
    monkeypatch.setenv("LIT_CLAUDE_PROJECTS", str(root))
    return root


@pytest.fixture(autouse=True)
def utc():
    """Local time is UTC for the test (plan point 14); the process's zone is restored after it."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


@pytest.fixture
def proj(tmp_path):
    """A git project, town-study, holding a lit run at lit/run1."""
    p = tmp_path / "town-study"
    (p / ".git").mkdir(parents=True)
    run = p / "lit" / "run1"
    run.mkdir(parents=True)
    (run / "plan.md").write_text("# Plan\n")
    return p.resolve()


def at(n: float) -> str:
    return (claude_fake.START + timedelta(seconds=n)).isoformat(timespec="milliseconds")


def _session(projects, proj, **kw):
    return FakeSession(projects, project=str(proj), **kw)


def _commands(proj, *cmds):
    """commands.jsonl for (start, end, session) triples, in seconds after the fake's start; end None leaves the
    command unfinished; session defaults to s-0001."""
    lines = []
    for n, cmd in enumerate(cmds):
        start, end, session = (*cmd, "s-0001")[:3]
        lines.append({"id": f"c{n}", "event": "start", "command": "search", "start": at(start), "session": session})
        if end is not None:
            lines.append({"id": f"c{n}", "event": "end", "end": at(end), "seconds": end - start, "waited": 0,
                          "exit": 0})
    (proj / "lit" / "run1" / "commands.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))


def _run(capsys, proj, *more):
    import lit_cli
    code = lit_cli.main(["usage", "--run", str(proj / "lit" / "run1"), *more])
    got = capsys.readouterr()
    return code, got.out, got.err


def _rows(out):
    """The table's rows, as lists of cells, without the header and the totals row."""
    lines = [line for line in out.splitlines() if line.startswith("| ") and line != HEAD]
    return [line[2:-2].split(" | ") for line in lines if not line.startswith("| Total ")]


def _notes(out):
    return out.split("## Notes\n\n", 1)[1].splitlines() if "## Notes" in out else []


def test_a_command_in_a_persons_approval_turn_is_counted(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, skill text t2
    s.reply()                            # t3
    s.human("yes, go ahead")             # t4: the person's turn, no run's
    call = s.bash(result=False)          # t5
    s.result(call, dt=20)                # t25
    s.reply()                            # t26
    s.write()
    _commands(proj, (6, 20))
    code, out, err = _run(capsys, proj)
    assert code == 0 and err == ""
    assert out == ("# Time and tokens for lit run run1\n\n"
                   "1 command placed in 1 turn and 0 agent segments (0 commands not placed).\n\n"
                   f"{HEAD}\n|---|---|---|---:|---:|---:|---:|---:|\n"
                   "| 2026-12-01 09:00 | turn | (none) | 22s | 22s | 202 | 2.0k | 20 |\n"
                   "| Total |  |  | 22s | 22s | 202 | 2.0k | 20 |\n")


def test_an_agents_command_after_its_runs_turn_ended(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # t3; the agent's first record t4; the call's result t5
    s.reply()                            # t6
    s.human()                            # t7: the run's turn ends
    s.reply()                            # t8
    call = ag.bash(result=False)         # t9, in the agent's file
    ag.result(call, dt=10)               # t19
    ag.reply()                           # t20
    s.write()
    _commands(proj, (10, 15))
    out = _run(capsys, proj)[1]
    assert "1 command placed in 0 turns and 1 agent segment (0 commands not placed)." in out
    assert _rows(out) == [["2026-12-01 09:00", "agent", "lit:search", "16s", "16s", "202", "2.0k", "20"]]


def test_a_background_command_whose_window_ends_at_its_notice(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(background=True)       # t3, its result t4
    s.reply()                            # t5
    s.notice(call, dt=60)                # t65: the notice turn (it joins the run, but holds no command)
    s.reply()                            # t66
    s.write()
    _commands(proj, (6, 50))
    out = _run(capsys, proj)[1]
    assert _rows(out) == [["2026-12-01 09:00", "turn", "lit:search", "4s", "4s", "202", "2.0k", "20"]]


def test_a_foreground_call_moved_to_the_background(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=5)                 # t8: moved to the background
    s.reply()                            # t9
    s.notice(call, dt=60)                # t69
    s.reply()                            # t70
    s.write()
    _commands(proj, (4, 30))             # ends after the result: only the window to the notice holds it
    out = _run(capsys, proj)[1]
    assert "1 command placed in 1 turn " in out and _notes(out) == []


def test_a_call_with_no_result_or_notice_ends_at_the_end_of_its_file(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    s.bash(result=False)                 # t3
    s.reply(dt=5)                        # t8: the file's last record
    s.write()
    _commands(proj, (4, 6), (20, 25))    # the second ran after the session ended
    out = _run(capsys, proj)[1]
    assert "1 command placed in 1 turn and 0 agent segments (1 command not placed)." in out
    assert _notes(out) == ["- commands not placed: 1",
                           "- Bash calls with no result or notice (their window runs to the end of the file): 1"]


def test_a_chained_command_goes_to_the_background_call(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    bg = s.bash(background=True)         # t3, its result t4
    s.reply()                            # t5
    s.human()                            # t6: the person's turn
    fg = s.bash(result=False)            # t7
    s.result(fg, dt=5)                   # t12
    s.reply()                            # t13
    s.notice(bg, dt=60)                  # t73
    s.reply()                            # t74
    s.write()
    _commands(proj, (8, 14))             # `lit search … && lit verify`: starts during fg, ends after its result
    out = _run(capsys, proj)[1]
    assert [r[:3] for r in _rows(out)] == [["2026-12-01 09:00", "turn", "lit:search"]]
    assert _notes(out) == []


def test_overlapping_result_windows_take_the_latest_started(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # t3, t4, t5
    a_call = ag.bash(result=False)       # t6, in the agent's file
    s.reply()                            # t7
    s.human()                            # t8: the person's turn
    m_call = s.bash(result=False)        # t9
    s.result(m_call, dt=5)               # t14
    ag.result(a_call, dt=5)              # t19
    ag.reply()                           # t20
    s.reply()                            # t21
    s.write()
    _commands(proj, (10, 12))
    out = _run(capsys, proj)[1]
    assert [r[:3] for r in _rows(out)] == [["2026-12-01 09:00", "turn", "(none)"]]
    assert _notes(out) == ["- commands more than one Bash call could hold (the latest-started was taken): 1"]


def test_a_result_window_beats_a_later_notice_window(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # t3, t4, t5
    a_call = ag.bash(result=False)       # t6, in the agent's file
    s.reply()                            # t7
    s.human()                            # t8
    bg = s.bash(background=True)         # t9, its result t10
    ag.result(a_call, dt=10)             # t20
    ag.reply()                           # t21
    s.reply()                            # t22
    s.notice(bg, dt=60)                  # t82
    s.reply()
    s.write()
    _commands(proj, (11, 15))            # both hold it; the background call started later
    out = _run(capsys, proj)[1]
    assert [r[:3] for r in _rows(out)] == [["2026-12-01 09:00", "agent", "lit:search"]]
    assert _notes(out) == ["- commands more than one Bash call could hold (the latest-started was taken): 1"]


def test_an_unfinished_command_matches_on_its_start(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13 (the command was killed)
    s.reply()                            # t14
    s.write()
    _commands(proj, (5, None), (20, None))
    out = _run(capsys, proj)[1]
    assert "1 command placed in 1 turn and 0 agent segments (1 command not placed)." in out


def test_notices_in_a_counted_turn_add_the_segments_they_report(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # t3; the agent's first record t4; the call's result t5
    ag.reply()                           # t6
    other = s.agent("a2b3c4d5e6")        # t7, t8, t9
    other.reply()                        # t10
    s.reply()                            # t11
    s.human()                            # t12: the person's turn
    send = s.send("a2b3c4d5e6")          # t13, its result t14
    other.coordinator()                  # t15: the segment that send started
    other.reply()                        # t16
    s.reply()                            # t17
    s.notice(ag.call)                    # t18: a notice turn (it joins the run) that runs a command
    call = s.bash(result=False)          # t19
    s.notice(send, attachment=True)      # t20: the send's notice, queued while busy, arrives in the counted turn
    s.result(call, dt=10)                # t30
    s.reply()                            # t31
    s.write()
    _commands(proj, (21, 28))
    out = _run(capsys, proj)[1]
    assert "1 command placed in 1 turn and 2 agent segments" in out
    assert [r[1:5] for r in _rows(out)] == [["agent", "lit:search", "2s", "2s"],    # a1b2c3d4e5's first segment
                                            ["agent", "(none)", "1s", "1s"],        # a2b3c4d5e6's second, the send's
                                            ["turn", "lit:search", "13s", "13s"]]


def test_agents_started_in_a_counted_turn_count_their_first_segments(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13
    ag = s.agent("a1b2c3d4e5")           # t14, agent t15, result t16
    nested = ag.agent("a2b3c4d5e6")      # nested, in the agent's first segment
    nested.reply()
    ag.reply()
    s.workflow("wf_ab12-cd3")            # its run's agents
    s.workflow_agent("wf_ab12-cd3", "a3c4d5e6f7").reply()
    s.workflow_agent("wf_ab12-cd3", "a4d5e6f7a8").reply()
    s.reply()
    s.human()
    s.reply()
    ag.coordinator()                     # a later segment, not started in the counted turn
    ag.reply()
    s.write()
    _commands(proj, (4, 10))
    out = _run(capsys, proj)[1]
    assert "1 command placed in 1 turn and 4 agent segments" in out
    assert [r[1] for r in _rows(out)] == ["turn", "agent", "agent", "agent", "agent"]


def test_a_turn_shows_its_working_time_and_a_segment_its_span_in_both(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, skill text t2
    s.reply(tools=[{"type": "tool_use", "id": "toolu_ask", "name": "AskUserQuestion", "input": {}}])   # t3
    s.result("toolu_ask", dt=120)        # t123: the person's answer
    call = s.bash(result=False)          # t124
    s.result(call, dt=10)                # t134
    ag = s.agent("a1b2c3d4e5")           # t135; the agent's first record t136; the call's result t137
    ag.reply(dt=5)                       # t142
    s.reply()                            # t143
    s.duration(20000)                    # Claude Code's 20s leaves out the two minutes' answer
    s.write()
    _commands(proj, (125, 130))
    out = _run(capsys, proj)[1]
    assert "1 command placed in 1 turn and 1 agent segment " in out
    assert _rows(out) == [["2026-12-01 09:00", "turn", "lit:search", "20s", "2m 22s", "404", "4.0k", "40"],
                          ["2026-12-01 09:02", "agent", "lit:search", "6s", "6s", "101", "1.0k", "10"]]
    assert "| Total |  |  | 26s | 2m 28s | 505 | 5.0k | 50 |" in out


def test_a_command_without_a_session_id_matches_by_cwd(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13
    s.reply()                            # t14
    s.write()
    elsewhere = FakeSession(projects, project="/work/elsewhere", session="s-0002",
                            folder=claude_fake.folder_name(str(proj)))     # in the project's folder, another cwd
    elsewhere.typed("/kit:review")       # t1, t2
    later = elsewhere.bash(result=False)  # t3
    elsewhere.result(later, dt=10)
    elsewhere.reply()
    elsewhere.write()
    _commands(proj, (5, 8, None))
    out = _run(capsys, proj)[1]
    assert [r[:3] for r in _rows(out)] == [["2026-12-01 09:00", "turn", "lit:search"]]
    assert _notes(out) == []


def test_a_session_started_above_the_project_is_read_for_a_command_without_a_session_id(projects, proj, capsys):
    s = _session(projects, proj, folder=claude_fake.folder_name(str(proj.parent)))   # started one folder up
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13
    s.reply()                            # t14
    s.write()
    _commands(proj, (5, 8, None))
    out = _run(capsys, proj)[1]
    assert _rows(out) == [["2026-12-01 09:00", "turn", "lit:search", "13s", "13s", "202", "2.0k", "20"]]


def _edit_entry(path, edit):
    """Changes the summary in a session file's cache entry (a dev build's schema, a hand edit): edit(summary)."""
    import lit_paths
    import lit_usage
    entry_path = lit_paths.cache_dir() / "usage" / lit_usage.cache_name(path)
    entry = json.loads(entry_path.read_text())
    edit(entry["summary"])
    entry_path.write_text(json.dumps(entry))


def _searched(projects, proj):
    """A session whose lit search call (t3 to t13) holds the command (5, 8)."""
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13
    s.reply()                            # t14
    s.write()
    return s


@pytest.mark.parametrize("key", ["turns", "bash", "notices", "last"])
def test_a_bad_cache_entry_is_listed_and_the_other_sessions_are_matched(projects, proj, capsys, key):
    _searched(projects, proj)
    bad = _session(projects, proj, session="s-0002", start=claude_fake.START + timedelta(hours=1))
    bad.typed("/kit:review")
    bad.bash()
    bad.reply()
    bad.write()
    _commands(proj, (5, 8, None))
    _run(capsys, proj)
    bad.path.unlink()
    _edit_entry(bad.path, lambda summary: summary.pop(key))   # "bash", "notices", "last": only matching reads them
    code, out, err = _run(capsys, proj)
    assert code == 0 and err == ""
    assert [r[:3] for r in _rows(out)] == [["2026-12-01 09:00", "turn", "lit:search"]]
    assert _notes(out)[0] == "- in the folders read: unreadable files: 1 (s-0002.jsonl: KeyError)"


def test_an_agent_entry_whose_segment_lacks_its_bash_windows_is_listed(projects, proj, capsys):
    _searched(projects, proj)
    other = _session(projects, proj, session="s-0002", start=claude_fake.START + timedelta(hours=1))
    other.typed("/kit:review")
    ag = other.agent("a1b2c3d4e5")
    ag.bash()
    ag.reply()
    other.reply()
    other.write()
    _commands(proj, (5, 8, None))
    _run(capsys, proj)
    _edit_entry(other.agent_path("a1b2c3d4e5"), lambda summary: summary["segments"][0].pop("bash"))
    code, out, err = _run(capsys, proj)
    assert code == 0 and err == ""
    assert [r[:3] for r in _rows(out)] == [["2026-12-01 09:00", "turn", "lit:search"]]
    assert _notes(out)[0] == "- in the folders read: unreadable files: 1 (s-0002.jsonl: KeyError)"


def test_an_unreadable_main_file_with_a_bad_agent_entry_is_listed(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    ag = s.agent("a1b2c3d4e5")           # the call t3, the agent's first record t4, the result t5
    call = ag.bash(result=False)         # t6, in the agent's file
    ag.result(call, dt=5)                # t11
    ag.reply()                           # t12
    s.reply()                            # t13
    s.write()
    _commands(proj, (7, 9))
    assert [r[:3] for r in _rows(_run(capsys, proj)[1])] == [["2026-12-01 09:00", "agent", "lit:search"]]
    _edit_entry(s.agent_path("a1b2c3d4e5"), lambda summary: summary.pop("segments"))
    s.path.unlink()
    s.path.mkdir()                       # the main file can't be read now, and its entry no longer fits it
    code, out, err = _run(capsys, proj)
    assert code == 0 and err == ""
    assert _rows(out) == [] and "(1 command not placed)" in out
    assert _notes(out)[0] == ("- in the folders read: unreadable files: 2 (s-0001.jsonl: IsADirectoryError, "
                              "s-0001/subagents: KeyError)")


def test_a_session_above_the_project_with_an_unrelated_call_takes_no_command(projects, tmp_path, capsys):
    home = tmp_path.resolve() / "u"
    proj = home / "work" / "town-study"
    (proj / ".git").mkdir(parents=True)
    (proj / "lit" / "run1").mkdir(parents=True)
    (proj / "lit" / "run1" / "plan.md").write_text("# Plan\n")
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3: lit search
    s.result(call, dt=20)                # t23
    s.reply()                            # t24
    s.write()
    other = FakeSession(projects, project=str(home), session="s-0002", start=claude_fake.START + timedelta(seconds=4))
    other.human()                        # t5, in the home folder: other work
    long = other.bash(result=False)      # t6: a long build, started later than lit search's call
    other.result(long, dt=60)
    other.reply()
    other.write()
    _commands(proj, (10, 12, None))
    out = _run(capsys, proj)[1]
    assert _rows(out) == [["2026-12-01 09:00", "turn", "lit:search", "23s", "23s", "202", "2.0k", "20"]]


def test_a_session_started_at_a_repo_root_matches_from_its_worktree_turns(projects, tmp_path, capsys):
    repo = tmp_path.resolve() / "repo"
    tree = repo / ".claude" / "worktrees" / "feat"
    (tree / "lit" / "run1").mkdir(parents=True)
    (repo / ".git").mkdir()
    (tree / ".git").write_text("gitdir: ../../../.git/worktrees/feat\n")
    (tree / "lit" / "run1" / "plan.md").write_text("# Plan\n")
    s = FakeSession(projects, project=str(repo))   # its folder is named after the repo's root
    s.human()                            # t1, at the repo's root
    s.reply()                            # t2
    s.project = str(tree)                # then in the worktree
    s.typed("/lit:search")               # t3, t4
    call = s.bash(result=False)          # t5
    s.result(call, dt=10)                # t15
    s.reply()                            # t16
    s.write()
    _commands(tree, (6, 8, None))
    out = _run(capsys, tree)[1]
    assert _rows(out) == [["2026-12-01 09:00", "turn", "lit:search", "13s", "13s", "202", "2.0k", "20"]]


def test_a_copied_session_does_not_count_a_call_twice(projects, proj, capsys):
    def build(s):
        s.typed("/lit:search")           # t1, t2
        call = s.bash(result=False)      # t3
        s.result(call, dt=10)            # t13
        s.reply()                        # t14
        return s.write()
    build(_session(projects, proj))
    build(_session(projects, proj, session="s-0002", ids="s-0001"))    # a resumed copy: the same records and ids
    _commands(proj, (5, 8, None))
    out = _run(capsys, proj)[1]
    assert _rows(out) == [["2026-12-01 09:00", "turn", "lit:search", "13s", "13s", "202", "2.0k", "20"]]
    assert _notes(out) == []


def test_a_session_in_another_project_folder_is_found_by_its_id(projects, proj, capsys):
    s = FakeSession(projects, project="/work/elsewhere", session="s-0002")
    s.typed("/kit:review")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13
    s.reply()                            # t14
    s.write()
    _commands(proj, (5, 8, "s-0002"))
    out = _run(capsys, proj)[1]
    assert _rows(out) == [["2026-12-01 09:00", "turn", "kit:review", "13s", "13s", "202", "2.0k", "20"]]


def test_since_drops_earlier_commands(projects, proj, capsys):
    s = _session(projects, proj)
    s.typed("/lit:search")               # t1, t2
    call = s.bash(result=False)          # t3
    s.result(call, dt=10)                # t13
    s.reply()                            # t14
    s.human(dt=86400)                    # a day later
    call = s.bash(result=False)
    s.result(call, dt=10)
    s.reply()
    s.write()
    _commands(proj, (5, 8), (86420, 86422))
    out = _run(capsys, proj, "--since", "2026-12-02")[1]
    assert "Since 2026-12-02. 1 command placed in 1 turn " in out
    assert [r[:3] for r in _rows(out)] == [["2026-12-02 09:00", "turn", "(none)"]]


def test_not_a_run(projects, proj, capsys):
    (proj / "lit" / "run1" / "plan.md").unlink()
    code, out, err = _run(capsys, proj)
    assert (code, out, err) == (2, "", "lit: usage: run1 isn't a lit run (no plan.md)\n")


def test_a_run_without_commands_jsonl(projects, proj, capsys):
    code, out, err = _run(capsys, proj)
    assert (code, err) == (0, "")
    assert out == "# Time and tokens for lit run run1\n\nNo command times in this run (made before lit 0.3.0).\n"


def test_a_missing_projects_folder(tmp_path, proj, monkeypatch, capsys):
    monkeypatch.setenv("LIT_CLAUDE_PROJECTS", str(tmp_path / "nowhere"))
    _commands(proj, (5, 8))
    code, out, err = _run(capsys, proj)
    assert (code, out) == (2, "")
    assert err == f"lit: usage: no Claude Code projects folder at {tmp_path / 'nowhere'}\n"
