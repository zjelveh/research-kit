"""Declared external inputs (declared inputs spec): the manifest, inputs.py, the project's check scripts, and the code
map and gate rules."""
import os
import shutil
import subprocess
import sys

import pytest
import yaml

import check_inputs
import code_map
import inputs
import lint_code
from build_fixture import CONFIG, git, minimal_project, write
from kitlib import KitError, PLUGIN_ROOT

R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
SHA = "0" * 64


def params_text(outside):
    return ("# Parameters (research-kit).\n\n# The cases file the upstream processing writes\n"
            "data_cases: 'data/cases.csv'\n# A file outside the project\n"
            f"data_outside: '{outside}'\n# The figure\nfig_path: 'out/fig.csv'\n")


RUN_ALL = 'import subprocess\nsubprocess.run(["python", "analysis/make_fig.py"])\n'
FIG = ('import pandas as pd\nfrom params import param_path\nd = pd.read_csv(param_path("data_cases"))\n'
       'd.to_csv(param_path("fig_path"))\n')


@pytest.fixture
def project(tmp_path):
    outside = tmp_path / "elsewhere" / "extract.csv"
    write(outside, "id\n1\n2\n")
    p = minimal_project(tmp_path, CONFIG.replace("languages: [r]", "languages: [python, r]"))
    write(p / "analysis" / "params.yml", params_text(outside))
    for name in ("params.py", "params.R"):
        shutil.copyfile(PLUGIN_ROOT / "templates" / "params" / name, p / "analysis" / name)
    write(p / "data" / "cases.csv", "id,x\n1,2\n")
    write(p / "run_all.py", RUN_ALL)
    write(p / "analysis" / "make_fig.py", FIG)
    write(p / "analysis" / "explore" / "2026-11-30-build-cases.py",
          "from params import param_path\nd.to_csv(param_path('data_cases'))\n")
    write(p / ".gitignore", "data/\nout/\n")
    git(p, "init", "-q", "-b", "main")
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", "init")
    return p


def add(p, param="data_cases", **kw):
    args = {"made_by": "upstream/build_cases.py", "why": "every case: the analysis data",
            "access": "restricted: case-level court records"} | kw
    return inputs.add(p, param, args["made_by"], args["why"], args["access"])


# --- inputs.py -------------------------------------------------------------------------------------------------------
def test_add_records_the_file_and_copies_the_checks(project, monkeypatch):
    monkeypatch.setattr(inputs, "today", lambda: "2026-11-30")
    entry, copied = add(project)
    assert entry == {"param": "data_cases", "made_by": "upstream/build_cases.py", "why": "every case: the analysis data",
                     "access": "restricted: case-level court records", "sha256": check_inputs.sha256(
                         project / "data/cases.csv"), "bytes": 9, "accepted": "2026-11-30"}
    assert copied == ["analysis/check_inputs.py", "analysis/check_inputs.R"]
    add(project, "data_outside", made_by="the agency's extract", why="it's ''quoted''", access="on request")
    text = (project / "analysis/inputs.yml").read_text()
    assert text.startswith(check_inputs.HEADER)
    assert ("- param: data_outside\n  made_by: 'the agency''s extract'\n  why: 'it''s ''''quoted'''''\n"
            "  access: 'on request'\n  sha256: ") in text
    assert [e["param"] for e in check_inputs.parse(text)] == ["data_cases", "data_outside"]
    assert yaml.safe_load(text)[1]["why"] == "it's ''quoted''"           # what YAML reads, the kit reads
    add(project, why="replaced")
    assert [e["why"] for e in inputs.load(project)[0]] == ["replaced", "it's ''quoted''"]


@pytest.mark.parametrize("param, kw, message", [
    ("nope", {}, "no parameter nope"),
    ("fig_path", {}, "isn't a file"),
    ("data_cases", {"why": "  "}, "--why is empty or the placeholder"),
    ("data_cases", {"access": "<how a replicator gets it>"}, "--access is empty or the placeholder"),
])
def test_add_refuses(project, param, kw, message):
    with pytest.raises(KitError, match=message):
        add(project, param, **kw)


