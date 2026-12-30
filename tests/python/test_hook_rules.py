"""The kit's reminders (kit hooks spec §3), with invented hook input in throwaway kit projects: Claude Code isn't run
here. KIT_DATA_DIR is a temporary folder (conftest), so the marks never touch the real data folder."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import hook_rules
from build_fixture import write
from kitlib import data_dir
from sources_kit import project

SESSION = "s-1"


@pytest.fixture
def p(tmp_path):
    return project(tmp_path, repo=False)


def data(p, tool, tool_input, *, cwd=None, agent=None, session=SESSION):
    """The hook's input for one tool call in the main conversation, or in a helper agent."""
    out = {"session_id": session, "transcript_path": "/nonexistent/t.jsonl", "cwd": str(cwd or p),
           "permission_mode": "default", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    return {**out, "agent_id": agent} if agent else out


def decide(d, event="PreToolUse"):
    """("deny", reason), ("note", text), or None when the hook says nothing."""
    out = hook_rules.answer(d, event)
    if out is None:
        return None
    spec = out["hookSpecificOutput"]
    assert spec["hookEventName"] == event
    if "permissionDecision" in spec:
        assert spec["permissionDecision"] == "deny" and set(spec) == {"hookEventName", "permissionDecision",
                                                                     "permissionDecisionReason"}
        return "deny", spec["permissionDecisionReason"]
    assert set(spec) == {"hookEventName", "additionalContext"}
    return "note", spec["additionalContext"]


def said(d, event="PreToolUse"):
    """Whatever the hook says, as one text ("" for nothing)."""
    out = decide(d, event)
    return out[1] if out else ""


def stops_once(d, reason):
    """The first call stops with the reason, the same call again passes, and another agent is stopped too."""
    first = decide(d)
    assert first is not None and first[0] == "deny" and reason in first[1], first
    assert decide(d) is None
    again = decide({**d, "agent_id": "agent-2"})
    assert again is not None and again[0] == "deny" and reason in again[1]


def marks_file(session=SESSION, agent="main"):
    return data_dir() / "hooks" / f"{session}-{agent}.json"


def search(p, **more):
    return data(p, "WebSearch", {"query": "widgets in small towns"}, **more)


# -- the frame (§3.1, §3.2, §3.5, §3.6) --------------------------------------------------------------------------------

def test_outside_a_kit_project_it_says_nothing_and_writes_nothing(tmp_path):
    (tmp_path / "plain").mkdir()
    assert decide(data(tmp_path / "plain", "WebSearch", {"query": "x"})) is None
    assert not (data_dir() / "hooks").exists()


def test_a_stop_is_marked_per_session_and_agent(p):
    stops_once(search(p), hook_rules.SEARCH)
    assert json.loads(marks_file().read_text()) == ["search"]
    assert json.loads(marks_file(agent="agent-2").read_text()) == ["search"]
    assert decide(search(p, session="s-2"))[0] == "deny"            # another session


def test_the_ids_are_cleaned_before_they_make_a_file_name(p):
    assert decide(search(p, session="../../x y", agent="a/b"))[0] == "deny"
    assert sorted(f.name for f in (data_dir() / "hooks").glob("*.json")) == ["xy-ab.json"]


def test_the_input_cwd_decides_else_the_sessions_project(p, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert decide(search(p, cwd=elsewhere)) is None
    d = search(p)
    del d["cwd"]
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(p))
    assert decide(d)[0] == "deny"


def test_a_mark_that_cant_be_written_turns_the_stop_into_a_note(p, tmp_path, monkeypatch):
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    monkeypatch.setenv("KIT_DATA_DIR", str(blocker))
    for _ in range(2):                                              # every time: nothing remembers it was shown
        kind, text = decide(search(p))
        assert kind == "note" and hook_rules.SEARCH in text and "couldn't record that this reminder was shown" in text


BROKEN_SEARCH = hook_rules.BROKEN.format(rule="web search", error="RuntimeError: an invented failure")


@pytest.fixture
def broken_search(monkeypatch):
    """Rule 5's check raises."""
    def broken(a):
        raise RuntimeError("an invented failure")
    rules = [r if r.name != "web search" else hook_rules.Rule(r.name, r.tools, r.stops, broken, r.reason, r.key)
             for r in hook_rules.RULES]
    monkeypatch.setattr(hook_rules, "RULES", rules)


def test_a_rule_that_breaks_gives_a_note_once_and_logs_it(p, broken_search):
    assert decide(search(p)) == ("note", BROKEN_SEARCH)
    assert decide(search(p)) is None
    assert f"reminders, session {SESSION}\n{BROKEN_SEARCH}\n" in (p / "state" / ".hook.log").read_text()


def test_a_rule_that_breaks_is_logged_once_per_session_when_marks_cant_be_written(p, tmp_path, monkeypatch,
                                                                                    broken_search):
    """Claude is told on every call, since nothing remembers it was; the log is not written on every call."""
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    monkeypatch.setenv("KIT_DATA_DIR", str(blocker))
    for _ in range(3):
        kind, text = decide(search(p))
        assert kind == "note" and text.startswith(BROKEN_SEARCH)
    log = p / "state" / ".hook.log"
    assert log.read_text().count(BROKEN_SEARCH) == 1
    decide(search(p, session="s-2"))
    assert log.read_text().count(BROKEN_SEARCH) == 2


def test_input_the_reminders_cant_read_says_nothing(p, monkeypatch, capsys):
    """A folder that can't even be looked up (a null byte in its name) isn't known to be a kit project's."""
    import io
    d = search(p, cwd=f"{p}\x00x")
    assert hook_rules.answer(d, "PreToolUse") is None
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(d)))
    assert hook_rules.main(["pre-tool"]) == 0
    assert capsys.readouterr().out == ""


def test_week_old_marks_are_deleted_when_a_new_file_is_made(p):
    folder = data_dir() / "hooks"
    folder.mkdir(parents=True)
    old, fresh = folder / "old-main.json", folder / "fresh-main.json"
    for f in (old, fresh, folder / "old-main.json.lock"):
        f.write_text("[]")
    week = time.time() - 8 * 86400
    os.utime(old, (week, week))
    os.utime(folder / "old-main.json.lock", (week, week))
    decide(search(p))
    assert sorted(f.name for f in folder.iterdir()) == ["fresh-main.json", f"{SESSION}-main.json",
                                                         f"{SESSION}-main.json.lock"]


