---
name: tables
description: Use when designing a table for the paper or a talk, critiquing a table or the code that writes it, reviewing all the paper's tables, or adding the kit's table files, in a research-kit project.
---

# Tables

A table is for one comparison the reader makes, and it carries one message. This skill settles the paper's table conventions once, records each table's comparison, message and layout, writes the table with the kit's table files, and renders it with the manuscript's own preamble so you can look at it. The kit's table files and the paper's table check already enforce the mechanical rules (a real minus, stars and their legend, p-values that never print as zero). This skill is about what the table says and how it is laid out.

The layouts are idioms. [idioms.md](idioms.md) indexes them, and each idiom file says what the reader compares, the layout, the cells and the summary rows, common faults, when a figure does better, and exemplar tables from recent papers in top journals. The advice draws on Gelman, Pasarica & Dodhia (2002), "Let's practice what we preach: Turning tables into graphs" (*The American Statistician* 56(2): 121–130), and Wainer (1995), *A Study of Display Methods for NAEP Results: I. Tables* (ETS Research Report RR-95-10), cited by page. [conventions-by-field.md](conventions-by-field.md) gives each field's conventions with their sources.

## The paper's conventions

What every table in the paper does the same way lives in `notes/table-conventions.yml`, settled with the user before the paper's first table is designed, critiqued or reviewed under this skill:

```yaml
field: economics                 # the field or target journal the conventions start from
parentheses: se                  # what follows an estimate: se | ci | none
uncertainty_note: Standard errors clustered by county in parentheses.
summary_rows: [n, mean_outcome]  # their order; their labels are label_n, label_mean_outcome
controls: rows                   # rows (one per set, marked with label_yes/label_no) | header | notes
fixed_effects: rows              # rows | header | notes
panel_titles: "Panel A: <title>"
float: manuscript                # manuscript: the manuscript has the float and the caption, and \inputs the
                                 # table; writer: tex_table() writes the float (only without plain_tables)
wide: smaller font, then landscape
missing: not applicable          # what the marker for a missing value means in this paper
```

- **Settling them.** When the paper already has tables, read them and propose, for each key, the form most of them use, and show where they differ. Otherwise start from the field's section of [conventions-by-field.md](conventions-by-field.md), and check the target journal's own guidelines. The user approves the file. Commit it in the code repo.
- **What isn't here.** How numbers print (minus, separators, stars, p-values, brackets, decimals) is the `table_*` settings in `analysis/params.yml`. Digits are not a convention: the critique compares each table's decimals with what its standard errors support (Gelman et al. 2002, pp. 123, 125; Wainer 1995, pp. 5–6).
- **A key the paper needs that the file lacks** is added with the user's approval.
- **A table that departs** from a convention says why in its record's `departures`.

## Labels

A variable prints under one name everywhere: in every table and every figure. Each name is a parameter in `analysis/params.yml`, plain text, never LaTeX, under a `# Labels` heading followed by a blank line. The comment above each label says exactly what the variable is, so the labels are also the paper's variable dictionary:

```yaml
# Labels: plain text shared by tables and figures; texlabel_<key> overrides one for tables

# Rearrested on any charge within 180 days of release
label_rearrest_180: 'Rearrested within 6 months'

# R-squared row (figures use label_r2)
texlabel_r2: '$R^2$'
```

