"""Folder inputs (folder inputs spec): a declared input that is a folder, its files chosen by patterns, each one's
SHA-256 in a sha256sum listing; the walk and the match in Python and R, the commands, the checks, the map, the gate
and the release audit."""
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
import release
from build_fixture import git, write
from kitlib import KitError, PLUGIN_ROOT
from test_inputs import project, run_check  # noqa: F401  (project is a fixture)
from test_release_audit import lines
from test_release_audit import project as release_project

R = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
LISTING = "analysis/inputs/raw_dir.sha256"
FILES = {"victim_1991.csv": "v\n1\n", "victim_1992.csv": "v\n22\n", "admin_1991.csv": "a\n333\n",
         "arrestee_1991.csv": "r\n4\n", "sub/victim_1993.csv": "v\n5\n", ".victim_hidden.csv": "h\n"}


def with_folder(p):
    """The inputs fixture project, with a folder parameter raw_dir and files in data/raw (ignored by git)."""
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# The raw folder\nraw_dir: 'data/raw'\n")
    git(p, "commit", "-qam", "a folder parameter")
    for rel, text in FILES.items():
        write(p / "data" / "raw" / rel, text)
    return p


def add_folder(p, files="victim_*.csv | admin_*.csv"):
    return inputs.add(p, "raw_dir", "the agency's extracts", "the case files", "on request", files)


# --- add -------------------------------------------------------------------------------------------------------------
def test_add_lists_the_matching_files(project, monkeypatch):
    monkeypatch.setattr(inputs, "today", lambda: "2026-12-01")
    p = with_folder(project)
    entry, written = add_folder(p)
    assert list(entry) == ["param", "files", "made_by", "why", "access", "sha256", "bytes", "accepted"]
    assert written[:2] == [LISTING, ".gitattributes"] and "analysis/check_inputs.py" in written
    text = (p / LISTING).read_text()
    names = ["admin_1991.csv", "victim_1991.csv", "victim_1992.csv"]       # no sub/, no hidden, no arrestee
    assert text == "".join(f"{check_inputs.sha256(p / 'data/raw' / n)}  {n}\n" for n in names)
    assert entry["sha256"] == check_inputs.listing_sha256(text)
    assert entry["bytes"] == sum(len(FILES[n]) for n in names)
    assert inputs.ATTRIBUTES in (p / ".gitattributes").read_text().splitlines()
    manifest = (p / "analysis/inputs.yml").read_text()
    assert "- param: raw_dir\n  files: 'victim_*.csv | admin_*.csv'\n  made_by: " in manifest
    assert yaml.safe_load(manifest)[0]["files"] == "victim_*.csv | admin_*.csv"
    assert inputs.check(p) == []
    entry, _ = add_folder(p, "**/victim_*.csv")
    assert [line.split("  ")[1] for line in (p / LISTING).read_text().splitlines()] == [
        "sub/victim_1993.csv", "victim_1991.csv", "victim_1992.csv"]


@pytest.mark.parametrize("param, files, message", [
    ("raw_dir", "nothing_*.csv", "'nothing_\\*.csv' matches no file"),
    ("raw_dir", "**", "\\*\\* only as a whole segment"),
    ("raw_dir", "a**/b.csv", "\\*\\* only as a whole segment"),
    ("raw_dir", "../x.csv", "no . or .. segments"),
    ("raw_dir", "/x.csv", "no leading or doubled /"),
    ("data_cases", "*.csv", "isn't a folder"),
    ("raw_dir", None, "a folder: declare it with --files"),
])
def test_add_refuses(project, param, files, message):
    p = with_folder(project)
    with pytest.raises(KitError, match=message):
        inputs.add(p, param, "m", "w", "a", files)


