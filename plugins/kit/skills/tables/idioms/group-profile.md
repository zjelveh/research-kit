---
id: group-profile
name: Group profile or composition
figure_alternative: normalized-stacked-bar
---
## What the reader compares

Who makes up a group or a set of units: the share of the group in each category (composition), or the share of each category that falls in the group (concentration).

## Layout

- Categories as rows, in blocks by variable (age, sex, region); or units as rows (sites, counties, countries).
- Attributes as columns, grouped under spanners (geography, demographics, implementation).
- A total or all-units row first, so every row below reads against it.
- Nested units shown by type and rules: bold rows for the parent (a continent), italic or indented rows for its members (its countries).
- For a target group inside a population, column % and row % side by side.

## Cells

- Shares or counts, with no uncertainty.
- Short text for a profile of sites or programmes (criminology).
- Each share's denominator in an n column or in the header.
- Whole percents or one decimal; a large population doesn't justify more.

## Summary rows

- A total or all-subjects row at the top.
- Denominators in an n column or the header.

## Variants

- A profile of sites or units with text cells under thematic spanners (criminology).
- Column % (who is in a high-risk group) and row % (how much of each category falls in it) side by side (public health and medicine).
- The make-up of a benchmark dataset, overall, by region and by country, with bold and italic rows for the hierarchy (computing and information science).
- Row proportions of a categorical attribute by region (political science).

## Common faults

- Percentages to two decimals on populations of millions.
- Long text wrapping in narrow cells.
- Column heads that are bare numbers with no unit, and rows that sum to 0.99 with no note on rounding.
- Marginal shares printed beside the joint shares they can be derived from, doubling the columns.

## When a figure does better

When the reader compares the make-up of a few groups, normalized stacked bars, one bar per group, show composition at once. For concentration, a dot plot of row % sorted by size shows which categories the group draws on most. A profile with text cells stays a table.

## Exemplars

- Clift, A. K., et al. (2020). Living risk prediction algorithm (QCOVID) for risk of hospital admission and mortality from coronavirus 19 in adults: National derivation and validation cohort study. *BMJ* 371: m3731. Table 5. https://doi.org/10.1136/bmj.m3731
  Beside each category's total, the table gives its count and column % in the top 5% of predicted risk and the row % of the category that falls there, so composition and concentration read together.
- Lowder, E. M., S. G. Lawson, E. Grommon, and B. R. Ray (2020). Five-county validation of the Indiana Risk Assessment System – Pretrial Assessment Tool (IRAS-PAT) using a local validation approach. *Justice Quarterly* 37(7): 1241–1260. Table 1. https://doi.org/10.1080/07418825.2020.1829006
  The sites' implementation details sit side by side under spanners, so later differences in accuracy between sites can be traced back to them.
- Buolamwini, J., and T. Gebru (2018). Gender shades: Intersectional accuracy disparities in commercial gender classification. *Proceedings of Machine Learning Research* 81 (Conference on Fairness, Accountability, and Transparency). Table 2. https://proceedings.mlr.press/v81/buolamwini18a.html
  Bold continent rows over italic country rows show the nesting, and an n column gives the count behind every row of percentages.

## Sources

- The total row, set apart, as the standard of comparison (Wainer 1995, p. 8).
- Rows ordered by size or theme, not alphabetically (Wainer 1995, p. 8; Gelman et al. 2002, pp. 122, 127).
- Round heavily, usually to two digits (Wainer 1995, p. 5).
- Units in the header, not in every cell (Wainer 1995, p. 5), and a spanner that names what its columns share (Wainer 1995, pp. 7–9).
- Tables for single values, graphs for structure (Wainer 1995, p. 40).
