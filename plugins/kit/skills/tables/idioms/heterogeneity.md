---
id: heterogeneity
name: Heterogeneity across subgroups
figure_alternative: interval-plot
---
## What the reader compares

The effect in one subgroup against the effect in another, or across the levels of a moderator: whether the effect differs, and by how much. The test of that difference is the answer; the subgroup estimates are the evidence for it.

## Layout

- Few subgroups: subgroups as columns, each headed with its N, and only the focal coefficient as rows.
- Many subgroups: subgroups as rows nested under their moderator family, with columns for the estimate, its uncertainty, N and the test of the difference.
- An interaction model: the main effect, the moderator and the interaction in adjacent rows, the interaction row being the answer.
- The full-sample estimate as the first column or the top row, as the reference.
- Families in the order the text takes them, and levels within a family in their natural order.

## Cells

- The estimate with its standard error in parentheses below (economics, political science), or with its 95% interval on one line (medicine).
- The interaction coefficient, or the P for interaction, in its own column or on the family's header row.
- The same units and decimals in every subgroup.

## Summary rows

- N for each subgroup, and the number treated when the treatment is rare.
- The outcome mean in each subgroup, and the complier mean in an IV design.
- A P for interaction, or the difference and its standard error, for each family.

## Variants

- Columns reweighted to remove differences in composition between subgroups (economics).
- An interaction model with the interaction row under the main effect (political science, sociology and demography).
- Subgroup families with one P for interaction each (public health and medicine).
- Subsets of studies in a meta-analysis, with standard error, interval and number of studies (political science).
- Effects over event-time intervals by type of unit (criminology).
- Effects across propensity-score strata with a fitted trend (sociology and demography).

## Common faults

- No test of the difference between subgroups, so the reader compares two intervals by eye.
- A P value for each level within a family instead of one test across the family.
- No N for each subgroup, or subgroup Ns that don't add up to the total.
- Many tiny tables, one per moderator, where one stacked table would do.
- A whole regression ladder repeated to show a few new rows.
- A note that contradicts a companion table.
- Software row indices and repeated labels in place of grouped rows.

## When a figure does better

A forest plot (an interval plot with one row per subgroup, grouped by moderator, and the pooled estimate as a reference line) shows at once which subgroups differ and how far their intervals overlap. For subgroups crossed with periods, small multiples with one panel per subgroup work better. The table keeps the Ns and the tests, in the appendix if need be.

## Exemplars

- Bhuller, M., G. B. Dahl, K. V. Løken, and M. Mogstad (2020). Incarceration, recidivism, and employment. *Journal of Political Economy* 128(4): 1269–1324. Table 5. https://doi.org/10.1086/705330
  Each subgroup's N sits in its header, and reweighted columns show that the gap between subgroups is not just a matter of who is in them.
- Voysey, M., et al. (2021). Safety and efficacy of the ChAdOx1 nCoV-19 vaccine (AZD1222) against SARS-CoV-2: An interim analysis of four randomised controlled trials in Brazil, South Africa, and the UK. *The Lancet* 397: 99–111. Table 3. https://doi.org/10.1016/S0140-6736(20)32661-1
  Each subgroup family gets one P for interaction rather than a P for each level, and the model's covariates are listed.
- Mummolo, J., and E. Peterson (2019). Demand effects in survey experiments: An empirical assessment. *American Political Science Review* 113(2): 517–529. Table 4. https://doi.org/10.1017/S0003055418000837
  The interaction row answers the question directly, and a single significance threshold keeps the marking simple.

## Sources

- The numbers the reader compares sit next to each other (Gelman et al. 2002, p. 125).
- The standard error of a difference is what a comparison needs (Wainer 1995, p. 37).
- Space between blocks shows which rows belong together (Wainer 1995, p. 9).
- Rows ordered by theme or another natural order, not alphabetically (Gelman et al. 2002, pp. 122, 127).
- Many estimates are often clearer as a graph, with one small plot per parameter (Gelman et al. 2002, pp. 124, 128–129).
