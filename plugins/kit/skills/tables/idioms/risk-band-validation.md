---
id: risk-band-validation
name: Outcomes by predicted-risk band
figure_alternative: bar-chart
---
## What the reader compares

Observed outcome rates across bands of predicted risk: whether they rise from the low band to the high band, and how many of all events fall above each cut-off a user might adopt.

## Layout

- Outcomes as rows and risk bands as columns (low, moderate, high), each band with n and percent, then an association measure (criminology).
- Cut-offs as rows (top 1%, 2% and so on of predicted risk), with columns for the absolute risk at the cut-off, the events in that band and the cumulative share of events captured (medicine).
- Bands and cut-offs in risk order, never re-sorted.

## Cells

- Count and percent with the outcome within each band, with the base of the percent named in the header or note.
- Each cut-off both as a centile and as an absolute risk.
- The cumulative percent of all events at or above the cut-off.
- Cut-offs rounded to the digits a user would act on.

## Summary rows

- An association measure for each outcome, such as chi-square with its df and Cramér's V (criminology).
- The cumulative column, which works as a running total (medicine).
- The N behind each band, and the total number of events.

## Variants

- Failure rates by low, moderate and high band, with an association measure (criminology).
- The cumulative share of deaths above each top-centile cut-off (public health and medicine).

## Common faults

- The base of the percent not stated, so the reader can't tell a rate within the band from a share of all failures.
- A near-constant column (such as patients per centile) that takes width and says nothing.
- One operating statistic, such as sensitivity, with no intervals.
- Cut-offs printed to four decimals.

## When a figure does better

A bar chart of outcome rates by band, one group of bars per outcome, shows the rise at once. For cut-offs, a line chart of the cumulative share of events captured against the share flagged shows the whole trade-off. Keep the table when users will pick a cut-off and need its exact values.

## Exemplars

- Lowder, E. M., S. G. Lawson, E. Grommon, and B. R. Ray (2020). Five-county validation of the Indiana Risk Assessment System – Pretrial Assessment Tool (IRAS-PAT) using a local validation approach. *Justice Quarterly* 37(7): 1241–1260. Table 3. https://doi.org/10.1080/07418825.2020.1829006
  For each outcome, counts and rates run across the risk bands in order, and a chi-square and Cramér's V close the row.
- Clift, A. K., et al. (2020). Living risk prediction algorithm (QCOVID) for risk of hospital admission and mortality from coronavirus 19 in adults: National derivation and validation cohort study. *BMJ* 371: m3731. Table 4. https://doi.org/10.1136/bmj.m3731
  Each top-centile cut-off is also given as an absolute predicted risk, beside the cumulative share of deaths above it, so the reader can choose a working threshold.

## Sources

- Rows in a natural order, here the order of risk (Gelman et al. 2002, pp. 122, 127; Wainer 1995, p. 8).
- Units, including the base of a percent, in the title or header (Wainer 1995, p. 5).
- Round heavily, usually to two digits (Wainer 1995, p. 5).
- Include only what the reader's plausible questions need (Wainer 1995, pp. 29, 41).
- A numeric table like this one could nearly always be a graph (Gelman et al. 2002, pp. 124, 128–129).
