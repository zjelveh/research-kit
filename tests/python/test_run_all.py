"""The run-all rules (run-all rules spec): the starting run-all `new` writes, and the code map's checks of a
project's run-all (the input check first, the numbers scripts last)."""
import shutil
import subprocess
import sys

import pytest

import lint_code
from scaffold import TEMPLATES, cmd_new, write_run_all
from test_numbers_standalone import FROM_PY, FROM_R, project, py_script, r_script, tex_of

R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
MAKE_R, MAKE_PY = "analysis/numbers/make_numbers.R", "analysis/numbers/make_numbers.py"


# --- the starting run-all ---------------------------------------------------------------------------------------------
def test_new_writes_the_run_all_in_the_first_language(tmp_path):
    p = cmd_new("demo", tmp_path, ["r"])
    text = (p / "analysis" / "run_all.R").read_text()
    assert text.startswith("# research-kit: the run-all script")
    assert f'run("{MAKE_R}")' in text and MAKE_PY not in text
    assert 'if (file.exists("analysis/check_inputs.R")) {\n  run("analysis/check_inputs.R")\n}' in text
    tracked = subprocess.run(["git", "-C", str(p), "ls-files", "analysis/run_all.R"], capture_output=True, text=True)
    assert tracked.stdout.strip() == "analysis/run_all.R"
    assert not (p / "analysis" / "run_all.py").exists()


def test_a_two_language_run_all_runs_both_numbers_scripts_r_first(tmp_path):
    (tmp_path / "analysis").mkdir()
    write_run_all(tmp_path, ["python", "r"])
    text = (tmp_path / "analysis" / "run_all.py").read_text()
    assert text.index(f'run("{MAKE_R}")') < text.index(f'run("{MAKE_PY}")')
    assert text.rstrip().endswith(f'run("{MAKE_PY}")')


@pytest.mark.parametrize("name", ["run_all.R", "run_all.py"])
def test_the_templates_pass_the_code_gate(tmp_path, name):
    (tmp_path / "analysis").mkdir()
    write_run_all(tmp_path, ["r", "python"] if name.endswith(".R") else ["python", "r"])
    rel = f"analysis/{name}"
    assert lint_code.lint_text(rel, (tmp_path / rel).read_text(), "pipeline", None, {}, {}, {}) == []
    assert "{{" not in (TEMPLATES / "run_all" / name).read_text().replace("{{NUMBERS}}", "")


# --- running it -------------------------------------------------------------------------------------------------------
def _run_all(p, lang, cwd=None):
    script = "analysis/run_all.R" if lang == "r" else "analysis/run_all.py"
    cmd = ["Rscript", script] if lang == "r" else [sys.executable, script]
    if cwd is not None:
        cmd[1] = "run_all.R" if lang == "r" else "run_all.py"
    return subprocess.run(cmd, cwd=cwd or p, capture_output=True, text=True, timeout=180)


def _with_steps(p, lang, steps):
    rel = "analysis/run_all.R" if lang == "r" else "analysis/run_all.py"
    text = (p / rel).read_text()
    if lang == "r":
        text = text.replace("  # each driver, in order, as a path from the project root\n",
                            "".join(f'  "{s}",\n' for s in steps)[:-2] + "\n")
    else:
        text = text.replace("    # each driver, in order, as a path from the project root\n",
                            "".join(f'    "{s}",\n' for s in steps))
    (p / rel).write_text(text)


@R
def test_an_r_run_all_runs_its_steps_then_the_numbers_and_stops_at_a_failure(tmp_path):
    p = project(tmp_path, "[r]", r=r_script('list(name = "rA", value = 1.5, format = "%.1f", src = s)'))
    write_run_all(p, ["r"])
    (p / "analysis" / "step.R").write_text('writeLines("made", "analysis/made.txt")  # literal: test output\n')
    _with_steps(p, "r", ["analysis/step.R"])
    out = _run_all(p, "r")
    assert out.returncode == 0, out.stderr
    assert (p / "analysis" / "made.txt").is_file()
    assert FROM_R in tex_of(p).read_text() and "\\newcommand{\\rA}{1.5}" in tex_of(p).read_text()
    tex_of(p).unlink()
    (p / "analysis" / "fail.R").write_text("quit(status = 3)\n")
    text = (p / "analysis" / "run_all.R").read_text().replace('"analysis/step.R"', '"analysis/fail.R"')
    (p / "analysis" / "run_all.R").write_text(text)
    out = _run_all(p, "r")
    assert out.returncode != 0 and "run_all: analysis/fail.R failed (exit 3)" in out.stderr
    assert not tex_of(p).exists()                                   # the numbers never ran
    out = _run_all(p, "r", cwd=p / "analysis")
    assert out.returncode != 0 and "run this from the project root" in out.stderr


