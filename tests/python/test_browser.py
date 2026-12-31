"""The browser driver (explainer spec section 5.3): what a check needs from it, on small pages made here."""
import itertools
import os
import socket
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT / "plugins" / "kit" / "scripts"))
import browser  # noqa: E402
from kitlib import KitError  # noqa: E402

needs_browser = pytest.mark.skipif(browser.find() is None, reason="no Chrome or Chromium on this computer")
PAGE = """<!doctype html><meta name=viewport content="width=device-width"><style>body{margin:0;height:3000px}
#k{position:absolute;left:50px;top:300px;width:40px;height:40px;background:teal}</style><div id=k></div><script>
const k=document.getElementById('k');let on=null;window.log=[];
k.addEventListener('touchstart',e=>e.preventDefault(),{passive:false});
k.addEventListener('pointerdown',e=>{on=e.clientX-k.offsetLeft;k.setPointerCapture(e.pointerId);log.push(e.pointerType)});
k.addEventListener('pointermove',e=>{if(on!==null)k.style.left=e.clientX-on+'px'});k.addEventListener('pointerup',()=>{on=null});
addEventListener('keydown',e=>log.push(e.key));%s</script>"""


def page(folder, script=""):
    path = folder / "page.html"
    path.write_text(PAGE % script, encoding="utf-8")
    return path.as_uri()


@needs_browser
def test_a_drag_by_mouse_and_by_touch(tmp_path):
    with browser.Browser(browser.find()) as b:
        for width, touch in ((1200, False), (390, True)):
            b.open(page(tmp_path), width, 800)
            b.drag((70, 320), (170, 380), touch=touch)
            assert b.js("[k.offsetLeft, scrollY, innerWidth]") == [150, 0, width]
        b.key("ArrowLeft")
        assert b.js("log") == ["touch", "ArrowLeft"]


@needs_browser
def test_errors_and_requests_are_kept_until_the_next_page(tmp_path):
    outside = page(tmp_path, "new Image().src='https://example.invalid/a.png';new Image().src='photo.png';"
                             "new WebSocket('wss://example.invalid/');new Image().src='data:image/gif;base64,AA==';"
                             "console.error('told');throw new Error('broken')")
    asked = [(tmp_path / "photo.png").as_uri(), "https://example.invalid/a.png", "wss://example.invalid/"]
    with browser.Browser(browser.find()) as b:
        b.open(outside, 1200, 800)
        assert sorted(b.errors) == ["Error: broken", "told"] and sorted(b.requests) == asked
        b.open(page(tmp_path) + "#here", 1200, 800)
        assert (b.errors, b.requests) == ([], [])
        with pytest.raises(browser.PageError, match="^ReferenceError"):
            b.js("missing")


@needs_browser
def test_no_request_leaves_the_browser(tmp_path):
    """By number, by name and as a websocket, to a server on this computer."""
    with socket.create_server(("127.0.0.1", 0)) as server, browser.Browser(browser.find()) as b:
        port = server.getsockname()[1]
        b.open(page(tmp_path, f"for(const h of ['127.0.0.1','localhost'])new Image().src=`http://${{h}}:{port}/a.png`;"
                              f"new WebSocket('ws://127.0.0.1:{port}/')"), 1200, 800)
        assert len(b.requests) == 3
        server.settimeout(1)
        with pytest.raises(TimeoutError):
            server.accept()


@needs_browser
def test_dark_and_the_size_of_an_image(tmp_path):
    with browser.Browser(browser.find()) as b:
        b.open(page(tmp_path), 900, 600, dark=True)
        assert b.js("matchMedia('(prefers-color-scheme: dark)').matches")
        for whole, height in ((False, 600), (True, 3000)):
            b.image(tmp_path / "i.png", whole=whole)
            data = (tmp_path / "i.png").read_bytes()
            assert [int.from_bytes(data[i:i + 4], "big") for i in (16, 20)] == [900, height]


@needs_browser
@pytest.mark.parametrize("ending", ["normal", "error", "interrupt"])
def test_no_process_and_no_profile_are_left(tmp_path, ending):
    raised = {"normal": None, "error": KitError("x"), "interrupt": KeyboardInterrupt()}[ending]
    try:
        with browser.Browser(browser.find()) as b:
            group, profile = b.process.pid, b.profile
            b.open(page(tmp_path), 1200, 800)
            if raised:
                raise raised
    except (KitError, KeyboardInterrupt):
        pass
    assert not Path(profile).exists()
    with pytest.raises(ProcessLookupError):
        os.killpg(group, 0)


@needs_browser
def test_a_page_that_never_loads(tmp_path, monkeypatch):
    with browser.Browser(browser.find()) as b:
        monkeypatch.setattr(browser, "ANSWER", 1.5)
        with pytest.raises(KitError, match="within 2 seconds"):
            b.open(page(tmp_path, "for(;;);"), 1200, 800)


def test_the_time_limit_holds_while_events_arrive(monkeypatch):
    b, clock = browser.Browser("the browser"), itertools.count()
    b.read, b.write = os.pipe()
    monkeypatch.setattr(browser, "time", SimpleNamespace(monotonic=lambda: next(clock)))      # each look costs a second
    b.buffer = b'{"method": "Page.loadEventFired"}\0' * 40 + b'{"id": 1, "result": {}}\0'
    with pytest.raises(KitError, match="didn't answer Page.enable within 30 seconds"):
        b.ask("Page.enable")
    os.close(b.read)
    os.close(b.write)


def test_a_browser_that_does_not_answer_ends_with_its_helpers(tmp_path, monkeypatch):
    program, helper = tmp_path / "chrome", tmp_path / "helper"
    program.write_text(f"#!/bin/sh\nsleep 60 &\necho $! > '{helper}'\nwait\n")
    program.chmod(0o755)
    monkeypatch.setattr(browser, "ANSWER", 1.0)
    monkeypatch.setattr(browser, "GOODBYE", .2)
    with pytest.raises(KitError, match="didn't answer Target.getTargets"), browser.Browser(str(program)):
        pass
    status = Path("/proc") / helper.read_text().strip() / "stat"
    for _ in range(100):
        if not status.exists() or status.read_text().rpartition(")")[2].split()[0] == "Z":
            return
        time.sleep(.05)
    pytest.fail("the browser's helper still runs")


def test_which_browser(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("KIT_CHROME", raising=False)
    assert browser.find() is None
    program = tmp_path / "chromium"
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    assert browser.find() == str(program)
    monkeypatch.setenv("KIT_CHROME", str(tmp_path / "none"))
    with pytest.raises(KitError, match="KIT_CHROME names no program"):
        browser.find()
    program.write_text("#!/bin/sh\necho 'No usable sandbox!' >&2\nexit 1\n")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    with pytest.raises(KitError, match="stopped\nNo usable sandbox!"), browser.Browser(str(program)):
        pass
    assert list((tmp_path / "tmp").iterdir()) == []
