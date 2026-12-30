---
name: release
description: Use when preparing a replication package for a research-kit project, asking what stands in the way of one, or fixing a line the release audit lists.
---

# Release

A replication package is the project's code at its last commit, without the working material, plus the paper's tables, figures and `numbers.tex` as the results a rerun must reproduce, with a README a replicator follows. A release is the user's decision, and the kit never uploads or deposits anything. There are four steps: the audit, everything that stands in the way of a package, one line each with its fix; the build, which writes the package once the audit is clean; the fresh reader, a second Claude that reads a draft of the package and lists what it can't follow; and the check, which reruns the package from a clean copy and compares what it makes with the paper's.

## The audit

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" release.py audit --project "${CLAUDE_PROJECT_DIR}"
```

It reads text and git and runs nothing. It prints `release: ready`, or `release: N to fix before a release` with the lines under a heading per kind, then notes. Exit 0 ready, 1 not, 2 an error. Show the user the list; it is the project's to-do list for a release, and most fixes are theirs to choose.

## The lines and their fixes

- **The tree.** Uncommitted changes to files the package would hold (the package is the last commit): commit them, with the user's agreement, or set them aside. A file the pipeline runs that the last commit lacks: commit it. A result not committed in the paper clone: commit it there.
- **The run-all.** No run-all, or a rule it breaks (`/kit:code`, the run-all bullet): fix the run-all.
- **The results.** The manuscript is followed from its main files through `\input`, `\include`, `\subfile` and `\includegraphics`, wherever the files sit. A file the paper includes that no pipeline file writes is a line: make it in the pipeline (`/kit:tables`, `/kit:figures`), or, when it can't be remade (drawn by hand, from a run that can't be repeated), ask the user whether to keep it as it is, with `release_ok:` (below). An include the kit can't follow: write its path out. A table or figure outside the project and the paper clone: move it into the paper. A leaf `.tex` that is part of the text, not a result: add it to `lint.paper.globs` in `.claude/research.yml`. A `numbers.tex` from before kit 0.9: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-numbers`, then `numbers_build`.
- **The settings.** A setting that is still `(proposed)`, or an open question about an earlier decision: ask the user (`/kit:checkpoint`, "What waits for the user"). A change a decision asks for: make it, and rerun what it affects. A setting that names a decision the file doesn't have: name the right one. A note counts the settings without a mark, which need no fix.
- **The data.** A file the pipeline reads that the package won't hold: declare it, with the user's approval (`"${CLAUDE_PLUGIN_ROOT}/bin/kit" inputs.py add <param> ...`, `/kit:code`), or track it if git may hold it. A path typed in the code moves into `analysis/params.yml` first. Files read through filename templates in one folder come as one line with one command: declare the folder with the patterns of the files the paper reads (`inputs.py add <param> --files '<pattern> | ...'`, a folder input). A path on this machine only (absolute, or under the home folder): declare the file it names, or the folder with `--files`, or make the path one inside the project; a folder whose files the paper reads are declared already is cleared with a reason; a program (an interpreter) is found by the code instead (on the PATH), or the line is cleared with a reason. A line about a declared input's maker (`made_by` names explore, scratch or archived code or a step of the pipeline; an explore script writes the input; the maker reads the paper's own outputs or explore output, or calls the paper's library) is never cleared: the maker moves into a build that one command reruns, outside explore, scratch and archive folders, or the step into the paper's pipeline (`/kit:code`); ask the user which.
- **The package's contents.** A file the pipeline runs or reads that the package would leave out (an explore, scratch or archive folder, `docs/`, `release_exclude:`): move it into the pipeline's own folders, with the user's agreement, or change `release_exclude:`. The package leaves out each table's plain numbers (the CSV of unrounded numbers that `write_plain_table()` writes), except a file declared frozen. When a pipeline file reads plain numbers that the pipeline doesn't write at that path, change it to read the table's results, or the plain numbers where the pipeline writes them now. If no script reads the file, delete it. When a different CSV is at the path where a table's plain numbers go, rename that CSV, or change `table_numbers_folder`, with the user's approval.
- **The comments.** What a replicator can't look up or doesn't need. Rewrite these comments by section 7 of `/kit:code`, and show the user the old and new wording in batches. Then run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" cleanup.py same --project "${CLAUDE_PROJECT_DIR}"`, which checks that the code is still the same.
  - **A reference in a comment** (a decision, a claim, a plan, a spec or a note): write the reason in plain words and put the reference in brackets of its own after it, or take the reference out. If the comment gives no reason, find it in `state/DECISIONS.md` or the paper, or ask the user. Never make one up. In files other than R, Python and YAML, take the reference out, since the build doesn't change those files.
  - **A reference in text the code prints, or in a setting's value:** take it out. An output can change, so follow section 8 of `/kit:code`.
  - **A date, an approval or a review:** take it out, since the commit message has it. Write a date in the data with its month name.
  - **Tests, and files the paper doesn't use,** have one line per folder. Ask the user whether to leave them out of the package (`release_exclude:`) or to take the references out.
