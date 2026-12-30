# Decisions

This page covers how the kit records the choices a paper rests on, and how each analysis setting names the choice behind it. Back to the [front page](../README.md).

## The decisions file

`state/DECISIONS.md` has one numbered entry for each choice you made among alternatives, such as which branches are in the sample. The entry says what you chose, what you rejected and why. Claude adds an entry only with your approval.

- A reason never cites the estimate that an option gives. It can cite counts, sample sizes, precision, the design or other studies.
- Before Claude chooses or changes a value, it searches the decisions with `kit decisions.py find <words>`. The search shows the decisions that still apply and the settings that name them.

## Where a setting's value comes from

In `analysis/params.yml`, the comment of each new or changed analysis setting ends with a mark:

```yaml
# Smallest branch in the sample, in visits a year (D-012).
min_visits: 500
# Days a loan lasts (proposed).
loan_days: 21
```

| Mark | What it means |
|---|---|
| `(D-012)` | Decision 12 gives this value |
| `(proposed)` | Claude chose the value, and you haven't approved it |
| `(look)` | It changes only how a table or figure looks |
| `(technical)` | It can't change a result by more than noise or rounding, such as a seed |
| `(fact)` | It has one right answer, such as the date a law took effect, and the comment gives the source |
| `(moved)` | The value is old, and this commit only moved or renamed it |

- A commit that adds or changes a setting without a mark is refused. So is one that changes a value and leaves the same decision beside it, when that decision doesn't give the new value.
- You see the proposed settings at each session's start and at each checkpoint, until you approve or change them. The release audit lists them too.
- Settings that were there before need a mark only when their value changes. File paths, labels and the values of quick questions need none.
- The commit check can't tell whether a mark is right, or see a choice in the code that has no setting. `/kit:review` looks for both.

## When you change your mind

The new decision says which earlier one it replaces or changes. The earlier entry stays in the file, marked as replaced or changed.

Before the new decision is saved, Claude shows you what rested on the earlier one: settings, other decisions, code and parts of the paper. You say whether each item stays or changes, and your answers are written in the new entry. An item you leave open comes up again at each checkpoint.

The commit check refuses the new entry while it leaves out a setting or a decision that names the earlier one. What rested on the earlier decision without naming it is found only by Claude's own search.

## The design now

The project's `CLAUDE.md` has a section, "The design now", with the study's main facts, such as the sample and the main outcome. It has at most ten lines. Each line names its decision, and you approve each one. Claude reads the section in every session, and the kit warns when a line names a decision that a later one replaced.

## Projects with older decisions

In an older project, a later decision may have replaced an earlier one without saying so. Ask Claude to check the older decisions with `/kit:checkpoint`. It lists the ones it thinks were replaced or changed, and you approve or correct the list. Then it drafts "The design now" for your approval. The project needs this once.
