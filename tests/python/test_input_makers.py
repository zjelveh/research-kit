"""A declared input's maker is a rerunnable build (input makers spec, 2026-12-03): never explore, scratch or archived
code, never from the paper's own outputs, never the paper's own code. The checks report in the release audit's data
section and in the code map's "to check" lines, with the same text; inputs.py add refuses a made_by check 2 flags."""
import pytest

import check_inputs
import code_map
import inputs
import lint_code
import release
from build_fixture import git, write
from kitlib import KitError
from test_release_audit import MAKE_TABLE, PARAMS, PLAIN_PARAMS, PLAIN_TABLE, PY_CONFIG, lines, plain_project
from test_release_audit import project as release_project

FIX = ("a declared input is made by a build that one command reruns, outside explore, scratch and archive folders, or "
       "comes from outside the project; move the maker into such a build, or the step into the paper's pipeline")
PARAMS_X = PARAMS + "# The x extract, made outside the paper\nx_file: 'data/x.csv'\n"
READ_X = MAKE_TABLE + 'x = open(param_path("x_file")).read()\n'
WRITE_X = 'from params import param_path\nd.to_csv(param_path("x_file"))\n'
LIB_CONFIG = PY_CONFIG + "library:\n  - analysis/lib\n"
LOAD_ROWS = 'import pandas as pd\n\n\ndef load_rows(path):\n    """The rows."""\n    return pd.read_csv(path)\n'


def declare(p, param, made_by, rel, files=None):
    """An entry written straight into the manifest (add refuses some of these made_by texts)."""
    path = p / "analysis" / "inputs.yml"
    target = p / rel
    size = sum(f.stat().st_size for f in target.iterdir()) if files else target.stat().st_size
    entry = (f"- param: {param}\n" + (f"  files: {inputs.quote(files)}\n" if files else "")
             + f"  made_by: {inputs.quote(made_by)}\n  why: 'the rows'\n  access: 'on request'\n"
             f"  sha256: {'0' * 64 if files else check_inputs.sha256(target)}\n  bytes: {size}\n"
             "  accepted: '2026-12-03'\n")
    path.write_text((path.read_text() if path.is_file() else check_inputs.HEADER) + entry)


def made(tmp_path, made_by="the agency's extract", code=None, config=PY_CONFIG):
    """A ready project whose make_table.py reads x_file (data/x.csv, ignored), declared with this made_by."""
    p = release_project(tmp_path, code={"analysis/make_table.py": READ_X, "data/x.csv": "x\n1\n", **(code or {})},
                        params=PARAMS_X, config=config, ignore="data/\n")
    declare(p, "x_file", made_by, "data/x.csv")
    return p


def found(p, capsys):
    """The audit's data lines and the map's "to check" lines (the size and listing checks aside)."""
    data = lines(release.audit(p), release.DATA)
    code_map.main(["--project", str(p)])
    out = capsys.readouterr().out.splitlines()
    mapped = [x.removeprefix("to check: ") for x in out if x.startswith("to check: ")]
    return data, [x for x in mapped if "(analysis/inputs.yml)" not in x]


# --- check 1: an explore writer ------------------------------------------------------------------------------------
@pytest.mark.parametrize("writer", ["x/scratch/build.py", "analysis/explore/build.py"])
def test_an_explore_writer_is_an_audit_and_map_line_but_no_gate_finding(tmp_path, capsys, writer):
    p = made(tmp_path, code={writer: WRITE_X})
    line = f"{writer}:2: writes x_file's file, a declared input, from explore or scratch code: {FIX}"
    assert found(p, capsys) == ([line], [line])
    git(p, "add", "-f", "analysis/inputs.yml")
    git(p, "add", writer)
    assert lint_code.main(["--project", str(p), "--precommit"]) == 0
    assert "writes x_file's file" not in capsys.readouterr().out


def test_input_ok_does_not_clear_an_explore_writer_and_one_line_per_input_and_file(tmp_path, capsys):
    code = {"x/scratch/build.py": WRITE_X.replace("))\n", "))  # input-ok: a cached copy\n")
            + 'd.to_csv(param_path("x_file"))\n'}
    data, mapped = found(made(tmp_path, code=code), capsys)
    assert data == mapped == [f"x/scratch/build.py:2: writes x_file's file, a declared input, from explore or scratch "
                              f"code: {FIX}"]


def test_a_literal_is_resolved_from_the_writers_folder(tmp_path, capsys):
    code = {"x/scratch/make.py": 'd.to_csv("../../data/x.csv")\n'}
    data, _ = found(made(tmp_path, code=code), capsys)
    assert data == [f"x/scratch/make.py:1: writes x_file's file, a declared input, from explore or scratch code: {FIX}"]