def test_accept_named_and_changed_inputs(project, monkeypatch):
    monkeypatch.setattr(inputs, "today", lambda: "2026-11-01")
    add(project)
    add(project, "data_outside")
    write(project / "data/cases.csv", "id,x\n1,3\n")                   # same size, new contents
    assert inputs.check(project) == [f"data_cases: its contents differ from the version accepted on 2026-11-01 "
                                     f"({project / 'data/cases.csv'})"]
    monkeypatch.setattr(inputs, "today", lambda: "2026-11-30")
    assert inputs.accept(project, [], changed=True) == (["data_cases"], [])
    assert inputs.check(project) == []
    assert [e["accepted"] for e in inputs.load(project)[0]] == ["2026-11-30", "2026-11-01"]
    assert inputs.accept(project, ["data_outside"], changed=False) == (["data_outside"], [])
    (project / "data/cases.csv").unlink()
    with pytest.raises(KitError, match="is missing, so there is no new version to accept"):
        inputs.accept(project, ["data_cases"], changed=False)
    with pytest.raises(KitError, match="not in analysis/inputs.yml: other"):
        inputs.accept(project, ["other"], changed=False)


def test_the_cli(project, capsys):
    assert inputs.main(["add", "data_cases", "--made-by", "x", "--why", "y", "--access", "z", "--project",
                        str(project)]) == 0
    assert "Commit analysis/inputs.yml, analysis/check_inputs.py, analysis/check_inputs.R" in capsys.readouterr().out
    assert inputs.main(["check", "--project", str(project)]) == 0
    write(project / "data/cases.csv", "id\n")
    assert inputs.main(["check", "--project", str(project)]) == 1
    assert "data_cases: 3 bytes, but 9 were accepted" in capsys.readouterr().err
    assert inputs.main(["accept", "--project", str(project)]) == 2
    assert "name the inputs to accept, or give --changed" in capsys.readouterr().err


# --- the manifest's reader -------------------------------------------------------------------------------------------
def test_the_reader_takes_what_yaml_safe_dump_writes():
    entries = [{"param": "a_file", "made_by": "x: y #z", "why": "it's \"long\" — and has: colons", "access":
                "restricted: PII", "sha256": "a" * 64, "bytes": 5, "accepted": "2026-11-30"}]
    text = "# header\n" + yaml.safe_dump(entries, sort_keys=False, allow_unicode=True, width=1000)
    assert check_inputs.parse(text) == entries
    escaped = "- param: b\n  made_by: \"a \\\"q\\\" \\\\ b\"\n  why: w\n  access: a\n  sha256: " + "b" * 64 + \
        "\n  bytes: 1\n  accepted: '2026-01-01'\n"
    assert check_inputs.parse(escaped)[0]["made_by"] == 'a "q" \\ b'


@pytest.mark.parametrize("text, message", [
    ("- param: a\n  why: w\n", "lacks made_by, access, sha256, bytes, accepted"),
    ("  why: w\n", "not a manifest line"),
    ("- param: a\n  colour: red\n", "an unknown key colour"),
    (f"- param: a\n  made_by: m\n  why: w\n  access: a\n  sha256: {SHA}\n  bytes: x\n  accepted: '2026-01-01'\n",
     "a whole bytes count"),
    ("- param: a\n  made_by: 'unclosed\n", "unbalanced single quotes"),
])
def test_the_reader_refuses(text, message):
    with pytest.raises(check_inputs.InputsError, match=message):
        check_inputs.parse(text)


# --- the project's check scripts -------------------------------------------------------------------------------------
def run_check(p, lang, env=None):
    cmd = [sys.executable, "analysis/check_inputs.py"] if lang == "python" else ["Rscript", "analysis/check_inputs.R"]
    return subprocess.run(cmd, cwd=p, capture_output=True, text=True, env=os.environ | (env or {}), timeout=120)


