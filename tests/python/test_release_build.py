"""The release build (release spec §3, §4): the package, its README from REPLICATION.md, numbers_sources.md and
release.json. Fixtures use obviously fake credentials; no test prints or asserts a credential's value."""
import json
import subprocess

import pytest

import inputs
import release
import release_build
from build_fixture import write
from kitlib import KitError, load_config
from numbers_emit import HEADER as NUMBERS_HEADER
from test_release_audit import (COMMANDS_TEX, FAKE_KEY, HOME, MAIN, MAKE_FIG, NUMBERS_CSV, NUMBERS_SETTING, PARAMS,
                                PLAIN_MAIN, PLAIN_PARAMS, PLAIN_TABLE, PY_CONFIG, RUN_ALL, numbers_csv, plain_project,
                                project)

PARAMS_HOME = PARAMS + f"# The raw cases, on this machine (test)\nraw: '{HOME}/data/raw.csv'\n"
FILLED = release_build.FILL.sub("Written by the authors.", release_build.TEMPLATE.read_text())
NUMBERS = NUMBERS_HEADER + "\n% from analysis/numbers/make_numbers.py\n\\newcommand{\\nA}{1.5}% src=analysis/s.csv\n"
FLOAT_MAIN = MAIN.replace("\\input{tables/main}\n",
                          "\\begin{table}\n\\caption{Main}\n\\input{tables/main}\n\\label{tab:main}\n\\end{table}\n")


def ready(tmp_path, code=None, paper=None, config=PY_CONFIG, readme=FILLED):
    """A project the audit finds ready, with a filled REPLICATION.md committed."""
    files = {"REPLICATION.md": readme, **(code or {})}
    return project(tmp_path, code=files, paper={"main.tex": FLOAT_MAIN, "generated/numbers.tex": NUMBERS,
                                                **(paper or {})}, config=config)


def build(p, out, *flags):
    return release.main(["build", "--project", str(p), "--out", str(out), *flags])


def files_in(d):
    return sorted(f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file())


# --- the package's files ------------------------------------------------------------------------------------------
def test_a_ready_project_builds_its_code_results_readme_and_records(tmp_path, capsys):
    p = ready(tmp_path)
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    got = files_in(out)
    for f in ("analysis/run_all.py", "analysis/make_table.py", "analysis/params.yml", "uv.lock", "README.md",
              "numbers_sources.md", "release.json", "paper/tables/main.tex", "paper/figures/fig.pdf",
              "paper/generated/numbers.tex"):
        assert f in got, (f, got)
    for f in ("REPLICATION.md", "paper/main.tex", "paper/.lint_baseline", ".lint_baseline_slides"):
        assert f not in got
    assert not any(f.startswith((".claude/", "state/")) for f in got)
    assert "package written to" in capsys.readouterr().out


def test_the_rules_leave_out_working_material_at_any_depth_and_release_exclude(tmp_path, capsys):
    extra = {"docs/plan.md": "x\n", "sub/docs/memo.md": "x\n", "notes/n.md": "x\n", "sub/state/s.md": "x\n",
             "analysis/explore/2026-11-30-q.py": "x = 1\n", "archive/old.py": "x = 1\n",
             "sub/legacy/old.R": "x <- 1\n", "sub/CLAUDE.md": "x\n", "AGENTS.md": "x\n", "keys.env": "A=b\n",
             "analysis/make_table.py.bak": "x\n", "README.md": "# the working README\n", "REQUESTS.md": "x\n",
             "slides/talk.tex": "x\n", "keep/kept.txt": "kept\n"}
    p = ready(tmp_path, code=extra, config=PY_CONFIG + "release_exclude: ['REQUESTS.md']\n")
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    got = files_in(out)
    for f in extra:
        if f != "keep/kept.txt":
            assert f not in got or f == "README.md", f
    assert "keep/kept.txt" in got
    assert (out / "README.md").read_text().startswith("# Replication package")       # the package's own
    printed = capsys.readouterr().out
    assert "left out by rule:" in printed and "release_exclude: (1)" in printed
    assert "kept files no pipeline file runs or reads" in printed
    listing = tmp_path / "pkg.unused.txt"                     # beside the package, not in it
    assert "keep/kept.txt" in listing.read_text().split("\n") and "pkg.unused.txt" not in got


def test_results_come_from_the_paper_clones_head_and_nothing_else_of_the_paper(tmp_path, capsys):
    p = ready(tmp_path, paper={"tables/unused.tex": "not included\n", "draft/notes.tex": "x\n"})
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    got = [f for f in files_in(out) if f.startswith("paper/")]
    assert sorted(got) == ["paper/figures/fig.pdf", "paper/generated/numbers.tex", "paper/tables/main.tex"]


def test_out_must_be_new_and_outside_the_project_and_the_paper(tmp_path, capsys):
    p = ready(tmp_path)
    (tmp_path / "there").mkdir()
    assert build(p, tmp_path / "there") == 2
    assert build(p, p / "pkg") == 2 and not (p / "pkg").exists()
    assert build(p, p / "paper" / "pkg") == 2 and not (p / "paper" / "pkg").exists()
    assert "inside the code repo" in capsys.readouterr().out