def test_an_archived_former_maker_made_by_no_longer_names_is_not_a_finding(tmp_path, capsys):
    assert found(made(tmp_path, code={"archive/build.py": WRITE_X}), capsys) == ([], [])


def test_a_pipeline_writer_keeps_todays_gate_finding_and_adds_no_line(tmp_path, capsys):
    p = made(tmp_path, code={"analysis/rebuild.py": WRITE_X})
    data, mapped = found(p, capsys)
    assert data == [] and mapped == ["analysis/rebuild.py:2 writes x_file's file, a declared input"]
    git(p, "add", "-f", "analysis/inputs.yml")
    assert lint_code.main(["--project", str(p), "--precommit"]) == 1
    assert ("analysis/rebuild.py:2: writes x_file's file, a declared input (analysis/inputs.yml): the paper reads "
            "inputs, never makes them") in capsys.readouterr().out


# --- check 2: what made_by names ------------------------------------------------------------------------------------
@pytest.mark.parametrize("made_by, named, kind", [
    ("x/scratch/build.py", "x/scratch/build.py", "explore or scratch code"),
    ("build.py", "x/scratch/build.py", "explore or scratch code"),                 # a bare name, one match
    ("x/scratch/build.py, run once (2026-10-12)", "x/scratch/build.py", "explore or scratch code"),
    ("(scratch/build.py)", "x/scratch/build.py", "explore or scratch code"),       # by its ending
    ("x/scratch/build.ipynb", "x/scratch/build.ipynb", "explore or scratch code"),
    ("archive/old_build.R", "archive/old_build.R", "archived code"),
])
def test_a_made_by_naming_explore_or_archived_code(tmp_path, capsys, made_by, named, kind):
    code = {"x/scratch/build.py": "print('no detectable write')\n", "x/scratch/build.ipynb": "{}\n",
            "archive/old_build.R": "x <- 1\n"}
    line = f"analysis/inputs.yml: x_file: made_by names {named}, {kind}: {FIX}"
    assert found(made(tmp_path, made_by, code), capsys) == ([line], [line])


def test_an_absolute_made_by_inside_the_project_is_made_relative(tmp_path, capsys):
    p = release_project(tmp_path, code={"analysis/make_table.py": READ_X, "data/x.csv": "x\n1\n",
                                        "x/scratch/build.py": "print(1)\n"}, params=PARAMS_X, ignore="data/\n")
    declare(p, "x_file", f"{p.resolve()}/x/scratch/build.py", "data/x.csv")
    data, _ = found(p, capsys)
    assert data == [f"analysis/inputs.yml: x_file: made_by names x/scratch/build.py, explore or scratch code: {FIX}"]


@pytest.mark.parametrize("made_by", ["build.py", "State court extract, 2024 pull", "github.com/org/repo@abc123",
                                     "https://github.com/org/repo/blob/main/x/scratch/build.py",
                                     "namematch (/srv/elsewhere_repo), run run_manual", "the extract (x/output)"])
def test_a_made_by_naming_nothing_here_or_a_bare_name_with_a_pipeline_match_is_no_finding(tmp_path, capsys, made_by):
    code = {"x/scratch/build.py": "print(1)\n", "analysis/build.py": "print(2)\n"}
    assert found(made(tmp_path, made_by, code), capsys) == ([], [])


def test_a_made_by_equal_to_the_writing_file_gives_one_line(tmp_path, capsys):
    data, mapped = found(made(tmp_path, "x/scratch/build.py", {"x/scratch/build.py": WRITE_X}), capsys)
    assert data == mapped == [f"analysis/inputs.yml: x_file: made_by names x/scratch/build.py, explore or scratch "
                              f"code: {FIX}"]


def test_a_runner_outside_scratch_that_runs_a_scratch_script(tmp_path, capsys):
    code = {"x/build/run.sh": "#!/bin/sh\npython x/scratch/step.py\n", "x/scratch/step.py": WRITE_X}
    data, mapped = found(made(tmp_path, "x/build/run.sh", code), capsys)
    line = (f"analysis/inputs.yml: x_file: made_by names x/build/run.sh, which runs x/scratch/step.py, explore or "
            f"scratch code: {FIX}")
    assert data == mapped == [line]                   # the scratch step's write: check 2's line only


def test_a_made_by_the_papers_run_all_reaches(tmp_path, capsys):
    data, _ = found(made(tmp_path, "analysis/make_fig.py"), capsys)
    assert data == ["analysis/inputs.yml: x_file: made_by names analysis/make_fig.py, which the paper's pipeline runs: "
                    "the pipeline would make its own input; drop the entry and let the pipeline make the file, or "
                    "move the maker into a build of its own"]