- **The prefixes `label_` and `texlabel_` are for labels only.** A size or a file gets another name (`legend_size`, not `label_size`), since the code map reads every `label_` parameter as a label.
- **The key** is the variable's name lowercased, with every character other than a–z, 0–9 and `_` made `_` (`age.at.release` → `label_age_at_release`). `label_key()` in `tex_tables` computes it. A name with a character outside ASCII is an error: spell its label parameter out in full.
- **`texlabel_<key>`** is the label as LaTeX for a table that needs math, a non-ASCII symbol (pdflatex stops on `≥`) or special typesetting. Tables use it in place of the plain label, and figures keep the plain one.
- **Shared text is a label too:** `label_n` ("Observations"), `label_mean_outcome`, and `label_yes` and `label_no` for control rows. A one-off header with a slash (`'Pre/Post'`) is a typed-path finding in the code gate. Make it a label, or give it `# literal: <reason>`.
- **In code,** a table reads a label with `table_label(name, param)`, one name at a time: `vapply(param("outcomes"), table_label, "", param = param)` in R, `[table_label(x, param) for x in param("outcomes")]` in Python. A figure reads the plain label with `param("label_" + label_key(name))` in Python, or `param(paste0("label_", label_key(name)))` in R. A package's figure function can't call `param()`, so its driver passes the labels in. Figure code in a language the project has no table files for spells the key out (`param("label_fta")`). In matplotlib, pass `parse_math=False` with a label, since text with two `$` signs is otherwise read as math.
- **A misspelled label** fails when the driver runs, and the reader's "no parameter" error names it. The code gate doesn't see label reads, since `table_label()` calls `param()` for the driver. Changing a label means rerunning every table and figure driver that reads labels.

## The record of a table

Each table has a record, `notes/tables/<table>.yml`, named after the table's file in the paper's tables folder without `.tex`:

```yaml
table: effects_main
script: analysis/tables/effects_tables.R
idiom: main-effects-across-outcomes
place: main                      # main | appendix | slides
comparison: The change in each outcome after the reform, against its level before.
message: Release rose by a third; rearrest did not change.
rows: outcomes (5)
columns: estimate with its standard error; mean before the reform; estimate as a share of that mean
panels: none
figure:
  decision: table                # table | both (a figure in the text, this table in the appendix)
  reason: five headline numbers that the text quotes
departures: []                   # [{convention: <key in table-conventions.yml>, reason: ...}]
accepted: []                     # critique findings the user accepted: [{finding: ..., reason: ...}]
```

Every field is required except `departures` and `accepted`, which are empty by default. Nothing validates the file: write it, read it back, and keep it true to the table. A table made only for a talk is still written to the paper's tables folder, since talks `\input` tables from there (`/kit:slides`), and its record says `place: slides`. When the decision is a figure alone, no table is made and no record is written.

## Design a table

1. **Conventions.** If `notes/table-conventions.yml` is missing, settle it first, with the labels this table needs.
2. **What for.** Agree with the user on the comparison the reader makes, the message in one sentence, and the place: main text, appendix or slides. Don't go on without agreement.
3. **Table or figure.** Ask this for every results table. When the comparison is many estimates along one dimension (subgroups, specifications, horizons, bandwidths, models), propose a figure, with the full table in the appendix for the exact values (Gelman et al. 2002, pp. 124, 128–129). A few headline numbers the text quotes, values the reader looks up, and tables of words stay tables. For a figure, hand the comparison and the message to `/kit:figures` as its `why`, and agree with the user which of its eight tasks fits. With `both`, the appendix table gets a record. Record the decision and the reason.
4. **Idiom.** Read [idioms.md](idioms.md), then the one or two idiom files that fit. Show the user each one's layout (what it puts next to what) and its exemplars, and let the user choose.
5. **Record.** Write `notes/tables/<table>.yml`.
6. **Code.** A library function takes the results and returns the table as plain data: its numbers and its layout. The table's driver writes it.
   - **The numbers:** one row per number the table prints, unrounded, in the unit it prints (percent, points), with its standard error, p-value or interval in the same row.
   - **The layout:** the columns, rows and panels in order, and how each cell prints (decimals, stars, what is under the estimate). Labels come from `table_label()`. `plain_table()` puts the two together. It refuses a number that has no place in the layout, and a place that has no number.
   - **The driver** reads the style once, `style <- plain_table_style(param, param_path)`, then calls `write_plain_table(table, param_path("wages_table_file"), style)`. It defines no functions of its own (`/kit:code`).
   - **What it writes:** the table's LaTeX; a CSV of the unrounded numbers, in the folder that `table_numbers_folder` names; and `table_commands.tex` beside the tables, with the commands `\tabnotes` and `\starlegend`.
   - **One function per layout,** extended with arguments rather than copied for each table. The comments in the project's `plain_tables` file describe each function and its arguments.
   - **Without the `plain_tables` file,** offer `add-tables` (below) and ask first. If the user declines, build the table with the older functions (`tex_number()`, `table_row()`, `tex_table()`, `write_tex()`), as the project's other tables do.