# --- refusal and draft --------------------------------------------------------------------------------------------
def test_an_audit_line_refuses_and_a_draft_builds_with_the_lines_on_top(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/run_all.py": RUN_ALL.replace(', "analysis/numbers/make_numbers.py"', "")})
    out = tmp_path / "pkg"
    assert build(p, out) == 1 and not out.exists()
    assert "build refused" in capsys.readouterr().out
    assert build(p, out, "--draft") == 0
    text = (out / "README.md").read_text()
    assert text.startswith("> **DRAFT: not a release.**")
    assert "no run-all runs analysis/numbers/make_numbers.py" in text


def test_a_drafts_list_names_no_home_folder(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/params.yml": None})
    write(p / "analysis" / "params.yml", PARAMS_HOME)
    subprocess.run(["git", "-C", str(p), "add", "analysis/params.yml"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "a home path"], check=True)
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 0
    text = (out / "README.md").read_text()
    assert "is on this machine only" in text and HOME not in text and "~/data/raw.csv" in text


def test_a_credential_refuses_even_a_draft_and_is_never_printed(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/fetch.py": f'api_key = "{FAKE_KEY}"\n'})
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 1 and not out.exists()
    printed = capsys.readouterr()
    assert "credential" in printed.out and FAKE_KEY not in printed.out + printed.err


# --- REPLICATION.md -----------------------------------------------------------------------------------------------
def test_a_missing_replication_md_is_written_from_the_template_and_the_build_stops(tmp_path, capsys):
    p = project(tmp_path, paper={"main.tex": FLOAT_MAIN})
    assert build(p, tmp_path / "pkg") == 1 and not (tmp_path / "pkg").exists()
    assert (p / "REPLICATION.md").read_text() == release_build.TEMPLATE.read_text()
    assert "wrote it from its template" in capsys.readouterr().out


def test_a_draft_without_replication_md_uses_the_template_and_writes_nothing_in_the_project(tmp_path, capsys):
    p = project(tmp_path / "d", paper={"main.tex": FLOAT_MAIN})
    assert build(p, tmp_path / "pkg", "--draft") == 0
    assert not (p / "REPLICATION.md").exists()
    text = (tmp_path / "pkg" / "README.md").read_text()
    assert "a section still to fill" in text and "<!--" not in text


@pytest.mark.parametrize("change,expected", [
    (lambda t: t.replace("Written by the authors.", "<!-- fill: the overview -->", 1), "a section still to fill"),
    (lambda t: t.replace("<!-- KIT: outputs -->", ""), "<!-- KIT: outputs --> is missing"),
    (lambda t: t + "\n<!-- KIT: inputs -->\n", "<!-- KIT: inputs --> is there 2 times"),
    (lambda t: t + "\n<!-- KIT: extras -->\n", "<!-- KIT: extras --> is no part the kit writes"),
])
def test_readme_problems_refuse_the_build(tmp_path, capsys, change, expected):
    p = ready(tmp_path, readme=change(FILLED))
    assert build(p, tmp_path / "pkg") == 1
    assert expected in capsys.readouterr().out


def test_uncommitted_changes_to_replication_md_refuse_the_build(tmp_path, capsys):
    p = ready(tmp_path)
    write(p / "REPLICATION.md", FILLED + "\nmore\n")
    assert build(p, tmp_path / "pkg") == 1
    assert "REPLICATION.md has uncommitted changes" in capsys.readouterr().out


# --- the README's kit parts ---------------------------------------------------------------------------------------
def with_input(tmp_path):
    """A ready project with a declared file input the run-all checks first."""
    p = ready(tmp_path, code={"analysis/run_all.py": RUN_ALL.replace('for step in ["', 'for step in '
                                                                     '["analysis/check_inputs.py", "'),
                              ".gitignore": "paper/\ndata/\n"})
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# Every case, made upstream (test)\nraw_cases: 'data/raw.csv'\n")
    write(p / "data" / "raw.csv", "id\n1\n")
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "an input"], check=True)
    inputs.add(p, "raw_cases", "upstream/build.py", "every case", "restricted: case-level records")
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "declare it"], check=True)
    return p


def test_the_kit_parts_are_written_and_every_marker_dropped(tmp_path, capsys):
    p = with_input(tmp_path)
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    text = (out / "README.md").read_text()
    assert "<!--" not in text and "-->" not in text
    assert "**Python**, with 1 packages locked in `uv.lock`" in text and "uv sync --locked" in text   # software
    assert "## Dataset list\n\n| Data file | Source | Notes | Provided |" in text
    assert "| `data/raw.csv` | upstream/build.py; restricted: case-level records | every case; parameter `raw_cases`" in text
    assert "| `analysis/s.csv` | in this package | read by `analysis/make_table.py:5` | Yes |" in text
    assert "`analysis/run_all.py` runs, in order:" in text and "`analysis/check_inputs.py` (checks the inputs)" in text
    assert "`analysis/numbers/make_numbers.py` (writes numbers.tex)" in text                     # programs
    assert "From the package root, run `uv run --locked python analysis/run_all.py`." in text
    assert "`uv run --locked python analysis/check_inputs.py`" in text and "set each one's path" in text
    assert "| `paper/tables/main.tex` | `tab:main` | `analysis/make_table.py:6` |" in text           # outputs
    assert "holds the 1 numbers the paper's text cites" in text and "numbers_sources.md" in text
    assert "Social Science Data Editors" in text                                                     # credit kept


def test_a_run_all_step_release_ok_clears_is_listed_but_not_in_the_package(tmp_path, capsys):
    code = {"analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ',
                                                   '"analysis/make_fig.py", "analysis/scratch/once.py", '),
            "analysis/scratch/once.py": "pass\n"}
    p = ready(tmp_path, code=code, config=PY_CONFIG + "release_ok:\n  analysis/scratch/once.py: a check run once\n")
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    assert "3. `analysis/scratch/once.py` (not in the package)" in (out / "README.md").read_text()
    assert not (out / "analysis" / "scratch" / "once.py").exists()


