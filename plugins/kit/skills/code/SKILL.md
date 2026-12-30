---
name: code
description: Use when writing or changing analysis code in a research-kit project, from a quick question about the data to a new analysis or a fix; plotting code also follows /kit:figures, table code /kit:tables, and paper numbers /kit:numbers.
---

# Analysis code

The project's library is the paper's code as it will be released: every step that produces a result in the paper (data preparation, samples, estimation, the computations behind each number, the tables and the figures) is a library function. Pipeline scripts are thin drivers: they read parameters, call library functions in order, and write outputs. The parameter files hold every number, date and path the code uses.

A request calls the library. When a library function nearly fits, extend it; when the request is a genuine one-off, an explore script calls the library and adds only the one-off part; whatever comes to feed the paper moves into the library. Never rebuild in a script what the library does. Read this whole file first.

**(hard rule)** Code never types a number other than 0, 1, 2 or 100, a date, or a path or file name. Each goes in a parameter file, with a comment saying what it is and why, and code reads it with `param("name")`. A line that must keep a value ends with `# literal: <reason>`, which review sees.

**(hard rule)** A pipeline script defines no function (an entry point named `main` or `parse_args` aside): the paper's logic lives in the library, and the script calls it.

The kit's pre-commit check blocks a commit whose added lines break either rule, and a new library function that nearly copies one already there (section 4). Tests and archived code are exempt from these checks; in an R project, archived R code needs its archive folder's `.renvignore` instead (section 2, retiring a script). The second rule doesn't apply to the library, a package, explore scripts or the run-all script, and a function a script already had may still be edited. A file moved with heavy edits, so that git no longer sees it as moved, counts as new for these two rules, functions included; the near-copy check still knows its functions by name. A package keeps the first rule in its own form (section 4). "Function" includes a Python class or a named lambda; never rewrite a blocked function as a lambda, `local()` or `assign()` to get past the check: move it into the library.

## 1. Map first

Before writing any code, run the map and read it:
```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" code_map.py --project "${CLAUDE_PROJECT_DIR}"
```
It lists the library's functions, with how many files call each one, the parameters, with their values and the scripts that use them, and the files the pipeline reads but doesn't make. The library is what `library:` in `.claude/research.yml` names (folders or files), or else the project's package. Also read the packages the project already has, in `renv.lock` or `pyproject.toml`.