def test_add_refuses_a_folder_holding_the_project_a_tracked_or_unignored_file_and_an_odd_name(project):
    p = with_folder(project)
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# Too wide\nup_dir: '..'\n# Not ignored\nopen_dir: 'raw2'\n")
    write(p / "raw2" / "victim_1.csv", "x\n")
    with pytest.raises(KitError, match="holds the project"):
        inputs.add(p, "up_dir", "m", "w", "a", "*.csv")
    with pytest.raises(KitError, match="doesn't ignore raw2/victim_1.csv"):
        inputs.add(p, "open_dir", "m", "w", "a", "victim_*.csv")
    write(p / "data" / "raw" / "README.md", "about the data\n")
    git(p, "add", "-f", "data/raw/README.md")                            # tracked, but not matched: fine
    add_folder(p)
    git(p, "add", "-f", "data/raw/victim_1991.csv")
    with pytest.raises(KitError, match="git tracks data/raw/victim_1991.csv"):
        add_folder(p)
    git(p, "rm", "-q", "--cached", "data/raw/victim_1991.csv")
    write(p / "data" / "raw" / "victim_\n1.csv", "x\n")
    with pytest.raises(KitError, match="a name the listing can't hold"):
        add_folder(p)


def test_replacing_a_folders_patterns_says_so(project, capsys):
    p = with_folder(project)
    add_folder(p, "victim_*.csv")
    add_folder(p)
    assert "raw_dir's files were 'victim_*.csv'; now 'victim_*.csv | admin_*.csv'" in capsys.readouterr().out


@pytest.mark.parametrize("copy", ["old", "edited", "missing", "current"])
def test_an_older_check_copy_is_refused_before_anything_is_written(project, copy):
    p = with_folder(project)
    kit = (PLUGIN_ROOT / "scripts" / "check_inputs.py").read_text()
    if copy != "missing":
        text = kit if copy == "current" else kit.replace(check_inputs.MARKER + "\n", "")
        write(p / "analysis" / "check_inputs.py", text + ("# ours\n" if copy == "edited" else ""))
    if copy in ("old", "edited"):
        with pytest.raises(KitError, match="analysis/check_inputs.py can't read a folder entry"):
            add_folder(p)
        assert not (p / "analysis/inputs.yml").exists() and not (p / LISTING).exists()
        assert not (p / ".gitattributes").exists()
    else:
        add_folder(p)
        assert check_inputs.MARKER in (p / "analysis" / "check_inputs.py").read_text()


def test_unchanged_entries_keep_their_text_beside_a_folder_entry(project):
    write(project / "analysis" / "inputs.yml",
          check_inputs.HEADER + "- param: data_cases\n  made_by: upstream/build.py\n  why: cases\n  access: ask\n"
          f"  sha256: {check_inputs.sha256(project / 'data/cases.csv')}\n  bytes: 9\n  accepted: '2026-11-01'\n")
    before = (project / "analysis/inputs.yml").read_text()
    p = with_folder(project)
    add_folder(p)
    assert (p / "analysis/inputs.yml").read_text().startswith(before)


# --- the walk and the match, in Python and R ---------------------------------------------------------------------------
R_MATCH = """
src <- readLines(file.path(Sys.getenv("KIT"), "check_inputs.R"))
a <- grep("^  split_patterns <- function", src); b <- grep("^  matching <- function", src)
e <- grep("^  }", src); e <- e[e > b][1]
eval(parse(text = src[a:e]))
m <- matching(Sys.getenv("FOLDER"), Sys.getenv("PATTERNS"))
writeLines(c(m$files, "--", m$dangling))
"""