def test_a_week_old_lock_that_is_held_is_kept(p):
    """A call may have opened an old session's lock a moment before the sweep: deleting it then would let a second
    call lock a new file of the same name, and both would write the marks."""
    import fcntl
    folder = data_dir() / "hooks"
    folder.mkdir(parents=True)
    held = folder / "old-main.json.lock"
    held.write_text("")
    week = time.time() - 8 * 86400
    os.utime(held, (week, week))
    with held.open("a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        decide(search(p))
        assert held.exists()


def test_a_lock_file_deleted_before_it_was_locked_is_locked_again_under_its_name(tmp_path, monkeypatch):
    """The sweep may delete a week-old lock file between a call's open and its lock. A lock on the deleted file guards
    nothing, since the next call makes and locks a new file of that name, so the call locks the new one."""
    path = tmp_path / "s-main.json"
    lock = path.with_name(path.name + ".lock")
    flock, calls = hook_rules.fcntl.flock, []

    def flock_then_unlink_once(fh, how):
        flock(fh, how)
        calls.append(fh)
        if len(calls) == 1:
            lock.unlink()
    monkeypatch.setattr(hook_rules.fcntl, "flock", flock_then_unlink_once)
    with hook_rules.locked(path) as held:
        assert lock.exists() and os.stat(lock).st_ino == os.fstat(held.fh.fileno()).st_ino
    assert len(calls) == 2 and calls[0].closed


def test_a_lock_that_fails_closes_its_file(tmp_path, monkeypatch):
    import errno
    seen = []

    def no_locks(fh, how):
        seen.append(fh)
        raise OSError(errno.ENOLCK, "no locks available")
    monkeypatch.setattr(hook_rules.fcntl, "flock", no_locks)
    with pytest.raises(OSError, match="no locks"):
        with hook_rules.locked(tmp_path / "s-main.json"):
            pass
    assert seen and seen[0].closed


def test_two_processes_marking_at_once_keep_both_marks(tmp_path):
    path = data_dir() / "hooks" / "s-main.json"
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import hook_rules; from pathlib import Path\n"
            "for i in range(40): hook_rules.record(Path(sys.argv[2]), {f'{sys.argv[3]}-{i}'})\n")
    scripts = str(Path(hook_rules.__file__).parent)
    procs = [subprocess.Popen([sys.executable, "-c", code, scripts, str(path), name]) for name in ("a", "b")]
    assert [proc.wait(timeout=60) for proc in procs] == [0, 0]
    assert set(json.loads(path.read_text())) == {f"{n}-{i}" for n in "ab" for i in range(40)}


def test_a_long_answer_is_cut_to_what_claude_code_takes(p, monkeypatch):
    monkeypatch.setattr(hook_rules, "SEARCH", "x" * 20000)
    rules = [r if r.name != "web search" else hook_rules.Rule(r.name, r.tools, r.stops, r.check,
                                                               lambda found: hook_rules.SEARCH, r.key)
             for r in hook_rules.RULES]
    monkeypatch.setattr(hook_rules, "RULES", rules)
    assert len(decide(search(p))[1]) <= hook_rules.OUTPUT_MAX


def test_main_reads_stdin_and_always_exits_0(p, monkeypatch, capsys):
    import io
    for raw in ("", "not json", "[]", json.dumps(search(p))):
        monkeypatch.setattr("sys.stdin", io.StringIO(raw))
        assert hook_rules.main(["pre-tool"]) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


# -- rule 5: web search or deep research -------------------------------------------------------------------------------

def test_rule5_the_first_web_search_stops(p):
    stops_once(search(p), hook_rules.SEARCH)


@pytest.mark.parametrize("skill", ["deep-research", "anthropic-skills:deep-research"])
def test_rule5_the_deep_research_skill_stops(p, skill):
    stops_once(data(p, "Skill", {"skill": skill}), hook_rules.SEARCH)


@pytest.mark.parametrize("tool, tool_input", [("WebFetch", {"url": "https://example.org/", "prompt": "x"}),
                                              ("Skill", {"skill": "kit:code"}),
                                              ("Skill", {"skill": "deep-research-notes"})])
def test_rule5_near_misses(p, tool, tool_input):
    assert decide(data(p, tool, tool_input)) is None


# -- reading an edit (§3.3) and rule 1: paper prose --------------------------------------------------------------------

MAIN = "paper/main.tex"
BODY = r"""\documentclass{article}
\newcommand{\nObs}{1{,}204}
\begin{document}
\title{An Invented Study}
\section{Results}
Widgets grew in towns \citep{smith2019}, as Table~\ref{tab:a} shows.% a comment
\begin{figure}[h]
\caption{Widgets by town}
\label{fig:a}
\end{figure}
\vspace{2em}
We find \nObs{} widgets.\footnote{Counted by hand.}
\begin{itemize}
\item[a)] First point
\end{itemize}
See \href{https://example.org/a}{the register} and \emph{this} \mbox{one} \text{too}.
$x = \text{word}$ and \[ y \] and \begin{equation} z \end{equation}
\end{document}
"""


def edit(p, old, new, rel=MAIN, **more):
    return data(p, "Edit", {"file_path": str(p / rel), "old_string": old, "new_string": new}, **more)


def write_file(p, rel, content, **more):
    return data(p, "Write", {"file_path": str(p / rel), "content": content}, **more)


@pytest.fixture
def paper(p):
    write(p / MAIN, BODY)
    return p


def test_rule1_a_prose_edit_stops_once(paper):
    stops_once(edit(paper, "Widgets grew", "Gadgets grew"), hook_rules.PROSE)


@pytest.mark.parametrize("old, new", [
    ("\\emph{this}", "\\emph{that}"),
    ("\\section{Results}", "\\section{Findings}"),
    ("\\caption{Widgets by town}", "\\caption{Gadgets by town}"),
    ("\\footnote{Counted by hand.}", "\\footnote{Counted by eye.}"),
    ("\\title{An Invented Study}", "\\title{A Made-up Study}"),
    ("First point", "Second point"),                                   # \item's following text
    ("{the register}", "{the index}"),                                 # \href's second argument
    ("\\text{too}", "\\text{also}"),
    ("\\mbox{one}", "\\mbox{two}"),
])
def test_rule1_the_text_commands_carry_prose(paper, old, new):
    assert decide(edit(paper, old, new)) == ("deny", hook_rules.PROSE)


