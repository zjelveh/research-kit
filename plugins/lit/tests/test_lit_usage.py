"""lit_usage (lit usage spec §5, §6, §7): the projects folder, the scope, the cache, unreadable files and the report.
Every session file here is invented by claude_fake under tmp_path; LIT_CLAUDE_PROJECTS points at it."""
import json
import os
import time
from datetime import date, datetime, timedelta

import pytest

import claude_fake
from claude_fake import FakeSession


@pytest.fixture
def projects(tmp_path, monkeypatch):
    root = tmp_path / "claude-projects"
    root.mkdir()
    monkeypatch.setenv("LIT_CLAUDE_PROJECTS", str(root))
    return root


@pytest.fixture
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
def parses(monkeypatch):
    """Counts lit_sessions' parses, by kind."""
    import lit_sessions
    count = {"main": 0, "agent": 0}
    real_main, real_agent = lit_sessions.parse_main, lit_sessions.parse_agent

    def main(path):
        count["main"] += 1
        return real_main(path)

    def agent(path):
        count["agent"] += 1
        return real_agent(path)
    monkeypatch.setattr(lit_sessions, "parse_main", main)
    monkeypatch.setattr(lit_sessions, "parse_agent", agent)
    return count


def _one_run(root, project="/work/town-study", session="s-0001", skill="/kit:review", start=claude_fake.START,
             agent=False, **kw):
    s = FakeSession(root, project=project, session=session, start=start, **kw)
    s.typed(skill)
    if agent:
        ag = s.agent(agent if isinstance(agent, str) else "a1b2c3d4e5")
        ag.reply()
    s.reply()
    s.human()
    s.reply()
    s.write()
    return s


def _collect(root=None, **kw):
    import lit_usage
    return lit_usage.collect(lit_usage.project_root(lit_usage.Path(root)) if root is not None else None, **kw)


def _entries():
    import lit_paths
    folder = lit_paths.cache_dir() / "usage"
    return {p.name: p.read_bytes() for p in sorted(folder.glob("*.json"))} if folder.is_dir() else {}


# -- Task 9: the projects folder and the scope (spec §5) -----------------------------------------------------------

def test_projects_dir_order(monkeypatch, tmp_path):
    import lit_usage
    assert lit_usage.projects_dir() == lit_usage.Path.home() / ".claude" / "projects"
    assert str(lit_usage.Path.home()) == os.environ["HOME"]          # conftest's temporary HOME, never the real one
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    assert lit_usage.projects_dir() == tmp_path / "config" / "projects"
    monkeypatch.setenv("LIT_CLAUDE_PROJECTS", "~/elsewhere")
    assert lit_usage.projects_dir() == lit_usage.Path.home() / "elsewhere"


def test_norm_and_folder_matches():
    import lit_usage
    from pathlib import Path
    assert lit_usage.norm("/work/town_study") == "-work-town-study"
    assert lit_usage.folder_matches("-work-town-study", Path("/work/town_study"))
    assert lit_usage.folder_matches("-work-v1-2", Path("/work/v1.2"))
    assert lit_usage.folder_matches("-work-caf-", Path("/work/café"))
    assert lit_usage.folder_matches("-work-town-study-5fa0f7", Path("/work/town-study"))      # a hash suffix
    assert lit_usage.folder_matches("-work-town-study-old", Path("/work/town-study"))         # the cwd check decides
    assert not lit_usage.folder_matches("-work-town-studyx", Path("/work/town-study"))
    assert lit_usage.folder_matches("-work", Path("/work/town-study"))                        # a folder above it
    assert lit_usage.folder_matches("-work-town", Path("/work/town-study"))                   # maybe above: cwd decides
    assert not lit_usage.folder_matches("-wor", Path("/work/town-study"))
    assert not lit_usage.folder_matches("-work-town-s", Path("/work/town-study"))
    assert not lit_usage.folder_matches("-home", Path("/work/town-study"))