@R
def test_python_and_r_walk_and_match_alike(tmp_path):
    d = tmp_path / "tree"
    for rel in ("a.csv", ".h.csv", ".hid/b.csv", "sub/c.csv", "sub/.hh/d.csv", "with space.csv", "-lead.csv",
                "[x].csv", "sub/deep/e.csv"):
        write(d / rel, "x\n")
    os.symlink(d / "a.csv", d / "lf.csv")                    # a file link: its target
    os.symlink(d / "sub", d / "ld")                          # a folder link: never entered
    os.symlink(d / "nowhere.csv", d / "dl.csv")              # dangling
    os.symlink(d, d / "sub" / "loop")                        # a loop, never entered
    os.mkfifo(d / "fifo.csv")                                # not a regular file: never listed
    pats = "*.csv | **/*.csv | .hid/*.csv | ?-*.csv"
    files, dangling = check_inputs.matching(d, check_inputs.patterns(pats))
    assert files == sorted(["-lead.csv", ".hid/b.csv", "[x].csv", "a.csv", "lf.csv", "sub/c.csv", "sub/deep/e.csv",
                            "with space.csv"])
    assert dangling == ["dl.csv"]
    out = subprocess.run(["Rscript", "-e", R_MATCH], capture_output=True, text=True, timeout=120,
                         env=os.environ | {"KIT": str(PLUGIN_ROOT / "scripts"), "FOLDER": str(d), "PATTERNS": pats})
    assert out.returncode == 0, out.stderr
    r_files, r_dangling = out.stdout.split("--\n")
    assert r_files.splitlines() == files and r_dangling.splitlines() == dangling


# --- the checks ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("lang", ["python", pytest.param("r", marks=R)])
def test_the_checks_name_missing_changed_and_new_files_and_a_tampered_listing(project, lang):
    p = with_folder(project)
    add_folder(p)
    out = run_check(p, lang)
    assert out.returncode == 0 and "inputs: 1 match analysis/inputs.yml" in out.stdout, out.stderr
    (p / "data/raw/victim_1992.csv").unlink()
    write(p / "data/raw/victim_1991.csv", "v\n9\n")                     # same size, new contents
    write(p / "data/raw/victim_1994.csv", "v\n6\n")
    out = run_check(p, lang)
    assert out.returncode == 1
    assert "raw_dir: victim_1992.csv missing (" in out.stderr
    assert "raw_dir: victim_1991.csv: its contents differ from the version accepted on" in out.stderr
    assert "raw_dir: victim_1994.csv is new: it matches 'victim_*.csv | admin_*.csv' but isn't in " in out.stderr
    text = (p / LISTING).read_text()
    write(p / LISTING, text.replace(text[0], "f" if text[0] != "f" else "e", 1))
    out = run_check(p, lang)
    assert out.returncode == 1 and f"raw_dir: its listing {LISTING} isn't the one accepted on" in out.stderr
    (p / LISTING).unlink()
    assert f"raw_dir: its listing {LISTING} is missing" in run_check(p, lang).stderr


@pytest.mark.parametrize("lang", ["python", pytest.param("r", marks=R)])
def test_a_crlf_listing_passes_and_sha256sum_reads_the_listing(project, lang):
    p = with_folder(project)
    add_folder(p)
    if shutil.which("sha256sum"):
        out = subprocess.run(["sha256sum", "-c", str(p / LISTING)], cwd=p / "data/raw", capture_output=True, text=True)
        assert out.returncode == 0, out.stdout + out.stderr
    write(p / LISTING, "")
    (p / LISTING).write_bytes(
        "".join(f"{check_inputs.sha256(p / 'data/raw' / n)}  {n}\r\n"
                for n in ["admin_1991.csv", "victim_1991.csv", "victim_1992.csv"]).encode())
    out = run_check(p, lang)
    assert out.returncode == 0, out.stderr


@R
def test_r_sizes_only_names_missing_and_new_files_and_compares_the_total(project):
    p = with_folder(project)
    add_folder(p)

    def sizes_only():
        return subprocess.run(["Rscript", "analysis/check_inputs.R", "--sizes-only"], cwd=p, capture_output=True,
                              text=True, env=os.environ | {"KIT_INPUTS_SHA256": "neither"}, timeout=120)
    out = sizes_only()
    assert out.returncode == 0 and "nor the folder listings' own hashes" in out.stderr
    (p / "data/raw/victim_1992.csv").unlink()
    write(p / "data/raw/victim_1994.csv", "v\n6\n")
    out = sizes_only()
    assert out.returncode == 1 and "victim_1992.csv missing" in out.stderr and "victim_1994.csv is new" in out.stderr
    (p / "data/raw/victim_1994.csv").unlink()
    write(p / "data/raw/victim_1992.csv", FILES["victim_1992.csv"])
    write(p / "data/raw/victim_1991.csv", "v\n1000\n")
    assert "raw_dir: its files total" in sizes_only().stderr