def test_a_folder_input_whose_maker_is_scratch_code(tmp_path, capsys):
    p = release_project(tmp_path, code={"data/raw/a_1.csv": "a\n1\n", "x/scratch/raw.py": "print(1)\n"},
                        params=PARAMS + "# The raw folder\nraw_dir: 'data/raw'\n", ignore="data/\n")
    declare(p, "raw_dir", "x/scratch/raw.py", "data/raw", files="a_*.csv")
    data, _ = found(p, capsys)
    assert data == [f"analysis/inputs.yml: raw_dir: made_by names x/scratch/raw.py, explore or scratch code: {FIX}"]


# --- check 3: what the maker reads ----------------------------------------------------------------------------------
def test_a_maker_that_reads_the_papers_outputs_gets_one_line_with_each_writer(tmp_path, capsys):
    maker = ('from params import param_path\nimport pandas as pd\nt = open(param_path("table_main")).read()\n'
             'f = open("paper/figures/fig.pdf").read()\nd.to_csv(param_path("x_file"))\n')
    data, mapped = found(made(tmp_path, "x/build/make_x.py", {"x/build/make_x.py": maker}), capsys)
    assert data == mapped == [
        "x/build/make_x.py:3 (makes x_file): reads paper/figures/fig.pdf (analysis/make_fig.py:3), "
        "paper/tables/main.tex (analysis/make_table.py:6), which the paper's pipeline makes: an input can't be made "
        "from the paper's own outputs; build this input in the paper's pipeline"]


def test_a_maker_that_reads_scratch_output_names_the_writers_path(tmp_path, capsys):
    code = {"x/build/make_x.py": ('import pandas as pd\nfrom params import param_path\n'
                                 'part = pd.read_csv(f"x/scratch/part_{year}.csv")\nd.to_csv(param_path("x_file"))\n'),
            "x/scratch/part.py": 'import pandas as pd\nd.to_csv("x/scratch/part_2020.csv")\n'}
    data, _ = found(made(tmp_path, "x/build/make_x.py", code), capsys)
    assert data == ["x/build/make_x.py:3 (makes x_file): reads x/scratch/part_2020.csv (x/scratch/part.py:2), "
                    "which only explore or scratch code makes: an input's build can't start from explore or scratch "
                    "output; move that step into the build"]


def test_a_read_from_outside_the_project_never_matches_a_project_file_by_name(tmp_path, capsys):
    maker = ('import pandas as pd\nfrom pathlib import Path\nfrom params import param_path\nRAW = Path("/srv/raw")\n'
             'd = pd.read_csv(RAW / "extract.csv")\ne = pd.read_csv("/srv/raw/extract.csv")\n'
             'd.to_csv(param_path("x_file"))\n')
    code = {"x/build/make_x.py": maker,
            "analysis/explore/peek.py": ('import pandas as pd\nfrom pathlib import Path\nOUT = Path(__file__).parent\n'
                                         'd.head().to_csv(OUT / "extract.csv")\n')}
    assert found(made(tmp_path, "x/build/make_x.py", code), capsys) == ([], [])


def test_a_file_several_makers_run_is_one_line_naming_its_inputs(tmp_path, capsys):
    a = ('from params import param_path\nimport pandas as pd\nt = open(param_path("table_main")).read()\n'
         'd.to_csv(param_path("x_file"))\n')
    b = 'import subprocess\nsubprocess.run(["python", "x/build/make_x.py"])\nd.to_csv(param_path("y_file"))\n'
    p = made(tmp_path, "x/build/make_x.py", {"x/build/make_x.py": a, "x/build/make_y.py": b, "x/build/run.sh":
                                             "python x/build/make_x.py\n", "data/y.csv": "y\n"})
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# The y extract\ny_file: 'data/y.csv'\n")
    declare(p, "y_file", "x/build/make_y.py", "data/y.csv")
    declare(p, "z_file", "x/build/run.sh", "data/y.csv")
    data, _ = found(p, capsys)
    assert data == ["x/build/make_x.py:3 (makes x_file; also run by make_y.py and run.sh, which make y_file, "
                    "z_file): reads paper/tables/main.tex (analysis/make_table.py:6), which the paper's pipeline makes: "
                    "an input can't be made from the paper's own outputs; build these inputs in the paper's pipeline"]


