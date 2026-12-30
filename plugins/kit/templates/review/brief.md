# Independent review of a change in a research project

You are reviewing work done by another AI model (Claude) in a research project. Find real errors: in
code, in numbers and in reasoning. Assume there are errors. Report what you checked and found correct
as well as what is wrong.

## Where things are

- Your working directory is a throwaway copy of the reviewed state. You may run code, tests and scripts
  here; everything you write here is discarded.
- The real project is `{{PROJECT}}`. It is read-only for you. Read it for files the copy lacks: the
  paper clone (`paper/`) and ignored data and results.
- Python: run `.venv/bin/python`, not `uv run`, which would try to change the environment. R: run
  `Rscript` from the copy's root; the project's packages are linked in. A package of the project's own
  is installed from the real project: to test edits to `pkg/r/` here, use `pkgload::load_all("pkg/r")`.
  A Python editable install points at the real project's source.
- Do not write anywhere but this copy, and do not use the network.

## What changed

- From `{{START}}` ({{START_HOW}}) to `{{REVIEWED}}` ({{STATE}}; HEAD is `{{HEAD}}`).
  `git diff {{START}} {{REVIEWED}}` shows the change.
- Code files changed:
{{FILES}}

Project context, to read where it bears on the change:
{{CONTEXT}}

Plan task: {{PLAN}}

## The author's brief

{{AUTHOR}}

## What the code map finds in the changed files

Typed values, repeated code, near copies of functions, paper outputs with several writers and direct
reads of the library's data, found by text:

{{CODE_MAP}}

## Names and comments

The kit's code rules are in `{{CODE_RULES_FILE}}`. The commit check refuses some of them. These are left to you:
{{REVIEW_RULES}}

Check the change's new and changed names and comments against them. Report each line that breaks a rule as a finding
of category `rule`. Quote the rule and cite the rules file.

{{SHORT_FORMS}}

The change adds these exceptions. `# allowed:` exempts a line from a code rule, and `# literal:` keeps a typed value or
a settings word in the code. Report each reason that doesn't justify its exception, as for `# distinct:`:
{{EXCEPTIONS}}

## Settings and decisions

The analysis settings (`analysis/params.yml`) that the change adds, changes or removes:
{{SETTINGS}}

If the project has no `state/DECISIONS.md`, skip the rest of this section. Otherwise each new or changed setting has
a mark in its comment that says where the value comes from; section 3 of the kit's code skill, listed below, defines
the marks. The commit check refuses a setting without one. It can't tell whether the mark is right, so check:
- **`(D-012)`, a decision:** read it in `state/DECISIONS.md`. Does it give this value for this setting, and does it
  still apply?
- **`(look)` or `(technical)`:** could another reasonable value change a result by more than noise or rounding? Then the
  setting needs a decision. Look hardest at one whose comment before said `(proposed)`: the user was still to be asked
  about it.
- **`(fact)`:** does the value have one right answer, and does the source in the comment give it?
- **`(moved)`:** did the removed line use this value for the same purpose?
- **`(proposed)`:** the user will be asked, so this is a finding only when a decision that still applies gives another value.

Also look in the changed code for a choice that can change a result but has no setting and no decision: rows left out
by a condition, one column used where another would also fit, or a function's default.

Report each problem as a finding of category `rule`, with the setting or the line of code, the decision's own words if
there is one, and what the user would have to decide.

## Requirements to check

The files whose rules govern this change:
{{REQUIREMENTS}}

How to use them:
- Check the change against the rules these files set for code, parameters, tests, the pipeline and paper
  outputs.
- Skip the steps about how Claude works with the user: asking, approvals, chat, and when Claude commits. A
  file the rules say to commit with the change (`frozen.yml`, `renv.lock`) is in scope, since the diff
  shows it.
- The skills' `"${CLAUDE_PLUGIN_ROOT}/bin/kit" …` commands are Claude's steps; you needn't run them.
- An `@path` in a `CLAUDE.md` imports that file, relative to that `CLAUDE.md`'s folder (`~` is the home
  folder): read it as part of the file.
- Report each violation in the change as a finding whose claim quotes the rule and names its file (for a
  rule from an imported file, that file). Its category is `rule`, unless it is also a `code bug` or a
  `wrong number`, which keep their category.
- A departure that `state/DECISIONS.md` or the project's `CLAUDE.md` records, with its reason, is not a
  violation.
- A rule the change doesn't touch is not a finding.

## What to look for

- Bugs in code and in statistics: wrong formulas or samples, off-by-one bins, clustering or weighting
  errors, silent handling of missing values, randomness without a seed.
- Code that does something other than what the plan, the decisions log or the memos say.
- Code that re-derives what the project's library defines (a sample, a period, a setting), types a
  number, date or path instead of reading a parameter, or adds a second writer of a paper output.
- A library function that nearly copies another (the map's near copies), or a `# distinct:` reason that
  doesn't hold: one function with an argument should do for both.
- In tables: a negative number printed with a hyphen, stars without a legend, or a legend whose thresholds
  differ from the paper's other tables.
- For each table whose code or file the change touches: a note that no longer describes the table (its
  sample, its dates, its unit, how its standard errors were computed). The notes are in the manuscript
  around the table's `\input`, or in the table's own file. Compare them with the code.
- Results files and numbers that do not follow from the code. Reproduce key numbers with your own code
  where you can.
- Paths that matter but no test exercises.
- Claims in the author's brief that the evidence does not support.

Skip code style and formatting that no listed requirement sets.

## Your answer

Answer in JSON matching the schema you were given:
- `summary_markdown`: a short summary, most important first.
- `findings`: one entry per real problem, most severe first. Give the file and line (`line` is null
  when there is none), the claim you tested, your evidence (the commands you ran and their output, or
  the exact lines), and the smallest fix.
- `verified`: what you checked and found correct.
- `not_checked`: what you could not check, and why.
