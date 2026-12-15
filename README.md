# research-kit

A Claude Code plugin for empirical research papers. It carries a project's state from one session to the next, keeps every number in the paper and the talks generated from code, keeps the numbers, dates and paths that the analysis code uses in parameter files, and gives Claude written procedures for notes, literature, analysis code, figures, prose, slides and code review.

The rules and the writing voice it ships are defaults. The writing voice is an example of what a voice file holds, meant to be replaced with your own. You can replace any default; see [Changing the defaults](#changing-the-defaults).

## Why the kit exists

The kit grew out of writing several empirical papers with Claude Code at once. The same problems kept coming up, and each part of the kit answers one of them.

- **Numbers drifted.** A number typed into the paper stopped matching what the code produced. Now every number comes from code, and a commit with a typed number is blocked.
- **Code got copied.** Asked a small question, Claude would write a new script that reloaded the data and rebuilt the sample, and the copies drifted apart. Now the paper's code lives in one library, and scripts only call it.
- **Settings drifted.** The same setting had different values in different scripts, such as 400 bootstrap draws in one and 2,000 in another. Now each one is set once, in a parameter file.
- **Tables disagreed with each other.** Hyphens stood in for minus signs, and stars had no legend or different thresholds. A commit check now catches these.
- **Sessions lost their place.** Notes grew without limit, and each project's setup was copied by hand. Now one plugin serves every project, and each session starts from a short summary of where things stand.
- **Overleaf and git fell out of step.** A web edit silently undid a fix. Now the paper is a git copy of the Overleaf project, and each session starts by checking it.
- **Replication waited until the end.** Nothing recorded which version of each data file the paper used, or checked that the code still rebuilt the paper's tables. Now the kit records each data file's checksum, and it builds and reruns the replication package for you.

The aim behind all of it: code you can release as a replication package without rewriting it.

## What it does

```mermaid
flowchart TB
    subgraph you["Your preferences (optional): ~/.config/research-kit"]
        direction LR
        prules["rules"]
        pvoice["writing voice and patterns, slide and figure style"]
        pvenue["venue files"]
    end

    subgraph session["Each Claude Code session in a kit project"]
        direction LR
        start["Session start: rules, current state, status checks"]
        skills["/kit:notes, /kit:lit, /kit:numbers, /kit:figures, /kit:code, /kit:tables, /kit:writing, /kit:slides, /kit:release"]
        review["/kit:review: Codex reviews the code change; Claude checks each finding"]
        learn["/kit:learn: saves a correction"]
        checkpoint["/kit:checkpoint: updates the current state"]
    end

    subgraph project["The project"]
        direction LR
        params["parameters: numbers, dates, paths"]
        code["analysis code and its library"]
        make["make_numbers"]
        numbers["numbers.tex and the claims ledger"]
        paper["paper: Overleaf git clone"]
        talks["slides: Beamer talks"]
        notes["notes: argument, outlines, memos, literature, figure specs"]
        state["state: current state, decisions"]
        codegate{{"code gate: no typed numbers, dates or paths; no functions in pipeline scripts"}}
        gate{{"numbers gate: no hand-typed numbers; tables print real minus signs and star legends"}}
        params --> code --> make --> numbers
        numbers --> paper
        numbers --> talks
        code -. commit .-> codegate
        paper -. commit .-> gate
        talks -. commit .-> gate
    end

    you --> start
    you --> skills
    learn --> you
    state --> start
    checkpoint --> state
    skills --> code
    skills --> notes
    skills --> paper
    skills --> talks
    review --> code
```

- **Session start.** Every session in a kit project begins with the rules, the project's current state (`state/CURRENT_STATE.md`) and a status block: uncommitted changes, new commits on Overleaf, hand-typed numbers in the paper and the slides, and the code review status. Outside kit projects the kit does nothing.
- **Analysis code.** The project's library is the paper's code as it will be released: every step that produces a result in the paper is a function there, and pipeline scripts are thin drivers that call it. Before writing code, `/kit:code` has Claude read a map of the library's functions and the parameters. A quick question gets a short, dated script in `analysis/explore/` that calls the library, instead of a fresh copy of the loading and sample logic. A git hook blocks a commit that adds a function to a pipeline script.
- **Parameters.** Every number, date and path the code uses lives in `analysis/params.yml`, with a comment saying what it is and why, and code reads it with `param("name")`. A git hook blocks a commit that types such a value on a new or edited line.
- **Data the paper starts from.** Files git can't hold (large, restricted or case-level data another pipeline makes) are declared in `analysis/inputs.yml` with `kit inputs.py add`: what makes each (a build one command reruns, another repo or an outside source; never explore, scratch or archived code, the paper's own code, or the paper's outputs), why the paper needs it, how a replicator gets it, and the SHA-256 of the version accepted; a folder of such files is one entry, with a pattern of the files the paper reads and each one's SHA-256 in a `sha256sum` listing. A check script in the project runs before the pipeline and stops on a missing or changed file, with or without the kit, and the pipeline may read these files but never write them.
- **Generated numbers and tables.** Each language's `make_numbers` script writes `numbers.tex`, one LaTeX macro per result, and the claims ledger records which script produced each one. A script also runs on its own, without the kit, so a replication package rebuilds `numbers.tex` from the code alone. The paper and the talks use the macros. A git hook blocks a commit that adds a hand-typed number to the paper or the slides, and, in the paper, a table that prints a negative number with a hyphen, uses stars without a legend, or gives a star a different threshold from the paper's other tables. See [The paper's checks](#the-papers-checks).
- **Figures.** `/kit:figures` records each figure's data, the reader's task and the chosen idiom in a short spec, checks the design against a catalogue of 52 visualization idioms, and only then writes the plotting code, as a library function whose sizes and other numbers are parameters.
- **Tables.** `/kit:tables` settles the paper's table conventions and variable labels once, agrees with you what each table compares and what it says (and whether a figure would say it better), picks a layout from a catalogue of table idioms with exemplars from top journals, and renders the table with the manuscript's own preamble so Claude and you can look at it.
- **References.** `/kit:lit` builds each `.bib` entry from a retrieved source, never from memory, and `check_bib.py` flags a cited key the `.bib` lacks or an entry with no DOI or URL. `check_bib.py --lookup` also checks each cited entry against OpenAlex and arXiv, and against Crossref an entry whose DOI OpenAlex answers with another DOI's record: a DOI that leads to another work, a title, author or year that disagrees, or an article missing from a journal OpenAlex covers. It reports and never edits the `.bib`, and entries marked unpublished are never sent. The lookup runs in lit, the marketplace's second plugin, which also searches the literature: `/lit:search` runs strands on OpenAlex, Crossref, Semantic Scholar, PubMed and arXiv, sends agents after the reports, chapters and books the indexes miss, checks a list of known papers, merges records into papers, and keeps a record of every call, with OpenAlex's limits caught and calls queued. `/lit:retrieve` then gets the papers you select: it downloads free copies and checks that each PDF is the paper, sends agents after copies on the web, lists the rest for a library download, and files the PDFs you download.
- **Prose.** `/kit:writing` works from the paper's argument down: a short argument file, a section outline you approve, the whole section drafted and read in context, and line edits last. For a finished draft, a fresh subagent gives a referee's read: it checks each claim against its evidence and ranks the issues a referee would raise, each with a fix, and you decide them in one batch. A Markdown report (`reports:` in `.claude/research.yml`) goes through the same levels, with each number written out and its source in a provenance file beside it (`<stem>_provenance.md`), which `check_report.py` checks.
- **Release.** `/kit:release` lists everything that stands in the way of a replication package, one line each with its fix: uncommitted work, the run-all's rules, the paper's tables and figures that no pipeline script writes, data the package wouldn't hold, paths that exist only on this machine, an environment the lockfiles don't describe, and private material such as a credential, a home folder path or an email address (`kit release.py audit`); then builds the package (`release.py build`) and reruns it from a clean copy, comparing its tables and numbers with the paper's (`release.py check`).
- **Checkpoints.** `/kit:checkpoint` updates `CURRENT_STATE.md` before a session ends, so the next session starts where this one stopped.
- **Code review.** With the Codex CLI installed, `/kit:review` has Codex review a code change. Claude then checks each finding against the code and proposes fixes for your approval.
- **Lessons.** When you correct Claude and want the correction kept, `/kit:learn` saves it in one place: your rules, your voice or writing patterns, your slide or figure style, a venue file or the project's `CLAUDE.md`.

## Prerequisites

- Claude Code, git and [uv](https://docs.astral.sh/uv/).
- Python 3.11 or later as `python3`, for lit (or set `LIT_PYTHON` to one).
- For R projects: R, with renv in your user library (`install.packages("renv")`).
- TeX with `latexmk`, to build the paper and the talks.
- An Overleaf project with Git access (Overleaf menu, Git), for the paper.
- Optional: the [Codex CLI](https://github.com/openai/codex), signed in, for `/kit:review`.
- Optional: poppler (`pdftotext`, `pdftoppm`), for lit's retrieval (`/lit:retrieve`): `apt install poppler-utils`, or `brew install poppler`.
- Optional: a free [OpenAlex API key](https://help.openalex.org/api/authentication/), set as `OPENALEX_API_KEY` in your shell, for the reference lookup on a long bibliography and for lit's searches. Without one, OpenAlex gives a small daily budget shared by everyone on your network, and the lookup stops when it runs out.

Tested on Linux. Windows is not supported.

## Install

```
claude plugin marketplace add zjelveh/research-kit
claude plugin install kit@research-kit
claude plugin install lit@research-kit
```

lit's skills are available where lit is enabled; the kit's project template enables it. The kit's reference lookup needs lit installed, not enabled. `/lit:search` runs `lit setup` the first time, which writes lit's settings template to `~/.config/lit/settings.toml` (fill in `contact_email` only if you want it sent to OpenAlex and Crossref). For `/lit:retrieve`'s library list you can also set `library_proxy`, your library's proxy prefix for DOI links, and `library_search`, a catalogue search URL with `{query}` for books and chapters; lit never downloads through them.

The `/kit:` skills are available in every project. The session-start hook runs only in kit projects (folders with `.claude/research.yml`) and is silent everywhere else.

To update: `claude plugin marketplace update research-kit`, then `claude plugin update kit@research-kit` and `claude plugin update lit@research-kit`. After an update:
- A project made before the parameter files gets them, and the code gate, with `kit scaffold.py add-params`. Running it again refreshes the kit's readers; see [Analysis code and parameters](#analysis-code-and-parameters).
- A paper attached before 0.5.0 needs nothing for the table check: its first paper commit sets the table baseline from the last commit's count.

## Quick start

In Claude Code, run `/kit:new-project <name>`. The first time, it runs `kit setup`, which creates a small Python environment in `~/.local/share/research-kit` (this needs uv). It then asks which languages the paper uses and which folder the project goes in, creates the project and walks you through attaching the Overleaf clone.

Later, `kit scaffold.py add-language r|python` adds a language to the project (or, for one the project already lists, sets up its missing environment files), `add-package r|python` gives it its own package, `add-tables r|python` adds the table writer, `add-numbers` lets a project made before kit 0.9 rebuild its numbers without the kit, and `install-hooks` reinstalls the commit hooks after the project folder moves, or when session start says a repo's merge hook is missing or out of date (it keeps the code gate off in a project without the kit's `analysis/params.yml`).

## A kit project

```
my-paper/
├── .claude/research.yml      languages, paper folder, venue, and optionally the library, the run-all scripts and the reports
├── CLAUDE.md                 rules for this project only
├── analysis/                 code
│   ├── params.yml            every number, date and path the code uses
│   ├── frozen.yml            results kept on purpose that the pipeline reads but doesn't remake, if any
│   ├── params.R, params.py   the readers that give code param("name"), one per language
│   ├── explore/              dated scripts for quick questions, with their own params.yml
│   ├── numbers/              make_numbers.R or .py, which write the paper's numbers
│   └── run_all.R or .py      runs the pipeline in order: the input check, the steps, the numbers scripts
├── pkg/                      the project's own R or Python package, if it has one
├── paper/                    git clone of the Overleaf project
│   ├── generated/            numbers.tex (from the make_numbers scripts) and notation.tex
│   ├── tables/, figures/     written by the analysis code, never typed
│   └── .lint_baseline, .lint_baseline_tables   the paper checks' baselines
├── slides/                   Beamer talks
├── docs/                     Markdown reports and their provenance files, if any
├── notes/                    argument, outlines, research questions, memos, notation, literature, figure specs
└── state/                    CURRENT_STATE.md, DECISIONS.md, CLAIMS_LEDGER.md
```

## Skills

| Skill | What it does | When to use |
|---|---|---|
| `/kit:new-project` | Sets up the kit, scaffolds a project, attaches the Overleaf clone and checks the setup | Starting a new paper |
| `/kit:checkpoint [quick\|full]` | Updates `CURRENT_STATE.md` and commits the files it changed; full mode adds decisions, pointers, the ledger check, repo status and the code map | Ending a session, or before a compaction |
| `/kit:learn` | Saves a lesson to your rules, voice, writing patterns, slide or figure style, or a venue file, or to the project's `CLAUDE.md` | A correction that should hold from now on |
| `/kit:notes` | Research questions, dated memos and notation | Recording an idea, conjecture, memo or symbol |
| `/kit:lit` | Literature map, verified `.bib` entries and saved searches; `check_bib.py --lookup` checks the cited entries against OpenAlex and arXiv (and Crossref, for a DOI OpenAlex answers with another DOI's record) | Searching, adding or citing literature |
| `/kit:numbers` | Generated number macros, and the number and table checks | Adding a number, or a commit blocked by the numbers or table check |
| `/kit:figures` | Designs a figure from its data and the reader's task with Munzner's idioms, or critiques an existing one | Making or reviewing a figure |
| `/kit:tables` | Settles the paper's table conventions and labels, records what each table compares and says, picks a layout from the table idioms, writes it with the table writer and renders it to check; also critiques one table or reviews them all | Making or reviewing a table, or adding the table writer |
| `/kit:release` | Lists what stands in the way of a replication package (the release audit), each with its fix, and helps fix them with your approval | Before a submission, or to see how far a project is from a release |
| `/kit:code` | Reads the project's code map first, keeps definitions in the project's library and every number, date and path in its parameter files, and answers quick questions with dated explore scripts; a pre-commit check blocks typed values and functions in pipeline scripts | Writing or changing analysis code, or a commit blocked by the code gate |
| `/kit:writing` | Works from the paper's argument to a section outline, a whole-section draft and line edits, with the voice, writing patterns and venue rules; writes Markdown reports too, each number with a provenance row that `check_report.py` checks; a fresh subagent gives a referee's read of a draft | Drafting or editing manuscript prose or a report, or before a submission |
| `/kit:slides` | Beamer talks from the kit's template, slide by slide | Creating or revising a talk |
| `/kit:review` | Codex reviews the change; Claude checks every finding and proposes fixes for approval | Before reporting a change to 2+ code files as done |
| `/lit:search` | Plans a search with you, verifies known papers, runs index and web strands, fills abstracts and merges records into papers, with a record of every call | A literature review, a meta-analysis or a reading list |
| `/lit:retrieve` | Downloads free copies of the papers you select and checks each is the paper, sends agents after copies on the web, lists the rest for a library download, and files the PDFs you download | Getting the full texts for a review or a reading list |

`/kit:figures` builds on Tamara Munzner's framework in *Visualization Analysis & Design* (2014) and her lecture decks: each idiom file cites the deck pages it rests on, and idioms marked `origin: kit` are the kit's own, built in her terms. Idioms you add are marked `origin: own`.

The reference lookup (`lit lookup`, which `check_bib.py --lookup` runs) and `/kit:writing`'s referee read are adapted from Research Desk (github.com/najikay/claude-research-skills) by Naji Kayal, under the Apache License 2.0; its licence and notice ship in `plugins/kit/licenses/research-desk/` and `plugins/lit/licenses/research-desk/`.

`/kit:tables` draws on Gelman, Pasarica and Dodhia, "Let's Practice What We Preach: Turning Tables into Graphs" (*The American Statistician*, 2002), and Wainer, *A Study of Display Methods for NAEP Results: I. Tables* (ETS Research Report RR-95-10, 1995), each cited by page. Its idioms come from the tables of recent papers in top journals of economics, political science, sociology and demography, criminology, public health and medicine, statistics, and computing. Each idiom cites published exemplar tables by article and table number, and none is reproduced.

## Analysis code and parameters

**The library.** The library is the paper's code as it will be released: every step that produces a result in the paper (data preparation, samples, estimation, the computations behind each number, the tables and the figures) is a function there. It is the project's package under `pkg/`, or the folders and files named in `library:` in `.claude/research.yml`, such as `library: [analysis/R]`. An R library folder is loaded by one file: `kit scaffold.py add-loader analysis/R` writes and commits `analysis/R/load.R`, which sources every `.R` file in the folder except tests, so a script starts with `source("analysis/params.R")` and `source("analysis/R/load.R")`. Pipeline scripts are thin drivers that read parameters, call the library in order and write outputs, and a run-all script runs them, so a replicator runs one command. The `make_numbers` scripts are drivers too: they read values from committed results, and anything they compute comes from a library function. A request calls the library; a library function that nearly fits is extended; a genuine one-off goes in an explore script that calls the library. `kit code_map.py --project .` prints the library's functions, with how many files call each one, and the parameters, with the scripts that use them. `--files <files>` checks changed files for typed values, repeated code, near copies of functions, paper outputs with several writers and data read around the library; `--all` lists everything, for a clean-up.

**What the pipeline makes.** The map also works out, from the code's text, which scripts the pipeline runs (from the run-all script, `run_all.R` or `run_all.py`, or the scripts named in `run_all:` in `.claude/research.yml`, following the scripts they call) and which script reads and writes each data file. It lists the files the pipeline reads that only scripts outside it write, such as a result made once by a script that was never added to the run-all, and the paper's tables and figures that no pipeline script names. It also checks the run-all against the kit's rules: in a project that declares its inputs it runs the input check first, and it runs the numbers scripts last, so one command rebuilds every result and `numbers.tex`; `new` writes a starting run-all that does both (`/kit:code` has all five rules). A result kept on purpose, because its inputs or its run can't be repeated, is declared in `analysis/frozen.yml` with `kit frozen.py add <file> --made-by <script> --why "<reason>"`, which records the file's SHA-256; the map then lists it only if it goes missing, changes, or isn't tracked by git.

**The parameter files.** `analysis/params.yml` holds what the pipeline uses, and a change to one of its values needs your approval. `analysis/explore/params.yml` holds the one-off values of quick questions. The format is a small subset of YAML that R and Python read without packages:

```yaml
# Smallest group the tables report; smaller groups are suppressed.
min_group_size: 20
# First and last year of the analysis panel.
panel_years: [1990, 2019]
# The cleaned analysis dataset, relative to the project root.
analysis_data: 'data/analysis.parquet'
```

Each entry has a comment line above it. Values are numbers, single-quoted strings (dates and paths always quoted), `true` or `false`, or a one-line list. Scripts read values with `param("min_group_size")`, after `source("analysis/params.R")` in R or, in Python, putting `analysis/` on `sys.path` and `from params import param, param_path`. `param_path("analysis_data")` gives a path parameter joined to the project root. The readers find the parameter files from their own place, so scripts may run from any folder in the project. An unknown name, or a missing `analysis/params.yml`, is an error. Figure sizes, line widths, marker sizes, font sizes and the palette are parameters too, so a figure's look is set in one place and the plotting code types no numbers. A package can't read the parameter files, since it has to work outside the paper; its functions take values as arguments, and the calling script passes `param(...)`.

**The code gate.** The code repo's pre-commit hook flags, on the lines a commit adds or changes:
- numbers other than 0, 1, 2 and 100, dates, and paths or file names. A line that has to keep a value ends with `# literal: <reason>`, which `/kit:review` sees;
- a new function or class defined in a pipeline script (a driver's `main` or `parse_args` aside). Functions belong in the library. The library, packages, explore scripts and the run-all script may define them, and a function a script already had may still be edited;
- a `param()` name that neither parameter file has, an explore parameter read by pipeline code, or `param()` called in a package. A format problem in a parameter file blocks every commit until it is fixed;
- a new library function that nearly copies another library function once local names and values are set aside, such as a pool loader with a cutoff of 30 beside the same loader with 20. One function with an argument does for both; a real difference ends the definition line with `# distinct: <reason>`;
- deleting a script, or moving it into an archive folder, while a script the pipeline runs still reads a file that only the leaving script writes, unless that file is declared in `analysis/frozen.yml`. The finding prints the `frozen.py add` command for the case where the file is kept on purpose;
- in a project that uses R, archived R code (in an `archive/`, `_archive/`, `legacy/` or `retired/` folder) whose folder has no `.renvignore` with the line `*`. Without it, renv records the packages that only archived code uses in `renv.lock`, and a replicator's `renv::restore()` installs them.

Tests, archived code (`archive/`, `legacy/`), `renv/` and hidden folders are exempt from the other checks. `kit lint_code.py --project . --all` counts a project's existing findings by file.

**Projects made before these files.** Run `kit scaffold.py add-params` in the project. It adds the parameter files and readers the project lacks, ignores `analysis/explore/out/`, commits those files, and turns the code gate on. It refuses, and changes nothing, if the project has its own file of the same name. Existing code keeps committing: only new and edited lines are checked, and a function a script already had may still be edited.

## The paper's checks

The paper's clone gets its own pre-commit hook, which runs two checks on what the commit stages. A commit is blocked if either check finds more problems than its baseline allows.

**Numbers.** A number typed in the manuscript instead of a macro from `numbers.tex`. A number that isn't a result (a year, a conventional threshold such as `$\alpha = 0.05$`, a number in a name) keeps its line with `%num-ok` at the end. The talks in `slides/` get the same check from the code repo's hook.

**Tables.** The tables the manuscript inputs, and every `.tex` file directly in `tables/`, are checked for:
- a negative number printed with a hyphen (`-0.18`), which LaTeX sets as a hyphen, not a minus. The code that writes the table prints `$-$0.18` or `\ensuremath{-}0.18`; siunitx and dcolumn columns set their own minus. `numbers.tex` already prints its negatives with a real minus;
- significance stars with no legend in the table;
- a legend whose thresholds differ from what most of the paper's tables say.

**The table writer** writes tables that pass these checks: `kit scaffold.py add-tables r|python --stars '*:0.1,**:0.05,***:0.01'` (or `--no-stars`) copies `tex_tables.R` or `tex_tables.py` into the project's library, where the project owns it, and appends the paper's table settings to `analysis/params.yml`: the star rule, decimals, thousands separator, brackets for standard errors and intervals, the p-value form, the notes and the table's size. Every number goes through one formatter with a real minus; stars and their legend come from the same thresholds; a p-value is never printed as zero or on the other side of a threshold. A driver builds the style once, `style <- table_style(param)`, and overrides a setting for one table by name (`table_style(param, size = "scriptsize")`). Variable names print as the paper's labels, plain text in `analysis/params.yml` that the figures share (`table_label(name, param)`). The writer uses base R or Python's standard library only, so the paper's replication code runs without the kit. Your usual settings for new papers go in `kit customize table-style`. `/kit:tables` covers designing a table with it.

A negative zero printed with a real minus (`$-$0.0`) and a table input the check can't find are warnings, not blocks; a negative zero printed with a hyphen (`-0.0`) blocks, as a hyphen. A line that has to keep a form ends with `%table-ok: <reason>`, and a table whose legend is given elsewhere carries `%legend-ok: <reason>`. `kit lint_tables.py --project . --report` lists where the paper mixes two forms of one thing, such as p-values with and without a leading zero, or captions with and without a final period. Which form to use is the project's choice; the report only shows the mix.

**The ratchet.** Each check counts its findings in the whole paper and keeps the count in a baseline file: `.lint_baseline` for numbers, `.lint_baseline_tables` for tables. A commit that raises a count is blocked; a commit that lowers it lowers the baseline in the same commit (the table baseline holds while a table input is unresolved or a file can't be read). So an existing paper keeps committing from the day it's attached, and the counts only go down. `kit lint_numbers.py --project . --gate paper -v` and `kit lint_tables.py --project . -v` list the findings without committing.

## Replication package

`kit release.py audit` (or `/kit:release`) reads the project's text and git, runs nothing, and lists every reason it can't be released yet, under a heading per kind, each line with its fix:

- **The tree:** uncommitted changes to files the package would hold, pipeline files the last commit lacks, results not committed in the paper clone.
- **The run-all:** a run-all rule broken.
- **The results:** the manuscript is followed through `\input`, `\include`, `\subfile` and `\includegraphics` (with `\graphicspath`), wherever its files sit; each table and figure it includes must be written by a pipeline script (by the table writer's header, a quoted name, or the parameter holding its path), and `numbers.tex` must come from the standalone emitter.
- **The data:** files the pipeline reads that the package wouldn't hold (not tracked, made, frozen or declared), and paths that exist only on this machine.
- **The package's contents:** pipeline files the package would leave out.
- **The environment:** R packages missing from `renv.lock` or from a source a replicator can't reach, and Python modules no lockfile records.
- **The parameter reader:** an older copy of the kit's reader.
- **Leaks:** credentials (named by file and line, never by value), home folder paths and email addresses.

Notes follow: git calls, files no pipeline script uses, and tracked files the pipeline makes. The package leaves out `.claude/`, `slides/`, the lint baselines, `docs/`, `notes/`, `state/`, explore and archive folders, `CLAUDE.md`, `AGENTS.md`, `*.env` and `*.bak` files, the project's `README.md`, and whatever `release_exclude:` in `.claude/research.yml` lists (globs, as in `.gitignore`). A false line is cleared, with your approval, by ending its code line with `# release-ok: <reason>` (for a parameter, `release-ok: <reason>` goes in its comment line), or for a file by `release_ok:` in `.claude/research.yml` (a path and the reason); a credential can't be cleared.

`kit release.py build --out <dir>` then writes the package to a new folder outside the project: the code's last commit without the working material, the paper's results from the paper clone's last commit, a `README.md`, `numbers_sources.md` (each number the text cites, with its value, source and script) and `release.json` (what the rerun needs). It refuses while the audit lists anything or `REPLICATION.md` has a section to fill; `--draft` builds anyway and lists what to fix at the README's top, except for a credential. Every file is scanned for credentials, home folder paths and email addresses (file names too, inside `.gz` and `.zip` archives, big text files in chunks) before anything is written; what the scan can't read, such as binary files, is listed for you to check by hand. The README comes from `REPLICATION.md` in the project, which you own and commit: its sections follow the Social Science Data Editors' template README, five of them filled by the kit from the project's files (software, inputs, programs, instructions, outputs) and the rest written by you (overview, rights and licences, data citations, runtime and hardware). The first build writes it from the kit's template. A run-all that takes arguments names them in `run_all_args:` in `.claude/research.yml`.

`kit release.py check <package>` is the clean rerun, run when you're ready (it runs the whole pipeline and needs the network to restore the locked packages; run it in a terminal you keep open, or in the background). It checks every declared input first, copies the package into a new folder outside any git repo, deletes the results it recorded so nothing is reused, copies in the declared inputs that live in the project (a folder input: only the files its listing names; `--link-inputs` links them file by file for inputs too big to copy), restores the packages in a clean environment (no user library or site paths, fresh caches, none of the pipeline's own switches or the author's tokens), runs each run-all, and compares: `numbers.tex` byte for byte, naming each number that differs; each table byte for byte, or but for `%` comments and line endings; each figure made or not. It fails if the run changed a declared input, and notes anything that changed in the project while it ran. A table or number that differs is stale in the paper, or the code isn't deterministic: this is the stale-table check `/kit:tables`' review used to do by hand.

## Time and tokens

`lit usage` reports what each skill run cost: how long it took, and how many tokens the main session and its agents used. It reads Claude Code's own session files, in the `projects` folder in `~/.claude` (or in `CLAUDE_CONFIG_DIR`), and takes only numbers, ids and times from them, never the text. It writes nothing in Claude Code's folder and sends nothing anywhere.

```
lit usage [--all | --project DIR] [--since YYYY-MM-DD] [--skill PREFIX ...] [--runs]
lit usage --run <run> [--since YYYY-MM-DD]
```

It covers the project at the current folder; `--all` covers every project, and `--project` another one. `--since` keeps the runs started on or after a date, `--skill kit: lit:` the skills whose names start with those prefixes, and `--runs` adds a line per run. The table gives each skill's runs, its working time (Claude Code's own turn times, which leave out time spent waiting for your answers), its elapsed time, its new input, cache read and output tokens, the agents' share of the output, and the models.

A skill's numbers cover its own turns: the one it starts in, its agents, and the turns that begin with its agents' or background commands' reports. When a skill stops to ask you something, as `/lit:search` does before you approve the plan, the turns after your reply aren't counted. For a lit run, `lit usage --run <run>` gives the whole cost: every turn and agent segment that ran one of its commands, in a skill run or not. The run's `status.md` has a Time section too: how long each lit command took, and how much of that was waiting on rate limits, retries and pacing.

Claude Code deletes session files after `cleanupPeriodDays` (30 by default). lit's cache keeps the numbers of the runs it has read, so they stay in the report; deleting lit's cache folder, `~/.cache/lit` (see [Uninstall](#uninstall)), loses them. After a lit update that changes the cache's format, the runs of sessions already deleted stay in the cache but aren't counted; the report's Notes say how many entries were kept that way.

## Changing the defaults

Each default below is a file in the kit's `plugins/kit/defaults/` folder. `kit customize <item>` copies it into your personal folder, `~/.config/research-kit/`; edit the copy there. Your copy then replaces the default; the two are not merged, except `table-style`, which is read entry by entry. `kit which <item>` prints the file in effect, and `kit where` prints the personal folder.

| Item | What it sets | Command |
|---|---|---|
| `rules` | The rules loaded at every session start (at most 1,536 bytes) | `kit customize rules` |
| `writing-voice` | An example voice for prose and slide text, with its pre-send checks, to replace with your own | `kit customize writing-voice` |
| `writing-patterns` | How paragraphs and sections are built: results in words against the baseline, a synthesis after a series, the usual section sequence | `kit customize writing-patterns` |
| `slides-style` | The slide conventions on top of the kit's fixed slide rules | `kit customize slides-style` |
| `figure-style` | The colour, label and size conventions for figures | `kit customize figure-style` |
| `referee-checklist` | The questions the referee read asks of a draft, for empirical social science | `kit customize referee-checklist` |
| `table-style` | The table settings `add-tables` gives a new paper (star rule, decimals, brackets, notes); read entry by entry, so your copy may keep only what it changes | `kit customize table-style` |
| `idiom <id>` | One idiom in the figures catalogue; a new id adds an idiom of your own | `kit customize idiom <id>` |
| `venue <name>` | Rules for a target journal. The kit ships `undecided`; set a project's venue in its `.claude/research.yml` | `kit customize venue <name>` |

Where new projects go is a setting: put `projects_root: /path/to/projects` in `~/.config/research-kit/config.yml`. Without it, `/kit:new-project` asks.

Inside Claude Code, ask Claude to run the `kit` commands in this README. In a terminal, after `kit setup`, the launcher is `~/.local/share/research-kit/plugin/bin/kit`. `XDG_CONFIG_HOME` and `XDG_DATA_HOME` move both folders, and `KIT_PERSONAL_DIR` sets the personal folder directly.

lit's launcher in a terminal is `~/.local/share/lit/plugin/bin/lit` (the fixed path, set by `lit setup` and by lit's session-start hook). `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME` and `XDG_STATE_HOME` move lit's folders, and `LIT_CONFIG_DIR`, `LIT_DATA_DIR`, `LIT_CACHE_DIR` and `LIT_STATE_DIR` set them directly.

`/kit:learn` edits these personal files for you. If the personal folder is a git repository, it commits each change.

## Uninstall

```
claude plugin uninstall kit@research-kit
claude plugin uninstall lit@research-kit
claude plugin marketplace remove research-kit
rm -rf ~/.local/share/research-kit
rm -rf ~/.local/share/lit ~/.cache/lit ~/.local/state/lit
```

Your personal folder, `~/.config/research-kit`, is left alone. lit's settings, `~/.config/lit`, are left alone too. Kit projects keep working as plain git repositories, except their commit hooks: remove `.git/hooks/pre-commit` in the project and in its `paper/` clone. The parameter files and their readers are ordinary project files and keep working.

## Known issues

See [plugins/kit/KNOWN-ISSUES.md](plugins/kit/KNOWN-ISSUES.md) and [plugins/lit/KNOWN-ISSUES.md](plugins/lit/KNOWN-ISSUES.md).

## Development

`bin/setup.sh` creates `.venv` with the test dependencies (`KIT_PYTHON` picks the Python, 3.12 or later). Run the tests with `.venv/bin/python -m pytest` and `Rscript -e 'testthat::test_dir("tests/r")'`.

## License

MIT; see [LICENSE](LICENSE). Code and text adapted from Research Desk are under the Apache License 2.0; see [plugins/kit/licenses/research-desk](plugins/kit/licenses/research-desk/) and [plugins/lit/licenses/research-desk](plugins/lit/licenses/research-desk/).
