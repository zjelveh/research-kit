"""Command times (lit usage spec §8): commands.jsonl's start and end lines, the exit code each command logs (the one
main() returns), lit's waits counted through lit_http.wait, SIGTERM and SIGKILL in a subprocess; and status.md's Time
section."""
import json
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import lit_cli
import lit_download
import lit_fetch
import lit_http
import lit_merge
import lit_store
import lit_views
from lit_fake import make_run, pdf, pdf_bytes, status
from lit_paths import LitError
from lit_store import Store

SCRIPTS = Path(lit_cli.__file__).resolve().parent
S2 = '''[[strand]]
id = "s2"
source = "s2"
query = "widgets"
'''
DAILY = status(429, "Insufficient budget", {"x-ratelimit-reset": "60"})


@pytest.fixture(autouse=True)
def no_session(monkeypatch):
    """These tests run inside Claude Code sessions too: its session id is set only where a test sets it."""
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


def lines(run: Path) -> list[dict]:
    return lit_store.read_jsonl(run / lit_store.COMMANDS_LOG)


def ended(run: Path) -> dict:
    (start, end) = lines(run)
    assert (start["event"], end["event"], start["id"]) == ("start", "end", end["id"])
    return end


def test_a_command_writes_a_start_and_an_end_line_with_one_id(tmp_path):
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 0
    start, end = lines(run)
    assert set(start) == {"id", "event", "command", "start", "session"}
    assert set(end) == {"id", "event", "end", "seconds", "waited", "exit"}
    assert start["id"] == end["id"] and len(start["id"]) == 12
    assert (start["event"], start["command"], end["event"], end["exit"]) == ("start", "merge", "end", 0)
    assert end["seconds"] >= 0 and end["waited"] == 0
    for t in (start["start"], end["end"]):
        when = datetime.fromisoformat(t)
        assert when.utcoffset().total_seconds() == 0 and len(t.split(".")[1]) == len("000+00:00")   # UTC, ms
    with Store.open(run, "status") as store:
        assert store.commands() == lines(run)


@pytest.mark.parametrize("session", ["s-0001", None])
def test_the_session_comes_from_claude_code_s_variable_else_null(tmp_path, monkeypatch, session):
    if session:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    run = make_run(tmp_path)
    lit_cli.main(["merge", str(run)])
    first = (run / lit_store.COMMANDS_LOG).read_text().splitlines()[0]
    assert json.loads(first)["session"] == session
    assert ('"session": null' in first) is (session is None)                        # the key is always written


def test_a_command_that_succeeds_logs_0(tmp_path):
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 0 and ended(run)["exit"] == 0


@pytest.mark.parametrize("exc", [LitError("x"), PermissionError(13, "Permission denied"), RuntimeError("boom")])
def test_an_error_under_the_lock_logs_the_code_main_returns(tmp_path, monkeypatch, capsys, exc):
    def merge(store):
        raise exc
    monkeypatch.setattr(lit_merge, "merge", merge)
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 2
    assert ended(run)["exit"] == 2
    assert capsys.readouterr().err.startswith("lit: ")


def test_an_openalex_deferral_logs_75(tmp_path, net):
    run = make_run(tmp_path)
    net.add("api.openalex.org", "/works", DAILY)
    assert lit_cli.main(["search", str(run)]) == 75 and ended(run)["exit"] == 75


def test_another_deferral_logs_76_and_the_seconds_waited(tmp_path, net):
    run = make_run(tmp_path, S2)
    net.add("api.semanticscholar.org", "/graph", status(429))
    assert lit_cli.main(["search", str(run)]) == 76
    end = ended(run)
    assert end["exit"] == 76
    backoff = [w for w in net.sleeps if w in lit_http.BACKOFF_S]
    assert backoff == list(lit_http.BACKOFF_S) and len(net.sleeps) > len(backoff)     # and S2's 3-s pacing
    assert end["waited"] == pytest.approx(sum(net.sleeps), abs=0.002)


