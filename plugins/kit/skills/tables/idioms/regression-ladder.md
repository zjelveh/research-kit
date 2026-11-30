---
id: regression-ladder
name: Regression ladder
figure_alternative: interval-plot
---
## What the reader compares

One focal coefficient as the model changes a step at a time: controls added, fixed effects added, the sample narrowed or the estimator changed. The reader checks whether the estimate holds still and, if it moves, which step moved it.

## Layout

- Numbered specifications as columns, (1) to (k), each adding one element to the column before. Spanners group the columns by sample or estimator.
- The focal coefficient in the first row. Control coefficients only when the text discusses them; otherwise the bottom block marks them.
- A bottom block marks what changes from column to column.
- Steps in the order the argument builds, from the plainest model to the tightest design.
- A variant turns the ladder on its side: specifications down the rows, outcomes across the columns.

## Cells

- The coefficient with its standard error in parentheses below (economics, political science), or its 95% interval in brackets below (criminology).
- Odds or hazard ratios with 95% intervals (medicine).
- Stars at .05, .01 and .001 (sociology, criminology, some political science); none (economics).
- Decimals for the focal row set by what its standard errors support.

## Summary rows

- Indicator rows (Yes, X or a check mark) for each set of fixed effects and controls.
- A method row naming the estimator in each column (OLS, 2SLS, matching).
- The first-stage F under each IV column.
- N in every column, and the number treated when the treatment is rare.
- The outcome's mean and SD, so the coefficient has a scale.
- R², or the variance components for a multilevel model.

## Variants

- OLS beside a 2SLS ladder, with the first-stage F under each IV column (economics).
- The ladder down the rows: OLS with growing controls, the reduced form, then IV, with outcomes as columns (economics).
- A design that tightens: no fixed effects, family fixed effects, then identical twins only, each without and with covariates (criminology).
- Mediators added one at a time (criminology, sociology and demography).
- Specifications stacked as row panels (public health and medicine).

## Common faults

- N given only in the notes, or an N row with no label.
- A long regressor label repeated in every panel.
- Column heads that are bare numbers, so the reader scans many indicator rows to learn what changed.
- Every control printed, burying the coefficient the ladder exists to track.
- Variance components of multilevel models left out.
- Stars attached to the standard error, stars that disagree with the reported z, or missing decimal points.
- No uncertainty in the main table, only stars, starting at p < .10.

## When a figure does better

When the reader only needs to see whether the focal estimate moves, an interval plot with one row per specification shows it at once, with the baseline marked. With dozens of specifications, a specification curve does the same job. The table, perhaps in the appendix, keeps the exact values and the indicator rows.

## Exemplars

- Autor, D., D. Dorn, G. Hanson, and K. Majlesi (2020). Importing political polarization? The electoral consequences of rising trade exposure. *American Economic Review* 110(10): 3139–3183. Table 2. https://doi.org/10.1257/aer.20170011
  OLS sits beside the 2SLS ladder, each IV column has its first-stage F, and Yes rows show exactly what each step adds.
- Fouirnaies, A., and A. B. Hall (2022). How do electoral incentives affect legislator behavior? Evidence from U.S. state legislatures. *American Political Science Review* 116(2): 662–676. Table 2. https://doi.org/10.1017/S0003055421001064
  There are no stars, rows for the outcome's mean and SD let the coefficient be read in SD units, and the note opens with the finding.
- Motz, R. T., et al. (2020). Does contact with the justice system deter or promote future delinquency? Results from a longitudinal study of British adolescent twins. *Criminology* 58(2): 307–335. Table 2. https://doi.org/10.1111/1745-9125.12236
  One spanner per design step, each without and with covariates and with 95% intervals, shows the key estimate shrinking as the design tightens.
- Mazrekaj, D., K. De Witte, and S. Cabus (2020). School outcomes of children raised by same-sex parents: Evidence from administrative panel data. *American Sociological Review* 85(5): 830–856. Table 2. https://doi.org/10.1177/0003122420957249
  A method row names the estimator in each column, and a treated-N row beside the total N shows how few cases carry a rare treatment.

## Sources

- The compared numbers sit next to each other, the key comparison first (Gelman et al. 2002, pp. 125–126).
- No more digits than the standard errors support (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Standard errors in parentheses are a convention the reader knows (Wainer 1995, p. 16).
- A table of many estimates is often clearer as a graph (Gelman et al. 2002, pp. 124, 128–129).
