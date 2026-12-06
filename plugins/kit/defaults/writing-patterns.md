# Writing patterns

The kit's default patterns for how paragraphs and sections are built. They describe a common structure for empirical papers that estimate effects. Methods and simulation papers, and fields with other conventions, will depart from the section patterns. To use your own, for example distilled from a model paper in your field, run `kit customize writing-patterns` and edit your copy; your copy then replaces this file. A venue file's required structure wins over a section pattern.

Patterns are defaults for an outline, not templates to fill. An outline may depart from one when the argument needs it, and says why.

## Paragraph patterns

- **Open by carrying the story on.** The first sentence moves on from the previous paragraph and sets up what this one does: the question it takes up, the check it runs, the comparison it makes. It never states the finding the paragraph is about to show; the finding comes with its evidence, usually at the paragraph's end. Paragraphs whose job is to preview or restate findings (the introduction's preview, a synthesis, the discussion's recap, the abstract) may state them. Read in order, the paragraphs' points are the section's argument. Openings of each kind:
  - the question: "Enrolment is half of what the transfer was meant to change; the other half is whether children stayed in school."
  - the check: "Recipient households differed from the others before the transfer began, so the next comparison is between siblings in the same household."
  - the comparison: "Attendance records, which do not depend on what households report, give a second measure of the same outcome."
- **Results paragraph.** Open with what the table or figure compares and why it comes next; the finding follows with its evidence, never before it. Give each estimate in words against its baseline (a percent of the comparison mean, or the level in the reader's units for a headline outcome), at about one estimate per sentence; two estimators' results for the same outcome can share a sentence. State significance in words (statistically significant at conventional levels, not statistically significant). Say what the estimate rules in or out, then end on what it means. Standard errors, p-values and test statistics stay in the tables, and the text names the inference method once where it is introduced, unless a number is itself the point, such as a test that rejects under one method and not another.
- **Synthesis.** After a series of results paragraphs, one paragraph opens with Taken together (or similar) and says what the series shows, pointing back to the results rather than repeating their numbers. A synthesis restates findings already shown, so its opening may state them.
- **Threat and answer.** Each threat to the design is named, then the control or test that answers it, in the same paragraph.
- **Robustness.** One paragraph covers the checks, in order (First, Second, Finally). It opens with why the checks are run, walks through them, and ends with what they find and any caution.

An example results paragraph, with invented data; each number would be a macro in a paper, or written out with a provenance row in a report.

> The first outcome is secondary-school enrolment, the one the cash transfer was designed to raise. Table 3 compares enrolment two years later between children in recipient households and children in comparable households. Children in recipient households were 8 percentage points more likely to be enrolled, against 40 percent of children in comparable households, an increase of a fifth. The gain is statistically significant at conventional levels. Enrolment of their older siblings showed no detectable decline, so the data give no sign that households moved schooling from one child to another. Combined with the attendance results in Table 4, the evidence shows that the transfer raised enrolment with no detectable loss for siblings.

## Section patterns

The usual sequence of paragraphs in each section; each item is one paragraph or a short run of them.

- **Introduction:**
  1. the case: why the question matters, built from what is known;
  2. why the existing evidence falls short: designs, measures, definitions;
  3. this study: what it does differently, and why that answers the shortfall;
  4. a preview of the findings, with their interpretation.
- **Background and expectations:**
  - what prior work found, study by study where few studies exist, then what stands out across them;
  - the mechanisms that could produce an effect;
  - reasons for skepticism;
  - expectations that map each pattern of results to the mechanism it would point to.
- **Data and approach:**
  - the setting and the policy or program;
  - the data, the sample, how each outcome is measured, and its limitations;
  - descriptive comparisons;
  - the identification problem;
  - the design that answers it, with a worked example where it helps;
  - each threat with its answer;
  - the specification and estimation choices.
- **Results:**
  - the main results, one outcome at a time;
  - decompositions, or results over time;
  - a synthesis paragraph;
  - comparisons with simpler estimates, and what they imply about selection;
  - robustness.
- **Discussion:**
  1. a recap: the question, the design in one clause, the main result and its qualification;
  2. the insights, each a finding with what it implies and what the data cannot distinguish;
  3. the contributions, each tied to the prior work it advances;
  4. one main limitation, with its direction where known;
  5. the largest open question: why it matters, and what would answer it;
  6. the close: what the study did and did not show, and what follows.
- **Abstract:** written last, from `notes/argument.md`: the question, the design, the main result with its magnitude, and the interpretation.

### Pre-send checks
The writing skill runs these with the voice file's checks, on outlines and section drafts.

- [ ] Each paragraph opens by carrying the story on, and none states its finding before the evidence, except a preview or a restatement?
- [ ] Results paragraphs: the finding after its evidence, estimates in words against the baseline, about one per sentence, significance in words, no standard errors or p-values unless the number is the point?
- [ ] A series of results ends in a synthesis that points back rather than repeating numbers?
- [ ] Each threat named with its answer; robustness in one paragraph?
- [ ] Where the outline departs from a pattern, does it say why?