def test_numbers_sources_and_release_json(tmp_path, capsys):
    p = with_input(tmp_path)
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    assert "| `\\nA` | `1.5` | `analysis/s.csv` | `analysis/numbers/make_numbers.py` |" in \
        (out / "numbers_sources.md").read_text()
    rec = json.loads((out / "release.json").read_text())
    assert sorted(rec["results"]) == ["paper/figures/fig.pdf", "paper/generated/numbers.tex", "paper/tables/main.tex"]
    assert rec["kept"] == [] and rec["numbers_tex"] == "paper/generated/numbers.tex"
    assert rec["run_alls"] == [{"script": "analysis/run_all.py", "args": "",
                                "command": ["uv", "run", "--locked", "python", "analysis/run_all.py"]}]
    assert rec["inputs"][0]["param"] == "raw_cases" and rec["inputs"][0]["files"] is None
    assert rec["input_checks"] == [{"script": "analysis/check_inputs.py",
                                    "command": ["uv", "run", "--locked", "python", "analysis/check_inputs.py"]}]
    head = subprocess.run(["git", "-C", str(p), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert rec["built_from"]["code"] == head and len(rec["built_from"]["paper"]) == 40
    assert rec["kit"] and rec["run_switches"] == [] and rec["draft"] is False


def test_a_folder_input_row(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/run_all.py": RUN_ALL.replace('for step in ["', 'for step in '
                                                                     '["analysis/check_inputs.py", "'),
                              ".gitignore": "paper/\ndata/\n"})
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# The agency's case files (test)\nraw_dir: 'data/raw'\n")
    for y in (1991, 1992):
        write(p / "data" / "raw" / f"victim_{y}.csv", f"id\n{y}\n")
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "a folder"], check=True)
    inputs.add(p, "raw_dir", "the agency", "the case files", "on request", "victim_????.csv")
    subprocess.run(["git", "-C", str(p), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(p), "commit", "-qm", "declare it"], check=True)
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    text = (out / "README.md").read_text()
    assert "(a folder: 2 files matching `victim_????.csv`)" in text
    assert "each file's SHA-256 in `analysis/inputs/raw_dir.sha256`" in text
    assert (out / "analysis" / "inputs" / "raw_dir.sha256").is_file()
    assert json.loads((out / "release.json").read_text())["inputs"][0]["files"] == "victim_????.csv"


# --- run_all_args ---------------------------------------------------------------------------------------------------
def test_run_all_args_reach_the_instructions_and_release_json(tmp_path, capsys):
    p = ready(tmp_path, config=PY_CONFIG + "run_all_args:\n  analysis/run_all.py: '8'\n")
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    assert "run `uv run --locked python analysis/run_all.py 8`" in (out / "README.md").read_text()
    assert json.loads((out / "release.json").read_text())["run_alls"][0]["args"] == "8"


def test_run_all_args_must_map_paths_to_strings(tmp_path):
    p = ready(tmp_path, config=PY_CONFIG + "run_all_args: ['8']\n")
    with pytest.raises(KitError, match="run_all_args"):
        load_config(p)


# --- the package is what is scanned (review B1, S2) ------------------------------------------------------------
def git_(p, *a):
    subprocess.run(["git", "-C", str(p), *a], check=True, capture_output=True)


def no_building_left(tmp_path):
    return not [d for d in tmp_path.iterdir() if ".building-" in d.name]


def holds(out, needle):
    return [f.relative_to(out).as_posix() for f in out.rglob("*") if f.is_file() and not f.is_symlink()
            and needle in f.read_bytes()]


@pytest.mark.parametrize("hide", ["working copy", "skip-worktree"])
def test_a_credential_in_head_refuses_though_the_working_copy_lacks_it(tmp_path, capsys, hide):
    p = ready(tmp_path, code={"analysis/fetch.py": f'api_key = "{FAKE_KEY}"\n'})
    if hide == "skip-worktree":
        git_(p, "update-index", "--skip-worktree", "analysis/fetch.py")
    write(p / "analysis" / "fetch.py", "api_key = None\n")
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 1 and not out.exists() and no_building_left(tmp_path)
    printed = capsys.readouterr()
    assert "analysis/fetch.py:1" in printed.out and FAKE_KEY not in printed.out + printed.err


def test_files_ship_as_head_has_them_whatever_gitattributes_say(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/version.txt": "built by $Format:%ae$\n",
                              ".gitattributes": "analysis/version.txt export-subst\nanalysis/make_table.py export-ignore\n"})
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    assert (out / "analysis" / "version.txt").read_text() == "built by $Format:%ae$\n"     # not substituted
    assert (out / "analysis" / "make_table.py").is_file()                                   # not export-ignored


@pytest.mark.parametrize("where", ["readme", "run_all_args", "release_ok"])
def test_a_home_path_the_kit_copies_into_the_package_refuses_a_release(tmp_path, capsys, where):
    kw = {}
    if where == "readme":
        kw["readme"] = FILLED + f"\nThe data are at {HOME}/Dropbox/data.\n"
    elif where == "run_all_args":
        kw["config"] = PY_CONFIG + f"run_all_args:\n  analysis/run_all.py: '--data {HOME}/data'\n"
    else:
        main = FLOAT_MAIN.replace("\\end{document}", "\\input{tables/hand}\n\\end{document}")
        kw["paper"] = {"main.tex": main, "tables/hand.tex": "\\begin{tabular}{l}x \\\\\n\\end{tabular}\n"}
        kw["config"] = PY_CONFIG + f"release_ok:\n  paper/tables/hand.tex: 'copied from {HOME}/old/hand.tex'\n"
    p = ready(tmp_path, **kw)
    out = tmp_path / "pkg"
    assert build(p, out) == 1 and not out.exists() and no_building_left(tmp_path)
    assert "a home folder path" in capsys.readouterr().out
    assert build(p, out, "--draft") == 0                         # a draft lists it, by place, at the top
    top = (out / "README.md").read_text().split("\n\n", 1)[0]
    assert "a home folder path" in top and HOME not in top


def test_a_credential_in_replication_md_refuses_even_a_draft(tmp_path, capsys):
    p = ready(tmp_path, readme=FILLED + f'\nkey: token = "{FAKE_KEY}"\n')
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 1 and not out.exists() and no_building_left(tmp_path)
    printed = capsys.readouterr().out
    assert "README.md:" in printed and FAKE_KEY not in printed