def test_a_usage_error_is_2_and_writes_no_line(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    make_run(tmp_path)
    assert lit_store.exit_code_for(SystemExit(2), None) == 2
    assert lit_store.exit_code_for(SystemExit("not a number"), None) == 2
    assert lit_store.exit_code_for(SystemExit(None), None) == 2                    # main() returned 2 before too
    assert lit_cli.main(["merge"]) == 2
    assert "usage: lit merge" in capsys.readouterr().err
    assert list(tmp_path.rglob(lit_store.COMMANDS_LOG)) == []


def test_the_exit_code_function():
    class Deferring:
        def exit_code(self):
            return 76
    assert lit_store.exit_code_for(None, None) == 0
    assert lit_store.exit_code_for(None, Deferring()) == 76
    assert lit_store.exit_code_for(SystemExit(143), None) == 143
    assert lit_store.exit_code_for(lit_store.Busy("x"), None) == 77
    assert lit_store.exit_code_for(OSError("x"), None) == 2
    assert lit_store.exit_code_for(KeyboardInterrupt(), None) == 130


def test_an_interrupt_under_the_lock_logs_130(tmp_path):
    run = make_run(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        with Store.open(run, "merge"):
            raise KeyboardInterrupt
    assert ended(run)["exit"] == 130


def test_lit_status_writes_no_line_and_leaves_status_md_unchanged(tmp_path):
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 0
    before = lines(run)
    assert lit_cli.main(["status", str(run)]) == 0
    first = (run / "status.md").read_bytes()
    assert lit_cli.main(["status", str(run)]) == 0
    assert (run / "status.md").read_bytes() == first and lines(run) == before


def test_a_busy_command_writes_nothing_and_leaves_the_holders_lines_alone(tmp_path, capsys):
    run = make_run(tmp_path)
    with Store.open(run, "search"):
        (holder,) = lines(run)
        assert lit_cli.main(["merge", str(run)]) == 77
        assert lines(run) == [holder]
    assert [x["id"] for x in lines(run)] == [holder["id"]] * 2 and holder["command"] == "search"
    assert "is busy" in capsys.readouterr().err


def test_the_views_fail_after_the_end_line(tmp_path, monkeypatch, capsys):
    """The command returns 2; the logged code is the one from before the views (lit usage spec §8)."""
    def rebuild(store):
        raise RuntimeError("views")
    monkeypatch.setattr(lit_views, "rebuild", rebuild)
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 2 and ended(run)["exit"] == 0
    assert "crashed: RuntimeError: views" in capsys.readouterr().err


def test_the_views_are_rebuilt_when_the_end_line_cant_be_written(tmp_path, monkeypatch):
    real = lit_store.append_jsonl

    def append(path, obj):
        if obj.get("event") == "end":
            raise PermissionError(13, "Permission denied")
        real(path, obj)
    monkeypatch.setattr(lit_store, "append_jsonl", append)
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 2
    assert [x["event"] for x in lines(run)] == ["start"]
    assert (run / "status.md").read_text().startswith(lit_store.HEADER)


def test_waits_go_to_the_net_fixtures_list_and_are_counted(net):
    before = lit_http.waited()
    lit_http.wait(2.5)
    lit_http.wait(0.25)
    assert net.sleeps == [2.5, 0.25] and lit_http.waited() - before == pytest.approx(2.75)


def test_a_wait_is_counted_once_it_has_been_slept(monkeypatch):
    seen = []
    monkeypatch.setattr(lit_http, "_sleep", lambda seconds: seen.append(lit_http.waited()))
    before = lit_http.waited()
    lit_http.wait(5)
    assert seen == [before] and lit_http.waited() - before == 5


@pytest.mark.parametrize("planned, slept, counted", [(300, 3.5, 3.5), (2, 50, 2)])
def test_a_wait_cut_short_counts_only_the_time_slept(monkeypatch, planned, slept, counted):
    clock = iter([100.0, 100.0 + slept])
    monkeypatch.setattr(lit_http, "_monotonic", lambda: next(clock))

    def killed(seconds):
        raise SystemExit(143)                  # SIGTERM, as lit_cli's handler raises it, mid-wait
    monkeypatch.setattr(lit_http, "_sleep", killed)
    before = lit_http.waited()
    with pytest.raises(SystemExit):
        lit_http.wait(planned)
    assert lit_http.waited() - before == pytest.approx(counted)


def test_downloads_count_their_pacing_and_retry_waits(tmp_path, net):
    net.add("files.example.org", "/", pdf(pdf_bytes(["An invented page"])))
    net.add("x.example.org", "/429", status(429, headers={"retry-after": "1"}))
    with Store.open(make_run(tmp_path), "fetch") as store:
        before = lit_http.waited()
        dl = lit_download.Downloader(store, "fetch")
        dl.get("https://files.example.org/1.pdf")
        dl.get("https://files.example.org/2.pdf")                                 # paced
        dl.get("https://x.example.org/429")                                       # retried after 1 s, three times
        assert len(net.sleeps) >= 4 and net.sleeps.count(1) == 3
        assert lit_http.waited() - before == pytest.approx(sum(net.sleeps))


# -- killed: a subprocess, so the SIGTERM handler is the one lit_cli installs when run as a script ------------------

DRIVER = '''import sys
import time
from pathlib import Path
sys.path.insert(0, {scripts!r})
import lit_cli
import lit_merge
lit_cli._install_term()


def merge(store):
    Path({ready!r}).write_text("ready")
    time.sleep(30)


lit_merge.merge = merge
raise SystemExit(lit_cli.main(["merge", {run!r}]))
'''


def start_driver(tmp_path: Path, run: Path) -> tuple[subprocess.Popen, Path]:
    ready = tmp_path / "ready"
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER.format(scripts=str(SCRIPTS), ready=str(ready), run=str(run)))
    proc = subprocess.Popen([sys.executable, str(driver)], env=dict(os.environ))
    deadline = time.monotonic() + 10
    while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    return proc, ready


def test_sigterm_writes_the_end_line_with_143(tmp_path):
    run = make_run(tmp_path)
    proc, ready = start_driver(tmp_path, run)
    try:
        assert ready.exists(), "the driver never reached merge"
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=30) == 143
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert ended(run)["exit"] == 143