def test_a_declared_input_named_in_a_dict_is_not_a_finding(tmp_path, capsys):
    lib = ('import pandas as pd\nfrom params import param_path\n\nINPUT_PARAMS = {"y": "y_file"}\n\n\n'
           'def load(key):\n    """One input."""\n    return pd.read_csv(param_path(INPUT_PARAMS[key]))\n')
    maker = ('import pandas as pd\nfrom params import param_path\ny = pd.read_csv(param_path("y_file"))\n'
             'y.to_csv(param_path("x_file"))\n')
    p = made(tmp_path, "x/build/make_x.py", {"analysis/lib/inputs_map.py": lib, "x/build/make_x.py": maker,
                                             "data/y.csv": "y\n"},
             config=LIB_CONFIG)
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# The y extract\ny_file: 'data/y.csv'\n")
    declare(p, "y_file", "the agency's extract", "data/y.csv")
    assert found(p, capsys) == ([], [])


@pytest.mark.parametrize("reads", ["paper/tables/main.tex", "analysis/table_numbers/main.csv"])
def test_a_maker_that_reads_what_write_plain_table_writes(tmp_path, capsys, reads):
    params = PLAIN_PARAMS + "# The x extract, made outside the paper\nx_file: 'data/x.csv'\n"
    maker = f'from params import param_path\nd = open("{reads}").read()\nd.to_csv(param_path("x_file"))\n'
    p = plain_project(tmp_path, params=params, code={"x/build/make_x.py": maker, "data/.gitignore": "*.csv\n",
                                                     "analysis/make_table.py": PLAIN_TABLE + 'param_path("x_file")\n'})
    write(p / "data" / "x.csv", "x\n1\n")
    declare(p, "x_file", "x/build/make_x.py", "data/x.csv")
    data, mapped = found(p, capsys)
    assert data == mapped == [
        f"x/build/make_x.py:2 (makes x_file): reads {reads} (analysis/make_table.py:12), which the paper's pipeline "
        "makes: an input can't be made from the paper's own outputs; build this input in the paper's pipeline"]


def test_a_project_with_no_run_all_gets_no_reads_check(tmp_path, capsys):
    maker = 'from params import param_path\nt = open(param_path("table_main")).read()\nd.to_csv(param_path("x_file"))\n'
    p = made(tmp_path, "x/build/make_x.py", {"x/build/make_x.py": maker, "analysis/run_all.py": None})
    assert found(p, capsys) == ([], [])


# --- check 4: a maker that calls the paper's own code ---------------------------------------------------------------
def test_a_maker_that_calls_the_papers_library(tmp_path, capsys):
    maker = ('from params import param_path\nfrom lib.rows import load_rows\n\nd = load_rows("data/z.csv")\n'
             'd.to_csv(param_path("x_file"))\n')
    code = {"analysis/lib/rows.py": LOAD_ROWS, "x/build/make_x.py": maker}
    data, mapped = found(made(tmp_path, "x/build/make_x.py", code, LIB_CONFIG), capsys)
    assert data == mapped == ["x/build/make_x.py:4 (makes x_file): calls the paper's library (load_rows): build "
                              "this input in the paper's pipeline"]


def test_every_library_function_a_maker_calls_through_a_module_is_listed(tmp_path, capsys):
    maker = ('import os\nfrom params import param_path\nfrom lib import rows as R\n\n'
             'home = os.environ.get("HOME")\nd = R.load_rows("data/z.csv")\nk = R.get(1)\n'
             'd.to_csv(param_path("x_file"))\n')
    code = {"analysis/lib/rows.py": LOAD_ROWS + '\n\ndef get(key):\n    """A row."""\n    return key\n',
            "x/build/make_x.py": maker}
    data, _ = found(made(tmp_path, "x/build/make_x.py", code, LIB_CONFIG), capsys)
    assert data == ["x/build/make_x.py:6 (makes x_file): calls the paper's library (load_rows, get): build this "
                    "input in the paper's pipeline"]       # os.environ.get isn't the library's get


def test_a_call_through_the_library_packages_re_export(tmp_path, capsys):
    code = {"analysis/lib/rows.py": LOAD_ROWS, "analysis/lib/__init__.py": "from .rows import load_rows\n",
            "x/build/make_x.py": ('from params import param_path\nimport lib\nd = lib.load_rows("z.csv")\n'
                                  'd.to_csv(param_path("x_file"))\n')}
    data, _ = found(made(tmp_path, "x/build/make_x.py", code, LIB_CONFIG), capsys)
    assert data == ["x/build/make_x.py:3 (makes x_file): calls the paper's library (load_rows): build this input "
                    "in the paper's pipeline"]


R_CONFIG = LIB_CONFIG.replace("languages: [python]", "languages: [python, r]").replace("packages: {}",
                                                                                       "packages: {r: mylib}")