@pytest.mark.parametrize("old, new, other", [
    ("% a comment", "% another comment", None),
    ("\\citep{smith2019}", "\\citep{roe2001}", "copy"),                # rule 4 stops for the new key
    ("\\nObs{}", "\\nTreated{}", None),                                # a number macro
    ("[h]", "[htbp]", None),                                           # a float placement
    ("\\begin{figure}", "\\begin{table}", None),
    ("\\vspace{2em}", "\\vspace{1em}", None),
    ("\\newcommand{\\nObs}{1{,}204}", "\\newcommand{\\nObs}{1{,}205}\n\\newcommand{\\words}{some more words}", None),
    ("fig:a", "fig:b", None),
    ("\\text{word}$", "\\text{other}$", None),                         # text inside math
    ("https://example.org/a", "https://example.org/b", None),          # \href's link
    ("\\item[a)]", "\\item[b)]", None),                                # an optional argument
    ("\\[ y \\]", "\\[ y + w \\]", None),
    ("z \\end{equation}", "z + w \\end{equation}", None),
    ("grew in towns", "grew in 12 towns", "numbers"),                  # a number is no word; rule 2 stops
])
def test_rule1_near_misses(paper, old, new, other):
    """Nothing is said, or only the other rule that this change meets: never the prose reason, nor a rule's error."""
    expected = {None: None, "copy": ("deny", copy_reason("roe2001")),
                "numbers": ("deny", numbers_reason(("12", 6)))}[other]
    assert decide(edit(paper, old, new)) == expected


@pytest.mark.parametrize("code", [
    "\\url{https://example.org/a%20b}",
    "\\lstinline|some code|",
    "\\lstinline[language=R]{a %in% b}",
    "\\mintinline{r}{a %in% b}",
    "\\Sexpr{x %>% mean}",
    "\\code{a %in% b}",
    "\\verb|a%b|",
])
def test_rule1_inline_code_and_links_are_read_literally(paper, code):
    """What these commands hold is code or a link, never prose, and a % in it starts no comment."""
    assert decide(edit(paper, "See \\href", f"See {code} \\href")) is None


def test_rule1_a_percent_in_hrefs_link_starts_no_comment(paper):
    assert decide(edit(paper, "https://example.org/a", "https://example.org/a%23b")) is None
    assert decide(edit(paper, "https://example.org/a}{the register}", "https://example.org/a%23b}{the index}")) == \
        ("deny", hook_rules.PROSE)


def test_rule1_only_the_papers_files_count(paper):
    write(paper / "paper" / "old" / "draft.tex", BODY)                 # under paper/, but no glob matches it
    write(paper / "notes" / "draft.tex", BODY)
    for rel in ("paper/old/draft.tex", "notes/draft.tex"):
        assert decide(edit(paper, "Widgets grew", "Gadgets grew", rel=rel)) is None


def test_rule1_a_new_section_file_stops(paper):
    assert decide(write_file(paper, "paper/sections/intro.tex", "Some new words.\n")) == ("deny", hook_rules.PROSE)


def test_rule1_a_write_with_the_same_prose_passes(paper):
    assert decide(write_file(paper, MAIN, BODY.replace("% a comment", "% changed"))) is None


def test_rule1_multiedit_applies_its_edits_in_order(paper):
    edits = [{"old_string": "% a comment", "new_string": "% one"}, {"old_string": "% one", "new_string": "% two"}]
    d = data(paper, "MultiEdit", {"file_path": str(paper / MAIN), "edits": edits})
    assert decide(d) is None
    edits.append({"old_string": "Widgets grew", "new_string": "Gadgets grew"})
    assert decide(d) == ("deny", hook_rules.PROSE)


def test_an_edit_the_tool_would_refuse_is_left_alone(paper):
    assert decide(edit(paper, "not in the file", "Gadgets")) is None
    assert decide(edit(paper, "Widgets", "Gadgets")) is None           # twice, without replace_all
    d = edit(paper, "Widgets", "Gadgets")
    d["tool_input"]["replace_all"] = True
    assert decide(d) == ("deny", hook_rules.PROSE)


def test_a_file_with_windows_line_ends_is_read_as_claude_sees_it(paper):
    """Claude reads a file's lines without their \\r, so a multi-line old_string has \\n alone."""
    (paper / MAIN).write_bytes(BODY.replace("\n", "\r\n").encode("utf-8"))
    d = edit(paper, "\\section{Results}\nWidgets grew", "\\section{Results}\nGadgets grew")
    assert decide(d) == ("deny", hook_rules.PROSE)


def test_a_file_that_isnt_utf8_is_left_alone(paper):
    (paper / MAIN).write_bytes(BODY.encode("utf-8").replace(b"Widgets grew", b"Widg\xe9ts grew"))
    assert decide(edit(paper, "towns", "cities")) is None


def test_a_broken_research_yml_is_said_once(p):
    (p / ".claude" / "research.yml").write_text("paper_dir: paper\n")
    kind, text = decide(data(p, "Edit", {"file_path": str(p / "paper" / "main.tex"), "old_string": "Widgets",
                                         "new_string": "Gadgets"}))
    assert kind == "note" and text.startswith("research-kit: the reminders couldn't run (") and "research.yml" in text
    assert decide(data(p, "Edit", {"file_path": str(p / "paper" / "main.tex"), "old_string": "Widgets",
                                   "new_string": "Gizmos"})) is None


# -- rule 2: typed numbers ---------------------------------------------------------------------------------------------

def numbers_reason(*found):
    return hook_rules.NUMBERS.format(found="; ".join(f"{token}, line {line}" for token, line in found))


def test_rule2_a_typed_number_stops_once(paper):
    d = edit(paper, "grew in towns", "grew in 12 towns")
    assert decide(d) == ("deny", numbers_reason(("12", 6)))
    assert decide(d) is None
    assert decide({**d, "agent_id": "agent-2"}) == ("deny", numbers_reason(("12", 6)))


def test_rule2_every_new_number_is_listed(paper):
    d = edit(paper, "grew in towns", "grew in 12; 0.5; 7 towns")
    assert decide(d) == ("deny", numbers_reason(("12", 6), ("0.5", 6), ("7", 6)))


def test_rule2_a_number_already_there_is_new_only_when_it_comes_more_often(paper):
    write(paper / MAIN, BODY.replace("We find", "We find 7 or"))
    assert decide(edit(paper, "grew in towns", "grew in 7 towns")) == ("deny", numbers_reason(("7", 6)))


@pytest.mark.parametrize("old, new, expected", [
    ("\\newcommand{\\nObs}{1{,}204}", "\\newcommand{\\nObs}{1{,}305}", None),         # the macro's value
    ("We find \\nObs{} widgets.", "We find \\nObs{} widgets.\n\\newcommand{\\nTowns}{38}", None),   # inside the macro
    ("as Table~\\ref{tab:a} shows.% a comment", "as Table~\\ref{tab:a} shows, in 38 towns. %num-ok",
     ("deny", hook_rules.PROSE)),                                                     # rule 1 stops for the words
])
def test_rule2_near_misses(paper, old, new, expected):
    assert decide(edit(paper, old, new)) == expected


