---
id: model-performance
name: Model performance
figure_alternative: dot-plot
---
## What the reader compares

Several predictive models on accuracy, fit or size, overall and within subgroups: which model does best, by how much, and for which group a model does worst.

## Layout

- Models as rows, grouped by family, with the paper's own models last or in bold; metrics, datasets or tasks as columns.
- Subgroups as columns, running from overall to each margin to their intersections, with metrics as rows in one block per model.
- Separately fitted models (by outcome, by sex) as column spanners, with validation periods as row panels (medicine).
- Size columns (covariates used, terms kept) beside accuracy when a simpler model is the point.

## Cells

- The metric with its spread: plus or minus the SE or SD over folds or splits (computing, statistics), or the 95% interval (medicine). The caption says which. Computing benchmark tables often show no spread at all; NeurIPS asks for error bars and their source (computing and information science).
- Discrimination and calibration statistics with their intervals (medicine).
- Bold for the best value in each column, with the rule stated in the caption.
- Decimals fixed per metric, including interval bounds that end in zero.
- A dash for "not applicable" and a different mark for "not reported", both defined.

## Summary rows

- Usually none.
- An overall column or row before the breakdown.
- A reference point when there is one: a baseline model or a single human labeller.

## Variants

- Disaggregated by subgroup, from overall to marginal to intersectional (computing and information science).
- An ablation of design choices, with failed runs marked (computing and information science).
- A metric-by-subgroup grid with intervals across validation periods (public health and medicine).
- Accuracy beside model size (statistics and methods).
- Information criteria across competing specifications (sociology and demography).
- Estimators against a known ground truth (statistics and methods).

## Common faults

- A plus-or-minus with no word on what it is.
- Blanks that don't separate "not reported" from "not applicable".
- No n and no interval for small subgroups.
- Metric rows that repeat each other, such as an error rate beside 100 minus that error rate.
- Win rates or scores with no definition, n or interval.
- Different scales in adjacent columns, with no units.
- More decimals than the metric's scale needs (two decimals on values in the hundreds of thousands), and abbreviations left unexpanded.
- A gap the text discusses left for the reader to compute, with no column for it.
- A full grid of rules, and decimals that change from cell to cell.

## When a figure does better

When the reader compares many models or subgroups, a dot plot of the metric with its interval, one row per model or subgroup, shows ranks and gaps faster than a grid. A heatmap suits a full model-by-subgroup grid. Keep the table when others will need the exact values to benchmark against.

## Exemplars

- Clift, A. K., et al. (2020). Living risk prediction algorithm (QCOVID) for risk of hospital admission and mortality from coronavirus 19 in adults: National derivation and validation cohort study. *BMJ* 371: m3731. Table 3. https://doi.org/10.1136/bmj.m3731
  Spanners follow the separately fitted models (outcome by sex), period panels give the temporal validation, and every metric but the Brier score carries a 95% interval.
- Buolamwini, J., and T. Gebru (2018). Gender shades: Intersectional accuracy disparities in commercial gender classification. *Proceedings of Machine Learning Research* 81 (Conference on Fairness, Accountability, and Transparency). Table 4. https://proceedings.mlr.press/v81/buolamwini18a.html
  Each metric row runs from all faces to each gender and skin type to their intersections, and the caption states the main finding.

## Sources

- The values being compared sit next to each other, stacked down a column (Gelman et al. 2002, p. 125).
- Rows in an order that means something, such as by family or by performance, not alphabetical (Gelman et al. 2002, pp. 122, 127; Wainer 1995, p. 8).
- No more digits than the uncertainty supports (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Units in the header (Wainer 1995, p. 5).
- Bold the key values (Wainer 1995, p. 16).
- A table of many values is often clearer as a graph (Gelman et al. 2002, pp. 124, 128–129).