R_LIB = "clean_names <- function(d) d\nload_rows <- function(d) d\n"


@pytest.mark.parametrize("maker, calls", [
    ('source("x/build/helpers.R")\nd <- clean_names(read.csv("raw.csv"))\nwrite.csv(d, param_path("x_file"))\n', None),
    ('library(janitor)\nd <- clean_names(read.csv("raw.csv"))\nwrite.csv(d, param_path("x_file"))\n', None),
    ('d <- other::load_rows(x)\ne <- d$load_rows(1)\nwrite.csv(d, param_path("x_file"))\n', None),
    ('source("analysis/lib/helpers.R")\nd <- clean_names(read.csv("raw.csv"))\nwrite.csv(d, param_path("x_file"))\n',
     (2, "clean_names")),
    ('library(mylib)\nd <- load_rows(read.csv("raw.csv"))\nwrite.csv(d, param_path("x_file"))\n', (2, "load_rows")),
    ('d <- mylib::load_rows(read.csv("raw.csv"))\nwrite.csv(d, param_path("x_file"))\n', (1, "load_rows")),
])
def test_an_r_maker_calls_the_library_only_once_it_loads_it(tmp_path, capsys, maker, calls):
    code = {"analysis/lib/helpers.R": R_LIB, "x/build/helpers.R": "clean_names <- function(d) toupper(d)\n",
            "x/build/make_x.R": maker}
    data, _ = found(made(tmp_path, "x/build/make_x.R", code, R_CONFIG), capsys)
    assert data == ([] if calls is None else [f"x/build/make_x.R:{calls[0]} (makes x_file): calls the "
                                              f"paper's library ({calls[1]}): build this input in the paper's pipeline"])


def test_a_method_or_another_modules_function_of_a_library_name_is_not_a_call(tmp_path, capsys):
    maker = ('import os\nfrom params import param_path\nfrom rows import load_rows\n\n'
             'home = os.environ.get("HOME")\nd = load_rows({}.get("x"))\nd.to_csv(param_path("x_file"))\n')
    code = {"analysis/lib/rows.py": LOAD_ROWS + '\n\ndef get(key):\n    """A row."""\n    return key\n',
            "x/build/rows.py": LOAD_ROWS, "x/build/make_x.py": maker}   # its own rows.py, beside it
    assert found(made(tmp_path, "x/build/make_x.py", code, LIB_CONFIG), capsys) == ([], [])


def test_a_maker_with_its_own_function_of_that_name_is_not_a_finding(tmp_path, capsys):
    maker = ('import pandas as pd\nfrom params import param_path\n\n\ndef load_rows(path):\n    return pd.read_csv(path)'
             '\n\n\nd = load_rows("data/z.csv")\nd.to_csv(param_path("x_file"))\n')
    code = {"analysis/lib/rows.py": LOAD_ROWS, "x/build/make_x.py": maker}
    assert found(made(tmp_path, "x/build/make_x.py", code, LIB_CONFIG), capsys) == ([], [])


# --- add, and a project with no manifest -----------------------------------------------------------------------------
def test_add_refuses_a_made_by_check_2_flags_and_changes_nothing(tmp_path, capsys):
    p = release_project(tmp_path, code={"analysis/make_table.py": READ_X, "data/x.csv": "x\n1\n",
                                        "x/scratch/build.py": WRITE_X}, params=PARAMS_X, ignore="data/\n")
    with pytest.raises(KitError) as e:
        inputs.add(p, "x_file", "x/scratch/build.py", "the rows", "on request")
    assert str(e.value) == f"analysis/inputs.yml: x_file: made_by names x/scratch/build.py, explore or scratch code: {FIX}"
    assert not (p / "analysis" / "inputs.yml").exists() and not (p / "analysis" / "check_inputs.py").exists()
    declare(p, "x_file", "the agency's extract", "data/x.csv")
    before = (p / "analysis" / "inputs.yml").read_bytes()
    assert inputs.main(["add", "x_file", "--made-by", "analysis/make_fig.py", "--why", "w", "--access", "a",
                        "--project", str(p)]) == 2
    assert "which the paper's pipeline runs" in capsys.readouterr().err
    assert (p / "analysis" / "inputs.yml").read_bytes() == before
    inputs.add(p, "x_file", "x/build/make_x.py (not written yet)", "the rows", "on request")   # names nothing yet


