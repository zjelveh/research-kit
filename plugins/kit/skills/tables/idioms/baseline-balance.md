---
id: baseline-balance
name: Baseline balance
figure_alternative: dot-plot
---
## What the reader compares

Randomized arms, matched groups, or units just either side of a threshold, on characteristics measured before treatment: are they alike, and where do they differ?

## Layout

- Pre-treatment characteristics as rows, in blocks (demographics, history, the outcome at baseline).
- Arms or matched groups as columns, each with its N in the header, and a total column if the reader needs it.
- After the arms, a test column, a standardized difference, or regression estimates of each covariate on assignment.
- A threshold design gives one estimate per covariate, with its own N and bandwidth, beside the same test at placebo thresholds.

## Cells

- Arm means; or n (%) and median (IQR), with the statistic and unit named in the row stub (public health and medicine).
- A coefficient with its SE in parentheses below, when each covariate is regressed on treatment or on the instrument (economics, political science).
- n/total where the denominator varies by row.
- p-values or a joint test only where the design calls for them (see Variants).

## Summary rows

- A joint F-test and its p-value closing each column (economics).
- N for each arm, in the header or a bottom row.

## Variants

- A selection test beside the randomization test: characteristics that predict treatment but not assignment (economics).
- Covariate-continuity estimates at a threshold, with effective N and bandwidth, against placebo thresholds (political science).
- A trial's baseline table with no tests, statistic and unit in the row stub (public health and medicine); JAMA and CONSORT guidance says trial baseline tables carry no P values, and 6 of the 7 trial papers reviewed for this catalogue follow it.
- A matched cohort, where identical counts on the matching variables show the matching (public health and medicine).
- Arm means with a p-value column, by site (criminology); political science also prints p-values.

## Common faults

- Significance tests on randomized arms, against trial reporting guidance.
- A test named but not shown, or shown but not named.
- No standardized differences for covariates that weren't matched exactly.
- Rounding that hides the differences, and a p-value of 1.000 that the blocked design guarantees.
- Several near-identical tables, one per sample, where stacked panels in one table would do; N printed with decimals.
- A note that mentions confidence intervals when only p-values are printed.

## When a figure does better

With many covariates, or a matched design, a dot plot of standardized differences (a love plot), one row per covariate with a line at zero, shows balance at once; the full table goes to the appendix.

## Exemplars

- Bhuller, M., G. B. Dahl, K. V. Løken, and M. Mogstad (2020). Incarceration, recidivism, and employment. *Journal of Political Economy* 128(4): 1269–1324. Table 1. https://doi.org/10.1086/705330
  Characteristics that strongly predict incarceration but not the stringency of the assigned judge sit side by side, with a joint F-test closing each column.
- Beigel, J. H., et al. (2020). Remdesivir for the treatment of Covid-19 — Final report. *New England Journal of Medicine* 383(19): 1813–1826. Table 1. https://doi.org/10.1056/NEJMoa2007764
  Every row stub names its statistic and unit, n/total appears where denominators vary, missing data are explained, and no baseline tests are run.
- Dagan, N., et al. (2021). BNT162b2 mRNA Covid-19 vaccine in a nationwide mass vaccination setting. *New England Journal of Medicine* 384(15): 1412–1423. Table 1. https://doi.org/10.1056/NEJMoa2101765
  Identical counts on the matching variables make the matching visible, and the note discloses that some people appear in both groups.

## Sources

- The arms the reader compares sit next to each other (Gelman et al. 2002, p. 125).
- A comparison needs the standard error of the difference, not of each arm (Wainer 1995, p. 37), and standard errors go in parentheses by convention (Wainer 1995, p. 16).
- No more digits than the uncertainty supports (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Rows in blocks by theme, not alphabetical (Gelman et al. 2002, pp. 122, 127).
- A table of many estimates is often clearer as a graph (Gelman et al. 2002, pp. 124, 128–129).
