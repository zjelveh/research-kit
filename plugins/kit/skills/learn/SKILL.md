---
name: learn
description: Use when the user corrects how Claude works, states a preference or lesson to keep, or asks to remember or learn something, in a research-kit project.
---

# Learn a lesson

Routes one lesson to the one place it belongs, with the user's approval.

## 1. Decide whether it is a lesson

The lesson is `$ARGUMENTS`; if that is empty, it is the latest correction in this conversation.

A correction about the current task is not a lesson. Record a standing rule only when the user says it should hold beyond this task, or confirms that when asked. If it's unclear, ask: "Should this hold from now on, or only for this task?" Never turn a one-off instruction into a standing rule.

## 2. Choose the level

| Level | Destination |
|---|---|
| Every project, kit or not, always on | Claude Code's user file: `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/CLAUDE.md"` |
| Every kit project, always on | the rules in effect: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which rules` |
| Prose voice or word choice | the base voice: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which writing-voice` |
| Paragraph or section structure | the writing patterns: `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which writing-patterns` |
| Slide conventions | `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which slides-style` |
| Figure conventions | `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which figure-style` |
| Table settings a new paper starts from (star rule, decimals, brackets) | `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which table-style` |
| The questions the referee read asks (`/kit:writing` 5.7) | `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which referee-checklist` |
| Specific to a venue | `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which venue <venue>` |
| How a kit procedure works | the kit skill `${CLAUDE_PLUGIN_ROOT}/skills/<stream>/SKILL.md`, only when the kit folder is a git checkout (section 4) |
| How this paper's tables are laid out (what parentheses hold, summary rows, how controls are marked) | the project's `notes/table-conventions.yml` (`/kit:tables`) |
| This paper's variable labels and how its tables print numbers | the `label_*` and `table_*` entries in the project's `analysis/params.yml` |
| Specific to a project | `${CLAUDE_PROJECT_DIR}/CLAUDE.md`, or `state/DECISIONS.md` for a decision |

- **When the level is unclear, default to project.** A wrong rule at a wider level reaches every project it covers.
- Both always-on levels cost context in every session: the user file in every project, the kit's rules in every kit project. Propose either only for a rule that applies to nearly every task.
- Claude Code's user file loads in every session of every project, the kit's rules only in kit projects. Kit projects load both, so a lesson goes in one of them, never both. Between these two, the test is scope: how Claude works with the user that would hold in any project goes in the user file; research procedure, and anything that matters only in kit projects, goes in the kit's rules.
- A decision (a choice among alternatives for this paper) goes to `state/DECISIONS.md`, as `/kit:checkpoint` says: "A decision", and "A change of mind" when it replaces or changes an earlier one.
- The levels from the kit's rules through the venue are personal files. When `kit which` prints a path in the kit's `defaults/` folder, first run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" customize <item>` (for a venue, `customize venue <name>`), which copies the default into the personal folder, and edit that copy. Never edit the kit's `defaults/` for a lesson. A venue the kit doesn't have is created the same way. The table style is read entry by entry: the settings in effect are the personal file's entries over the kit's, so a personal copy may keep only the entries it changes. It applies when the table files are added to a project (`add-tables`); a project's own settings are in its `analysis/params.yml`.

Propose the level with a one-line reason. The user decides.

## 3. Show the exact edit

1. Check that the lesson isn't already recorded, or contradicted, at another level, Claude Code's user file included, with the files it imports with `@path` (at any depth) and those in `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/rules/`. If it is, propose one home and the removal of the other copy.
2. Show the file, the location and the full before and after. Apply only after approval.

## 4. Apply

- **Personal rules**: after the edit, run `wc -c` on the file `kit which rules` printed. It must be at most 1536 bytes (`limits.yml: rules_cap_bytes`). If it's over, stop and ask what to cut; never shorten other rules on your own. Longer rules shrink CURRENT_STATE's allotment, so then run:
  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_state_size.py --project "${CLAUDE_PROJECT_DIR}"
  ```
- **Claude Code's user file**: create it if it is missing. The kit sets no byte cap on it, since it is not part of the session-start hook's output, but every line costs context in every session of every project. It is not committed. It takes effect at the next session start, in every project.
- **Any personal file** (the levels from the kit's rules through the venue): the personal folder is what `"${CLAUDE_PLUGIN_ROOT}/bin/kit" where` prints. If it is a git repo (`git -C <folder> rev-parse` exits 0), commit only that file there, with a message that cites the lesson; otherwise just save it. Rules take effect when the SessionStart hook next runs (a new conversation, a resume, `/clear` or a compaction); the voice, writing patterns, slide and figure conventions, referee checklist and venue take effect the next time a skill reads them.
- **A kit skill**: only when `[ "$(git -C "${CLAUDE_PLUGIN_ROOT}" rev-parse --show-toplevel)/plugins/kit" -ef "${CLAUDE_PLUGIN_ROOT}" ]` succeeds, meaning the kit is a checkout of its own repo that the user develops. If that repo has other uncommitted changes or isn't on `main`, stop and ask. Edit the skill with no attribution in the text (never "(user, date)"); the lesson and its date go in the commit message. Run `"${CLAUDE_PLUGIN_ROOT}/bin/kit" python -m pytest <repo>/tests/python/test_skills.py`; the kit's own environment may lack pytest, and then the test environment that `<repo>/bin/setup.sh` makes in `<repo>/.venv` runs it. Then commit only that file. A skill takes effect at the next session start, or after `/reload-plugins`. If the kit is an installed copy, updates overwrite it: offer the personal rules or the project's `CLAUDE.md` instead.
- **A project file** (`CLAUDE.md`, `state/DECISIONS.md`): commit only that file, in the project's code repo: `git add <file>`, then `git commit -m "<lesson>" -- <file>`. A decision's commit also has the settings and the lines of "The design now" that it changes.

Auto-memory is for personal context only, never for rules.

## Done when
- [ ] The user confirmed the lesson should hold beyond the current task.
- [ ] The level was approved, and the exact edit was shown and approved.
- [ ] The edit is applied in exactly one place, with no duplicate at another level.
- [ ] For the rules: at most 1536 bytes, and `check_state_size.py` exits 0.
- [ ] For the user file or the rules: the lesson is not also in the other.
- [ ] For a personal file (the kit's rules through the venue): committed in the personal folder when it is a git repo.
- [ ] For a kit skill: `test_skills.py` passes, and it is committed alone with the lesson in the commit message, not in the text.
- [ ] For a project file: committed alone in the code repo, or with the settings and design lines a decision changes.
- [ ] The user was told when it takes effect.

## Stop and ask
- It's unclear whether the correction should hold beyond the current task.
- The rules would exceed 1536 bytes.
- `check_state_size.py` exits 1 or 2 after a `rules.md` edit, or `test_skills.py` fails.
- The kit repo has other uncommitted changes or isn't on `main`.
- `kit which`, `kit customize` or `kit where` exits 2.
