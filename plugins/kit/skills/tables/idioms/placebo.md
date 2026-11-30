---
id: placebo
name: Placebo or falsification test
figure_alternative: interval-plot
---
## What the reader compares

Each placebo estimate against zero. The treatment should not predict outcomes fixed before treatment, and tests run in pre-treatment windows should not reject. The reader scans for nulls, not for sizes.

## Layout

- Placebo outcomes as columns, with one row for the treatment estimate; outcomes as rows when there are too many to fit across.
- Placebo windows as rows (one, two, three pre-treatment periods), with estimators or inference schemes across the columns under spanners.
- The same estimator and sample as the main analysis, named in the note, so the placebo tests the main design.

## Cells

- The coefficient with its standard error in parentheses below (political science, economics), or a p-value for each test (statistics and methods).
- Coefficients and standard errors to the same number of decimals.
- Short column heads, with abbreviations expanded in the note.

## Summary rows

- N for each column.
- No intercept or control rows: they add rows the reader never reads.
- The null being tested, stated in the note.

## Variants

- Pre-treatment outcomes and demographics as placebo outcomes, all in one row (political science).
- Pre-treatment windows of increasing length, crossed with estimators and inference schemes (statistics and methods).
- Placebo rows or columns inside the main-effect or robustness table rather than a table of their own (economics).

## Common faults

- Stars on the intercept, which draw the eye to a row nobody reads.
- Coefficients and standard errors printed to different decimals.
- The same term labelled differently from one placebo table to the next.

## When a figure does better

With many placebo estimates (many outcomes, windows or units), an interval plot with a reference line at zero lets the reader see at once that the intervals cover it. With a handful of estimates, one row of the table reads fine.

## Exemplars

- Hangartner, D., E. Dinas, M. Marbach, K. Matakos, and D. Xefteris (2019). Does exposure to the refugee crisis make natives more hostile? *American Political Science Review* 113(2): 442–455. Table 1. https://doi.org/10.1017/S0003055418000813
  Seven placebo outcomes share one row of estimates with N below, and the note expands the abbreviations so the column heads stay short.
- Chernozhukov, V., K. Wüthrich, and Y. Zhu (2021). An exact and robust conformal inference method for counterfactual and synthetic controls. *Journal of the American Statistical Association* 116(536): 1849–1864. Table 1. https://doi.org/10.1080/01621459.2021.1920957
  Estimators and permutation schemes are crossed in the columns, placebo windows run down the rows, and the note states the null being tested.

## Sources

- Estimates within about one standard error of zero are worth showing as such (Gelman et al. 2002, p. 126).
- The estimates being compared sit next to each other (Gelman et al. 2002, p. 125).
- Standard errors in parentheses are a convention the reader knows (Wainer 1995, p. 16).
- No more digits than the uncertainty supports, for estimates and standard errors alike (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Include only what the reader's plausible questions need (Wainer 1995, pp. 29, 41).