def test_a_sibling_folder_sharing_the_prefix_is_left_out_by_its_cwd(projects):
    _one_run(projects)
    _one_run(projects, project="/work/town-study-old", session="s-0002", skill="/lit:search")
    runs, found, notes = _collect("/work/town-study")
    assert [r["skill"] for r in runs] == ["kit:review"]
    assert sorted(found.sessions) == [("-work-town-study", "s-0001"), ("-work-town-study-old", "s-0002")]
    runs, found, notes = _collect(None)                     # --all
    assert sorted(r["skill"] for r in runs) == ["kit:review", "lit:search"]


def test_a_subfolder_session_and_odd_folder_names_are_read(projects):
    _one_run(projects, project="/work/town-study/analysis")
    _one_run(projects, project="/work/v1.2", session="s-0002", skill="/lit:search")
    _one_run(projects, project="/work/café", session="s-0003", skill="/kit:code")
    _one_run(projects, project="/work/town_study", session="s-0004", skill="/kit:sim",
             folder="-work-town-study-5fa0f7")
    assert sorted(r["skill"] for r in _collect("/work/town-study/")[0]) == ["kit:review"]
    assert [r["skill"] for r in _collect("/work/v1.2")[0]] == ["lit:search"]
    assert [r["skill"] for r in _collect("/work/café")[0]] == ["kit:code"]
    assert [r["skill"] for r in _collect("/work/town_study")[0]] == ["kit:sim"]


def test_a_session_started_in_a_folder_above_the_project_is_read(projects, tmp_path):
    base = tmp_path.resolve()
    repo = base / "repo"                                   # started at a repo's root, then into a worktree
    tree = repo / ".claude" / "worktrees" / "feat"
    tree.mkdir(parents=True)
    (repo / ".git").mkdir()
    (tree / ".git").write_text("gitdir: ../../../.git/worktrees/feat\n")
    _one_run(projects, project=str(tree), folder=claude_fake.folder_name(str(repo)))
    work = base / "work"                                   # started in a plain parent folder, then cd'd in
    (work / "town-study" / ".git").mkdir(parents=True)
    _one_run(projects, project=str(work / "town-study"), session="s-0002", skill="/lit:search",
             folder=claude_fake.folder_name(str(work)))
    _one_run(projects, project=str(work / "other"), session="s-0003", skill="/kit:code",
             folder=claude_fake.folder_name(str(work)))      # the same folder, another project: the cwd decides
    assert [r["skill"] for r in _collect(tree)[0]] == ["kit:review"]
    assert [r["skill"] for r in _collect(repo)[0]] == ["kit:review"]
    assert [r["skill"] for r in _collect(work / "town-study")[0]] == ["lit:search"]


def test_a_symlinked_root_finds_its_runs(projects, tmp_path):
    real = tmp_path / "real"
    (real / "analysis").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    _one_run(projects, project=str(real / "analysis"))
    runs, found, notes = _collect(link)
    assert [r["skill"] for r in runs] == ["kit:review"]


def test_the_default_scope_is_the_git_root_of_the_current_folder(projects, tmp_path, monkeypatch):
    import lit_usage
    proj = tmp_path / "town-study"
    (proj / ".git").mkdir(parents=True)
    (proj / "analysis").mkdir()
    _one_run(projects, project=str(proj))
    _one_run(projects, project="/work/other", session="s-0002", skill="/lit:search")
    monkeypatch.chdir(proj / "analysis")
    root = lit_usage.scope_root(False, None)
    assert root == proj.resolve()
    runs, found, notes = lit_usage.collect(root)
    assert [r["skill"] for r in runs] == ["kit:review"]
    assert lit_usage.scope_root(True, None) is None
    assert lit_usage.scope_root(False, tmp_path / "town-study" / "analysis") == proj.resolve()


# -- Task 9: the cache (spec §6) ---------------------------------------------------------------------------------

def test_the_cache_is_reused_when_nothing_changed(projects, parses):
    _one_run(projects, agent=True)
    first = _collect(None)[0]
    assert parses == {"main": 1, "agent": 1} and len(_entries()) == 2
    again = _collect(None)[0]
    assert parses == {"main": 1, "agent": 1}
    assert again == first