def test_accept_changed_skips_a_folder_with_a_vanished_file_and_accept_by_name_takes_it(project, monkeypatch):
    p = with_folder(project)
    add_folder(p)
    write(p / "data/raw/victim_1991.csv", "v\n9\n")                     # changed: --changed accepts it
    monkeypatch.setattr(inputs, "today", lambda: "2026-12-02")
    assert inputs.accept(p, [], changed=True) == (["raw_dir"], [])
    assert inputs.check(p) == [] and inputs.load(p)[0][0]["accepted"] == "2026-12-02"
    (p / "data/raw/victim_1992.csv").unlink()
    done, skipped = inputs.accept(p, [], changed=True)
    assert done == [] and "raw_dir: victim_1992.csv missing (" in skipped[0] and "inputs.py accept raw_dir" in skipped[0]
    assert inputs.accept(p, ["raw_dir"], changed=False) == (["raw_dir"], [])
    assert "victim_1992.csv" not in (p / LISTING).read_text() and inputs.check(p) == []


# --- the map, the gate and the archive check ---------------------------------------------------------------------------
# A file in the folder by name: the map's list holds names some code writes whole (a template is never one)
READ_RAW = ('import os\nimport pandas as pd\nfrom params import param_path\nRAW = param_path("raw_dir")\n'
            'v = pd.read_csv(os.path.join(RAW, "victim_1991.csv"))\n')
MAKE_RAW = ('import os\nfrom params import param_path\n'
            'd.to_csv(os.path.join(param_path("raw_dir"), "victim_1991.csv"))\n')


def with_reader(p):
    write(p / "analysis" / "read_raw.py", READ_RAW)
    write(p / "run_all.py", 'import subprocess\nfor s in ["analysis/make_fig.py", "analysis/read_raw.py"]:\n'
                            '    subprocess.run(["python", s])\n')
    git(p, "add", "-A")
    git(p, "commit", "-qm", "a reader of the folder")
    return p


def test_the_map_counts_a_folder_read_as_declared_and_checks_sizes_and_the_listing(project, capsys):
    p = with_reader(with_folder(project))
    write(p / "analysis" / "explore" / "2026-12-01-make-raw.py", MAKE_RAW)
    code_map.main(["--project", str(p)])
    assert "victim_1991.csv  read by analysis/read_raw.py" in capsys.readouterr().out
    add_folder(p)
    code_map.main(["--project", str(p)])
    out = capsys.readouterr().out
    assert "victim_1991.csv  read by" not in out
    assert f"to check: raw_dir: its listing {LISTING} isn't committed" in out
    git(p, "add", "-f", LISTING)
    write(p / "data/raw/victim_1991.csv", "v\n1000\n")
    code_map.main(["--project", str(p)])
    out = capsys.readouterr().out
    assert "to check: raw_dir: its files total" in out and "isn't committed" not in out


@pytest.mark.parametrize("declared", [False, True])
def test_the_archive_check_counts_a_folder_read_as_made(project, capsys, declared):
    p = with_reader(with_folder(project))
    write(p / "analysis" / "make_raw.py", MAKE_RAW)
    write(p / "run_all.py", 'import subprocess\nfor s in ["analysis/make_raw.py", "analysis/make_fig.py", '
                            '"analysis/read_raw.py"]:\n    subprocess.run(["python", s])\n')
    if declared:
        inputs.add(p, "raw_dir", "the agency's extracts", "the case files", "on request", "victim_*.csv | admin_*.csv")
    git(p, "add", "-A")
    git(p, "add", "-f", "analysis/inputs.yml", "analysis/check_inputs.py", "analysis/check_inputs.R", LISTING) \
        if declared else None
    git(p, "commit", "-qm", "a maker")
    (p / "archive").mkdir()
    git(p, "mv", "analysis/make_raw.py", "archive/make_raw.py")
    lint_code.main(["--project", str(p), "--precommit"])
    leaving = [line for line in capsys.readouterr().out.splitlines() if "leaves while" in line]
    assert bool(leaving) is not declared, leaving


