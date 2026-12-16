# Numbers, tables and figures

This page covers how the paper's numbers, tables and figures come from code, and the commit checks that keep them that way. Back to the [front page](../README.md).

## Generated numbers

- Each language's `make_numbers` script writes `numbers.tex`, one LaTeX macro per result.
- The claims ledger records which script produced each macro.
- A `make_numbers` script also runs on its own, without the kit, so a replication package rebuilds `numbers.tex` from the code alone.
- The paper and the talks use the macros.
- A git hook blocks a commit that adds a hand-typed number to the paper or the slides. In the paper, it also blocks a table that prints a negative number with a hyphen, uses stars without a legend, or gives a star a different threshold from the paper's other tables. See [The paper's checks](#the-papers-checks).

`/kit:numbers` covers the generated number macros and the number and table checks. Use it when you add a number, or when a commit is blocked by the numbers or table check.

## The paper's checks

The paper's clone gets its own pre-commit hook, which runs two checks on what the commit stages. A commit is blocked if either check finds more problems than its baseline allows.

### Numbers

- The check flags a number typed in the manuscript in place of a macro from `numbers.tex`.
- A number that isn't a result (a year, a conventional threshold such as `$\alpha = 0.05$`, a number in a name) keeps its line by ending it with `%num-ok`.
- The talks in `slides/` get the same check from the code repo's hook.

### Tables

The check covers the tables the manuscript inputs, and every `.tex` file directly in `tables/`. It flags:

- a negative number printed with a hyphen (`-0.18`), which LaTeX sets as a hyphen and never as a minus sign;
- significance stars with no legend in the table;
- a legend whose thresholds differ from what most of the paper's tables say.

The code that writes a table prints a negative as `$-$0.18` or `\ensuremath{-}0.18`. siunitx and dcolumn columns set their own minus, and `numbers.tex` already prints its negatives with a real minus.

Warnings and exceptions:

- A negative zero printed with a real minus (`$-$0.0`) is a warning and doesn't block. So is a table input the check can't find.
- A negative zero printed with a hyphen (`-0.0`) blocks, as a hyphen.
- A line that has to keep a form ends with `%table-ok: <reason>`.
- A table whose legend is given elsewhere is marked with `%legend-ok: <reason>`.

`kit lint_tables.py --project . --report` lists where the paper mixes two forms of one thing, such as p-values with and without a leading zero, or captions with and without a final period. Which form to use is the project's choice; the report only shows the mix.

### The ratchet

Each check counts its findings in the whole paper and keeps the count in a baseline file: `.lint_baseline` for numbers, `.lint_baseline_tables` for tables.

- A commit that raises a count is blocked.
- A commit that lowers a count lowers the baseline in the same commit.
- The table baseline holds while a table input is unresolved or a file can't be read.

So an existing paper keeps committing from the day it's attached, and the counts only go down. A paper attached before 0.5.0 needs nothing for the table check: its first paper commit sets the table baseline from the last commit's count.

To list the findings without committing:

```
kit lint_numbers.py --project . --gate paper -v
kit lint_tables.py --project . -v
```

## The table writer

The table writer writes tables that pass these checks.

```
kit scaffold.py add-tables r|python --stars '*:0.1,**:0.05,***:0.01'
```

Use `--no-stars` in place of `--stars` for a paper without stars. The command:

- copies `tex_tables.R` or `tex_tables.py` into the project's library, where the project owns it;
- appends the paper's table settings to `analysis/params.yml`: the star rule, decimals, thousands separator, brackets for standard errors and intervals, the p-value form, the notes and the table's size.

What the writer guarantees:

- Every number goes through one formatter with a real minus.
- Stars and their legend come from the same thresholds.
- A p-value is never printed as zero or on the other side of a threshold.

How a driver uses it:

- A driver builds the style once, `style <- table_style(param)`, and overrides a setting for one table by name (`table_style(param, size = "scriptsize")`).
- Variable names print as the paper's labels, plain text in `analysis/params.yml` that the figures share (`table_label(name, param)`).
- The writer uses base R or Python's standard library only, so the paper's replication code runs without the kit.
- Your usual settings for new papers go in `kit customize table-style` (see [Customizing](customizing.md#changing-the-defaults)).

`/kit:tables` covers designing a table with the writer.

## `/kit:tables`

Use `/kit:tables` when you make or review a table, or add the table writer.

1. It settles the paper's table conventions and variable labels once.
2. It agrees with you, and records, what each table compares and what it says, and whether a figure would say it better.
3. It picks a layout from a catalogue of table idioms with exemplars from top journals.
4. It writes the table with the table writer and renders it with the manuscript's own preamble, so Claude and you can look at it.

It also critiques one table or reviews them all.

**Sources.** `/kit:tables` draws on Gelman, Pasarica and Dodhia, "Let's Practice What We Preach: Turning Tables into Graphs" (*The American Statistician*, 2002), and Wainer, *A Study of Display Methods for NAEP Results: I. Tables* (ETS Research Report RR-95-10, 1995), each cited by page. Its idioms come from the tables of recent papers in top journals of economics, political science, sociology and demography, criminology, public health and medicine, statistics, and computing. Each idiom cites published exemplar tables by article and table number, and none is reproduced.

## `/kit:figures`

Use `/kit:figures` when you make or review a figure. It designs a figure from its data and the reader's task with Munzner's idioms, or critiques an existing one.

1. It records each figure's data, the reader's task and the chosen idiom in a short spec.
2. It checks the design against a catalogue of 52 visualization idioms.
3. Only then does it write the plotting code, as a library function whose sizes and other numbers are parameters.

**Sources.** `/kit:figures` builds on Tamara Munzner's framework in *Visualization Analysis & Design* (2014) and her lecture decks. Each idiom file cites the deck pages it draws on. Idioms marked `origin: kit` are the kit's own, built in her terms. Idioms you add are marked `origin: own` (see `idiom <id>` in [Customizing](customizing.md#changing-the-defaults)).