def test_rule2_a_line_that_only_moved_is_no_new_number(paper):
    write(paper / MAIN, BODY.replace("We find", "In 38 towns.\nWe find"))
    text = (paper / MAIN).read_text()
    moved = text.replace("In 38 towns.\n", "").replace("\\end{document}", "In 38 towns.\n\\end{document}")
    assert decide(write_file(paper, MAIN, moved)) == ("deny", hook_rules.PROSE)      # the words moved, so rule 1 stops


def test_rules1_and_2_say_nothing_on_text_the_number_check_cant_scan(paper):
    """A half-made edit (here a brace left open) is read by the commit gate later, not by the reminders."""
    assert decide(edit(paper, "grew in towns", "grew in {12 other towns")) is None
    write(paper / MAIN, BODY.replace("Counted by hand.}", "Counted by hand."))           # the file before, broken
    assert decide(edit(paper, "Counted by hand.", "Counted by eye in 12 towns.}")) is None        # and after, mended


def test_rule1_skips_what_iffalse_hides(paper):
    write(paper / MAIN, BODY.replace("\\end{document}", "\\iffalse\nOld words \\ifx\\a\\b more \\fi here.\n"
                                     "\\else\nShown words.\n\\fi\n\\end{document}"))
    assert decide(edit(paper, "Old words", "Older words")) is None
    assert decide(edit(paper, "more \\fi here", "more \\fi there")) is None             # past a nested \\fi
    assert decide(edit(paper, "Shown words", "Other words")) == ("deny", hook_rules.PROSE)


@pytest.mark.parametrize("old, new, before", [
    ("{figures/plot_a.pdf}", "{figures/plot_b.pdf}", "\\includegraphics[width=\\linewidth]\n{figures/plot_a.pdf}\n"),
    ("{lcc}", "{lccc}", "\\begin{tabular}\n{lcc}\nA & B & C\n\\end{tabular}\n"),
    ("[htbp]", "[h]", "\\begin{figure}\n[htbp]\n\\centering\n\\end{figure}\n"),
])
def test_rule1_an_argument_on_the_line_below_its_command_is_no_prose(paper, old, new, before):
    """After an optional argument with no brace group yet, or after \\begin of an environment that takes arguments, a
    group on the next line continues the command."""
    write(paper / MAIN, BODY.replace("\\vspace{2em}\n", "\\vspace{2em}\n" + before))
    assert decide(edit(paper, old, new)) is None


def test_rule1_a_group_on_the_line_after_a_command_is_prose(paper):
    """{\\small ...} on its own line is text, not an argument of the command on the line above."""
    write(paper / MAIN, BODY.replace("\\vspace{2em}\n", "\\vspace{2em}\n\\noindent\n{\\small Notes: by hand.}\n"))
    assert decide(edit(paper, "Notes: by hand.", "Notes: by eye.")) == ("deny", hook_rules.PROSE)


# -- rule 3: a new code file -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rel", ["analysis/clean.py", "analysis/clean.R", "analysis/clean.r",
                                 "analysis/new_folder/deeper/run.py"])        # a folder that doesn't exist yet
def test_rule3_a_new_code_file_stops_once(p, rel):
    stops_once(write_file(p, rel, "x = 1\n"), hook_rules.CODE)


@pytest.mark.parametrize("rel", ["tests/test_clean.py", "analysis/test_clean.R", "archive/old.py", "notes/sketch.py",
                                 "paper/code/listing.py", "analysis/clean.txt", "analysis/clean.Rmd"])
def test_rule3_near_misses(p, rel):
    assert decide(write_file(p, rel, "x = 1\n")) is None


def test_rule3_a_write_or_edit_of_an_existing_file_passes(p):
    write(p / "analysis" / "clean.py", "x = 1\n")
    assert decide(write_file(p, "analysis/clean.py", "x = 2\n")) is None
    assert decide(edit(p, "x = 1", "x = 2", rel="analysis/clean.py")) is None


# -- rule 9: the code rules (code rules spec §7.1) ---------------------------------------------------------------------

TOWNS_R = "# Reads the towns.\ntowns <- read_towns()\n"


@pytest.fixture
def towns(p):
    write(p / "analysis" / "clean.R", TOWNS_R)
    write(p / "analysis" / "clean.py", "# Reads the towns.\ntowns = read_towns()\n")
    return p


def code_reason(*lines):
    import code_rules
    found = "\n".join(f"- line {n}: {code_rules.label(kind)}: {text}" for n, kind, text in lines)
    return hook_rules.CODE_RULES.format(found=found)


HISTORY = "\"Previously\" belongs in the commit message, not in a comment"
COMMENTED = "delete it, since git keeps the old version, or write it as a sentence"


def test_rule9_each_code_rule_stops_once_per_session(towns):
    d = edit(towns, "towns <- read_towns()", "towns <- read_towns()\n# Previously the mean.", rel="analysis/clean.R")
    assert decide(d) == ("deny", code_reason((3, "history", HISTORY)))
    assert decide(d) is None
    later = edit(towns, "towns <- read_towns()", "towns <- read_towns()\n# Previously the median.\n# print(towns)",
                 rel="analysis/clean.R")
    assert decide(later) == ("deny", code_reason((4, "commented", COMMENTED)))       # only the rule not shown yet
    assert decide(later) is None
    assert json.loads(marks_file().read_text()) == ["code:commented", "code:history"]
    assert decide({**d, "agent_id": "agent-2"})[0] == "deny"


def test_rule9_a_multiedit_counts_its_edits_together(towns):
    d = data(towns, "MultiEdit", {"file_path": str(towns / "analysis" / "clean.R"), "edits": [
        {"old_string": "# Reads the towns.", "new_string": "# Reads the towns (approved)."},
        {"old_string": "towns <- read_towns()", "new_string": "towns_new <- read_towns()"}]})
    kind, reason = decide(d)
    assert kind == "deny" and "- line 1: comment history: \"approved\"" in reason
    assert "- line 2: version suffix: towns_new:" in reason


def test_rule9_the_reason_names_the_lines_and_ends_with_the_escapes(towns):
    d = edit(towns, "towns = read_towns()", 'towns = read_towns()\nq = towns.dt.to_period("Q")\ndata_final = 1',
             rel="analysis/clean.py")
    kind, reason = decide(d)
    assert kind == "deny" and "- line 3: settings word: 'Q' sets a unit of time" in reason
    assert "- line 4: version suffix: data_final:" in reason
    assert reason.endswith("If it is a real exception, end the line with `# allowed: <reason>` (`# literal: "
                           "<reason>` for a settings word) and make the change again.")


