---
id: decomposition
name: Decomposition of a total
figure_alternative: bar-chart
---
## What the reader compares

A total (a change over time, a gap between groups, a multiplier) and the parts it splits into: which parts are large, which work against the total, and whether they add up.

## Layout

- The total first, as the top row or the first column, then its parts.
- Parts nested under the total by indentation, or as columns under a "Contribution of" spanner.
- A block above the decomposition with the raw rates or levels behind the total, so the reader sees where it comes from.
- A residual or unexplained part in its own row or column, so the parts always sum to the total.
- Parts by size, the largest first, except in a sequential decomposition, which keeps the order of its steps.
- A sequential decomposition run in more than one order gets one labelled block per order.

## Cells

- Each part's contribution in the total's units, with its share of the total beside it.
- Shares in their own column and marked with %, never in parentheses.
- Signs that follow one stated convention, so a part that works against the total reads as negative.
- Bootstrap standard errors or p values when the parts are estimated (economics); demography decompositions usually report no uncertainty.

## Summary rows

- The total row or column.
- The total explained, with its share of the total.

## Variants

- The parts of a multiplier, each with one-sided tests against 0 and 1 (economics).
- Composition and rate parts for each pair of cohorts (sociology and demography).
- A gap between groups split by covariate, with percent of the gap (sociology and demography).
- Sequential reweighting, with a reverse-order check (sociology and demography).

## Common faults

- Shares in parentheses, which the reader takes for standard errors.
- Columns in a different order from a parallel table.
- A residual column that disappears without a note.
- No note saying that the parts sum to the total, or which method produced them.
- A sign convention the reader has to work out.
- Blocks for different orders with nothing to say which order is which.

## When a figure does better

A bar chart of the contributions shows which parts matter most at a glance: stacked bars when all parts push the same way, diverging bars when some work against the total, and a waterfall when the steps are sequential. Keep the table when the reader needs to check the arithmetic.

## Exemplars

- Egger, D., J. Haushofer, E. Miguel, P. Niehaus, and M. Walker (2022). General equilibrium effects of cash transfers: Experimental evidence from Kenya. *Econometrica* 90(6): 2603–2643. Table V. https://doi.org/10.3982/ECTA17945
  Each multiplier comes first with its parts indented beneath, and the p-value headers name the null each test is against.
- Thomson, E., M. Winkler-Dworak, and É. Beaujouan (2019). Contribution of the rise in cohabiting parenthood to family instability: Cohort change in Italy, Great Britain, and Scandinavia. *Demography* 56(6): 2063–2082. Table 3. https://doi.org/10.1007/s13524-019-00823-0
  The total comes first and the parts are nested beneath it by indentation, so the reader can check the sum.
- Ku, I., W. Lee, S. Lee, and K. Han (2018). The role of family behaviors in determining income distribution: The case of South Korea. *Demography* 55(3): 877–899. Table 8. https://doi.org/10.1007/s13524-018-0670-y
  The sequential steps run in two orders, one block each, and signed changes with a percent-of-change row show both that the steps add up and how much the order matters.

## Sources

- The total is the standard the parts are compared against, so set it apart (Wainer 1995, p. 8).
- Parts ordered by size, the largest first (Wainer 1995, p. 8).
- Bold the key summaries (Wainer 1995, p. 16).
- Round heavily, usually to two digits (Wainer 1995, p. 5).
- Nearly every numeric table could be a graph (Gelman et al. 2002, pp. 124, 128–129).
