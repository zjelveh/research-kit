---
id: summary-statistics
name: Summary statistics of analysis variables
figure_alternative: histogram
---
## What the reader compares

The scale, range, spread and missingness of each variable the analysis uses, in one sample, so the reader knows what a one-unit change means and how much data each variable has.

## Layout

- Variables as rows, in blocks by role (outcome, treatment, controls) or by level (individual, school), in the order the models use them.
- Columns for Mean, SD, Min, Max and Obs; add the median and quartiles for skewed variables.
- A definition or coding column beside the statistics when the variables are built for the paper.
- One sample per table; comparing groups is a different idiom (descriptive-by-group).

## Cells

- One statistic per cell, with a dash where it doesn't apply (the SD of a binary variable).
- Each variable in its natural units, named in the row label or the definition.
- Decimals set by the variable's scale: counts as integers, shares to two decimals.

## Summary rows

None. Give the N of units and of observations in an Obs column or in the note, stated up front.

## Variants

- A codebook, with each variable's definition beside its statistics (criminology, computing and information science).
- An Obs column for every variable, which exposes item nonresponse (political science).
- Means with the half-width of their 95% interval (computing and information science).
- A full list of every variable in the appendix, outcomes and indices included (political science).

## Common faults

- A long list with no block headings to separate treatments, outcomes and indices.
- No N anywhere in the table, only in the text.
- Counts printed to three decimals, and typos in labels or values.
- Robustness statistics crammed into footnotes as unlabelled runs of numbers.
- The caption below the table and no definitions, so the table can't be read without the text.

## When a figure does better

For a few key variables whose shape matters (skewed counts, bounded scales, heaps at zero), a histogram or a boxplot for each shows what a mean and an SD hide. A full list of variables stays a table, usually in the appendix.

## Exemplars

- Jiang, S., R. E. Robertson, and C. Wilson (2019). Bias misperceived: The role of partisanship and misinformation in YouTube comment moderation. *Proceedings of the International AAAI Conference on Web and Social Media* 13: 278–289. Table 1. https://doi.org/10.1609/icwsm.v13i01.3229
  Variables are grouped by their role in the causal design, matching the paper's diagram, with a coding column beside the statistics.
- Simpson, C. R., and D. S. Kirk (2023). Is police misconduct contagious? Non-trivial null findings from Dallas, Texas. *Journal of Quantitative Criminology* 39(2): 425–463. Table 1. https://doi.org/10.1007/s10940-021-09532-7
  Definitions sit beside the statistics, and the note states the unit of observation and N up front.
- Hangartner, D., E. Dinas, M. Marbach, K. Matakos, and D. Xefteris (2019). Does exposure to the refugee crisis make natives more hostile? *American Political Science Review* 113(2): 442–455. Online appendix Table C3. https://doi.org/10.1017/S0003055418000813
  An Obs column beside Mean, SD, Min and Max shows that item nonresponse varies from about 1,450 to 2,050 respondents across variables.

## Sources

- Decide the table's purpose first: a main-text table that also serves as the archive does both badly (Wainer 1995, pp. 2–3, 41).
- Include only the variables the reader's plausible questions need (Wainer 1995, pp. 29, 41).
- Rows in blocks by theme, not alphabetical (Gelman et al. 2002, pp. 122, 127), with space to show the blocks (Wainer 1995, p. 9).
- Natural units, named in the header (Gelman et al. 2002, p. 124; Wainer 1995, p. 5).
- Round heavily (Wainer 1995, p. 5).
- Full captions (Gelman et al. 2002, p. 122).
