---
id: main-effects-across-outcomes
name: Main effects across outcomes
figure_alternative: interval-plot
---
## What the reader compares

The effect of one treatment or exposure on several outcomes, each against that outcome's level without the treatment: which outcomes moved, by how much, and which moved more than others.

## Layout

- Wide, for up to about six outcomes: outcomes as columns, grouped under spanners by domain, with one row of estimates and their uncertainty below.
- Long, for more outcomes or long names: outcomes as rows in panels by domain, with columns for the estimate, its uncertainty, the comparison mean and N.
- A trial adds each arm's value beside the effect, so the reader sees both levels and their difference.
- Outcomes in the order the paper discusses them, primary first, never alphabetical.

## Cells

- The estimate with its uncertainty in the paper's form: the standard error in parentheses below (economics, political science), or the estimate with its 95% interval on one line (medicine).
- Each outcome in its own units, named in its header; a ratio and a difference never share a column.
- Decimals set by column, from what the standard errors support.

## Summary rows

- The control or pre-period mean of each outcome (and its SD when effects are read in SDs), so every estimate has a scale.
- N for each column, or for each arm in a trial.
- The estimate as a share of the control mean, when the text quotes percent changes.

## Variants

- One row of estimates, with outcomes and subsamples across the columns (economics).
- A placebo row under each estimate (economics).
- Relative and absolute effects side by side, with cases and person-time for each arm (medicine).
- The full table behind a coefficient plot in the main text, placed in the appendix (political science).

## Common faults

- No N anywhere.
- An SD in parentheses beside standard errors in parentheses, so the reader can't tell which is which.
- A column whose meaning changes partway down (a ratio above, a difference below), with only a footnote to say so.
- Effects printed with no uncertainty.
- Every control printed, burying the estimates the table exists for.
- Software output pasted as it came: variable names as labels and every statistic in a column of its own.

## When a figure does better

With more than about five outcomes, or when the reader compares effect sizes rather than reading values, an interval plot with one row per outcome (effects in a common unit, such as SDs of the control group) shows the pattern at once; the table goes to the appendix for the exact values.

## Exemplars

- Egger, D., J. Haushofer, E. Miguel, P. Niehaus, and M. Walker (2022). General equilibrium effects of cash transfers: Experimental evidence from Kenya. *Econometrica* 90(6): 2603–2643. Table I. https://doi.org/10.3982/ECTA17945
  A control-mean column beside the effects gives every estimate its scale.
- Fouirnaies, A., and A. B. Hall (2022). How do electoral incentives affect legislator behavior? Evidence from U.S. state legislatures. *American Political Science Review* 116(2): 662–676. Table 4. https://doi.org/10.1017/S0003055421001064
  Spanners group two specifications under each outcome, and each outcome's mean turns its coefficients into percent changes.
- Voysey, M., et al. (2021). Safety and efficacy of the ChAdOx1 nCoV-19 vaccine (AZD1222) against SARS-CoV-2: An interim analysis of four randomised controlled trials in Brazil, South Africa, and the UK. *The Lancet* 397: 99–111. Table 2. https://doi.org/10.1016/S0140-6736(20)32661-1
  Cases, participants, person-time and rates sit beside each efficacy estimate, and the interim interval's level is flagged.
- Dagan, N., et al. (2021). BNT162b2 mRNA Covid-19 vaccine in a nationwide mass vaccination setting. *New England Journal of Medicine* 384(15): 1412–1423. Table 2. https://doi.org/10.1056/NEJMoa2101765
  Each outcome gets a relative and an absolute effect, and the rule for which outcomes are reported is stated.

## Sources

- The compared numbers sit next to each other, the key comparison first (Gelman et al. 2002, pp. 125–126).
- Outcomes of different kinds go in different columns or tables, not one (Wainer 1995, p. 36).
- No more digits than the standard errors support (Gelman et al. 2002, p. 123; Wainer 1995, pp. 5–6).
- Rows in an order that means something, not alphabetical (Wainer 1995, p. 8).
- A table of many estimates is often clearer as a graph (Gelman et al. 2002, pp. 124, 128–129).
