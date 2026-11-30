---
id: simulation-results
name: Simulation results
figure_alternative: small-multiples
---
## What the reader compares

Methods on bias, error, interval coverage, size or power across simulated scenarios: which method does best where, and where a method breaks down.

## Layout

- Scenario parameters (n, dimension, correlation, overlap, length of the pre-period) as rows or row blocks, with methods as columns under a spanner for each metric.
- Or metrics as stacked row blocks, with methods across the columns.
- One panel per data-generating process, each with the same template, so the reader compares panels.
- The estimate and the true value side by side when bias is the point.
- Long grids (every process, every n) in the appendix; the main text gets a short table or a figure.

## Cells

- The metric with its Monte Carlo error, in parentheses or as plus or minus the SE over replications.
- A scaling factor in the header (such as ×10⁻²) rather than leading zeros in every cell.
- Bold for the best value in each scenario, with the rule stated in the caption.
- Decimals set by the Monte Carlo error.

## Summary rows

- None. The caption gives the number of replications, the nominal level for size and coverage, and where the design is described.

## Variants

All seen in statistics and methods.

- The Monte Carlo error of the last printed digit in parentheses.
- The estimate beside the truth for each scenario.
- Size and power side by side for each test, with the nominal level in the caption.
- Grids of size by data-generating process, in the appendix.
- A design grid that lays out the simulation setup, next to the results.

## Common faults

- A full box grid, with a rule around every cell.
- A Monte Carlo error that is almost always (0) or (1), which tells the reader little.
- Decimals that change from column to column, and no replication count in the caption.
- Grids of a hundred or more near-identical numbers that hide the few cells that matter, such as over-rejection.
- Benchmark rows copied from another paper, with nothing in the table to say so.

## When a figure does better

Usually. Small multiples of line charts or dot plots, with the metric against the scenario parameter, one line per method and a reference line at the nominal level, show trends and breakdowns that a grid hides. A heatmap suits selection frequencies. The table can stay, often in the appendix, for the exact values.

## Exemplars

- Rischard, M., Z. Branson, L. Miratrix, and L. Bornn (2021). Do school districts affect NYC house prices? Identifying border differences using a Bayesian nonparametric approach to geographic regression discontinuity designs. *Journal of the American Statistical Association* 116(534): 619–631. Supplementary Table 2. https://doi.org/10.1080/01621459.2020.1817749
  Each estimand's average estimate sits next to its true value, so the reader reads bias directly as the simulated border grows more irregular.
- Rischard, M., Z. Branson, L. Miratrix, and L. Bornn (2021). Do school districts affect NYC house prices? Identifying border differences using a Bayesian nonparametric approach to geographic regression discontinuity designs. *Journal of the American Statistical Association* 116(534): 619–631. Supplementary Table 3. https://doi.org/10.1080/01621459.2020.1817749
  Rejection rates with no effect and with a set effect sit side by side for each test, and the caption gives the nominal level, so size and power read together.

## Sources

- The numbers being compared sit next to each other, the key comparison first (Gelman et al. 2002, pp. 125–126).
- No more digits than the Monte Carlo error supports (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Units and scale in the header (Wainer 1995, p. 5).
- Thin lines and no shading (Gelman et al. 2002, pp. 122–123).
- Bold the key values (Wainer 1995, p. 16).
- Tables for single values, graphs for trends and structure (Wainer 1995, p. 40; Gelman et al. 2002, pp. 124, 128–129).