def test_the_cache_is_refreshed_after_an_append(projects, parses):
    s = _one_run(projects)
    before = _collect(None)[0]
    s.skill("lit:search")
    s.reply()
    s.write()
    after = _collect(None)[0]
    assert parses["main"] == 2
    assert [r["skill"] for r in before] == ["kit:review"]
    assert [r["skill"] for r in after] == ["kit:review", "lit:search"]


def test_the_cache_is_refreshed_when_a_meta_json_appears_late(projects, parses):
    s = FakeSession(projects)
    s.typed("/kit:review")
    ag = s.agent("a1b2c3d4e5", meta=False)
    ag.reply()
    s.reply()
    s.write()
    runs, found, notes = _collect(None)
    assert notes["agent files without meta.json"] == 1 and parses["agent"] == 1
    path = s.agent_path("a1b2c3d4e5")
    path.with_name("agent-a1b2c3d4e5.meta.json").write_text(json.dumps(ag.meta_json()))   # only the meta is new
    runs, found, notes = _collect(None)
    assert parses["agent"] == 2 and parses["main"] == 1
    assert not notes["agent files without meta.json"]
    assert runs[0]["segments"] == [["a1b2c3d4e5", 0]]


def test_a_deleted_session_files_runs_are_still_reported_and_marked(projects, monkeypatch):
    import lit_store
    _one_run(projects)
    gone = _one_run(projects, session="s-0002", skill="/lit:search", agent="a2b3c4d5e6",
                    start=claude_fake.START + timedelta(hours=2))
    _collect(None)
    gone.path.unlink()
    for p in sorted(gone.dir.joinpath("s-0002").rglob("*"), reverse=True):
        p.rmdir() if p.is_dir() else p.unlink()
    gone.dir.joinpath("s-0002").rmdir()
    runs, found, notes = _collect(None)
    assert [(r["skill"], r["gone"]) for r in runs] == [("kit:review", False), ("lit:search", True)]
    assert runs[1]["segments"] == [["a2b3c4d5e6", 0]]                 # its agent's entry is kept too
    marked = [json.loads(b) for b in _entries().values()]
    assert sorted(e["gone"] for e in marked) == [False, True, True]
    writes = []
    monkeypatch.setattr(lit_store, "atomic", lambda path, text: writes.append(path))
    assert [r["skill"] for r in _collect(None)[0]] == ["kit:review", "lit:search"]
    assert writes == []                                                # marked once
    assert [r["skill"] for r in _collect("/work/elsewhere")[0]] == []  # a gone run outside the scope isn't read


def test_a_deleted_main_files_agent_files_that_remain_are_still_read(projects, parses):
    import lit_usage
    s = FakeSession(projects)
    s.typed("/kit:review")
    s.reply()
    one = s.agent("a1b2c3d4e5", inp=0, cw=5000, cr=0, out=500)
    one.reply(inp=0, cw=7000, cr=0, out=700)
    two = s.agent("a2b3c4d5e6", inp=0, cw=50, cr=0, out=5)
    two.reply(inp=0, cw=11, cr=0, out=13)
    s.reply()
    s.write()
    before = lit_usage.numbers(_collect(None)[0][0])
    assert before["agents"]["new"] == 7011 and parses == {"main": 1, "agent": 2}
    s.path.unlink()                                   # the main file goes; subagents/ stays
    s.agent_path("a2b3c4d5e6").unlink()               # but for one agent's file: its cache entry is used
    runs, found, notes = _collect(None)
    (run,) = runs
    assert run["gone"] is True and run["missing_agents"] == 0
    assert sorted(run["segments"]) == [["a1b2c3d4e5", 0], ["a2b3c4d5e6", 0]]
    assert lit_usage.numbers(run)["agents"] == before["agents"]
    assert parses == {"main": 1, "agent": 2}          # the remaining agent file came from the cache