- **The environment.** An R package the code loads that `renv.lock` lacks: install it and run `renv::snapshot()`. A package from a source a replicator can't reach (`Local`): install it from CRAN, GitHub or r-universe. Python modules from outside the standard library while `uv.lock` locks nothing but the project: add them with `uv add`, after asking how the user runs the Python steps (another environment, such as conda, may hold them).
- **The parameter reader.** An older kit copy of `analysis/params.R` or `params.py`: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-params` refreshes it.
- **Leaks.** A credential: tell the user at once, naming the file and line only, never the value; it must leave the files, and since git history keeps it, the key must be revoked; that is the user's to do. A home folder path or an email address: take it out, leave the file out of the package (`release_exclude:`), or clear the line.

## Clearing a false line

Only with the user's approval, as with `# literal:`: end the code line with `# release-ok: <reason>` (`% release-ok: <reason>` on a manuscript's include line); for a parameter in `analysis/params.yml`, put `release-ok: <reason>` in its comment line above, never on the value's line, which the format keeps bare; or, for a file, add it to `release_ok:` in `.claude/research.yml` with the reason (an include the kit can't follow is keyed by its text). A paper file cleared this way goes into the package as a result kept from an earlier run; `release_ok:` clears that line, never a leak in the file, which needs `% release-ok:` on its own line. A contents line ("run by the pipeline, but the package leaves it out", "read by ...") is cleared by `release_ok:` keyed by the file's path or by the name the code writes, or, for a read, by `# release-ok:` on each reader's line; the build still leaves the file out (a cleared run-all step is listed as "(not in the package)"), and the clean rerun shows whether the package needed it. A credential can't be cleared, nor can the tree, the environment (but for `# release-ok:` on an import line), `release_exclude:` lines or results outside the project. Working material the kit can't know (a project's own notes, delivery archives, apps) goes in `release_exclude:`, a list of globs as `.gitignore` reads them.

## The notes

Not lines, but worth telling the user: pipeline files that call git (a package has no history, so the call gets nothing); files the package would keep that no pipeline file runs or reads, by folder (candidates for `release_exclude:`); plain numbers no pipeline file writes (delete the file, or have the run-all run the script that writes the table); tracked files the pipeline makes, which the rerun will delete before running; R packages from GitHub or r-universe, whose sources must stay online.

## The README's source: `REPLICATION.md`

The package's README comes from `REPLICATION.md` at the project's root, which the authors own and commit. Its sections follow the Social Science Data Editors' template README. Five of them hold a one-line placeholder, `<!-- KIT: software -->`, `inputs`, `programs`, `instructions` and `outputs`, which the build fills from the project's files in the package only; the project's file never changes on a build. Every other section opens with `<!-- fill: <what to write> -->`: draft each from what the project knows (the paper, `CURRENT_STATE.md`, the run logs), show the user, and delete the marker once they agree. The licences, the rights statement, data citations, runtime and hardware are the user's to confirm; never guess them. Keep each placeholder exactly once.