def test_a_home_path_under_a_mount_prefix_is_a_leak(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/where.txt": f"/data{HOME}/raw/x.csv\nsee https://example.org{HOME}/\n"})
    a = release.audit(p)
    leaks = a.lines.get(release.LEAKS, [])
    assert any(line.startswith("analysis/where.txt:1: a home folder path:") for line in leaks), leaks
    assert build(p, tmp_path / "pkg") == 1


def test_working_material_and_credential_files_in_any_case_are_left_out(tmp_path, capsys):
    extra = {"Docs/referee.md": "x\n", "NOTES/n.md": "x\n", "sub/State/s.md": "x\n", "Slides/talk.tex": "x\n",
             "claude.md": "x\n", "keys.ENV": "A=b\n", "x.py.BAK": "x\n", ".Claude/settings.json": "{}\n",
             ".Renviron": "X=1\n", "sub/.netrc": "machine x\n", "keys/id_rsa": "x\n", "keys/id_ed25519.pub": "x\n",
             "certs/site.pem": "x\n", "certs/client.p12": "x\n", "certs/server.key": "x\n", ".pypirc": "x\n",
             ".npmrc": "x\n", ".envrc": "x\n"}
    p = ready(tmp_path, code=extra)
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    got = files_in(out)
    assert [f for f in extra if f in got] == []


def test_a_link_stays_only_when_it_points_at_a_kept_file_inside_the_package(tmp_path, capsys):
    p = ready(tmp_path, code={"docs/private.md": "memo\n"})
    (p / "analysis" / "memo.md").symlink_to("../docs/private.md")
    (p / "analysis" / "abs_link").symlink_to(str(tmp_path))
    (p / "analysis" / "table_link.py").symlink_to("make_table.py")
    git_(p, "add", "-A")
    git_(p, "commit", "-qm", "links")
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    assert not (out / "analysis" / "memo.md").is_symlink() and not (out / "analysis" / "abs_link").is_symlink()
    assert (out / "analysis" / "table_link.py").is_symlink()
    assert "a link to a file left out, or outside the package (2)" in capsys.readouterr().out


def test_a_result_that_is_a_link_in_the_paper_clone_refuses_a_release(tmp_path, capsys):
    p = ready(tmp_path)
    target = tmp_path / "elsewhere" / "main.tex"
    write(target, "\\begin{tabular}{l}x \\\\\n\\end{tabular}\n")
    (p / "paper" / "tables" / "main.tex").unlink()
    (p / "paper" / "tables" / "main.tex").symlink_to(target)
    git_(p / "paper", "add", "-A")
    git_(p / "paper", "commit", "-qm", "link")
    out = tmp_path / "pkg"
    assert build(p, out) == 1
    assert "outside the project and the paper clone" in capsys.readouterr().out    # the audit follows the link
    assert build(p, out, "--draft") == 0
    assert not (out / "paper" / "tables" / "main.tex").exists()


def test_release_exclude_matches_head_though_the_index_dropped_the_file(tmp_path, capsys):
    p = ready(tmp_path, code={"private/memo.md": "memo\n"}, config=PY_CONFIG + "release_exclude: ['private/']\n")
    git_(p, "rm", "-q", "--cached", "private/memo.md")
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 0
    assert not (out / "private" / "memo.md").exists()


def test_a_dangling_replication_md_link_is_never_written_through(tmp_path, capsys):
    p = project(tmp_path / "d", paper={"main.tex": FLOAT_MAIN})
    (p / "REPLICATION.md").symlink_to(tmp_path / "outside.md")
    assert build(p, tmp_path / "pkg") == 1
    assert "REPLICATION.md is a link to nothing" in capsys.readouterr().out
    release.main(["audit", "--project", str(p), "--write-readme"])
    assert "REPLICATION.md is a link to nothing" in capsys.readouterr().out
    assert not (tmp_path / "outside.md").exists()


# --- the README's parts (review S3, S4, S5, M5, M6) --------------------------------------------------------------
def test_a_tables_own_label_and_a_parameter_read_in_the_dataset_list(tmp_path, capsys):
    own = "\\begin{table}\n\\caption{Own}\n\\label{tab:own}\n\\begin{tabular}{l}x \\\\\n\\end{tabular}\n\\end{table}\n"
    main = FLOAT_MAIN.replace("\\end{document}", "\\input{tables/own}\n\\end{document}")
    code = {"analysis/make_own.py": ('from params import param_path\n\nlookup = param_path("lookup")\nrows = helper(lookup)\n'
                                     'open("paper/tables/own.tex", "w").write(rows)\n'),
            "analysis/lookup.csv": "k,v\n1,2\n",
            "analysis/run_all.py": RUN_ALL.replace('"analysis/make_fig.py", ', '"analysis/make_fig.py", '
                                                   '"analysis/make_own.py", ')}
    p = ready(tmp_path, code=code, paper={"main.tex": main, "tables/own.tex": own})
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# A lookup table (test)\nlookup: 'analysis/lookup.csv'\n")
    git_(p, "commit", "-qam", "lookup")
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    text = (out / "README.md").read_text()
    assert "| `paper/tables/own.tex` | `tab:own` | `analysis/make_own.py:5` |" in text
    assert "| `analysis/lookup.csv` | in this package | read by `analysis/make_own.py:3` | Yes |" in text


def test_numbers_sources_reads_a_space_before_the_comment_and_marks_a_missing_script():
    text = NUMBERS_HEADER + "\n\\newcommand{\\nB}{2}\n% from analysis/numbers/make_numbers.py\n" \
                            "\\newcommand{\\nA}{1.5} % src=analysis/s.csv\n"
    got = release_build.numbers_sources(text)
    assert "| `\\nA` | `1.5` | `analysis/s.csv` | `analysis/numbers/make_numbers.py` |" in got
    assert "| `\\nB` | `2` | — | — |" in got


def test_a_drafts_list_shows_placeholders_and_names_the_template(tmp_path, capsys):
    p = project(tmp_path / "d", paper={"main.tex": FLOAT_MAIN})
    out = tmp_path / "pkg"
    assert build(p, out, "--draft") == 0
    top = (out / "README.md").read_text().split("\n\n", 1)[0]
    assert "the template:" in top
    p2 = ready(tmp_path / "e", readme=FILLED.replace("<!-- KIT: outputs -->", ""))
    assert build(p2, tmp_path / "pkg2", "--draft") == 0
    assert "`<!-- KIT: outputs -->` is missing" in (tmp_path / "pkg2" / "README.md").read_text()


# --- release.json and run_all_args (review S7, M8) ---------------------------------------------------------------
def test_run_switches_are_the_variables_the_run_alls_read(tmp_path, capsys):
    run_all = RUN_ALL.replace('import sys\n', 'import os\nimport sys\n\nCORES = os.environ.get("CORES", "1")\n'
                                              'HOME_DIR = os.environ["HOME"]\n')
    p = ready(tmp_path, code={"analysis/run_all.py": run_all})
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    assert json.loads((out / "release.json").read_text())["run_switches"] == ["CORES"]


def test_a_shell_run_alls_switches_leave_out_its_own_variables(tmp_path):
    ctx = release.context(ready(tmp_path, code={
        "run.sh": 'ROOT="$(pwd)"\nfor s in a b; do echo "$s"; done\nif [ "${CASCADE_PHASE0:-1}" = 1 ]; then\n'
                  '  python "$ROOT/analysis/run_all.py"\nfi\n'}, config=PY_CONFIG + "run_all: [run.sh]\n"))
    assert release_build.run_switches(ctx) == ["CASCADE_PHASE0"]


def test_run_all_args_split_as_a_shell_would_and_must_name_a_run_all(tmp_path, capsys):
    p = ready(tmp_path, config=PY_CONFIG + "run_all_args:\n  analysis/run_all.py: \"'a b' c\"\n  analysis/other.py: '8'\n")
    a = release.audit(p)
    assert any("run_all_args: analysis/other.py is no run-all" in line for line in a.lines.get(release.RUN_ALL, []))
    ctx = release.context(p)
    assert release_build.command(ctx, "analysis/run_all.py")[-2:] == ["a b", "c"]


# --- audit --write-readme (review S8) -----------------------------------------------------------------------------
def test_audit_write_readme_writes_the_template_once_and_never_over_a_file(tmp_path, capsys):
    p = project(tmp_path, paper={"main.tex": FLOAT_MAIN})
    release.main(["audit", "--project", str(p), "--write-readme"])
    assert (p / "REPLICATION.md").read_text() == release_build.TEMPLATE.read_text()
    assert "wrote REPLICATION.md from the kit's template" in capsys.readouterr().out
    write(p / "REPLICATION.md", "mine\n")
    release.main(["audit", "--project", str(p), "--write-readme"])
    assert (p / "REPLICATION.md").read_text() == "mine\n"
    assert "exists: the kit left it as it is" in capsys.readouterr().out


# --- the second review: nothing that fails the scan reaches disk, and the rest (review 2) ------------------------
import gzip  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402
import sys  # noqa: E402
import zipfile  # noqa: E402

from kitlib import PLUGIN_ROOT  # noqa: E402

VENDOR_KEY = "ghp_" + "Q" * 36                      # fake, of a vendor key's shape


def commit_all(p, msg="more"):
    git_(p, "add", "-A", "-f")
    git_(p, "commit", "-qm", msg)


@pytest.mark.parametrize("bad", ["../paper_clone", "/abs/paper", "paper/../../x"])
def test_paper_dir_must_be_inside_the_project(tmp_path, bad):
    p = ready(tmp_path)
    cfg = p / ".claude" / "research.yml"
    cfg.write_text(cfg.read_text().replace("paper_dir: paper", f"paper_dir: {bad}"))
    with pytest.raises(KitError, match="'paper_dir' must be a folder inside the project"):
        load_config(p)


def test_no_destination_outside_the_package():
    for rel in ("../x", "/etc/x", "a/../../x", "C:/x"):
        with pytest.raises(KitError, match="outside the package"):
            release_build.safe_rel(rel)
    assert release_build.safe_rel("paper/./tables/x.tex") == "paper/tables/x.tex"


def test_a_credential_found_by_the_scan_never_reaches_disk(tmp_path, capsys, monkeypatch):
    made = []
    real = release_build.tempfile.mkdtemp
    monkeypatch.setattr(release_build.tempfile, "mkdtemp", lambda *a, **k: made.append(1) or real(*a, **k))
    p = ready(tmp_path, code={"analysis/fetch.py": f'api_key = "{FAKE_KEY}"\n'})
    git_(p, "update-index", "--skip-worktree", "analysis/fetch.py")
    write(p / "analysis" / "fetch.py", "api_key = None\n")
    assert build(p, tmp_path / "pkg", "--draft") == 1
    assert made == [] and no_building_left(tmp_path)                       # the temp folder was never made


def test_a_write_error_midway_through_a_blob_doesnt_hang_and_leaves_nothing(tmp_path):
    p = ready(tmp_path)
    (p / "analysis" / "big.bin").write_bytes(os.urandom(4 * 1024 * 1024))
    commit_all(p)
    script = tmp_path / "full.py"
    script.write_text(f"""
import builtins, errno, signal, sys, os
sys.path.insert(0, {str(PLUGIN_ROOT / 'scripts')!r})
import release, release_build
real_open = builtins.open
class Full:
    def __init__(self, fh): self.fh, self.n = fh, 0
    def __enter__(self): return self
    def __exit__(self, *a): self.fh.close()
    def write(self, b):
        self.n += 1
        if self.n > 1:
            raise OSError(errno.ENOSPC, "No space left on device (simulated)")
        return self.fh.write(b)
release_build.open = lambda path, mode="r", *a, **k: (Full(real_open(path, mode, *a, **k))
    if mode == "wb" and str(path).endswith("big.bin") else real_open(path, mode, *a, **k))
signal.signal(signal.SIGALRM, lambda *a: os._exit(3))
signal.alarm(30)
sys.exit(release.main(["build", "--project", sys.argv[1], "--out", sys.argv[2], "--draft"]))
""")
    proc = subprocess.run([sys.executable, str(script), str(p), str(tmp_path / "pkg")], capture_output=True, text=True,
                          timeout=60)
    assert proc.returncode == 2 and "No space left" in proc.stderr, proc.stdout + proc.stderr   # not a hang (3)
    assert not (tmp_path / "pkg").exists() and no_building_left(tmp_path)


@pytest.mark.parametrize("sig", ["SIGTERM", "SIGHUP"])
def test_a_kill_during_the_build_leaves_nothing_behind(tmp_path, sig):
    p = ready(tmp_path)
    script = tmp_path / "kill.py"
    script.write_text(f"""
import os, signal, sys
sys.path.insert(0, {str(PLUGIN_ROOT / 'scripts')!r})
import release, release_build
real = release_build.write_plan
def write_plan(plan, pkg):
    real(plan, pkg)
    os.kill(os.getpid(), signal.{sig})
release_build.write_plan = write_plan
sys.exit(release.main(["build", "--project", sys.argv[1], "--out", sys.argv[2], "--draft"]))
""")
    proc = subprocess.run([sys.executable, str(script), str(p), str(tmp_path / "pkg")], capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode != 0 and not (tmp_path / "pkg").exists() and no_building_left(tmp_path)


def test_a_stale_building_folder_is_swept_and_named(tmp_path, capsys):
    p = ready(tmp_path)
    stale = tmp_path / ".pkg.building-abc123"
    write(stale / "x.txt", "left behind\n")
    assert build(p, tmp_path / "pkg") == 0
    assert not stale.exists() and "removed" in capsys.readouterr().out


def test_a_kept_result_is_still_scanned_and_release_ok_clears_no_leak(tmp_path, capsys):
    main = FLOAT_MAIN.replace("\\end{document}", "\\input{tables/hand}\n\\end{document}")
    hand = (f"% made by hand from {HOME}/Dropbox/old/hand.xlsx\n\\begin{{tabular}}{{l}}x \\\\\n\\end{{tabular}}\n")
    p = ready(tmp_path, paper={"main.tex": main, "tables/hand.tex": hand},
              config=PY_CONFIG + "release_ok:\n  paper/tables/hand.tex: 'made by hand, kept'\n")
    assert build(p, tmp_path / "pkg") == 1 and not (tmp_path / "pkg").exists()
    assert "paper/tables/hand.tex:1: a home folder path" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["gz", "zip", "utf16", "big"])
def test_credentials_inside_archives_utf16_and_big_text_files_are_found(tmp_path, capsys, monkeypatch, kind):
    cred = f'api_key = "{FAKE_KEY}"\n'.encode()
    p = ready(tmp_path)
    if kind == "gz":
        (p / "analysis" / "cfg.json.gz").write_bytes(gzip.compress(cred))
    elif kind == "zip":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("inner/cfg.txt", cred)
        (p / "analysis" / "bundle.zip").write_bytes(buf.getvalue())
    elif kind == "utf16":
        (p / "analysis" / "log.txt").write_bytes(cred.decode().encode("utf-16"))
    else:
        monkeypatch.setattr(release, "MAX_SCAN", 1000)
        monkeypatch.setattr(release, "STREAM", 256)
        (p / "analysis" / "big.csv").write_bytes(b"a,b\n" * 2000 + cred)
    commit_all(p)
    assert build(p, tmp_path / "pkg", "--draft") == 1
    printed = capsys.readouterr()
    assert "credential" in printed.out and FAKE_KEY not in printed.out + printed.err
    assert no_building_left(tmp_path)


def test_files_the_scan_cant_read_are_listed(tmp_path, capsys):
    p = ready(tmp_path)
    (p / "analysis" / "model.rds").write_bytes(b"\x00\x01binary\x00" * 50)
    commit_all(p)
    assert build(p, tmp_path / "pkg", "--draft") == 0
    printed = capsys.readouterr().out
    assert "not scanned for leaks, the scan couldn't read them (1):" in printed and "analysis/model.rds (binary)" in printed
    assert "analysis/model.rds (binary)" in (tmp_path / "pkg" / "README.md").read_text().split("\n\n", 1)[0]


def test_links_are_checked_where_they_really_lead(tmp_path, capsys):
    p = ready(tmp_path, code={"a/b/x.txt": "inside\n", "x.txt": "root\n"})
    (p / "a" / "b" / "l1").symlink_to("../..")              # the package root: a folder above the link
    (p / "a" / "b" / "l2").symlink_to("l1/../x.txt")        # lexically inside; really outside
    (p / "a" / "b" / "loop").symlink_to(".")
    (p / "a" / "b" / "ok").symlink_to("x.txt")
    commit_all(p)
    out = tmp_path / "rel" / "pkg"
    write(tmp_path / "rel" / "x.txt", "OUTSIDE THE PACKAGE\n")
    assert build(p, out) == 0, capsys.readouterr().out
    for name in ("l1", "l2", "loop"):
        assert not (out / "a" / "b" / name).is_symlink(), name
    assert (out / "a" / "b" / "ok").read_text() == "inside\n"


def test_home_shapes():
    h, u, w = "home", "someone", "Users"                    # built from parts: the leak check scans this file
    for s in (f"open file:///{h}/{u}/Dropbox/report.html", f'setwd("/{h}/{u}")',
              f'read.csv("C:\\\\{w}\\\\{u}\\\\Dropbox\\\\x.csv")', f'read.csv("C:/{w}/John Smith/Dropbox/x.csv")',
              f'"path": "\\/{h}\\/{u}\\/x.csv"', f"/mnt/data/{h}/{u}/x.csv", f'"C:/{w}/{u}/x.csv"'):
        assert release.home_hits(s, "/nonexistent-home/"), s
    for s in (f"see https://site.org/{h}/u/page", f"data/{h}/x.csv"):
        assert not release.home_hits(s, "/nonexistent-home/"), s


def test_a_file_name_shaped_like_a_credential_or_an_email_is_never_printed(tmp_path, capsys):
    p = ready(tmp_path)
    write(p / "analysis" / f"{VENDOR_KEY}.txt", "x\n")
    commit_all(p)
    assert build(p, tmp_path / "pkg", "--draft") == 1
    printed = capsys.readouterr().out
    assert "analysis/(a file whose name looks like a credential)" in printed and VENDOR_KEY not in printed
    p2 = ready(tmp_path / "b")
    write(p2 / "data" / "for_jane.doe@agency.gov.csv", "x\n")
    commit_all(p2)
    assert build(p2, tmp_path / "pkg2") == 1
    assert "data/(a file whose name looks like an email address)" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["file", "link"])
