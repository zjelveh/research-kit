"""A file's text as the collection stores it (collection spec §2.4): a kind told by its bytes, PDF text in reading order
and split into pages, a cut, a timeout and an unreadable file recorded apart, scans and thin pages counted, .docx text
from its XML with no page numbers, and a .doc kept without text."""
import hashlib
import zipfile

import pytest

import lit_collection_text
import lit_pdf
import lit_quotes
from lit_fake import FILLER, column, pdf_bytes, placed_pdf

LEFT = [f"Left column line {n} about widgets in the first small town" for n in range(1, 7)]
RIGHT = [f"Right column line {n} about gizmos in the second big city" for n in range(1, 7)]
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
DOCUMENT = (f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W}"><w:body>'
            '<w:p><w:r><w:t>First paragraph</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Second</w:t></w:r><w:r><w:tab/><w:t>paragraph</w:t></w:r></w:p>'
            '</w:body></w:document>')
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100


def put(path, data: bytes):
    path.write_bytes(data)
    return path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def docx(path, document=DOCUMENT):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", document)
    return path


def test_a_kind_is_told_by_the_bytes(tmp_path):
    kind = lit_collection_text.kind_of
    assert kind(put(tmp_path / "a.bin", b"%PDF-1.4\n%invented\n")) == "pdf"
    assert kind(docx(tmp_path / "a.zip")) == "docx"
    with zipfile.ZipFile(tmp_path / "other.zip", "w") as z:
        z.writestr("content.xml", "<x/>")
    assert kind(tmp_path / "other.zip") is None                  # a zip, but not a Word file
    assert kind(put(tmp_path / "a.doc", OLE)) == "doc"
    assert kind(put(tmp_path / "a.xls", OLE)) is None            # an OLE file that isn't named .doc
    assert kind(put(tmp_path / "a.html", b"<!DOCTYPE html><html><body>An invented page</body></html>")) is None
    assert kind(put(tmp_path / "broken.docx", b"PK\x03\x04 not really a zip")) is None


@pytest.mark.needs_poppler
def test_two_columns_read_in_order(tmp_path):
    data = placed_pdf(column(LEFT, x=60) + column(RIGHT, x=320))
    got = lit_collection_text.read(put(tmp_path / "a.pdf", data), "pdf", sha(data))
    lines = got.paged.split("\n")
    where = {line: lines.index(line) for line in LEFT + RIGHT}              # each line whole
    assert max(where[x] for x in LEFT) < min(where[x] for x in RIGHT)
    assert got.pages == 1 and not got.cut and not got.timeout and not got.unreadable


@pytest.mark.needs_poppler
def test_pages_are_split_and_numbered(tmp_path):
    data = pdf_bytes(FILLER, FILLER, FILLER)
    got = lit_collection_text.read(put(tmp_path / "a.pdf", data), "pdf", sha(data))
    assert got.pages == 3 and got.kind == "pdf" and not got.scan and got.thin == 0
    stored = tmp_path / "a.txt"
    stored.write_text(got.paged, encoding="utf-8")
    pages = lit_quotes.pages(stored)
    assert len(pages) == 3 and all(FILLER[0] in p for p in pages)
    assert lit_quotes.source(stored) == sha(data)
    assert got.chars == got.first == sum(len("".join(p.split())) for p in pages)


def test_a_cut_a_timeout_and_an_unreadable_file_are_recorded(tmp_path, monkeypatch):
    f = put(tmp_path / "a.pdf", b"%PDF-1.4\n")
    for given, want in ((lit_pdf.Extract("words\f", cut=True), "cut"), (lit_pdf.Extract(None, timeout=True), "timeout"),
                        (lit_pdf.Extract(None), "unreadable")):
        monkeypatch.setattr(lit_pdf, "extract", lambda *a, given=given, **k: given)
        got = lit_collection_text.read(f, "pdf", "0" * 64)
        assert {k for k in ("cut", "timeout", "unreadable") if getattr(got, k)} == {want}
        if want == "cut":
            assert got.paged is not None and "words" in got.paged and got.pages == 1
        else:
            assert got.paged is None and got.pages is None and not got.scan


@pytest.mark.needs_poppler
def test_a_scan_and_a_text_cover_over_image_pages(tmp_path):
    data = pdf_bytes([], [], [])
    got = lit_collection_text.read(put(tmp_path / "scan.pdf", data), "pdf", sha(data))
    assert got.scan and got.thin == 3 and got.pages == 3
    data = pdf_bytes(FILLER, [], [], [])
    got = lit_collection_text.read(put(tmp_path / "cover.pdf", data), "pdf", sha(data))
    assert not got.scan and got.thin == 3 and got.pages == 4


def test_docx_text_has_no_page_numbers(tmp_path):
    f = docx(tmp_path / "a.docx")
    assert lit_collection_text.docx_text(f) == "First paragraph\nSecond\tparagraph"
    got = lit_collection_text.read(f, "docx", sha(f.read_bytes()))
    assert got.pages == 1 and got.paged.count("=== page ") == 1 and "=== page 1 ===" in got.paged
    assert "Second\tparagraph" in got.paged and not got.scan and not got.unreadable
    assert lit_collection_text.docx_text(put(tmp_path / "b.docx", b"PK\x03\x04 broken")) is None


def test_a_doc_is_kept_without_text(tmp_path):
    got = lit_collection_text.read(put(tmp_path / "a.doc", OLE), "doc", sha(OLE))
    assert got.paged is None and got.pages is None and not got.unreadable and not got.scan