@pytest.mark.parametrize("write_line, flagged", [
    ('d.to_csv(os.path.join(param_path("raw_dir"), "victim_1995.csv"))  # literal: test', True),
    ('d.to_csv(os.path.join(param_path("raw_dir"), "other.csv"))  # literal: test', False),   # no pattern takes it
    ('d.to_csv(Path(param_path("raw_dir")) / "admin_1995.csv")  # literal: test', True),
    ('d.to_csv(os.path.join(param_path("raw_dir"), param("victim_file") % 1995))', True),    # a template: unknown
    ('RAW = param_path("raw_dir")\nd.to_csv(RAW)', True),                                  # the folder itself
])
def test_the_gate_flags_a_write_whose_name_the_patterns_take_or_cant_tell(project, capsys, write_line, flagged):
    p = with_folder(project)
    add_folder(p)
    git(p, "add", "-f", "analysis/inputs.yml", "analysis/check_inputs.py", "analysis/check_inputs.R", LISTING,
        ".gitattributes")
    git(p, "commit", "-qm", "declare the folder")
    write(p / "analysis" / "make_fig.py", (p / "analysis" / "make_fig.py").read_text()
          + "import os\nfrom pathlib import Path\nfrom params import param\n" + write_line + "\n")
    git(p, "add", "analysis/make_fig.py")
    code = lint_code.main(["--project", str(p), "--precommit"])
    out = capsys.readouterr().out
    assert ("writes raw_dir's file, a declared input" in out) is flagged, out
    assert code == (1 if flagged else 0), out


# --- the release audit -----------------------------------------------------------------------------------------------
AUDIT_READER = ('import os\nimport pandas as pd\nfrom params import param, param_path\nRAW = param_path("raw_dir")\n'
                'for y in [1991, 1992]:\n    v = pd.read_csv(os.path.join(RAW, param("victim_file") % y))\n'
                '    a = pd.read_csv(os.path.join(RAW, param("admin_file") % y))\n')


def audit_project(tmp_path, extra_params=""):
    from test_release_audit import PARAMS, RUN_ALL
    params = (PARAMS + "# The raw folder\nraw_dir: 'data/raw'\n# Victim files\nvictim_file: 'victim_%d.csv'\n"
              "# Admin files\nadmin_file: 'admin_%d.csv'\n" + extra_params)
    run_all = RUN_ALL.replace('"analysis/make_table.py", ', '"analysis/make_table.py", "analysis/read_raw.py", ')
    p = release_project(tmp_path, code={"analysis/read_raw.py": AUDIT_READER, "analysis/run_all.py": run_all},
                        params=params, ignore="data/\n")
    for rel, text in FILES.items():
        write(p / "data" / "raw" / rel, text)
    return p


def test_the_audit_gives_one_command_per_folder_and_a_declared_folder_clears_it(tmp_path):
    p = audit_project(tmp_path)
    data = lines(release.audit(p), release.DATA)
    assert data == ["data/raw/: read by analysis/read_raw.py:6 and 1 more through filename templates; the package "
                    "won't have the files: declare the folder: inputs.py add raw_dir --files "
                    "'admin_*.csv | victim_*.csv'"]
    inputs.add(p, "raw_dir", "the agency", "the cases", "on request", "victim_????.csv | admin_????.csv")
    a = release.audit(p)
    assert not lines(a, release.DATA)
    assert any(f"{LISTING}, the folder input raw_dir's listing, isn't committed" in line
               for line in lines(a, release.TREE))
    git(p, "add", "-A")
    git(p, "commit", "-qm", "declare the folder")
    assert not any("listing" in line for line in lines(release.audit(p), release.TREE))


