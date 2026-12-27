"""The WebFetch hook, `kit post-fetch` (source library spec §5, §10.6), with invented hook input and an invented
tool-results/ folder: WebFetch itself isn't run here."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import post_fetch
import source_strays
import source_library
from kitlib import PLUGIN_ROOT, data_dir
from source_library import Library
from build_fixture import git
from sources_kit import (Claude, all_rows, html, ids, linked, names, pdf, project, put, record, rows, run, sha,
                         two_reports)

KIT = PLUGIN_ROOT / "bin" / "kit"
URL = "https://www.example.org/reports/Annual%20Report.pdf?download=1"
DOC = pdf("The annual report of an invented town")
OTHER = pdf("Another report")
DAY = source_library.today()


@pytest.fixture
def p(tmp_path):
    return project(tmp_path)


@pytest.fixture
def claude(tmp_path, monkeypatch):
    return Claude(tmp_path, monkeypatch)


def given(claude, p, name="webfetch-1.pdf", url=URL, **more):
    """The hook's input after a fetch whose answer names a file."""
    folder = claude.results(p)
    return {"session_id": "s-1", "transcript_path": f"{folder.parent}.jsonl", "cwd": str(p),
            "hook_event_name": "PostToolUse", "tool_name": "WebFetch",
            "tool_input": {"url": url, "prompt": "Summarize"},
            "tool_response": {"bytes": 100, "code": 200, "url": url,
                              "result": f"A report.\n[Binary content saved to {folder / name}]"}, **more}


def hook(data, cwd, env=None, raw=None):
    """(exit, what Claude is told, stderr)."""
    r = subprocess.run([str(KIT), "post-fetch"], input=json.dumps(data) if raw is None else raw, cwd=cwd, text=True,
                       capture_output=True, env={**os.environ, **(env or {})}, timeout=60)
    if not r.stdout:
        return r.returncode, "", r.stderr
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "PostToolUse" and r.stdout.count("\n") == 1
    return r.returncode, out["additionalContext"], r.stderr


