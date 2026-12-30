import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from build_fixture import bare_overleaf, web_edit, write
from review_fixture import fake_review
from scaffold import cmd_attach, cmd_new
from kitlib import GitTimeout, git_deadline
from session_start import KIT_SCRIPTS, build_context, record_session

MAIN = "\\documentclass{article}\n\\begin{document}\nHello.\n\\end{document}\n"
LIMITS = {"hook_budget_bytes": 8000, "rules_cap_bytes": 1536, "reserve_bytes": 1024,
          "min_state_bytes": 2048, "git_budget_seconds": 20, "channel": "stdout"}
RULES = "# rules\n- fail hard\n"


def attached(tmp_path, push=True):
    """Scaffold + attach. push=True mirrors the instructed next step (push the attach commit),
    so origin carries .lint_baseline."""
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    if push:
        subprocess.run(["git", "-C", str(p / "paper"), "push", "-q", "origin", "main"], check=True)
    return p, bare


def test_unpushed_attach_reports_missing_origin_baseline(tmp_path):
    p, _ = attached(tmp_path, push=False)
    out = build_context(p, {}, LIMITS, RULES)
    assert "ERROR numbers (paper origin):" in out and "baseline file missing at origin/main" in out


def test_normal_session(tmp_path):
    p, _ = attached(tmp_path)
    out = build_context(p, {}, LIMITS, RULES)
    assert "project: demo" in out and "- fail hard" in out and "## Next steps" in out
    assert "code: 0 uncommitted" in out
    assert "Overleaf: up to date" in out
    assert "numbers (paper working tree): ok" in out
    assert "numbers (paper origin): ok" in out
    assert "numbers (slides working tree): ok" in out
    assert "out of time" not in out


def test_over_budget_names_state_and_omits_it(tmp_path):
    p, _ = attached(tmp_path)
    write(p / "state" / "CURRENT_STATE.md", "SECRET-STATE " * 600)
    out = build_context(p, {}, LIMITS, RULES)
    assert "OVER BUDGET: state/CURRENT_STATE.md" in out and "SECRET-STATE" not in out


