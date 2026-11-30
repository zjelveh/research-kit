---
id: association-matrix
name: Association or agreement matrix
figure_alternative: heatmap
---
## What the reader compares

How strongly pairs of variables, labels or raters go together: which pairs move together, how stable a measure is over time, and whether agreement beats chance.

## Layout

- A square matrix with numbered variables in the rows and only the numbers across the top; print one triangle.
- Means and SDs as the first columns, before the correlations.
- Variables in blocks by role or theme, with each measure's waves in adjacent rows.
- For many pairs and several measures, a long list instead: one row per pair, one column per measure.
- For rater agreement, judges as rows and columns, with chance-level agreement in the header.
- Only the variables the text discusses; the full matrix goes to the appendix.

## Cells

- The correlation or the agreement rate, to two decimals.
- Its uncertainty as a 95% interval below, or as stars defined in the note.
- The n or number of votes below the value when it varies by cell.

## Summary rows

- A diagonal of 1.00.
- Chance-level agreement in the column header.

## Variants

- The APA layout: means and SDs, then the correlations (computing and information science, criminology).
- Rater agreement with the chance level and n in each cell (computing and information science).
- A list of label pairs with several association measures (computing and information science).
- A mixing (homophily) matrix of who interacts with whom (computing and information science).

## Common faults

- A matrix too big to scan, split over two pages, with stars on nearly every cell.
- Six decimals, several near-redundant measures, and p-values in columns of their own.
- Row labels that depend on colour alone.
- The key comparison spread across cells that aren't adjacent.

## When a figure does better

Beyond about ten variables, a heatmap of the matrix, ordered so related variables sit together, shows the structure the numbers hide; the exact values go to the appendix. When the argument rests on a few correlations, a short table of just those does better than the full matrix.

## Exemplars

- Rathje, S., J. J. Van Bavel, and S. van der Linden (2021). Out-group animosity drives engagement on social media. *Proceedings of the National Academy of Sciences* 118(26): e2024292118. SI Appendix Table S10. https://doi.org/10.1073/pnas.2024292118
  Means and SDs lead into a lower-triangle matrix with each correlation's 95% interval below it, and the note defines every marker.
- Zheng, L., et al. (2023). Judging LLM-as-a-judge with MT-Bench and Chatbot Arena. *Advances in Neural Information Processing Systems* (NeurIPS 2023, Datasets and Benchmarks Track). Table 5. https://proceedings.neurips.cc/paper_files/paper/2023/hash/91f18a1287b398d378ef22505bf41832-Abstract-Datasets_and_Benchmarks.html
  Each setup's header prints the agreement two random judges would reach, and every cell gives the number of votes behind its agreement rate.

## Sources

- Include only the data the reader's plausible questions need (Wainer 1995, pp. 29, 41).
- Round heavily, usually to two digits (Wainer 1995, p. 5).
- Rows ordered by theme, not by ID or alphabet (Gelman et al. 2002, pp. 122, 127).
- Label directly (Gelman et al. 2002, p. 122).
- Graphs for structure, tables for single values (Wainer 1995, p. 40; Gelman et al. 2002, pp. 124, 128–129).
