"""The launcher, `lit setup`, the fixed path and the SessionStart hook (lit spec §3)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import lit_cli
import lit_paths

PLUGIN = Path(__file__).resolve().parents[1]
LIT = PLUGIN / "bin" / "lit"


def lit(*args, env=None, stdin=""):
    return subprocess.run([str(LIT), *args], env={**os.environ, "LIT_PYTHON": sys.executable, **(env or {})},
                          input=stdin, capture_output=True, text=True, timeout=60)


def test_help_and_an_unknown_command():
    r = lit("help")
    assert r.returncode == 0 and "lit <command>" in r.stdout and "setup" in r.stdout
    r = lit("nope")
    assert r.returncode == 2 and "unknown command nope" in r.stderr
    assert lit().returncode == 2


def test_a_python_that_is_too_old_or_missing_is_named(tmp_path):
    old = tmp_path / "python3.9"
    old.write_text("#!/bin/sh\necho 3.9.7\nexit 1\n")
    old.chmod(0o755)
    r = lit("help", env={"LIT_PYTHON": str(old)})
    assert r.returncode == 2 and "Python 3.9.7" in r.stderr and "3.11 or later" in r.stderr
    r = lit("help", env={"LIT_PYTHON": str(tmp_path / "missing")})
    assert r.returncode == 2 and "not found" in r.stderr


def test_setup_writes_the_template_once_and_points_the_fixed_path(capsys):
    assert lit_cli.main(["setup"]) == 0
    out = capsys.readouterr().out
    link = lit_paths.data_dir() / "plugin"
    assert link.is_symlink() and link.resolve() == PLUGIN.resolve()
    assert (lit_paths.config_dir() / "settings.toml").read_text() == lit_paths.SETTINGS_TEMPLATE
    assert "settings.toml" in out and "poppler" in out
    (lit_paths.config_dir() / "settings.toml").write_text('contact_email = ""\n')
    assert lit_cli.main(["setup"]) == 0
    assert (lit_paths.config_dir() / "settings.toml").read_text() == 'contact_email = ""\n'


def test_setup_refuses_a_folder_where_the_link_goes(capsys):
    (lit_paths.data_dir() / "plugin").mkdir(parents=True)
    assert lit_cli.main(["setup"]) == 2
    assert "is not a symlink" in capsys.readouterr().err


def test_the_session_start_hook_is_silent_and_repoints(tmp_path):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    link.symlink_to(tmp_path)
    r = lit("session-start", stdin='{"session_id": "x"}')
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert link.resolve() == PLUGIN.resolve()
    r = lit("session-start", env={"LIT_DATA_DIR": "relative"})
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_the_hook_is_shell_only(tmp_path):
    r = lit("session-start", env={"LIT_PYTHON": str(tmp_path / "missing")})
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert (lit_paths.data_dir() / "plugin").resolve() == PLUGIN.resolve()


def test_hooks_json_runs_the_launcher():
    entry = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"][0]
    assert entry["hooks"][0]["command"] == '"${CLAUDE_PLUGIN_ROOT}/bin/lit" session-start'
    assert entry["matcher"] == "startup|resume|clear|compact"


def test_a_crash_is_one_line_without_secrets_and_exit_2(monkeypatch, capsys):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-123")

    def boom(args):
        raise RuntimeError("an odd answer holding k-secret-123")
    monkeypatch.setitem(lit_cli.COMMANDS, "probe", boom)
    assert lit_cli.main(["probe"]) == 2
    assert capsys.readouterr().err == "lit: crashed: RuntimeError: an odd answer holding [removed]\n"


def test_the_hook_leaves_a_real_folder_at_the_fixed_path_alone():
    folder = lit_paths.data_dir() / "plugin"
    folder.mkdir(parents=True)
    (folder / "mine.txt").write_text("mine\n")
    r = lit("session-start")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not folder.is_symlink() and sorted(p.name for p in folder.iterdir()) == ["mine.txt"]


def test_the_hook_uses_xdg_data_home(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "LIT_DATA_DIR"}
    for xdg, where in ((str(tmp_path / "xdg"), tmp_path / "xdg" / "lit" / "plugin"),
                       ("relative", Path(env["HOME"]) / ".local" / "share" / "lit" / "plugin")):
        r = subprocess.run([str(LIT), "session-start"], env={**env, "XDG_DATA_HOME": xdg, "LIT_PYTHON": sys.executable},
                           input="", capture_output=True, text=True, timeout=60)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
        assert where.is_symlink() and where.resolve() == PLUGIN.resolve(), xdg


def test_the_crash_line_hides_the_keys_when_lit_paths_cant_be_imported(monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-123")
    monkeypatch.setitem(sys.modules, "lit_paths", None)              # `import lit_paths` raises ImportError
    assert lit_cli.crash_text(RuntimeError("an answer holding k-secret-123 here")) == \
        "RuntimeError: an answer holding [removed] here"


def test_help_lists_the_retrieval_commands(capsys):
    import lit_cli
    assert lit_cli.main(["help"]) == 0
    out = capsys.readouterr().out
    for cmd in ("fetch <run>", "inbox <run> [folder] [--apply] [--as <file.pdf>=W0012 ...]",
                "confirm <run> W0012 yes|no"):
        assert cmd in out, cmd


def lit_copy(root):
    """A working copy of lit: a folder with bin/lit, the real launcher, so the shell hook can run from it."""
    (root / "bin").mkdir(parents=True)
    shutil.copy2(LIT, root / "bin" / "lit")
    return root


def layout(root, kind):
    """A lit copy in a git checkout of this kind: a linked worktree (its .git file names <main>/.git/worktrees/wt, as is
    or relative), a main checkout (a .git folder), or a submodule (its .git file names <super>/.git/modules/sub)."""
    (root / "main" / ".git" / "worktrees" / "wt").mkdir(parents=True)
    top = root / "top"
    top.mkdir()
    if kind == "main":
        (top / ".git").mkdir()
    else:
        (top / ".git").write_text("gitdir: " + {"worktree": f"{root}/main/.git/worktrees/wt",
                                                "relative": "../main/.git/worktrees/wt",
                                                "submodule": f"{root}/main/.git/modules/sub"}[kind] + "\n")
    return lit_copy(top / "plugins" / "lit")


@pytest.mark.parametrize("kind,worktree", [("worktree", True), ("relative", True), ("main", False),
                                           ("submodule", False)])
def test_a_linked_worktree_is_told_by_its_git_file(tmp_path, kind, worktree):
    assert lit_paths.in_linked_worktree(layout(tmp_path, kind)) is worktree


def test_a_git_file_without_a_gitdir_line_or_a_nearer_git_folder_is_no_worktree(tmp_path):
    plugin = layout(tmp_path, "worktree")
    (plugin / ".git").mkdir()                                       # the first .git above wins
    assert not lit_paths.in_linked_worktree(plugin)
    (plugin / ".git").rmdir()
    (tmp_path / "top" / ".git").write_text("not a gitdir line\n")
    assert not lit_paths.in_linked_worktree(plugin)


LINES = [("gitdir: {m}/.git/worktrees/wt\r\n", True), (" gitdir: {m}/.git/worktrees/wt\n", False),
         ("gitdir: {m}/.git/worktrees\r\n", False), ("gitdir:\t{m}/.git/worktrees/wt", True), ("gitdir: \n", False)]


@pytest.mark.parametrize("line,worktree", LINES)
def test_a_git_files_line_is_read_as_the_hook_reads_it(tmp_path, line, worktree):
    root = tmp_path / ("worktrees" if line == "gitdir: \n" else "plain")  # an empty gitdir joins to the .git's folder
    plugin = layout(root, "worktree")
    (root / "top" / ".git").write_bytes(line.format(m=root / "main").encode())
    assert lit_paths.in_linked_worktree(plugin) is worktree


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_git_file_that_cant_be_read_is_no_worktree(tmp_path):
    plugin = layout(tmp_path, "worktree")
    (tmp_path / "top" / ".git").chmod(0)
    try:
        assert not lit_paths.in_linked_worktree(plugin)
    finally:
        (tmp_path / "top" / ".git").chmod(0o644)


@pytest.mark.parametrize("kind,kept", [("worktree", True), ("relative", True), ("main", False), ("submodule", False)])
def test_a_worktree_copy_leaves_a_link_to_a_working_copy_alone(tmp_path, kind, kept):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    other = lit_copy(tmp_path / "installed")
    link.symlink_to(other)
    plugin = layout(tmp_path, kind)
    assert lit_paths.link_fixed_path(plugin) == (other if kept else None)
    assert Path(os.readlink(link)) == (other if kept else plugin)


@pytest.mark.parametrize("before", ["none", "dangling", "no launcher"])
def test_a_worktree_copy_repairs_a_link_that_leads_to_no_working_copy(tmp_path, before):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    if before == "dangling":
        link.symlink_to(tmp_path / "removed-worktree")
    elif before == "no launcher":
        (tmp_path / "empty").mkdir()
        link.symlink_to(tmp_path / "empty")
    plugin = layout(tmp_path, "worktree")
    assert lit_paths.link_fixed_path(plugin) is None
    assert Path(os.readlink(link)) == plugin


def test_a_kept_link_is_told_by_the_folder_it_leads_to_and_one_to_this_copy_is_no_kept_link(tmp_path):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    other = lit_copy(tmp_path / "installed")
    link.symlink_to(os.path.relpath(other, link.parent))                    # relative to the link's folder
    plugin = layout(tmp_path, "worktree")
    assert lit_paths.link_fixed_path(plugin) == other.resolve()
    (tmp_path / "alias").symlink_to(tmp_path / "top")                       # this copy, by another name
    link.unlink()
    link.symlink_to(tmp_path / "alias" / "plugins" / "lit")
    assert lit_paths.link_fixed_path(plugin) is None


def test_a_worktree_copy_still_refuses_a_folder_where_the_link_goes(tmp_path):
    lit_copy(lit_paths.data_dir() / "plugin")
    with pytest.raises(lit_paths.LitError, match="is not a symlink"):
        lit_paths.link_fixed_path(layout(tmp_path, "worktree"))


def test_setup_from_a_worktree_says_it_left_the_link(tmp_path, monkeypatch, capsys):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    other = lit_copy(tmp_path / "installed")
    link.symlink_to(other)
    plugin = layout(tmp_path, "worktree")
    monkeypatch.setattr(lit_paths, "PLUGIN_ROOT", plugin)
    assert lit_cli.main(["setup"]) == 0
    assert Path(os.readlink(link)) == other
    out = capsys.readouterr().out
    assert (f"lit: {link} left at {other}; this plugin ({plugin}) is in a git worktree, so commands through the fixed "
            "path run that copy\n") in out
    assert f"-> {plugin}" not in out
    link.unlink()                                                   # no link: setup links this copy, and says so
    assert lit_cli.main(["setup"]) == 0
    assert Path(os.readlink(link)) == plugin
    assert ("lit: this plugin is in a git worktree; before removing the worktree, point the fixed path at another copy "
            "with that copy's `bin/lit setup`\n") in capsys.readouterr().out


SHELLS = [s for s in ("sh", "dash", "bash") if shutil.which(s)]


def hook(plugin, shell):
    return subprocess.run([shell, str(plugin / "bin" / "lit"), "session-start"], env=dict(os.environ),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("kind,kept", [("worktree", True), ("relative", True), ("main", False), ("submodule", False)])
def test_the_hook_in_a_worktree_leaves_a_link_to_a_working_copy_alone(tmp_path, shell, kind, kept):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    other = lit_copy(tmp_path / "installed")
    link.symlink_to(other)
    plugin = layout(tmp_path, kind)
    r = hook(plugin, shell)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert link.resolve() == (other if kept else plugin).resolve()


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("before", ["none", "dangling", "no launcher"])
def test_the_hook_in_a_worktree_repairs_a_link_that_leads_to_no_working_copy(tmp_path, shell, before):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    if before == "dangling":
        link.symlink_to(tmp_path / "removed-worktree")
    elif before == "no launcher":
        (tmp_path / "empty").mkdir()
        link.symlink_to(tmp_path / "empty")
    plugin = layout(tmp_path, "worktree")
    r = hook(plugin, shell)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert link.is_symlink() and link.resolve() == plugin.resolve()


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("line,worktree", LINES)
def test_the_hook_reads_a_git_files_line_as_python_does(tmp_path, shell, line, worktree):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    other = lit_copy(tmp_path / "installed")
    link.symlink_to(other)
    root = tmp_path / ("worktrees" if line == "gitdir: \n" else "plain")
    plugin = layout(root, "worktree")
    (root / "top" / ".git").write_bytes(line.format(m=root / "main").encode())
    r = hook(plugin, shell)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert link.resolve() == (other if worktree else plugin).resolve()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
@pytest.mark.parametrize("shell", SHELLS)
def test_the_hook_repoints_when_the_git_file_cant_be_read(tmp_path, shell):
    link = lit_paths.data_dir() / "plugin"
    link.parent.mkdir(parents=True)
    link.symlink_to(lit_copy(tmp_path / "installed"))
    plugin = layout(tmp_path, "worktree")
    (tmp_path / "top" / ".git").chmod(0)
    try:
        r = hook(plugin, shell)
    finally:
        (tmp_path / "top" / ".git").chmod(0o644)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert link.resolve() == plugin.resolve()
