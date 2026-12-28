import os
import subprocess
import sys
from pathlib import Path

from build_fixture import write
from kitlib import PLUGIN_ROOT, data_dir

KIT = PLUGIN_ROOT / "bin" / "kit"


def kit(*args, cwd=None, env=None, stdin=""):
    return subprocess.run([str(KIT), *args], cwd=cwd, env={**os.environ, **(env or {})}, input=stdin,
                          capture_output=True, text=True, timeout=120)


def kit_project(tmp_path):
    p = tmp_path / "proj"
    write(p / ".claude" / "research.yml", "venue: undecided\n")
    (p / "sub").mkdir()
    return p


def test_runs_a_script_with_the_kit_python(tmp_path):
    r = kit("personal.py", "where")
    assert r.returncode == 0 and r.stdout.strip() == os.environ["KIT_PERSONAL_DIR"]


def test_which_customize_where_and_python_pass_through():
    assert kit("which", "rules").stdout.strip().endswith("defaults/rules.md")
    assert kit("where").stdout.strip() == os.environ["KIT_PERSONAL_DIR"]
    assert kit("python", "-c", "import yaml, sys; print(sys.prefix)").stdout.strip() == sys.prefix


def test_refuses_paths_and_unknown_scripts():
    r = kit("../scripts/personal.py", "where")
    assert r.returncode == 2 and "not a path" in r.stderr
    r = kit("nope.py")
    assert r.returncode == 2 and "no script nope.py" in r.stderr
    assert kit("bogus").returncode == 2


def test_session_start_is_silent_outside_a_kit_project(tmp_path):
    link = data_dir() / "plugin"
    link.unlink()
    r = kit("session-start", cwd=tmp_path, env={"CLAUDE_PROJECT_DIR": str(tmp_path)}, stdin="{}")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not link.exists()                                # created nothing
    link.symlink_to(PLUGIN_ROOT)


def test_session_start_in_a_project_subfolder_runs_and_repoints(tmp_path):
    p = kit_project(tmp_path)
    link = data_dir() / "plugin"
    link.unlink()
    link.symlink_to(tmp_path)
    r = kit("session-start", cwd=p / "sub", env={"CLAUDE_PROJECT_DIR": str(tmp_path)}, stdin="{}")
    assert r.returncode == 0 and "=== research-kit session context ===" in r.stdout
    assert link.resolve() == PLUGIN_ROOT.resolve()


def test_session_start_without_an_environment_says_so_and_exits_0(tmp_path):
    p = kit_project(tmp_path)
    r = kit("session-start", cwd=p, env={"KIT_VENV": str(tmp_path / "none")}, stdin="{}")
    assert r.returncode == 0
    assert "ERROR research-kit: the kit's Python environment" in r.stdout and 'bin/kit" setup' in r.stdout


def test_setup_keeps_a_working_environment_and_makes_the_stable_path(tmp_path):
    link = data_dir() / "plugin"
    link.unlink()
    r = kit("setup")
    assert r.returncode == 0, r.stderr
    assert link.resolve() == PLUGIN_ROOT.resolve()


def test_setup_from_a_worktree_leaves_a_working_stable_path_and_says_so(tmp_path, monkeypatch, capsys):
    import stable_path
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    write(tmp_path / "wt" / ".git", f"gitdir: {main}/.git/worktrees/wt\n")
    plugin = tmp_path / "wt" / "plugins" / "kit"
    write(plugin / "bin" / "kit", "#!/bin/sh\n")
    link = data_dir() / "plugin"
    monkeypatch.setattr(stable_path, "PLUGIN_ROOT", plugin)
    assert stable_path.main() == 0
    assert Path(os.readlink(link)) == PLUGIN_ROOT
    assert capsys.readouterr().out == (
        f"research-kit: environment ready; stable path {link} left at {PLUGIN_ROOT}; this plugin ({plugin}) is in a "
        "git worktree, so commands through the stable path run that copy\n")
    link.unlink()                                           # no working copy there: setup links this one
    assert stable_path.main() == 0
    assert Path(os.readlink(link)) == plugin
    assert capsys.readouterr().out == (
        f"research-kit: environment ready; {link} -> {plugin}\nresearch-kit: this plugin is in a git worktree; before "
        "removing the worktree, point the stable path at another copy with that copy's `bin/kit setup`\n")
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


def test_setup_refuses_a_broken_environment(tmp_path):
    (tmp_path / "venv").mkdir()
    r = kit("setup", env={"KIT_VENV": str(tmp_path / "venv")})
    assert r.returncode == 2 and "cannot import yaml" in r.stderr