def test_the_unused_listing_must_be_new_and_is_never_written_through_a_link(tmp_path, capsys, how):
    p = ready(tmp_path, code={"keep/kept.txt": "x\n"})
    victim = tmp_path / "victim.txt"
    victim.write_text("precious\n")
    listing = tmp_path / "pkg.unused.txt"
    if how == "link":
        listing.symlink_to(victim)
    else:
        listing.write_text("old\n")
    assert build(p, tmp_path / "pkg") == 2 and not (tmp_path / "pkg").exists()
    assert victim.read_text() == "precious\n"


def test_the_package_folder_takes_the_umask(tmp_path, capsys):
    p = ready(tmp_path)
    out = tmp_path / "pkg"
    assert build(p, out) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o777 & ~release_build.current_umask()


def test_emails_are_exempt_only_in_the_root_readme_and_package_files(tmp_path, capsys):
    p = ready(tmp_path, readme=FILLED + "\nContact: jane.doe@agency.gov\n",
              code={"analysis/README.md": "maintainer: john.roe@agency.gov\n"})
    assert build(p, tmp_path / "pkg") == 1
    printed = capsys.readouterr().out
    assert "analysis/README.md:1: an email address" in printed and "README.md:" not in printed.replace(
        "analysis/README.md", "")
    p2 = ready(tmp_path / "b", readme=FILLED + "\nContact: jane.doe@agency.gov\n")
    assert build(p2, tmp_path / "pkg2") == 0, capsys.readouterr().out