@pytest.mark.parametrize("lang", ["python", pytest.param("r", marks=R)])
def test_the_project_check_names_each_problem(project, lang):
    add(project)
    add(project, "data_outside")
    out = run_check(project, lang)
    assert out.returncode == 0 and "inputs: 2 match analysis/inputs.yml" in out.stdout
    write(project / "data/cases.csv", "id,x\n1,3\n")                   # same size, new contents
    (project.parent / "elsewhere" / "extract.csv").unlink()
    out = run_check(project, lang)
    assert out.returncode == 1
    assert "data_cases: its contents differ from the version accepted on" in out.stderr
    assert "data_outside: missing (" in out.stderr
    write(project / "data/cases.csv", "id\n")
    assert "data_cases: 3 bytes, but 9 were accepted on" in run_check(project, lang).stderr


@R
def test_r_hashes_with_what_it_has_and_compares_sizes_alone_only_when_asked(project):
    add(project)
    write(project / "data/cases.csv", "id,x\n1,3\n")                   # same size, new contents
    out = run_check(project, "r", {"KIT_INPUTS_SHA256": "system"})
    assert out.returncode == 1 and "its contents differ" in out.stderr
    out = run_check(project, "r", {"KIT_INPUTS_SHA256": "neither"})
    assert out.returncode == 2 and "no way to compute SHA-256 here" in out.stderr
    out = subprocess.run(["Rscript", "analysis/check_inputs.R", "--sizes-only"], cwd=project, capture_output=True,
                         text=True, env=os.environ | {"KIT_INPUTS_SHA256": "neither"}, timeout=120)
    assert out.returncode == 0 and "only sizes were checked" in out.stderr and "inputs: 1 match" in out.stdout


# --- the code map and the gate ---------------------------------------------------------------------------------------
def test_a_declared_input_leaves_the_unmade_list_and_the_map_checks_it(project, capsys):
    code_map.main(["--project", str(project)])
    assert "data/cases.csv  read by analysis/make_fig.py:3" in capsys.readouterr().out
    add(project)
    code_map.main(["--project", str(project)])
    out = capsys.readouterr().out
    assert "data/cases.csv  read by" not in out and "inputs: 1 declared, 1 to check" in out.splitlines()[0]
    assert ("to check: analysis/explore/2026-11-30-build-cases.py:2: writes data_cases's file, a declared input, from "
            "explore or scratch code") in out                     # its maker is no explore script (input makers spec)
    write(project / "data/cases.csv", "id\n")
    code_map.main(["--project", str(project)])
    out = capsys.readouterr().out
    assert "inputs: 1 declared, 2 to check" in out.splitlines()[0]
    assert "to check: data_cases: 3 bytes, but 9 were accepted" in out


def test_a_pipeline_file_that_writes_a_declared_input_is_blocked(project, capsys):
    add(project)
    git(project, "add", "-f", "analysis/inputs.yml", "analysis/check_inputs.py", "analysis/check_inputs.R")
    git(project, "commit", "-q", "-m", "declare the cases file")
    write(project / "analysis" / "make_fig.py", FIG + 'd.to_csv(param_path("data_cases"))\n')
    git(project, "add", "analysis/make_fig.py")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 1
    assert ("analysis/make_fig.py:5: writes data_cases's file, a declared input (analysis/inputs.yml): the paper reads "
            "inputs, never makes them") in capsys.readouterr().out
    code_map.main(["--project", str(project)])
    assert "to check: analysis/make_fig.py:5 writes data_cases's file, a declared input" in capsys.readouterr().out


def test_reading_an_input_is_fine_and_the_checks_pass_the_gate(project, capsys):
    add(project)
    git(project, "add", "-f", "analysis/inputs.yml", "analysis/check_inputs.py", "analysis/check_inputs.R")
    write(project / "analysis" / "make_fig.py", FIG + "# a comment\n")
    git(project, "add", "analysis/make_fig.py")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 0, capsys.readouterr().out