def test_paper_not_attached(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    out = build_context(p, {}, LIMITS, RULES)
    assert "paper not attached" in out and "numbers (slides working tree): ok" in out


def test_web_edit_caught_on_origin(tmp_path):
    p, bare = attached(tmp_path)
    web_edit(tmp_path, bare, "main.tex", MAIN.replace("Hello.", "We saw 42 cases."))
    out = build_context(p, {}, LIMITS, RULES)
    assert "Overleaf: 1 new commits — pull before editing" in out
    assert "NUMBERS LINT REGRESSION (paper origin): 1 > 0" in out
    assert "numbers (paper working tree): ok" in out


def test_fetch_failure_reported(tmp_path):
    p, _ = attached(tmp_path)
    subprocess.run(["git", "-C", str(p / "paper"), "remote", "set-url", "origin", str(tmp_path / "nope.git")],
                   check=True)
    assert "ERROR fetch failed" in build_context(p, {}, LIMITS, RULES)


def test_missing_config_reported(tmp_path):
    assert "ERROR research-kit: no .claude/research.yml found" in build_context(tmp_path, {}, LIMITS, RULES)


def many_untracked(p):
    for k in range(40):
        write(p / "notes" / f"untracked_file_with_a_long_name_{k:02d}.md", "x")


def test_path_list_capped_at_five(tmp_path):
    p, _ = attached(tmp_path)
    many_untracked(p)
    out = build_context(p, {}, {**LIMITS, "reserve_bytes": 1024}, RULES)
    assert "code: 40 uncommitted" in out and "+35 more" in out
    assert "untracked_file_with_a_long_name_05" not in out


def test_reserve_overflow_goes_to_log(tmp_path):
    p, _ = attached(tmp_path)
    many_untracked(p)
    out = build_context(p, {}, {**LIMITS, "reserve_bytes": 300}, RULES)
    status = out.split("--- status ---\n")[1]
    assert len(status.encode()) <= 300
    assert "more lines in state/.hook.log" in status
    log = (p / "state" / ".hook.log").read_text()
    assert "numbers (slides working tree)" in log and "code: 40 uncommitted" in log


def test_session_id_written(tmp_path):
    p, _ = attached(tmp_path)
    build_context(p, {"session_id": "abc-123"}, LIMITS, RULES)
    assert (p / "state" / ".session_id").read_text() == "abc-123\n"


def git_head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()


def record(p, sid):
    return json.loads((p / "state" / ".sessions" / f"{sid}.json").read_text())


def commit_note(p, name):
    write(p / "notes" / name, "x\n")
    subprocess.run(["git", "-C", str(p), "add", f"notes/{name}"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", name], check=True)


def test_new_session_records_start_heads(tmp_path):
    p, _ = attached(tmp_path)
    build_context(p, {"session_id": "s1", "source": "startup"}, LIMITS, RULES)
    r = record(p, "s1")
    assert r["session_id"] == "s1" and r["started"] and r["source"] == "startup"
    assert r["code_head"] == git_head(p) and r["paper_head"] == git_head(p / "paper")


def test_each_session_keeps_its_own_record(tmp_path):
    """Session A, then B, then A resumed: A keeps its original start (review finding 1)."""
    p, _ = attached(tmp_path)
    build_context(p, {"session_id": "A", "source": "startup"}, LIMITS, RULES)
    a_first = (p / "state" / ".sessions" / "A.json").read_text()
    commit_note(p, "a.md")
    build_context(p, {"session_id": "B", "source": "startup"}, LIMITS, RULES)
    commit_note(p, "b.md")
    build_context(p, {"session_id": "A", "source": "resume"}, LIMITS, RULES)
    build_context(p, {"session_id": "A", "source": "compact"}, LIMITS, RULES)
    assert (p / "state" / ".sessions" / "A.json").read_text() == a_first
    assert record(p, "B")["code_head"] != record(p, "A")["code_head"]
    assert (p / "state" / ".session_id").read_text() == "A\n"


def test_missing_record_created_on_resume_and_marked(tmp_path):
    """A conversation from before this change gets a record at its next hook run, marked as a resume."""
    p, _ = attached(tmp_path)
    write(p / "state" / ".session_id", "old\n")
    build_context(p, {"session_id": "old", "source": "resume"}, LIMITS, RULES)
    r = record(p, "old")
    assert r["source"] == "resume" and r["code_head"] == git_head(p)


def test_session_start_before_attach(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    build_context(p, {"session_id": "s1", "source": "startup"}, LIMITS, RULES)
    r = record(p, "s1")
    assert r["code_head"] == git_head(p) and r["paper_head"] is None


def test_unsafe_session_id_is_an_error_line(tmp_path):
    p, _ = attached(tmp_path)
    out = build_context(p, {"session_id": "../escape", "source": "startup"}, LIMITS, RULES)
    assert "ERROR session id:" in out
    assert not (p / "state" / "escape.json").exists() and not (p / "state" / ".sessions").exists()


def test_main_emits_configured_channel(tmp_path):
    p, _ = attached(tmp_path)
    r = subprocess.run([sys.executable, str(KIT_SCRIPTS / "session_start.py")],
                       input=json.dumps({"cwd": str(p), "session_id": "s1"}),
                       capture_output=True, text=True)
    assert r.returncode == 0
    from kitlib import load_limits
    if load_limits()["channel"] == "additional_context":
        assert "project: demo" in json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    else:
        assert "project: demo" in r.stdout


def test_missing_origin_branch_is_an_error_line_not_a_crash(tmp_path):
    p, _ = attached(tmp_path)
    cfg = p / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text().replace("paper_branch: main", "paper_branch: nosuch"))
    out = build_context(p, {}, LIMITS, RULES)
    assert "## Next steps" in out and "- fail hard" in out
    assert "ERROR" in out.split("--- status ---\n")[1]


def test_long_lines_do_not_hide_regressions(tmp_path):
    p, bare = attached(tmp_path)
    for k in range(6):
        write(p / "notes" / (f"{k}" + "é" * 90 + ".md"), "x")
    web_edit(tmp_path, bare, "main.tex", MAIN.replace("Hello.", "We saw 42 cases."))
    out = build_context(p, {}, LIMITS, RULES)
    status = out.split("--- status ---\n")[1]
    assert len(status.encode()) <= LIMITS["reserve_bytes"]
    assert "NUMBERS LINT REGRESSION (paper origin)" in status
    assert "new commits" in status


def test_non_utf8_state_is_an_error_line(tmp_path):
    p, _ = attached(tmp_path)
    with open(p / "state" / "CURRENT_STATE.md", "ab") as fh:
        fh.write(b"\xff\xfe")
    out = build_context(p, {}, LIMITS, RULES)
    assert "- fail hard" in out and "ERROR state" in out and "code:" in out


def test_oversized_rules_not_injected(tmp_path):
    p, _ = attached(tmp_path)
    out = build_context(p, {}, LIMITS, "R" * 20000)
    assert len(out.encode()) <= LIMITS["hook_budget_bytes"] + 200
    assert "ERROR rules" in out and "## Next steps" in out


def test_paper_not_a_git_repo(tmp_path):
    p, _ = attached(tmp_path)
    shutil.move(str(p / "paper" / ".git"), str(tmp_path / "moved.git"))
    out = build_context(p, {}, LIMITS, RULES)
    assert "ERROR paper is not a git repo" in out
    assert "paper: " not in out.split("--- status ---\n")[1]


def test_review_status_line(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    out = build_context(p, {}, LIMITS, RULES)
    assert "review: none yet (5 code files changed in the last 20 commits)" in out   # make_numbers.R, numbers_emit.R,
    #                                                                       params.R, run_all.R, renv/activate.R
    head = subprocess.run(["git", "-C", str(p), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    fake_review(p, "r", head, finished="2026-10-18T10:00:00")
    assert "review:" not in build_context(p, {}, LIMITS, RULES)
    write(p / "analysis" / "numbers" / "make_numbers.R", "# changed\n")
    assert "review: 1 code file changed since the last review (2026-10-18)" in build_context(p, {}, LIMITS, RULES)


def test_review_status_error_is_reported(tmp_path, monkeypatch):
    import session_start

    def boom(project):
        raise session_start.KitError("broken")
    monkeypatch.setattr(session_start.codex_review, "review_status", boom)
    p = cmd_new("demo", tmp_path, ["r"])
    assert "ERROR review status: broken" in build_context(p, {}, LIMITS, RULES)


def test_session_start_leaves_the_code_index_alone(tmp_path):
    """A plain git status would rewrite .git/index after a stat-only change, racing other sessions'
    git commands for index.lock."""
    p, _ = attached(tmp_path)
    indexes = {}
    for repo, tracked in ((p, "CLAUDE.md"), (p / "paper", "main.tex")):
        st = (repo / tracked).stat()
        os.utime(repo / tracked, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        indexes[repo / ".git" / "index"] = (repo / ".git" / "index").read_bytes()
    out = build_context(p, {}, LIMITS, RULES)
    assert "code: 0 uncommitted" in out and "paper: 0 uncommitted" in out
    for index, before in indexes.items():
        assert index.read_bytes() == before, index


def test_main_loads_personal_rules_and_names_the_source(tmp_path, monkeypatch, capsys):
    import session_start
    p = cmd_new("demo", tmp_path, ["r"])
    personal = Path(os.environ["KIT_PERSONAL_DIR"])
    personal.mkdir()
    (personal / "rules.md").write_text("# my rules\n- be brief\n")
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert session_start.main() == 0
    out = capsys.readouterr().out
    assert "# my rules\n- be brief" in out
    assert f"rules: personal ({personal / 'rules.md'})" in out


def test_main_uses_the_default_rules_without_a_personal_file(tmp_path, monkeypatch, capsys):
    import session_start
    from kitlib import DEFAULTS
    p = cmd_new("demo", tmp_path, ["r"])
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    session_start.main()
    out = capsys.readouterr().out
    assert (DEFAULTS / "rules.md").read_text().rstrip() in out and "rules: default (" in out


def test_personal_rules_over_the_cap_are_not_loaded(tmp_path, monkeypatch, capsys):
    import session_start
    p = cmd_new("demo", tmp_path, ["r"])
    personal = Path(os.environ["KIT_PERSONAL_DIR"])
    personal.mkdir()
    (personal / "rules.md").write_text("x" * 5000)
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    session_start.main()
    out = capsys.readouterr().out
    assert "ERROR rules:" in out and str(personal / "rules.md") in out and "x" * 100 not in out


def test_main_repoints_the_stable_path(tmp_path, monkeypatch, capsys):
    import session_start
    from kitlib import PLUGIN_ROOT, data_dir
    p = cmd_new("demo", tmp_path, ["r"])
    link = data_dir() / "plugin"
    link.unlink()
    link.symlink_to(tmp_path)
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    session_start.main()
    assert link.resolve() == PLUGIN_ROOT.resolve()


def worktree_plugin(root):
    """A plugin copy (bin/kit) inside a git linked worktree, whose .git file names <main>/.git/worktrees/wt."""
    main = root / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    write(root / "wt" / ".git", f"gitdir: {main}/.git/worktrees/wt\n")
    plugin = root / "wt" / "plugins" / "kit"
    write(plugin / "bin" / "kit", "#!/bin/sh\n")
    return plugin


def test_a_worktree_plugin_leaves_a_working_stable_path_and_says_so(tmp_path, monkeypatch, capsys):
    import session_start
    from kitlib import PLUGIN_ROOT, data_dir
    p = cmd_new("demo", tmp_path, ["r"])
    plugin = worktree_plugin(tmp_path / "layout")
    monkeypatch.setattr(session_start, "PLUGIN_ROOT", plugin)
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert session_start.main() == 0
    assert Path(os.readlink(data_dir() / "plugin")) == PLUGIN_ROOT
    out = capsys.readouterr().out
    assert (f"\nresearch-kit: stable path left at {PLUGIN_ROOT}; this plugin ({plugin}) is in a git worktree, so "
            "commands through the stable path run that copy\n") in out
    assert "ERROR" not in out.split("--- status ---")[0]


def test_a_worktree_plugin_repairs_a_dangling_stable_path_and_says_how_to_point_it_back(tmp_path, monkeypatch, capsys):
    import session_start
    from kitlib import PLUGIN_ROOT, data_dir
    p = cmd_new("demo", tmp_path, ["r"])
    plugin = worktree_plugin(tmp_path / "layout")
    link = data_dir() / "plugin"
    link.unlink()
    link.symlink_to(tmp_path / "removed")
    monkeypatch.setattr(session_start, "PLUGIN_ROOT", plugin)
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert session_start.main() == 0
    assert Path(os.readlink(link)) == plugin
    out = capsys.readouterr().out
    assert "left at" not in out
    assert (f"\nresearch-kit: the stable path leads to this plugin, in a git worktree ({plugin}); before removing the "
            "worktree, point the stable path at another copy with that copy's `bin/kit setup`\n") in out
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


def test_a_stable_path_failure_is_reported_in_the_context(tmp_path, monkeypatch, capsys):
    import session_start
    from kitlib import PLUGIN_ROOT, data_dir
    p = cmd_new("demo", tmp_path, ["r"])
    link = data_dir() / "plugin"
    link.unlink()
    link.mkdir()
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert session_start.main() == 0
    out = capsys.readouterr().out
    assert "ERROR research-kit: stable path not updated" in out and "hook crashed" not in out
    link.rmdir()
    link.symlink_to(PLUGIN_ROOT)


def test_personal_rules_that_are_not_utf8_are_an_error_line_not_a_crash(tmp_path, monkeypatch, capsys):
    import session_start
    p = cmd_new("demo", tmp_path, ["r"])
    personal = Path(os.environ["KIT_PERSONAL_DIR"])
    personal.mkdir()
    (personal / "rules.md").write_bytes(b"# r\n\xff\xfe\n")
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    session_start.main()
    out = capsys.readouterr().out
    assert "ERROR rules:" in out and "hook crashed" not in out


def test_the_stable_path_is_repointed_even_when_the_hook_input_is_bad(tmp_path, monkeypatch, capsys):
    import session_start
    from kitlib import PLUGIN_ROOT, data_dir
    p = cmd_new("demo", tmp_path, ["r"])
    link = data_dir() / "plugin"
    link.unlink()
    link.symlink_to(tmp_path)
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO("{not json"))
    session_start.main()
    assert "hook crashed" in capsys.readouterr().out
    assert link.resolve() == PLUGIN_ROOT.resolve()


def test_a_slow_git_still_lets_the_rules_and_state_through(tmp_path, monkeypatch):
    """A git that hangs walking the tree (status, ls-files) uses up the budget: the hook still returns in
    time with the rules and the state, and says which checks were skipped."""
    p, _ = attached(tmp_path)
    real = shutil.which("git")
    fake = write(tmp_path / "bin" / "git",
                 '#!/bin/sh\nfor a in "$@"; do case "$a" in status|ls-files) exec sleep 30;; esac; done\n'
                 f'exec "{real}" "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    start = time.monotonic()
    out = build_context(p, {"session_id": "s1"}, {**LIMITS, "git_budget_seconds": 2}, RULES)
    assert time.monotonic() - start < 10
    assert "- fail hard" in out and (p / "state" / "CURRENT_STATE.md").read_text().rstrip() in out
    status = out.split("--- status ---\n")[1].splitlines()
    assert status[0].startswith("ERROR git checks: out of time (2s)") and out.count("out of time") == 1
    # the paper's git status runs first and uses up the budget, unless a slow machine ends it earlier
    assert any(line.startswith("ERROR code repo:") and ("skipped" in line or "stopped" in line) for line in status)
    assert "ERROR paper is not a git repo" not in out


def slow_status_in(repo, tmp_path, monkeypatch):
    """A `git` first on PATH whose `status` hangs in `repo` (told apart by its -C) and works elsewhere."""
    real = shutil.which("git")
    fake = write(tmp_path / "bin" / "git",
                 f'#!/bin/sh\nif [ "$1" = -C ] && [ "$2" = "{repo}" ]; then\n'
                 '  for a in "$@"; do [ "$a" = status ] && exec sleep 30; done\nfi\n'
                 f'exec "{real}" "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")


def test_a_slow_code_repo_leaves_time_for_overleaf(tmp_path, monkeypatch):
    """The paper's checks run before the code repo's, so a hanging code repo can't starve the Overleaf
    check. The lines keep their usual order, after the out-of-time line."""
    p, bare = attached(tmp_path)
    web_edit(tmp_path, bare, "main.tex", MAIN.replace("Hello.", "We saw 42 cases."))
    slow_status_in(p.resolve(), tmp_path, monkeypatch)
    start = time.monotonic()
    out = build_context(p, {}, {**LIMITS, "git_budget_seconds": 3}, RULES)
    assert time.monotonic() - start < 10
    status = out.split("--- status ---\n")[1].splitlines()
    assert status[0].startswith("ERROR git checks: out of time (3s)") and out.count("out of time") == 1
    overleaf = status.index("Overleaf: 1 new commits — pull before editing")
    assert "NUMBERS LINT REGRESSION (paper origin): 1 > 0" in status
    code = next(i for i, line in enumerate(status) if line.startswith("ERROR code repo:"))
    assert status[code].endswith("stopped: session start's 3s for git checks ran out")
    paper = next(i for i, line in enumerate(status) if line.startswith("paper: 0 uncommitted"))
    assert code < paper < overleaf


def test_the_session_id_is_written_before_git_runs(tmp_path):
    """A record needs both heads, so a timeout leaves none (checkpoint then reports the ids), but the
    latest id is already in state/.session_id."""
    p = cmd_new("demo", tmp_path, ["r"])
    with git_deadline(0):
        with pytest.raises(GitTimeout):
            record_session(p, p / "paper", "s9", "startup")
    assert (p / "state" / ".session_id").read_text() == "s9\n"
    assert not (p / "state" / ".sessions" / "s9.json").exists()


def test_a_missing_lit_is_one_status_line(tmp_path, monkeypatch):
    p = cmd_new("demo", tmp_path, ["r"])
    assert "lit: not found" not in build_context(p, {}, LIMITS, RULES)
    monkeypatch.setenv("LIT_HOME", str(tmp_path / "no-lit"))
    out = build_context(p, {}, LIMITS, RULES)
    assert out.count("lit: not found; check_bib.py --lookup needs the lit plugin") == 1


def test_lit_home_in_an_unreadable_folder_is_lit_not_found(tmp_path, monkeypatch):
    p = cmd_new("demo", tmp_path, ["r"])
    locked = tmp_path / "locked"
    locked.mkdir()
    monkeypatch.setenv("LIT_HOME", str(locked / "lit"))
    locked.chmod(0)
    try:
        out = build_context(p, {}, LIMITS, RULES)
    finally:
        locked.chmod(0o755)
    assert out.count("lit: not found; check_bib.py --lookup needs the lit plugin") == 1


def test_an_error_looking_for_lit_is_a_status_line(tmp_path, monkeypatch):
    import session_start
    p = cmd_new("demo", tmp_path, ["r"])

    def boom():
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(session_start, "find_lit", boom)
    assert "ERROR lit: [Errno 5] Input/output error" in build_context(p, {}, LIMITS, RULES)


@pytest.mark.parametrize("source, kept", [("compact", False), ("clear", False), ("startup", True), ("resume", True)])
def test_compaction_and_clear_delete_the_sessions_reminder_marks(tmp_path, monkeypatch, capsys, source, kept):
    """The reminders may have been summarized away (kit hooks spec §3.2): each rule stops once more."""
    import hook_rules
    import session_start
    from kitlib import data_dir
    p = cmd_new("demo", tmp_path, ["r"])
    for name in ("s1-main", "s1-agent-2", "s2-main"):
        hook_rules.record(data_dir() / "hooks" / f"{name}.json", {"prose"})
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "source": source, "cwd": str(p)})))
    assert session_start.main() == 0
    left = sorted(f.name for f in (data_dir() / "hooks").glob("*.json"))
    assert left == (["s1-agent-2.json", "s1-main.json", "s2-main.json"] if kept else ["s2-main.json"])
    assert "marks" not in capsys.readouterr().out


def test_marks_that_cant_be_deleted_are_an_error_line(tmp_path, monkeypatch, capsys):
    import hook_rules
    import session_start
    p = cmd_new("demo", tmp_path, ["r"])

    def fails(session_id):
        raise PermissionError("an invented refusal")
    monkeypatch.setattr(hook_rules, "forget", fails)
    monkeypatch.chdir(p)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "source": "compact", "cwd": str(p)})))
    assert session_start.main() == 0
    out = capsys.readouterr().out
    assert "project: demo" in out and "ERROR research-kit: the reminders' marks weren't cleared: an invented refusal" in out


