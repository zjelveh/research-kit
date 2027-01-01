---
name: checkpoint
description: Use when ending a session, before a context compaction, or when the user asks to checkpoint, save state or update status in a research-kit project.
---

# Checkpoint

Updates the project's state files so the next session starts from where this one stopped. All paths are relative to `${CLAUDE_PROJECT_DIR}`. It commits the files it changed, and only those; it **never pushes**.

## Mode

`$ARGUMENTS` is `quick` (the default when empty) or `full`. Anything else: stop and ask.

## Identify the session

This conversation's session id is `${CLAUDE_SESSION_ID}`.
1. Read its start record, `state/.sessions/${CLAUDE_SESSION_ID}.json` (JSON with `session_id`, `started`, `source`, `code_head`, `paper_head`). The SessionStart hook writes it once per conversation and never rewrites it.
2. If the record is missing, or its `session_id` differs from `${CLAUDE_SESSION_ID}`, stop and report both ids, together with the latest id in `state/.session_id`. Don't guess. A missing record usually means session start's git checks ran out of time: `state/.hook.log` then has an `ERROR session id` line. Say so; the next resume or compaction writes the record, and its commit list starts there (step 3).
3. If `source` is not `startup` or `clear`, the record was first written when this conversation was resumed or compacted, so its commit list starts at `started`, not at the conversation's real start. Say so in the entry.
4. List this session's commits in each repo:
   ```
   git -C "${CLAUDE_PROJECT_DIR}" log --oneline --invert-grep --grep='^Checkpoint 20' <code_head>..HEAD
   git -C "${CLAUDE_PROJECT_DIR}/paper" log --oneline <paper_head>..HEAD
   ```
   A `null` head means the repo had no commits (or wasn't attached) at the start: list all of its commits. Skip the paper repo if `paper/` isn't attached. The checkpoint's own commits are left out.

## Quick mode

Update `state/CURRENT_STATE.md`. Its sections are fixed: Goal, Blocker, Next steps, Last 3 sessions. It holds no rules; rules belong in the project `CLAUDE.md` (see `/kit:learn`).

1. **Goal**: update only if it changed this session.
2. **Blocker**: what stops progress now, with the exact command that reproduces it, or `None.`
3. **What waits for the user**: run
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" decisions.py --project "${CLAUDE_PROJECT_DIR}" open
   ```
   It lists the settings marked `(proposed)`, the changes a decision asks for that haven't been made, and the open questions about earlier decisions. For each proposed setting, show the user its value, what it means for the results and the other options, and ask. Once they approve it, replace `(proposed)` with the decision that gives the value, or write that decision first ("A decision" below); one decision may cover several settings. Without their answer the setting stays `(proposed)`: don't give it another mark. Ask the open questions too, and write each answer in its decision's list. Make the changes that need no rerun, and put the others in Next steps.
4. **Next steps**: a numbered list, first step first, concrete enough to start without rereading this conversation.
5. **Last 3 sessions**: newest first. This session's entry is keyed by its id. If an entry with this id exists, update it in place; otherwise add it at the top:
   ```
   ### YYYY-MM-DD — <session id>
   Done: <what was done>
   Commits (code): <short sha> <subject>; ... or none
   Commits (paper): <short sha> <subject>; ... or none
   Open threads: <what is unfinished or undecided>
   ```
   The date is the `started` date. With more than 5 commits in a repo, give the count and the 5 most recent.
6. **Archive**: move every entry beyond the newest three to the end of `state/archive/sessions-YYYY.md` (the entry's year), oldest first. Create the file with a `# Sessions YYYY` heading if it doesn't exist.
7. **Size**: run
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_state_size.py --project "${CLAUDE_PROJECT_DIR}"
   ```
   and report the size against the allotment. Exit 1 (over budget): condense the session entries and Next steps, move anything worth keeping to the archive file, tell the user what was cut, and re-run. If it can only fit by cutting the Goal, the Blocker or live next steps, stop and ask. Exit 2: stop and ask.
8. **Sources**: run
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" sources.py strays --project "${CLAUDE_PROJECT_DIR}"
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" sources.py check --collection --project "${CLAUDE_PROJECT_DIR}"
   ```
   `strays` lists documents that exist only in this session's temporary folders, which the next restart can erase. Say which of them are sources, and add those now, as `/kit:lit` says ("Sources: the library"). `check --collection` lists the library's files that lit's collection lacks, in a project that uses it: report them, and that `sources.py collect` adds them. Report only: this step never stops the checkpoint, whatever the exit codes.

## Full mode

Quick mode, then:

1. **Decisions**: for each decision made this session that `state/DECISIONS.md` doesn't have, propose an entry and add it only with approval ("A decision" below).
2. **Pointers**: run
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_pointers.py --project "${CLAUDE_PROJECT_DIR}"
   ```
   Exit 1 lists paths cited in the state files or `CLAUDE.md` that don't exist: report each and fix it with approval.
3. **Ledger**: compare the generated table in `state/CLAIMS_LEDGER.md` with `numbers.tex` (the `numbers_tex` path in `.claude/research.yml`) by hand: the same macros, values and sources (the commits are in the ledger only). `numbers.tex` writes a negative value as `\ensuremath{-}1.2` where the ledger shows `-1.2`. If `numbers.tex` doesn't exist yet, the table must be empty; report that the numbers haven't been generated. Report any mismatch. Never fix the generated table by hand; it is rewritten only by `numbers_build.py` (see `/kit:numbers`).
4. **Repos**: after the commit (see Commit below), report, for the code repo and `paper/`, the uncommitted files (`git status --short`) and the unpushed commits (`git log --oneline @{u}..HEAD`). A repo with no upstream (the code repo has none unless a backup remote was added) is reported as `no upstream`.
5. **Promotion candidates**: list rules in the project `CLAUDE.md` that look general, meaning they name no file, dataset or paper term, as candidates to promote with `/kit:learn`. Don't move them.
6. **Hook log**: trim `state/.hook.log` to its last 500 lines.
7. **Environments**: for each language in `research.yml`, report whether its dependencies and lockfile agree. Python: `uv lock --check` from the project root (exit 1 means `pyproject.toml` and `uv.lock` disagree). R: `Rscript -e 'renv::status()'` from the project root. It exits 0 either way, so read its output: anything other than "No issues found" is drift (for example, packages the code uses that aren't installed in the project library, or that `renv.lock` doesn't record). Report only; never run `uv lock`, `uv sync` or `renv::snapshot()` here.
8. **Code map**: list the code files this session changed, committed or not, from its start record's `code_head` (see Identify the session): `git -C "${CLAUDE_PROJECT_DIR}" diff --name-only <code_head> -- '*.R' '*.r' '*.py'` together with `git -C "${CLAUDE_PROJECT_DIR}" ls-files --others --exclude-standard -- '*.R' '*.r' '*.py'`; when `code_head` is `null`, `git -C "${CLAUDE_PROJECT_DIR}" ls-files --cached --others --exclude-standard -- '*.R' '*.r' '*.py'`. If there are none, report "code map: no code changed" and skip the rest of this step. Otherwise run
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" code_map.py --project "${CLAUDE_PROJECT_DIR}" --files <those files> --base <code_head>
   ```
   with `--base none` when `code_head` is `null`, so that typed values committed during the session count too.
   Then report its summary line, any warning line, and the items it lists. Report only. If it exits 2, report its error line and go on: this step never stops the checkpoint.
9. **Library**: run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" sources.py check --project "${CLAUDE_PROJECT_DIR}"` and report its lists: references without a stored copy, lost files, files that aren't in the index, files waiting in the inbox, and, in a project that uses lit's collection, the files that it lacks, can't open, or hasn't synced here yet. Report only, as in step 8; `/kit:lit` has what each one asks.

## A decision

An entry in `state/DECISIONS.md`:
```
### D-NNN — Title (YYYY-MM-DD)
**Decision:** what was chosen
**Rejected:** each alternative and why
**Rationale:** ...
```
- NNN is the next number after the highest existing one.
- Under **Decision**, write out each value that a setting takes from it. The commit check looks for the value there.
- A reason, or an alternative's "why", never cites the estimate an option gives. It can cite counts, sample sizes, precision, the design or other studies.

After adding an entry, regenerate the index, which also marks the decisions that were replaced or changed (never edit it by hand):
```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" decisions_index.py --project "${CLAUDE_PROJECT_DIR}"
```

If the decision gives one of the study's main facts, such as the sample or the main outcome, also propose a line for "The design now" in the project's `CLAUDE.md`.

### A change of mind

When the user decides differently from an earlier decision, write a new entry and leave the earlier one as it is.

1. Above **Decision**, say what happens to the earlier one: `**Replaces:** D-012` when it no longer applies, or `**Changes:** D-015 (which branches count)` when only the part in brackets is different now.
2. List what names the earlier decision:
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" decisions.py --project "${CLAUDE_PROJECT_DIR}" rests D-012
   ```
3. Search the settings, the decisions, the code and the paper for what rests on it without naming it. Use the words the command suggests and your own.
4. In one message, show the user the new entry and the whole list. For each item say whether you think it stays or changes, and why. If a line of "The design now" in `CLAUDE.md` changes, show its new wording.
5. Write their answers above **Decision**, after the words you searched for. An item they didn't answer is `open`. If no search found an item, the list is `- none found`.
   ```
   **What rested on it:** searched for window, 21 days
   - setting loan_days: changes, 35 now
   - D-015: stays, it is about the branches
   - design line Window: changes, 35 days
   - the note of the second table: open, whether it gives the window
   ```
   The commit check refuses the entry while a setting, a decision or a design line that names the earlier decision isn't in the list.
6. Make the changes, in this commit or later ones. Step 3 of quick mode lists the ones still to make.

## Older decisions

Do this once per project, with the user, when `decisions.py check` says the older decisions haven't been checked. Until then a decision that a later one replaced can still look as if it applies.

1. Read every entry of `state/DECISIONS.md`, oldest first. Note which earlier decisions each one replaces or changes, including those it doesn't name.
   - An earlier decision with a part that still applies is "changed", even when the later entry says that it supersedes it.
   - A one-time action, a record of what was found, or a correction already made in the earlier entry's text gets no link.
2. Show the user what you noted as a table, at most ten rows at a time: the earlier decision, the later one, "replaced" or "changed", and the part that changed. Mark the rows you aren't sure of, and say how many entries have no link. The user approves or corrects each row.
3. In one commit:
   - Directly below the later entry's heading, add the approved `**Replaces:**` or `**Changes:**` line, with a blank line after it. These lines need no list of what rested on the earlier decision. One line can name several decisions, and an entry can have both lines, for different decisions. After `**Changes:**`, each decision has its own brackets.
   - If a later choice was never written down as a decision, add it as a new entry with today's date, as in "A change of mind". This one needs the list.
   - Leave the rest of the older entries as it is, including notes such as "[superseded by D-020]" and reasons that cite an estimate.
   - Below the index, add `<!-- LINKS CHECKED THROUGH D-029 -->`, with the number of the newest decision.
   - Regenerate the index with `decisions_index.py`.
4. Run
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" decisions.py --project "${CLAUDE_PROJECT_DIR}" check
   ```
   It lists the settings and the code comments that still name a replaced decision. Name the decision that applies now. If that decision gives another value than the setting has, ask the user which is right. Settings that name no decision stay as they are until their value changes.
5. Draft "The design now" as the first section of the project's `CLAUDE.md`, and add each line once the user approves it:
   ```
   ## The design now

   Before you state, change or reuse a sample, a date, a window or a comparison that isn't listed here, run
   `~/.local/share/research-kit/plugin/bin/kit decisions.py find <words>`.

   - **Sample:** branches with at least 500 visits a year (D-012).
   - **Window:** a loan counts for 35 days (D-020).
   ```
   It has at most ten lines: the facts about the study that a wrong assumption would damage most, such as the sample, the main dates, the comparison and the main outcome. Each line names the decision it comes from. When no decision gives a fact, ask the user and write the decision first.

## Commit

Commit, in the code repo, the files this skill changed: `state/CURRENT_STATE.md`, any `state/archive/sessions-YYYY.md` it wrote, `state/DECISIONS.md`, `analysis/params.yml` and `CLAUDE.md` when it changed them, in full mode any file a pointer fix touched, and `notes/lit/sources.csv` with `notes/lit/.gitattributes` when either changed. Never `state/.hook.log`, which git ignores. Name each path, so that other staged work stays out:
```
git -C "${CLAUDE_PROJECT_DIR}" add <paths>
git -C "${CLAUDE_PROJECT_DIR}" commit -m "Checkpoint <YYYY-MM-DD>" -- <paths>
```
- A named file is committed whole, including any earlier uncommitted edits to it. Say so in the report.
- If the hook printed `baseline lowered`, run `git -C "${CLAUDE_PROJECT_DIR}" add .lint_baseline_slides`, so that the index matches the commit.
- If approvals asked in this checkpoint are still open, commit what is done now and the rest once they are answered.
- Skip this if no file changed. If the commit fails, stop and report.

## Report

End with: the checkpoint commit, what changed in each state file, the size against the allotment, the review status line from `"${CLAUDE_PLUGIN_ROOT}/bin/kit" codex_review.py --project "${CLAUDE_PROJECT_DIR}" --status`, the sources that were only in a temporary folder, the files that lit's collection lacks, what still waits for the user, and in full mode the findings from steps 1 to 9.

## Done when
- [ ] This conversation's start record exists and matches its id, and its entry is added or updated in place.
- [ ] Goal, Blocker (with its command) and Next steps are current.
- [ ] The user was asked about each proposed setting and open question, and no setting lost `(proposed)` without their answer.
- [ ] At most three session entries remain; older ones are in `state/archive/`.
- [ ] `check_state_size.py` exits 0, and the size was reported.
- [ ] Full mode: approved decisions added and the index regenerated; pointers, ledger, repos, promotion candidates, the hook log, environments, the code map and the library handled and reported.
- [ ] The files this skill changed are committed, and nothing else; nothing was pushed.

## Stop and ask
- `$ARGUMENTS` is not empty, `quick` or `full`.
- This conversation's start record is missing, or its id differs from `${CLAUDE_SESSION_ID}`.
- A script exits 2 (except the code map and `sources.py`, whose errors are reported).
- `CURRENT_STATE.md` can only fit its allotment by cutting the Goal, the Blocker or live next steps.