def test_writes_are_matched_by_param_or_exact_path_and_the_maker_may_write(project):
    add(project)
    add(project, "data_outside", made_by="upstream/extract.py")
    entries = inputs.load(project)[0]
    params = {"data_cases": "data/cases.csv", "data_outside": str(project.parent / "elsewhere" / "extract.csv"),
              "fig_path": "out/fig.csv"}
    texts = {
        "analysis/via_variable.py": 'from params import param_path\nP = param_path("data_cases")\nd.to_csv(P)\n',
        "analysis/literal.py": 'd.to_csv("data/cases.csv")\n',
        "analysis/same_name_elsewhere.py": 'd.to_csv("out/cases.csv")\n',
        "analysis/outside.py": 'from params import param_path\nd.to_csv(param_path("data_outside"))\n',
        "upstream/build_cases.py": 'from params import param_path\nd.to_csv(param_path("data_cases"))\n',
        "analysis/reads_only.py": 'from params import param_path\nd = pd.read_csv(param_path("data_cases"))\n',
    }
    assert inputs.input_writes(project, texts, entries, params) == [
        ("analysis/literal.py", 1, "data_cases"), ("analysis/outside.py", 2, "data_outside"),
        ("analysis/via_variable.py", 3, "data_cases")]


def test_the_gate_judges_only_staged_files_unless_the_manifest_changes(project, capsys):
    add(project)
    write(project / "analysis" / "old_writer.py", 'from params import param_path\nd.to_csv(param_path("data_cases"))\n')
    git(project, "add", "-A")
    git(project, "add", "-f", "analysis/inputs.yml", "analysis/check_inputs.py", "analysis/check_inputs.R")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 1      # the manifest is staged: every file
    assert "analysis/old_writer.py:2: writes data_cases's file" in capsys.readouterr().out
    git(project, "commit", "-q", "--no-verify", "-m", "an old violation")
    write(project / "analysis" / "make_fig.py", FIG + "# unrelated\n")
    git(project, "add", "analysis/make_fig.py")
    assert lint_code.main(["--project", str(project), "--precommit"]) == 0      # old_writer.py isn't staged


def test_add_refuses_data_git_would_hold(project):
    write(project / "analysis" / "raw.csv", "a\n1\n")
    write(project / "analysis" / "params.yml", (project / "analysis" / "params.yml").read_text() +
          "# A raw file\nraw_file: 'analysis/raw.csv'\n")
    with pytest.raises(KitError, match="the project's .gitignore doesn't ignore analysis/raw.csv"):
        add(project, "raw_file")
    git(project, "add", "-f", "data/cases.csv")
    with pytest.raises(KitError, match="git tracks data/cases.csv; a result the repo holds is declared frozen"):
        add(project)


def test_accept_changed_skips_a_missing_file_and_the_check_reports_a_removed_param(project, capsys):
    add(project)
    add(project, "data_outside")
    write(project / "data/cases.csv", "id,x\n1,3\n")
    (project.parent / "elsewhere" / "extract.csv").unlink()
    done, skipped = inputs.accept(project, [], changed=True)
    assert done == ["data_cases"] and len(skipped) == 1 and skipped[0].startswith("data_outside: missing (")
    write(project / "analysis" / "params.yml", params_text("x").replace("data_outside: 'x'\n", ""))
    assert inputs.accept(project, [], changed=True) == ([], ["data_outside: no path parameter of that name "
                                                              "(no parameter data_outside in analysis/params.yml)"])
    out = run_check(project, "python")
    assert out.returncode == 1 and "data_outside: no path parameter of that name" in out.stderr


def test_only_a_write_whose_target_is_the_input_counts(project):
    add(project)
    entries = inputs.load(project)[0]
    params = {"data_cases": "data/cases.csv", "fig_path": "out/fig.csv"}
    texts = {
        "analysis/provenance.py": ('prov = dict(rows=1,\n    sha=file_sha256(param_path("data_cases")))\n'
                                   'write_json(prov, param_path("fig_path"), indent=2)\n'),
        "analysis/listed.py": 'write_json({"in": str(param_path("data_cases"))}, param_path("fig_path"))\n',
        "analysis/path_object.py": 'param_path("data_cases").write_text("x")\n',
        "analysis/r_save.R": 'saveRDS(d, file = param_path("data_cases"))\n',
        "analysis/r_built.R": 'write.csv(d, file.path(param_path("data_cases")))\n',
        "analysis/opened.py": 'with open(param_path("data_cases"), "w") as fh:\n    fh.write("x")\n',
    }
    assert [f for f, _, _ in inputs.input_writes(project, texts, entries, params)] == [
        "analysis/opened.py", "analysis/path_object.py", "analysis/r_built.R", "analysis/r_save.R"]