def test_a_version_change_reparses_files_and_keeps_a_gone_files_old_entry(projects, parses, monkeypatch):
    import lit_sessions
    _one_run(projects)
    gone = _one_run(projects, session="s-0002", skill="/lit:search")
    _collect(None)
    gone.path.unlink()
    before = _entries()
    monkeypatch.setattr(lit_sessions, "FORMAT", lit_sessions.FORMAT + 1)
    runs, found, notes = _collect(None)
    assert parses["main"] == 3                                        # s-0001 read again; s-0002's file is gone
    assert [r["skill"] for r in runs] == ["kit:review"]
    assert found.old_kept == 1
    after = _entries()
    kept = [name for name in before if json.loads(before[name])["path"] == str(gone.path)]
    assert len(kept) == 1 and after[kept[0]] == before[kept[0]]       # kept on disk, unchanged
    assert set(after) == set(before)


def _break_entry(path, key="turns"):
    """The cache entry of a session file, with `key` taken out of its summary (a dev build's schema, a hand edit)."""
    import lit_paths
    import lit_usage
    entry_path = lit_paths.cache_dir() / "usage" / lit_usage.cache_name(path)
    entry = json.loads(entry_path.read_text())
    del entry["summary"][key]
    entry_path.write_text(json.dumps(entry, separators=(",", ":")))


def test_the_format_is_3():
    import lit_sessions
    assert lit_sessions.FORMAT == 3          # the summary's schema changed during 0.3.0's build: turns' working_ms,
                                             # AskUserQuestion calls' answer times


def test_a_bad_cache_entry_lists_its_session_as_unreadable_and_the_rest_is_reported(projects, capsys):
    _one_run(projects)
    gone = _one_run(projects, session="s-0002", skill="/lit:search", start=claude_fake.START + timedelta(hours=2))
    _collect(None)
    gone.path.unlink()                                   # its entry is kept, and served as it is
    _break_entry(gone.path)
    code, out, err = _usage(capsys, "--all")
    assert code == 0 and err == ""
    assert "| kit:review |" in out and "lit:search" not in out
    assert "unreadable files: 1 (s-0002.jsonl: KeyError)" in out
    runs, found, notes = _collect(None)
    found.runs()                                         # asked twice, listed once
    assert found.unreadable == [("s-0002.jsonl", "KeyError")]


def test_the_cache_holds_no_text(projects):
    s = FakeSession(projects)
    s.typed("/kit:review")
    s.human("ZEBRA-7731 please look")
    call = s.bash(result=False)
    s.result(call, text="ZEBRA-7731 printed")
    s.record({"message": {"id": "msg_9001", "role": "assistant", "model": "claude-opus-5-5",
                          "content": [{"type": "text", "text": "ZEBRA-7731 is done"}],
                          "usage": {"input_tokens": 1, "output_tokens": 2}}}, type_="assistant")
    ag = s.agent("a1b2c3d4e5")
    ag.human("ZEBRA-7731 for the agent")
    ag.reply()
    s.write()
    _collect(None)
    entries = _entries()
    assert len(entries) == 2
    assert not any(b"ZEBRA" in body for body in entries.values())


