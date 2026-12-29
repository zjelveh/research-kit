"""kit cleanup.py's checks that read code and run none of it (cleanup spec §3.1 to §3.3): list, layout and same; and the
list of a file's statements, which rerun counts (§3.4)."""
import os
import shutil
import subprocess
import sys

import pytest

import cleanup
import cleanup_read as reader
import code_format
from build_fixture import CONFIG, git, minimal_project, write

R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
PARAMS = "# Parameters (research-kit).\n\n# Smallest group the tables report.\nmin_group_size: 20\n"
RATES = "# Rates per group.\nmake_rates <- function(d, digits = 2) {\n    d$rate <- round(d$events/d$n, digits)\n    d\n}\n"
TABLE = 'source("code/lib/rates.R")\nx<-make_rates(read.csv("data/groups.csv"))\nif(nrow(x)>3)print(x)\n'
COUNT = '"""Counts the events."""\ntotal=0\nprint( total )\n'
RUN_ALL = 'for (f in c("code/table.R", "code/count.py")) run(f)\n'


@pytest.fixture
def project(tmp_path):
    config = CONFIG.replace("languages: [r]", "languages: [r, python]") + "library: [code/lib]\n"
    p = minimal_project(tmp_path, config)
    for rel, text in {"analysis/params.yml": PARAMS, "analysis/explore/params.yml": "# Parameters (research-kit).\n",
                      "code/lib/rates.R": RATES, "code/table.R": TABLE, "code/count.py": COUNT,
                      "code/run_all.R": RUN_ALL, "code/old/other.R": "y<-2\n", "air.toml": code_format.TOOLS["r"].text,
                      "ruff.toml": code_format.TOOLS["python"].text}.items():
        write(p / rel, text)
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def run(capsys, *args):
    code = cleanup.main([str(a) for a in args])
    said = capsys.readouterr()
    return code, said.out + said.err


def one(rel, old, new):
    return reader.compare([(rel, old.encode(), new.encode())])[0]


# -- the same code -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("old, new", [
    ('"""Old."""\nx = 1\n', '"""New help."""\nx = 1  # a count\n'),
    ("x = u'a'\n", 'x = "a"\n'),
    ("def f(a,b):\n  '''Doc.'''\n  del (a, b)\n", "def f(a, b):\n    del a, b\n"),
    ("def f():\n    '''Doc.'''\n", "def f():\n    pass\n"),
    ("x = (1 +\n     2)\n", "x = 1 + 2\n"),
    ("x = 1\n'''\nx = x + 3\n'''\nif x:\n    '''old'''\n", "x = 1\nif x:\n    pass\n"),
])
def test_python_layout_and_comments_are_set_aside(old, new):
    assert one("a.py", old, new).status == "same"


@pytest.mark.parametrize("old, new, line", [
    ("x = 1\ny = 2\n", "x = 1\ny = 3\n", 2),
    ("x = f(a, b)\n", "x = f(b, a)\n", 1),
    ("def f(a, b=1):\n    return a\n", "def f(a, b=2):\n    return a\n", 1),
    ("if a:\n    b()\nc()\n", "if a:\n    b()\n    c()\n", 3),
    ("x = 'a'\n", "x = 'A'\n", 1),
    ("#!/usr/bin/env python3\nx = 1\n", "x = 1\n", 1),
])
def test_a_change_in_python_code_is_found(old, new, line):
    c = one("a.py", old, new)
    assert (c.status, c.old_line) == ("differs", line)


