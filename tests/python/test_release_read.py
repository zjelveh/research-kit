"""The fresh reader (release reader spec 3.6), with a stand-in `claude` that answers as each test says. The real one is
never started here."""
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time

import pytest

import codex_review
import release
import release_read
from build_fixture import write
from kitlib import PLUGIN_ROOT, KitError
from test_release_audit import MAKE_FIG
from test_release_build import FLOAT_MAIN, build, files_in, ready

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, re, sys, time
from pathlib import Path
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print("someone@example.org"); sys.exit(int(os.environ.get("FAKE_CLAUDE_AUTH", "0")))
if args == ["--version"]:
    print("0.0-test (Claude Code)"); sys.exit(0)
record = Path(os.environ["FAKE_CLAUDE_RECORD"])
calls = json.loads(record.read_text()) if record.exists() else []
here = Path.cwd()
calls.append({"argv": args, "cwd": str(here), "claudecode": os.environ.get("CLAUDECODE"),
              "files": {p.relative_to(here).as_posix(): p.read_text() for p in sorted(here.rglob("*")) if p.is_file()}})
record.write_text(json.dumps(calls))
turns = json.loads(os.environ.get("FAKE_CLAUDE_TURNS", "[]"))
turn = turns[len(calls) - 1] if len(calls) <= len(turns) else {}
def say(**m):
    print(json.dumps(m), flush=True)
def show(f, a, b, absolute=False, failed=False, mark="\t"):
    show.k = getattr(show, "k", 0) + 1
    rows = (here / f).read_text().split("\n")
    say(type="assistant", message={"content": [{"type": "tool_use", "id": f"t{show.k}", "name": "Read",
                                                 "input": {"file_path": str(here / f) if absolute else f}}]})
    text = "\n".join(f"{n}{mark}{rows[n - 1]}" for n in range(a, min(b, len(rows)) + 1))
    say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": f"t{show.k}", "is_error": failed,
                                            "content": [{"type": "text", "text": text}] if absolute else text}]})
say(type="system", subtype="init", model=turn.get("model", "test-model"))
time.sleep(turn.get("sleep", 0))
if turn.get("kill"):
    os.kill(os.getppid(), 9); sys.exit(1)
for extra in turn.get("log", []):
    say(**extra)
scripts = re.findall(r"^   - `(package/[^`]+)`$", args[-1], re.M)
if not turn.get("unopened"):
    for f in [p.relative_to(here).as_posix() for p in (here / "paper").rglob("*.tex")] + re.findall(
            r"`(package/[^`]+)`", args[-1].split("3. Each of these")[0]):
        show(f, 1, 10**6)
for k, f in enumerate(scripts):
    a, b = turn.get("read", {}).get(f, [1, 10**6])
    if b > 2 and a == 1:
        show(f, 1, 2, k % 2, mark=turn.get("mark", "\t")); show(f, 3, b, k % 2, mark=turn.get("mark", "\t"))
    else:
        show(f, a, b)
    show(f, 1, 10**6, failed=True)
if "last" in turn:
    say(**turn["last"]) if turn["last"] else print("no answer", file=sys.stderr)
    sys.exit(turn.get("exit", 0))
say(type="result", subtype="success", is_error=False, total_cost_usd=0.5,
    usage={"input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 200,
           "output_tokens": 30},
    structured_output={"scripts": [{"file": turn.get("prefix", "").replace("HERE", str(here)) + f,
                                    "what": f"Computes\n{Path(f).stem}.", "makes": ["Table 1"]}
                                   for f in scripts if f not in turn.get("silent", [])],
                       "places": [{**p, "file": p["file"].replace("HERE", str(here))}
                                  for p in turn.get("places", [])]})
