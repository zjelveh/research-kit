# How it works

This page shows how the parts of the kit connect, what a session in a kit project starts with, what a kit project holds, and the skills for checkpoints, lessons and code review. Back to the [front page](../README.md).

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

## Session start

Every session in a kit project begins with three things:

- the rules;
- the project's current state, `state/CURRENT_STATE.md`;
- a status block: uncommitted changes, new commits on Overleaf, hand-typed numbers in the paper and the slides, and the code review status.

Outside kit projects the kit does nothing.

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

## Checkpoints

`/kit:checkpoint` updates `CURRENT_STATE.md` before a session ends, so the next session starts where this one stopped. Run `/kit:checkpoint [quick|full]` when you end a session, or before a compaction.

| Mode | What it does |
|---|---|
| `quick` | Updates `CURRENT_STATE.md` and commits the files it changed |
| `full` | The same, plus decisions, pointers, the ledger check, repo status and the code map |

## Lessons

When you correct Claude and want the correction kept, `/kit:learn` saves it in one place:

- your rules;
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

Run it before you report a change to 2+ code files as done.
