# Table idioms

The kit's table layouts, in catalogue order: describing the data, checking the design, estimates and effects, stress tests, models and methods, and tables of words. Read this index, then only the one or two idiom files that fit: `idioms/<id>.md`. The figure alternative is one of the `/kit:figures` idioms.

The idioms come from 311 tables in 78 recent papers in top journals of economics, political science, sociology and demography, criminology, public health and medicine, statistics and methods, and computing and information science, read in November 2026, with the advice of Gelman, Pasarica and Dodhia (2002) and Wainer (1995).

| Id | Idiom | The reader compares | Figure alternative |
|---|---|---|---|
| `descriptive-by-group` | Descriptive statistics by group | Characteristics across groups, samples or periods not formed at random | dot-plot |
| `group-profile` | Group profile or composition | Who makes up a group, or how much of each category falls in it | normalized-stacked-bar |
| `summary-statistics` | Summary statistics of analysis variables | Scale, spread and missingness of each variable, in one sample | histogram |
| `rates-by-unit` | Rates by unit or category | Units (countries, judges, groups) on a rate or score, against the pooled rate | dot-plot |
| `data-inventory` | Data inventory and coverage | Which datasets or units enter, what each covers, and when treatment arrives | status-matrix |
| `sample-construction` | Sample construction | How many units remain at each step of building the sample | none |
| `baseline-balance` | Baseline balance | Treated and comparison units on pre-treatment characteristics | dot-plot |
| `design-diagnostics` | Design and estimation diagnostics | Evidence the design works: first stage, sorting, attrition, overlap | histogram |
| `regression-ladder` | Regression ladder | One coefficient as the model changes a step at a time | interval-plot |
| `determinants-regression` | Determinants regression (full model) | Many predictors of one outcome at once | interval-plot |
| `main-effects-across-outcomes` | Main effects across outcomes | One treatment's effect on several outcomes, each against its baseline level | interval-plot |
| `heterogeneity` | Heterogeneity across subgroups | The effect in one subgroup against another, with the test of the difference | interval-plot |
| `effects-by-horizon` | Effects by period or horizon | The effect at each period since treatment | interval-plot |
| `marginal-effects-and-contrasts` | Marginal effects and contrasts | Effects in the outcome's units, and tested differences between them | interval-plot |
| `before-after` | Before and after by group | Levels before and after, in the treated and comparison groups | slopegraph |
| `decomposition` | Decomposition of a total | A total and the parts it splits into | bar-chart |
| `scenario-grid` | Counterfactual or scenario grid | A computed quantity across crossed assumptions or policy choices | small-multiples |
| `robustness` | Robustness across specifications | The headline estimate under other specifications, against the baseline | specification-curve |
| `replication-across-choices` | Replication across analyst choices | One estimate as the analyst changes one choice at a time | specification-curve |
| `placebo` | Placebo or falsification test | Placebo estimates against zero | interval-plot |
| `model-performance` | Model performance | Predictive models on accuracy or fit, overall and by subgroup | dot-plot |
| `risk-band-validation` | Outcomes by predicted-risk band | Observed outcome rates across bands of predicted risk | bar-chart |
| `simulation-results` | Simulation results | Methods on bias, error, coverage or power across simulated scenarios | small-multiples |
| `benchmark-against-prior-studies` | Benchmark against prior studies | This study's result beside earlier studies' on a common scale | dot-plot |
| `association-matrix` | Association or agreement matrix | How strongly pairs of variables, labels or raters go together | heatmap |
| `membership-matrix` | Membership or incidence matrix | Which items belong to which categories, and how often each pattern occurs | status-matrix |
| `reference-text` | Text or reference table | Definitions, wording or items the reader looks up | none |
| `worked-example` | Worked example | A small concrete case that makes an argument tangible | none |

## Kinds without an idiom

Kinds of table seen in papers but with no journal exemplars in the catalogue. Start from the closest idiom.

- **Overidentification tests** in an instrumental-variables design: `design-diagnostics`.
- **Manipulation checks** of an experimental treatment: `design-diagnostics`, with arms as columns as in `baseline-balance`.
- **Transitions from before to after** (counts moving between states, an origin–destination table): `before-after`; as a figure, a `slopegraph`.
- **Observed against expected** (observed values beside a model's predictions and their difference): `model-performance`.
- **Adverse events by arm** (No. (%) by grade, serious events in their own block, no tests): `descriptive-by-group`, with arms as the groups.
- **Contrasts between every pair of units**, or tests of every pair of groups with a tally of the significant ones: `marginal-effects-and-contrasts`.
- **A literature audit** (counts of published studies by practice, period or field): `data-inventory`.
- **What each experimental condition contained**, beside the effect it produced: `membership-matrix`.
- **Run time by method and setting**: `simulation-results`, with the hardware stated.
- **The exact values behind a figure**, in the appendix: the idiom the values would have as a table, usually `main-effects-across-outcomes` or `heterogeneity`.
- **A codebook** (codes with definitions, example quotes and counts): `reference-text`.
- **An analysis-of-variance table** for a factorial experiment: `determinants-regression`.
- **Variable importance** (each predictor's share of explained variance): `decomposition`.
