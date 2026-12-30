# Replication

This page covers how the kit audits a project for release, builds the replication package, has a second Claude read it, and reruns it from a clean copy. Back to the [front page](../README.md).

## `/kit:release`

Use `/kit:release` before a submission, or to see how far a project is from a release. It lists what stands in the way of a replication package, one line each with its fix, and helps fix them with your approval. Then it builds the package, has a second Claude read it, and reruns it.

| Step | Command | What it does |
|---|---|---|
| [Audit](#the-audit) | `kit release.py audit` | Lists every reason the project can't be released yet |
| [Build](#the-build) | `kit release.py build --out <dir>` | Writes the package to a new folder outside the project |
| [Fresh reader](#the-fresh-reader) | `kit release.py read <package>` | A second Claude reads the package and lists what it can't follow |
| [Check](#the-check) | `kit release.py check <package>` | Reruns the package from a clean copy and compares its tables and numbers with the paper's |

## The audit

`kit release.py audit` (or `/kit:release`) reads the project's text and git, and runs nothing. It lists every reason the project can't be released yet, under a heading per kind, each line with its fix.

| Heading | What it lists |
|---|---|
| The tree | Uncommitted changes to files the package would hold, pipeline files the last commit lacks, results not committed in the paper clone |
| The run-all | A run-all rule broken |
| The results | Each table and figure the manuscript includes that no pipeline script writes, and a `numbers.tex` that doesn't come from the standalone emitter |
| The settings | Settings you haven't approved, open questions about earlier decisions, and changes a decision asks for that haven't been made |
| The data | Files the pipeline reads that the package wouldn't hold (not tracked, made, frozen or declared), and paths that exist only on this machine |
| The package's contents | Files the pipeline runs or reads that the package would leave out |
| The comments | Decision numbers, plans and notes that a replicator can't look up, and dates and approvals |
| The environment | R packages missing from `renv.lock` or from a source a replicator can't reach, and Python modules no lockfile records |
| The parameter reader | An older copy of the kit's reader |
| Leaks | Credentials (named by file and line, never by value), home folder paths and email addresses |

The audit follows the manuscript through `\input`, `\include`, `\subfile` and `\includegraphics` (with `\graphicspath`), wherever its files sit. A pipeline script counts as the writer of a table or figure when it contains the file's name or the parameter for its path, or when the table's first line names the script. The writers of `table_commands.tex` are the scripts that call `write_plain_table()`.

Notes follow the headings: git calls, files no pipeline script uses, unrounded table numbers no pipeline script writes, and tracked files the pipeline makes.

### What the package leaves out

- `.claude/`, `slides/`, the lint baselines, `docs/`, `notes/` and `state/`;
- explore and archive folders;
- the CSVs of unrounded numbers that `write_plain_table()` writes, which the rerun makes again;
- `CLAUDE.md`, `AGENTS.md`, `*.env` and `*.bak` files, and the project's `README.md`;
- whatever `release_exclude:` in `.claude/research.yml` lists (globs, as in `.gitignore`).

### Clearing a false line

With your approval, a false line is cleared:

- for a line of code, by ending it with `# release-ok: <reason>`;
- for a parameter, by putting `release-ok: <reason>` in its comment line;
- for a file, by `release_ok:` in `.claude/research.yml` (a path and the reason).

A credential can't be cleared.

## The build

`kit release.py build --out <dir>` writes the package to a new folder outside the project. The package holds:

- the code's last commit without the working material;
- the paper's results from the paper clone's last commit;
- a `README.md`;
- `numbers_sources.md`: each number the text cites, with its value, source and script;
- `release.json`: what the rerun needs.

Rules for the build:

- It refuses while the audit lists anything or `REPLICATION.md` has a section to fill.
- `--draft` builds anyway and lists what to fix at the README's top, except for a credential.
- It leaves out references in brackets in comments, such as `(D-125)`, and checks that the code is still the same. `<dir>.comments.txt`, beside the package, lists each changed comment before and after.
- Before anything is written, every file is scanned for credentials, home folder paths and email addresses. The scan covers file names too, files inside `.gz` and `.zip` archives, and big text files in chunks.
- What the scan can't read, such as binary files, is listed for you to check by hand.
- A run-all that takes arguments names them in `run_all_args:` in `.claude/research.yml`.

### The package's README

The README comes from `REPLICATION.md` in the project, which you own and commit. The first build writes `REPLICATION.md` from the kit's template. Its sections follow the Social Science Data Editors' template README.

| Sections | Written by |
|---|---|
| Software, inputs, programs, instructions, outputs | The kit, from the project's files |
| Overview, rights and licences, data citations, runtime and hardware | You |

## The fresh reader

`kit release.py read <package>` starts a second Claude that hasn't worked on the project. It gets the package's code, settings and README and the paper's LaTeX source, and no other file. It reads each script that the paper's results come from, and writes a report in `notes/reviews/` with:

- one sentence on what each script does, for you to compare with what the script should do;
- each place where it couldn't tell what the code does or why, with the file and line.

| What it reports | Example |
|---|---|
| A choice with no reason | A cutoff of 30, and no comment on why 30 |
| A term nobody explains | A sample called "core stores" in the code, which neither the code nor the paper defines |
| A number that doesn't match the paper | A comment that says Table 3 about the paper's Table 4 |
| The code and the paper disagree | Stores weighted by sales in the paper, and no weights in the code |

The reader can be wrong, so Claude checks each place before it shows you the list. The reader doesn't see the data or run the code. It uses your Claude plan, and Claude asks you before it starts.

## The check

`kit release.py check <package>` is the clean rerun. Run it when you're ready: it runs the whole pipeline and needs the network to restore the locked packages. Run it in a terminal you keep open, or in the background.

1. It checks every declared input first.
2. It copies the package into a new folder outside any git repo.
3. It deletes the results it recorded, so nothing is reused.
4. It copies in the declared inputs that live in the project. For a folder input, it copies only the files its listing names. `--link-inputs` links them file by file, for inputs too big to copy.
5. It restores the packages in a clean environment: no user library or site paths, fresh caches, none of the pipeline's own switches or the author's tokens.
6. It runs each run-all.
7. It compares the results with the paper's.

| Result | Compared |
|---|---|
| `numbers.tex` | Byte for byte, naming each number that differs |
| Each table | Byte for byte, or but for `%` comments and line endings |
| Each figure | Made or not |

- The check fails if the run changed a declared input.
- It notes anything that changed in the project while it ran.
- A table or number that differs is stale in the paper, or the code isn't deterministic. This is the stale-table check `/kit:tables`' review used to do by hand.