def test_rule9_a_new_files_write_joins_the_new_code_file_reminder(p):
    d = write_file(p, "analysis/clean.py", "import os\n")
    import code_rules
    assert decide(d) == ("deny", hook_rules.CODE + "\n" + code_reason((1, "description", code_rules.SCRIPT_FIX)))


def test_rule9_an_edit_that_leaves_the_file_unparsable_passes(towns):
    d = edit(towns, "towns = read_towns()", "towns = read_towns(\n# Previously the mean.", rel="analysis/clean.py")
    assert decide(d) is None


@pytest.mark.parametrize("new", ["towns <- read_towns()\nfit <- function(d) {\n  # Previously the mean.",
                                 'towns <- read_towns()\nlabel <- "the towns\n# Previously the mean.',
                                 "towns <- read_towns()\nx <- c(1, 2))\n# Previously the mean.",
                                 "towns <- read_towns()\ny <- f(`odd name\n# Previously the mean."])
def test_rule9_an_r_edit_with_open_brackets_or_an_unclosed_string_passes(towns, new):
    assert decide(edit(towns, "towns <- read_towns()", new, rel="analysis/clean.R")) is None


@pytest.mark.parametrize("rel", ["tests/test_clean.py", "archive/old.R", "paper/code/listing.py", "notes/sketch.py",
                                 "renv/local.R", ".venv/lib/site.py", "analysis/plan.md"])
def test_rule9_files_outside_the_checks_scope_pass(p, rel):
    write(p / rel, "x = 1\n")
    assert decide(edit(p, "x = 1", "x = 1\n# Previously 2026-11-30.", rel=rel)) is None


def test_rule9_old_lines_escapes_and_the_projects_lists_pass(towns):
    write(towns / "analysis" / "old.R", "# Reads.\n# Previously the mean.\nx <- 1\n")
    assert decide(edit(towns, "x <- 1", "x <- 2", rel="analysis/old.R")) is None
    assert decide(edit(towns, "towns <- read_towns()", "towns <- read_towns()\n# print(towns)  # allowed: to see it",
                       rel="analysis/clean.R")) is None
    cfg = towns / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text() + "code:\n  fixed_names: [score_final]\n")
    assert decide(edit(towns, "towns <- read_towns()", "towns <- read_towns()\nscore_final <- 1",
                       rel="analysis/clean.R")) is None


def test_rule9_a_new_quick_question_with_its_header_is_not_stopped_by_the_code_rules(p):
    head = "# Question: What share closed?\n# Design: compare the counties.\n# Date: 2026-12-20\n# Commit: 1a2b3c4\n"
    assert decide(write_file(p, "analysis/explore/first.R", head + "x <- 1\n")) == ("deny", hook_rules.CODE)
    for rel in ("analysis/explore/closed.R", "analysis/explore/closed.py"):
        assert decide(write_file(p, rel, head + "x = 1\n")) is None
    kind, reason = decide(write_file(p, "analysis/R/dates.R", "# Date: 2026-11-30 (approved)\nx <- 1\n"))
    assert kind == "deny" and '- line 1: comment history: "2026-11-30"' in reason


KIT_FILE = "# The paper's tables as plain data, written by research-kit.\n"
TOPRULE = ("\\toprule in a string: build a plain table and its layout, and let write_plain_table() write the LaTeX "
           "(/kit:tables)")


def set_library(p, *entries):
    cfg = p / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text() + f"library: [{', '.join(entries)}]\n")


@pytest.mark.parametrize("rel,old,new,kits", [
    ("analysis/clean.R", "towns <- read_towns()", 'towns <- read_towns()\ntop <- "\\\\toprule"', "plain_tables.R"),
    ("analysis/clean.py", "towns = read_towns()", 'towns = read_towns()\ntop = "\\\\toprule"', "plain_tables.py")])
def test_rule9_table_latex_stops_once_when_the_library_has_the_kits_file(towns, rel, old, new, kits):
    d = edit(towns, old, new, rel=rel)
    assert decide(d) is None                                                  # no library
    set_library(towns, "analysis/lib")
    assert decide(d) is None                                                  # a library folder that is missing
    write(towns / "analysis" / "lib" / "helpers.R", "# Helpers.\n")
    assert decide(d) is None                                                  # the kit's file isn't there
    other = {"plain_tables.R": "plain_tables.py", "plain_tables.py": "plain_tables.R"}[kits]
    write(towns / "analysis" / "lib" / other, KIT_FILE)
    assert decide(d) is None                                                  # only the other language's is
    write(towns / "analysis" / "lib" / kits, KIT_FILE)
    assert decide(d) == ("deny", code_reason((3, "markup", TOPRULE)))
    assert "end the line with `# allowed: <reason>`" in code_reason((3, "markup", TOPRULE))
    assert decide(d) is None                                                  # once per session
    again = edit(towns, old, new.replace("toprule", "hline"), rel=rel)
    assert decide(again) is None
    assert json.loads(marks_file().read_text()) == ["code:markup"]
    assert decide({**d, "session_id": "s-2"})[0] == "deny"


def test_rule9_an_old_table_function_and_the_kits_own_file_pass(towns):
    set_library(towns, "analysis/lib")
    write(towns / "analysis" / "lib" / "plain_tables.R", KIT_FILE + "GAP <- 1\n")
    draw = '# Draws the towns.\ndraw <- function(rows) {\n  c("\\\\toprule", rows)\n}\n# Counts.\ncount <- function(d) {\n' \
           "  nrow(d)\n}\n"
    write(towns / "analysis" / "draw.R", draw)
    assert decide(edit(towns, "rows)\n}", 'rows, "\\\\bottomrule")\n}', rel="analysis/draw.R")) is None
    kind, reason = decide(edit(towns, "  nrow(d)", '  c("\\\\hline", nrow(d))', rel="analysis/draw.R"))
    assert kind == "deny" and "- line 7: table LaTeX: \\hline in a string" in reason
    moved = edit(towns, "towns <- read_towns()", draw.split("# Counts.")[0].split("\n", 1)[1], rel="analysis/clean.R",
                 session="s-2")
    assert "- line 3: table LaTeX" in said(moved) and decide(moved) is None       # one file at a time: one stop
    d = edit(towns, "GAP <- 1", 'GAP <- "\\\\addlinespace"', rel="analysis/lib/plain_tables.R", session="s-3")
    assert "table LaTeX" not in said(d)


@pytest.mark.parametrize("rel,text", [
    ("analysis/draw.R", '# Draws the towns.\ndraw <- function(rows) {\n  c("\\\\begin{tabular}{lc}", rows)\n}\n'),
    ("analysis/draw.py", '# Draws the towns.\ndef draw(rows):\n    # The lines.\n'
                         '    return ["\\\\begin{tabular}{lc}", *rows]\n')])