@R
def test_a_python_run_all_runs_both_numbers_scripts_and_stops_at_a_failure(tmp_path):
    p = project(tmp_path, "[python, r]", r=r_script('list(name = "rA", value = 1.5, format = "%.1f", src = s)'),
                py=py_script('dict(name="pyA", value=2.5, format="%.1f", src=s)'))
    write_run_all(p, ["python", "r"])
    out = _run_all(p, "python")
    assert out.returncode == 0, out.stderr
    tex = tex_of(p).read_text()
    assert tex.index(FROM_R) < tex.index(FROM_PY) and "\\newcommand{\\pyA}{2.5}" in tex
    tex_of(p).unlink()
    (p / "analysis" / "fail.py").write_text("import sys\nsys.exit(4)\n")
    _with_steps(p, "python", ["analysis/fail.py"])
    out = _run_all(p, "python")
    assert out.returncode != 0 and "run_all: analysis/fail.py failed (exit 4)" in out.stderr
    assert not tex_of(p).exists()
    out = _run_all(p, "python", cwd=p / "analysis")
    assert out.returncode != 0 and "run this from the project root" in out.stderr


# --- the rules the map checks -----------------------------------------------------------------------------------------
import pipeline  # noqa: E402

EMIT_R, EMIT_PY = "analysis/numbers/numbers_emit.R", "analysis/numbers/numbers_emit.py"


def rules(tmp_path, files, langs=("r",), run_all=None, inputs=False, emitters=True):
    """The rules' lines for a project made of these code files (path -> text)."""
    files = dict(files)
    for lang, make, emit in (("r", MAKE_R, EMIT_R), ("python", MAKE_PY, EMIT_PY)):
        if lang in langs:
            files.setdefault(make, "# numbers\n")
            if emitters:
                files.setdefault(emit, "# research-kit emitter\n")
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    cfg = {"languages": list(langs), "paper_dir": "paper", **({"run_all": run_all} if run_all else {})}
    texts = {rel: files[rel] for rel in pipeline.code_files(sorted(files), cfg)}    # as the map picks them
    starts = pipeline.run_alls(cfg, sorted(texts), [])
    if starts is None:
        return None
    return pipeline.run_all_rules(tmp_path, cfg, texts, starts, [], inputs)


def r_run_all(*lines):
    return "\n".join(lines) + "\n"


def test_a_project_declaring_inputs_needs_the_check_first(tmp_path):
    code = {"analysis/a.R": "", "analysis/check_inputs.R": ""}
    assert rules(tmp_path, code | {"analysis/run_all.R": r_run_all('run("analysis/a.R")', f'run("{MAKE_R}")')},
                 inputs=True) == ["no run-all runs the input check (check_inputs.R or .py) first; analysis/inputs.yml "
                                  "declares the project's inputs"]
    late = r_run_all('run("analysis/a.R")', 'run("analysis/check_inputs.R")', f'run("{MAKE_R}")')
    assert rules(tmp_path, code | {"analysis/run_all.R": late}, inputs=True) == [
        "analysis/run_all.R:1 runs analysis/a.R before the input check"]
    assert rules(tmp_path, code | {"analysis/run_all.R": late}, inputs=False) == []     # no inputs.yml: no check needed


def test_setup_and_messages_are_not_steps(tmp_path):
    run_all = r_run_all('source("analysis/params.R")  # the kit\'s reader', 'source("analysis/paths.R")',
                        'if (FALSE) stop("usage: Rscript analysis/run_all.R <cores>")',
                        'run("analysis/check_inputs.R")', 'run("analysis/a.R")', f'run("{MAKE_R}")',
                        'cat("next: run analysis/a.R again\\n")')
    code = {"analysis/run_all.R": run_all, "analysis/params.R": "", "analysis/paths.R": "", "analysis/a.R": "",
            "analysis/check_inputs.R": ""}
    assert rules(tmp_path, code, inputs=True) == []


