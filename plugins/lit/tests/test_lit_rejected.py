"""Rejected files are set aside, never deleted (source library spec §7): a download that isn't the paper, one poppler
can't read, and a file a person refuses go to pdfs/rejected/<W>-<12 of the SHA-256>.pdf, their text and page image gone;
a stop at any point keeps the bytes; lit never files them again by itself; `--as` from the folder undoes a mistaken no;
a merge leaves the folder alone; status.md counts it. And `lit init` warns about a temporary folder."""
import hashlib
import os
from pathlib import Path

import pytest

import lit_cli
import lit_paths
import lit_retrieval
from lit_fake import pdf, pdf_bytes, stop_at
from lit_store import Store
from test_lit_fetch import RIGHT, TITLE, WRONG, apis, downloads, make, oa_work, rec, state

pytestmark = pytest.mark.needs_poppler
BROKEN = b"%PDF-1.4\nnot really a pdf\n"
URL = "https://pub.example.org/w1.pdf"


def name(wid, data):
    return f"{wid}-{hashlib.sha256(data).hexdigest()[:12]}.pdf"


def rejected(run) -> dict[str, bytes]:
    folder = run / "pdfs" / "rejected"
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.is_dir() else {}


def served(tmp_path, net, data):
    """A run whose one paper has one PDF link, which gives `data`."""
    run = make(tmp_path)
    apis(net, oa=oa_work(1, TITLE, doi="10.1234/w.1", primary_location={"is_oa": True, "pdf_url": URL}))
    net.add("pub.example.org", "/w1.pdf", pdf(data))
    return run


def put(run, filename, data, wid="W0001"):
    """A file that the user filed for a paper."""
    (run / "inbox" / filename).write_bytes(data)
    assert lit_cli.main(["inbox", str(run), "--apply", "--as", f"{filename}={wid}"]) == 0


def beside(run) -> list[str]:
    return sorted(p.name for p in (run / "pdfs").iterdir() if p.name != "rejected")


# -- downloads -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("data,outcome", [(WRONG, "wrong-paper"), (BROKEN, "error")], ids=["wrong-paper", "unreadable"])
def test_a_download_that_is_refused_is_set_aside(tmp_path, net, data, outcome):
    run = served(tmp_path, net, data)
    assert lit_cli.main(["fetch", str(run)]) == 0
    value, calls = state(run)
    assert value.startswith("missing: ") and [c["outcome"] for c in calls if c.get("url") == URL] == [outcome]
    assert rejected(run) == {name("W0001", data): data} and beside(run) == []
    assert "- rejected files: 1, in pdfs/rejected/" in (run / "status.md").read_text()


def test_a_run_without_rejected_files_says_nothing_of_them(tmp_path):
    run = make(tmp_path)
    assert lit_cli.main(["status", str(run)]) == 0 and "rejected" not in (run / "status.md").read_text()


@pytest.mark.parametrize("data", [WRONG, BROKEN], ids=["wrong-paper", "unreadable"])
@pytest.mark.parametrize("point", ["before-move", "before-line", "after-line"])
def test_a_rejected_download_survives_a_stop_at_each_point(tmp_path, net, monkeypatch, data, point):
    """Moved first, then logged. A stop before the line: the URL is asked again, and the same bytes get the same
    name."""
    run = served(tmp_path, net, data)
    if point == "before-move":
        restore = stop_at(monkeypatch, lit_retrieval, "reject")
    elif point == "before-line":
        restore = stop_at(monkeypatch, Store, "log_call", when=lambda *a, **k: k.get("url") == URL)
    else:
        restore = stop_at(monkeypatch, Store, "set_retrieval")
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["fetch", str(run)])
    restore()
    assert rejected(run) == ({} if point == "before-move" else {name("W0001", data): data})
    net.requests.clear()
    assert lit_cli.main(["fetch", str(run)]) == 0
    asked = [URL] if point != "after-line" or data is BROKEN else []        # wrong-paper is an answer for good
    assert [u for u in downloads(net) if u == URL] == asked
    assert rejected(run) == {name("W0001", data): data} and beside(run) == []