def test_rule9_an_old_table_function_renamed_and_edited_in_one_write_passes(towns, rel, text):
    """As the commit check decides: what the change took out of the file and what it put in are one function."""
    set_library(towns, "analysis/lib")
    for name in ("plain_tables.R", "plain_tables.py"):
        write(towns / "analysis" / "lib" / name, KIT_FILE)
    write(towns / rel, text)
    renamed = text.replace("draw", "draw_towns").replace("{lc}", "{lr}")
    assert "table LaTeX" not in said(write_file(towns, rel, renamed))
    both = text + renamed.split("\n", 1)[1]
    assert "table LaTeX: \\begin{tabular}" in said(write_file(towns, rel, both, session="s-2"))     # a copy is new
    assert "version suffix: draw_v2" in said(write_file(towns, rel, text.replace("draw", "draw_v2"), session="s-3"))
    quiet = text.replace("\\\\begin{tabular}{lc}", "Town")
    write(towns / rel, quiet)
    assert "table LaTeX" in said(write_file(towns, rel, renamed, session="s-4"))              # it had none before


# -- rule 4: a citation without a stored copy --------------------------------------------------------------------------

def cite(p, new="smith2019,new2020", **more):
    return edit(p, "\\citep{smith2019}", f"\\citep{{{new}}}", **more)


def copy_reason(*keys):
    return hook_rules.COPY.format(key=", ".join(keys))


def index_row(p, **fields):
    from source_library import dump, new_row
    write(p / "notes" / "lit" / "sources.csv", dump([new_row(**fields)]))


def test_rule4_a_new_key_without_a_copy_stops_once(p):
    stops_once(cite(p), copy_reason("new2020"))


def test_rule4_stops_once_per_key(p):
    assert decide(cite(p)) == ("deny", copy_reason("new2020"))
    write(p / "paper" / "main.tex", (p / "paper" / "main.tex").read_text().replace("{smith2019}", "{smith2019,new2020}"))
    assert decide(edit(p, "\\citet{roe2001}", "\\citet{roe2001,new2020,other2021}")) == \
        ("deny", copy_reason("other2021"))


def test_rule4_a_new_bib_entry_without_a_copy_stops(p):
    d = edit(p, "@misc{act1998,", "@misc{new2020, title = {An Invented Report}}\n@misc{act1998,", rel="paper/refs.bib")
    stops_once(d, copy_reason("new2020"))


def test_rule4_a_key_already_cited_passes(p):
    assert decide(edit(p, "\\citet{roe2001}", "\\citet{roe2001,smith2019}")) is None


def test_rule4_a_key_with_a_stored_copy_passes(p):
    index_row(p, file="pdfs/new2020.pdf", key="new2020", origin="user", sha256="ab" * 32)    # another computer's
    assert decide(cite(p)) is None
    (p / "notes" / "lit" / "sources.csv").unlink()
    write(p / "notes" / "lit" / "pdfs" / "other2021.pdf", "%PDF-1.4\n")                      # named for its key
    assert decide(cite(p, "smith2019,other2021")) is None


def test_rule4_a_key_with_a_reason_recorded_passes(p):
    from sources_kit import run
    assert run(p, "none", "act1998", "--why", "the invented act was never printed") == 0
    assert decide(cite(p, "smith2019,act1998")) is None


def test_rule4_a_key_only_in_this_computers_record_passes(p):
    write(p / "notes" / "lit" / "sources" / ".record.jsonl",
          json.dumps({"file": "pdfs/new2020.pdf", "key": "new2020", "sha256": "cd" * 32, "private": True}) + "\n")
    assert decide(cite(p)) is None


def test_rule4_a_library_that_cant_be_read_gives_a_note_once(p):
    import shutil
    shutil.rmtree(p / "notes" / "lit")
    kind, text = decide(cite(p))
    assert kind == "note" and text.startswith("research-kit: the citation reminder couldn't run (") and \
        "notes/lit" in text
    assert decide(cite(p, "smith2019,other2021")) is None


def test_rule4_a_broken_index_gives_a_note_and_is_read_only_for_a_new_key(p):
    write(p / "notes" / "lit" / "sources.csv", "damaged\nfile\n")
    assert decide(edit(p, "\\citet{roe2001}", "\\citet{roe2001,smith2019}")) is None
    kind, text = decide(cite(p))
    assert kind == "note" and "citation reminder couldn't run" in text and "sources.csv" in text
    assert (p / "notes" / "lit" / "sources.csv").read_text() == "damaged\nfile\n"


def test_rule4_reads_the_library_without_writing_to_it(p):
    before = sorted(f.relative_to(p).as_posix() for f in p.rglob("*"))
    decide(cite(p))
    assert sorted(f.relative_to(p).as_posix() for f in p.rglob("*")) == before


def test_rule4_never_hashes_the_library_in_a_git_project(tmp_path, monkeypatch):
    """In a git project the record lives in the git folder; reading it, the index and pdfs/ must hash nothing."""
    import source_library

    def no_hashing(self, path):
        raise AssertionError(f"hashed {path}")
    monkeypatch.setattr(source_library.Library, "sha_of", no_hashing)
    monkeypatch.setattr(source_library, "sha256", lambda path: no_hashing(None, path))
    g = project(tmp_path, repo=True)
    write(g / "notes" / "lit" / "pdfs" / "other2021.pdf", "%PDF-1.4\n")
    assert decide(cite(g)) == ("deny", copy_reason("new2020"))
    assert decide(cite(g, "smith2019,other2021")) is None


def test_rule4_a_bib_outside_the_paper_is_not_read(p):
    write(p / "slides" / "refs.bib", BIB_ONE)
    assert decide(edit(p, "@misc{one,", "@misc{new2020}\n@misc{one,", rel="slides/refs.bib")) is None


BIB_ONE = "@misc{one, title = {One}}\n"


# -- rule 6: a download by command -------------------------------------------------------------------------------------

PDF = b"%PDF-1.4\n% an invented document\n"


def bash(p, command, cwd=None, **more):
    d = data(p, "Bash", {"command": command, "description": "Download a file"}, cwd=cwd, **more)
    return {**d, "hook_event_name": "PostToolUse", "tool_response": {"stdout": "", "stderr": "", "interrupted": False}}


def downloaded(*paths):
    return " ".join(hook_rules.DOWNLOAD.format(path=Path(f).resolve()) for f in paths)


def noted(d):
    return decide(d, "PostToolUse")