def test_the_numbers_scripts_come_last_and_need_the_projects_emitter(tmp_path):
    code = {"analysis/a.R": "", "analysis/b.py": "", "tests/test_a.py": "", "analysis/check_inputs.py": ""}
    assert rules(tmp_path, code | {"analysis/run_all.R": r_run_all('run("analysis/a.R")')}) == [
        f"no run-all runs {MAKE_R}"]
    after = r_run_all(f'run("{MAKE_R}")', 'run("analysis/a.R")')
    assert rules(tmp_path, code | {"analysis/run_all.R": after}) == [f"analysis/run_all.R:2 runs analysis/a.R after {MAKE_R}"]
    fine = r_run_all('run("analysis/a.R")', f'run("{MAKE_R}")', f'run("{MAKE_PY}")', 'run("tests/test_a.py")',
                     'run("analysis/check_inputs.py")', 'run("analysis/b.py")  # run-all-ok: a report, not a result')
    assert rules(tmp_path, code | {"analysis/run_all.R": fine}, langs=("r", "python")) == []
    assert rules(tmp_path / "x", code | {"analysis/run_all.R": fine}, langs=("r", "python"), emitters=False) == [
        f"{MAKE_R} can't run on its own: no {EMIT_R} (scaffold.py add-numbers)",
        f"{MAKE_PY} can't run on its own: no {EMIT_PY} (scaffold.py add-numbers)"]


def test_several_run_alls_are_one_sequence(tmp_path):
    code = {"build/data.R": r_run_all('run("analysis/a.R")', f'run("{MAKE_R}")'),
            "build/paper.R": r_run_all('run("analysis/b.R")'), "analysis/a.R": "", "analysis/b.R": ""}
    assert rules(tmp_path, code, run_all=["build/data.R", "build/paper.R"]) == [
        f"build/paper.R:1 runs analysis/b.R after {MAKE_R}"]


def test_each_step_is_reported_at_its_own_line_in_a_long_list(tmp_path):
    names = [f"analysis/s{i}.R" for i in range(35)]
    run_all = r_run_all("steps <- c(", *[f'  "{n}",' for n in names], ")", 'run("analysis/check_inputs.R")',
                        "for (s in steps) run(s)", f'run("{MAKE_R}")')
    code = {"analysis/run_all.R": run_all, "analysis/check_inputs.R": ""} | {n: "" for n in names}
    assert rules(tmp_path, code, inputs=True) == ["analysis/run_all.R:2 runs analysis/s0.R before the input check"]


def test_paths_resolve_from_the_run_alls_folder(tmp_path):
    shell = "\n".join([
        "cd \"$PAPER\"",
        "run_one py data_prep/check_inputs.py",
        "for s in x.py ../../model/m.py; do",
        "  run_one py \"$s\"",
        "done",
        "pool_run fit_a fit_b                     # bare names are not seen",
        'echo "----- numbers (analysis/numbers/make_numbers.py, uv) -----"',
        "run_one uv analysis/numbers/make_numbers.py",
        "run_one py tests/checks/lint_numbers.py",
    ]) + "\n"
    code = {"analysis/paper/run.sh": shell, "analysis/paper/data_prep/check_inputs.py": "",
            "analysis/paper/x.py": "", "other/x.py": "", "model/m.py": "", "analysis/paper/fit_a.py": "",
            "analysis/paper/tests/checks/lint_numbers.py": ""}
    assert rules(tmp_path, code, langs=("python",), run_all=["analysis/paper/run.sh"], inputs=True) == []
    wrong = shell.replace("run_one py data_prep/check_inputs.py\n", "") + "run_one py data_prep/check_inputs.py\n"
    assert rules(tmp_path, code | {"analysis/paper/run.sh": wrong}, langs=("python",),
                 run_all=["analysis/paper/run.sh"], inputs=True) == [
        "analysis/paper/run.sh:2 runs analysis/paper/x.py before the input check"]