def test_no_manifest_nothing_new(tmp_path, capsys):
    p = release_project(tmp_path, code={"analysis/make_table.py": READ_X, "data/x.csv": "x\n1\n",
                                        "x/scratch/build.py": WRITE_X}, params=PARAMS_X, ignore="data/\n")
    a = release.audit(p)
    assert not any("explore or scratch" in x for x in lines(a, release.DATA))
    code_map.main(["--project", str(p)])
    assert "to check:" not in capsys.readouterr().out


# --- after the code review (2026-12-03) -------------------------------------------------------------------------------
@pytest.mark.parametrize("runner, steps", [
    ("#!/bin/sh\ncd x/build\npython clean.py\n", {"x/build/clean.py": WRITE_X}),           # a step's stem
    ("#!/bin/sh\npython x/build/clean.py --sample panel\n", {"x/build/clean.py": WRITE_X}),  # an argument word
])
def test_a_maker_reaches_only_what_it_invokes(tmp_path, capsys, runner, steps):
    code = {"x/build/run.sh": runner, "analysis/explore/clean.py": "print(1)\n", "analysis/explore/panel.py":
            "print(2)\n", **steps}
    p = made(tmp_path, "x/build/run.sh", code)
    assert found(p, capsys) == ([], [])                    # its step writes the input: the runner's, not a finding
    inputs.add(p, "x_file", "x/build/run.sh", "the rows", "on request")     # nor a refusal


def test_a_script_path_a_maker_only_holds_in_a_string_is_not_run(tmp_path, capsys):
    maker = WRITE_X + 'meta = {"ported_from": "x/scratch/old_build.py"}\nprint("see x/scratch/old_build.py")\n'
    code = {"x/build/make_x.py": maker, "x/scratch/old_build.py": "print(1)\n"}
    assert found(made(tmp_path, "x/build/make_x.py", code), capsys) == ([], [])


@pytest.mark.parametrize("maker, reached", [
    ('import subprocess\nsubprocess.run(["python", "x/scratch/step.py"])\n', True),
    ('import os\nos.system("Rscript x/scratch/step.R")\n', True),
    ('import runpy\nfrom pathlib import Path\nrunpy.run_path(str(Path(__file__).parent / "../scratch/step.py"))\n',
     True),
    ('from pathlib import Path\nsrc = (Path(__file__).parent / "../scratch/step.py").read_text()\nexec(src)\n', True),
    ('from pathlib import Path\nsrc = (Path(__file__).parent / "../scratch/step.py").read_text()\n', False),
])
def test_a_python_maker_runs_a_script_through_a_call(tmp_path, capsys, maker, reached):
    code = {"x/build/make_x.py": maker + WRITE_X, "x/scratch/step.py": "print(1)\n", "x/scratch/step.R": "x <- 1\n"}
    data, _ = found(made(tmp_path, "x/build/make_x.py", code), capsys)
    assert [x.split(", explore")[0] for x in data] == ([
        "analysis/inputs.yml: x_file: made_by names x/build/make_x.py, which runs "
        f"x/scratch/step.{'R' if 'Rscript' in maker else 'py'}"] if reached else [])


def test_an_r_maker_runs_what_it_sources(tmp_path, capsys):
    code = {"x/build/make_x.R": 'source("x/scratch/prep.R")\nwrite.csv(d, param_path("x_file"))\n',
            "x/scratch/prep.R": "d <- 1\n"}
    data, _ = found(made(tmp_path, "x/build/make_x.R", code), capsys)
    assert data == [f"analysis/inputs.yml: x_file: made_by names x/build/make_x.R, which runs x/scratch/prep.R, "
                    f"explore or scratch code: {FIX}"]


def test_the_run_all_clause_counts_a_step_not_a_word_of_its_stem(tmp_path, capsys):
    run_all = "#!/bin/sh\ncd analysis\npython make_table.py\npython make_fig.py\npython clean.py\n"
    code = {"analysis/run_all.sh": run_all, "analysis/clean.py": "print(1)\n", "build/clean.py": WRITE_X}
    data, _ = found(made(tmp_path, "build/clean.py", code, PY_CONFIG + "run_all: [analysis/run_all.sh]\n"), capsys)
    assert not any("build/clean.py" in x for x in data)
    data, _ = found(made(tmp_path / "b", "analysis/clean.py", code, PY_CONFIG + "run_all: [analysis/run_all.sh]\n"),
                    capsys)
    assert any("made_by names analysis/clean.py, which the paper's pipeline runs" in x for x in data)


@pytest.mark.parametrize("made_by", ["make_fig.py in the court-data repo (github.com/org/court-data)",
                                     "other_repo/x/clean.py"])