def put_file(path, content=PDF):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_rule6_a_download_is_noted_once_per_file(p):
    f = put_file(p / "f")
    d = bash(p, "curl -sLo f https://example.org/x")                 # bundled, and no extension: its bytes tell
    assert noted(d) == ("note", downloaded(f))
    assert noted(d) is None
    assert noted({**d, "agent_id": "agent-2"}) == ("note", downloaded(f))
    g = put_file(p / "g.pdf")
    assert noted(bash(p, "curl -sLo f https://example.org/x && curl -o g.pdf https://example.org/y")) == \
        ("note", downloaded(g))


@pytest.mark.parametrize("command, rel", [
    ("curl -o out/report.pdf https://example.org/r", "out/report.pdf"),
    ("curl --output r.pdf https://example.org/r", "r.pdf"),
    ("curl --output=r.pdf https://example.org/r", "r.pdf"),
    ("curl -sLor.pdf https://example.org/r", "r.pdf"),
    ("curl -OJ https://example.org/files/annual-report.pdf?download=1", "annual-report.pdf"),
    ("curl --remote-name https://example.org/files/Annual%20Report.pdf", "Annual%20Report.pdf"),
    ("curl --output-dir dl -O https://example.org/a.pdf", "dl/a.pdf"),
    ("curl --output-dir=dl -o b.pdf https://example.org/b", "dl/b.pdf"),
    ("curl -L https://example.org/page > page.html", "page.html"),
    ("curl -L https://example.org/page >> page.html 2>err.log", "page.html"),
    ("curl -LO https://arxiv.org/pdf/2301.01234", "2301.01234"),
    ("wget -P dl https://example.org/docs/w.pdf", "dl/w.pdf"),
    ("wget --directory-prefix=dl https://example.org/docs/w.pdf", "dl/w.pdf"),
    ("wget -nv -P dl https://example.org/docs/w.pdf", "dl/w.pdf"),
    ("wget -O x.pdf https://example.org/x", "x.pdf"),
    ("wget -qO x.pdf https://example.org/x", "x.pdf"),
    ("wget --output-document=x.pdf https://example.org/x", "x.pdf"),
    ("wget https://example.org/docs/plain.pdf", "plain.pdf"),
    ("wget https://example.org/get?id=7", "get?id=7"),
    ("cd sub && curl -O https://example.org/s.pdf", "sub/s.pdf"),
    ("FOO=1 timeout 60 curl -o t.pdf https://example.org/t", "t.pdf"),
    ("curl -L \\\n  -o b.pdf https://example.org/b", "b.pdf"),                   # a line continued
    ("curl -O \\\n  https://example.org/c.pdf", "c.pdf"),
    ("timeout -s KILL 60 curl -o t.pdf https://example.org/t", "t.pdf"),
    ("timeout -k 5 --signal=KILL 60 curl -o t.pdf https://example.org/t", "t.pdf"),
    ("env -i curl -o e.pdf https://example.org/e", "e.pdf"),
    ("env -u HOME FOO=1 curl -o e.pdf https://example.org/e", "e.pdf"),
    ("curl -sL https://example.org/x | tee x.pdf > /dev/null", "x.pdf"),
    ("curl -BO https://example.org/files/b.pdf", "b.pdf"),                        # curl's -B takes no value
])
def test_rule6_each_form_is_noted(p, command, rel):
    content = b"<!DOCTYPE html><html><body>An invented page</body></html>" if rel.endswith(".html") else PDF
    f = put_file(p / rel, content)
    assert noted(bash(p, command)) == ("note", downloaded(f))


def test_rule6_a_download_outside_the_project_is_noted(p, tmp_path):
    f = put_file(tmp_path / "elsewhere" / "x.pdf")
    assert noted(bash(p, f"curl -o {f} https://example.org/x")) == ("note", downloaded(f))


def test_rule6_finds_the_file_when_the_input_cwd_is_already_the_cds_folder(p):
    """The shell keeps a cd, so the folder the hook is given may be the one the command moved to."""
    s = put_file(p / "sub" / "s.pdf")
    assert noted(bash(p, "cd sub && curl -O https://example.org/s.pdf", cwd=p / "sub")) == ("note", downloaded(s))


def test_rule6_a_cd_in_parentheses_moves_only_what_they_hold(p):
    s, t = put_file(p / "sub" / "s.pdf"), put_file(p / "t.pdf")
    assert noted(bash(p, "(cd sub && curl -O https://example.org/s.pdf); curl -O https://example.org/t.pdf")) == \
        ("note", downloaded(s, t))


def test_rule6_a_cd_in_parentheses_ends_with_them(p):
    """Only a1/t.pdf exists: a cd inside the parentheses that outlived them would look for t.pdf in a1/b/."""
    t = put_file(p / "a1" / "t.pdf")
    assert noted(bash(p, "cd a1 && (cd b && curl -O https://example.org/s.pdf) && curl -O https://example.org/t.pdf")) \
        == ("note", downloaded(t))


def test_rule6_a_download_into_notes_lit_after_a_cd_is_not_noted_for_an_older_file_of_the_name(p):
    put_file(p / "b.pdf")                                   # an older file of the same name in the project's folder
    put_file(p / "notes" / "lit" / "b.pdf")
    for cwd in (p, p / "notes" / "lit"):                    # before the cd, or already moved by it
        assert noted(bash(p, "cd notes/lit && curl -O https://example.org/b.pdf", cwd=cwd)) is None


def test_rule6_an_absolute_cd_looks_only_there(p, tmp_path):
    put_file(p / "a.pdf")                                   # older, in the folder the hook is given
    dl = tmp_path / "dl"
    a = put_file(dl / "a.pdf")
    assert noted(bash(p, f"cd {dl} && curl -o a.pdf https://example.org/a")) == ("note", downloaded(a))


def test_rule6_several_files_in_one_command(p):
    a, b = put_file(p / "a.pdf"), put_file(p / "b.pdf")
    assert noted(bash(p, "curl -o a.pdf https://example.org/a -o b.pdf https://example.org/b")) == \
        ("note", downloaded(a, b))


@pytest.mark.parametrize("command, rel, content", [
    ("curl -o notes/lit/sources/x.pdf https://example.org/x", "notes/lit/sources/x.pdf", PDF),   # stored already
    ("curl -o data.csv https://example.org/data.csv", "data.csv", b"town,widgets\na,1\n"),
    ("curl -o gone.pdf https://example.org/x", "", PDF),                                         # no file
    ("curl -o - https://example.org/x.pdf", "", PDF),
    ("wget -qO- https://example.org/x.pdf | head", "", PDF),
    ("echo curl -o e.pdf https://example.org/x", "e.pdf", PDF),
    ("curl -o gone.csv https://example.org/x; echo hi | tee t.pdf", "t.pdf", PDF),              # tee fed by echo
    ("curl 'unterminated -o u.pdf", "u.pdf", PDF),                                               # can't be parsed
    ("ls -l", "", PDF),
])
def test_rule6_near_misses(p, command, rel, content):
    if rel:
        put_file(p / rel, content)
    assert noted(bash(p, command)) is None


