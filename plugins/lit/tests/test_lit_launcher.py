"""The launcher, `lit setup`, the fixed path and the SessionStart hook (lit spec §3)."""
import json
import os
import subprocess
import sys
from pathlib import Path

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