## The build

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" release.py build --out <new folder outside the project> --project "${CLAUDE_PROJECT_DIR}" [--draft]
```

It runs the audit and refuses on any line, on a section of `REPLICATION.md` still to fill, a placeholder missing or repeated, or uncommitted changes to `REPLICATION.md` (it reads the last commit). Without `REPLICATION.md` it writes the kit's template into the project and stops (`release.py audit --write-readme` does the same at any time, and never overwrites a file): fill it, with the user, and commit it. `--draft` builds anyway, listing what to fix at the top of the README, from the working copy of `REPLICATION.md` (or the template, writing nothing in the project), and is the way to show the user what the package will look like. A credential refuses even a draft.

The build reads every file it will write (from the last commit's files themselves, so `.gitattributes` export rules don't apply) and scans it before anything reaches disk; it then writes the package in a folder beside `--out` and renames it into place. A credential refuses even a draft and nothing is written; a home folder path or an email address refuses a release build and is listed, by place, at a draft's top. A file name is scanned too. Text is read as UTF-8 or UTF-16; the members of a `.gz` or `.zip` are read as text up to 20 MB; a big text file is read in chunks; every file the scan can't read (binary, an archive too big or encrypted) is named in the build's output and at a draft's top, for the user to check by hand. Standard credential files (`.Renviron`, `.netrc`, `.pypirc`, `.npmrc`, `.envrc`, `*.pem`, `*.key`, `*.p12`, `id_rsa*`) are left out by name. A build stopped midway leaves nothing behind; a folder an older interrupted build left is removed at the next one, which says so. `<out>.unused.txt` must not exist before the build.

The build leaves out the brackets of references in comments, such as "(D-125)", and checks that the code is the same without them. The project's files don't change. `<out>.comments.txt`, beside the package, has each changed comment before and after. Read it, and reword a comment in the project if it reads badly without its brackets.

The package holds:

- the code repo's last commit, without the working material (as the audit says), the tables' plain numbers and `release_exclude:`;
- the paper's results, from the paper clone's last commit, at their paths;
- `README.md`, from `REPLICATION.md` with the kit's parts written and every marker dropped;
- `numbers_sources.md`, each number the text cites with its value, source and script, read from `numbers.tex`;
- `release.json`, what the fresh reader and the clean rerun need: the results, the run-all commands, the inputs, the scripts in the order they run, and the settings files they read.

It prints what it left out by rule and the package's size, and lists the kept files no pipeline file uses (candidates for `release_exclude:`) in `<out>.unused.txt`, beside the package. A run-all that takes arguments gets them from `run_all_args:` in `.claude/research.yml` (the run-all's path, then its arguments as one string), for the README's instructions and the rerun. Read the README with the user before anything leaves the machine; depositing the package is theirs to do.

## The fresh reader

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" release.py read <package> --project "${CLAUDE_PROJECT_DIR}" [--model <model>] [--resume <folder>]
```

A second Claude reads the package the way a replicator would. It has the package's code, settings and README and the paper's LaTeX source, and no other file of the project. For each script the paper runs, it says in one sentence what the script does. It lists each place where it can't tell what the code does or why, and each place where a comment or the paper says one thing and the code does another.

1. Fix the audit's lines under "The comments" first, so that the reader doesn't report them again. Then build a draft.
2. Ask the user before you run it, since it uses their Claude plan. Tell them how many scripts it will read.
3. Run it in the background. It prints the folder of its report, `notes/reviews/<time>-reader-<commit>/`. If it stops, `--resume <folder>` goes on from there. Exit 0 complete, 2 a usage or project error, 3 `claude` missing or not signed in, 4 interrupted or timed out, 5 failed or incomplete.
4. Read `report.md`, and check each place against the code and the paper before you show it to the user. The reader can be wrong.
5. Show the user the sentences on the scripts, then the places in batches, each with the fix you propose:
   - **No reason given:** find the reason in `state/DECISIONS.md` or the paper, or ask the user. Never make one up.
   - **A term, a vague phrase or a name:** use the paper's words (section 7 of `/kit:code`). Section 8 has the steps for changing a name.
   - **A number that doesn't match the paper:** correct the comment, or name the table by its title.
   - **The code and the paper disagree:** ask the user which one is right. Don't change either one yourself.
6. Commit the fixes and build again. Ask the user whether to run the reader once more.

