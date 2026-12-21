"""poppler with limits (lit spec §6.1, §6.2): pages 1-3 as text, a scan's empty text layer, page 1 rendered, an
unreadable file told from a scan, the output cut as it is read, the clock, and a missing poppler named."""
import os
import time

import pytest

import lit_pdf
from lit_fake import FILLER, pdf_bytes
from lit_paths import LitError


@pytest.mark.needs_poppler
def test_text_reads_pages_one_to_three(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(pdf_bytes(["page one (with parens)"], ["page two"], ["page three"], ["page four"]))
    text = lit_pdf.text(f)
    assert text.split("\f")[:3] == ["page one (with parens)\n", "page two\n", "page three\n"]
    assert "page four" not in text and "page four" in lit_pdf.text(f, 1, None)


@pytest.mark.needs_poppler
def test_a_scan_has_no_text_and_its_first_page_is_rendered(tmp_path):
    f = tmp_path / "scan.pdf"
    f.write_bytes(pdf_bytes([]))
    assert lit_pdf.text(f).strip() == ""
    assert lit_pdf.render_first_page(f, tmp_path / "W0001-p1.png")
    assert (tmp_path / "W0001-p1.png").read_bytes()[:4] == b"\x89PNG"


@pytest.mark.needs_poppler
def test_an_unreadable_file_is_none_not_an_empty_text(tmp_path):
    f = tmp_path / "broken.pdf"
    f.write_bytes(b"%PDF-1.4\nnot really a pdf\n")
    assert lit_pdf.text(f) is None and not lit_pdf.render_first_page(f, tmp_path / "x.png")


@pytest.mark.needs_poppler
def test_the_output_is_cut_as_it_is_read(tmp_path, monkeypatch):
    f = tmp_path / "long.pdf"
    f.write_bytes(pdf_bytes(FILLER * 10, FILLER * 10, FILLER * 10))
    monkeypatch.setattr(lit_pdf, "TEXT_CAP", 100)
    text = lit_pdf.text(f)
    assert text is not None and len(text.encode()) == 100 and text.startswith("This invented text")


def test_the_cap_stops_a_run_that_writes_on(monkeypatch):
    monkeypatch.setattr(lit_pdf, "TEXT_CAP", 100)
    monkeypatch.setattr(lit_pdf, "TIMEOUT_S", 1)
    start = time.monotonic()
    assert lit_pdf._run(["yes"]) == b"y\n" * 50
    assert time.monotonic() - start < 0.9                     # stopped at the cap, not by the clock


def test_the_clock_stops_a_slow_run_and_a_refused_limit_is_skipped(monkeypatch):
    monkeypatch.setattr(lit_pdf, "TIMEOUT_S", 1)            # whole: _limits gives it to setrlimit, which refuses a float
    start = time.monotonic()
    assert lit_pdf._run(["sleep", "5"]) is None
    assert 0.9 <= time.monotonic() - start < 4               # stopped by the clock, not by sleep's end or Popen failing
    def refuse(*args):
        raise ValueError("not here")
    monkeypatch.setattr(lit_pdf.resource, "setrlimit", refuse)       # forked into the child as it is
    assert lit_pdf._run(["echo", "fine"]) == b"fine\n"


def fake_pdftotext(tmp_path, monkeypatch, body: str) -> None:
    """A pdftotext on PATH that runs `body` (sh), so the clock and the cap are tested without poppler."""
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "pdftotext"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")


def test_extract_tells_a_timeout_from_an_unreadable_file(tmp_path, monkeypatch):
    monkeypatch.setattr(lit_pdf, "TIMEOUT_S", 1)            # whole: setrlimit refuses a float in the child
    fake_pdftotext(tmp_path, monkeypatch, "exec sleep 5")
    f = tmp_path / "a.pdf"
    assert lit_pdf.extract(f) == lit_pdf.Extract(None, False, True)
    assert lit_pdf.text(f) is None
    (tmp_path / "bin" / "pdftotext").write_text("#!/bin/sh\nexit 1\n")
    assert lit_pdf.extract(f) == lit_pdf.Extract(None, False, False)
    assert lit_pdf.text(f) is None


def test_extract_reports_a_cut(tmp_path, monkeypatch):
    fake_pdftotext(tmp_path, monkeypatch, "head -c 5000 /dev/zero | tr '\\0' a")
    monkeypatch.setattr(lit_pdf, "TEXT_CAP", 1000)
    monkeypatch.setattr(lit_pdf, "CHUNK", 100)
    got = lit_pdf.extract(tmp_path / "a.pdf")
    assert got.cut is True and got.timeout is False and got.text == "a" * 1000
    assert lit_pdf.text(tmp_path / "a.pdf") == "a" * 1000


def test_a_missing_poppler_is_named(monkeypatch):
    monkeypatch.setattr(lit_pdf.shutil, "which", lambda name: None)
    with pytest.raises(LitError, match="poppler-utils"):
        lit_pdf.need()