def test_a_folder_whose_read_files_are_declared_is_told_release_ok(tmp_path):
    side = tmp_path / "side"
    write(side / "x.csv", "x\n1\n")
    p = audit_project(tmp_path / "p", f"# The side folder\nside_dir: '{side}/'\n# A file in it\nx_file: '{side}/x.csv'\n")
    inputs.add(p, "x_file", "the side build", "the x", "on request")
    line = next(line for line in lines(release.audit(p), release.DATA) if "side_dir" in line)
    assert ("a folder holding declared inputs (x_file): if the paper reads nothing else from it, clear this line "
            "with release-ok") in line


def test_the_cli_adds_a_folder_and_names_what_to_commit(project, capsys):
    p = with_folder(project)
    assert inputs.main(["add", "raw_dir", "--files", "victim_*.csv | admin_*.csv", "--made-by", "m", "--why", "w",
                        "--access", "a", "--project", str(p)]) == 0
    out = capsys.readouterr().out
    assert "raw_dir recorded in analysis/inputs.yml (3 files listed in analysis/inputs/raw_dir.sha256" in out
    assert f"Commit analysis/inputs.yml, {LISTING}, .gitattributes, analysis/check_inputs.py" in out
    assert inputs.main(["check", "--project", str(p)]) == 0
    (p / "data/raw/admin_1991.csv").unlink()
    assert inputs.main(["accept", "--changed", "--project", str(p)]) == 0
    assert "not accepted: raw_dir: admin_1991.csv missing" in capsys.readouterr().out


# --- after the code review ---------------------------------------------------------------------------------------------
def test_a_stray_file_beside_a_narrower_pattern_is_named_not_widened(tmp_path):
    p = audit_project(tmp_path)
    inputs.add(p, "raw_dir", "the agency", "the cases", "on request", "victim_????.csv | admin_????.csv")
    git(p, "add", "-A")
    git(p, "commit", "-qm", "declare the folder")
    assert not lines(release.audit(p), release.DATA)
    write(p / "data/raw/victim_1991 (conflicted copy).csv", "v\n1\n")
    data = lines(release.audit(p), release.DATA)
    assert len(data) == 1 and data[0].startswith("data/raw/: read by analysis/read_raw.py:6")
    assert ("1 file there matches the reads but not raw_dir's patterns ('victim_????.csv | admin_????.csv'): "
            "victim_1991 (conflicted copy).csv: remove it, or widen the patterns") in data[0]


def test_adjacent_templates_give_one_star(tmp_path):
    p = audit_project(tmp_path, "# Two-part names\nsplit_file: 'victim_%s%d.csv'\n")
    write(p / "analysis" / "read_raw.py", AUDIT_READER
          + '    s = pd.read_csv(os.path.join(RAW, param("split_file") % ("x", y)))\n')
    git(p, "commit", "-qam", "a two-part name")
    data = lines(release.audit(p), release.DATA)
    assert "--files 'admin_*.csv | victim_*.csv'" in data[0] and "**" not in data[0], data


def test_accept_checks_names_as_add_does_and_changed_skips_what_it_cant_take(project, capsys):
    p = with_folder(project)
    add_folder(p)
    os.symlink(p / "data/raw/gone.csv", p / "data/raw/victim_1999.csv")     # a matching link to nothing
    with pytest.raises(KitError, match="a link that points nowhere matches: 'victim_1999.csv'"):
        inputs.accept(p, ["raw_dir"], changed=False)
    done, skipped = inputs.accept(p, [], changed=True)
    assert done == [] and "a link that points nowhere matches" in skipped[0]
    (p / "data/raw/victim_1999.csv").unlink()
    (p / LISTING).unlink()
    done, skipped = inputs.accept(p, [], changed=True)
    assert done == [] and "is missing or unreadable; to write it afresh, accept it by name" in skipped[0]
    assert inputs.accept(p, ["raw_dir"], changed=False) == (["raw_dir"], [])
    for f in ("victim_1991.csv", "victim_1992.csv", "admin_1991.csv"):
        (p / "data/raw" / f).unlink()
    done, skipped = inputs.accept(p, [], changed=True)
    assert done == [] and "nothing in" in skipped[0]


