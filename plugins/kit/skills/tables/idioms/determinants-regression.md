---
id: determinants-regression
name: Determinants regression (full model)
figure_alternative: interval-plot
---
## What the reader compares

Many predictors of one outcome at once: which are associated with it, in which direction and how strongly. No single coefficient is the point. The reader scans down the column for the predictors that matter, and sometimes across to see whether the pattern holds in another sample or model.

## Layout

- Predictors as rows, in blocks by theme, with each block's reference category named in its label.
- Within a block, rows in an order that means something, such as the order the text discusses them, not the order the software printed them.
- Columns for outcomes, sites, samples or model codings; one column when there is one model.
- For a hybrid panel model, between and within effects as side-by-side column groups. For a multilevel model or a meta-regression, labelled fixed and random parts.
- Fit statistics and counts in a block at the bottom.

## Cells

- The coefficient or ratio (odds, incidence-rate or rate ratio) with its standard error in parentheses or its 95% interval in brackets. One measure of uncertainty is enough.
- A header or note that says when coefficients are exponentiated.
- Predictors scaled so that small but real effects don't print as .00 or 1.00, for example per 10 days rather than per day.
- Stars at .05, .01 and .001 are common (sociology, criminology); intervals can replace them.

## Summary rows

- N, and the number of units at each level for multilevel or panel data.
- Variance components and the ICC for a multilevel model.
- R² (overall, between and within for a panel model), or AIC and BIC.
- A joint F-test when the question is whether the predictors together say anything.

## Variants

- Between and within effects of a hybrid panel model, side by side (criminology).
- A meta-regression of many estimates on study features (sociology and demography).
- A sorting test: covariates predicting which side of a threshold a unit falls on, with placebo thresholds as a benchmark and a joint F-test (political science).
- Items of a risk tool predicting each outcome, with reference categories in lettered footnotes (criminology).
- The full model with every control, down to season and county dummies (criminology).

## Common faults

- The quantities of interest at the bottom, after long runs of nuisance terms, over a page break.
- No N.
- Star markers that don't match the legend, or symbols the legend never defines.
- Log-odds, standard error, z, odds ratio and interval all printed, saying the same thing five times.
- Too few decimals, so estimates print as .00 [.00, .00] or 1.00 [1.00, 1.00].
- Raw software variable names as labels.
- p printed as 0.000.

## When a figure does better

When the reader cares about a few focal terms, an interval plot of those terms on a common scale, grouped by block, shows direction and size at once. The full model then goes to an appendix table, where the reader who wants every control can find it.

## Exemplars

- Lersch, P. M. (2023). Change in personal culture over the life course. *American Sociological Review* 88(2): 220–251. Table 5. https://doi.org/10.1177/00031224231156456
  Intervals in brackets take the place of stars, the fixed and random parts are labelled, and rows count both the effects and the level-2 units.
- Nivette, A., L. Echelmeyer, F. Weerman, M. Eisner, and D. Ribeaud (2022). Understanding changes in violent extremist attitudes during the transition to early adulthood. *Journal of Quantitative Criminology* 38(4): 949–978. Table 5. https://doi.org/10.1007/s10940-021-09522-9
  Between- and within-person effects sit side by side, so each predictor's two effects read across one row, and N is given for both observations and people.

## Sources

- Decide what the table is for: one that serves both the reader and the archive does both badly, so the full model can go to an appendix (Wainer 1995, pp. 2–3, 41).
- Rows ordered by theme or another natural order, not by the software's or the alphabet's (Gelman et al. 2002, pp. 122, 127).
- Natural units, so each coefficient means something (Gelman et al. 2002, p. 124).
- No more digits than the uncertainty supports (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- A table of many estimates is often clearer as a graph (Gelman et al. 2002, pp. 124, 128–129).