# -- the formatting check's status (code rules spec §4) ---------------------------------------------------------------

def formatting_project(tmp_path, settings=()):
    from build_fixture import CONFIG, git, minimal_project
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", "languages: [r, python]"))
    for name, text in settings:
        write(p / name, text)
    git(p, "init", "-q", "-b", "main")
    return p


def formatting_lines(out):
    return [line for line in out.splitlines() if line.startswith("formatting check")]


def test_the_formatting_check_off_is_one_status_line(tmp_path):
    p = formatting_project(tmp_path)
    assert formatting_lines(build_context(p, {}, LIMITS, RULES)) == [
        "formatting check off: scaffold.py add-format turns it on, when the user says so"]


def test_the_formatting_check_off_for_one_language_names_it(tmp_path):
    p = formatting_project(tmp_path, [("air.toml", "[format]\nline-width = 120\n")])
    assert formatting_lines(build_context(p, {}, LIMITS, RULES)) == [
        "formatting check off for Python: scaffold.py add-format turns it on, when the user says so"]


def test_the_formatting_check_on_says_nothing(tmp_path):
    p = formatting_project(tmp_path, [("air.toml", "[format]\n"), ("pyproject.toml", "[tool.ruff]\nline-length = 99\n")])
    assert formatting_lines(build_context(p, {}, LIMITS, RULES)) == []


