---
id: replication-across-choices
name: Replication across analyst choices
figure_alternative: specification-curve
---
## What the reader compares

One estimate as the analyst changes one choice at a time (coding, estimator, weights, sample rule, matching), usually against a published original or the paper's preferred specification: whether the finding survives, and which choice moves it.

## Layout

- Choices as columns, with the original or preferred specification in column 1; rows of X marks under the estimates say which choice each column changes.
- A cumulative ladder, where each column adds one correction to the one before, so each shift in the estimate traces to one change.
- Long, for many estimators: estimators as rows, with the estimate and its diagnostics across the columns.
- Two or more schemes (measures, match rules) as row blocks with the same rows and columns, so the reader compares block against block.
- The original or main specification first, and labelled as such.

## Cells

- The estimate with its standard error below (political science) or its 95% interval on one line (medicine); a p-value alone when the only question is whether the finding survives (statistics and methods).
- Diagnostics beside each estimate when credibility differs across estimators: effective sample size, the most influential units, extrapolation (statistics and methods).
- Decimals fixed by column, from what the standard errors support.
- One symbol for "not applicable", defined in the note.

## Summary rows

- X rows naming the choice each column makes, one row per choice.
- N for each column, since sample rules change it.
- A baseline row (an empty or controls-only model) when fit statistics are compared.

## Variants

- A cumulative ladder of corrections to a published estimate (political science).
- Estimators as rows, with credibility diagnostics (statistics and methods).
- Estimand definitions as rows (statistics and methods).
- Two measurement schemes as row blocks sharing columns (sociology and demography).
- Match-resolution strategies as row blocks, the main analysis among them (public health and medicine).

## Common faults

- A ladder of mostly empty cells, with a fit statistic that is the same in every column.
- Only one choice marked in the X rows, the others left for the reader to infer from the regressors.
- Choices stacked above a single row of results, so the reader has to read down to find what changed.
- No N, and stars that don't match the ratio of coefficient to standard error.
- Blank and NA cells used for different cases with no note; values printed as −0.000.
- Control rows repeated in every block that add nothing to the comparison.
- A one-row table that could be a sentence.

## When a figure does better

With more than a handful of choices, a specification curve (estimates sorted by size, with the choices marked below) shows at once whether the finding survives and which choices drive it. With a few choices, an interval plot with one row per choice does the same. The table goes to the appendix for the exact values and diagnostics.

## Exemplars

- Quinn, K. M., G. Liu, L. Epstein, and A. D. Martin (2026). What to observe when assuming selection on observables. *Political Analysis* 34(1): 1–22. Table 1. https://doi.org/10.1017/pan.2025.10003
  Effective sample size, the most influential units and extrapolation sit in the same row as each estimator's estimate, so the reader judges credibility and size together.
- Hällsten, M., and M. Kolk (2023). The shadow of peasant past: Seven generations of inequality persistence in northern Sweden. *American Journal of Sociology* 128(6): 1716–1760. Table 4. https://doi.org/10.1086/724835
  An empty-model row gives the baseline fit, and the two status measures are row blocks with the same columns, so the reader compares them row by row.
- Challen, R., et al. (2021). Risk of mortality in patients infected with SARS-CoV-2 variant of concern 202012/1: Matched cohort study. *BMJ* 372: n579. Supplementary Table S1. https://doi.org/10.1136/bmj.n579
  Each way of resolving multiple matches is a row block with the same predictors, and one block is the main analysis, so the alternatives read against it directly.

## Sources

- The original or preferred specification is the key comparison, so it comes first (Gelman et al. 2002, pp. 126, 129).
- The estimates being compared sit next to each other (Gelman et al. 2002, p. 125).
- No more digits than the standard errors support (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Include only what the reader's plausible questions need, not every control (Wainer 1995, pp. 29, 41).
- A table of many estimates is often clearer as a graph (Gelman et al. 2002, pp. 124, 128–129).
