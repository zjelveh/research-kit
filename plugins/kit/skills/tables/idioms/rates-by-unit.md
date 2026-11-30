---
id: rates-by-unit
name: Rates by unit or category
figure_alternative: dot-plot
---
## What the reader compares

Units (countries, states, judges, user groups) on one or more rates or scores: where each unit stands, which units stand out, and how far they sit from the pooled rate.

## Layout

- Units as rows, with a pooled or benchmark row first, set apart.
- Units sorted by the key measure, with a rank column, when the reader ranks them; otherwise in an order the text uses, not alphabetical.
- Rates or scores as columns, with sub-columns under a spanner for a split (men and women, mean and SD).
- Every column defined in the caption or the notes, with the source of each unit's data.

## Cells

- Percentages, rates or scores, usually with no sampling uncertainty.
- The count behind a percentage when the base is small.
- The same decimals in the pooled row and the unit rows.

## Summary rows

- A pooled or all-units row at the top.
- A closing row that documents how a scale is built, such as item-to-scale correlations (sociology and demography).

## Variants

- Units sorted by a country-level moderator, with the rank printed (sociology and demography).
- One row per country documenting its sample and its moderators before the models (sociology and demography).
- Failure or suspension rates by judge or user group, with columns that split all cases and sum to 100% (computing and information science).
- A model's predictions for each unit, as from-to pairs (criminology).

## Common faults

- Different decimals in the pooled row and the unit rows.
- Percentages of a tiny n, with the counts hidden.
- Bold that marks a good outcome in one column and a bad one in the next.
- From-to pairs written as text, hard to compare, and predictions with no intervals.
- A percentage and a count joined by a slash in one cell.

## When a figure does better

When the reader ranks more than a handful of units, a dot plot sorted by the key rate shows the order and the gaps at once, with the pooled rate as a reference line. Rows that sum to 100% read better as normalized stacked bars, and from-to pairs as a dumbbell plot or a slopegraph.

## Exemplars

- Gonalons-Pons, P., and M. Gangl (2021). Marriage and masculinity: Male-breadwinner culture, unemployment, and separation risk in 29 countries. *American Sociological Review* 86(3): 465–502. Table 1. https://doi.org/10.1177/00031224211012442
  The pooled sample comes first as the benchmark, men and women sit side by side under shared heads, and a source line names each country's survey.
- Gonalons-Pons, P., and M. Gangl (2021). Marriage and masculinity: Male-breadwinner culture, unemployment, and separation risk in 29 countries. *American Sociological Review* 86(3): 465–502. Table 2. https://doi.org/10.1177/00031224211012442
  Countries are sorted by support for male-breadwinner norms, with the rank printed, so the reader sees at once where each country stands on the moderator.
- Zheng, L., et al. (2023). Judging LLM-as-a-judge with MT-Bench and Chatbot Arena. *Advances in Neural Information Processing Systems* (NeurIPS 2023, Datasets and Benchmarks Track). Table 2. https://proceedings.neurips.cc/paper_files/paper/2023/hash/91f18a1287b398d378ef22505bf41832-Abstract-Datasets_and_Benchmarks.html
  The caption defines every column, and the columns split each judge's cases (consistent, biased toward the first or second answer, format error), so each row accounts for all of that judge's cases.

## Sources

- Units ordered by the key measure, largest first, or by time, almost never alphabetically (Wainer 1995, p. 8; Gelman et al. 2002, pp. 122, 127).
- Order by a computed summary when the reader ranks units (Wainer 1995, p. 16).
- A pooled row, set apart, as the standard of comparison (Wainer 1995, p. 8).
- A spanner names the measure its sub-columns share (Wainer 1995, pp. 7–9).
- Bold only the key summaries (Wainer 1995, p. 16).
- Round heavily, usually to two digits (Wainer 1995, p. 5).