- **The summary says `library: none`:** stop and ask where shared code should live. It can be a package (`"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-package r|python`), or folders and files named in `library:`.
- **A warning that git ignores library code:** stop and ask. Code that git ignores is not under version control.
- **A warning about a parameter file's format:** fix it first (section 3).
- **A warning that a parameter file is not the kit's:** the project has its own file of that name. Stop and ask before renaming or converting it; other code may read it.
- **Files the pipeline reads but doesn't make** (a section of the map): each is read by a script the pipeline runs, and written only by scripts it doesn't run. Report them to the user. The fix is the user's choice: add the writing script to the pipeline (the run-all script, or `run_all:` in `.claude/research.yml` for a project whose runner has another name, such as a shell script), or, when its inputs or its run can't be repeated, declare the file frozen with the user's approval (section 2, retiring a script). Lines about the paper (`used by the paper`, or an include the kit can't follow) are what the release audit reports about the paper's results: make the file in the pipeline; or, for a result kept from an earlier run and with the user's approval, clear it with `release_ok:` in `.claude/research.yml` or `% release-ok: <reason>` on its include line; a `.tex` that is part of the text goes in `lint.paper.globs`. Freezing doesn't clear them: the audit ignores frozen entries for the paper's results. `pipeline: no run-all script` means the kit can't tell what the pipeline runs: see the run-all bullet in section 2.
- **Frozen entries to check:** a frozen file that is missing, has changed since it was frozen, or that git doesn't track (a fresh clone wouldn't have it). Report each; the line says what fixes it.
- **Inputs to check:** a declared input that is missing or whose size changed, a pipeline file that writes one, and a maker that isn't a rerunnable build (section 2, retiring a script): `made_by` names explore, scratch or archived code, or a step of the paper's pipeline; an explore script writes the input; the maker, or a script it runs, reads a file the paper's pipeline makes or one only explore code makes, or calls the paper's library. The release audit lists the maker lines too, with the same text. Report each; where a maker moves (into the paper's pipeline, or into a build of its own) is the user's decision, and nothing clears these lines.
- **The run-all rules** (a section of the map; the summary counts what's broken): each line names a rule the run-all breaks (the input check missing or late, a numbers script not run, a step after one, or a numbers script that can't run without the kit). Fix it in the run-all as the run-all bullet in section 2 says; adding a step or moving the input check is a change to what the pipeline runs, so tell the user. `met` means none is broken.
- **No `analysis/params.yml`** (a project made before the parameter files): run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-params`. It writes the parameter files and readers the project lacks, ignores `analysis/explore/out/`, commits those files, and turns the code check on in the project's hook. It refuses, and changes nothing, when a file of the same name is the project's own. Run it again when `param_path()` is missing: a reader from an older kit version is refreshed.
- **The user asks for a clean-up of the project's code:** follow section 8.

## 2. Where the code goes

- **A quick question** ("what share of cases had X, by year?"):
  - Write a new script, `analysis/explore/YYYY-MM-DD-<topic>.R` (or `.py`), that starts with three comment lines:
    ```
    # Question: <the question, as asked>
    # Date: YYYY-MM-DD
    # Commit: <short hash of the code repo's HEAD when it ran>
    ```
  - Its body calls library functions and adds only the one-off calculation. It prints its answer.
  - When you show the user the answer, say what question each number, table or figure answers and how to read it, in a sentence or two.
  - Its one-off values (a cutoff, a year) go in `analysis/explore/params.yml`, which needs no approval.
  - Files it writes go to `analysis/explore/out/`. Before writing there, run `git -C "${CLAUDE_PROJECT_DIR}" check-ignore -q analysis/explore/out/x`. If it exits 1, stop and ask to add `analysis/explore/out/` to `.gitignore`: outputs from the data can be large or sensitive.
  - Commit the script and the explore parameters in the code repo; never its outputs.
  - A result that will appear in the paper moves into the pipeline first, with its values moved into `analysis/params.yml`. An explore script is never the source of a paper number, nor is one through a declared input.
- **A change to the paper's pipeline:** change the library function that does that step, and its driver only where the call changes. A new step is a new library function, called from the driver of its stage. A new driver only for a new stage. Never save a copy (`_v2`, `_new`, `_fixed`), because git keeps the old version.
- **The run-all script:** one script (`analysis/run_all.R`, `run_all.py` or a Makefile) runs the pipeline in order, so a replicator runs one command; `new` writes a starting one. A run-all with another name, or more than one (a data build and the analysis), is named in `run_all:` in `.claude/research.yml`, so the map and the pre-commit check know what the pipeline runs. If the project has none, write one when the first driver is added, or stop and ask in a project that has many drivers already. It follows five rules; the code map checks 2 and 3 (its section "The run-all rules"), and the release will require them:
  1. **Complete:** everything the paper uses is made by a step it reaches, or is frozen or a declared input. A new driver goes into it.
  2. **The input check first:** in a project with `analysis/inputs.yml`, it runs the check (`analysis/check_inputs.R` or `.py`, or the project's own script of that name) before any step.
  3. **The numbers scripts last:** it runs each `analysis/numbers/make_numbers.*` after every step, so one run also rewrites `numbers.tex`. They need the project's own emitter (`"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-numbers` in a project made before kit 0.9, then `numbers_build` once).
  4. **A failure fails the run:** it exits non-zero when any step fails, whether it stops there or runs on and reports at the end.
  5. **No manual steps:** a download, an interactive step or hand-coding isn't a step; what it makes is a declared input or a frozen result. A declared input's own maker is a build that one command reruns, another repo or an outside source, never explore, scratch or archived code (retiring a script, below).
  The map reads as a step each script path written as a whole string (in a shell run-all, a whole word), resolved from the run-all's folder, in the text's order: a loop over a list runs the list where the list is written, so put the check before the list and the numbers lines after the loop. A `source()`d or imported file is setup, not a step. Write the check and numbers paths as whole strings (from the project root or the run-all's folder; `$ROOT/...` in a shell run-all): a path built in code isn't seen, and they are then reported missing. A line the map misreads as a step ends with `# run-all-ok: <reason>`, with the user's approval; it can only drop a line, never add one. A run-all that isn't R, Python or a `.sh` script (a Makefile) isn't checked.
- **Before a release:** `/kit:release` lists what stands in the way of a replication package (uncommitted work, results no pipeline file writes, data the package wouldn't hold, paths on this machine only, private material); its fixes are mostly ones this skill's rules already ask for.
- **Retiring a script:** first check that nothing the pipeline runs reads what it writes: the map lists files the pipeline reads but doesn't make, and the pre-commit check blocks a commit that deletes or archives a script while the pipeline still reads a file only it writes. Then `git mv` it into an `archive/` folder, so it is out of the pipeline and the map no longer counts it. A note saying it is retired is not enough. A result kept on purpose, because its inputs or its run can't be repeated, is declared frozen, with the user's approval: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" frozen.py add <file> --made-by <script> --why "<reason>"` records it in `analysis/frozen.yml` with its SHA-256; commit that file with the change, and the frozen file itself (`git add -f` if git ignores it), or a fresh clone won't have it. A file the pipeline starts from that git can't hold (large, restricted or case-level data another pipeline makes) is a declared input instead, with the user's approval. Its maker is a build that one command reruns with no manual steps (another pipeline, such as the project's data build), another repo, or a source a replicator gets (an agency's extract, a download); never explore, scratch or archived code, never the paper's own code (its library), and never from a file the paper's pipeline makes: such a step belongs in the paper's pipeline, or in a build of its own outside explore, scratch and archive folders. Its path stays a parameter, and `"${CLAUDE_PLUGIN_ROOT}/bin/kit" inputs.py add <param> --made-by "<the build that makes it>" --why "<what the paper uses it for>" --access "<how a replicator gets it, or restricted: <reason>>"` records it in `analysis/inputs.yml` with its SHA-256, size and date, and copies `analysis/check_inputs.py` and/or `.R` into the project; for a folder of files (the parameter names the folder), add `--files '<pattern> | ...'` naming the files in it the paper reads (`*` and `?` within a name, `**/` for any folders), and each one's SHA-256 goes in `analysis/inputs/<param>.sha256`, which is committed with the manifest and `.gitattributes`; commit those. The run-all script runs the check first, so a run stops on a missing or changed input; taking a new version is the user's decision, recorded with `inputs.py accept <param>` (or `--changed`) and a commit that says why. The pipeline reads a declared input and never writes it: the pre-commit check blocks a pipeline file that writes one. `inputs.py add` refuses a `--made-by` that names explore, scratch or archived code (a file or a folder), a script that runs such code, or a step of the paper's run-all; the map and the release audit also flag an explore script that writes a declared input, a maker that reads a file the paper's pipeline makes (or one only explore code makes), and a maker that calls the paper's library. Nothing clears these, neither `# input-ok:` nor `release_ok:`: the maker moves. In an R project, the archive folder also gets a `.renvignore` with the one line `*` (the pre-commit check blocks archived R code without it); then run `renv::snapshot()`, so `renv.lock` drops the packages only archived code used, and commit `renv.lock` with the move.

## 3. Parameters

- **Two files.** `analysis/params.yml` holds what the pipeline uses; `analysis/explore/params.yml` holds what quick questions use. A name lives in one file only, and pipeline code reads only the pipeline file.
- **The format** is a strict subset of YAML, which the project's readers parse without packages. One `name: value` per line, a lowercase name, and the comment line directly above saying what the value is and why:
  ```yaml
  # Smallest group the tables report; smaller groups are suppressed.
  min_group_size: 20
  # First and last year of the analysis panel.
  panel_years: [1990, 2019]
  # The cleaned analysis dataset, relative to the project root.
  analysis_data: 'data/analysis.parquet'
  ```
  Values are numbers, single-quoted strings (dates and paths always quoted), `true` or `false`, or a one-line list of numbers only or of strings only. No comment after a value: the comment goes on the line above. Paths are relative to the project root.
- **Reading them:** R: `source("analysis/params.R")` (by its path from the script's working folder), then `param("min_group_size")`. Python: put the project's `analysis/` folder on `sys.path`, `from params import param, param_path`, then `param("min_group_size")`. The readers find the parameter files from their own place, so a script may run from any folder in the project, and a missing `analysis/params.yml` is an error, as is an unknown name. Read a path with `param_path("analysis_data")`, which joins it to the project root, so it works from any folder; `param()` returns the path as written.
- **Choosing a value.** Before you choose or change a sample, a date, a cutoff, a unit or a method, search the decisions:
  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/kit" decisions.py --project "${CLAUDE_PROJECT_DIR}" find <words>
  ```
  It shows the decisions that still apply and the settings that name them. If none gives the value and the choice can change a result, ask the user: name the options and what each would mean. Then record the answer as a decision (`/kit:checkpoint`). If the work can go on meanwhile, mark your choice `(proposed)` and say so in the same message.
- **The mark.** In a project with `state/DECISIONS.md`, the comment of a new or changed pipeline value ends with a mark, in brackets before the full stop. The commit check refuses a value without one. A value that was there before needs a mark only when it changes. File paths, labels and the kit's own `table_*` settings need none.

  | Mark | When to use it |
  |---|---|
  | `(D-012)` | This decision gives the value. Read it first, and never name one that doesn't say it. |
  | `(proposed)` | You chose it, and the user hasn't approved it. They see it at each session's start and each checkpoint until they do. |
  | `(look)` | It changes only how a table or figure looks, or the words printed in it. |
  | `(technical)` | It can't change a result by more than noise or rounding: a seed, a timeout, a column's name, a checksum. |
  | `(fact)` | It has one right answer, such as the date a law took effect or a code in a data file. The comment says where it comes from: `source: ...`. A number taken from one study when another could have been used is a choice, so it needs a decision. |
  | `(moved)` | The value is old, and this commit only moves it out of the code or renames it. |

  ```yaml
  # Smallest branch in the sample, in visits a year (D-012).
  min_visits: 500
  # Rows of the first table: one per branch size (proposed).
  rows_by: 'size'
  # Code for a lost card, source: the loans codebook, page 4 (fact).
  lost_card: 9
  ```
- **Changing a pipeline value:** show the user the value before and after, with the scripts the map lists as its users. Then say which outputs are stale and rerun them. The value can stay under the decision it named only when that decision's text gives the new value.
- **Design settings are parameters too,** when they are strings the check can't see: the clustering variable, the kernel, an estimator option. Put them in the pipeline file and read them with `param()`.
- **Style is set once for the paper:** the look figures share and the `table_*` settings (`/kit:tables`). A figure or table gets its own entry only where it really differs, named for it, with a comment saying why, as an override of the paper-wide value, not a copy of every number an old script typed.
- **Labels:** the name a variable prints under, in tables and figures alike, is a `label_<key>` parameter, plain text, under the `# Labels` heading of `analysis/params.yml`, with a comment saying exactly what the variable is (`/kit:tables`). The prefixes `label_` and `texlabel_` are for labels only. Changing a label means rerunning every table and figure driver that reads labels.

## 4. The library

The library holds every step that produces a result in the paper, as functions:
- **Definitions:** loading, cleaning, sample restrictions, variable and outcome construction. Only the library reads the project's datasets. Scripts may read result files (a numbers source, a figure's data) through `param()`.
- **Analysis:** estimation, robustness checks, simulations, and the computation behind each number the paper reports.
- **Reported quantities:** how each is computed, such as a minimum detectable effect, a rejection rule or the significance stars.
- **Outputs:** the code that builds each table and each figure. A driver calls it with the results and the output path. A table layout has one function, extended with arguments rather than copied for each table.

Functions that define data or compute a reported quantity get a test when they are written; the rest get one when they are changed.

Then:
- **One function per analysis sample.** Its settings are arguments. In a library folder they may default to `param()`: `paper_sample <- function(d, window = param("paper_window"))`. In a package they are plain arguments (`paper_sample <- function(d, window)`), and the calling script passes `paper_sample(d, window = param("paper_window"))`. A test pins its row count on a small fixture. Scripts narrow the sample further only in an explore script that says why.
- **One definition per concept.** Named variants (a long and a short window) sit beside the main one, as parameters, arguments or entries. A function takes the population it is computed on as an argument, and never assumes one.
- **A one-off calculation** stays in its explore script. When it comes to feed the paper, or a second script needs it, it moves into the library with a test, and the scripts call it.
- **A function that nearly does the job** is extended, for example with an argument, rather than copied into a sibling.
- **Promoting code into the library** (a one-off that now feeds the paper, or a function moved out of a script):
  - find the closest library function first: the map's list, and `--files` on the new code, which lists near copies;
  - when one does the same job, make what differs an argument (a column, a cutoff, an optional step), and have every caller use it;
  - name the function after its concept (`group_mean(x)`), not its case (`mean_of_three`);
  - when the copies give different results today, stop and ask which definition is right: that's a question about the definition, not a refactor.

  The check compares a new library function with every other one once local names and typed values are set aside, and blocks a near copy. A real difference ends the definition line with `# distinct: <reason>`, which review sees.

  Moving an old figure or table onto the paper's style may change how it looks: show the user before and after renders for approval, instead of requiring the outputs to stay identical. Result files (CSVs, numbers, a table's values) still must not change.

  **Before-and-after checks** (a snapshot of outputs, macros or renders taken to show a change leaves results as they were) go in `state/checks/<YYYY-MM-DD>-<topic>/`, which git ignores, or in your scratch space; never in a new folder beside the project. A project made before kit 0.8 adds `state/checks/` to its `.gitignore`. Write the comparison's result in the commit message ("outputs identical to the snapshot", or what changed and why), and delete the snapshot once the user has accepted the result.
- **Changing a definition** (a library function, a parameter, or an entry in the project's own file of outcomes, samples or specifications): first find every user. One name can feed two outputs that need different definitions.
  - A function: the map's `callers` count (calls from other files), then a search for `name(`.
  - A parameter: the map's `used in N` count (it names three), then a search for its quoted name.
  - An entry in the project's own file: search for the column or condition being changed. That finds every entry holding it, including ones you mean to leave alone, but not their users. Then search the code, the parameter files and the entries file itself (an entry can build on another) for each entry's quoted name.
  - A script that loops over the entries, picks them by a field, or builds a name in code uses every entry it could pick: read what it selects.
  - A user that is a library function passes the change on to its own callers, up to the scripts that write outputs.

  For each user, say whether it should follow the change. When one needs the old definition, stop and ask; keeping both means two named variants (one definition per concept, above). Then run the users' tests, and tell the user which outputs are now stale.
- **Two builders that must coexist,** such as a legacy panel kept for one output, get a test that they agree: keys, row counts and key columns.
- **Scripts never assign to library variables;** they pass arguments.
- **A package (`pkg/`)** can't read the project's parameter files, because it must work outside the paper. Its functions take values as arguments, which the calling scripts pass with `param()`; a number in package code is a named constant or a function default, never typed inline, and package code never calls `param()`. The check enforces both.
- **Tests** go where the project keeps them. If it has none, stop and ask.
- **An R library folder** is loaded by one file: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-loader <folder>` writes and commits `<folder>/load.R`, which sources every `.R` file in the folder except tests (`test_*.R`, `test-*.R`). Scripts start with `source("analysis/params.R")` and then `source("<folder>/load.R")`, each by its path from the script's working folder. Library files hold definitions only, and never source each other: R finds the functions a body calls when it runs, so the order doesn't matter. Read a data path with `param_path()`, as an argument default (`load_survey <- function(path = param_path("survey_data"))`), so a test can pass a small file.

## 5. Methods and settings

- Estimators, standard errors, the bootstrap, regression discontinuity and event-study designs, regression tables and plots use a package the project already has. If none does the job, propose a well-established one, then install it with renv or uv and commit the lockfile (`/kit:numbers`, "Packages the scripts need").
- Write a method by hand only when no package does the job, with a comment saying why.
- Pass every option that matters explicitly, from the parameters. Never leave a substantive choice to a package default: two calls that differ only in a default run different estimators.
- Each paper table or figure has one script that writes it. Results in prose are macros (`/kit:numbers`).

## 6. Before showing the code

Run the map on the files you changed or added:
```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" code_map.py --project "${CLAUDE_PROJECT_DIR}" --files <changed files>
```
It lists the typed values on the changed lines, repeats, near copies, paper outputs with several writers, and direct reads of the library's data. Fix each one the change introduced, or say why it stays. The map keeps no baseline, so judge what is new from the change's diff. The pre-commit check will block the typed values and the functions in pipeline scripts that the map listed, and a new library function that nearly copies another library function. It compares library code only and blocks from 90% alike; the map also lists scripts' functions, from 80%, for you to judge.

**When a commit is blocked** with `code gate: N findings`, each line names a file and a line. For a typed value, with a hint when it is already a parameter: move it into the right parameter file, or end the line with `# literal: <reason>` when it can't be a parameter. For a function defined in a pipeline script: move it into the library and call it from the script; if the project has no library yet, stop and ask where it lives. For a near copy (`f() is a near copy of g()`): merge it into `g()` with an argument for what differs and call that; when the two give different results, stop and ask which definition is right. For a code rule (`comment history`, `reference`, `commented-out code`, `version suffix`, `settings word`, `missing description`, `nesting` or `table LaTeX`): change the line as its finding says (section 7). A real exception ends the line with `# allowed: <reason>`, or `# literal: <reason>` for a settings word. For `not formatted`: run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" format <file>` and stage it again. For `<folder>/.renvignore:1:`: add that file with the one line `*` (the finding prints the command), stage it (a commit of named paths names it too), and run `renv::snapshot()` as for retiring a script. For a parameter: a `param()` name that neither file has is added to the right file with its comment (or the typo fixed); pipeline code reads only `analysis/params.yml`, so a value it takes from the explore file moves there, with approval; package code takes the value as an argument instead of calling `param()`. A format problem in either parameter file blocks every commit until it is fixed (section 3). For `setting <name>`: give its comment the mark it needs (section 3), and when it names a replaced decision, name the one that applies now. For a line of `state/DECISIONS.md`: finish the list of what rested on the earlier decision (`/kit:checkpoint`, "A change of mind"). For `<script>:1: leaves while <reader> reads <file>`: the script made a file the pipeline still reads, and nothing left in the pipeline makes it. Ask the user which fix applies: keep the script, move the writing into a script the pipeline runs, or declare the file frozen with the printed `frozen.py add` command and stage `analysis/frozen.yml` (or, for data git can't hold, a declared input). If none fits, stop and ask. For `<file>:<line>: writes <param>'s file, a declared input`: the pipeline makes a file declared as made elsewhere; ask the user whether the input is really the pipeline's own output (then drop it from `analysis/inputs.yml`), the code writes to the wrong path, or the write is legitimate (the file is the input's maker under another name), in which case the line ends with `# input-ok: <reason>`, with approval. A string that is only an extension (`".csv"`, `"*.csv"`) is not flagged, so a name built in code is fine. Never commit with `--no-verify`.

## 7. Comments and names

The kit's code rules are in `${CLAUDE_PLUGIN_ROOT}/scripts/code_rules.yml`. The commit check refuses eight of them on the lines a commit adds or changes. While you write, a reminder stops you once for each. The review checks the other rules.

- **Descriptions.** A new script opens with comment lines that say what it reads, what it writes, and which tables and figures it makes. A new function has a comment directly above it, or a docstring. The comment gives what goes in, what comes out, and the units. A script's `main()` needs none, and a quick question's three header lines count.
- **Other comments** say why the code is as it is. They never say what it does.
- **Style.** Comments are short, plain sentences, one idea each. Don't chain clauses with semicolons.
- **No history.** Dates, approvals, reviews, plan steps and what changed go in the commit message. A year in a citation, a date after "accessed", and a date in the data written with its month name (January 1, 2016) may stay.
- **References.** The number of a decision or a claim, or the name of a plan, spec or note, goes in brackets of its own, right after the reason and on the same line: "the window ends in June, before the new form (D-125)". The replication package leaves the brackets out, so the comment must make sense without them. Don't put a reference in an R function's help comments (`#'`) or in text the code prints.
- **Literal words.** Comments and names use the paper's words for each sample, comparison and estimate, in their literal sense. No figurative or vague phrase, and no label that only the authors use. Write "stores open on Sundays against stores closed on Sundays", not "the clean comparison".
- **No commented-out code.** Git keeps the old version.
- **No table LaTeX,** once the project has the kit's `plain_tables` file. A function returns a plain table and its layout, and `write_plain_table()` writes the LaTeX (`/kit:tables`).
- **Names.**
  - Use full words, or a short form from the kit's list or the project's.
  - A function's name is a verb. A true or false value's name is a question (`is_released`).
  - Two related names say how they differ.
  - No version suffixes (`_v2`, `_new`, `_old`, `_tmp`, `_final`, `_bak`). A variant is an argument or a parameter (one definition per concept, section 4).
- **Settings words.** A unit of time that sets a calculation (a day, week, month, quarter or year, or a pandas code such as `"Q"`) goes in the parameter file.
- **Nesting.** No line is more than five levels deep. Move the inner part into a function.
- **Formatting.** In a project with the formatter settings files (`air.toml`, `ruff.toml`), run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" format <file>` on a new file before committing.
- **The project's lists** go under `code:` in `.claude/research.yml`: `short_forms` (its own abbreviations), `fixed_names` (names used outside the code, such as a saved file's columns or a YAML key, which are never renamed), `settings_words` (more units) and `reference_marks` (the letters before the numbers of the project's own records, such as `R-`). Add an entry when the work needs one. The review sees each new entry in the commit.
- **Exceptions.** A real exception ends the line with `# allowed: <reason>`, or `# literal: <reason>` for a settings word. The reason says why the rule doesn't fit. Review lists every new one for the user.

## 8. Cleaning up existing code

A cleanup changes the layout, comments, names, typed numbers and table code of the scripts the paper runs. The paper's results stay the same, and `"${CLAUDE_PLUGIN_ROOT}/bin/kit" cleanup.py` checks that. Each command below takes `--project "${CLAUDE_PROJECT_DIR}"`.

1. **List.** `cleanup.py list` counts what the code rules find, by step. Give the user the counts and the files with uncommitted changes, which you skip. Stop if an analysis is being redesigned or rerun, because the checks compare with today's results.
2. **Layout.** If the formatting check is off, ask the user before turning it on (`scaffold.py add-format`). `cleanup.py layout` then formats the files in one commit, after checking that each is still the same code.
3. **Comments.** Rewrite them by section 7. Dates, approvals and reviews go in the commit message. Commit without asking once `cleanup.py same` passes.
4. **Names and typed numbers,** in batches. Show the user each batch before you change it: every old name with its new one, and every number with its parameter's name and comment. If two versions of a function give different results, show both results.
   - Before a rename, search for the name outside the code: columns of saved files, objects in `.rds` files, YAML keys, the manuscript's macros, and strings (`get()`, `do.call()`, `d[["x"]]`). A name used there stays as it is and goes in `fixed_names`.
   - After the change, run `cleanup.py rerun <script>...`. It runs the scripts with the old code and the new in two copies of the project, compares the results, and lists the changed lines that didn't run. Without a script, it names the scripts that use the change. Tell the user which of them you didn't run.
5. **Tables,** one at a time, by `/kit:tables`. After `rerun`, show the user the table before and after, with its caption and notes. The new table replaces the old one after the user's yes.
6. **Changed lines that didn't run.** Add a script that runs them to the `rerun` command. If the project has none, write a short one in `state/checks/` that calls the function on invented data and prints the result. If you can't, put the old line back and tell the user.
7. **Mistakes.** If you find a mistake in the results, report it to the user and fix it in its own commit, outside the cleanup.
8. **Commits.** Commit each batch before you start the next, with the check's last line in the message.

## Pre-send checks
- [ ] The map was read before writing, and every library function and parameter that fits is used?
- [ ] (hard rule) No typed number, date or path on a changed line, unless it ends in `# literal: <reason>`?
- [ ] (hard rule) No function defined in a pipeline script; the drivers only read parameters, call the library and write outputs?
- [ ] New values are in the right parameter file, each with its comment and its mark, and the user knows of each choice that can change a result?
- [ ] A quick question is a dated explore script with its three header lines, and no script is a copy of another?
- [ ] Every step that feeds the paper is a library function; definitions and reported quantities have tests; each sample is one function; a new driver is in the run-all script?
- [ ] No new library function nearly copies another; what differs between them is an argument?
- [ ] No method written by hand where a package does it, and no substantive option left to a default?
- [ ] The map's `--files` check shows nothing the change introduced, or each item is explained?

## Done when
- [ ] The pre-send checks pass.
- [ ] The library's tests pass, and so do the tests of every user of a changed definition.
- [ ] The code and the parameter files are committed in the code repo, and explore outputs are not.
- [ ] For a change to 2+ code files, `/kit:review` has run.

## Stop and ask
- The map's summary says `library: none`, or warns that git ignores library code.
- `analysis/explore/out/` isn't ignored by git, and the script needs to write a file.
- A choice can change a result and no decision gives it, or a library change would alter numbers already in the paper.
- A changed definition has a user that needs the old one.
- The project has nowhere for tests.
- The map or the check exits 2.
- A cleanup's check doesn't pass, or its last line says the user has to see the results.