## The check

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" release.py check <package> --project "${CLAUDE_PROJECT_DIR}" [--work <new folder outside any git repo>] [--link-inputs]
```

Run it with the user's agreement, when the inputs are on the machine and there is time: it runs the whole pipeline (hours for some projects) and restores the locked packages, which needs the network. Run it in the background (the Bash tool stops a foreground command after 10 minutes), or ask the user to run it in a terminal they keep open, such as tmux; Ctrl-C, or closing that terminal, stops the run's processes and leaves a partial report marked interrupted. It first checks every declared input, from the package's own `params.yml` and `inputs.yml`: each must be where the project (or, for an absolute path, the machine) has it, none may leave the project (`../`) or be in the package, and there must be room for the copy; any of these stops the check before anything is made. It then copies the package into `--work` (by default a new folder beside the package, which must not be inside a git repo, since a package has no history, nor have a `:` in its path), deletes the results the build recorded (but those kept by `release_ok:`) and the tracked files the pipeline makes, so nothing is reused, and copies in each declared input that lives inside the project: a folder input becomes a real folder holding only the files its listing names, so a stale or undeclared file beside them is never seen, and a run that clears the folder can't touch the project's files. A copied file that isn't the version the package declares is noted. For inputs too big to copy, `--link-inputs` links them file by file instead: a write through a link then reaches the project's real file, and the check fails if a declared input's checksum changed. An absolute input is read where it is (its checksum is checked before and after too). The environment is clean: no repo above the copy, no git prompts, no user site or library paths, no inherited `UV_*` or `RENV_*` settings, fresh renv and uv caches, no `GITHUB_PAT` or `GH_TOKEN` for the restore (a replicator lacks them), and none of the run switches the pipeline reads. Then `renv::restore()` and `uv sync --locked`, and each run-all with its `run_all_args:`, logged to `<work>/release_check.log`. At the end it says how big `<work>` is; its `package/` and `.cache/` can be deleted once the report is read.

The report, `<work>/release_check.md`, compares with the package's results: `numbers.tex` byte for byte, naming each macro whose value differs or that only one side has; each table same (or same but for `%` comment lines and line endings, which counts as a match), differs or not made; each figure made or not (an empty file is not made; figures differ in their metadata, so they are not compared). The tables' plain numbers aren't compared, since their last digits can differ between machines; the tables contain every printed number. It also lists what changed in the project while it ran (`git status` of the code repo and the paper clone, each changed file's content hashed before and after) as a note: by the run, or by the user's own work meanwhile. Its verdict starts "Not a clean rerun" for a draft package or a skipped restore. Exit 0 when the run succeeded, `numbers.tex` and every table match and no declared input changed; 1 otherwise; 2 when it couldn't start or was interrupted.

Reading it with the user:

- **A table that differs** is stale in the paper (the code now makes something else; rerun its script and commit the new table, with the user's agreement) or the code isn't deterministic (a seed, a thread count, a date; find what varies).
- **A number that differs** is the same: a stale `numbers.tex` (rerun the numbers scripts) or a result that moved. Never edit `numbers.tex` by hand.
- **Not made**: the pipeline no longer makes a result the paper uses. Rule 1 of the run-all rules (`/kit:code`).
- **The run failed**: the log names the step. A missing package, a path that only exists on this machine, or a step that needs something the package doesn't hold is a release problem to fix in the project, then rebuild.
- **Declared inputs the run changed**: the run wrote through a linked or absolute input. Stop and ask; the pipeline should read inputs, never write them.
- **Changed in the project while the check ran**: a note. If the user didn't make the change, the run wrote into the project (an absolute path into it): stop and ask.

## Done when

- [ ] The audit ran and the user saw its list.
- [ ] Each fix made was one the user chose; each `release-ok` or `release_ok:` was approved.
- [ ] A credential the audit named was reported to the user by file and line only.
- [ ] For a build: `REPLICATION.md`'s sections were written with the user, and the user read the built README.
- [ ] For a build: you read `<out>.comments.txt`, and no comment reads badly.
- [ ] For the fresh reader: the user agreed to run it and saw each place you confirmed. Each reason you added came from the project's records, the paper or the user.
- [ ] For a check: the user agreed to run it, and read its report; each difference was explained or fixed, and the package rebuilt after a fix.

## Stop and ask

- Before declaring an input, tracking data, moving a script, or clearing a line.
- When a fix would change what the pipeline makes, or a result the paper reports.
- Before writing a licence, a rights statement, a data citation, a runtime or a hardware description into `REPLICATION.md`.
- Before running the fresh reader.
- When the fresh reader finds that the code and the paper disagree.
- When the audit, the build, the fresh reader or the check stops with an error, or the check names a change in the project.
