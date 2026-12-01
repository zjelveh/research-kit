---
name: release
description: Use when preparing a replication package for a research-kit project, asking what stands in the way of one, or fixing a line the release audit lists.
---

# Release

A replication package is the project's code at its last commit, without the working material, plus the paper's tables, figures and `numbers.tex` as the results a rerun must reproduce, with a README a replicator follows. A release is the user's decision, and the kit never uploads or deposits anything. This version of the kit has the first step, the audit: everything that stands in the way of a package, one line each with its fix. Building the package and rerunning it from a clean copy come in later kit versions.

## The audit

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" release.py audit --project "${CLAUDE_PROJECT_DIR}"
```

It reads text and git and runs nothing. It prints `release: ready`, or `release: N to fix before a release` with the lines under a heading per kind, then notes. Exit 0 ready, 1 not, 2 an error. Show the user the list; it is the project's to-do list for a release, and most fixes are theirs to choose.

## The lines and their fixes

- **The tree.** Uncommitted changes to files the package would hold (the package is the last commit): commit them, with the user's agreement, or set them aside. A file the pipeline runs that the last commit lacks: commit it. A result not committed in the paper clone: commit it there.
- **The run-all.** No run-all, or a rule it breaks (`/kit:code`, the run-all bullet): fix the run-all.
- **The results.** The manuscript is followed from its main files through `\input`, `\include`, `\subfile` and `\includegraphics`, wherever the files sit. A file the paper includes that no pipeline file writes is a line: make it in the pipeline (`/kit:tables`, `/kit:figures`), or, when it can't be remade (drawn by hand, from a run that can't be repeated), ask the user whether to keep it as it is, with `release_ok:` (below). An include the kit can't follow: write its path out. A table or figure outside the project and the paper clone: move it into the paper. A leaf `.tex` that is part of the text, not a result: add it to `lint.paper.globs` in `.claude/research.yml`. A `numbers.tex` from before kit 0.9: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-numbers`, then `numbers_build`.
- **The data.** A file the pipeline reads that the package won't hold: declare it, with the user's approval (`"${CLAUDE_PLUGIN_ROOT}/bin/kit" inputs.py add <param> ...`, `/kit:code`), or track it if git may hold it. A path typed in the code moves into `analysis/params.yml` first. Files read through filename templates in one folder come as one line with one command: declare the folder with the patterns of the files the paper reads (`inputs.py add <param> --files '<pattern> | ...'`, a folder input). A path on this machine only (absolute, or under the home folder): declare the file it names, or the folder with `--files`, or make the path one inside the project; a folder whose files the paper reads are declared already is cleared with a reason; a program (an interpreter) is found by the code instead (on the PATH), or the line is cleared with a reason.
- **The package's contents.** A file the pipeline runs or reads that the package would leave out (an explore, scratch or archive folder, `docs/`, `release_exclude:`): move it into the pipeline's own folders, with the user's agreement, or change `release_exclude:`.
- **The environment.** An R package the code loads that `renv.lock` lacks: install it and run `renv::snapshot()`. A package from a source a replicator can't reach (`Local`): install it from CRAN, GitHub or r-universe. Python modules from outside the standard library while `uv.lock` locks nothing but the project: add them with `uv add`, after asking how the user runs the Python steps (another environment, such as conda, may hold them).
- **The parameter reader.** An older kit copy of `analysis/params.R` or `params.py`: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-params` refreshes it.
- **Leaks.** A credential: tell the user at once, naming the file and line only, never the value; it must leave the files, and since git history keeps it, the key must be revoked; that is the user's to do. A home folder path or an email address: take it out, leave the file out of the package (`release_exclude:`), or clear the line.

## Clearing a false line

Only with the user's approval, as with `# literal:`: end the code line with `# release-ok: <reason>` (`% release-ok: <reason>` on a manuscript's include line); for a parameter in `analysis/params.yml`, put `release-ok: <reason>` in its comment line above, never on the value's line, which the format keeps bare; or, for a file, add it to `release_ok:` in `.claude/research.yml` with the reason (an include the kit can't follow is keyed by its text). A paper file cleared this way goes into the package as a result kept from an earlier run. A credential can't be cleared. Working material the kit can't know (a project's own notes, delivery archives, apps) goes in `release_exclude:`, a list of globs as `.gitignore` reads them.

## The notes

Not lines, but worth telling the user: pipeline files that call git (a package has no history, so the call gets nothing); files the package would keep that no pipeline file runs or reads, by folder (candidates for `release_exclude:`); tracked files the pipeline makes, which the rerun will delete before running; R packages from GitHub or r-universe, whose sources must stay online.

## Done when

- [ ] The audit ran and the user saw its list.
- [ ] Each fix made was one the user chose; each `release-ok` or `release_ok:` was approved.
- [ ] A credential the audit named was reported to the user by file and line only.

## Stop and ask

- Before declaring an input, tracking data, moving a script, or clearing a line.
- When a fix would change what the pipeline makes, or a result the paper reports.
- When the audit stops with an error.
