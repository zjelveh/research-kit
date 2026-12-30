# Code and parameters

This page covers how the kit keeps the paper's code ready for release: the library, what the pipeline makes, the parameter files, the code gate and the data the paper starts from. Back to the [front page](../README.md).

## `/kit:code`

Use `/kit:code` when you write or change analysis code, or when a commit is blocked by the code gate.

- Before writing code, Claude reads the project's code map: the library's functions and the parameters.
- Definitions go in the project's library. Every number, date and path goes in the parameter files.
- A quick question gets a short, dated script in `analysis/explore/` that calls the library. Claude doesn't write a fresh copy of the loading and sample logic.
- A pre-commit check, the [code gate](#the-code-gate), blocks typed values, functions in pipeline scripts, and code that breaks the [code rules](#code-rules-for-new-code).

## The library

The library is the paper's code as it will be released. Every step that produces a result in the paper is a function there: data preparation, samples, estimation, the computations behind each number, the tables and the figures.

- **Where it is.** The library is the project's package under `pkg/`, or the folders and files named in `library:` in `.claude/research.yml`, such as `library: [analysis/R]`.
- **An R library folder** is loaded by one file. `kit scaffold.py add-loader analysis/R` writes and commits `analysis/R/load.R`, which sources every `.R` file in the folder except tests. A script then starts with `source("analysis/params.R")` and `source("analysis/R/load.R")`.
- **Pipeline scripts** only drive: they read parameters, call the library in order and write outputs.
- **A run-all script** runs the pipeline scripts, so a replicator runs one command.
- **The `make_numbers` scripts** are drivers too. They read values from committed results, and anything they compute comes from a library function.
- **New work.** A request calls the library. A library function that nearly fits is extended. A genuine one-off goes in an explore script that calls the library.
- **A git hook** blocks a commit that adds a function to a pipeline script.

### The code map

| Command | What it prints |
|---|---|
| `kit code_map.py --project .` | The library's functions, with how many files call each one, and the parameters, with the scripts that use them |
| `kit code_map.py --project . --files <files>` | For changed files: typed values, repeated code, near copies of functions, paper outputs with several writers, and data read around the library |
| `kit code_map.py --project . --all` | Everything, for a clean-up |

## What the pipeline makes

The code map also works out, from the code's text:

- which scripts the pipeline runs. It starts from the run-all script (`run_all.R` or `run_all.py`, or the scripts named in `run_all:` in `.claude/research.yml`) and follows the scripts they call;
- which script reads and writes each data file.

From that it lists:

- the files the pipeline reads that only scripts outside the pipeline write, such as a result made once by a script that was never added to the run-all;
- the paper's tables and figures that no pipeline script names.

### The run-all rules

The map checks the run-all against the kit's rules (`/kit:code` has all five):

- In a project that declares its inputs, the run-all runs the input check first.
- The run-all runs the numbers scripts last.

So one command rebuilds every result and `numbers.tex`. A new project (`kit scaffold.py new`) gets a starting run-all that does both.

### Frozen results

A result kept on purpose, because its inputs or its run can't be repeated, is declared in `analysis/frozen.yml`:

```
kit frozen.py add <file> --made-by <script> --why "<reason>"
```

The command records the file's SHA-256. The map then lists the file only if it goes missing, changes, or isn't tracked by git.

## The parameter files

Every number, date and path the code uses lives in a parameter file, with a comment saying what it is and why. Code reads a value with `param("name")`. A git hook blocks a commit that types such a value on a new or edited line.

| File | What it holds |
|---|---|
| `analysis/params.yml` | What the pipeline uses. A new or changed analysis setting names [the decision behind it](decisions.md#where-a-settings-value-comes-from). |
| `analysis/explore/params.yml` | The one-off values of quick questions |

The format is a small subset of YAML that R and Python read without packages:

```yaml
# Smallest group the tables report; smaller groups are suppressed (D-004).
min_group_size: 20
# First and last year of the analysis panel (D-002).
panel_years: [1990, 2019]
# The cleaned analysis dataset, relative to the project root.
analysis_data: 'data/analysis.parquet'
```

- Each entry has a comment line above it.
- Values are numbers, single-quoted strings (dates and paths always quoted), `true` or `false`, or a one-line list.
- An unknown name, or a missing `analysis/params.yml`, is an error.

### Reading the values

| Language | Setup | Then |
|---|---|---|
| R | `source("analysis/params.R")` | `param("min_group_size")` |
| Python | put `analysis/` on `sys.path`, then `from params import param, param_path` | `param("min_group_size")` |

- `param_path("analysis_data")` gives a path parameter joined to the project root.
- The readers find the parameter files from their own place, so scripts may run from any folder in the project.
- Figure sizes, line widths, marker sizes, font sizes and the palette are parameters too. A figure's look is set in one place, and the plotting code types no numbers.
- A package can't read the parameter files, since it has to work outside the paper. Its functions take values as arguments, and the calling script passes `param(...)`.

## The code gate

The code repo's pre-commit hook flags these, on the lines a commit adds or changes:

| Check | What it flags | Notes |
|---|---|---|
| Typed values | Numbers other than 0, 1, 2 and 100, dates, and paths or file names | A line that has to keep a value ends with `# literal: <reason>`, which `/kit:review` sees. |
| Functions in pipeline scripts | A new function or class defined in a pipeline script (a driver's `main` or `parse_args` aside) | Functions belong in the library. The library, packages, explore scripts and the run-all script may define them, and a function a script already had may still be edited. |
| Parameter names | A `param()` name that neither parameter file has, an explore parameter read by pipeline code, or `param()` called in a package | A format problem in a parameter file blocks every commit until it is fixed. |
| Setting marks | A new or changed analysis setting whose comment doesn't say where its value comes from | See [Decisions](decisions.md#where-a-settings-value-comes-from). |
| Near copies | A new library function that nearly copies another library function once local names and values are set aside, such as a pool loader with a cutoff of 30 beside the same loader with 20 | One function with an argument does for both. A real difference ends the definition line with `# distinct: <reason>`. |
| A removed writer | Deleting a script, or moving it into an archive folder, while a script the pipeline runs still reads a file that only the leaving script writes | Allowed when that file is declared in `analysis/frozen.yml`. The finding prints the `frozen.py add` command for a file kept on purpose. |
| Archived R code | In a project that uses R, archived R code (in an `archive/`, `_archive/`, `legacy/` or `retired/` folder) whose folder has no `.renvignore` with the line `*` | Without that file, renv records in `renv.lock` the packages that only archived code uses, and a replicator's `renv::restore()` installs them. |

- Tests, archived code (`archive/`, `_archive/`, `legacy/` and `retired/` folders, and the top-level `docs/` and `notes/` folders), `renv/`, `.venv/`, hidden folders and the paper clone are exempt from the other checks.
- `kit lint_code.py --project . --all` counts a project's existing findings by file.

### Code rules for new code

The same commit hook checks eight rules on new and changed lines:

| Rule | What it refuses | What may stay |
|---|---|---|
| Comment history | A date such as 2026-12-19, an approval, a review round, a numbered plan step or "previously" in a comment | A year in a citation, a date after "accessed", a date with its month name (January 1, 2016) |
| Reference | The number of a decision or a claim, or the name of a plan, spec or note, in a comment outside brackets | A reference in brackets after the reason, such as `(D-125)`. The replication package leaves it out. |
| Commented-out code | A comment that is code | |
| Version suffix | A new name that ends in `_v2`, `_new`, `_old`, `_tmp`, `_final` or `_bak` | A question such as `is_new` |
| Settings word | A unit of time that sets a calculation, such as `to_period("Q")` in Python or `floor_date(d, "month")` in R, and text such as `"60 days"` | The same text as a label |
| Missing description | A new script with no opening comment lines, or a new function with no comment above it and no docstring | `main()` |
| Nesting | A line more than five levels deep | |
| Table LaTeX | `\toprule`, `\multicolumn` or a similar command in a string, a table row joined by hand, or a call that writes a LaTeX table, such as `stargazer()` | A function that had table LaTeX before |

- The table LaTeX rule applies once the project has the kit's [table files](numbers-tables-figures.md#the-table-files).
- History goes in the commit message, and a unit of time goes in the parameter file.
- A real exception ends its line with `# allowed: <reason>`, or `# literal: <reason>` for a settings word. `/kit:review` lists each new one with its reason.
- `/kit:review` also checks what the hook can't, such as whether a comment says why the code is as it is, and whether a function's name is a verb.
- A project adds its own lists in `.claude/research.yml`:

```yaml
code:
  short_forms: [gdp, hh]         # abbreviations a name may use
  fixed_names: [score_final]     # names used outside the code, such as a saved file's columns
  settings_words: [semester]     # more units of time
  reference_marks: [R-]          # the letters before the numbers of your own records
```

### Layout

`kit format <file>` lays out R files with [Air](https://posit-dev.github.io/air/) and Python files with [ruff](https://docs.astral.sh/ruff/), at 120 characters a line.

- The layout check is on in a project that has `air.toml` or `ruff.toml`. New projects have them. In an older project, `kit scaffold.py add-format` writes and commits them, and formats no file.
- Where the check is on, a commit is refused when a new file, or a file that was formatted before, isn't in the formatter's layout. Old files that were never formatted aren't checked.

### Cleaning up existing code

When you ask for a cleanup, `/kit:code` changes the layout, comments, names, typed numbers and table code of the scripts the paper runs. The paper's results stay the same, and `kit cleanup.py` checks that:

| Command | What it does |
|---|---|
| `list` | Counts what the code rules find in the code the paper runs, by step and by file |
| `layout` | Formats that code in one commit, after checking that each file is still the same code |
| `same` | Says whether the changed files are still the same code, apart from layout and comments |
| `rerun <script>` | Runs the script with the old code and with the new, in two copies of the project. It compares every file the script writes, and lists the changed lines that didn't run. |

- You see each batch of new names and parameters before the change, and each table before and after.
- `rerun` ends with "passed", "not passed" or "for the user to see". The last means that no number in the files changed, but there is a difference to look at, such as a table's new layout.
- The scripts that `rerun` runs can't change your files. They write only to the copies, and have no network unless you allow it.
- `rerun` needs Linux and [bubblewrap](https://github.com/containers/bubblewrap). The other commands don't.

## Data the paper starts from

Some files git can't hold: large, restricted or case-level data another pipeline makes. They are declared in `analysis/inputs.yml` with `kit inputs.py add`. Each entry records:

- what makes the file: a build one command reruns, another repo or an outside source (never explore, scratch or archived code, the paper's own code, or the paper's outputs);
- why the paper needs it;
- how a replicator gets it;
- the SHA-256 of the version accepted.

A folder of such files is one entry. The entry has a pattern of the files the paper reads, and each one's SHA-256 in a `sha256sum` listing.

- A check script in the project runs before the pipeline and stops on a missing or changed file, with or without the kit.
- The pipeline may read these files but never write them.

## Projects made before these files

Run `kit scaffold.py add-params` in the project.

- It adds the parameter files and readers the project lacks, ignores `analysis/explore/out/`, commits those files, and turns the code gate on.
- It refuses, and changes nothing, if the project has its own file of the same name.
- Running it again refreshes the kit's readers.
- Existing code keeps committing. Only new and edited lines are checked, and a function a script already had may still be edited.