@R
def test_r_layout_and_comments_are_set_aside_and_a_change_is_found():
    same = [
        ("x=1\n", "x <- 1 # one\n"),
        ("if (a) b else c\n", "if (a) {\n  b\n} else {\n  c\n}\n"),
        ("for (i in 1:3) print(i)\n", "for (i in 1:3) {\n  print(i)\n}\n"),
        ("f <- function(x) x + 1\n", "f <- function(x) {\n  x + 1\n}\n"),
        ("x <- 'a'\n", 'x <- "a"\n'),
    ]
    differs = [
        ("x <- 1\n", "x <- 2\n"),
        ("d[, mean(x)]\n", "d[, {\n  mean(x)\n}]\n"),
        ("f(a = 1, b = 2)\n", "f(b = 2, a = 1)\n"),
        ("f <- function(x, k = 1) x\n", "f <- function(x, k = 2) x\n"),
        ("e$x <- NULL\n", "e$x <- NA\n"),
        ("if (a) NULL else 1\n", "if (a) 1\n"),
        ("if (a) NULL\n", "if (a) {}\n"),
        ("x <- a && b\n", "x <- a & b\n"),
        ("#' @export\nf <- function() 1\n", "f <- function() 1\n"),
        ("#!/usr/bin/env Rscript\nx <- 1\n", "x <- 1\n"),
    ]
    found = reader.compare([("a.R", a.encode(), b.encode()) for a, b in [*same, *differs]])
    assert [c.status for c in found] == ["same"] * len(same) + ["differs"] * len(differs)


def test_a_changed_docstring_that_the_code_uses_is_a_change():
    old = '"""Runs.\n\n--draws N  [default: 100]\n"""\nfrom docopt import docopt\nargs = docopt(__doc__)\n'
    c = one("a.py", old, old.replace("100", "10"))
    assert (c.status, c.old_line, c.old, c.new) == ("differs", 3, "--draws N  [default: 100]", "--draws N  [default: 10]")
    text = 'def f():\n    """Rates."""\n\ntitle = f.__doc__\n'
    assert one("a.py", text, text.replace("Rates", "Shares")).status == "differs"
    shown = '"""Runs."""\nimport argparse\nargparse.ArgumentParser(description=__doc__)\n'
    c = one("a.py", shown, shown.replace("Runs", "Makes"))
    assert (c.status, c.note) == ("same", "it prints its docstring (__doc__), which changed")


def test_the_packages_a_script_asks_for_are_code():
    old = "# /// script\n# dependencies = ['numpy==1.26']\n# ///\nx = 1\n"
    c = one("a.py", old, old.replace("1.26", "2.0"))
    assert (c.status, c.old_line, c.new) == ("differs", 2, "# dependencies = ['numpy==2.0']")
    assert one("a.py", old, old.replace("x = 1", "x = 1  # one")).status == "same"


@R
def test_namespace_tags_count_with_the_function_below_and_the_lines_that_continue_them():
    old = "#' Rates\n#' @export\nf <- function(x) x\n\n#' Shares\ng <- function(x) x\n"
    moved = "#' Rates\nf <- function(x) x\n\n#' Shares\n#' @export\ng <- function(x) x\n"
    assert one("a.R", old, moved).status == "differs"
    assert one("a.R", old, old.replace("#' Rates", "#' The rates").replace("(x) x\n\n", "(x) {\n  x\n}\n\n")).status == "same"
    old = "#' @importFrom stats\n#'   sd var\nNULL\n"
    assert one("a.R", old, old.replace("sd var", "var")).status == "differs"
    assert one("a.R", old, old.replace("stats\n#'   sd", "stats sd\n#'  ")).status == "same"


@pytest.mark.parametrize("old, new, said", [
    ("model:\n  cutoff: 20\n", "model:\n  cutoff: 2\n", "cutoff: 20\n    now: cutoff: 2\n"),
    (PARAMS + "\n# Weights.\nweights: {a: 1}\n", PARAMS + "\n# Weights.\nweights: {a: 2}\n", "weights: {a: 1}\n    now: weights: {a: 2}\n"),
    (PARAMS + "\n# A cut.\nCut: 1\n", PARAMS + "\n# A cut.\nCut: 2\n", "Cut: 1\n    now: Cut: 2\n"),
    ("model:\n  text: |\n    # one\n    two\n", "model:\n  text: |\n    # 1\n    two\n", "# one\n    now: # 1\n"),
    ("# (research-kit)\n# A.\na: 1\n# A.\na: 3\n", "# (research-kit)\n# A.\na: 2\n# A.\na: 3\n", "a: 1\n    now: a: 2\n"),
])
def test_same_compares_lines_of_a_parameter_file_the_kit_cannot_read(project, capsys, old, new, said):
    write(project / "analysis/params.yml", old)
    git(project, "commit", "-q", "-am", "their file")
    write(project / "analysis/params.yml", new)
    code, out = run(capsys, "same", "--project", project)
    assert code == 1 and said in out, out
    write(project / "analysis/params.yml", old + "# a comment\n")
    assert run(capsys, "same", "--project", project)[0] == 0