def test_setup_creates_an_environment_with_uv(tmp_path):
    """A fake uv: `uv venv P` links P to the test Python's venv; `uv pip install` records its arguments."""
    fake = tmp_path / "bin" / "uv"
    write(fake, "#!/bin/sh\n"
                f'echo "$@" >> "{tmp_path}/uv.log"\n'
                'if [ "$1" = venv ]; then for a; do last=$a; done; '
                f'ln -s "{sys.prefix}" "$last"; fi\n')
    fake.chmod(0o755)
    venv = tmp_path / "new" / "venv"
    r = kit("setup", env={"KIT_VENV": str(venv), "PATH": f"{fake.parent}:{os.environ['PATH']}"})
    assert r.returncode == 0, r.stderr
    log = (tmp_path / "uv.log").read_text()
    assert "venv --quiet --python >=3.12" in log and "pip install --quiet --python" in log
    assert str(PLUGIN_ROOT / "requirements.txt") in log


def test_setup_that_fails_removes_what_it_created(tmp_path):
    """A fake uv whose `pip install` fails after `uv venv` made the folder: a rerun must not find a half-made one."""
    fake = tmp_path / "bin" / "uv"
    write(fake, "#!/bin/sh\n"
                'if [ "$1" = venv ]; then for a; do last=$a; done; mkdir -p "$last/bin"; exit 0; fi\n'
                "exit 1\n")
    fake.chmod(0o755)
    venv = tmp_path / "new" / "venv"
    r = kit("setup", env={"KIT_VENV": str(venv), "PATH": f"{fake.parent}:{os.environ['PATH']}"})
    assert r.returncode == 2 and "creating" in r.stderr and "failed" in r.stderr
    assert not os.path.lexists(venv)