def test_the_reviews_false_findings_stay_quiet_and_its_missed_writes_are_caught(project):
    add(project)
    add(project, "data_outside", made_by="upstream/extract.py")
    entries = inputs.load(project)[0]
    outside = project.parent / "elsewhere" / "extract.csv"
    params = {"data_cases": "data/cases.csv", "data_outside": str(outside), "fig_path": "out/fig.csv"}
    quiet = {
        "analysis/reused.py": ('def load():\n    path = param_path("data_cases")\n    return pd.read_csv(path)\n'
                               'def save(df):\n    path = param_path("fig_path")\n    df.to_feather(path)\n'),
        "analysis/reassigned.R": ('d <- param_path("data_cases")\nd <- readRDS(d)\n'
                                  'saveRDS(d, param_path("fig_path"))\n'),
        "analysis/in_a_string.py": ('cases = param_path("data_cases")\nd = pd.read_csv(cases)\n'
                                    'd.to_csv("results/cases.csv")\n'),
        "analysis/keyword.py": ('path = param_path("data_cases")\nd = pd.read_csv(path)\n'
                                'd.to_csv(param_path("fig_path"), path=1)\n'),
        "analysis/dotted.R": ('row <- param_path("data_cases")\nd <- read.csv(row)\n'
                              'write.csv(d, param_path("fig_path"), row.names = FALSE)\n'),
        "analysis/copy_source.py": 'shutil.copy(param_path("data_cases"), param_path("fig_path"))\n',
        "analysis/allowed.py": 'd.to_csv(param_path("data_cases"))  # input-ok: rebuilding the cached copy\n',
        "analysis/call_text.py": 'note = "d.to_csv(param_path(\'data_cases\'))"\n',
    }
    caught = {
        "analysis/path_builder.py": 'Path(param_path("data_cases")).write_text("x")\n',
        "analysis/cat_file.R": 'cat("x", file = param_path("data_cases"))\n',
        "analysis/joblib_dump.py": 'joblib.dump(model, param_path("data_cases"))\n',
        "analysis/polars.py": 'df.write_parquet(param_path("data_cases"))\n',
        "analysis/replace.py": 'os.replace(tmp, param_path("data_cases"))\n',
        "analysis/r_param.R": 'saveRDS(d, param("data_cases"))\n',
        "analysis/absolute.py": f'd.to_csv("{outside}")\n',
        "analysis/copy_dest.py": 'shutil.copy(param_path("fig_path"), param_path("data_cases"))\n',
    }
    assert inputs.input_writes(project, quiet, entries, params) == []
    assert sorted(f for f, _, _ in inputs.input_writes(project, caught, entries, params)) == sorted(caught)


def test_a_table_written_over_an_input_by_write_plain_table_is_caught(project):
    add(project)
    entries, params = inputs.load(project)[0], {"data_cases": "data/cases.csv", "fig_path": "out/fig.csv"}
    texts = {
        "analysis/a.py": 'write_plain_table(\n    table, param_path("data_cases"), plain_table_style(param))\n',
        "analysis/b.R": 'write_plain_table(table, path = param_path("data_cases"), style = style)\n',
        "analysis/c.py": 'plain_tables.write_plain_table(table, "data/cases.csv", style)\n',
        "analysis/read.py": 'write_plain_table(towns(read(param_path("data_cases"))), param_path("fig_path"), style)\n'}
    assert [(f, n) for f, n, _ in inputs.input_writes(project, texts, entries, params)] == [
        ("analysis/a.py", 1), ("analysis/b.R", 1), ("analysis/c.py", 1)]