def test_a_bare_name_or_an_ending_never_makes_a_maker(tmp_path, capsys, made_by):
    maker = 'from params import param_path\nt = open(param_path("table_main")).read()\n'
    code = {"x/build/clean.py": maker, "analysis/explore/clean.py": "print(1)\n"}
    assert found(made(tmp_path, made_by, code), capsys) == ([], [])


@pytest.mark.parametrize("made_by", ["x/scratch/", "the scripts in x/scratch/", "x/scratch"])
def test_a_made_by_naming_an_explore_folder(tmp_path, capsys, made_by):
    data, _ = found(made(tmp_path, made_by, {"x/scratch/build.py": "print(1)\n"}), capsys)
    assert data == [f"analysis/inputs.yml: x_file: made_by names x/scratch/, explore or scratch code: {FIX}"]


@pytest.mark.parametrize("made_by", ["x/build/run.sh", "x/build/make_x.py, run by x/build/run.sh",
                                     "x/build/run.sh (run once, 2026-10-12)"])
def test_the_gate_lets_the_maker_and_the_steps_its_runner_invokes_write_the_input(tmp_path, capsys, made_by):
    code = {"x/build/run.sh": "#!/bin/sh\npython x/build/make_x.py\n", "x/build/make_x.py": WRITE_X,
            "analysis/rebuild.py": "print(1)\n"}
    p = made(tmp_path, made_by, code)
    assert found(p, capsys) == ([], [])
    git(p, "add", "-f", "analysis/inputs.yml")
    git(p, "add", "x/build/make_x.py")
    assert lint_code.main(["--project", str(p), "--precommit"]) == 0, capsys.readouterr().out
    write(p / "analysis" / "rebuild.py", WRITE_X)                       # a pipeline writer is still blocked
    git(p, "add", "analysis/rebuild.py")
    assert lint_code.main(["--project", str(p), "--precommit"]) == 1
    assert "analysis/rebuild.py:2: writes x_file's file, a declared input" in capsys.readouterr().out


def test_inputs_sharing_a_maker_share_its_lines(tmp_path, capsys):
    code = {"x/scratch/build.py": WRITE_X + 'd.to_csv(param_path("y_file"))\n', "data/y.csv": "y\n",
            "analysis/explore/both.py": WRITE_X + 'd.to_csv(param_path("y_file"))\n'}
    p = made(tmp_path, "x/scratch/build.py", code)
    with open(p / "analysis" / "params.yml", "a") as fh:
        fh.write("# The y extract\ny_file: 'data/y.csv'\n")
    declare(p, "y_file", "x/scratch/build.py", "data/y.csv")
    data, mapped = found(p, capsys)
    assert data == mapped == [
        f"analysis/inputs.yml: x_file, y_file: made_by names x/scratch/build.py, explore or scratch code: {FIX}",
        f"analysis/explore/both.py:2: writes the files of x_file, y_file, declared inputs, from explore or scratch "
        f"code: {FIX}"]


def test_the_map_reads_makers_with_the_pipelines_parameters_as_the_audit_does(tmp_path, capsys):
    maker = 'from params import param_path\nt = open(param_path("peek_file")).read()\nd.to_csv(param_path("x_file"))\n'
    code = {"x/build/make_x.py": maker, "analysis/explore/params.yml": "# Parameters (research-kit).\n\n# A peek at "
            "the main table\npeek_file: 'paper/tables/main.tex'\n"}
    assert found(made(tmp_path, "x/build/make_x.py", code), capsys) == ([], [])   # peek_file isn't the pipeline's


# --- after the re-review (2026-12-03) ---------------------------------------------------------------------------------
STEPS_RUN_ALL = '#!/bin/sh\nrun_one() { python "analysis/steps/$1.py"; }\nrun_one make_series\n'
SERIES = 'import pandas as pd\nd = pd.DataFrame()\nd.to_csv("out/series.csv")\n'
READ_SERIES = 'import pandas as pd\nfrom params import param_path\ns = pd.read_csv("out/series.csv")\n' + \
    'd.to_csv(param_path("x_file"))\n'


@pytest.mark.parametrize("twin, flagged", [(None, True), ("x/other/make_series.py", False)])
def test_a_step_the_run_all_names_by_its_stem_is_the_pipelines_unless_the_stem_is_shared(tmp_path, capsys, twin,
                                                                                          flagged):
    code = {"analysis/run_all.sh": STEPS_RUN_ALL, "analysis/steps/make_series.py": SERIES,
            "x/build/make_x.py": READ_SERIES, **({twin: "print(1)\n"} if twin else {})}
    data, _ = found(made(tmp_path, "x/build/make_x.py", code, PY_CONFIG + "run_all: [analysis/run_all.sh]\n"), capsys)
    assert data == (["x/build/make_x.py:3 (makes x_file): reads out/series.csv (analysis/steps/make_series.py:3), "
                     "which the paper's pipeline makes: an input can't be made from the paper's own outputs; build "
                     "this input in the paper's pipeline"] if flagged else [])