sys.exit(turn.get("exit", 0))
'''
FIG = MAKE_FIG + "# The clean window, as agreed\nx = 6\n"
PAPER = FLOAT_MAIN.replace("\\begin{document}\n", "\\begin{document}\nThe counts by month. % ask the editor\n"
                                                   "\\iffalse a hidden paragraph \\fi\n")


@pytest.fixture
def reader(tmp_path, monkeypatch):
    """A package built from a small project, the stand-in on the PATH, and a function that runs the reader."""
    p = ready(tmp_path, code={"analysis/make_fig.py": FIG}, paper={"main.tex": PAPER})
    assert build(p, tmp_path / "pkg") == 0
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    rest = [d for d in os.environ["PATH"].split(os.pathsep) if not os.path.lexists(os.path.join(d or ".", "claude"))]
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), *rest]))
    assert shutil.which("claude") == str(fake)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.json"))
    monkeypatch.setenv("CLAUDECODE", "1")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setenv("KIT_REVIEW_TMP", str(tmp_path / "tmp"))

    class Reader:
        project, package, claude = p, tmp_path / "pkg", fake

        def turns(self, *turns):
            monkeypatch.setenv("FAKE_CLAUDE_TURNS", json.dumps(turns))

        def run(self, *more):
            return release.main(["read", str(self.package), "--project", str(p), *map(str, more)])

        def calls(self):
            path = tmp_path / "calls.json"
            return json.loads(path.read_text()) if path.exists() else []

        def folder(self):
            [d] = (p / "notes" / "reviews").iterdir()
            return d

        def meta(self):
            return json.loads((self.folder() / "meta.json").read_text())

        def report(self):
            return (self.folder() / "report.md").read_text()

        def temporary(self):
            return list((tmp_path / "tmp").iterdir())
    return Reader()


def place(line, text, kind="vague", file="package/analysis/make_fig.py", unclear="What is compared?"):
    return {"file": file, "line": line, "text": text, "kind": kind, "unclear": unclear}


# --- what the reader gets -------------------------------------------------------------------------------------------

def test_the_reader_gets_the_packages_text_and_the_paper_without_comments(reader):
    assert reader.run() == 0
    [call] = reader.calls()
    files = call["files"]
    assert files["package/analysis/make_fig.py"] == FIG and "package/analysis/params.yml" in files
    assert "paper/main.tex" in files and "The counts by month." in files["paper/main.tex"]
    assert "ask the editor" not in files["paper/main.tex"] and "hidden paragraph" not in files["paper/main.tex"]
    assert not any(f.endswith(("release.json", ".pdf", ".csv", ".lock")) for f in files)
    listed = files["files.txt"]
    assert "\tpaper/figures/fig.pdf\n" in listed and "4\tanalysis/s.csv\n" in listed and "release.json" not in listed
    assert call["claudecode"] is None and not call["cwd"].startswith(str(reader.project))
    assert reader.temporary() == []


def test_the_readers_command_leaves_the_users_settings_out(reader):
    assert reader.run("--model", "some-model") == 0
    argv = reader.calls()[0]["argv"]
    for flag in ("-p", "--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence", "--verbose"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == "Read,Grep,Glob" and argv[argv.index("--model") + 1] == "some-model"
    assert json.loads(argv[argv.index("--json-schema") + 1])["required"] == ["scripts", "places"]


def test_the_scripts_are_asked_for_in_run_order_without_the_kits_copies(reader):
    assert reader.run() == 0
    prompt = reader.calls()[0]["argv"][-1]
    asked = [line[6:-1] for line in prompt.splitlines() if line.startswith("   - `package/")]
    assert asked[:3] == [f"package/analysis/{f}.py" for f in ("run_all", "make_table", "make_fig")]
    assert "package/analysis/params.py" not in asked and "package/analysis/numbers/numbers_emit.py" not in asked
    assert "`package/README.md`" in prompt and "`package/analysis/params.yml`" in prompt and "{{" not in prompt


def test_a_drafts_list_of_what_to_fix_is_not_shown(reader, tmp_path):
    write(reader.project / "analysis" / "make_fig.py", FIG + "# D-012 sets it\n")
    subprocess.run(["git", "-C", str(reader.project), "commit", "-qam", "cite"], check=True)
    reader.package = tmp_path / "draft"
    assert build(reader.project, reader.package, "--draft") == 0
    assert "D-012" in (reader.package / "README.md").read_text()
    assert reader.run() == 0
    readme = reader.calls()[0]["files"]["package/README.md"]
    assert "DRAFT" not in readme and "D-012" not in readme
    built = (reader.package / "README.md").read_text().split("\n")
    rows = readme.split("\n")                                     # its lines are where the package has them
    assert len(rows) == len(built) and rows[-9:] == built[-9:] and rows[built.index("") + 1].startswith("#")
    assert "had the draft package" in reader.report()


def test_the_brief_and_the_answers_form_name_the_same_kinds():
    schema = json.loads(release_read.SCHEMA.read_text())
    kinds = schema["properties"]["places"]["items"]["properties"]["kind"]["enum"]
    brief = release_read.BRIEF.read_text()
    assert kinds == list(release_read.KINDS) and all(f"- `{k}`: " in brief for k in kinds)


def test_long_scripts_are_divided_into_groups_in_order(monkeypatch):
    monkeypatch.setattr(release_read, "GROUP", 10)
    texts = {f"package/{n}": "x" * size for n, size in (("a", 4), ("b", 6), ("c", 1), ("d", 30), ("e", 2))}
    assert release_read.groups_of(["a", "b", "c", "d", "e"], texts) == [["a", "b"], ["c"], ["d"], ["e"]]
    texts["package/s.yml"] = "x" * 5
    assert release_read.groups_of(["a", "b", "c"], texts, ["s.yml"]) == [["a"], ["b", "c"]]


def test_only_the_settings_the_paper_reads_are_asked_about(reader, tmp_path):
    write(reader.project / "analysis" / "old" / "unused.yml", "a: 1\n")
    subprocess.run(["git", "-C", str(reader.project), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(reader.project), "commit", "-qm", "unused"], check=True)
    reader.package = tmp_path / "second"
    assert build(reader.project, reader.package) == 0 and reader.run() == 0
    [call] = reader.calls()
    assert "package/analysis/old/unused.yml" in call["files"] and "unused.yml" not in call["argv"][-1]
    assert "1. The paper, `paper/main.tex`," in call["argv"][-1]


def test_the_papers_files_outside_its_folder_and_text_latex_leaves_out(tmp_path, monkeypatch):
    from types import SimpleNamespace
    main = ("\\begin{document}\n\\begin{verbatim}\nkept\n\\end{verbatim}\n\\begin{comment}\nhidden\n\\end{comment}\n"
            "\\end{document}\na note after the end\n")
    files = [write(tmp_path / "paper" / "main.tex", main), write(tmp_path / "paper" / "tables" / "t1.tex", "PAPER\n"),
             write(tmp_path / "tables" / "t1.tex", "PROJECT\n")]
    monkeypatch.setattr(release_read.pipeline, "paper_included",
                        lambda *a: SimpleNamespace(doc=SimpleNamespace(files=files)))
    out = release_read.manuscript(tmp_path, {"paper_dir": "paper"})
    assert list(out) == ["main.tex", "tables/t1.tex", "outside/tables/t1.tex"]
    assert out["tables/t1.tex"] == "PAPER\n\n" or out["tables/t1.tex"].strip() == "PAPER"
    files.append(write(tmp_path / "paper" / "outside" / "tables" / "t1.tex", "OTHER\n"))
    with pytest.raises(KitError, match="rename one"):
        release_read.manuscript(tmp_path, {"paper_dir": "paper"})
    assert "kept" in out["main.tex"] and "hidden" not in out["main.tex"] and "after the end" not in out["main.tex"]


# --- the answers ----------------------------------------------------------------------------------------------------

def test_the_report_has_each_scripts_sentence_and_each_place(reader):
    before = files_in(reader.project)
    reader.turns({"places": [place(5, "The clean window,"), place(4, "x = 6", "reason", unclear="Why six?"),
                             place(4, "the tidy window"), place(1, "Nobody", file="package/README.md")]})
    assert reader.run() == 0
    text = reader.report()
    assert "- `analysis/make_fig.py`: Computes make_fig. Makes: Table 1." in text
    assert "- Line 4, a vague or figurative phrase: `The clean window,` What is compared?" in text   # corrected
    assert "- Line 5, no reason given: `x = 6` Why six?" in text
    apart = text.split("## Places the kit couldn't find")[1]
    assert "- `analysis/make_fig.py`, line 4, a vague or figurative phrase: `the tidy window` What" in apart
    assert "couldn't follow 2 places" in text and "1,010 read, 200 read again" in text and "to their end" not in text
    assert [(p["file"], p["line"], p["found"]) for p in json.loads((reader.folder() / "places.json").read_text())] == [
        ("analysis/make_fig.py", 4, True), ("analysis/make_fig.py", 5, True), ("analysis/make_fig.py", 4, False),
        ("README.md", 1, False)]
    meta = reader.meta()
    assert meta["status"] == "complete" and meta["model_used"] == "test-model" and meta["newer"] == ""
    assert reader.folder().name.endswith("-reader-" + meta["built_from"]["code"][:7])
    new = set(files_in(reader.project)) - set(before)
    assert new == {f"notes/reviews/{reader.folder().name}/{f}"
                   for f in ("report.md", "places.json", "meta.json", "group-1.json")}
    assert codex_review.last_complete(reader.project / "notes" / "reviews") is None      # no review of a change


def test_a_project_with_newer_commits_is_named(reader):
    write(reader.project / "analysis" / "make_fig.py", FIG + "y = 1\n")
    subprocess.run(["git", "-C", str(reader.project), "commit", "-qam", "more"], check=True)
    assert reader.run() == 0
    assert "changed since the package was built: its code is at" in reader.report()


def test_what_the_reader_left_out_is_asked_for_once_more(reader):
    fig, table = "package/analysis/make_fig.py", "package/analysis/make_table.py"
    reader.turns({"silent": [fig], "read": {table: [1, 2]}, "places": [place(4, "The clean window")]},
                 {"places": [place(4, "The clean window", unclear="What is clean?")]})
    assert reader.run() == 0
    first, second = reader.calls()
    assert "`package/README.md`" not in second["argv"][-1]
    asked = [line[6:-1] for line in second["argv"][-1].splitlines() if line.startswith("   - `package/")]
    assert asked == [table, fig]
    assert reader.report().count("The clean window") == 1 and "Not read" not in reader.report()


def test_a_script_not_read_to_its_end_twice_makes_the_report_incomplete(reader):
    table = "package/analysis/make_table.py"
    reader.turns({"read": {table: [1, 3]}}, {"read": {table: [4, 6]}, "silent": [table]})   # two halves
    assert reader.run() == 5
    text = reader.report()
    assert text.split("\n")[2].startswith("**Incomplete.** ") and "analysis/make_table.py." in text.split("\n")[2]
    assert "- `analysis/make_table.py`: Computes make_table. Makes: Table 1. **Not read: lines 4-6.**" in text
    assert "It read 3 of 4 scripts" in text
    assert reader.meta()["status"] == "incomplete"
    assert reader.run("--resume", reader.folder()) == 0                              # asks for that script alone
    assert reader.calls()[-1]["argv"][-1].count("   - `package/") == 1 and "Incomplete" not in reader.report()


@pytest.mark.parametrize("text, words, line, found", [
    ("a\nb c\nd\n", "b  c", 1, 2), ("a\nx\nx\nx\n", "x", 4, 4), ("a\nx\n\n\n\n\nx\n", "x", 6, 7),
    ("x\n1\n2\n3\n4\n5\n", "x", 6, 1), ("x\n1\n2\n3\n4\n5\n6\n7\n8\nx\n", "x", 5, None), ("a\n", "b", 1, None),
    ("a\n", "  ", 1, None), ("# the window\n# ends in June\n", "the window ends in June", 1, 1),
    ("y = 1\n# the window\n# ends in June\n", "# the window\n# ends", 1, 2),
    ("a long line here\n", "a long line...", 1, 1), ("max = 60\n1\nx = 6\n", "x = 6", 1, 3), ("(a)\n", "(a)", 1, 1)])
def test_where_a_places_words_are(text, words, line, found):
    assert release_read.place_line(text, words, line) == found


def test_line_numbers_as_ranges():
    assert release_read.ranges([4, 5, 6, 9]) == "lines 4-6, 9" and release_read.ranges([3]) == "line 3"


def test_two_places_on_one_line_are_both_kept(reader):
    reader.turns({"places": [place(5, text, "reason", unclear=why) for text, why in
                             (("x = 6", "Why six?"), ("x = 6", "Of what?"), ("x", "Why here?"), ("x", "Why here?"))]})
    assert reader.run() == 0
    assert "couldn't follow 3 places" in reader.report()


def test_paths_in_other_forms(reader):
    fig = "analysis/make_fig.py"
    reader.turns({"prefix": "HERE/", "places": [place(5, "x = 6", file=f"HERE/package/{fig}"),
                  place(4, "The clean window", file=f"./package/{fig}"), place(5, "x", "term", file=fig),
                  place(1, "make_fig.py", "name", file=f"package/{fig}"),
                  place(1, "analysis/make_table.py", "name", file="package/analysis/make_table.py"),
                  place(1, "make_table", "name", file="package/analysis/make_table.py"),
                  place(1, "x", file="package/analysis/Fig.py")]})
    assert reader.run() == 0 and len(reader.calls()) == 1
    text = reader.report()
    assert "couldn't follow 6 places" in text and "/kit-reader-" not in text
    assert "- Line 1, a name that doesn't say what it is: `make_fig.py`" in text
    assert "- `package/analysis/Fig.py` (no such file), line 1" in text or "`analysis/Fig.py` (no such file)" in text


@pytest.mark.parametrize("mark", ["→", ":"])
def test_line_numbers_with_another_mark(reader, mark):
    reader.turns({"mark": mark})
    assert reader.run() == 0


def test_a_paper_that_was_not_read_is_named(reader):
    reader.turns({"unopened": True})
    assert reader.run() == 0
    assert "It didn't read these to their end: `paper/main.tex`" in reader.report()
    assert "`package/README.md`" in reader.report()


def test_several_groups_are_one_report(reader, monkeypatch):
    monkeypatch.setattr(release_read, "GROUP", 200)
    fig = [place(5, "x = 6")]
    reader.turns({"places": fig}, {"places": fig, "read": {"package/analysis/make_table.py": [1, 2]}},
                 {"read": {"package/analysis/make_table.py": [1, 2]}}, {"places": fig + [place(4, "The clean window")]})
    assert reader.run() == 5
    text = reader.report()
    assert "couldn't follow 2 places" in text and text.count("`x = 6`") == 1
    assert "make_table.py." in text.split("\n")[2] and "It read 3 of 4 scripts" in text
    assert "5,050 read" in text and "in 4 groups of scripts" in text


def test_a_script_the_reader_cannot_be_given_makes_the_report_incomplete(reader):
    (reader.package / "analysis" / "make_fig.py").unlink()
    (reader.package / "analysis" / "make_fig.py").symlink_to("make_table.py")
    assert reader.run() == 5
    assert "wasn't given these: analysis/make_fig.py (a link)" in reader.report()
    assert "link\tanalysis/make_fig.py\n" in reader.calls()[0]["files"]["files.txt"]


# --- the ends of a run ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("turn, said", [
    ({"last": {"type": "result", "subtype": "success", "is_error": True, "result": "the model is overloaded"}},
     "the model is overloaded"),                                                      # with exit code 0
    ({"last": {"type": "result", "subtype": "error_max_turns", "is_error": False}}, "error_max_turns"),
    ({"exit": 3}, "exit 3"), ({"last": None, "exit": 1}, "no answer"),
    ({"last": {"type": "result", "subtype": "success", "is_error": False, "structured_output": None}},
     "lacks its list"),
    ({"last": {"type": "result", "subtype": "success", "is_error": False, "structured_output":
               {"scripts": [], "places": [place(1, "x", kind="style")]}}}, "place 1 lacks")])
def test_a_failed_reader_stops_the_run(reader, capsys, turn, said):
    reader.turns(turn)
    assert reader.run() == 5
    assert said in capsys.readouterr().err and reader.meta()["status"] == "stopped"
    assert "**Incomplete.**" in reader.report() and reader.temporary() == []
    assert "- `analysis/make_fig.py`: **not read.**" in reader.report()


def test_output_of_another_form_is_no_error_of_the_project(reader, capsys):
    reader.turns({"log": [{"type": "error", "message": "overloaded"}, {"type": "user", "message": {"content": [3]}}],
                  "places": [place(5, "x = 6", unclear="half of a character: \ud83d")]})
    assert reader.run() == 0 and "half of a character: ?" in reader.report()
    reader.turns(*[{}] * len(reader.calls()), {"last": {"type": "result", "subtype": "success", "is_error": False,
                 "usage": [1], "structured_output": {"scripts": [], "places": []}}})
    assert reader.run() == 5 and "isn't in the form the kit reads" in capsys.readouterr().err


def test_an_address_in_claudes_message_is_left_out(reader, capsys):
    reader.turns({"last": {"type": "result", "subtype": "success", "is_error": True,
                           "result": "no credit for someone@example.org in org_01abc"}})
    assert reader.run() == 5
    printed = capsys.readouterr()
    for text in (printed.err, reader.report(), json.dumps(reader.meta())):
        assert "someone@" not in text and "org_01" not in text and "no credit for (left out)" in text


def test_no_claude_and_no_sign_in(reader, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_CLAUDE_AUTH", "1")
    assert reader.run() == 3
    printed = capsys.readouterr()
    assert "not signed in" in printed.err and "someone@example.org" not in printed.out + printed.err + reader.report()
    reader.claude.unlink()
    assert reader.run("--resume", reader.folder()) == 3 and "not installed" in capsys.readouterr().err


def test_a_timeout(reader, capsys):
    reader.turns({"sleep": 30})
    assert reader.run("--timeout", "0.005") == 4
    assert "timed out" in capsys.readouterr().err and reader.meta()["status"] == "stopped"


def test_an_interrupted_run_goes_on_with_the_groups_left(reader, monkeypatch, tmp_path):
    monkeypatch.setattr(release_read, "GROUP", 200)
    reader.turns({"places": [place(1, "nowhere")]}, {"last": None, "exit": 1})
    assert reader.run() == 5
    kept = (reader.folder() / "group-1.json").read_text()
    reader.turns()
    n = len(reader.calls())
    assert reader.run("--resume", reader.folder().name) == 0
    assert (reader.folder() / "group-1.json").read_text() == kept
    assert len(reader.calls()) - n == len(reader.meta()["groups"]) - 1 and "Incomplete" not in reader.report()


def test_the_first_answer_is_kept_when_the_second_request_fails(reader):
    reader.turns({"silent": ["package/analysis/make_fig.py"], "places": [place(5, "x = 6")]}, {"last": None, "exit": 1})
    assert reader.run() == 5
    assert "couldn't follow 1 place:" in reader.report() and "It read 3 of 4 scripts" in reader.report()
    reader.turns({}, {}, {"last": None, "exit": 1})                               # and when the run after it fails
    assert reader.run("--resume", reader.folder()) == 5
    assert "couldn't follow 1 place:" in reader.report() and "It read 3 of 4 scripts" in reader.report()


def test_a_run_uses_one_model(reader, monkeypatch, capsys):
    monkeypatch.setattr(release_read, "GROUP", 200)
    reader.turns({}, {"model": "another-model"})
    assert reader.run() == 5 and "start a new run" in capsys.readouterr().err
    first, second = reader.calls()
    assert "--model" not in first["argv"] and second["argv"][second["argv"].index("--model") + 1] == "test-model"
    assert reader.run("--resume", reader.folder(), "--model", "test-model") == 0
    assert reader.meta()["model_used"] == "test-model"


def test_a_killed_run_is_gone_on_with_and_a_running_one_is_not(reader, capsys):
    reader.turns({"last": None, "exit": 1})
    assert reader.run() == 5
    path = reader.folder() / "meta.json"
    path.write_text(json.dumps({**reader.meta(), "status": "running"}))               # this process, so still alive
    assert reader.run("--resume", reader.folder()) == 2 and "still going" in capsys.readouterr().err
    dead = subprocess.Popen(["true"])
    dead.wait()
    path.write_text(json.dumps({**reader.meta(), "pid": dead.pid}))
    reader.turns()
    assert reader.run("--resume", reader.folder()) == 0


def test_a_run_killed_in_its_second_group_goes_on_with_the_first_readers_model(reader, monkeypatch, capsys):
    reader.turns({"places": [place(5, "x = 6")]}, {"kill": True}, {"model": "another-model"})
    code = f"import sys; sys.path.insert(0, {str(PLUGIN_ROOT / 'scripts')!r})\n" \
           "import release, release_read\nrelease_read.GROUP = 200\nsys.exit(release.main(sys.argv[1:]))"
    r = subprocess.run([sys.executable, "-B", "-c", code, "read", str(reader.package),
                        "--project", str(reader.project)])
    assert r.returncode == -signal.SIGKILL
    assert reader.meta()["status"] == "running" and reader.meta()["model_used"] == "test-model"
    assert "**Still running.**" in reader.report() and "couldn't follow 1 place:" in reader.report()
    monkeypatch.setattr(release_read, "GROUP", 200)
    assert reader.run("--resume", reader.folder()) == 5 and "start a new run" in capsys.readouterr().err
    assert reader.calls()[-1]["argv"][reader.calls()[-1]["argv"].index("--model") + 1] == "test-model"
    assert reader.run("--resume", reader.folder()) == 0 and "couldn't follow 1 place:" in reader.report()
    assert [len(json.loads(f.read_text())["scripts"]) for f in sorted(reader.folder().glob("group-*"))] == [1, 1, 1, 1]


def test_a_file_of_the_report_is_written_whole(tmp_path, monkeypatch):
    path = write(tmp_path / "meta.json", "old")
    monkeypatch.setattr(release_read.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("killed here")))
    with pytest.raises(OSError):
        release_read.write_file(path, "new")
    assert path.read_text() == "old"


def test_a_record_that_says_complete_has_its_report(reader, monkeypatch):
    written = []
    monkeypatch.setattr(release_read, "write_file", lambda path, text: written.append((path.name, text)))
    reader.run()
    assert [name for name, _ in written if name != "pid"][-3:] == ["places.json", "report.md", "meta.json"]


def test_a_resumed_run_asks_once_more_for_what_was_left_out(reader):
    table = "package/analysis/make_table.py"
    reader.turns(*[{"silent": [table]}] * 3)
    assert reader.run() == 5 and len(reader.calls()) == 2
    assert reader.run("--resume", reader.folder()) == 5 and len(reader.calls()) == 3
    assert reader.run("--resume", reader.folder()) == 0 and len(reader.calls()) == 4


def test_a_folder_that_is_no_stopped_run_is_refused(reader, tmp_path, capsys):
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    assert reader.run("--resume", elsewhere) == 2 and "not a folder in" in capsys.readouterr().err
    inside = reader.project / "notes" / "reviews" / "x"
    write(inside / "meta.json", json.dumps({"reviewer": "codex", "status": "error"}))
    assert reader.run("--resume", "x") == 2 and "not a reader's folder" in capsys.readouterr().err


def test_a_temporary_folder_behind_a_link_and_a_dead_runs_folder(reader, monkeypatch, tmp_path):
    (tmp_path / "link").symlink_to(tmp_path / "tmp")
    old = tmp_path / "tmp" / "kit-reader-old"
    dead = subprocess.Popen(["true"])
    dead.wait()
    write(old / "pid", f"{dead.pid}\n")
    monkeypatch.setenv("KIT_REVIEW_TMP", str(tmp_path / "link"))
    assert reader.run() == 0 and not old.exists()


def test_a_stopped_run_with_other_files_or_another_model_is_refused(reader, monkeypatch, tmp_path, capsys):
    reader.turns({"last": None, "exit": 1})
    assert reader.run() == 5
    assert reader.run("--resume", reader.folder(), "--model", "other") == 2 and "not other" in capsys.readouterr().err
    write(reader.project / "paper" / "main.tex", PAPER.replace("by month", "by county"))
    assert reader.run("--resume", reader.folder()) == 2
    assert "the reader's files changed" in capsys.readouterr().err
    write(reader.project / "paper" / "main.tex", PAPER)
    brief = release_read.BRIEF.read_text()
    monkeypatch.setattr(release_read, "BRIEF", write(tmp_path / "brief.md", brief + "\nMore.\n"))
    assert reader.run("--resume", reader.folder()) == 2 and "the reader's brief changed" in capsys.readouterr().err
    monkeypatch.setattr(release_read, "BRIEF", write(tmp_path / "brief.md", brief))
    reader.turns()
    assert reader.run("--resume", reader.folder()) == 0
    assert reader.run("--resume", reader.folder()) == 2 and "that run is complete" in capsys.readouterr().err


def test_a_stop_signal_ends_the_reader_too(reader, tmp_path):
    env = {**os.environ, "FAKE_CLAUDE_TURNS": json.dumps([{"sleep": 60}])}
    cmd = [sys.executable, str(PLUGIN_ROOT / "scripts" / "release.py"), "read", str(reader.package), "--project",
           str(reader.project)]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    end = time.monotonic() + 60
    while not reader.calls() and time.monotonic() < end:
        time.sleep(0.1)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=60)
    assert proc.returncode == 4 and "interrupted" in err and "--resume" in err
    assert reader.meta()["status"] == "stopped" and reader.temporary() == []


def test_a_package_of_an_older_kit_and_a_folder_in_a_repository_are_refused(reader, monkeypatch, capsys):
    monkeypatch.setenv("KIT_REVIEW_TMP", str(reader.project))
    assert reader.run() == 2 and "inside the git repository" in capsys.readouterr().err
    path = reader.package / "release.json"
    rec = json.loads(path.read_text())
    del rec["scripts"]
    path.write_text(json.dumps(rec))
    assert reader.run() == 2 and "rebuild the package" in capsys.readouterr().err
    assert not (reader.project / "notes").exists() and reader.calls() == []
