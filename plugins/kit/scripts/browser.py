"""Chrome or Chromium, driven through a pipe (explainer spec §5.3): opens a local page, reads it, drags its controls and
takes images. Only the standard library is used: with --remote-debugging-pipe the browser reads its commands from file
descriptor 3 and answers on 4, one JSON message at a time, each ended by a zero byte.

The browser has a new, empty profile, no network, and no use of the desktop's keyring: waiting for that one would stop a
page's first request. Its process group and the profile are gone when the `with` block ends, also after an error."""
from __future__ import annotations

import base64
import contextlib
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import KitError  # noqa: E402

NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
OPTIONS = ("--headless=new", "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check", "--disable-gpu",
           "--disable-extensions", "--disable-background-networking", "--disable-sync", "--mute-audio",
           "--host-resolver-rules=MAP * ~NOTFOUND", "--password-store=basic", "--hide-scrollbars")
ANSWER = 30.0            # seconds for one answer
GOODBYE = 5.0            # seconds to close by itself
SAID = "said.txt"        # in the profile: what the browser wrote about its own problems
INSIDE = ("data:", "blob:", "about:")             # addresses of what is in the page's own file


class PageError(KitError):
    """What the page's own script threw."""


def find() -> str | None:
    """The browser: KIT_CHROME, or the first usual name on the PATH."""
    named = os.environ.get("KIT_CHROME", "").strip()
    if named:
        at = shutil.which(named)
        if at is None:
            raise KitError(f"KIT_CHROME names no program: {named}")
        return at
    return next((at for n in NAMES if (at := shutil.which(n))), None)


def said(details: dict) -> str:
    """The first line of what a script threw."""
    return ((details.get("exception") or {}).get("description") or details.get("text", "")).split("\n")[0]


