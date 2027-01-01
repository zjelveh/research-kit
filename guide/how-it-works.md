# How it works

This page shows how the parts of the kit connect, what a session in a kit project starts with, when the kit stops Claude, what a kit project holds, and the skills for checkpoints, lessons and code review. Back to the [front page](../README.md).

## The parts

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
        skills["/kit:notes, /kit:lit, /kit:numbers, /kit:figures, /kit:code, /kit:tables, /kit:explainer, /kit:writing, /kit:slides, /kit:release"]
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

## Session start

Every session in a kit project begins with three things:

- the rules;
- the project's current state, `state/CURRENT_STATE.md`;
- a status block: uncommitted changes, new commits on Overleaf, hand-typed numbers in the paper and the slides, the settings and questions that wait for you, and the code review status.

A second hook runs after each of Claude's web fetches: a PDF that a fetch opened is stored at once in the project the fetch ran in (see [What is stored, and where](#what-is-stored-and-where)).

Outside kit projects the kit does nothing.

## When the kit stops Claude

In a kit project, the first time in a session that Claude is about to take one of these actions, the kit stops it and says what to do first:

| Action | What Claude does first |
|---|---|
| Changing the paper's prose | Shows you the new text and waits for your approval |
| Typing a number into the paper | Takes the number from the numbers file (`/kit:numbers`) |
| Citing a source with no copy in the library | Stores the source, or records why it can't (`/kit:lit`) |
| Creating a code file | Runs `/kit:code` |
| Adding or changing an analysis setting without [a mark](decisions.md#where-a-settings-value-comes-from) | Adds the mark, and asks you first if the choice can change a result |
| Writing code that breaks a [code rule](code-and-parameters.md#code-rules-for-new-code) | Changes the line, or gives the reason for an exception |
| Changing a table's or a figure's code | Starts in `/kit:tables` or `/kit:figures`, where you choose the design |
| Searching the web | Uses `/lit:search`, if the search is for sources |

Claude then takes that step, and the action goes through when it tries again. Citations stop Claude once for each source without a copy, and code rules once for each rule. After the conversation is compacted or cleared, each stop can happen once more, because the summary may have dropped what Claude was told.

When Claude downloads a PDF or a web page with `curl` or `wget`, the kit tells it to store the file.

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
├── notes/                    argument, outlines, research questions, memos, notation, literature, figure specs, explainer pages
│   └── lit/                  the literature map, searches, and the library of sources
└── state/                    CURRENT_STATE.md, DECISIONS.md, CLAIMS_LEDGER.md
```

## What is stored, and where

Every document that the paper cites or relies on has a stored copy, whether Claude downloaded it or you supplied it: in the project, or in lit's collection when the project uses it. Claude's own folders for a session are temporary: many systems empty them at a restart.

| Folder in `notes/lit/` | Contents | In git |
|---|---|---|
| `pdfs/` | Cited papers, named by their `.bib` keys | No |
| `sources/` | Every other source: reports, laws, codebooks, web pages | No |
| `inbox/` | The download list (`needs_download.md`), what you download from it, and Claude's downloads until they are stored | No |
| `sources.csv` | The index: each file's reference, title, link, date and checksum | Yes |

- `/kit:lit` stores a source as soon as it is found, and `sources.py check` lists the references without a copy and the files that were lost. A download goes to `inbox/` first and is copied into the library from there, so it never replaces a stored file.
- `sources.py needs` writes the download list for you. Save the files in `inbox/` under any name, and Claude files them.
- `/kit:checkpoint` looks for documents that are only in the session's temporary folders, and, in a project that uses lit's collection, for library files that the collection lacks.
- In a linked git worktree, the files go to the main checkout, so removing the worktree never removes a source.
- The files are on your computer only. Git doesn't track them, most of them are under copyright, and `git clean -fdx` deletes them: back up the project folder.

In a project that uses [lit's collection](../plugins/lit/README.md#litcollection) (its `lit.toml` says `collection = "in"`), a cited paper or another source that is a PDF or a Word file goes into the collection, one copy for all your projects, and not into `pdfs/` or `sources/`. The index still has its name, and `sources.py path` says where each stored file can be opened. Private sources, web pages and the other kinds stay in the project.

- `sources.py collect` adds the project's older copies to the collection and deletes no file. `sources.py collect --delete` counts the copies that could go, and deletes them only once you agree, in that project's session.
- `sources.py restore` copies the files back out of the collection into the project.
- Keep the collection's folder in a synced or backed-up place: it has the only copy of those files.

## Checkpoints

`/kit:checkpoint` updates `CURRENT_STATE.md` before a session ends, so the next session starts where this one stopped. Run `/kit:checkpoint [quick|full]` when you end a session, or before a compaction.

| Mode | What it does |
|---|---|
| `quick` | Updates `CURRENT_STATE.md`, asks you about proposed settings and open questions, and commits the files it changed |
| `full` | The same, plus decisions, pointers, the ledger check, repo status, the code map and the library's check |

## Lessons

When you correct Claude and want the correction kept, `/kit:learn` saves it in one place:

- Claude Code's own `~/.claude/CLAUDE.md`, for how Claude works with you in every project, kit or not;
- your rules, for every kit project;
- your voice or writing patterns;
- your slide or figure style;
- a venue file;
- or the project's `CLAUDE.md`.

Use it for a correction that should hold from now on. The personal files live in your personal folder; see [Customizing](customizing.md#lessons-in-your-personal-folder).

## Code review

`/kit:review` needs the Codex CLI, installed and signed in.

1. Codex reviews a code change.
2. Claude checks each finding against the code.
3. Claude proposes fixes for your approval.

In a kit project, Codex also checks the change against your rules for every kit project, Claude Code's `~/.claude/CLAUDE.md`, the project's `CLAUDE.md`, and the kit's skills for code, numbers, tables and figures, with your figure style. Each review sends these files to Codex.

Run it before you report a change to 2+ code files as done.