def test_lit_cli_run_as_a_script_installs_the_handler_itself(tmp_path):
    """lit_cli.py's own `__main__` turns SIGTERM into 143: `lit search` runs as a script (python -I, no driver), and
    is stopped while its first OpenAlex call waits on an HTTP proxy on 127.0.0.1 that takes the connection and never
    answers (urllib's https_proxy; nothing leaves this machine)."""
    run = make_run(tmp_path)
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(0.1)
    proxy = f"http://127.0.0.1:{server.getsockname()[1]}"
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy") and k != "LIT_NO_NETWORK"}
    env.update(http_proxy=proxy, https_proxy=proxy)
    proc = subprocess.Popen([sys.executable, "-I", str(SCRIPTS / "lit_cli.py"), "search", str(run)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    conn = None
    try:
        deadline = time.monotonic() + 20
        while conn is None and proc.poll() is None and time.monotonic() < deadline:
            try:
                conn, _ = server.accept()
            except TimeoutError:
                pass
        assert conn is not None, f"lit search never reached the proxy: {proc.communicate(timeout=30)}"
        conn.settimeout(10)
        assert conn.recv(64).startswith(b"CONNECT api.openalex.org:443 ")
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 143, err
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
        if conn is not None:
            conn.close()
        server.close()
    end = ended(run)
    assert end["exit"] == 143 and end["waited"] == 0


def test_sigkill_leaves_an_unfinished_start_line(tmp_path):
    run = make_run(tmp_path)
    proc, ready = start_driver(tmp_path, run)
    try:
        assert ready.exists(), "the driver never reached merge"
        proc.send_signal(signal.SIGKILL)
        assert proc.wait(timeout=30) == -signal.SIGKILL
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    (start,) = lines(run)
    assert (start["event"], start["command"]) == ("start", "merge")


# -- status.md's Time section (lit usage spec §8) -----------------------------------------------------------------

POINTER = "- tokens: `lit usage --run <run>`"
NOW = datetime(2026, 12, 10, 9, 0, 0, 500000, tzinfo=timezone.utc)


@pytest.fixture
def clock(monkeypatch):
    """lit_store's monotonic clock, still unless a test moves it, so a command's seconds are known."""
    now = [1000.0]
    monkeypatch.setattr(lit_store, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def time_section(text: str) -> list[str]:
    lines = text.split("\n")
    return [x for x in lines[lines.index("## Time") + 1:lines.index("## Find-copy agents")] if x]


def status_section(run: Path) -> list[str]:
    return time_section((run / "status.md").read_text())


def test_the_section_after_one_merge(tmp_path, clock):
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 0
    assert status_section(run) == ["- merge: 1 run, 0s, of which waiting 0s",
                                   "- total: 1 command, 0s, of which waiting 0s", POINTER]


def test_two_fetches_with_waits_and_a_merge(tmp_path, net, clock, monkeypatch):
    def fetch(store, client):
        lit_http.wait(21)
        clock[0] += 32.5
    monkeypatch.setattr(lit_fetch, "fetch", fetch)
    run = make_run(tmp_path)
    for command in ("fetch", "merge", "fetch"):
        assert lit_cli.main([command, str(run)]) == 0
    assert net.sleeps == [21, 21]
    assert status_section(run) == ["- fetch: 2 runs, 1m 05s, of which waiting 42s",
                                   "- merge: 1 run, 0s, of which waiting 0s",
                                   "- total: 3 commands, 1m 05s, of which waiting 42s", POINTER]


def test_an_unfinished_start(tmp_path, clock):
    run = make_run(tmp_path)
    lit_store.append_jsonl(run / lit_store.COMMANDS_LOG, {"id": "a1b2c3d4e5f6", "event": "start",
                                                          "command": "search",
                                                          "start": "2026-12-09T15:00:00.250+00:00",
                                                          "session": None})
    assert lit_cli.main(["merge", str(run)]) == 0
    assert status_section(run) == ["- merge: 1 run, 0s, of which waiting 0s",
                                   "- unfinished (killed?): search started 2026-12-09 15:00 UTC",
                                   "- total: 1 command, 0s, of which waiting 0s", POINTER]


OLD = {"calls.jsonl": None, "retired.csv": "id,merged_into,time,why\nW0002,W0001,{t},link\n",
       "distinct.csv": "a,b,time\nW0001,W0002,{t}\n"}


@pytest.mark.parametrize("name", OLD)
@pytest.mark.parametrize("when,note", [("2026-12-09T09:00:00+00:00", True),     # a day before the first command
                                       ("2026-12-10T09:00:00+00:00", False)])   # its second: no earlier
def test_a_run_with_activity_before_its_first_command(tmp_path, clock, monkeypatch, name, when, note):
    monkeypatch.setattr(lit_store, "_now", lambda: NOW)
    run = make_run(tmp_path)
    if OLD[name] is None:
        (run / name).write_text(json.dumps({"time": when, "service": "openalex", "purpose": "s1", "outcome": "ok",
                                            "request": "r1"}) + "\n")
    else:
        (run / name).write_text(OLD[name].format(t=when))
    assert lit_cli.main(["merge", str(run)]) == 0
    section = status_section(run)
    assert ("- commands before 2026-12-10 09:00 UTC have no times" in section) is note
    assert section[-1] == POINTER and len(section) == 3 + note


def test_a_run_without_commands_jsonl(tmp_path):
    run = make_run(tmp_path)
    (run / "calls.jsonl").write_text(json.dumps({"time": "2026-12-01T10:00:00+00:00", "service": "openalex",
                                                 "purpose": "s1", "outcome": "ok", "request": "r1"}) + "\n")
    with Store.open(run, "status") as store:
        text = lit_views.status_text(store)
    assert time_section(text) == ["- commands before lit 0.3.0 have no times", POINTER]
    assert not (run / lit_store.COMMANDS_LOG).exists()


def test_a_new_run_has_none_yet(tmp_path):
    run = make_run(tmp_path)
    with Store.open(run, "status"):
        pass
    assert status_section(run) == ["(none yet)", POINTER]


def test_the_section_sits_between_flow_and_find_copy_agents(tmp_path):
    run = make_run(tmp_path)
    assert lit_cli.main(["merge", str(run)]) == 0
    text = (run / "status.md").read_text()
    assert text.index("## Flow") < text.index("## Time") < text.index("## Find-copy agents")
    assert "\n\n## Time\n\n- merge: 1 run, " in text


@pytest.mark.parametrize("seconds,text", [(0, "0s"), (0.4, "0s"), (42, "42s"), (59.4, "59s"), (59.6, "1m 00s"),
                                          (60, "1m 00s"), (245, "4m 05s"), (3599, "59m 59s"), (3600, "1h 00m"),
                                          (3780, "1h 03m"), (3839, "1h 03m"), (36000, "10h 00m")])
def test_times_as_status_md_writes_them(seconds, text):
    assert lit_views.duration(seconds) == text
