# research-kit

A Claude Code plugin marketplace for researchers who write empirical papers. It holds two plugins.

- **kit** carries a project's state from one session to the next. It keeps every number in the paper and the talks generated from code, and the numbers, dates and paths the analysis code uses in parameter files. It gives Claude written procedures for notes, literature, analysis code, figures, prose, slides and code review.
- **lit** searches the literature, screens papers for a systematic review, retrieves papers and runs the kit's reference lookup.

The rules and the writing voice the kit ships are defaults. The voice is an example, meant to be replaced with your own ([Customizing](guide/customizing.md)).

## Why the kit exists

The kit grew out of writing several empirical papers with Claude Code at once. The same problems kept coming up, and each part of the kit answers one of them.

| Problem | What the kit does |
|---|---|
| **Numbers drifted.** A number typed into the paper stopped matching what the code produced. | Every number comes from code, and a commit with a typed number is blocked. |
| **Code got copied.** Asked a small question, Claude would write a new script that reloaded the data and rebuilt the sample, and the copies drifted apart. | The paper's code lives in one library, and scripts only call it. |
| **Settings drifted.** The same setting had different values in different scripts, such as 400 bootstrap draws in one and 2,000 in another. | Each setting is set once, in a parameter file. |
| **Choices went unseen.** Claude picked a cutoff without asking, or used a decision that a later one had replaced. | Each new setting names your decision, or stays on a list you see at each session's start until you decide. |
| **Tables disagreed with each other.** Hyphens stood in for minus signs, and stars had no legend or different thresholds. | A commit check catches these. |
| **A wrong number in a table was hard to find.** The same code computed, rounded and laid out the numbers, so checking one meant reading LaTeX. | The kit saves each table's unrounded numbers in a plain file you can check. |
| **Code was hard to read later.** Comments logged dates and approvals, functions had no description, and names ended in `_v2`. | A commit check refuses these in new code. |
| **Old code stayed as it was.** Any change to it could alter a result without anyone noticing. | The kit cleans it up and checks that every result stays the same. |
| **Sessions lost their place.** Notes grew without limit, and each project's setup was copied by hand. | One plugin serves every project, and each session starts from a short summary of where things stand. |
| **Overleaf and git fell out of step.** A web edit silently undid a fix. | The paper is a git copy of the Overleaf project, and each session starts by checking it. |
| **Replication waited until the end.** Nothing recorded which version of each data file the paper used, or checked that the code still rebuilt the paper's tables. | The kit records each data file's checksum, and it builds and reruns the replication package for you. |
| **Only the authors could follow the code.** Its comments pointed to decision numbers and plans that nobody else had. | Before a release, a second Claude reads the package and lists what it can't follow. |
| **Interactive pages explained little.** Moving a slider changed a number somewhere else on the page, and the formulas came with no explanation. | You drag the picture itself, and each step explains one idea. |
| **Claude forgot the procedures.** It changed a table's code without `/kit:tables`, or cited a paper with no copy in the library. | The first time this happens in a session, the kit stops Claude and points it to the procedure. |

The aim is code you can release as a replication package without rewriting it.

## How it works

```mermaid
flowchart LR
    you["Your preferences (optional)<br/>rules, voice, styles, venues"]
    session["Each session<br/>starts from the rules, the current state and status checks;<br/>the /kit: skills do the work"]
    project["The project<br/>parameters, code, numbers.tex, paper, slides, notes, state"]
    codegate{{"code gate: no typed values, no functions in pipeline scripts"}}
    numgate{{"numbers gate: no typed numbers; real minus signs and star legends in tables"}}
    you --> session
    session -->|"/kit:learn"| you
    session --> project
    project -->|"current state"| session
    project -.->|"code commits"| codegate
    project -.->|"paper and slide commits"| numgate
```

[How it works](guide/how-it-works.md) has the detailed diagram.

## Install and quick start