@R
def test_same_reports_each_changed_file(project, capsys):
    assert run(capsys, "same", "--project", project) == (0, "no R, Python or parameter file changed since HEAD\n")
    write(project / "code/lib/rates.R", RATES.replace("# Rates per group.", "# The rate in each group."))
    write(project / "code/count.py", COUNT.replace("total=0", "total = 0"))
    write(project / "analysis/params.yml", PARAMS.replace("Smallest", "The smallest"))
    write(project / "notes.md", "a note\n")
    code, out = run(capsys, "same", "--project", project)
    assert code == 0
    assert out == ("analysis/params.yml: the same values\ncode/count.py: the same code\ncode/lib/rates.R: the same code\n"
                   "also changed, and not compared: notes.md\n"
                   "the same code: 3 files compared, layout and comments aside\n")
    write(project / "code/lib/rates.R", RATES.replace("digits = 2", "digits = 3"))
    write(project / "analysis/params.yml", PARAMS.replace("20", "2"))
    code, out = run(capsys, "same", "--project", project)
    assert code == 1
    assert "  min_group_size: 20, now 2\n" in out
    assert "code/lib/rates.R: DIFFERS\n  old line 2: make_rates <- function(d, digits = 2) {\n" in out
    assert out.endswith("NOT the same code in every file\n")
    code, out = run(capsys, "same", "--project", project, "code/count.py")
    assert (code, out.splitlines()[0]) == (0, "code/count.py: the same code")


def test_same_compares_with_an_earlier_commit(project, capsys):
    git(project, "commit", "-q", "--allow-empty", "-m", "between")
    write(project / "code/count.py", COUNT.replace("total=0", "total = 0"))
    git(project, "commit", "-q", "-am", "layout")
    assert run(capsys, "same", "--project", project, "--base", "HEAD~2")[0] == 0
    code, out = run(capsys, "same", "--project", project, "--base", "nowhere")
    assert (code, out) == (2, "cleanup: ERROR: no commit nowhere\n")


def test_a_new_a_deleted_and_a_renamed_file_are_not_called_the_same(project, capsys):
    write(project / "code/new.py", "x = 1\n")
    (project / "code/table.R").unlink()
    git(project, "mv", "code/count.py", "code/counts.py")
    code, out = run(capsys, "same", "--project", project)
    assert code == 1
    assert "code/new.py: not compared: not in HEAD\n" in out
    assert "code/table.R: not compared: deleted\n" in out
    assert "code/counts.py: not compared: renamed from code/count.py, and code is loaded by its file's name\n" in out
    code, out = run(capsys, "same", "--project", project, "state/CURRENT_STATE.md")
    assert (code, "not compared: not R, Python or a parameter file" in out) == (1, True)


# -- the list ------------------------------------------------------------------------------------------------------------

def test_list_counts_only_the_code_the_paper_runs_by_step(project, capsys):
    write(project / "code/count.py", '"""Counts the events."""\nx = 1  # changed 2025-03-01\n')
    code, out = run(capsys, "list", "--project", project)
    assert code == 0
    assert out.startswith("the code the paper runs: 4 files, ")
    assert "code/old/other.R" not in out
    assert "comments: " in out and "comment history 1" in out
    assert "code/count.py  (uncommitted changes)" in out
    code, out = run(capsys, "list", "--project", project, "--files", "code/count.py")
    assert "comments: 1 finding\n  code/count.py:2: comment history: " in out
    code, out = run(capsys, "list", "--project", project, "--files", "code/old/other.R")
    assert (code, out) == (2, "cleanup: ERROR: not in the code the paper runs: code/old/other.R\n")


def test_list_says_when_no_run_all_names_the_scripts(project, capsys):
    git(project, "rm", "-q", "code/run_all.R")
    code, out = run(capsys, "list", "--project", project)
    assert (code, out.splitlines()[0]) == (0, cleanup.NO_RUN_ALL)