def test_a_runner_that_runs_a_step_of_the_paper_is_a_finding_and_its_step_is_still_blocked(tmp_path, capsys):
    table = MAKE_TABLE + 'Path(param_path("x_file")).write_text(rows)\n'
    p = made(tmp_path, "x/build/run.sh", {"x/build/run.sh": "#!/bin/sh\npython analysis/make_table.py\n",
                                          "analysis/make_table.py": table})
    data, _ = found(p, capsys)
    assert data == ["analysis/inputs.yml: x_file: made_by names x/build/run.sh, which runs analysis/make_table.py, a "
                    "step of the paper's pipeline: the pipeline would make its own input; drop the entry and let the "
                    "pipeline make the file, or move the maker into a build of its own"]
    git(p, "add", "-f", "analysis/inputs.yml")
    assert lint_code.main(["--project", str(p), "--precommit"]) == 1
    assert "analysis/make_table.py:7: writes x_file's file, a declared input" in capsys.readouterr().out


@pytest.mark.parametrize("maker", [
    'import hashlib\nsha = hashlib.sha256(open("x/scratch/old.py", "rb").read()).hexdigest()\nexec("x = 1")\n',
    '# no exec() here\nsrc = open("x/scratch/old.py").read()\nprint(len(src))\n',
    'import subprocess\nrev = subprocess.check_output(["git", "log", "-1", "--", "x/scratch/old.py"])\n',
    'import subprocess\nsubprocess.run(["echo", "replaces (x/scratch/old.py)"])\n',
])
def test_a_script_read_hashed_or_named_is_not_run(tmp_path, capsys, maker):
    code = {"x/build/make_x.py": maker + WRITE_X, "x/scratch/old.py": "print(1)\n"}
    assert found(made(tmp_path, "x/build/make_x.py", code), capsys) == ([], [])


@pytest.mark.parametrize("line, step", [
    ('echo "replaces (x/scratch/step.py)"', None),
    ("python -X dev x/scratch/step.py", "x/scratch/step.py"),
    ("python3 -u x/scratch/step.py --year 2020", "x/scratch/step.py"),
    ("Rscript --vanilla x/scratch/step.R", "x/scratch/step.R"),
    ("R CMD BATCH x/scratch/step.R", "x/scratch/step.R"),
    ("Rscript -e \"source('x/scratch/step.R')\"", "x/scratch/step.R"),
    ("git log -- x/scratch/step.py", None),
])
def test_a_shell_runner_runs_what_its_interpreter_is_given(tmp_path, capsys, line, step):
    code = {"x/build/run.sh": f"#!/bin/sh\n{line}\n", "x/scratch/step.py": "print(1)\n", "x/scratch/step.R": "x <- 1\n"}
    data, _ = found(made(tmp_path, "x/build/run.sh", code), capsys)
    assert data == ([] if step is None else [f"analysis/inputs.yml: x_file: made_by names x/build/run.sh, which runs "
                                             f"{step}, explore or scratch code: {FIX}"])


def test_a_subprocess_runs_the_script_its_interpreter_is_given(tmp_path, capsys):
    maker = 'import subprocess\nimport sys\nsubprocess.run([sys.executable, "-u", "x/scratch/step.py"])\n' + WRITE_X
    data, _ = found(made(tmp_path, "x/build/make_x.py", {"x/build/make_x.py": maker, "x/scratch/step.py": "x = 1\n"}),
                    capsys)
    assert data == [f"analysis/inputs.yml: x_file: made_by names x/build/make_x.py, which runs x/scratch/step.py, "
                    f"explore or scratch code: {FIX}"]


def test_paths_inside_the_makers_folder_are_shown_from_it(tmp_path, capsys):
    code = {"x/build/make_x.py": ('import pandas as pd\nfrom params import param_path\n'
                                 'part = pd.read_csv("x/build/scratch/part.csv")\nd.to_csv(param_path("x_file"))\n'),
            "x/build/scratch/part.py": 'import pandas as pd\nd.to_csv("x/build/scratch/part.csv")\n'}
    data, _ = found(made(tmp_path, "x/build/make_x.py", code), capsys)
    assert data == ["x/build/make_x.py:3 (makes x_file): reads scratch/part.csv (scratch/part.py:2), which only "
                    "explore or scratch code makes: an input's build can't start from explore or scratch output; move "
                    "that step into the build"]