def test_a_fetched_file_is_stored_with_its_url(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    code, said, err = hook(given(claude, p), p)
    name = f"sources/example-org-Annual-Report-{DAY}.pdf"
    assert (code, err) == (0, "") and names(p) == [name]
    path = p / "notes" / "lit" / name
    assert path.read_bytes() == DOC and f"stored as {path}. Name it" in said
    assert f'"{data_dir() / "plugin" / "bin" / "kit"}" sources.py add <that path> --key' in said
    row = rows(p)[name]
    assert (row["origin"], row["url"], row["key"], row["sha256"]) == ("fetch", URL, "", sha(DOC))
    assert (claude.results(p) / "webfetch-1.pdf").is_file()
    assert hook(given(claude, p), p)[1].startswith("research-kit: the fetched file is stored here already")   # again
    assert names(p) == [name] and run(p, "add", path, "--name", "annual report") == 0
    assert list(rows(p)) == ["sources/annual-report.pdf"]
    assert hook(given(claude, p), p)[0] == 0 and names(p) == ["sources/annual-report.pdf"]


def test_an_ordinary_page_gives_no_file_and_no_word(p, claude):
    data = given(claude, p)
    data["tool_response"]["result"] = "The page says that widgets are small."
    put(claude.results(p) / "bq1.txt", b"a tool's long output")
    assert hook(data, p) == (0, "", "")
    assert not (p / "notes" / "lit" / "sources").exists() and not (p / "state" / ".hook.log").exists()


def test_outside_a_kit_project_it_is_silent_and_does_nothing(tmp_path, claude):
    there = tmp_path / "plain"
    there.mkdir()
    put(claude.results(there) / "webfetch-1.pdf", DOC)
    assert hook(given(claude, there), there, {"CLAUDE_PROJECT_DIR": str(there)}) == (0, "", "")
    assert list(there.iterdir()) == []


def test_two_fetches_at_once_store_both_files_and_both_urls(p, claude):
    for name, data in (("webfetch-1.pdf", DOC), ("webfetch-2.pdf", OTHER)):
        put(claude.results(p) / name, data)
    second = "https://example.org/b/other.pdf"
    jobs = [subprocess.Popen([str(KIT), "post-fetch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=p, text=True)
            for _ in range(2)]
    said = [j.communicate(json.dumps(given(claude, p, f"webfetch-{n}.pdf", url)), timeout=60)[0]
            for n, (j, url) in enumerate(zip(jobs, (URL, second)), 1)]
    assert [j.returncode for j in jobs] == [0, 0] and all("fetched file is" in x for x in said)
    assert {r["sha256"]: r["url"] for r in rows(p).values()} == {sha(DOC): URL, sha(OTHER): second}
    assert len(names(p)) == 2


def test_a_file_that_the_answer_does_not_name_is_stored_without_a_url(p, claude):
    put(claude.results(p) / "webfetch-77.pdf", DOC)
    data = given(claude, p)
    data["tool_response"] = "A report."
    said = hook(data, p)[1]
    assert names(p) == ["sources/webfetch-77.pdf"] and "another file of WebFetch's is stored as" in said
    assert rows(p)["sources/webfetch-77.pdf"]["url"] == ""
    assert hook(data, p)[1] == ""                                            # said once
    run(p, "none", "sources/webfetch-77.pdf", "--why", "x")
    (p / "notes" / "lit" / "sources" / "webfetch-77.pdf").unlink()
    assert run(p, "none", "sources/webfetch-77.pdf", "--why", "no source") == 0
    assert hook(data, p)[1] == "" and names(p) == []                          # settled: not brought back


def test_a_lost_file_fetched_again_gets_a_fresh_name_and_is_no_loss(p, claude, capsys):
    """As after `git clean -fdx`, while the session that fetched it still has it: the hook only adds rows, so the bytes
    come back under a fresh name, and the old name reads as moved there, not lost; its row stays."""
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    hook(given(claude, p), p)
    assert run(p, "add", p / "notes" / "lit" / names(p)[0], "--name", "town report") == 0
    (p / "notes" / "lit" / "sources" / "town-report.pdf").unlink()
    data = given(claude, p)
    data["tool_response"] = "A page."
    assert "stored as" in hook(data, p)[1] and names(p) == ["sources/webfetch-1.pdf"]
    assert list(rows(p)) == ["sources/town-report.pdf", "sources/webfetch-1.pdf"]
    capsys.readouterr()
    run(p, "check")
    assert "lost (" not in capsys.readouterr().out


def test_two_urls_that_give_one_name(p, claude):
    for n, (data, folder) in enumerate(((DOC, "a"), (OTHER, "b"))):
        put(claude.results(p) / f"webfetch-{n}.pdf", data)
        assert hook(given(claude, p, f"webfetch-{n}.pdf", f"https://example.org/{folder}/report.pdf"), p)[0] == 0
    assert names(p) == [f"sources/example-org-report-{DAY}-2.pdf", f"sources/example-org-report-{DAY}.pdf"]


@pytest.mark.parametrize("url,stem", [("https://arxiv.org/pdf/1512.03385", "arxiv-org-1512-03385"),
                                      ("https://arxiv.org/pdf/2301.00001v2", "arxiv-org-2301-00001v2"),
                                      ("https://example.org/a/report.v2.pdf", "example-org-report-v2"),
                                      ("https://example.org/a/Index.HTML", "example-org-Index"),
                                      ("https://example.org/x%2F", "example-org-x"),
                                      ("https://example.org/a/notes.final", "example-org-notes"),
                                      ("https://example.org/a/.", "example-org-a"),
                                      ("https://example.org/a/%2E/", "example-org-a")])
def test_a_dot_in_the_urls_last_part_is_kept_unless_it_starts_an_extension(p, claude, url, stem):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    assert hook(given(claude, p, url=url), p)[0] == 0
    assert names(p) == [f"sources/{stem}-{DAY}.pdf"]


def test_a_signed_url_is_cleaned_and_odd_urls_give_a_name(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    assert hook(given(claude, p, url="https://me:pw@files.example.org/?X-Amz-Signature=abc"), p)[0] == 0
    (name,) = names(p)
    assert name == f"sources/files-example-org-{DAY}.pdf" and rows(p)[name]["url"] == "https://files.example.org/"
    assert "abc" not in Library(p).record_file.read_text()


def test_in_a_worktree_the_file_goes_to_the_main_checkout(p, claude):
    wt = linked(p)
    put(claude.results(wt) / "webfetch-1.pdf", DOC)
    said = hook(given(claude, wt), wt)[1]
    assert len(names(p)) == 1 and names(wt) == [] and len(rows(wt)) == 1 and str(p / "notes") in said


def test_a_subagents_transcript_leads_to_the_sessions_folder(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    sub = claude.results(p).parent / "subagents" / "agent-1.jsonl"
    assert hook(given(claude, p, transcript_path=str(sub)), p)[0] == 0 and len(names(p)) == 1


def test_without_a_transcript_the_folder_is_found_by_the_session(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    data = given(claude, p)
    del data["transcript_path"]
    assert hook(data, p)[0] == 0 and len(names(p)) == 1


@pytest.mark.parametrize("raw", ["", "not json", "[]", "null", "{}", "\u00ff\x00",
                                 '{"cwd": 7, "tool_input": [], "tool_response": null}',
                                 '{"session_id": ["x"], "transcript_path": {"a": 1}}',
                                 '{"session_id": "../..", "transcript_path": "relative"}',
                                 '{"tool_input": {"url": {"deep": 1}}, "session_id": "s-1"}'])
def test_any_input_is_survived(p, claude, raw):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    code, said, err = hook(None, p, raw=raw)
    assert (code, err) == (0, "") and "Traceback" not in said
    assert names(p) == (["sources/webfetch-1.pdf"] if '"s-1"' in raw else [])


def test_an_error_is_told_and_logged_and_never_fails_the_fetch(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    (p / "notes" / "lit" / "sources.csv").write_text("damaged\nfile\n")
    code, said, err = hook(given(claude, p), p)
    assert (code, err) == (0, "") and "the index wasn't written" in said and "sources.py strays" in said
    assert len(names(p)) == 1 and record(p)[0]["url"] == URL                  # stored all the same
    assert "post-fetch\nresearch-kit: a file that WebFetch saved may not" in (p / "state" / ".hook.log").read_text()
    (p / "notes" / "lit" / "sources.csv").unlink()
    assert run(p, "index") == 0 and rows(p)[names(p)[0]]["origin"] == "fetch"


def test_a_folder_that_cant_be_written_is_told(p, claude):
    if os.getuid() == 0:
        pytest.skip("root writes everywhere")
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    (p / "notes" / "lit").chmod(0o500)
    try:
        code, said, err = hook(given(claude, p), p)
    finally:
        (p / "notes" / "lit").chmod(0o755)
    assert (code, err) == (0, "") and "PermissionError" in said


def test_without_the_kits_python_it_says_so_only_when_there_was_a_file(p, claude):
    env = {"KIT_VENV": str(p / "none")}
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    code, said, err = hook(given(claude, p), p, env)
    assert (code, err) == (0, "") and "the fetched file is not stored" in said and "kit setup" in said
    data = given(claude, p)
    data["tool_response"] = "A page."
    assert hook(data, p, env) == (0, "", "")


def test_a_web_page_that_was_saved_keeps_its_title(p, claude):
    put(claude.results(p) / "webfetch-1.html", html())
    assert hook(given(claude, p, "webfetch-1.html", "https://example.org/register/"), p)[0] == 0
    (row,) = rows(p).values()
    assert row["title"] == "The Widget Register" and row["file"] == f"sources/example-org-register-{DAY}.html"


def test_hooks_json_runs_it_on_webfetch():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]["PostToolUse"]
    assert [h for h in hooks if h["matcher"] == "WebFetch"] == [{"matcher": "WebFetch", "hooks": [
        {"type": "command", "command": '"${CLAUDE_PLUGIN_ROOT}/bin/kit" post-fetch', "timeout": 30}]}]
    assert post_fetch.LOCK_WAIT_S < 30


# -- review fixes: which project, which files (hook findings 1, 6, 7) ------------------------------------------------

def test_a_fetch_in_another_folder_is_never_stored_in_the_sessions_project(p, claude, tmp_path, monkeypatch):
    """The session's project is p, but the fetch ran in a folder that is no kit project (added with /add-dir, say): its
    cwd alone says where the fetch belongs, so p's committed index never gets the file, its URL or its name."""
    there = tmp_path / "elsewhere"
    there.mkdir()
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    data = given(claude, p, url="https://dataroom.example.org/deals/merger-memo.pdf", cwd=str(there))
    for cwd in (there, p):                                                   # the hook's own folder doesn't count
        assert hook(data, cwd, {"CLAUDE_PROJECT_DIR": str(p)}) == (0, "", "")
    assert names(p) == [] and not (p / "notes" / "lit" / "sources.csv").exists()
    monkeypatch.chdir(p)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(p))
    assert post_fetch.project_of({"cwd": str(there)}) is None
    assert post_fetch.project_of({}) == p                                    # without a cwd: the folder it runs in


def test_the_input_cwd_finds_the_project_also_from_another_folder_and_with_odd_characters(tmp_path, claude):
    p = project(tmp_path / 'a "quoted" folder \\ ü')
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    code, said, err = hook(given(claude, p), tmp_path)
    assert (code, err) == (0, "") and "stored as" in said and len(names(p)) == 1


def test_only_the_file_that_this_fetch_saved_is_stored(p, claude):
    """Files of earlier fetches (made while the session was in another folder, where the hook was silent) stay out of
    the index: `strays` lists them."""
    earlier = put(claude.results(p) / "webfetch-0.html", html("Board minutes of an invented company"))
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    code, said, err = hook(given(claude, p), p)
    assert (code, err) == (0, "") and said.count("stored") == 1 and "another file" not in said
    assert len(names(p)) == 1 and "Board minutes" not in (p / "notes" / "lit" / "sources.csv").read_text()
    assert earlier.is_file()


def test_a_fetch_whose_answer_names_no_file_stores_only_what_was_saved_just_now(p, claude):
    old = put(claude.results(p) / "webfetch-0.pdf", OTHER)
    hour_ago = old.stat().st_mtime - 3600
    os.utime(old, (hour_ago, hour_ago))
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    data = given(claude, p)
    data["tool_response"] = "A report."
    said = hook(data, p)[1]
    assert names(p) == ["sources/webfetch-1.pdf"] and "another file of WebFetch's" in said


def unnamed(claude, p, size, url=URL):
    """The hook's input after a fetch whose answer gives the size of what it saved but not its name, as the answer of
    Claude Code's web-fetch agent to a PDF does (live test, 2026-12-17)."""
    data = given(claude, p, url=url)
    data["tool_response"] = {"bytes": size, "code": 200, "codeText": "OK", "url": url,
                             "result": "%PDF-1.5 ...\n[Binary content (application/pdf, 2.1MB) was saved to a local "
                                       "file for the caller.]"}
    return data


def test_a_file_the_answer_doesnt_name_but_whose_size_it_gives_is_this_fetchs(p, claude):
    """Its link and its name, and Claude is told; another file saved just now, of another size, is stored as before."""
    put(claude.results(p) / "webfetch-7.pdf", DOC)
    put(claude.results(p) / "webfetch-8.pdf", OTHER)
    code, said, err = hook(unnamed(claude, p, len(DOC)), p)
    name = f"sources/example-org-Annual-Report-{DAY}.pdf"
    assert (code, err) == (0, "") and sorted(names(p)) == sorted([name, "sources/webfetch-8.pdf"])
    assert f"the fetched file is stored as {p / 'notes' / 'lit' / name};" in said
    assert "another file of WebFetch's is stored as" in said and "Name it once you know what it is" in said
    assert rows(p)[name]["url"] == URL and rows(p)["sources/webfetch-8.pdf"]["url"] == ""
    assert hook(unnamed(claude, p, len(DOC)), p)[1].startswith("research-kit: the fetched file is stored here already")


def test_two_files_of_the_answers_size_with_other_bytes_get_no_link(p, claude):
    one, two = pdf("Report of the town of Aaaa"), pdf("Report of the town of Bbbb")
    assert len(one) == len(two) and one != two
    put(claude.results(p) / "webfetch-7.pdf", one)
    put(claude.results(p) / "webfetch-8.pdf", two)
    said = hook(unnamed(claude, p, len(one)), p)[1]
    assert sorted(names(p)) == ["sources/webfetch-7.pdf", "sources/webfetch-8.pdf"]
    assert {r["url"] for r in rows(p).values()} == {""} and "the fetched file" not in said


def test_two_files_of_the_answers_size_with_the_same_bytes_both_get_it(p, claude):
    put(claude.results(p) / "webfetch-7.pdf", DOC)
    put(claude.results(p) / "webfetch-8.pdf", DOC)
    said = hook(unnamed(claude, p, len(DOC)), p)[1]
    assert names(p) == [f"sources/example-org-Annual-Report-{DAY}.pdf"] and rows(p)[names(p)[0]]["url"] == URL
    assert "the fetched file is stored as" in said


def test_a_private_share_link_of_a_file_of_the_answers_size_is_not_recorded(p, claude):
    put(claude.results(p) / "webfetch-7.pdf", DOC)
    said = hook(unnamed(claude, p, len(DOC), url="https://www.dropbox.com/scl/fi/abc/memo.pdf?dl=1"), p)[1]
    (row,) = rows(p).values()
    assert row["url"] == "" and "a private share link: no link stored" in said and "dropbox" not in row["file"]


def test_a_file_of_the_answers_size_that_goes_while_it_is_read_leaves_the_others_to_be_stored(p, claude, monkeypatch):
    gone = put(claude.results(p) / "webfetch-7.pdf", DOC)
    other = put(claude.results(p) / "webfetch-8.pdf", OTHER)
    real = post_fetch.sha256

    def vanishing(path):
        if path == gone:
            raise FileNotFoundError(path)
        return real(path)
    monkeypatch.setattr(post_fetch, "sha256", vanishing)
    files, mine = post_fetch.this_fetch([claude.results(p)], "{}", len(DOC))
    assert sorted(files) == [gone, other] and mine == set()


def test_a_size_that_no_file_saved_just_now_has_leaves_them_without_a_link(p, claude):
    put(claude.results(p) / "webfetch-7.pdf", DOC)
    for size in (len(DOC) + 1, True, "12", None):
        data = unnamed(claude, p, size)
        said = hook(data, p)[1]
        assert names(p) == ["sources/webfetch-7.pdf"] and rows(p)["sources/webfetch-7.pdf"]["url"] == ""
        assert "the fetched file" not in said


def test_a_file_whose_size_is_still_changing_is_left(p, claude, monkeypatch):
    path = put(claude.results(p) / "webfetch-1.pdf", DOC)
    monkeypatch.setattr(post_fetch.time, "sleep", lambda s: path.write_bytes(DOC + b"more"))
    assert post_fetch.still_written(path)
    monkeypatch.setattr(post_fetch.time, "sleep", lambda s: None)
    assert not post_fetch.still_written(path)
    hour_ago = path.stat().st_mtime - 3600
    os.utime(path, (hour_ago, hour_ago))
    monkeypatch.setattr(post_fetch.time, "sleep", lambda s: pytest.fail("an old file is never watched"))
    assert not post_fetch.still_written(path)


def test_an_error_is_said_for_the_fetch_that_saved_a_file_and_not_for_every_later_one(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    (p / "notes" / "lit" / "sources.csv").write_text("damaged\nfile\n")
    assert "the index wasn't written" in hook(given(claude, p), p)[1]
    page = given(claude, p)
    page["tool_response"] = "The page says that widgets are small."
    old = claude.results(p) / "webfetch-1.pdf"
    hour_ago = old.stat().st_mtime - 3600
    os.utime(old, (hour_ago, hour_ago))
    assert hook(page, p) == (0, "", "")


def test_an_ordinary_page_in_a_worktree_whose_main_checkout_is_no_kit_project_says_nothing(p, claude):
    wt = linked(p)
    git(p, "rm", "-q", ".claude/research.yml")
    git(p, "commit", "-q", "-m", "not a kit project here")
    page = given(claude, wt)
    del page["transcript_path"]
    page["tool_response"] = "The page says that widgets are small."
    assert hook(page, wt) == (0, "", "")
    put(claude.results(wt) / "webfetch-1.pdf", DOC)
    assert "may not be stored" in hook(given(claude, wt), wt)[1]           # a file that wasn't stored is told


def test_the_session_is_found_by_its_id_under_any_name(p, claude, tmp_path):
    other = tmp_path / "started-here"
    other.mkdir()
    put(claude.results(other) / "webfetch-1.pdf", DOC)
    data = given(claude, other, cwd=str(p))
    del data["transcript_path"]
    assert hook(data, p)[0] == 0 and len(names(p)) == 1
    put(claude.config / "image-cache" / "s-1" / "1.png", b"x")
    assert source_strays.of_session("s-1") == [claude.results(other)]


def test_a_coauthors_row_keeps_its_name(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    name = f"sources/example-org-Annual-Report-{DAY}.pdf"
    (p / "notes" / "lit" / "sources.csv").write_text(
        ",".join(source_library.COLUMNS) + f"\n{name},,,,fetch,{DAY},5,{'0' * 64},\n")
    assert hook(given(claude, p), p)[0] == 0
    assert names(p) == [f"sources/example-org-Annual-Report-{DAY}-2.pdf"] and name in rows(p)


# -- second review round ---------------------------------------------------------------------------------------------

def aged(path, seconds):
    t = path.stat().st_mtime - seconds
    os.utime(path, (t, t))
    return path


def test_a_file_the_answer_doesnt_name_is_taken_only_within_15_seconds(tmp_path, claude):
    """A PDF fetched in project a, then an ordinary page in project b: a's file reaches b only within the window."""
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    pdf_a = put(claude.results(a) / "webfetch-1.pdf", pdf("Confidential memo of project a"))
    assert "stored as" in hook(given(claude, a), a)[1]
    page = given(claude, a, url="https://example.org/plain-page", cwd=str(b))
    page["tool_response"] = {"result": "The page says that widgets are small."}
    aged(pdf_a, 20)
    assert hook(page, b) == (0, "", "") and names(b) == []
    assert post_fetch.RECENT_S == 15


@pytest.mark.parametrize("said", ["Binary content was saved to {}.", "Saved ({}).", "Saved: '{}', 100 bytes",
                                  "[saved to {}]", "saved to <{}>!"])
def test_a_path_with_punctuation_around_it_is_named(p, claude, said):
    folder = claude.results(p)
    put(folder / "webfetch-1.pdf", DOC)
    data = given(claude, p)
    data["tool_response"]["result"] = said.format(folder / "webfetch-1.pdf")
    hook(data, p)
    assert [r["url"] for r in rows(p).values()] == [URL]


def test_only_the_whole_name_counts(p, claude):
    """webfetch-1.htm is in the text of webfetch-1.html: it isn't named, and an old one isn't stored."""
    folder = claude.results(p)
    aged(put(folder / "webfetch-1.htm", html("An earlier page of another folder")), 3600)
    put(folder / "webfetch-1.html", html())
    hook(given(claude, p, "webfetch-1.html", "https://example.org/register/"), p)
    assert [r["title"] for r in rows(p).values()] == ["The Widget Register"]


def test_the_hook_stores_nothing_where_sources_py_would_stop(p, claude, capsys):
    """A worktree whose branch has no .claude/research.yml: sources.py exits 2 there, and the hook stores nothing in
    the main checkout; it says so only when a file was saved."""
    git(p, "checkout", "-q", "-b", "old")
    git(p, "rm", "-q", ".claude/research.yml")
    git(p, "commit", "-q", "-m", "no kit")
    git(p, "checkout", "-q", "main")
    wt = p / ".claude" / "worktrees" / "x"
    git(p, "worktree", "add", "-q", str(wt), "old")
    assert run(wt, "check") == 2
    page = given(claude, wt)
    page["tool_response"] = "The page says that widgets are small."
    assert hook(page, wt) == (0, "", "")
    put(claude.results(wt) / "webfetch-1.pdf", DOC)
    said = hook(given(claude, wt), wt)[1]
    assert "may not be stored" in said and "research.yml" in said and names(p) == [] and rows(p) == {}


def test_the_hook_keeps_two_rows_of_one_file_as_they_are(p, claude, tmp_path):
    from sources_kit import WIDGETS
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    index = p / "notes" / "lit" / "sources.csv"
    text = index.read_text()
    theirs = text.splitlines()[1].replace("Widgets in Small Towns: A Field Study", "A coauthor's corrected title")
    index.write_text(text + theirs + "\n")
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    said = hook(given(claude, p), p)[1]
    assert "stored as" in said and "two rows" not in said
    kept = [r["title"] for r in all_rows(p) if r["file"] == "pdfs/smith2019.pdf"]
    assert sorted(kept) == ["A coauthor's corrected title", "Widgets in Small Towns: A Field Study"]


def test_an_unreadable_index_is_said_once_also_within_the_window(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    (p / "notes" / "lit" / "sources.csv").write_text("damaged\nfile\n")
    assert "the index wasn't written" in hook(given(claude, p), p)[1]
    page = given(claude, p)
    page["tool_response"] = "The page says that widgets are small."
    assert hook(page, p) == (0, "", "")                                    # a second later: the file is stored


def test_the_launcher_reads_the_input_cwd(tmp_path, claude):
    """The launcher's own check, before Python: a fetch in a kit project counts though the hook runs elsewhere; one in
    another folder is silent though the hook runs in a kit project, also without the kit's Python."""
    p = project(tmp_path / "plain")
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    code, said, err = hook(given(claude, p), elsewhere)
    assert (code, err) == (0, "") and "stored as" in said and len(names(p)) == 1
    data = given(claude, p, cwd=str(elsewhere))
    assert hook(data, p, {"KIT_VENV": str(tmp_path / "none"), "CLAUDE_PROJECT_DIR": str(p)}) == (0, "", "")


def test_a_session_id_that_climbs_into_another_projects_folder_opens_nothing(p, claude, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    put(claude.results(other, "s-7") / "webfetch-1.pdf", pdf("Another project's"))
    data = given(claude, p, session_id=f"../{claude.name(other)}/s-7")
    del data["transcript_path"]
    data["tool_response"] = "A page."
    assert hook(data, p) == (0, "", "") and names(p) == []


def test_a_private_share_link_is_not_recorded(p, claude):
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    said = hook(given(claude, p, url="https://www.dropbox.com/scl/fi/abc/memo.pdf?dl=1"), p)[1]
    (row,) = rows(p).values()
    assert row["url"] == "" and "a private share link: no link stored" in said and "dropbox" not in row["file"]



# -- the hook only adds rows (fourth review round) ------------------------------------------------------------------

def test_a_refetch_of_bytes_stored_here_adds_a_row_with_its_link_beside_the_others(tmp_path, claude):
    """The rows of those bytes lack the link: the hook adds a row of its own that has it, edits none, and adds nothing
    the next time."""
    a, b, mine_a, mine_b = two_reports(tmp_path)
    index = b / "notes" / "lit" / "sources.csv"
    before = set(index.read_text().splitlines())
    put(claude.results(b) / "webfetch-1.pdf", mine_b)
    said = hook(given(claude, b, url="https://example.org/b-report"), b)[1]
    assert "stored here already" in said and "Name it" not in said and names(b) == ["sources/report.pdf"]
    (new,) = set(index.read_text().splitlines()) - before
    assert before <= set(index.read_text().splitlines()) and new.endswith(f",fetch,{DAY},{len(mine_b)},{sha(mine_b)},")
    assert "https://example.org/b-report" in new and record(b)[-1]["url"] == "https://example.org/b-report"
    text = index.read_text()
    put(claude.results(b) / "webfetch-2.pdf", mine_b)
    assert "stored here already" in hook(given(claude, b, "webfetch-2.pdf", "https://example.org/b-report"), b)[1]
    assert index.read_text() == text


def test_the_hook_never_fills_a_row_this_computer_did_not_write(tmp_path, claude):
    """b put a's report in place of its own by hand: a's row of those bytes, at that very name, has no URL. The hook
    leaves it as it is, and adds b's own row with the link beside it."""
    a, b, mine_a, mine_b = two_reports(tmp_path)
    put(b / "notes" / "lit" / "sources" / "report.pdf", mine_a)
    index = b / "notes" / "lit" / "sources.csv"
    index.write_text(index.read_text().replace("https://example.org/a-report", ""))
    before = index.read_text().splitlines()
    put(claude.results(b) / "webfetch-1.pdf", mine_a)
    said = hook(given(claude, b, url="https://example.org/elsewhere"), b)[1]
    after = index.read_text().splitlines()
    assert "stored here already" in said and set(before) < set(after) and len(after) == len(before) + 1
    assert sorted(r["url"] for r in all_rows(b) if r["sha256"] == sha(mine_a)) == ["", "https://example.org/elsewhere"]


def test_a_lost_file_never_comes_back_over_another_computers_row(tmp_path, claude, capsys):
    """b lost its own report; the URL now gives a's bytes: the hook stores them under a fresh name, and b's loss of its
    own bytes is still listed."""
    a, b, mine_a, mine_b = two_reports(tmp_path)
    (b / "notes" / "lit" / "sources" / "report.pdf").unlink()
    put(claude.results(b) / "webfetch-1.pdf", mine_a)
    said = hook(given(claude, b, url="https://example.org/report.pdf"), b)[1]
    assert "stored as" in said and "sources/report.pdf" not in names(b)
    assert {("sources/report.pdf", sha(mine_a)), ("sources/report.pdf", sha(mine_b))} <= set(ids(b))
    capsys.readouterr()
    run(b, "check")
    assert "lost (1)" in capsys.readouterr().out


def test_no_naming_advice_when_the_hook_stored_no_file(p, claude, tmp_path):
    from sources_kit import WIDGETS
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    index = p / "notes" / "lit" / "sources.csv"
    text = index.read_text()
    other = text.splitlines()[1].replace("Widgets in Small Towns: A Field Study", "Another title")
    index.write_text(text + other + "\n")
    put(claude.results(p) / "webfetch-1.pdf", WIDGETS)                     # bytes the library has, from another fetch
    data = given(claude, p)
    data["tool_response"] = "A page."
    assert hook(data, p)[1] == ""
    put(claude.results(p) / "webfetch-2.pdf", WIDGETS)                     # named, and stored here already
    said = hook(given(claude, p, "webfetch-2.pdf"), p)[1]
    assert "stored here already" in said and "Name it" not in said


# -- rows only grow; private stays private (fifth review round) -----------------------------------------------------

def test_a_fetch_of_a_coauthors_file_under_its_very_name_keeps_the_coauthors_row(tmp_path, claude):
    """c named the fetched file and gave it a title; d fetches the same URL the same day: the same name and bytes are
    the same file, and d adds no row, since its own says nothing more."""
    c = project(tmp_path / "c")
    d = tmp_path / "d"
    subprocess.run(["git", "clone", "-q", str(c), str(d)], check=True)
    shutil.copytree(c / "paper", d / "paper")
    put(claude.results(c) / "webfetch-1.pdf", DOC)
    hook(given(claude, c), c)
    (name,) = names(c)
    assert run(c, "add", c / "notes" / "lit" / name, "--name", Path(name).stem, "--title", "The Open Report") == 0
    git(c, "add", "-A")
    git(c, "commit", "-q", "-m", "c")
    git(d, "pull", "-q", "--no-rebase", "--no-edit", str(c), "main")
    before = (d / "notes" / "lit" / "sources.csv").read_text()
    put(claude.results(d) / "webfetch-1.pdf", DOC)
    assert "stored as" in hook(given(claude, d), d)[1] and names(d) == [name]
    assert (d / "notes" / "lit" / "sources.csv").read_text() == before


def test_a_private_file_lost_and_fetched_again_stays_private(p, claude, tmp_path):
    assert run(p, "add", put(tmp_path / "m.pdf", DOC), "--name", "memo", "--private") == 0
    (p / "notes" / "lit" / "sources" / "memo.pdf").unlink()
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    assert "stored as" in hook(given(claude, p, url="https://intranet.example.org/m.pdf"), p)[1]
    assert all_rows(p) == [] and len(names(p)) == 1 and record(p)[-1]["private"] is True


def test_the_hook_gives_no_row_to_a_file_named_for_a_private_key(p, claude, tmp_path):
    """N4: the hook finds the fetched bytes at pdfs/smith2019--appendix.pdf, whose name gives a private key."""
    assert run(p, "add", put(tmp_path / "w.pdf", pdf("Widgets in Small Towns: A Field Study")), "--key", "smith2019",
               "--private") == 0
    put(p / "notes" / "lit" / "pdfs" / "smith2019--appendix.pdf", DOC)
    put(p / "notes" / "lit" / "pdfs" / "copy-1.pdf", DOC)                    # found first, with a name of no key
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    assert "stored here already" in hook(given(claude, p), p)[1] and all_rows(p) == []


def test_bytes_private_by_a_files_name_stay_private_once_that_file_is_lost(p, claude, tmp_path):
    """The bytes are private only by the name of a file placed by hand (pdfs/smith2019--appendix.pdf, never indexed).
    The hook marks them private when it finds them, so once that file is deleted a new fetch of them adds no row."""
    assert run(p, "add", put(tmp_path / "w.pdf", pdf("Widgets in Small Towns: A Field Study")), "--key", "smith2019",
               "--private") == 0
    appendix = put(p / "notes" / "lit" / "pdfs" / "smith2019--appendix.pdf", DOC)
    put(claude.results(p) / "webfetch-1.pdf", DOC)
    assert "stored here already" in hook(given(claude, p, url="https://journal.example.org/app.pdf"), p)[1]
    appendix.unlink()
    put(claude.results(p) / "webfetch-2.pdf", DOC)
    assert "stored as" in hook(given(claude, p, "webfetch-2.pdf", "https://journal.example.org/app.pdf"), p)[1]
    assert all_rows(p) == []


def test_the_hook_writes_no_line_when_it_adds_no_row(tmp_path, claude):
    """M12: bytes stored here whose rows say all that the fetch would: neither the index nor the record changes."""
    a, b, mine_a, mine_b = two_reports(tmp_path)
    put(claude.results(b) / "webfetch-1.pdf", mine_b)
    hook(given(claude, b, url="https://example.org/b-report"), b)
    lines = len(record(b))
    put(claude.results(b) / "webfetch-2.pdf", mine_b)
    assert "stored here already" in hook(given(claude, b, "webfetch-2.pdf", "https://example.org/b-report"), b)[1]
    assert len(record(b)) == lines