def test_a_missing_formatter_is_a_status_line_naming_kit_setup(tmp_path, monkeypatch):
    import code_format
    p = formatting_project(tmp_path, [("air.toml", "[format]\n"), ("ruff.toml", "line-length = 120\n")])
    monkeypatch.setattr(code_format, "executable", lambda lang: tmp_path / "none" if lang == "r" else
                        Path(sys.prefix) / "bin" / "ruff")
    assert formatting_lines(build_context(p, {}, LIMITS, RULES)) == [
        "formatting check: the kit's environment has no air (air-formatter 0.13.0); run kit setup"]


def test_a_formatting_status_error_is_a_status_line(tmp_path, monkeypatch):
    import code_format
    p = formatting_project(tmp_path, [("air.toml", "[format]\n")])
    monkeypatch.setattr(code_format, "has_settings", lambda *a: (_ for _ in ()).throw(OSError("unreadable")))
    assert "ERROR formatting: unreadable" in build_context(p, {}, LIMITS, RULES)


LOANS = """# Decisions

<!-- BEGIN INDEX -->
<!-- END INDEX -->

### D-012 — Loans count for 21 days (2031-02-03)
**Decision:** 21 days.

### D-020 — Loans count for 35 days (2031-03-01)
**Replaces:** D-012
**What rested on it:** searched for window
- branches: open, whether small ones count
**Decision:** 35 days.
"""