def test_a_name_that_isnt_utf8_is_an_error_not_a_traceback(project):
    p = with_folder(project)
    fd = os.open(os.fsencode(p / "data/raw") + b"/victim_\xff.csv", os.O_CREAT | os.O_WRONLY)
    os.close(fd)
    with pytest.raises(KitError, match="a name that isn't UTF-8"):
        add_folder(p)


@R
def test_r_under_a_c_locale_reads_non_ascii_names_and_question_marks_as_characters(project):
    p = with_folder(project)
    write(p / "data/raw/victim_\u00e9.csv", "e\n1\n")
    inputs.add(p, "raw_dir", "m", "w", "a", "victim_?.csv | victim_????.csv")
    assert "victim_\u00e9.csv" in (p / LISTING).read_text(encoding="utf-8")
    out = run_check(p, "r", {"LC_ALL": "C", "LANG": "C"})
    assert out.returncode == 0 and "inputs: 1 match" in out.stdout, out.stderr
    write(p / "data/raw/victim_\u00e9.csv", "e\n2\n")
    out = run_check(p, "r", {"LC_ALL": "C", "LANG": "C"})
    assert out.returncode == 1 and "its contents differ" in out.stderr and "is new" not in out.stderr


def test_the_audit_skips_a_dot_folder_and_prefers_the_one_the_read_finds(tmp_path):
    reader = ('import os\nimport pandas as pd\nfrom params import param, param_path\nRAW = param_path("raw_dir")\n'
              'HERE = param_path("here_dir")\nOTHER = param_path("other_dir")\nfor y in [1991, 1992]:\n'
              '    v = pd.read_csv(os.path.join(OTHER if y < 0 else RAW, HERE, param("victim_file") % y))\n')
    p = audit_project(tmp_path, "# The project root\nhere_dir: '.'\n# An empty folder\nother_dir: 'data/other'\n")
    (p / "data" / "other").mkdir(parents=True)
    write(p / "analysis" / "read_raw.py", reader)
    git(p, "commit", "-qam", "two folders")
    data = [x for x in lines(release.audit(p), release.DATA) if "through filename templates" in x]
    assert data and data[0].startswith("data/raw/: ") and "inputs.py add raw_dir --files 'victim_*.csv'" in data[0]


def manifest_shape(n=35):
    """A manifest in the shape a project's own tool wrote with yaml.safe_dump(width=1000, sort_keys=False): two
    comment lines, plain made_by values, single-quoted text with '' for a quote, quoted dates."""
    head = "# The files the paper starts from, written by the project's own tool.\n# Every run checks them first.\n"
    entries = [{"param": f"input_{i:02d}", "made_by": f"build/step_{i}/make_{i}.py",
                "why": f"the case's {i}th table: it's what section {i} reads", "access": "restricted: case-level records",
                "sha256": f"{i:064x}", "bytes": 1000 + i, "accepted": "2026-11-30"} for i in range(n)]
    return head + yaml.safe_dump(entries, width=1000, sort_keys=False, allow_unicode=True)


def test_a_manifest_in_another_tools_shape_is_read_and_rewritten_unchanged(project):
    text = manifest_shape()
    write(project / "analysis" / "inputs.yml", text)
    entries, head = inputs.load(project)
    assert len(entries) == 35 and entries[3]["why"] == "the case's 3th table: it's what section 3 reads"
    assert inputs.dump(entries, head) == text
    p = with_folder(project)
    add_folder(p)
    assert (p / "analysis" / "inputs.yml").read_text().startswith(text)