def test_a_makefile_or_an_extensionless_run_all_is_not_checked(tmp_path):
    make = {"Makefile": f"all:\n\tRscript analysis/a.R\n\tRscript {MAKE_R}\n", "analysis/a.R": ""}
    assert rules(tmp_path, make, run_all=["Makefile"], inputs=True) == []
    script = {"run_pipeline": f"#!/bin/bash\nRscript analysis/a.R\n", "analysis/a.R": ""}
    assert rules(tmp_path / "x", script, run_all=["run_pipeline"], inputs=True) == []


def test_shell_paths_after_a_variable_or_a_command_substitution(tmp_path):
    shell = "\n".join([
        'ROOT="$(git rev-parse --show-toplevel)"',
        'python "$(dirname "$0")/check_inputs.py"',
        'python "${ROOT}/analysis/a.py"',
        'python "$DIR/b.py"',
        f'uv run python "$ROOT/{MAKE_PY}"',
    ]) + "\n"
    code = {"analysis/run.sh": shell, "analysis/check_inputs.py": "", "analysis/a.py": "", "analysis/b.py": "",
            "other/b.py": ""}
    assert rules(tmp_path, code, langs=("python",), run_all=["analysis/run.sh"], inputs=True) == []
    late = shell.replace('python "$DIR/b.py"\n', "") + 'python "$DIR/b.py"\n'
    assert rules(tmp_path, code | {"analysis/run.sh": late}, langs=("python",), run_all=["analysis/run.sh"],
                 inputs=True) == [f"analysis/run.sh:5 runs analysis/b.py after {MAKE_PY}"]      # the nearer b.py


def test_windows_paths_and_one_step_after_both_numbers_scripts(tmp_path):
    run_all = r_run_all('run("analysis\\\\check_inputs.R")', f'run("{MAKE_R}")', f'run("{MAKE_PY}")',
                        'run("analysis/a.R")')
    code = {"analysis/run_all.R": run_all, "analysis/check_inputs.R": "", "analysis/a.R": ""}
    assert rules(tmp_path, code, langs=("r", "python"), inputs=True) == [
        f"analysis/run_all.R:4 runs analysis/a.R after {MAKE_R}"]


# --- the map ----------------------------------------------------------------------------------------------------------
def test_a_new_project_meets_the_rules_and_its_run_all_adds_no_function_outside_the_library(tmp_path):
    import code_map
    p = cmd_new("demo", tmp_path, ["r"])
    m = code_map.build(p)
    assert m["pipeline"]["run_all_rules"] == [] and m["outside"] == {}
    report = code_map.report(m)
    assert "## The run-all rules (/kit:code: the input check first, the numbers scripts last)\nmet" in report
    assert "run-all rule" not in code_map.summary(m)[0]


def test_a_language_added_later_is_named_until_the_run_all_runs_its_numbers(tmp_path):
    import code_map
    from scaffold import cmd_add_language
    p = cmd_new("demo", tmp_path, ["r"])
    before = (p / "analysis" / "run_all.R").read_text()
    cmd_add_language("python", p)
    assert (p / "analysis" / "run_all.R").read_text() == before and not (p / "analysis" / "run_all.py").exists()
    m = code_map.build(p)
    assert m["pipeline"]["run_all_rules"] == [f"no run-all runs {MAKE_PY}"]
    assert "1 run-all rule broken" in code_map.summary(m)[0]
    assert f"\nno run-all runs {MAKE_PY}" in code_map.report(m)


def test_a_new_project_that_declares_an_input_still_meets_the_rules(tmp_path):
    import code_map
    import inputs
    p = cmd_new("demo", tmp_path, ["r"])
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("\n# Every case, made upstream (test)\nraw_cases: 'data/raw.csv'\n")
    with open(p / ".gitignore", "a") as fh:
        fh.write("data/\n")
    (p / "data").mkdir()
    (p / "data" / "raw.csv").write_text("id\n1\n")
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "an input"], check=True)
    inputs.add(p, "raw_cases", "upstream/build.py", "every case", "restricted: case-level records")
    assert (p / "analysis" / "check_inputs.R").is_file()
    assert code_map.build(p)["pipeline"]["run_all_rules"] == []