7. **Caption and notes.** They are in the manuscript, around the table's `\input`. Write them as a draft in your scratch folder:
   ```latex
   \begin{table}[htbp]
   \centering
   \caption{Effects of the program on wages.}
   \label{tab:wages}
   \input{tables/wages}
   \tabnotes{Dollars an hour. Standard errors clustered by county in parentheses. \starlegend}
   \end{table}
   ```
   - The notes give the unit, the sample and its dates, how the standard errors were computed, and `\starlegend` if the table has stars. A number in the notes is a macro from `numbers.tex`.
   - Show the user the caption and the notes as text.
8. **Check and render.** Run the driver.
   - Compare the CSV with the results it came from: the right rows, columns, units and sample.
   - Render the draft (below) and look at every page image.
9. **Approve and commit.** Show the user the image. After approval:
   - put the draft in the manuscript, and the first time also `\input{tables/table_commands}` in its preamble;
   - commit the library function, the driver, the CSV and the record in the code repo;
   - commit the table, `table_commands.tex` and the manuscript in the paper repo, and push to Overleaf unless the user declines.

## Add the table files

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" scaffold.py add-tables r|python --stars '<marker>:<threshold>,...'
```

The command copies two files into one library folder: `tex_tables`, which formats each number, and `plain_tables`, which turns a plain table and its layout into LaTeX. It also adds the `table_*` settings that `analysis/params.yml` lacks, and commits all of it. The project then owns both files. Edits are fine, and a rerun never overwrites them.

- **The star rule.** Ask the user for it before you run the command. For a paper without stars, use `--no-stars` in place of `--stars`. When the paper already has tables with stars, read their legends and propose the rule most of them use.
- **When the star rule is already set,** don't ask, and leave out both star options. It is set when `analysis/params.yml` has `table_star_thresholds` and `table_star_markers` (when you add the second language, for example), or when `kit which table-style` prints a personal file that sets them.
- **The folder.** If several library folders could have the files, the command lists them and stops. Rerun it with `--into <folder>`.
- **A `tex_tables` file that is older or edited** stays as it is. If it lacks a function that `plain_tables` calls, the command names the function and stops. Copy it from the kit's template (`"${CLAUDE_PLUGIN_ROOT}/templates/tables/"`) into the project's file, commit, and rerun.
- **The commit check** refuses new table LaTeX in that language's code once `plain_tables` is in the library. Functions that had table LaTeX before can still be edited.
- **The paper's style** is the `table_*` settings, which change only with approval, like any parameter. A table that needs another value overrides it by name: `plain_table_style(param, param_path, size = "scriptsize")`. The commit check refuses a number typed in a driver, so a number that overrides a setting is a parameter of its own, named for the table (`balance_table_decimals`, not a `table_` name), with a comment that says why. A text override that several tables share is a parameter too.
- **LaTeX packages.** The paper loads `booktabs`, and `pdflscape` for a landscape table.

## Render a table

```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" tables.py render --project "${CLAUDE_PROJECT_DIR}" --out <scratch folder> <table>
```

- `<table>` is a name in the paper's tables folder (with or without `.tex`), or a path to a `.tex` file. `--out` is a folder in your scratch space: one inside the project or the paper clone is refused, and nothing is written there.
- **A draft of the caption and notes** can be `<table>` too: a `.tex` file in your scratch folder, with the table's `\input` as the manuscript would have it. When the manuscript doesn't load `table_commands.tex`, the image has its commands anyway, and a warning gives the line to add to the preamble.
- **The manuscript** whose preamble is used is the paper's root file that inputs the table; for a new table, the root that inputs `numbers.tex` and the most tables. When that is still not one file (a supplement that inputs the same tables, say), it exits 2 listing them: pass `--main <file>`, a path in the paper clone.
- **The engine** comes from the manuscript's `% !TEX program` line, else the clone's `latexmkrc`, else the preamble (lualatex for `\directlua` or `luacode`, xelatex for `fontspec`), else pdflatex. Overleaf keeps its compiler setting outside the clone, so a paper that sets it only there needs `--engine xelatex` or `--engine lualatex`.
- It prints the path of each page's image. It warns when there is more than one page (a long table, or a float the preamble sends to the end) and when a float is taller than the page, so the image cuts it off.
- Citations and cross-references print as `?` and `??`, since no BibTeX runs. A table for a talk renders with the paper's look: the image is for checking content, not the slide's design.
- A failed compile exits 2 with the log's first error and the log's path. There is no fallback preamble. When `\documentclass` sits in a file the manuscript inputs, name the manuscript with `--main`.

## Critique a table

1. Start from the table file or the script that writes it. If it has no record, rebuild one from the table, and confirm `comparison` and `message` with the user.
2. Render it, and go through:
   - the compared numbers next to each other (Gelman et al. 2002, p. 125);
   - one kind of quantity per dimension (Wainer 1995, p. 36);
   - the conventions and the labels;
   - units in the headers, not the cells (Wainer 1995, p. 5);
   - decimals against the standard errors;
   - the notes: the unit, the sample and its dates, how the uncertainty was computed, the star legend, and whether each still describes the table;
   - row order that means something, not alphabetical or by ID unless the reader looks entries up (Gelman et al. 2002, p. 122; Wainer 1995, pp. 8, 27);
   - the idiom's common faults, and whether a figure would do better;
   - the table check's findings for the file: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" lint_tables.py --project "${CLAUDE_PROJECT_DIR}" -v`.
