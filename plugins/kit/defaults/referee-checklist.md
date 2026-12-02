# Referee checklist

The questions the referee read (`/kit:writing` 5.7) asks of a draft. The read goes through every group and reports what applies. This is the kit's default, for empirical social science. To use your own, for example for another field or a journal's referee form, run `kit customize referee-checklist` and edit your copy; your copy then replaces this file. Keep each question on one line starting with `- `, under a `##` group.

## The claim
- Does the abstract claim what the results show?
- Is each comparison labelled causal or descriptive?
- Which estimand does each estimate identify (average effect, effect on the treated, local effect), and does the text read it as that?
- Are magnitudes given in meaningful units, against a baseline mean or standard deviation?
- Is the contribution stated against the closest work?

## Design
- What comparison identifies each estimate?
- Are its assumptions named, with evidence for each: pre-period trends, balance, first-stage strength, no manipulation at a cutoff, placebo outcomes?
- What threats remain: selection, reverse causality, spillovers, concurrent changes, anticipation?
- With staggered adoption, is the estimator robust to effects that differ by group and time?
- Are mechanism claims tested, or only suggested?

## Inference
- Are standard errors clustered at the level where treatment is assigned?
- With few clusters, is the method suited to them?
- With many outcomes or subgroups, is there a correction, or one primary outcome named in advance?
- Is a difference between two estimates tested directly, rather than by comparing their significance?
- Does a null result say which effect sizes it rules out?

## Specification
- Do the results hold across the reasonable choices of window, controls, definitions and sample?
- Which choices were made after seeing results?
- Is robustness shown, not just asserted?

## Data and measurement
- Is the sample's construction shown step by step, with counts?
- Is the sample selected on a step that comes after treatment (an arrest, a filing, a hospital admission)?
- Does the outcome measure the behaviour, or its detection and recording (arrests, reports, stops)?
- Did reporting, definitions or measures change over the period (a switch of reporting system, a coding change)?
- How are missing data, attrition and failed linkages handled?
- For counts and rates: how are zeros handled under a log or inverse hyperbolic sine, what is the denominator (the population at risk), and how is it weighted?

## Scope
- Do the conclusions stay within the population, period and setting studied?

## Presentation
- Does each table and figure show what the text says it does?
- Do the numbers in the text match the tables?
- Is each term defined before its first use?