# -- the layout ------------------------------------------------------------------------------------------------------------

@R
def test_layout_formats_the_papers_code_in_one_commit(project, capsys):
    write(project / "code/table.R", TABLE + "x\n")                              # someone's uncommitted work
    write(project / "code/old/other.R", "y<-3\n")
    git(project, "add", "code/old/other.R")                                     # and their staged file
    code, out = run(capsys, "layout", "--project", project)
    assert code == 0, out
    assert "skipped, uncommitted changes: code/table.R\n" in out
    layout, blame = git(project, "log", "-2", "--reverse", "--format=%H").split()
    changed = git(project, "show", "--name-only", "--format=", layout).split()
    assert "code/lib/rates.R" in changed and "code/count.py" in changed
    assert not {"code/table.R", "code/old/other.R"} & set(changed)
    assert git(project, "show", "--name-only", "--format=", blame).split() == [cleanup.IGNORED_REVS]
    assert layout in (project / cleanup.IGNORED_REVS).read_text()
    assert (project / "code/count.py").read_text() == '"""Counts the events."""\n\ntotal = 0\nprint(total)\n'
    assert git(project, "diff", "--cached", "--name-only").split() == ["code/old/other.R"]
    assert (project / "code/table.R").read_text() == TABLE + "x\n"
    assert run(capsys, "layout", "--project", project)[1].endswith("layout: no file to format\n")


@R
def test_layout_puts_the_files_back_when_the_commit_is_refused(project, capsys):
    hook = write(project / ".git/hooks/pre-commit", "#!/bin/sh\necho refused here; exit 1\n")
    hook.chmod(0o755)
    code, out = run(capsys, "layout", "--project", project)
    assert (code, "refused here" in out) == (2, True)
    assert git(project, "status", "--porcelain") == ""
    assert (project / "code/count.py").read_text() == COUNT


@R
def test_layout_leaves_a_file_that_changes_while_it_runs(project, capsys, monkeypatch):
    compare = reader.compare

    def slow(pairs):
        write(project / "code/count.py", COUNT + "print(1)\n")
        return compare(pairs)
    monkeypatch.setattr(reader, "compare", slow)
    code, out = run(capsys, "layout", "--project", project)
    assert code == 1 and "skipped, changed while it was being formatted: code/count.py\n" in out
    assert (project / "code/count.py").read_text() == COUNT + "print(1)\n"


@R
def test_layout_leaves_what_a_link_leads_to(project, capsys, tmp_path):
    shared = write(tmp_path / "shared/count.py", COUNT)
    (project / "code/count.py").unlink()
    (project / "code/count.py").symlink_to(shared)
    git(project, "commit", "-q", "-am", "a link")
    code, out = run(capsys, "layout", "--project", project)
    assert "skipped, a link, or in a folder that is one: code/count.py\n" in out
    assert shared.read_text() == COUNT


@R
def test_layout_says_when_a_hook_changed_the_commit(project, capsys):
    hook = write(project / ".git/hooks/pre-commit", "#!/bin/sh\necho 'x = 99' > code/count.py; git add code/count.py\n")
    hook.chmod(0o755)
    code, out = run(capsys, "layout", "--project", project)
    assert code == 1 and "a commit hook changed code/count.py" in out


@R
def test_layout_leaves_an_edit_made_while_a_refused_commit_ran(project, capsys):
    hook = write(project / ".git/hooks/pre-commit", "#!/bin/sh\necho 'added = 1' >> code/count.py; exit 1\n")
    hook.chmod(0o755)
    code, out = run(capsys, "layout", "--project", project)
    assert code == 2 and "so left as it is now, in the new layout: code/count.py" in out
    assert (project / "code/count.py").read_text().endswith("added = 1\n")
    assert git(project, "status", "--porcelain").splitlines() == [" M code/count.py"]