# --- tables written by write_plain_table() (plain tables spec section 4) ----------------------------------------------
def plain_ready(tmp_path, code=None):
    """plain_project() with a filled REPLICATION.md and the paper's numbers."""
    return plain_project(tmp_path, code={"REPLICATION.md": FILLED, **(code or {})},
                         paper={"generated/numbers.tex": NUMBERS})


def test_the_package_has_the_commands_file_and_not_the_plain_numbers(tmp_path, capsys):
    old = "analysis/table_numbers/old.csv"
    p = plain_ready(tmp_path, code={old: numbers_csv()})
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    printed, got = capsys.readouterr().out, files_in(out)
    assert COMMANDS_TEX in got and "paper/tables/main.tex" in got
    assert not [f for f in got if f.endswith(".csv") and f != "analysis/s.csv"]
    assert "analysis/table_numbers/, the tables' plain numbers (1)" in printed
    assert "plain numbers no pipeline file writes (1)" in printed
    rec = json.loads((out / "release.json").read_text())
    assert COMMANDS_TEX in rec["results"] and rec["made_tracked"] == []
    text = (out / "README.md").read_text()
    assert f"| `{COMMANDS_TEX}` |  | `analysis/make_table.py:12` |" in text
    assert "| `paper/tables/main.tex` | `tab:main` | `analysis/make_table.py:12` |" in text
    assert NUMBERS_CSV not in text and old not in text


