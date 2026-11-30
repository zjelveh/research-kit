---
id: robustness
name: Robustness across specifications
figure_alternative: specification-curve
---
## What the reader compares

The headline estimate under other controls, samples, designs, interactions or sensitivity parameters, against the baseline: whether it barely moves and, if any check moves it, which one.

## Layout

- Alternative specifications as columns, the baseline first, each headed with a short label for the check it runs.
- The focal estimate or estimates as rows, with one panel per outcome when there are several.
- Indicator rows for controls and fixed effects when the checks are combinations of them.
- Placebo columns or rows labelled as placebos.
- For a sensitivity analysis, the parameter's values across the header, ending with the value at which the estimate stops being significant.

## Cells

- The estimate with its standard error in parentheses below, or its 95% interval.
- The same units and decimals as the main table, so the reader can compare cell by cell.
- For a regression discontinuity, the p value with the effective N and bandwidth (political science).

## Summary rows

- Indicator rows for controls and fixed effects.
- N in every column.
- First-stage rows for IV checks.

## Variants

- Placebo samples or periods inside the robustness table, labelled as such (economics).
- Headers that name the interaction each column adds (sociology and demography).
- A sensitivity parameter as the column header, as with Oster bounds, with the breakdown value (sociology and demography).
- A grid of polynomial orders and bandwidths for a regression discontinuity (political science).
- The main table's layout with one adjustment added (statistics and methods).
- Naive and corrected estimates side by side (sociology and demography).
- The same estimates with cluster-robust intervals (computing and information science).
- Robustness tables in the main text as well as the online appendix (economics), or in the supplement only (medicine, computing and information science).

## Common faults

- Uneven decimals and misspelled labels.
- p values without intervals, which hide a loss of precision.
- A whole table repeated when only the intervals change.
- Two tables with the same number.
- Estimate and standard error side by side in one cell.
- No N or fit statistics.
- Stars that contradict the standard errors, or p values that don't match their intervals.
- Degenerate estimates printed without comment.

## When a figure does better

With more than a handful of checks, a specification curve (estimates sorted, with the choices behind each marked below) shows how stable the estimate is at once. With a few named checks, an interval plot with one row per check and a line at the baseline does the same; facet by outcome. The table then goes to the appendix.

## Exemplars

- Giupponi, G., and C. Landais (2023). Subsidizing labour hoarding in recessions: The employment and welfare effects of short-time work. *Review of Economic Studies* 90(4): 1963–2005. Table 2. https://doi.org/10.1093/restud/rdac069
  Each column is headed with a short label for its check and tagged IV or reduced form, and the two placebo columns say so in the header.
- Gonalons-Pons, P., and M. Gangl (2021). Marriage and masculinity: Male-breadwinner culture, unemployment, and separation risk in 29 countries. *American Sociological Review* 86(3): 465–502. Table 5. https://doi.org/10.1177/00031224211012442
  Each column header names the check it runs, so the reader needn't look anything up.
- Mazrekaj, D., K. De Witte, and S. Cabus (2020). School outcomes of children raised by same-sex parents: Evidence from administrative panel data. *American Sociological Review* 85(5): 830–856. Table 4. https://doi.org/10.1177/0003122420957249
  The sensitivity parameter forms the column header, the last column gives the value at which the estimate stops being significant, and the note states the assumption the bounds rest on.
- Dustmann, C., A. Lindner, U. Schönberg, M. Umkehrer, and P. vom Berge (2022). Reallocation effects of the minimum wage. *Quarterly Journal of Economics* 137(1): 267–328. Table VI. https://doi.org/10.1093/qje/qjab028
  Each outcome panel pairs the estimate with a placebo-period row, and yes/no rows show which controls each column adds.

## Sources

- The numbers the reader compares sit next to each other, the key comparison first (Gelman et al. 2002, pp. 125–126).
- No more digits than the standard errors support (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Decide what the table is for: one that serves both the reader and the archive does both badly (Wainer 1995, pp. 2–3, 41).
- A table of many estimates is often clearer as a graph, with one small plot per parameter (Gelman et al. 2002, pp. 124, 128–129).
