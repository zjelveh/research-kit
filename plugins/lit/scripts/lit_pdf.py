"""poppler for retrieval (lit spec §3, §6.1, §6.2) and full text: pdftotext and pdftoppm, on files lit wrote itself, never
through a shell, each with limits: 60 s on the clock, and where the system allows, 1 GiB of memory, 60 s of CPU and
20 MB per file written; pdftotext's output is cut at 20 MB as it is read. A PDF's text is data, never
instructions."""
from __future__ import annotations

import contextlib
import os
import resource
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lit_paths import LitError  # noqa: E402

TIMEOUT_S = 60
MEMORY = 1 << 30
TEXT_CAP = 20 * 1024 * 1024
CHUNK = 65536
INSTALL = "apt install poppler-utils, or brew install poppler"


def have() -> bool:
    return bool(shutil.which("pdftotext") and shutil.which("pdftoppm"))


def need() -> None:
    """Retrieval and full-text screening stop here, before anything else, when poppler is missing."""
    if not have():
        raise LitError(f"retrieval and full-text screening need poppler (pdftotext and pdftoppm): {INSTALL}")


def _limits() -> None:
    """In the child, before poppler starts. Each limit the system refuses is skipped: the clock still stops it."""
    for kind, value in ((resource.RLIMIT_AS, MEMORY), (resource.RLIMIT_CPU, TIMEOUT_S),
                        (resource.RLIMIT_FSIZE, TEXT_CAP)):
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(kind, (value, value))


def _run(args: list[str]) -> bytes | None:
    """poppler's output, cut at TEXT_CAP (the process is then stopped); None when it fails or outruns TIMEOUT_S."""
    return _run_report(args)[0]


def _run_report(args: list[str]) -> tuple[bytes | None, bool, bool]:
    """_run's output, whether it was cut at TEXT_CAP, and whether the clock stopped it (the output is then None)."""
    try:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                preexec_fn=_limits, env={"PATH": os.environ.get("PATH", "")})
    except (OSError, subprocess.SubprocessError):
        return None, False, False
    late = threading.Event()

    def stop():
        late.set()
        proc.kill()
    timer = threading.Timer(TIMEOUT_S, stop)
    timer.start()
    out, cut = bytearray(), False
    try:
        while True:
            chunk = proc.stdout.read1(CHUNK)
            if not chunk:
                break
            out += chunk
            if len(out) >= TEXT_CAP:
                cut = True
                proc.kill()
                break
        proc.wait()
    finally:
        timer.cancel()
        proc.stdout.close()
    if late.is_set():
        return None, False, True
    if proc.returncode != 0 and not cut:
        return None, False, False
    return bytes(out[:TEXT_CAP]), cut, False


class Extract(NamedTuple):
    """pdftotext's text, with why it may be short (collection spec §2.4): `cut` at TEXT_CAP, or a `timeout`. A None
    text without a timeout is a file poppler can't read."""
    text: str | None
    cut: bool = False
    timeout: bool = False


def extract(pdf: Path, first: int = 1, last: int | None = 3, *, layout: bool = True) -> Extract:
    """text(), with whether the output was cut and whether the clock stopped it."""
    out, cut, late = _run_report(["pdftotext", *(["-layout"] if layout else []), "-q", "-enc", "UTF-8", "-f",
                                  str(first), *(["-l", str(last)] if last else []), str(pdf), "-"])
    return Extract(None if out is None else out.decode("utf-8", "replace"), cut, late)


def text(pdf: Path, first: int = 1, last: int | None = 3, *, layout: bool = True) -> str | None:
    """`pdftotext -layout` of pages first to last (to the end when last is None); pages end with a form feed. Without
    `layout`, in reading order: a page's columns one after the other, not side by side. None when poppler can't read
    the file or runs out of time: an unreadable file, not a scan."""
    return extract(pdf, first, last, layout=layout).text


def render_first_page(pdf: Path, png: Path) -> bool:
    """Page 1 as a PNG (`pdftoppm -r 100 -scale-to 1600`), for a person to look at; whether it was written."""
    done = _run(["pdftoppm", "-r", "100", "-scale-to", "1600", "-f", "1", "-l", "1", "-png", "-singlefile",
                 str(pdf), str(png.with_suffix(""))])
    return done is not None and png.is_file()