def test_the_readme_gives_the_line_where_a_script_writes_a_table_in_the_commands_files_folder(tmp_path, capsys):
    first = PLAIN_TABLE.replace("write_plain_table(table, ", 'write_plain_table(table, "analysis/draft.tex", '
                                "plain_table_style(param, param_path))\nwrite_plain_table(table, ")
    p = plain_ready(tmp_path, code={"analysis/make_table.py": first})
    assert build(p, tmp_path / "pkg") == 0, capsys.readouterr().out
    assert f"| `{COMMANDS_TEX}` |  | `analysis/make_table.py:13` |" in (tmp_path / "pkg" / "README.md").read_text()


def test_the_dataset_list_has_a_file_that_only_looks_like_a_loops_plain_numbers(tmp_path, capsys):
    loop = PLAIN_TABLE.replace('write_plain_table(table, param_path("table_main"), ', 'for name in ("main",):\n'
                               '    write_plain_table(table, f"paper/tables/table_{name}.tex", ')
    weights = "analysis/output/table_weights.csv"
    p = plain_project(
        tmp_path, params=PLAIN_PARAMS.replace(NUMBERS_SETTING, "table_numbers_folder: 'analysis/output'\n"),
        code={"REPLICATION.md": FILLED, "analysis/make_table.py": loop, weights: "town,weight\nA,1\n",
              "analysis/make_fig.py": MAKE_FIG + f'w = open("{weights}").read()\n'},
        paper={"generated/numbers.tex": NUMBERS, "main.tex": PLAIN_MAIN.replace("{tables/main}", "{tables/table_main}")})
    assert build(p, tmp_path / "pkg") == 0, capsys.readouterr().out
    text = (tmp_path / "pkg" / "README.md").read_text()
    assert f"`{weights}`" in text and "table_main.csv" not in text


# --- the comments (release reader spec 3.5) ---------------------------------------------------------------------------
CITED = MAKE_FIG + "x = 1  # by month (D-012)\n\n\ndef f():\n    \"\"\"By county (docs/a.md, section 2).\"\"\"\n"
CITED_PARAMS = PARAMS + "# The share (D-013)\nshare: 0.5\n"


def test_the_package_leaves_brackets_of_references_out_and_the_project_keeps_them(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/make_fig.py": CITED, "analysis/params.yml": CITED_PARAMS})
    (p / "analysis" / "make_fig.py").chmod(0o755)
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "run it"], check=True)
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    fig = (out / "analysis" / "make_fig.py")
    assert fig.read_text() == CITED.replace(" (D-012)", "").replace(" (docs/a.md, section 2)", "")
    assert fig.stat().st_mode & 0o100
    assert (out / "analysis" / "params.yml").read_text() == CITED_PARAMS.replace(" (D-013)", "")
    assert (p / "analysis" / "make_fig.py").read_text() == CITED
    assert subprocess.run(["git", "-C", str(p), "status", "--porcelain"], capture_output=True, text=True).stdout == ""
    text = capsys.readouterr().out
    assert "references left out of 3 comment lines in 2 files" in text
    assert (tmp_path / "pkg.comments.txt").read_text() == (
        "analysis/make_fig.py:4\n  was: x = 1  # by month (D-012)\n  is:  x = 1  # by month\n\n"
        'analysis/make_fig.py:8\n  was: """By county (docs/a.md, section 2)."""\n  is:  """By county."""\n\n'
        "analysis/params.yml:9\n  was: # The share (D-013)\n  is:  # The share\n")