class Browser:
    def __init__(self, program: str):
        self.program, self.count, self.buffer, self.session = program, 0, b"", None
        self.errors: list[str] = []            # what the page's script threw or logged as an error
        self.requests: list[str] = []          # the addresses outside its own file that the page asked for
        self.address = ""
        self.process = self.profile = None

    # -- start and end -----------------------------------------------------------------------------------------------

    def __enter__(self) -> "Browser":
        self.profile = tempfile.mkdtemp(prefix="kit-browser-")
        read_in, self.write = os.pipe()
        self.read, write_out = os.pipe()

        def place() -> None:       # 3 and 4 are taken by now, by these pipes or before them, so a copy is above them
            source, sink = os.dup(read_in), os.dup(write_out)
            os.dup2(source, 3)
            os.dup2(sink, 4)

        # what the browser writes for itself, such as font caches, goes into the profile too
        own = {**os.environ, "XDG_CONFIG_HOME": self.profile, "XDG_CACHE_HOME": self.profile}
        try:
            with open(Path(self.profile) / SAID, "wb") as told:
                self.process = subprocess.Popen(
                    [self.program, *OPTIONS, f"--user-data-dir={self.profile}", "about:blank"], preexec_fn=place,
                    pass_fds=(3, 4), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=told, env=own,
                    start_new_session=True)
        except OSError as e:
            self.close()
            raise KitError(f"{self.program} didn't start: {e}") from None
        finally:
            os.close(read_in)
            os.close(write_out)
        try:
            self.attach()
        except BaseException:
            self.close()
            raise
        return self

    def attach(self) -> None:
        until = time.monotonic() + ANSWER
        while not (tabs := [t["targetId"] for t in self.ask("Target.getTargets", whole=True)["targetInfos"]
                            if t["type"] == "page"]):
            if time.monotonic() > until:
                raise KitError(f"{self.program} opened no page")
            time.sleep(.05)
        self.session = self.ask("Target.attachToTarget", whole=True, targetId=tabs[0], flatten=True)["sessionId"]
        for domain in ("Page", "Runtime", "Network"):
            self.ask(f"{domain}.enable")

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        held = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})     # they wait until the end
        try:
            self.clear()
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, held)

    def clear(self) -> None:
        if self.process is not None:
            with contextlib.suppress(OSError, KitError):
                self.post("Browser.close", {}, None)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.process.wait(GOODBYE)
            with contextlib.suppress(ProcessLookupError, PermissionError):     # its helpers too, all in its own group
                os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()
            self.process = None
        for end in (self.write, self.read):
            with contextlib.suppress(OSError):
                os.close(end)
        if self.profile:
            shutil.rmtree(self.profile, ignore_errors=True)
            self.profile = None

    def stopped(self) -> KitError:
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.process.wait(1)
        lines = (Path(self.profile) / SAID).read_text(encoding="utf-8", errors="replace").strip().splitlines()
        return KitError("\n".join([f"{self.program} stopped", *lines[-3:]]))

    # -- commands ----------------------------------------------------------------------------------------------------

    def post(self, method: str, params: dict, session: str | None) -> int:
        self.count += 1
        message = {"id": self.count, "method": method, "params": params, **({"sessionId": session} if session else {})}
        data = json.dumps(message).encode() + b"\0"
        while data:
            data = data[os.write(self.write, data):]
        return self.count

    def ask(self, method: str, whole: bool = False, **params) -> dict:
        """One command's answer. `whole` addresses the browser instead of its page."""
        try:
            number = self.post(method, params, None if whole else self.session)
        except OSError:
            raise self.stopped() from None
        until = time.monotonic() + ANSWER
        while True:
            answer = self.receive(until, method)
            if answer.get("id") == number:
                if "error" in answer:
                    raise KitError(f"{method}: {answer['error'].get('message')}")
                return answer.get("result", {})

    def receive(self, until: float, method: str) -> dict:
        late = KitError(f"{self.program} didn't answer {method} within {ANSWER:.0f} seconds" + (
            ": the page's script may not end, or wait for a dialog" if method.startswith("Runtime.") else ""))
        if time.monotonic() > until:           # a page that never stops sending events
            raise late
        while b"\0" not in self.buffer:
            if not select.select([self.read], [], [], max(0.0, until - time.monotonic()))[0]:
                raise late
            if not (more := os.read(self.read, 1 << 20)):
                raise self.stopped()
            self.buffer += more
        one, self.buffer = self.buffer.split(b"\0", 1)
        message = json.loads(one)
        self.note(message.get("method"), message.get("params") or {})
        return message

    def note(self, event: str | None, p: dict) -> None:
        if event == "Runtime.exceptionThrown":
            self.errors.append(said(p["exceptionDetails"]))
        elif event == "Runtime.consoleAPICalled" and p.get("type") == "error":
            self.errors.append(" ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", [])))
        elif event == "Network.requestWillBeSent":
            url = p["request"]["url"]
            if not url.startswith(INSIDE) and url.split("#")[0] != self.address:
                self.requests.append(url)
        elif event == "Network.webSocketCreated":
            self.requests.append(p["url"])

    # -- the page ----------------------------------------------------------------------------------------------------

    def open(self, address: str, width: int, height: int, dark: bool = False, still: bool = True) -> None:
        """The page at this size, with motion off unless `still` is false. Errors and requests start again from none."""
        phone = width < 600
        self.ask("Page.navigate", url="about:blank")
        self.ask("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=phone)
        self.ask("Emulation.setTouchEmulationEnabled", enabled=phone)
        self.ask("Emulation.setEmulatedMedia", features=[
            {"name": "prefers-color-scheme", "value": "dark" if dark else "light"},
            {"name": "prefers-reduced-motion", "value": "reduce" if still else "no-preference"}])
        self.errors, self.requests, self.address = [], [], address.split("#")[0]
        failed = self.ask("Page.navigate", url=address).get("errorText")
        if failed:
            raise KitError(f"{address}: {failed}")
        until = time.monotonic() + ANSWER
        while self.js("location.href + ' ' + document.readyState") != f"{address} complete":
            if time.monotonic() > until:
                raise KitError(f"{address} didn't finish loading within {ANSWER:.0f} seconds")
            time.sleep(.02)

    def js(self, expression: str):
        """The value of an expression in the page; a promise's result."""
        r = self.ask("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise PageError(said(r["exceptionDetails"]))
        return r["result"].get("value")

    def drag(self, start: tuple[float, float], end: tuple[float, float], touch: bool = False, moves: int = 8) -> None:
        """A press at `start`, moves in a straight line, and a release at `end`, in pixels of the window."""
        path = [(start[0] + (end[0] - start[0]) * i / moves, start[1] + (end[1] - start[1]) * i / moves)
                for i in range(moves + 1)]
        if touch:
            for i, (x, y) in enumerate(path):
                self.ask("Input.dispatchTouchEvent", type="touchMove" if i else "touchStart",
                         touchPoints=[{"x": x, "y": y}])
            self.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
            return
        for i, (x, y) in enumerate(path):
            self.ask("Input.dispatchMouseEvent", type="mouseMoved" if i else "mousePressed", x=x, y=y, button="left",
                     buttons=1, clickCount=1)
        self.ask("Input.dispatchMouseEvent", type="mouseReleased", x=end[0], y=end[1], button="left", buttons=0,
                 clickCount=1)

    def point(self, x: float, y: float) -> None:
        """The mouse moves to this place, with no button pressed."""
        self.ask("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, button="none", buttons=0)

    def key(self, name: str) -> None:
        for kind in ("keyDown", "keyUp"):
            self.ask("Input.dispatchKeyEvent", type=kind, key=name)

    def image(self, path: Path, whole: bool = False, clip: list[float] | None = None) -> None:
        """A PNG of the window, of the whole page, or of a part of it: its left, top, width and height on the page."""
        if whole:
            size = self.ask("Page.getLayoutMetrics")["cssContentSize"]
            clip = [0, 0, size["width"], size["height"]]
        more = {}
        if clip:
            more = {"captureBeyondViewport": True, "clip": dict(zip(("x", "y", "width", "height"), clip), scale=1)}
        path.write_bytes(base64.b64decode(self.ask("Page.captureScreenshot", format="png", **more)["data"]))
