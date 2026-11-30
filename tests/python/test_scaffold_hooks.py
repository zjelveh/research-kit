import os
import subprocess
from pathlib import Path

import pytest

from build_fixture import bare_overleaf
from kitlib import KitError, stable_kit
from scaffold import cmd_attach, cmd_install_hooks, cmd_new, hooks_dir, main

MAIN = "\\documentclass{article}\n\\begin{document}\nHello.\n\\end{document}\n"


def test_new_project_hook_calls_the_stable_launcher(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    hook = (p / ".git" / "hooks" / "pre-commit").read_text()
    assert f'exec "{stable_kit()}" lint_numbers.py --project "{p}" --gate slides --precommit' in hook
    assert f'"{stable_kit()}" lint_code.py --project "{p}" --precommit || exit $?' in hook
    assert hook.index("lint_code.py") < hook.index("lint_numbers.py")
    assert ".venv/bin/python" not in hook


def test_install_hooks_rewrites_both_hooks(tmp_path, capsys):
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    for repo in (p, p / "paper"):
        (repo / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n# research-kit numbers gate (old)\n")
    done = cmd_install_hooks(p)
    assert done == [p / ".git/hooks/pre-commit", p / "paper/.git/hooks/pre-commit"]
    assert "--gate paper" in (p / "paper/.git/hooks/pre-commit").read_text()
    assert "lint_code.py" not in (p / "paper/.git/hooks/pre-commit").read_text()
    assert "lint_code.py" in (p / ".git/hooks/pre-commit").read_text()
    assert str(stable_kit()) in (p / ".git/hooks/pre-commit").read_text()


def test_install_hooks_refuses_to_overwrite_a_foreign_hook(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    (p / ".git/hooks/pre-commit").write_text("#!/bin/sh\necho mine\n")
    with pytest.raises(KitError, match="not the kit's"):
        cmd_install_hooks(p)
    assert "mine" in (p / ".git/hooks/pre-commit").read_text()


def test_hooks_dir_of_a_worktree_is_the_main_repos(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(p), "worktree", "add", "-q", str(wt)], check=True)
    assert hooks_dir(wt) == (p / ".git" / "hooks").resolve()


def test_a_repo_with_core_hookspath_is_refused(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    subprocess.run(["git", "-C", str(p), "config", "core.hooksPath", str(tmp_path / "shared")], check=True)
    with pytest.raises(KitError, match="core.hooksPath"):
        cmd_install_hooks(p)
    assert not (tmp_path / "shared").exists()


def test_projects_root_default_and_its_absence(tmp_path, capsys):
    assert main(["new", "demo", "--lang", "r"]) == 2
    assert "pass --root" in capsys.readouterr().err
    personal = Path(os.environ["KIT_PERSONAL_DIR"])
    personal.mkdir()
    (personal / "config.yml").write_text(f"projects_root: {tmp_path}\n")
    assert main(["new", "demo", "--lang", "r"]) == 0
    assert (tmp_path / "demo" / ".claude" / "research.yml").is_file()
    assert f"{stable_kit()} scaffold.py attach-paper" in capsys.readouterr().out


def test_new_needs_the_stable_launcher(tmp_path, monkeypatch):
    monkeypatch.setenv("KIT_DATA_DIR", str(tmp_path / "empty"))
    with pytest.raises(KitError, match="kit setup"):
        cmd_new("demo", tmp_path, ["r"])


def test_install_hooks_refuses_a_linked_worktree(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    wt = tmp_path / "wt"
    subprocess.run(["git", "-C", str(p), "worktree", "add", "-q", str(wt)], check=True)
    before = (p / ".git/hooks/pre-commit").read_text()
    with pytest.raises(KitError, match="linked worktree"):
        cmd_install_hooks(wt)
    assert (p / ".git/hooks/pre-commit").read_text() == before


def test_install_hooks_checks_both_hooks_before_writing_either(tmp_path):
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    old = "#!/bin/sh\n# research-kit numbers gate (old)\n"
    (p / ".git/hooks/pre-commit").write_text(old)
    (p / "paper/.git/hooks/pre-commit").write_text("#!/bin/sh\necho mine\n")
    with pytest.raises(KitError, match="not the kit's"):
        cmd_install_hooks(p)
    assert (p / ".git/hooks/pre-commit").read_text() == old


def test_a_paper_clone_without_the_kit_hook_is_skipped_with_a_message(tmp_path, capsys):
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    (p / "paper/.git/hooks/pre-commit").unlink()
    capsys.readouterr()
    assert cmd_install_hooks(p) == [p / ".git/hooks/pre-commit"]
    out = capsys.readouterr().out
    assert "skipped" in out and "attach-paper" in out
    assert not (p / "paper/.git/hooks/pre-commit").exists()


def test_a_project_without_a_paper_gets_only_the_code_hook(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    assert cmd_install_hooks(p) == [p / ".git/hooks/pre-commit"]


def test_a_bad_projects_root_is_named(tmp_path, capsys):
    personal = Path(os.environ["KIT_PERSONAL_DIR"])
    personal.mkdir()
    for value, words in (("rel", "must be an absolute path"), (str(tmp_path / "nope"), "is not a directory")):
        (personal / "config.yml").write_text(f"projects_root: {value}\n")
        assert main(["new", "demo", "--lang", "r"]) == 2
        err = capsys.readouterr().err
        assert "projects_root" in err and words in err


def test_the_printed_attach_command_is_quoted(tmp_path, capsys):
    import shlex
    root = tmp_path / "my projects"
    root.mkdir()
    assert main(["new", "demo", "--root", str(root), "--lang", "r"]) == 0
    assert f"--project {shlex.quote(str(root / 'demo'))}" in capsys.readouterr().out


def test_the_code_gate_blocks_a_typed_value(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    (p / "analysis" / "run.R").write_text('x <- subset(d, year > 2019)\n')
    subprocess.run(["git", "-C", str(p), "add", "analysis/run.R"], check=True)
    proc = subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "typed"], capture_output=True, text=True)
    assert proc.returncode != 0 and "analysis/run.R:1: typed number 2019" in proc.stdout + proc.stderr


def test_install_hooks_notes_missing_parameter_files(tmp_path, capsys):
    p = cmd_new("demo", tmp_path, ["r"])
    subprocess.run(["git", "-C", str(p), "rm", "-q", "analysis/params.yml"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "no parameters"], check=True)
    cmd_install_hooks(p)
    assert "note: the code gate is on, but analysis/params.yml is missing" in capsys.readouterr().out


# A merge that commits on its own runs pre-merge-commit, not pre-commit (to-do: clean merges skip every kit check).
def test_a_merge_that_commits_on_its_own_runs_the_kits_checks(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    assert "pre-commit" in (p / ".git/hooks/pre-merge-commit").read_text()
    git = lambda *a: subprocess.run(["git", "-C", str(p), *a], capture_output=True, text=True)  # noqa: E731
    git("checkout", "-q", "-b", "side")
    (p / "analysis" / "run.R").write_text('x <- subset(d, year > 2019)\n')
    git("add", "analysis/run.R")
    assert git("commit", "-q", "--no-verify", "-m", "typed, past the hook").returncode == 0
    git("checkout", "-q", "main")
    (p / "notes" / "memo.md").write_text("main moved on\n")
    git("add", "notes/memo.md")
    git("commit", "-q", "-m", "main moves")
    merge = git("merge", "--no-edit", "side")
    assert merge.returncode != 0 and "analysis/run.R:1: typed number 2019" in merge.stdout + merge.stderr
    assert git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0      # stopped before committing


def test_install_hooks_writes_the_merge_hook_and_leaves_a_foreign_one(tmp_path, capsys):
    p = cmd_new("demo", tmp_path, ["r"])
    (p / ".git/hooks/pre-merge-commit").unlink()
    cmd_install_hooks(p)
    assert (p / ".git/hooks/pre-merge-commit").stat().st_mode & 0o111
    (p / ".git/hooks/pre-merge-commit").write_text("#!/bin/sh\necho mine\n")
    cmd_install_hooks(p)
    assert "mine" in (p / ".git/hooks/pre-merge-commit").read_text()
    assert "is not the kit's, so a merge that commits on its own skips the kit's checks" in capsys.readouterr().out


def test_session_start_names_a_repo_whose_hooks_predate_the_merge_hook(tmp_path):
    import session_start
    p = cmd_new("demo", tmp_path, ["r"])
    assert session_start.merge_hook_line([p]) is None
    (p / ".git/hooks/pre-merge-commit").unlink()
    assert session_start.merge_hook_line([p]) == ("hooks: the kit's merge hook is missing or out of date in demo; "
                                                 "run scaffold.py install-hooks")


# A project that hasn't adopted the parameter files keeps a hook without the code gate (clinical trials, 0.9.1).
def test_install_hooks_keeps_the_code_gate_off_without_the_parameter_files(tmp_path, capsys):
    p = cmd_new("demo", tmp_path, ["r"])
    subprocess.run(["git", "-C", str(p), "rm", "-q", "analysis/params.yml"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "no parameters"], check=True)
    (p / ".git/hooks/pre-commit").write_text("#!/bin/sh\n# research-kit numbers gate (old)\n")
    (p / ".git/hooks/pre-merge-commit").unlink()
    cmd_install_hooks(p)
    hook = (p / ".git/hooks/pre-commit").read_text()
    assert "lint_code.py" not in hook and "--gate slides" in hook
    assert (p / ".git/hooks/pre-merge-commit").is_file()
    assert "note: the code gate stays off: no kit analysis/params.yml here; scaffold.py add-params turns it on" in \
        capsys.readouterr().out
    (p / "analysis" / "run.R").write_text('x <- subset(d, year > 2019)\n')
    subprocess.run(["git", "-C", str(p), "add", "analysis/run.R"], check=True)
    proc = subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "typed"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_install_hooks_turns_the_code_gate_on_once_the_parameter_files_exist(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    (p / ".git/hooks/pre-commit").write_text("#!/bin/sh\n# research-kit numbers gate (old)\n")
    cmd_install_hooks(p)
    assert "lint_code.py" in (p / ".git/hooks/pre-commit").read_text()


# An Overleaf pull that makes a merge commit and brings a bare number goes ahead with a warning;
# the paper gate counts the whole paper, so the next commit is blocked until it is fixed.
def test_a_paper_clone_merge_warns_and_commits_and_the_next_commit_is_blocked(tmp_path):
    import session_start
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    paper = p / "paper"
    assert "KIT_PAPER_MERGE=1" in (paper / ".git/hooks/pre-merge-commit").read_text()
    assert "KIT_PAPER_MERGE" not in (p / ".git/hooks/pre-merge-commit").read_text()
    assert session_start.merge_hook_line([p, paper]) is None
    coauthor = tmp_path / "coauthor"
    subprocess.run(["git", "clone", "-q", str(bare), str(coauthor)], check=True)
    (coauthor / "main.tex").write_text(MAIN.replace("Hello.", "Hello. The effect was 0.37."))
    subprocess.run(["git", "-C", str(coauthor), "commit", "-qam", "coauthor edit"], check=True)
    subprocess.run(["git", "-C", str(coauthor), "push", "-q"], check=True)
    git = lambda *a: subprocess.run(["git", "-C", str(paper), *a], capture_output=True, text=True)  # noqa: E731
    (paper / "notes.tex").write_text("Local work.\n")
    git("add", "notes.tex")
    assert git("commit", "-q", "-m", "local").returncode == 0
    pull = git("pull", "-q", "--no-rebase", "--no-edit")
    assert pull.returncode == 0, pull.stdout + pull.stderr
    assert "the merge went ahead anyway" in pull.stderr
    assert git("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode != 0          # committed
    (paper / "notes.tex").write_text("Local work, more.\n")
    git("add", "notes.tex")
    assert git("commit", "-q", "-m", "next").returncode != 0                         # blocked until fixed


def test_session_start_names_a_paper_clone_with_the_stopping_merge_hook(tmp_path):
    import session_start
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    hook = p / "paper/.git/hooks/pre-merge-commit"
    hook.write_text((p / ".git/hooks/pre-merge-commit").read_text())                 # 0.9.1's, which stops
    assert session_start.merge_hook_line([p, p / "paper"]) == (
        "hooks: the kit's merge hook is missing or out of date in paper; run scaffold.py install-hooks")
    cmd_install_hooks(p)
    assert session_start.merge_hook_line([p, p / "paper"]) is None


def test_install_hooks_keeps_a_code_gate_the_hook_already_runs(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    subprocess.run(["git", "-C", str(p), "rm", "-q", "analysis/params.yml"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-q", "-m", "no parameters"], check=True)
    cmd_install_hooks(p)
    assert "lint_code.py" in (p / ".git/hooks/pre-commit").read_text()


def test_a_conflicted_paper_pull_is_committed_with_the_warning_too(tmp_path):
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    paper = p / "paper"
    coauthor = tmp_path / "coauthor"
    subprocess.run(["git", "clone", "-q", str(bare), str(coauthor)], check=True)
    (coauthor / "main.tex").write_text(MAIN.replace("Hello.", "Hello. The effect was 0.37."))
    subprocess.run(["git", "-C", str(coauthor), "commit", "-qam", "coauthor edit"], check=True)
    subprocess.run(["git", "-C", str(coauthor), "push", "-q"], check=True)
    git = lambda *a: subprocess.run(["git", "-C", str(paper), *a], capture_output=True, text=True)  # noqa: E731
    (paper / "main.tex").write_text(MAIN.replace("Hello.", "Hello there."))
    assert git("commit", "-qam", "local").returncode == 0
    assert git("pull", "-q", "--no-rebase", "--no-edit").returncode != 0          # conflict
    (paper / "main.tex").write_text(MAIN.replace("Hello.", "Hello there. The effect was 0.37."))
    git("add", "main.tex")
    done = git("commit", "-q", "--no-edit")
    assert done.returncode == 0 and "the merge went ahead anyway" in done.stderr, done.stdout + done.stderr
    (paper / "notes.tex").write_text("Local work.\n")
    git("add", "notes.tex")
    assert git("commit", "-q", "-m", "next").returncode != 0                         # blocked until fixed


def test_an_error_still_stops_a_paper_merge(tmp_path):
    bare = bare_overleaf(tmp_path, {"main.tex": MAIN})
    p = cmd_new("demo", tmp_path, ["r"])
    cmd_attach(str(bare), p)
    paper = p / "paper"
    git = lambda *a: subprocess.run(["git", "-C", str(paper), *a], capture_output=True, text=True)  # noqa: E731
    (paper / ".lint_baseline").write_text("not a number\n")
    git("add", ".lint_baseline")
    env = {**os.environ, "KIT_PAPER_MERGE": "1"}
    hook = subprocess.run([str(paper / ".git/hooks/pre-commit")], cwd=paper, capture_output=True, text=True, env=env)
    assert hook.returncode == 2 and "the merge went ahead anyway" not in hook.stderr