def test_a_cache_folder_that_cant_be_written_warns_once(projects, tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("LIT_CACHE_DIR", str(blocker / "cache"))
    _one_run(projects, agent=True)
    runs, found, notes = _collect(None)
    assert [r["skill"] for r in runs] == ["kit:review"]
    err = capsys.readouterr().err
    assert err.count("lit: warning:") == 1 and "cache" in err and str(tmp_path) not in err


# -- Task 9: --since and unreadable files (spec §5, §7) ----------------------------------------------------------

def test_since_drops_earlier_runs_and_skips_older_files(projects, parses, utc):
    old = _one_run(projects, session="s-0001", start=datetime(2026, 11, 20, 9, tzinfo=claude_fake.UTC))
    stamp = datetime(2026, 11, 20, 12, tzinfo=claude_fake.UTC).timestamp()
    os.utime(old.path, (stamp, stamp))
    s = FakeSession(projects, session="s-0002", start=datetime(2026, 11, 24, 23, tzinfo=claude_fake.UTC))
    s.typed("/kit:code")                 # 2026-11-24 23:00:01, before the date
    s.reply()
    s.human(dt=3600)
    s.skill("lit:search")                # 2026-11-25, on the date
    s.reply()
    s.write()
    runs, found, notes = _collect(None, since=date(2026, 11, 25))
    assert [r["skill"] for r in runs] == ["lit:search"]
    assert parses["main"] == 1 and ("-work-town-study", "s-0001") not in found.sessions
    assert [r["skill"] for r in _collect(None)[0]] == ["kit:review", "kit:code", "lit:search"]


def test_an_unreadable_file_is_listed_and_the_rest_reported(projects):
    s = _one_run(projects)
    (s.dir / "s-0009.jsonl").mkdir()
    bad = FakeSession(projects, session="s-0010")
    bad.raw('{"type":"user","message":')
    bad.raw('{"type":"assistant", oops}')
    bad.write()
    meta = FakeSession(projects, session="s-0011")
    meta.meta_only()
    meta.write()
    runs, found, notes = _collect(None)
    assert [r["skill"] for r in runs] == ["kit:review"]
    assert found.unreadable == [("s-0009.jsonl", "IsADirectoryError"), ("s-0010.jsonl", "no records read")]
    assert found.bad_lines == 2
    assert not any(json.loads(b)["path"].endswith("s-0009.jsonl") for b in _entries().values())


# -- Task 10: the report and the command (spec §5) ---------------------------------------------------------------

def _usage(capsys, *args):
    import lit_cli
    code = lit_cli.main(["usage", *args])
    got = capsys.readouterr()
    return code, got.out, got.err


def _two_review_runs(root):
    """Two runs of kit:review, numbers chosen for the table (by hand):
    run 1: working 4s (turn 0's turn_duration), elapsed 6s (t1 to t7); main 100+200+100 new, 1000+2000+1000 cache,
           10+20+10 out; one agent, 300 new, 3000 cache, 30 out, its segment t5 to t68 (63s);
    run 2: working 28s (turn 1's turn_duration, 90s, less the 62s from the person's prompt at t8 to the load at
           t70), elapsed 31s (t70 to t101); main 1000 new, 5000 cache, 100 out."""
    s = FakeSession(root)
    s.typed("/kit:review")                                   # t1, skill text t2
    s.reply(inp=1, cw=99, cr=1000, out=10)                   # t3
    ag = s.agent("a1b2c3d4e5", inp=0, cw=200, cr=2000, out=20)   # t4; the agent's first record t5; result t6
    s.reply(inp=0, cw=100, cr=1000, out=10)                  # t7
    s.duration(4000)                                         # turn 0's
    s.human()                                                # t8: run 1's turn ends
    ag.reply(inp=0, cw=300, cr=3000, out=30, dt=60)          # t68, in the agent's file
    s.reply()                                                # t69: the person's turn, no run's
    s.skill("kit:review")                                    # t70 (its own response isn't the run's), result t71
    s.reply(inp=0, cw=1000, cr=5000, out=100, dt=30)         # t101
    s.duration(90000)                                        # turn 1's
    s.human()                                                # t102
    s.reply()
    s.write()
    return s


TABLE_HEAD = ("| Skill | Runs | Working (median) | Working (total) | Elapsed (total) | New input (median) | "
              "Cache read (median) | Output (median) | New input (total) | Cache read (total) | Output (total) | "
              "Agents' output | Models |")


def test_the_table_for_two_runs_of_one_skill(projects, capsys, utc):
    _two_review_runs(projects)
    code, out, err = _usage(capsys, "--all")
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[:3] == ["# Time and tokens by skill", "", "Scope: all projects."]
    assert lines[3] == "2 runs in 1 session, 2026-12-01 to 2026-12-01."
    assert lines[5] == TABLE_HEAD
    assert lines[6] == "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"
    assert lines[7] == ("| kit:review | 2 | 16s | 32s | 37s | 850 | 6.0k | 85 | 1.7k | 12.0k | 170 | 18% | "
                        "opus-5-5 |")
    assert "## Runs" not in out and "## Notes" not in out


def test_rows_are_sorted_by_total_new_input(projects, capsys):
    _one_run(projects, skill="/kit:review")
    s = FakeSession(projects, session="s-0002", start=claude_fake.START + timedelta(hours=1))
    s.typed("/lit:search")
    s.reply(inp=5, cw=5000, cr=10, out=10)
    s.write()
    _one_run(projects, session="s-0003", skill="/kit:code", start=claude_fake.START + timedelta(hours=2))
    out = _usage(capsys, "--all")[1]
    rows = [line.split(" | ")[0] for line in out.splitlines() if line.startswith("| ") and "Skill" not in line]
    assert rows[0] == "| lit:search" and sorted(rows[1:]) == ["| kit:code", "| kit:review"]
    assert "\n3 runs in 3 sessions, " in out


def test_skill_prefixes_repeated_or_listed(projects, capsys):
    _one_run(projects, skill="/kit:review")
    _one_run(projects, session="s-0002", skill="/lit:search", start=claude_fake.START + timedelta(hours=1))
    _one_run(projects, session="s-0003", skill="/notes:digest", start=claude_fake.START + timedelta(hours=2))

    def skills(*args):
        out = _usage(capsys, "--all", *args)[1]
        return out, sorted(line.split(" | ")[0][2:] for line in out.splitlines()
                           if line.startswith("| ") and "Skill" not in line)
    out, found = skills("--skill", "kit:", "--skill", "lit:")
    assert found == ["kit:review", "lit:search"]
    assert "Scope: all projects. Skills kit:, lit:." in out
    assert skills("--skill", "kit:", "lit:")[1] == ["kit:review", "lit:search"]
    assert skills("--skill", "notes")[1] == ["notes:digest"]


def test_the_runs_lines(projects, capsys, utc):
    _two_review_runs(projects)
    out = _usage(capsys, "--all", "--runs")[1]
    lines = out.splitlines()
    at = lines.index("## Runs")
    assert lines[at + 2] == ("| Start | Project | Skill | Working | Elapsed | Agent time | New input (main/agents) | "
                             "Cache read (main/agents) | Output (main/agents) | Agents | Compactions |")
    assert lines[at + 4:at + 6] == [
        "| 2026-12-01 09:00 | town-study | kit:review | 4s | 6s | 1m 03s | 400/300 | 4.0k/3.0k | 40/30 | 1 | 0 |",
        "| 2026-12-01 09:01 | town-study | kit:review | 28s | 31s | 0s | 1.0k/0 | 5.0k/0 | 100/0 | 0 | 0 |"]


def test_unknown_tokens_show_as_question_marks(projects, capsys):
    s = FakeSession(projects)
    s.typed("/kit:empty")                # a synthetic record only, no request in its turn: tokens unknown
    s.reply(synthetic=True)
    s.human()
    s.reply()
    s.typed("/kit:review")
    s.reply(inp=0, cw=100, cr=0, out=10)
    s.human()
    s.typed("/kit:review")
    s.reply(inp=0, cw=300, cr=0, out=30)
    s.human()
    s.typed("/kit:review")               # unknown: the median is over the two known runs
    s.reply(api_error=True)
    s.human()
    s.reply()
    s.write()
    out = _usage(capsys, "--all", "--runs")[1]
    rows = {line.split(" | ")[0][2:]: line.split(" | ") for line in out.splitlines()
            if line.startswith("| kit:")}
    assert rows["kit:empty"][5:12] == ["?"] * 7 and rows["kit:empty"][12] == "? |"
    assert rows["kit:review"][1] == "3"
    assert rows["kit:review"][5:11] == ["200", "0", "20", "400+?", "0+?", "40+?"]
    assert rows["kit:review"][11] == "0%"
    assert "| ? | ? | ? | 0 | 0 |" in out                          # an unknown run's --runs line
    assert "- runs with tokens unknown: 2" in out


def test_an_empty_report(projects, capsys):
    code, out, err = _usage(capsys, "--project", "/work/town-study", "--since", "2026-12-01")
    assert code == 0 and err == ""
    assert out == "# Time and tokens by skill\n\nScope: town-study. Since 2026-12-01.\n\nNo skill runs found.\n"


def test_a_missing_projects_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LIT_CLAUDE_PROJECTS", str(tmp_path / "nowhere"))
    code, out, err = _usage(capsys, "--all")
    assert code == 2 and out == ""
    assert err == f"lit: usage: no Claude Code projects folder at {tmp_path / 'nowhere'}\n"


def test_argument_errors(projects, capsys, monkeypatch, tmp_path):
    import lit_usage
    code, out, err = _usage(capsys, "--all", "--project", "x")
    assert code == 2 and "not allowed with argument" in err
    for args in (["--all"], ["--project", "x"], ["--skill", "kit:"], ["--runs"]):
        code, out, err = _usage(capsys, "--run", str(tmp_path), *args)
        assert (code, err) == (2, "lit: usage: --run can't be combined with --all, --project, --skill or --runs\n")
    for bad in ("2026-13-01", "12/01/2026", "20261201", "yesterday"):
        code, out, err = _usage(capsys, "--since", bad)
        assert (code, err) == (2, "lit: usage: --since takes a date as YYYY-MM-DD\n")
    seen = []
    monkeypatch.setattr(lit_usage, "run_report", lambda run, since: seen.append((run, since)) or 0)
    assert _usage(capsys, "--run", str(tmp_path), "--since", "2026-12-01")[0] == 0
    assert seen == [(tmp_path, date(2026, 12, 1))]


def test_lit_usage_from_the_cli_reads_the_projects_folder(projects, capsys):
    _one_run(projects)
    code, out, err = _usage(capsys, "--all")
    assert code == 0 and err == ""
    assert "1 run in 1 session, " in out and "| kit:review | 1 |" in out
    import lit_cli
    assert "usage [--all|--project DIR]" in lit_cli.USAGE


def test_the_notes(projects, capsys):
    import lit_paths
    import lit_usage
    s = FakeSession(projects)
    s.typed("/kit:review")
    s.agent("a1b2c3d4e5")
    del s.agents["a1b2c3d4e5"]                       # its file is missing
    s.agent("a2b3c4d5e6", meta=False).reply()        # no meta.json
    ag = s.agent("a3b4c5d6e7")
    ag.reply()
    ag.coordinator()                                 # a later segment no SendMessage started
    ag.reply()
    x = s.bash(background=True)
    s.reply()
    s.human()
    s.skill("lit:search")
    y = s.bash(background=True)
    s.notice(y, turn=False)
    s.notice(x)                                      # a notice turn naming both runs
    s.reply()
    s.human()
    s.typed("/kit:empty")                            # tokens unknown
    s.reply(synthetic=True)
    s.human()
    s.reply()
    s.raw('{"type":"user","message":')               # a bad line
    s.write()
    (s.dir / "s-0009.jsonl").mkdir()
    gone = _one_run(projects, session="s-0002", skill="/kit:code", start=claude_fake.START + timedelta(hours=3))
    _usage(capsys, "--all")
    gone.path.unlink()
    old = projects / "-work-town-study" / "s-0003.jsonl"           # an older lit's entry for a deleted file
    lit_store_dir = lit_paths.cache_dir() / "usage"
    (lit_store_dir / lit_usage.cache_name(old)).write_text(json.dumps({"format": 0, "path": str(old)}))
    out = _usage(capsys, "--all")[1]
    notes = out.split("## Notes\n\n", 1)[1].splitlines()
    assert notes == [
        "- in the folders read: unreadable files: 1 (s-0009.jsonl: IsADirectoryError); bad lines skipped: 1",
        "- runs with missing agent files (their agents' tokens are a floor): 1",
        "- agent files without meta.json: 1",
        "- unattributed agent segments: 1",
        "- notice turns naming several runs: 1",
        "- runs from deleted session files, kept in lit's cache: 1",
        "- cache entries of deleted session files kept from an older lit; not counted: 1",
        "- runs with tokens unknown: 1",
        "- runs whose working time uses a span for a turn without Claude Code's duration: 4"]


def test_notes_about_sessions_count_only_sessions_holding_a_reported_run(projects, capsys):
    s = FakeSession(projects, project="/work/town-study")
    s.typed("/kit:review")
    s.reply()
    s.duration(2000)
    s.write()
    o = FakeSession(projects, project="/work/town-study-old", session="s-0002")   # a sibling project's folder
    o.typed("/kit:code")
    o.agent("a1b2c3d4e5", meta=False).reply()        # no meta.json
    ag = o.agent("a2b3c4d5e6")
    ag.reply()
    ag.coordinator()                                 # a segment no SendMessage started
    ag.reply()
    o.reply()
    o.raw('{"type":"user","message":')               # a bad line
    o.write()
    (o.dir / "s-0009.jsonl").mkdir()                 # an unreadable file
    out = _usage(capsys, "--project", "/work/town-study")[1]
    assert out.split("## Notes\n\n", 1)[1].splitlines() == [
        "- in the folders read: unreadable files: 1 (s-0009.jsonl: IsADirectoryError); bad lines skipped: 1"]
    out = _usage(capsys, "--all")[1]
    assert out.split("## Notes\n\n", 1)[1].splitlines() == [
        "- in the folders read: unreadable files: 1 (s-0009.jsonl: IsADirectoryError); bad lines skipped: 1",
        "- agent files without meta.json: 1",
        "- unattributed agent segments: 1",
        "- runs whose working time uses a span for a turn without Claude Code's duration: 1"]


def test_a_run_whose_turns_lack_durations_is_noted(projects, capsys):
    s = FakeSession(projects)
    s.typed("/kit:review")               # t1, skill text t2: an older Claude Code, no turn_duration
    s.reply(dt=10)                       # t12
    s.human()
    s.reply()
    s.typed("/kit:review")               # t15, t16
    s.reply(dt=4)                        # t20
    s.duration(2500)
    s.human()
    s.reply()
    s.write()
    out = _usage(capsys, "--all")[1]
    assert "| kit:review | 2 | 7s | 14s | 16s |" in out                  # working: 11s (the span) and 2.5s
    assert out.split("## Notes\n\n", 1)[1].splitlines() == [
        "- runs whose working time uses a span for a turn without Claude Code's duration: 1"]


def test_at_most_five_unreadable_files_are_named(projects, capsys):
    s = _one_run(projects)
    for n in range(7):
        (s.dir / f"s-01{n:02d}.jsonl").mkdir()
    out = _usage(capsys, "--all")[1]
    assert ("- in the folders read: unreadable files: 7 (s-0100.jsonl: IsADirectoryError, s-0101.jsonl: IsADirectoryError, "
            "s-0102.jsonl: IsADirectoryError, s-0103.jsonl: IsADirectoryError, s-0104.jsonl: IsADirectoryError, "
            "and 2 more)") in out


def test_number_formats():
    import lit_views
    assert [lit_views.tokens(n) for n in (0, 812, 812.5, 999, 1000, 45_300, 999_000, 1_000_000, 1_254_000)] == [
        "0", "812", "813", "999", "1.0k", "45.3k", "999.0k", "1.00M", "1.25M"]
    assert [lit_views.tokens(n) for n in (999.4, 999.5, 999_949, 999_950, 999_999.5)] == [     # never 1000 or 1000.0k
        "999", "1.0k", "999.9k", "1.00M", "1.00M"]
    assert [lit_views.duration(s) for s in (0, 42, 59.4, 60, 245, 3599, 3600, 3780)] == [
        "0s", "42s", "59s", "1m 00s", "4m 05s", "59m 59s", "1h 00m", "1h 03m"]