@R
def test_layout_names_its_commit_when_the_second_one_is_refused(project, capsys):
    hook = write(project / ".git/hooks/pre-commit", f"#!/bin/sh\ngit diff --cached --quiet -- {cleanup.IGNORED_REVS}\n")
    hook.chmod(0o755)
    code, out = run(capsys, "layout", "--project", project)
    head = git(project, "rev-parse", "HEAD").strip()
    assert code == 2 and f"Add this line to {cleanup.IGNORED_REVS} and commit it: {head}\n" in out
    assert git(project, "status", "--porcelain") == ""


def test_layout_waits_for_a_branch_and_for_the_end_of_a_merge(project, capsys):
    git(project, "checkout", "-q", "--detach")
    code, out = run(capsys, "layout", "--project", project)
    assert code == 2 and "no branch is checked out" in out
    git(project, "checkout", "-q", "main")
    # With two commits to pick, git leaves only its list of the rest once the first conflict is committed by hand.
    for name, text in (("MERGE_HEAD", git(project, "rev-parse", "HEAD")), ("sequencer/todo", "pick 1\n")):
        write(project / ".git" / name, text)
        code, out = run(capsys, "layout", "--project", project)
        assert code == 2 and "a merge, rebase, cherry-pick or revert is under way" in out
        (project / ".git" / name).unlink()


def test_layout_needs_the_formatters_settings(project, capsys):
    git(project, "rm", "-q", "air.toml")
    git(project, "commit", "-q", "-m", "no settings")
    code, out = run(capsys, "layout", "--project", project)
    assert code == 2 and "the layout check is off for R" in out


@R
def test_layout_leaves_a_file_whose_code_would_change(project, capsys, monkeypatch):
    formatted = code_format.formatted
    monkeypatch.setattr(code_format, "formatted", lambda p, rel, text: "total = 1\nprint(total)\n"
                        if rel == "code/count.py" else formatted(p, rel, text))
    code, out = run(capsys, "layout", "--project", project)
    assert code == 1
    assert "left as it was, since formatting would change its code: code/count.py" in out
    assert (project / "code/count.py").read_text() == COUNT


# -- the statements ------------------------------------------------------------------------------------------------------------

def python_changes(old, new):
    gone, come, _ = reader.changed(*(reader.python_statements(t.encode()) for t in (old, new)))
    return [s.text for s in gone], [s.text for s in come]


def python_ran(tmp_path, text, call=""):
    """{a statement's first line: whether it ran} for a file run with the counter."""
    path, log, listed = write(tmp_path / "a.py", text), tmp_path / "log", tmp_path / "files"
    log.write_text("")
    listed.write_text(f"{path}\n")
    env = {**os.environ, "PYTHONPATH": str(reader.R_READER.with_name("cleanup_count")), "KIT_RAN_LOG": str(log),
           "KIT_RAN_FILES": str(listed)}
    subprocess.run([sys.executable, "-B", "-c", f"import runpy; m = runpy.run_path({str(path)!r}); {call}"], env=env,
                   check=True)
    hits = reader.Hits()
    for line in log.read_text().splitlines():
        kind, f, *rest = line.split("\t")
        if kind == "L":
            hits.lines.add((f, int(rest[0])))
        elif kind == "C":
            hits.calls.add((f, rest[0], int(rest[1])))
    return {s.text.split("\n")[0]: reader.ran(s, hits, str(path)) for s in reader.python_statements(text.encode())}


def r_statements(tmp_path, *texts, marked=False):
    files = [(f"{i}.R", write(tmp_path / f"{i}.R", t), tmp_path / f"m{i}.R" if marked else None)
             for i, t in enumerate(texts)]
    return list(reader.statements(files).values())


def test_a_statement_moved_out_of_a_branch_is_a_changed_one():
    old = "def f(t, strict):\n    if strict:\n        t = 1\n        t = t * 2\n    return t\n"
    new = "def f(t, strict):\n    if strict:\n        t = 1\n    t = t * 2\n    return t\n"
    assert python_changes(old, new) == (["t = t * 2"], ["t = t * 2"])
    old = "if a:\n    b()\nelse:\n    c()\n"
    assert python_changes(old, "if a:\n    b()\n    c()\n") == (["c()"], ["c()"])