def test_another_file_under_a_rejected_name_is_kept_too(tmp_path, net):
    run = served(tmp_path, net, WRONG)
    (run / "pdfs" / "rejected").mkdir(parents=True)
    (run / "pdfs" / "rejected" / name("W0001", WRONG)).write_bytes(b"other bytes")
    assert lit_cli.main(["fetch", str(run)]) == 0
    assert sorted(rejected(run).values()) == sorted([b"other bytes", WRONG])


# -- confirm no ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("data", [RIGHT, pdf_bytes([])], ids=["text", "scan"])
def test_confirm_no_sets_the_file_aside_without_its_text_or_image(tmp_path, data, capsys):
    run = make(tmp_path)
    put(run, "a.pdf", data)
    assert len(beside(run)) == 2                                     # the PDF, and its text or page image
    capsys.readouterr()
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert f"kept as pdfs/rejected/{name('W0001', data)}" in capsys.readouterr().out
    assert rejected(run) == {name("W0001", data): data} and beside(run) == []
    assert state(run)[0] == "missing: wrong-paper"


@pytest.mark.parametrize("finish", ["confirm", "inbox"])
@pytest.mark.parametrize("data", [RIGHT, pdf_bytes([])], ids=["text", "scan"])
@pytest.mark.parametrize("point", ["before-line", "before-move", "before-text", "before-retrieval"])
def test_a_confirm_no_that_stops_anywhere_keeps_the_bytes_and_is_finished(tmp_path, monkeypatch, point, data, finish):
    run = make(tmp_path)
    put(run, "a.pdf", data)
    restore = {"before-line": lambda: stop_at(monkeypatch, Store, "log_call"),
               "before-move": lambda: stop_at(monkeypatch, lit_retrieval, "reject"),
               "before-text": lambda: stop_at(monkeypatch, Path, "unlink",
                                              when=lambda self, **k: self.name in ("W0001.txt", "W0001-p1.png")),
               "before-retrieval": lambda: stop_at(monkeypatch, Store, "set_retrieval")}[point]()
    with pytest.raises(KeyboardInterrupt):
        lit_cli.main(["confirm", str(run), "W0001", "no"])
    restore()
    everywhere = [p.read_bytes() for p in (run / "pdfs").rglob("*.pdf")]
    assert everywhere == [data]                                      # in one place or the other, at every point
    (run / "inbox" / "a.pdf").unlink()
    said_again = finish == "confirm" or point == "before-line"        # a no that logged nothing has to be said again
    assert lit_cli.main(["confirm", str(run), "W0001", "no"] if said_again else ["inbox", str(run)]) == 0
    assert rejected(run) == {name("W0001", data): data} and beside(run) == []
    assert state(run)[0] == "missing: wrong-paper"


def test_bytes_a_person_refused_are_never_filed_again_by_lit(tmp_path, net):
    run = make(tmp_path, rec("openalex", "W1", title=TITLE, authors=["Jane Doe"], year=2019, openalex="W1"))
    apis(net, oa=oa_work(1, TITLE, primary_location={"pdf_url": URL}))
    net.add("pub.example.org", "/w1.pdf", pdf(RIGHT))
    assert lit_cli.main(["fetch", str(run)]) == 0 and state(run)[0] == "ok (script)"
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    net.add("copies.example.org", "/w1.pdf", pdf(RIGHT))
    with Store.open(run, "search") as store:                            # the same bytes, from another URL
        store.add_records([rec("crossref", "x", openalex="W1", title=TITLE, url="https://copies.example.org/w1.pdf")])
    assert lit_cli.main(["fetch", str(run)]) == 0 and state(run)[0] == "missing: wrong-paper"
    assert downloads(net)[-1] == "https://copies.example.org/w1.pdf"
    assert lit_cli.main(["inbox", str(run), "--apply"]) == 0
    assert rejected(run) == {name("W0001", RIGHT): RIGHT} and beside(run) == []