You need Claude Code, git, [uv](https://docs.astral.sh/uv/), and Python 3.11 or later as `python3` for lit. The kit is tested on Linux; Windows is not supported. R, TeX, Overleaf and the optional programs are in [Install in full](guide/install.md).

```
claude plugin marketplace add zjelveh/research-kit
claude plugin install kit@research-kit
claude plugin install lit@research-kit
```

Then, in Claude Code, run `/kit:new-project <name>`. The first time, it sets up the kit. It then asks which languages the paper uses and where the project goes. It creates the project and walks you through attaching the Overleaf clone.

## Skills

| kit skill | What it does |
|---|---|
| `/kit:new-project` | Starts a new paper: sets up the kit, scaffolds the project, attaches the Overleaf clone and checks the setup |
| `/kit:checkpoint [quick\|full]` | Updates `CURRENT_STATE.md` at the end of a session or before a compaction |
| `/kit:learn` | Saves a correction that should hold from now on |
| `/kit:notes` | Records research questions, ideas, conjectures, dated memos and notation |
| `/kit:lit` | Keeps the literature map, verified `.bib` entries, saved searches and a library with a copy of every source; `check_bib.py --lookup` checks cited entries against OpenAlex and arXiv (and Crossref, for a DOI OpenAlex answers with another DOI's record) |
| `/kit:numbers` | Generated number macros, and the number and table checks |
| `/kit:code` | Writes analysis code that calls the library and takes its values from the parameter files; answers quick questions with dated explore scripts |
| `/kit:figures` | Designs a figure with Munzner's idioms, or critiques one |
| `/kit:tables` | Designs, writes and renders a table, or critiques one table or all of them |
| `/kit:explainer` | Makes an interactive page that explains an idea with formulas, and tests it in a browser |
| `/kit:writing` | Drafts and edits prose and Markdown reports from the argument down, and gives a referee's read |
| `/kit:slides` | Creates and revises Beamer talks from the kit's template, slide by slide |
| `/kit:review` | Codex reviews a code change; Claude checks every finding |
| `/kit:release` | Audits, builds and reruns the replication package, and has a second Claude read it |

| lit skill | What it does |
|---|---|
| `/lit:search` | Plans and runs a literature search on the indexes and the web, with a record of every call |
| `/lit:screen` | Screens the papers by your written criteria, on title and abstract and then on the full text, and reports the PRISMA flow |
| `/lit:retrieve` | Gets the full texts of the papers you select |
| `/lit:collection` | Keeps one store of the papers across your projects, with their text and what each project decided, for Claude to search first |

## Guide

| Page | What it covers |
|---|---|
| [Install in full](guide/install.md) | Prerequisites, lit's settings, changing a project, updating, uninstalling |
| [How it works](guide/how-it-works.md) | The detailed diagram, session start, folders, checkpoints, lessons, code review |
| [Code and parameters](guide/code-and-parameters.md) | The library, the pipeline, the parameter files, the code gate, declared inputs |
| [Decisions](guide/decisions.md) | The decisions file, the decision behind each setting, changing a decision |
| [Numbers, tables and figures](guide/numbers-tables-figures.md) | `numbers.tex`, the paper's checks, the table files, `/kit:tables`, `/kit:figures` |
| [Explainer pages](guide/explainers.md) | When to use one, how it is made, what is checked, publishing |
| [Writing](guide/writing.md) | `/kit:writing`, the referee read, reports, references |
| [Replication](guide/replication.md) | The release audit, build, fresh reader and check |
| [Customizing](guide/customizing.md) | The defaults, where projects go, launchers, folders |
| [lit](plugins/lit/README.md) | Search, screening, retrieval, the lookup, time and tokens, settings |

## Credits

- `/kit:figures` builds on Tamara Munzner's *Visualization Analysis & Design* (2014) and her lecture decks ([sources](guide/numbers-tables-figures.md#kitfigures)).
- The reference lookup and `/kit:writing`'s referee read are adapted from Research Desk (github.com/najikay/claude-research-skills) by Naji Kayal, under the Apache License 2.0. Its licence and notice ship in `plugins/kit/licenses/research-desk/` and `plugins/lit/licenses/research-desk/`.
- `/kit:tables` draws on Gelman, Pasarica and Dodhia (2002) and on Wainer (1995) ([sources](guide/numbers-tables-figures.md#kittables)).

## Known issues

See [plugins/kit/KNOWN-ISSUES.md](plugins/kit/KNOWN-ISSUES.md) and [plugins/lit/KNOWN-ISSUES.md](plugins/lit/KNOWN-ISSUES.md).

## Development

`bin/setup.sh` creates `.venv` with the test dependencies (`KIT_PYTHON` picks the Python, 3.12 or later).
Run the tests with `.venv/bin/python -m pytest` and `Rscript -e 'testthat::test_dir("tests/r")'`.

## License

MIT; see [LICENSE](LICENSE). Code and text adapted from Research Desk are under the Apache License 2.0; see [plugins/kit/licenses/research-desk](plugins/kit/licenses/research-desk/) and [plugins/lit/licenses/research-desk](plugins/lit/licenses/research-desk/).
