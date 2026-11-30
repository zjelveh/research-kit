---
id: before-after
name: Before and after by group
figure_alternative: slopegraph
---
## What the reader compares

Raw levels before and after an intervention, in the treated group and in the comparison group: how much each changed, and how much more the treated group changed. It is the difference-in-differences done by eye, before any model.

## Layout

- Columns for each group and period, then the change within each group, then the difference between the changes.
- Rows for outcomes, or for periods when there are more than two.
- Each group's n in its spanner.
- Traits that do not change over time printed once, not in both periods.
- One block of rows per site in a trial with several sites.

## Cells

- Means with SDs, or counts, in each group-period cell.
- Changes and the difference-in-differences in their own columns, in the outcome's units.
- Uncertainty on the comparison the reader is meant to make: a standard error on the difference-in-differences, or a paired t for a within-group change.
- The arithmetic in the headers, such as (2) − (1), so the reader can check each difference.

## Summary rows

- Observations, or each group's n in its spanner.
- Rows pooling all periods, when the table covers several.

## Variants

- The four raw means behind a 2×2 difference-in-differences, with the arithmetic in the headers (economics).
- Means by period and arm for each site, as the main outcome display before the models (criminology).
- Group means by grade or wave for each comparison group (criminology).
- Change within subjects by treatment, with paired tests (computing and information science).

## Common faults

- A standard error printed as zero.
- An uncorrected p value in the table while the text says the result does not survive correction.
- Time units that change from row to row.
- Letter superscripts that all mean p < .05.
- Column totals that don't match the arm totals.
- Stars beside exact p values, or changes shown without the levels they come from.
- No n for each group, or SD columns that double the width of the table.

## When a figure does better

A slopegraph with one line per group, joining the before and after values, shows at once whether the treated group's line breaks from the comparison group's. With more than two periods, a line chart of group means does the same. Facet by site or outcome. The table stays useful as the arithmetic behind a model's estimate.

## Exemplars

- Collinson, R., and P. Ganong (2018). How do changes in housing voucher design affect rent and neighborhood quality? *American Economic Journal: Economic Policy* 10(2): 62–89. Table 4. https://doi.org/10.1257/pol.20150176
  The four raw means behind the difference-in-differences are shown, and the column headers spell out the arithmetic.
- Taylor, B. G., et al. (2024). The effects of community-infused problem-oriented policing in crime hot spots based on police data: A randomized controlled trial. *Journal of Experimental Criminology* 20(2): 317–345. Table 3. https://doi.org/10.1007/s11292-022-09541-x
  Means by period and arm within each site let the reader see the difference-in-differences before any model.
- Nivette, A., L. Echelmeyer, F. Weerman, M. Eisner, and D. Ribeaud (2022). Understanding changes in violent extremist attitudes during the transition to early adulthood. *Journal of Quantitative Criminology* 38(4): 949–978. Table 4. https://doi.org/10.1007/s10940-021-09522-9
  Each group's n sits in its spanner above the before-after pair, and traits that don't change are printed once.

## Sources

- The numbers the reader compares sit next to each other (Gelman et al. 2002, p. 125).
- A spanner header names what the columns under it share (Wainer 1995, pp. 7–9).
- Units go in the title or header (Wainer 1995, p. 5).
- The standard error of a difference is what a comparison needs (Wainer 1995, p. 37).
- Change over time is usually better shown as a graph (Wainer 1995, p. 29).