def test_untouched_entries_keep_their_text_and_nothing_accepted_writes_nothing(project):
    plain = (check_inputs.HEADER + "\n- param: data_cases\n  made_by: upstream/build_cases.py\n  why: cases\n"
             "  access: on request  # a comment, as YAML reads it\n  sha256: " + check_inputs.sha256(
                 project / "data/cases.csv") + "\n  bytes: 9\n  accepted: '2026-11-01'\n")
    write(project / "analysis" / "inputs.yml", "﻿" + plain)
    assert inputs.load(project)[0][0]["access"] == "on request"
    before = (project / "analysis" / "inputs.yml").read_bytes()
    assert inputs.accept(project, [], changed=True) == ([], [])
    assert (project / "analysis" / "inputs.yml").read_bytes() == before        # nothing accepted, nothing written
    add(project, "data_outside", made_by="the agency")
    text = (project / "analysis" / "inputs.yml").read_text()
    assert plain.split("\n\n", 1)[1] in text                       # the untouched entry, exactly as written


def test_the_checks_take_the_projects_layout_where_the_check_is_on(project, capsys):
    import code_format
    if code_format.problem("python") or code_format.problem("r"):
        pytest.skip("the kit's environment lacks a formatter")
    write(project / "ruff.toml", "indent-width = 2\n")
    write(project / ".air.toml", "[format]\nindent-width = 4\n")
    add(project)
    for rel in ("analysis/check_inputs.py", "analysis/check_inputs.R"):
        text = (project / rel).read_text()
        assert text != (PLUGIN_ROOT / "scripts" / rel.split("/")[1]).read_text()
        assert code_format.is_formatted(project, rel, text) is True
    capsys.readouterr()
    add(project)
    assert "kept" not in capsys.readouterr().out


def test_a_missing_formatter_refuses_add_before_anything_is_written(project, monkeypatch):
    import code_format
    write(project / "ruff.toml", "indent-width = 2\n")
    monkeypatch.setattr(code_format, "executable", lambda lang: project / "none")
    with pytest.raises(KitError, match="run kit setup"):
        add(project)
    assert not (project / "analysis" / "inputs.yml").exists()
    assert not (project / "analysis" / "check_inputs.py").exists()


def test_an_edited_check_script_is_kept_and_only_gitignore_counts(project, capsys):
    add(project)
    (project / "analysis" / "check_inputs.py").write_text("# our own check (research-kit)\n")
    add(project)
    assert (project / "analysis" / "check_inputs.py").read_text() == "# our own check (research-kit)\n"
    assert "kept analysis/check_inputs.py: it differs from this kit's copy" in capsys.readouterr().out
    write(project / "analysis" / "private.csv", "a\n")
    (project / ".git" / "info" / "exclude").write_text("analysis/private.csv\n")
    write(project / "analysis" / "params.yml", (project / "analysis" / "params.yml").read_text() +
          "# A private file\nprivate_file: 'analysis/private.csv'\n")
    with pytest.raises(KitError, match="the project's .gitignore doesn't ignore analysis/private.csv"):
        add(project, "private_file")


def test_the_archive_check_counts_a_declared_input_written_with_a_dot(project, capsys):
    write(project / "analysis" / "params.yml", (project / "analysis" / "params.yml").read_text().replace(
        "data_cases: 'data/cases.csv'", "data_cases: './data/cases.csv'"))
    write(project / "analysis" / "build_cases.py", 'from params import param_path\nd.to_csv(param_path("data_cases"))\n')
    git(project, "add", "-A")
    git(project, "commit", "-q", "--no-verify", "-m", "a maker")
    add(project, made_by="analysis/build_cases.py")
    git(project, "add", "-f", "analysis/inputs.yml", "analysis/check_inputs.py", "analysis/check_inputs.R")
    git(project, "commit", "-q", "--no-verify", "-m", "declared")
    git(project, "mv", "analysis/build_cases.py", "analysis/archive_build_cases.py")
    (project / "analysis" / "_archive").mkdir()
    git(project, "mv", "analysis/archive_build_cases.py", "analysis/_archive/build_cases.py")
    code = lint_code.main(["--project", str(project), "--precommit"])
    assert "leaves while" not in capsys.readouterr().out and code == 0


@R
def test_the_r_check_works_when_sourced_with_chdir(project):
    add(project)
    out = subprocess.run(["Rscript", "-e", 'source("analysis/check_inputs.R", chdir = TRUE)'], cwd=project,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "inputs: 1 match" in out.stdout, out.stderr