@R
def test_a_statement_moved_out_of_a_branch_is_a_changed_one_in_r(tmp_path):
    a, b, c, d = r_statements(tmp_path, "if (a) {\n  b\n  c\n}\n", "if (a) {\n  b\n}\nc\n",
                              "if (a) {\n  b\n} else {\n  c\n}\n", "f({ a }, { b; c })\n")
    assert [[s.text for s in side] for side in reader.changed(a, b)[:2]] == [["c"], ["c"]]
    assert [s.text for s in reader.changed(a, c)[1]] == ["if ( a ) else", "c"]
    e = r_statements(tmp_path, "f({ a; b }, { c })\n")[0]
    assert [s.text for s in reader.changed(d, e)[1]] == ["f ( {2} , {1} )"]


def test_python_defaults_lambdas_and_clauses_are_statements_of_their_own():
    found = reader.python_statements(b"def f(a, cut=0.05, *, key=lambda v: v):\n    try:\n        g()\n"
                                     b"    except ValueError:\n        h()\n")
    assert [(s.kind, s.text) for s in found] == [
        ("function", "def f(a, cut=..., *, key=...):\n    pass"), ("default", "cut=0.05"),
        ("default", "key=lambda v: v"), ("lambda", "lambda v: v"), ("body", "Try"), ("body", "g()"),
        ("handlers", "except ValueError as None"), ("body", "h()")]


def test_a_statement_on_another_ones_line_cannot_be_counted(tmp_path):
    found = python_ran(tmp_path, "x = 0\nif x: z = 99\ndef f(): return 1\na = 1; b = 2\n")
    assert found == {"x = 0": True, "if x:": True, "z = 99": None, "def f():": False, "return 1": None, "a = 1": True,
                     "b = 2": None}


def test_a_line_shared_with_a_header_or_a_default_shows_nothing(tmp_path):
    found = python_ran(tmp_path, "rows = [2, 1]\nif len(rows) > 5: rows = sorted(rows,\n    reverse=1/0)\n"
                                 "if (rows and\n        not rows): x = 1\ndef f(a,\n      b=max(1, 2)): return a + b\n"
                                 "def g(a):\n    return max(a,\n               default=0)\n", "m['g']([1])")
    assert found["rows = sorted(rows, reverse=1 / 0)"] is None and found["x = 1"] is None
    assert found["return a + b"] is None and found["def f(a, b=...):"] is False
    assert found["return max(a, default=0)"] is True


def test_a_statement_moved_to_another_block_beside_its_header_is_a_changed_one(tmp_path):
    old = "if strict:\n    a()\n    b()\nif weighted:\n    c()\n"
    gone, come = python_changes(old, "if strict:\n    a()\nif weighted:\n    b()\n    c()\n")
    assert "b()" in gone and "b()" in come and "c()" not in come
    split = python_changes("if x:\n    a()\n    b()\n", "if x:\n    a()\nif y:\n    b()\n")
    assert split == (["b()"], ["if y:\n    pass", "b()"])
    two = "def f():\n    a()\n    b()\ndef g():\n    c()\n"
    gone, come = python_changes(two, "def f():\n    a()\ndef g():\n    b()\n    c()\n")
    assert "b()" in gone and "b()" in come and "c()" not in come


def test_the_statements_under_an_edited_line_are_not_changed_ones_but_are_given():
    old, new = "if n > 5:\n    a()\n    b()\n", "if n > smallest:\n    a()\n    b()\n"
    assert python_changes(old, new) == (["if n > 5:\n    pass"], ["if n > smallest:\n    pass"])
    under = reader.changed(*(reader.python_statements(t.encode()) for t in (old, new)))[2]
    assert [(s.text, t.text) for s, t in under] == [("a()", "a()"), ("b()", "b()")]


@R
def test_a_statement_moved_to_another_block_is_a_changed_one_in_r(tmp_path):
    a, b, c, d = r_statements(tmp_path, "if (x) {\n  a\n  b\n}\nif (y) {\n  c\n}\n",
                              "if (x) {\n  a\n}\nif (y) {\n  b\n  c\n}\n",
                              "f <- function(x) {\n  a\n  b\n}\ng <- function(x) {\n  c\n}\n",
                              "f <- function(x) {\n  a\n}\ng <- function(x) {\n  b\n  c\n}\n")
    for old, new in ((a, b), (c, d)):
        gone, come = ([s.text for s in side] for side in reader.changed(old, new)[:2])
        assert "b" in gone and "b" in come and "c" not in come


