---
id: design-diagnostics
name: Design and estimation diagnostics
figure_alternative: histogram
---
## What the reader compares

The evidence that the design or the estimator works: a strong first stage, no sorting at a threshold, no differential attrition, overlap between treated and untreated units, enough effective sample, model assumptions met.

## Layout

- Rows are samples, thresholds, waves, strata or tests; columns are the diagnostic statistics.
- Placebo or benchmark rows beside the real ones, so the reader sees what "no problem" looks like.
- Panels for nested sets of controls, so stability reads down a column.
- One table per diagnostic question; two or three numbers belong in the text.

## Cells

- The first-stage coefficient with its SE, and the F-statistic (economics, political science).
- A test statistic with its SE or p-value, with a header that says what the test is of.
- Counts of treated and untreated units per stratum; effective sample sizes; R-hat and effective draws; VIFs.
- The same decimals down each column.

## Summary rows

- An F-statistic row in each panel.
- Total and placebo rows.
- The dependent mean and N.

## Variants

- The first stage across samples, with panels of nested controls (economics, political science); economics puts it in the main text, political science keeps diagnostics in the appendix.
- Density (McCrary) tests by threshold, with placebo thresholds (political science).
- Differential attrition tests by wave (political science).
- Propensity-score strata with treated and untreated counts (sociology and demography).
- Effective sample size by group and weighting scheme (statistics and methods).
- Proportional-hazards tests (public health and medicine).
- Measurement and MCMC convergence diagnostics (political science, statistics and methods).
- Collinearity (VIF) checks (computing and information science).

## Common faults

- A worked example in the note that no longer matches any cell after the data changed.
- A first stage with no F-statistic, and an N that drops with no explanation.
- A header that calls a p-value the probability that the assumption holds.
- A whole table for three numbers.
- The interpretation written into the caption.
- Strata whose boundaries leave gaps or overlap.

## When a figure does better

Overlap is clearer as histograms of the propensity score for each treatment group, and sorting at a threshold as a binned scatter of the density on either side of it. Tests that each give one statistic stay a table, or a sentence.

## Exemplars

- Bhuller, M., G. B. Dahl, K. V. Løken, and M. Mogstad (2020). Incarceration, recidivism, and employment. *Journal of Political Economy* 128(4): 1269–1324. Table 2. https://doi.org/10.1086/705330
  Panels add controls in steps, so the first stage's stability reads down each column, while the columns follow the sample through five years of follow-up, and every panel reports its F-statistic.
- Wolfe, J. D., M. B. Thomeer, and S. Bauldry (2024). Twentieth-century change in the educational costs of adolescent childbearing. *American Journal of Sociology* 129(6): 1763–1791. Table 3. https://doi.org/10.1086/729819
  Each cohort's propensity strata give their score ranges and the counts of women with and without a teen birth, so the reader sees where one group runs thin.
- Kalla, J. L., and D. E. Broockman (2020). Reducing exclusionary attitudes through interpersonal conversation: Evidence from three field experiments. *American Political Science Review* 114(2): 410–425. Online appendix Table OA7. https://doi.org/10.1017/S0003055419000923
  One block per follow-up wave, with a row for each version of the treatment, tests whether assignment predicts who responds.

## Sources

- Decide what question the table answers before building it (Wainer 1995, pp. 2–3).
- Include only what the reader's plausible questions need (Wainer 1995, pp. 29, 41).
- Quantities that aren't compared go in separate rows or panels (Gelman et al. 2002, pp. 126–127).
- No more digits than the uncertainty supports (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Full captions that say what is shown (Gelman et al. 2002, p. 122).