3. Report the findings, most serious first. Propose each fix as a before/after of the code, with renders of both, and wait for approval, one fix at a time. A fix changes how results are shown, never the results.
4. Carry out approved fixes through design steps 6 to 9. A finding the user accepts goes in the record's `accepted`, with the reason.

## Review the paper's tables

1. Settle the conventions if they are missing.
2. **Stale tables.** The paper clone must be pulled, and the kit's folders in it clean: `git -C <paper> status --porcelain -- <tables folder> <figures folder>` prints nothing (the folders beside `numbers.tex`'s `generated/` folder). If not, stop and ask. Find each included table's writer, from its `% Generated by` line or the code map's pipeline section. With the user's OK, rerun the drivers, then run the same `status --porcelain`. A modified file means the paper showed stale output; a new file is one a driver writes that the paper never had. Then, with approval, commit the regenerated files in the paper repo, or restore the modified ones (`git -C <paper> restore -- <folders>`) and remove the new ones (`git -C <paper> clean -f -- <folders>`). Do the same with the CSVs those drivers wrote in the code repo, in the folder that `table_numbers_folder` names. List any table with no writer.
3. **Across tables:**
   - labels and summary rows against the conventions;
   - an estimate shown in two tables, or in a table and `numbers.tex`, is the same number;
   - table files that nothing includes;
   - mixed forms of one thing: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" lint_tables.py --project "${CLAUDE_PROJECT_DIR}" --report`.
4. Report the findings grouped by kind, then fix them through the critique, one table at a time.

## Done when
- [ ] The record exists, unless the decision was a figure alone.
- [ ] The user agreed the comparison and the message, chose the idiom, and approved the caption, the notes and the rendered image.
- [ ] The library function, the driver, the CSV and the record are committed in the code repo, and the table, `table_commands.tex` and the manuscript in the paper repo.

## Stop and ask
- No results exist yet for the table.
- No idiom fits: show the closest. A new idiom is a kit change.
- The conventions don't cover what the table needs.
- The paper clone isn't pulled and clean for a review.
- `tables.py` exits 2.