def test_release_json_has_the_scripts_in_run_order_and_the_brackets_left_out(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/make_fig.py": CITED, "analysis/old/unused.yml": "a: 1\n"})
    out = tmp_path / "pkg"
    assert build(p, out) == 0, capsys.readouterr().out
    rec = json.loads((out / "release.json").read_text())
    assert "analysis/params.yml" in rec["settings"] and "analysis/old/unused.yml" not in rec["settings"]
    assert (out / "analysis" / "old" / "unused.yml").is_file()
    assert rec["references_left_out"] == {"analysis/make_fig.py": 2}
    assert rec["scripts"][:4] == ["analysis/run_all.py", "analysis/make_table.py", "analysis/make_fig.py",
                                  "analysis/numbers/make_numbers.py"]
    assert "analysis/params.py" in rec["scripts"] and len(set(rec["scripts"])) == len(rec["scripts"])


def test_nothing_to_leave_out_writes_no_list(tmp_path, capsys):
    p = ready(tmp_path)
    assert build(p, tmp_path / "pkg") == 0, capsys.readouterr().out
    assert not (tmp_path / "pkg.comments.txt").exists()
    assert json.loads((tmp_path / "pkg" / "release.json").read_text())["references_left_out"] == {}


def test_a_list_that_is_there_already_stops_the_build(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/make_fig.py": CITED})
    write(tmp_path / "pkg.comments.txt", "mine\n")
    assert build(p, tmp_path / "pkg") == 2 and not (tmp_path / "pkg").exists()
    assert "pkg.comments.txt exists" in "".join(capsys.readouterr())
    assert (tmp_path / "pkg.comments.txt").read_text() == "mine\n"


def test_a_reference_in_the_readmes_source_or_an_inputs_reason_stops_a_release(tmp_path, capsys):
    p = ready(tmp_path / "a", readme=FILLED + "\nThe window follows D-012.\n")
    assert build(p, tmp_path / "a" / "pkg") == 1
    assert '"D-012": a replicator can\'t look it up' in capsys.readouterr().out
    p = with_input(tmp_path / "b")
    inputs_yml = next(f for f in p.rglob("inputs.yml"))
    inputs_yml.write_text(inputs_yml.read_text().replace("every case", "every case, as D-013 has it"))
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "why"], check=True)
    assert build(p, tmp_path / "b" / "pkg") == 1
    assert '"D-013"' in capsys.readouterr().out


def test_a_reference_in_the_source_of_a_number_stops_a_release_and_is_in_a_drafts_list(tmp_path, capsys):
    numbers = NUMBERS.replace("src=analysis/s.csv", "src=analysis/s.csv (D-015)")
    p = ready(tmp_path, paper={"generated/numbers.tex": numbers}, code={"analysis/make_fig.py": MAKE_FIG + "# As D-015\n"})
    assert build(p, tmp_path / "pkg", "--draft") == 0, capsys.readouterr().out
    head = (tmp_path / "pkg" / "README.md").read_text().split("\n\n")[0]
    assert 'numbers_sources.md: "D-015"' in head and 'analysis/make_fig.py:4: "D-015"' in head
    write(p / "analysis" / "make_fig.py", MAKE_FIG)
    subprocess.run(["git", "-C", str(p), "commit", "-qam", "say it"], check=True)
    assert build(p, tmp_path / "pkg2") == 1
    assert 'numbers_sources.md: "D-015"' in capsys.readouterr().out


def test_the_last_commits_own_lines_stop_a_release(tmp_path, capsys, monkeypatch):
    """The audit reads the files on disk, and the build the last commit's."""
    p = ready(tmp_path, code={"analysis/make_fig.py": MAKE_FIG + "# D-012 sets it\n"})
    monkeypatch.setattr(release, "comments", lambda ctx, out: None)
    assert build(p, tmp_path / "pkg") == 1 and not (tmp_path / "pkg").exists()
    assert 'analysis/make_fig.py:4: "D-012"' in capsys.readouterr().out


def test_the_kits_copies_other_folders_and_r_that_r_cannot_read_go_in_as_they_are(tmp_path, capsys):
    cited = "# By month (D-012)\nx <- 1\n"
    copy = (PLUGIN_ROOT / "templates/params/params.py").read_text() + "# By month (D-012)\n"
    code = {"analysis/params.py": copy, "renv/activate.R": cited, ".github/a.R": cited, "analysis/b.R": "\ufeff" + cited,
            "analysis/c.R": cited}
    p = ready(tmp_path, code=code)
    assert build(p, tmp_path / "pkg", "--draft") == 0, capsys.readouterr().out
    got = {f: (tmp_path / "pkg" / f).read_text(encoding="utf-8") for f in code if (tmp_path / "pkg" / f).exists()}
    assert got == {**{f: code[f] for f in got}, "analysis/c.R": "# By month\nx <- 1\n"} and "renv/activate.R" in got
    assert json.loads((tmp_path / "pkg" / "release.json").read_text())["references_left_out"] == {"analysis/c.R": 1}


def test_a_draft_lists_what_a_replicator_cannot_follow(tmp_path, capsys):
    p = ready(tmp_path, code={"analysis/make_fig.py": MAKE_FIG + "# D-012 sets it\n"})
    assert build(p, tmp_path / "pkg", "--draft") == 0, capsys.readouterr().out
    head = (tmp_path / "pkg" / "README.md").read_text().split("\n\n")[0]
    assert head.count('"D-012"') == 1 and "analysis/make_fig.py:4" in head


def test_code_that_would_differ_stops_a_draft_too(tmp_path, capsys, monkeypatch):
    import release_comments
    p = ready(tmp_path, code={"analysis/make_fig.py": CITED})
    monkeypatch.setattr(release_comments.Reader, "without", lambda self, text: text.replace("month", "x\ny = 2"))
    assert build(p, tmp_path / "pkg", "--draft") == 2
    assert "an error in the kit" in "".join(capsys.readouterr()) and not (tmp_path / "pkg").exists()