def test_rule6_runs_only_after_a_shell_command(p):
    put_file(p / "f.pdf")
    assert decide(data(p, "Edit", {"file_path": str(p / "notes.md"), "old_string": "curl -o f.pdf",
                                   "new_string": "x"})) is None


# -- rule 8: table or figure code --------------------------------------------------------------------------------------

R_CODE = "towns <- read_towns()\nsummary(towns)\n"


@pytest.fixture
def code(p):
    for rel in ("analysis/clean.R", "analysis/make_tables.R", "analysis/figures/widgets.py", "analysis/fig_main.R",
                "analysis/plots-by-town.R", "paper/tables/t1.tex", "tests/test_tables.py", "archive/old_figures.R",
                "analysis/notable_towns.R", "analysis/tablespoon.R", "analysis/Figures/widgets.py",
                "analysis/Make_Tables.R", "analysis/clean.r", "analysis/clean.py", "analysis/report.qmd",
                "analysis/report.Rmd", "analysis/report.tex", "analysis/plan.md", "analysis/log.txt"):
        write(p / rel, R_CODE)
    return p


def test_rule8_a_layout_files_edit_stops_once(code):
    stops_once(edit(code, "summary(towns)", "summary(towns, 2)", rel="analysis/make_tables.R"), hook_rules.LAYOUT)


@pytest.mark.parametrize("rel", ["analysis/figures/widgets.py", "analysis/fig_main.R", "analysis/plots-by-town.R",
                                 "paper/tables/t1.tex", "analysis/Figures/widgets.py", "analysis/Make_Tables.R"])
def test_rule8_a_path_that_names_tables_figures_or_plots_stops(code, rel):
    assert decide(edit(code, "summary(towns)", "summary(towns, 2)", rel=rel)) == ("deny", hook_rules.LAYOUT)


def test_rule8_the_kits_own_writers_match_the_pattern():
    assert all(hook_rules.LAYOUT_PATH.search(f"plugins/kit/scripts/{name}") for name in ("tex_tables.py", "tex_tables.R"))


@pytest.mark.parametrize("line", ["p <- ggplot(towns, aes(x, y))", "import matplotlib.pyplot as plt",
                                  "plt.savefig(out)", "\\begin{tabular}{lc}", "\\begin{longtable}{lc}",
                                  "tex_table(est, out)", "towns <- plain_table(cells, columns, rows)",
                                  "write_plain_table(towns, path, style)"])
def test_rule8_drawing_text_added_to_code_stops(code, line):
    assert decide(edit(code, "summary(towns)", f"summary(towns)\n{line}", rel="analysis/clean.R")) == \
        ("deny", hook_rules.LAYOUT)


@pytest.mark.parametrize("rel", ["analysis/clean.r", "analysis/clean.py", "analysis/report.qmd", "analysis/report.Rmd",
                                 "analysis/report.tex"])
def test_rule8_drawing_text_counts_in_code_and_latex_files(code, rel):
    assert decide(edit(code, "summary(towns)", "summary(towns)\nggplot(towns)", rel=rel)) == ("deny", hook_rules.LAYOUT)


@pytest.mark.parametrize("rel", ["analysis/plan.md", "analysis/log.txt"])
def test_rule8_drawing_text_in_other_files_is_no_drawing(code, rel):
    """A note or a log that names ggplot( or plt. draws nothing."""
    assert decide(edit(code, "summary(towns)", "summary(towns)\nThen plt.savefig and ggplot(towns).", rel=rel)) is None


@pytest.mark.parametrize("rel, old, new", [
    ("analysis/clean.R", "summary(towns)", "summary(towns, digits = 2)"),       # neither the path nor the text
    ("analysis/notable_towns.R", "summary(towns)", "summary(towns, 2)"),
    ("analysis/tablespoon.R", "summary(towns)", "summary(towns, 2)"),
    ("tests/test_tables.py", "summary(towns)", "summary(towns)\nggplot(towns)"),
    ("archive/old_figures.R", "summary(towns)", "summary(towns)\nggplot(towns)"),
])
def test_rule8_near_misses(code, rel, old, new):
    assert decide(edit(code, old, new, rel=rel)) is None


def test_rule8_drawing_text_that_was_there_already_passes(code):
    write(code / "analysis" / "clean.R", R_CODE + "p <- ggplot(towns)\n")
    assert decide(edit(code, "summary(towns)", "summary(towns, 2)", rel="analysis/clean.R")) is None


# -- several rules on one action (§3.2) --------------------------------------------------------------------------------

def test_several_rules_give_one_stop_with_every_reason_in_rule_order(code):
    d = write_file(code, "analysis/make_figures.py", "# Draws the figures.\nimport matplotlib.pyplot as plt\n")
    assert decide(d) == ("deny", hook_rules.CODE + "\n" + hook_rules.LAYOUT)
    assert decide(d) is None
    assert json.loads(marks_file().read_text()) == ["code", "layout"]


def test_a_paper_edit_can_meet_four_rules(paper):
    d = edit(paper, "grew in towns \\citep{smith2019}",
             "grew in 12 cities \\citep{smith2019,new2020}\n\\begin{tabular}{lc}\\end{tabular}")
    assert decide(d) == ("deny", "\n".join([hook_rules.PROSE, numbers_reason(("12", 6)), copy_reason("new2020"),
                                            hook_rules.LAYOUT]))


def test_the_setting_reminder_stops_once_per_session_and_names_the_settings(p):
    params = "# Parameters (research-kit).\n\n# Loan window (D-012).\nloan_days: 21\n"
    write(p / "analysis" / "params.yml", params)
    new = "# Rows of the first table.\nrows: 'size'\n"
    rel = "analysis/params.yml"
    assert decide(write_file(p, rel, params + new)) is None                 # no decisions file, no check
    write(p / "state" / "DECISIONS.md", "# Decisions\n")
    assert decide(edit(p, "# Loan window (D-012).", "# The loan window (D-012).", rel)) is None
    assert decide(write_file(p, rel, params + new.replace("table.", "table (proposed)."))) is None
    assert decide(write_file(p, rel, params + "# Loans.\nloans: 'data/loans.csv'\n")) is None
    stops_once(write_file(p, rel, params + new), "before the full stop: rows.")
    assert decide(edit(p, "loan_days: 21", "loan_days: 35", rel)) is None   # shown once already this session