@R
def test_the_arms_of_a_switch_after_a_pipe_are_all_arms(tmp_path):
    texts = ["x |> switch(a = 1, b = 2)\n", "x %>% switch(a = 1, b = 2)\n", "x %>% switch(., a = 1, b = 2)\n",
             "x |> switch(EXPR = _, a = 1, b = 2)\n", "switch(x, a = 1, b = 2)\n"]
    for found in r_statements(tmp_path, *texts):
        assert [s.text for s in found if s.kind == "arm"] == ["1", "2"]


def test_equal_functions_in_two_files_are_counted_in_each(tmp_path):
    log, listed = tmp_path / "log", tmp_path / "files"
    files = [write(tmp_path / f"{n}.py", "def load():\n    return 1\n") for n in "ab"]
    listed.write_text("".join(f"{f}\n" for f in files))
    env = {**os.environ, "PYTHONPATH": str(reader.R_READER.with_name("cleanup_count")), "KIT_RAN_LOG": str(log),
           "KIT_RAN_FILES": str(listed)}
    subprocess.run([sys.executable, "-B", "-c", "import a, b; a.load(); b.load()"], env=env, cwd=tmp_path, check=True)
    assert {line for line in log.read_text().splitlines() if line.startswith("C") and "load" in line} == {
        f"C\t{f}\tload\t1" for f in files}


def test_names_a_python_file_uses_and_does_not_define():
    text = b"import math\nCUT = 2\ndef f(rows):\n    global SEEN\n    SEEN = 1\n    return [CUT for r in rows if np.nan], len(rows)\nprint(SEEN)\n"
    assert reader.undefined_names(text) == {"np": 6}
    assert reader.undefined_names(b"from a import *\nprint(np)\n") == {}


def test_a_declaration_runs_when_its_function_is_called():
    found = reader.python_statements(b"def f():\n    global x\n    y: int\n    pass\n")
    called = reader.Hits(calls={("a.py", "f", 1)})
    assert [reader.ran(s, called, "a.py") for s in found] == [True] * 4
    assert [reader.ran(s, reader.Hits(), "a.py") for s in found] == [False, False, False, True]


@R
def test_a_marked_r_file_gives_the_same_output_and_each_mark_shows_what_ran(tmp_path):
    text = ("flag <- function(d, cut = 0.05, type = c('a', 'b')) {\n  type <- match.arg(type)\n"
            "  if (d > cut) 'yes' else 'no'\n}\n\tk <- function(x) x; é <- 'ü'; print(k(é))\n"
            "print(flag(1)); print(flag(1, cut = 2))\nx <- tryCatch({\n  stop('a')\n}, error = function(e) 'caught')\n"
            "print(x)\nswitch('b', a = print(1), b = print(2))\nrepeat { break }\n"
            "f <- y ~ {x}\nprint(quote({ a; b }))\nwhile (FALSE) print(3)\n")
    found = r_statements(tmp_path, text, marked=True)[0]
    log = tmp_path / "log"
    log.write_text("")
    profile = reader.R_READER.with_name("cleanup_count") / "Rprofile.R"
    env = {**os.environ, "KIT_RAN_LOG": str(log), "R_PROFILE": str(profile)}
    plain, marked = (subprocess.run(["Rscript", str(tmp_path / f)], env=env, capture_output=True, text=True)
                     for f in ("0.R", "m0.R"))
    assert plain.returncode == 0 and marked.stdout == plain.stdout and marked.returncode == 0, marked.stderr
    marks = {int(line.split("\t")[1]) for line in log.read_text().splitlines()}
    missed = [s.text for s in found if s.seen and s.mark not in marks]
    assert missed == ["print ( 1 )", "print ( 3 )"]
    assert [s.text for s in found if not s.seen] == ["x", "a", "b"]