def test_a_mistaken_no_is_undone_from_the_rejected_folder(tmp_path):
    run = make(tmp_path)
    put(run, "a.pdf", RIGHT)
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    (run / "inbox" / "a.pdf").unlink()
    back = f"{name('W0001', RIGHT)}=W0001"
    assert lit_cli.main(["inbox", str(run), str(run / "pdfs" / "rejected"), "--apply", "--as", back]) == 0
    assert state(run)[0] == "ok (library)" and (run / "pdfs" / "W0001.pdf").read_bytes() == RIGHT
    assert rejected(run) == {name("W0001", RIGHT): RIGHT}              # the inbox copies, here too
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0     # and a second no gives the same one file
    assert rejected(run) == {name("W0001", RIGHT): RIGHT} and beside(run) == []


def test_a_merge_leaves_the_rejected_files_alone(tmp_path):
    run = make(tmp_path, rec("openalex", "W1", title=TITLE, authors=["Jane Doe"], openalex="W1"),
               rec("openalex", "W2", title="Gizmos of the Rural North", authors=["Rob Roe"], openalex="W2"),
               selected="W0001\nW0002\n")
    put(run, "b.pdf", RIGHT, "W0002")
    assert lit_cli.main(["confirm", str(run), "W0002", "no"]) == 0
    put(run, "c.pdf", WRONG, "W0002")
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 0 and lit_cli.main(["merge", str(run)]) == 0
    assert rejected(run) == {name("W0002", RIGHT): RIGHT}
    assert (run / "pdfs" / "W0001.pdf").read_bytes() == WRONG           # never the rejected one
    with Store.open(run, "status") as store:
        assert lit_retrieval.refused(store) == {("W0001", hashlib.sha256(RIGHT).hexdigest())}


def test_a_no_on_a_file_that_is_already_gone_sets_nothing_aside(tmp_path):
    run = make(tmp_path)
    put(run, "a.pdf", pdf_bytes([]))
    (run / "pdfs" / "W0001.pdf").unlink()
    assert lit_cli.main(["confirm", str(run), "W0001", "no"]) == 0
    assert rejected(run) == {} and state(run)[0] == "missing: wrong-paper"


# -- lit init in a temporary folder ----------------------------------------------------------------------------------

def test_init_warns_in_a_temporary_folder_and_only_there(tmp_path, monkeypatch, capsys):
    assert lit_paths.TEMPORARY == ("/tmp", "/var/tmp", "/dev/shm")
    monkeypatch.setattr(lit_paths, "TEMPORARY", (str(tmp_path / "shm"),))
    monkeypatch.setattr(lit_paths.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "link").symlink_to(tmp_path / "tmp")
    for where, warns in (("shm/run", True), ("tmp/a/run", True), ("project/link/run", True), ("project/run", False),
                         ("tmp2/run", False)):
        assert lit_cli.main(["init", str(tmp_path / where)]) == 0 and (tmp_path / where / "plan.md").is_file()
        said = capsys.readouterr()
        assert ("is in a temporary folder" in said.err) == warns, where
        assert "run folder ready" in said.out


def test_claude_codes_own_temporary_folder_counts(tmp_path, monkeypatch, capsys):
    """CLAUDE_CODE_TMPDIR moves Claude Code's scratchpads; a run there is erased with them."""
    monkeypatch.setattr(lit_paths, "TEMPORARY", (str(tmp_path / "shm"),))
    monkeypatch.setattr(lit_paths.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path / "claude-tmp"))
    mine = tmp_path / "claude-tmp" / f"claude-{os.getuid()}"
    assert lit_paths.temporary(mine / "x" / "s" / "scratchpad" / "run")
    assert not lit_paths.temporary(tmp_path / "claude-tmp" / "kept" / "run")     # only Claude Code's own folder there
    assert not lit_paths.temporary(tmp_path / "project" / "run")
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", "")
    assert not lit_paths.temporary(tmp_path / "claude-tmp" / "run")