def loans(p):
    write(p / "state" / "DECISIONS.md", LOANS)
    params = p / "analysis" / "params.yml"
    write(params, params.read_text() + "\n# Loan window (D-012).\nloan_days: 21\n" +
          "".join(f"\n# Choice {i} (proposed).\nchoice_{i}: {i}\n" for i in range(3, 7)))


def test_what_waits_for_the_user_is_shown_first_and_asked_for_only_at_a_start(tmp_path):
    p, _ = attached(tmp_path)
    assert "DECISIONS:" not in build_context(p, {"source": "startup"}, LIMITS, RULES)
    loans(p)
    line = "DECISIONS: 4 proposed settings (choice_3, choice_4, choice_5, +1 more), 1 change to apply, 1 open question"
    out = build_context(p, {"source": "startup"}, LIMITS, RULES)
    assert f"{line}. Show them to the user in your first answer (kit decisions.py open)" in out
    for source in ("resume", "compact", None):
        assert f"{line} (kit decisions.py open)" in build_context(p, {"source": source}, LIMITS, RULES)


def test_design_problems_take_one_line_and_the_paper_keeps_its_own(tmp_path):
    p, _ = attached(tmp_path)
    loans(p)
    design = "\n## The design now\n" + "".join(f"- **Fact {i}:** loans within 21 days (D-012).\n" for i in range(12))
    write(p / "CLAUDE.md", (p / "CLAUDE.md").read_text() + design)
    out = build_context(p, {"source": "startup"}, LIMITS, RULES)
    assert out.count("THE DESIGN NOW: 13 to fix, first CLAUDE.md: The design now has 12 lines") == 1
    assert "Overleaf: up to date" in out and "code: " in out and "paper: " in out


@pytest.mark.parametrize("broken", ["### D-001 - no dash (2031-01-01)\n", "### D-001 — A (2031-01-01)\n**Replaces:** D-002\n"
                                    "### D-002 — B (2031-01-01)\n**Replaces:** D-001\n", "﻿### D-", "\x00"])
def test_a_broken_decisions_file_costs_no_rules_and_no_state(tmp_path, broken):
    p, _ = attached(tmp_path)
    loans(p)
    write(p / "state" / "DECISIONS.md", broken)
    out = build_context(p, {"source": "startup"}, LIMITS, RULES)
    assert "- fail hard" in out and "## Next steps" in out and "Overleaf: up to date" in out


def test_a_bug_in_the_decisions_step_costs_one_line(tmp_path, monkeypatch):
    p, _ = attached(tmp_path)
    monkeypatch.setattr("session_start.decision_lines", lambda *a: 1 / 0)
    out = build_context(p, {}, LIMITS, RULES)
    assert "ERROR decisions: ZeroDivisionError" in out and "- fail hard" in out and "## Next steps" in out