def test_setup_without_uv_says_how_to_get_it(tmp_path):
    r = kit("setup", env={"KIT_VENV": str(tmp_path / "venv"), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2 and "uv is not on the PATH" in r.stderr


# -- the pinned packages in an existing environment, and kit format (code rules spec §4) ---------------------------------

def env_without_formatters(tmp_path, extra=()):
    """A real environment that imports yaml but has neither formatter, as one made before the pins; `extra` names
    (package, version) records to add, for a package at another version."""
    import yaml
    venv = tmp_path / "old-venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True)
    site = Path(subprocess.run([str(venv / "bin" / "python"), "-c", "import sysconfig; print(sysconfig.get_path("
                                "'purelib'))"], check=True, capture_output=True, text=True).stdout.strip())
    real = Path(yaml.__file__).parent
    (site / "yaml").symlink_to(real)
    for dist in real.parent.glob("[Pp][Yy][Yy][Aa][Mm][Ll]-*.dist-info"):
        (site / dist.name).symlink_to(dist)
    for name, version in extra:
        write(site / f"{name.replace('-', '_')}-{version}.dist-info" / "METADATA",
              f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    return venv


def fake_uv(tmp_path, pip_exit=0, message=""):
    """A uv that records its arguments; `uv pip install` prints the message and exits with pip_exit."""
    fake = tmp_path / "bin" / "uv"
    write(fake, "#!/bin/sh\n"
                f'echo "$@" >> "{tmp_path}/uv.log"\n'
                f'if [ "$1" = pip ]; then echo "{message}" >&2; exit {pip_exit}; fi\n')
    fake.chmod(0o755)
    return {"PATH": f"{fake.parent}:{os.environ['PATH']}"}


def test_setup_installs_the_pins_an_existing_environment_lacks(tmp_path):
    venv = env_without_formatters(tmp_path)
    r = kit("setup", env={"KIT_VENV": str(venv), **fake_uv(tmp_path)})
    assert r.returncode == 0, r.stderr
    log = (tmp_path / "uv.log").read_text().splitlines()
    assert log == [f"pip install --quiet --python {venv}/bin/python -r {PLUGIN_ROOT / 'requirements.txt'}"]
    assert "ruff==0.17.8" in r.stderr and "air-formatter==0.13.0" in r.stderr     # it says what it installs


def test_setup_installs_a_pin_at_another_version(tmp_path):
    venv = env_without_formatters(tmp_path, [("ruff", "0.1.0"), ("air-formatter", "0.13.0")])
    r = kit("setup", env={"KIT_VENV": str(venv), **fake_uv(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert "pip install" in (tmp_path / "uv.log").read_text()
    assert "ruff==0.17.8 (has 0.1.0)" in r.stderr and "air-formatter" not in r.stderr


def test_setup_with_every_pin_in_place_needs_no_uv(tmp_path):
    r = kit("setup", env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr


def test_setup_offline_with_a_pin_missing_fails_and_keeps_the_environment(tmp_path):
    venv = env_without_formatters(tmp_path)
    link = data_dir() / "plugin"
    link.unlink(missing_ok=True)
    r = kit("setup", env={"KIT_VENV": str(venv), **fake_uv(tmp_path, 2, "error: no network")})
    assert r.returncode == 2
    assert link.resolve() == PLUGIN_ROOT.resolve()                # the stable path is made all the same
    assert "error: no network" in r.stderr                       # uv's own message
    assert f"kit setup: installing ruff==0.17.8 air-formatter==0.13.0 into {venv} failed; it needs the network " \
           "once" in r.stderr
    assert (venv / "bin" / "python").exists()
    assert "environment ready" not in r.stdout and f"research-kit: stable path {link} -> " in r.stdout


def test_setup_without_uv_when_a_pin_is_missing_says_how_to_get_it(tmp_path):
    venv = env_without_formatters(tmp_path)
    link = data_dir() / "plugin"
    link.unlink(missing_ok=True)
    r = kit("setup", env={"KIT_VENV": str(venv), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2
    assert link.resolve() == PLUGIN_ROOT.resolve()
    assert r.stderr.rstrip().endswith("install it (https://docs.astral.sh/uv/) and rerun")     # said last
    assert "lacks ruff==0.17.8 air-formatter==0.13.0" in r.stderr and "uv is not on the PATH" in r.stderr
    assert "environment ready" not in r.stdout


def test_kit_format_lays_out_each_file_by_its_settings(tmp_path):
    p = tmp_path / "proj"
    write(p / "air.toml", "[format]\nline-width = 120\n")
    write(p / "sub" / "ruff.toml", "line-length = 20\n")             # a nested file governs the files under it
    write(p / "a.R", "x<-c(1,2)\n")
    write(p / "sub" / "b.py", "x = [aaaaaa, bbbbbbb, ccccccc]\n")
    r = kit("format", "a.R", "sub/b.py", cwd=p)
    assert r.returncode == 0, r.stderr
    assert (p / "a.R").read_text() == "x <- c(1, 2)\n"
    assert (p / "sub" / "b.py").read_text() == "x = [\n    aaaaaa,\n    bbbbbbb,\n    ccccccc,\n]\n"


def test_kit_format_refuses_other_files_a_missing_file_and_a_missing_formatter(tmp_path):
    write(tmp_path / "notes.md", "# Notes\n")
    write(tmp_path / "a.R", "x<-1\n")
    r = kit("format", "notes.md", cwd=tmp_path)
    assert r.returncode == 2 and "kit format: notes.md is not an R or Python file" in r.stderr
    r = kit("format", "gone.py", cwd=tmp_path)
    assert r.returncode == 2 and "kit format: no file gone.py" in r.stderr
    r = kit("format", "a.R", cwd=tmp_path, env={"KIT_VENV": str(env_without_formatters(tmp_path))})
    assert r.returncode == 2
    assert "kit format: the kit's environment has no air (air-formatter 0.13.0); run kit setup" in r.stderr
    assert (tmp_path / "a.R").read_text() == "x<-1\n"


def test_kit_format_reports_a_file_that_does_not_parse(tmp_path):
    write(tmp_path / "a.R", "x <- c(1,\n")
    r = kit("format", "a.R", cwd=tmp_path)
    assert r.returncode == 1 and "parse" in r.stderr


def test_hooks_json_runs_the_launcher():
    import json
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"][0]["hooks"]
    assert hooks == [{"type": "command", "command": '"${CLAUDE_PLUGIN_ROOT}/bin/kit" session-start', "timeout": 30}]


def test_session_start_through_a_symlinked_folder_finds_the_project(tmp_path):
    p = kit_project(tmp_path)
    link = tmp_path / "ln"
    link.symlink_to(p / "sub")
    r = kit("session-start", cwd=link, env={"PWD": str(link), "CLAUDE_PROJECT_DIR": str(tmp_path)}, stdin="{}")
    assert "=== research-kit session context ===" in r.stdout


def test_works_without_home_when_the_data_folder_is_given(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "HOME"}
    r = subprocess.run([str(KIT), "where"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_relative_kit_folders_are_refused_and_create_nothing(tmp_path):
    for var in ("KIT_DATA_DIR", "KIT_VENV"):
        r = kit("setup", cwd=tmp_path, env={var: "rel"})
        assert r.returncode == 2 and f"{var} must be an absolute path" in r.stderr
        assert not (tmp_path / "rel").exists()
    p = kit_project(tmp_path)
    r = kit("session-start", cwd=p, env={"KIT_DATA_DIR": "rel"}, stdin="{}")
    assert r.returncode == 0 and "ERROR research-kit: KIT_DATA_DIR must be an absolute path" in r.stdout


# -- the reminders' hooks (kit hooks spec §3.1) ------------------------------------------------------------------------

def test_hooks_json_runs_the_reminders():
    import json
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    assert hooks["PreToolUse"] == [{"matcher": "Edit|Write|MultiEdit|WebSearch|Skill", "hooks": [
        {"type": "command", "command": '"${CLAUDE_PLUGIN_ROOT}/bin/kit" pre-tool', "timeout": 10}]}]
    assert {"matcher": "Bash", "hooks": [
        {"type": "command", "command": '"${CLAUDE_PLUGIN_ROOT}/bin/kit" post-bash', "timeout": 10}]} in hooks["PostToolUse"]


def hook_input(cwd, tool, tool_input, event="PreToolUse"):
    import json
    return json.dumps({"session_id": "s-1", "cwd": str(cwd), "hook_event_name": event, "tool_name": tool,
                       "tool_input": tool_input})


SEARCH = ("WebSearch", {"query": "widgets"})
CURL = ("Bash", {"command": "curl -o r.pdf https://example.org/r"})


def test_the_reminders_are_silent_outside_a_kit_project(tmp_path):
    (tmp_path / "r.pdf").write_bytes(b"%PDF-1.4\n")
    r = kit("pre-tool", cwd=tmp_path, stdin=hook_input(tmp_path, *SEARCH))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    r = kit("post-bash", cwd=tmp_path, stdin=hook_input(tmp_path, *CURL, event="PostToolUse"))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not (data_dir() / "hooks").exists()


def test_the_reminders_answer_through_the_launcher_in_a_kit_project(tmp_path):
    import json
    p = kit_project(tmp_path)
    r = kit("pre-tool", cwd=tmp_path, stdin=hook_input(p, *SEARCH))
    assert r.returncode == 0 and json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    (p / "r.pdf").write_bytes(b"%PDF-1.4\n")
    r = kit("post-bash", cwd=tmp_path, stdin=hook_input(p, *CURL, event="PostToolUse"))
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert r.returncode == 0 and out["hookEventName"] == "PostToolUse" and "You downloaded" in out["additionalContext"]


def fake_python(tmp_path, code=0):
    """A stand-in for the kit's Python that writes down each time it is started, and its arguments."""
    venv, calls = tmp_path / "fake-venv", tmp_path / "calls.txt"
    write(venv / "bin" / "python", f'#!/bin/sh\necho "$@" >> "{calls}"\ncat >/dev/null\nexit {code}\n')
    (venv / "bin" / "python").chmod(0o755)
    return {"KIT_VENV": str(venv)}, calls


def test_pre_tool_starts_one_python_without_the_environment_probe_and_exits_0(tmp_path):
    p = kit_project(tmp_path)
    env, calls = fake_python(tmp_path, code=3)
    r = kit("pre-tool", cwd=p, env=env, stdin=hook_input(p, *SEARCH))
    assert (r.returncode, r.stdout) == (0, "")
    assert calls.read_text() == f"{PLUGIN_ROOT}/scripts/hook_rules.py pre-tool\n"


def test_post_bash_starts_python_only_for_curl_or_wget(tmp_path):
    p = kit_project(tmp_path)
    env, calls = fake_python(tmp_path)
    for command in ("ls -l", "git status"):
        assert kit("post-bash", cwd=p, env=env, stdin=hook_input(p, "Bash", {"command": command})).returncode == 0
    assert not calls.exists()
    for command in ("curl -O https://example.org/a.pdf", "wget https://example.org/a.pdf"):
        assert kit("post-bash", cwd=p, env=env, stdin=hook_input(p, "Bash", {"command": command})).returncode == 0
    assert calls.read_text() == f"{PLUGIN_ROOT}/scripts/hook_rules.py post-bash\n" * 2


def test_the_reminders_without_the_kits_python_are_silent(tmp_path):
    p = kit_project(tmp_path)
    for env in ({"KIT_VENV": str(tmp_path / "none")}, {"KIT_DATA_DIR": "relative"}):
        for cmd, given in (("pre-tool", SEARCH), ("post-bash", CURL)):
            r = kit(cmd, cwd=p, env=env, stdin=hook_input(p, *given))
            assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), (cmd, env)
