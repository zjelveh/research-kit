---
name: writing
description: Use when drafting, editing or line-editing any manuscript prose (paper sections, abstract, captions, response letters, a Markdown report), or for a referee's read of a draft before a submission, in a research-kit project.
---

# Manuscript prose

Work from the argument down: settle the paper's argument, outline a section, draft the whole section, and do sentence work last. Read this whole file first, then load the voice and the patterns (section 1) and the venue file (section 3).

The document is the paper, or a report (a file `reports:` matches): Markdown in the code repo, with each number written out and its source in a provenance file beside it. Section 9 has report mode; the steps below say where a report differs.

Rules marked **(hard rule)** are never set aside. The others filter good prose; they don't replace it. If applying an ordinary rule makes a sentence worse, the prose wins: write the better sentence and name the rule you set aside. If a hard rule seems to make a sentence worse, stop and ask. Never fix stilted prose by adding prohibitions: look at the structure and the patterns first.

## 1. Voice and patterns

Each is its own file, so each user can set their own. Find the ones in effect and read both in full:
```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" which writing-voice
"${CLAUDE_PLUGIN_ROOT}/bin/kit" which writing-patterns
```
The voice says how sentences sound. Its rules apply to all prose, captions and slide text, and its **(hard rule)** marks are hard rules as defined above. The patterns say how paragraphs and sections are built; they guide outlines and section drafts.

A voice departure the user approves for one document is recorded at the top of its argument file and applies to that document only.

## 2. Methods-paper rules
- Every assumption has a name (for example, "Assumption 2 (Exchangeability)"), and later text refers to it by that name, never as "the assumption above".
- Each formal result (theorem, proposition, lemma, corollary) is followed by a paragraph of intuition.
- Symbols come only from `notes/notation.md`, typeset through the macros in `notation.tex` (the `notation_tex` path in `.claude/research.yml`). A new symbol is added to `notation.md` first, with approval. After any `notation.md` edit, run:
  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/kit" notation_tex.py --project "${CLAUDE_PROJECT_DIR}"
  ```
  A report has no `notation.tex`: it writes the `notation.md` symbols in Markdown math or plain text.

## 3. Venue slot
A report skips this section, its every-level pre-send check (section 8) and the venue part of the first stop-and-ask item; `venue` stays in `research.yml`.

At the start of every writing task:
1. Read `venue` from `${CLAUDE_PROJECT_DIR}/.claude/research.yml`.
2. Read the venue file in effect, `"${CLAUDE_PLUGIN_ROOT}/bin/kit" which venue <venue>`, and apply it on top of the voice and the patterns.
3. If `research.yml` is missing or has no `venue` key, or `kit which venue` exits 2: **stop and ask**. Never continue without a venue.
4. If a venue rule contradicts a voice rule: stop and ask. A venue's required structure (mandated sections, their order) wins over a section pattern, and the outline notes it.

The kit ships the venue `undecided`; `"${CLAUDE_PLUGIN_ROOT}/bin/kit" customize venue <name>` starts a new one in the personal folder.

## 4. Which level of work

| Job | Levels |
|---|---|
| A new section, or a section rewritten | 5.1 argument, 5.2 outline, 5.3 section draft, then 5.4 for touches |
| An abstract, an extended abstract or another short text, also one drafted in chat | 5.2 and 5.3, from the approved argument |
| A comment that a paragraph's logic is off, that a point is missing, or that a reader can't follow it | 5.2 for that paragraph, then 5.3 |
| A change to approved prose: wording, a number, a citation | 5.4 |
| A caption, a table or figure note, a response letter, a one-line fix | 5.4 |
| A referee's read of a draft | 5.7 |

## 5. The levels

Before any level, pull from Overleaf: `git -C "${CLAUDE_PROJECT_DIR}/paper" pull`. If it fails or conflicts, stop and ask. If it prints `research-kit: the merge went ahead anyway`, the pull brought bare numbers or table problems (usually a coauthor's): fix them as `/kit:numbers` says before the next commit. A report has no pull and no coauthor merge. Then read the argument file (`notes/argument.md`, or a report's, section 9) if it exists: the voice's magnitude rule finds a claim's home there.

### 5.1 Argument: `notes/argument.md` (a report's: section 9)
Read it in full. It holds the argument in four to eight sentences, each section's job and claims (with IDs C1, C2, …), and the redundancy map, which gives each repeated claim, number or definition one home.
- If it is missing, or still the template (its `Approved:` line reads `(not yet)`), offer to write it with the user from the kit's template (`${CLAUDE_PLUGIN_ROOT}/templates/project/notes/argument.md`), using the section patterns for a paper. Show it in full and wait for approval. Then set that line to `Approved: YYYY-MM-DD` and commit it in the code repo.
- If the user declines, only line edits (5.4) are available, and a new argument (5.2) for a paragraph whose logic is off. Say so.
- A change to the argument file, including a claim's home, is shown as a before/after and approved before section work depends on it; then update the `Approved:` date.

### 5.2 Section outline: `notes/outlines/<section>.md` (a report's: section 9)
`<section>` is the section's slug: lowercase letters, digits and hyphens, such as `results` or `data-and-approach`.
1. For each paragraph, write its argument in two to five plain sentences, the way you would tell a coauthor. They answer:
   - what the reader knows or asks at this point;
   - what the reader should know or accept after the paragraph (its point);
   - what gets the reader there;
   - why the paragraph comes here, and what it prepares.

   What gets the reader there depends on the paragraph:

   | The paragraph | Its argument says |
   |---|---|
   | why the question matters | the facts that make it matter, with their sources, and for whom |
   | prior work | what the studies found and how, and what they leave open that this paper answers |
   | a mechanism or an expectation | the steps from cause to outcome, and what we would see if it is right and if it is wrong |
   | data or a measure | what one observation is, what is measured and what is left out, and why that is enough for the claim |
   | the design | who is compared with whom, what must be true for the comparison to answer the question, and what could make it false |
   | a result | the comparison, what was found, and what it rules in or out |
   | a limitation or another explanation | what the evidence can't show, and how that would change the result |
   | the discussion | what a reader should now believe or do differently, and which result supports it |

   A paragraph of another kind answers the same four questions. State the point, not the topic: "Children in recipient households stayed in school longer", not "whether the transfer changed schooling"; "School records miss children who moved away", not "the limits of the school records". Each paragraph makes one point, so two points that answer different questions are two paragraphs. Add the paragraph's job in the pattern and its claim IDs. The pattern's order of sentences applies to the draft, not here. Read in order, the paragraphs' points argue the section's point. Note any departure from the section pattern, and why.
2. Show it in full and wait for approval. Then mark it `Approved: YYYY-MM-DD` at the top and commit it in the code repo.
3. A changed outline is approved again before the draft changes. When only one paragraph's argument changes, show that one.
4. An older outline with one line per paragraph stays approved. Before one of its paragraphs is drafted or rewritten, write out that paragraph's argument and have it approved.

### 5.3 Section draft
1. The paper repo must have no uncommitted changes in the files the section touches; for a report, the code repo must have none in the report or its provenance file. Otherwise stop and ask.
2. Draft the section in one pass from the approved outline, with the neighbouring sections open. Draft a long section a subsection at a time. When the argument of a drafted paragraph changed, write the paragraph anew from its approved argument, and don't edit the old draft.
3. Write the draft into the paper's working tree only to build it (5.6), and read the section in the PDF with its neighbours. A report's draft goes straight into the report, with its provenance rows; read it there with its neighbours.
4. Reverse outline: list each paragraph's point (where the paragraph lands), in order. If they don't argue the section's point, fix the structure before the wording.
5. Fresh reader: give a subagent with a fresh context the section's text and no other file; for one paragraph, also the text before it, so that it knows the terms. For each paragraph, it writes the main point (each one, if it finds two), what the text gives in support, and any sentence it couldn't follow. Compare that with the outline, and fix each paragraph where they differ. Without subagents, skip this step and tell the user.
6. Section sweep: within the section, each claim, number and definition appears once, either in its home or as a back-reference or planned recap listed in the redundancy map.
7. Run the pre-send checks for a section (section 8).
8. Show the user the section (the PDF pages and the source; for a report, the Markdown and its provenance rows), the reverse outline, what the fresh reader understood differently, and any departures from the outline. **The user approves the section as a unit.**
9. If the user asks for changes, revise and repeat steps 3 to 8; if the change alters the outline, approve the outline again first (5.2).
10. If the user rejects the draft, restore the touched files from the paper repo's HEAD (`git -C "${CLAUDE_PROJECT_DIR}/paper" restore <files>`; for a report, `git -C "${CLAUDE_PROJECT_DIR}" restore <report> <provenance>`, naming only the tracked ones) and delete any new files the draft added (such as a new provenance file); nothing was committed.
11. On approval: the boundary sweep and the knock-on sweep (section 6). Items the user takes up are made in the section and shown with it, so they are committed together. Then commit in the paper repo and push to Overleaf with approval. A report: run `check_report.py` (section 9), then commit the report and its provenance file in the code repo.

For a text drafted in chat, steps 1, 3 and 11 wait until the text goes into a file. Its outline is saved like a section's, for example as `notes/outlines/abstract.md`.

### 5.4 Line edits
1. Decide whether the comment is about the wording or the argument. When the logic is off, a point is missing or a reader can't follow the paragraph, go to 5.2 for that paragraph. Go there too when the user sends the same paragraph back a second time. If you can't tell, ask.
2. Show the exact block: file, line range and the current text.
3. Show the full before and after within its paragraph, with a short analysis of the problem and the options where there is a real choice. Wait for approval. Show several line edits together only when the user asks for a batch.
4. Apply the approved text exactly, and run the knock-on sweep (section 6) after each. If a line edit adds, drops or reorders paragraphs of an outlined section, update the outline to match and show that change too.
5. Build (5.6), then commit in the paper repo and push to Overleaf with approval. If the numbers or table check blocks the commit, see `/kit:numbers`. A report: run `check_report.py`, then commit in the code repo.

### 5.5 Paper sweep
At two milestones: once the core sections are drafted, before the introduction, discussion and abstract are written; and before submission. List, by section, where each claim ID, results macro (a report's numbers), key term and citation appears. Each repeat is kept as a planned recap (listed in the redundancy map), cut, or turned into a back-reference. Update the map when a claim's home moves. Report the list; each change goes through 5.4.

### 5.6 Build
Build each main file from its own folder: `latexmk -pdf -cd <main file>`. A main file is a `.tex` with `\documentclass` among the files that `lint.paper.globs` in `.claude/research.yml` match; it may sit in a subfolder of `paper/`, such as `paper/draft/`. If one main file names another in `\externaldocument`, build that one first. Never use `-draftmode` for a PDF anyone will see. If the build fails, stop and report; don't commit. A report has no build.

### 5.7 Referee read
Adapted from Research Desk's paper-critique skill (github.com/najikay/claude-research-skills), Copyright 2026 Naji Kayal, Apache License 2.0; changed for the kit's levels, notes and checklist.

A read of the draft the way a careful referee would read it. Use it when the user asks for one ("review my draft", "what will referees say?"), before a submission, or at the paper sweep's milestones (5.5) when the user wants one. A subagent with a fresh context does the read, so the session that drafted the prose doesn't grade it. The read changes nothing: each accepted issue goes through the level that owns it.

1. Pull from Overleaf. If the paper repo has uncommitted changes, stop and ask. Build every main file (5.6), so each PDF is current. For a Markdown report, skip the pull and the build; if it or its provenance file has uncommitted changes, stop and ask.
2. Check the references, with a 600-second timeout (see `/kit:lit`):
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_bib.py --project "${CLAUDE_PROJECT_DIR}" --lookup
   ```
   If it exits 2, the read goes on: the lines are listed as usual, and the report's References section names the entries not checked, with the reason. A Markdown report has no `.bib`: skip this step, and the referee's References section says so.
3. Make the report folder, `notes/reviews/<YYYY-MM-DDTHHMM>-referee-<paper head>/` in the code repo. `<paper head>` is the first seven characters of the paper repo's HEAD (`git -C "${CLAUDE_PROJECT_DIR}/paper" rev-parse --short=7 HEAD`); if the folder exists, add `-2`, `-3` and so on. For a Markdown report, the folder is `notes/reviews/<YYYY-MM-DDTHHMM>-referee-<report stem>-<code repo head>/`, with the code repo's HEAD (`git -C "${CLAUDE_PROJECT_DIR}" rev-parse --short=7 HEAD`). Write the brief there as `brief.md`. It holds:
   - the manuscript's files (the files `lint.paper.globs` matches and every file they `\input` or `\include`, as `check_bib.py` reads them) and every main file's PDF; for a Markdown report, the document and its provenance file;
   - the argument file when it is approved, `notes/lit/map.md`, and `numbers.tex` (not for a Markdown report);
   - the stored sources: the output of `"${CLAUDE_PLUGIN_ROOT}/bin/kit" sources.py path --project "${CLAUDE_PROJECT_DIR}"`, which gives each stored file's name and the path it opens at here, in the project's folders or in lit's collection (also from a worktree), and the output of `"${CLAUDE_PLUGIN_ROOT}/bin/kit" sources.py check --project "${CLAUDE_PROJECT_DIR}"`, which names the references without a copy;
   - the checklist in effect (`"${CLAUDE_PLUGIN_ROOT}/bin/kit" which referee-checklist`) and the venue file (not for a Markdown report);
   - the output of step 2;
   - the previous read's `Decisions` section, from the newest `*-referee-*` folder in `notes/reviews/` for the same document (a Markdown report's from its stem's folders);
   - the report's parts and the rules for the read, below.

   Show the user the brief's list of files. The read starts once the user approves it.
4. Give the brief to a subagent with a fresh context, the way `/kit:review` does a Claude-only review. It works in the real project, so it writes nothing there; its own scripts go in its scratch folder. It returns the report as text. Without subagents, do the read in the session and mark the report "not independent".
5. Write the subagent's report unchanged to `report.md` in the folder. If you have your own view of the report, write it to `verdicts.md` beside it. The folder has no `meta.json`, so `/kit:review`'s status line ignores it.
6. Show every major and minor issue in one batch, each with a proposed decision: accept, naming the level that makes the change (5.4 or 5.3 for prose, `/kit:code` for an analysis, `/kit:lit` for a reference); reject, with a reason; or defer. One approval covers the batch; the user changes or strikes items. Record each decision as one line in the report's `## Decisions` section: the issue's number, the line it concerns (quoted), the decision, the reason and the date.
7. Commit the report folder in the code repo. The read changes no prose, code or reference.

**The report's parts**, in order:
1. **How it reads:** three sentences on what the paper claims and why it matters, as a reader takes it. When this differs from the argument file, that is the first major issue.
2. **Claims against evidence:** a table `claim · where (file:line) · evidence (table, figure, macro or citation; in a Markdown report, a provenance row in place of a macro) · verdict · fix`. It covers every claim in the abstract, the stated contributions and the conclusion, and each claim ID in the argument file. The verdicts are `supported`; `partly`, saying what is missing; `unsupported`; and `overstated`, giving the weaker wording the evidence supports. A claim that rests on a citation is `supported` only when the cited source was read (`read` in `map.md`, or a stored copy that `sources.py path` names); otherwise it is `unverified`.
3. **Major issues,** ranked. Each is tied to the line or section it concerns, with a fix the author can make: an analysis, a robustness check, a rewording or a cut.
4. **Minor issues:** clarity, terms used before they are defined, a table or figure that doesn't show what the text says.
5. **Questions a referee will ask:** the five most likely.
6. **What is strong:** the result or idea that carries the paper, so a revision keeps it.
7. **Three changes,** in order, as a checklist (`- [ ] <change> — <line or section>`).
8. **References:** the lookup's summary line, and every line that isn't `verified`; after an exit 2, the entries not checked and why.
9. **What this read could not check:** the code and data (point to `/kit:review` and `release.py audit`), sources not read, and files not given.
10. **Decisions:** filled in at step 6.

**Rules for the read:**
- Go through every group of the checklist and report what applies.
- Every finding is tied to a line, quoted or pointed to; a missing piece is tied to the claim that needs it. A finding tied to neither is cut.
- No praise as padding, and no softening a real problem.
- Don't rewrite the paper: show a fix in a sentence.
- No paper the draft doesn't already cite is named: the read names topics only ("a referee will expect a comparison with the literature on X"). The kit's hard rule keeps unverified references out of the notes; finding the papers is a `/kit:lit` search.
- An issue the previous read's `Decisions` rejected isn't raised again unless its quoted line changed or there is a new reason, which the finding states.

**Done when** (for a read, these replace the skill's list; its "prose committed" line doesn't apply):
- [ ] The report folder holds `brief.md`, `report.md` with its `Decisions` section, and `verdicts.md` when there is one.
- [ ] Every issue has a decision.
- [ ] The folder is committed.

**Stop and ask** when the paper repo (for a Markdown report, the document or its provenance file) has uncommitted changes, a build fails, or the user rejects the brief.

## 6. Sweeps after a change
- **Knock-on sweep** (after each approved line edit, and when a section is approved). Change nothing during the sweep; report a list (file, line, reason), and each item the user takes up goes back through 5.4.
  - Read the rest of the paper, and the slides and notes where relevant, for passages the change affects: ones that restate or summarize it (abstract, introduction, conclusion), depend on it, refer to it, or now contradict it in substance, terms, notation or strength of claim.
  - Check retired wording mechanically. Pass each phrase the change retired (a renamed term, a dropped framing, a changed claim):
    ```
    "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_stale.py --project "${CLAUDE_PROJECT_DIR}" "<old phrase>" ...
    ```
    Exit 1 lists where the old wording remains; add those hits to the list. Exit 2: stop and ask.
  - Before committing, sweep once more across all changes since the last commit: several changes together can affect passages that none of them affects alone.
- **Boundary sweep** (when a section is approved): reread the end of the section before and the start of the one after. No restated setup, and no point made on both sides of the break.

## 7. Numbers
- A result in prose is always a macro from `numbers.tex` (the `numbers_tex` path in `.claude/research.yml`), including integers in math (`$N = \nObs$`), which the lint can't see. See `/kit:numbers`.
- If the macro doesn't exist, add it through `/kit:numbers` first, then write the sentence.
- Never hand-edit the paper's `generated/` folder. Change the source (a `make_numbers` script in `analysis/numbers/`, or `notes/notation.md`) and regenerate.
- The pre-commit numbers check blocks a commit that adds a bare number. A report has no commit check: its numbers follow section 9, and `check_report.py` runs before each commit.

## 8. Pre-send checks
Run before showing anything, at its level.

**Every level**
- [ ] Venue file read and applied? (Not for a report.)

**Outline and section**
- [ ] The checks under the patterns file's `### Pre-send checks` heading pass? If it has no such heading, check each of its patterns.

**Section and line edit**
- [ ] The checks under the voice file's `### Pre-send checks` heading pass? If it has no such heading, check each of its rules.
- [ ] Every assumption referred to by its name; every formal result followed by an intuition paragraph; every symbol from `notation.md`, typeset through its macro (in a report, written as section 9 says)?
- [ ] A report: `check_report.py` passes (each number covered, tables well formed, images present)?

**Outline**
- [ ] Each paragraph's argument in plain sentences, with its point and not its topic, one point, its job and its claim IDs? In order, do they argue the section's point?
- [ ] Departures from the section pattern noted, with the reason?

**Section**
- [ ] Reverse outline done, and it argues the point? Fresh reader's points compared with the outline? Section sweep done?

**Line edit**
- [ ] The comment is about the wording, not the argument?
- [ ] Shown as a full before/after within its paragraph?

## 9. Reports
A report is a Markdown file in the code repo that `reports:` in `.claude/research.yml` matches. The levels, sweeps, voice and paragraph patterns apply to it, on the report file; the paper's macros, build, Overleaf and venue don't.
- **Provenance file:** `<report stem>_provenance.md` beside the report. Its headings repeat the report's (a leading number such as `2.3` is ignored). Under a heading, Markdown tables with the columns `Number` and `Source` give the sources of the numbers written under the report heading with the same text and the headings below it; rows before the first heading cover the whole report. A `Number` cell holds one number as the report writes it, or `table N`: the Nth table in that heading's own text, which also covers the same numbers in prose under the heading. `Source` names the script and output file with the row, cell or line, or the run; for a definition, the document and section. Other text is notes and isn't read.
- **Numbers:** every empirical number is written out, and its home statement is covered by a provenance row before the sentence is written. A number with no source stops the work, as a missing macro does in a paper. Recaps point back to the home, as in papers.
- **Notes:** `notes/argument.md` and `notes/outlines/` when the report is the project's only document; otherwise `notes/reports/<stem>/argument.md` and `notes/reports/<stem>/outlines/`.
- **Structure:** the paragraph patterns apply; the section patterns, made for papers that estimate effects, don't. The outline the user approves sets the structure.
- **Pronoun:** "I", or none, for a single author; "we" for several. The argument file's `Authors:` line records which. This rule and the numbers rule hold whatever voice file is in effect.
- **Notation:** symbols from `notes/notation.md`, written in Markdown math or plain text.
- **The check**, after each approved section and in the pre-send checks:
  ```
  "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_report.py --project "${CLAUDE_PROJECT_DIR}" <report>
  ```
  Exit 1 lists numbers without a covering row, stale rows, table rows with the wrong cell count and missing images. Fix those in the section being written, and show the fixes. List those elsewhere (in a report adopted part-way) for the user, who decides whether their rows are filled in now or deferred. Exit 2 names what it couldn't read (a config error, no provenance file, a provenance table it can't use): stop and ask. It isn't a commit hook.

## Done when
- [ ] For section work, the argument file is approved (its `Approved:` line has a date). Line edits need no argument file.
- [ ] Each outline, section and line edit was approved as shown and applied exactly.
- [ ] Each sweep was reported, and each item handled or explicitly deferred by the user.
- [ ] `latexmk -pdf` builds without errors. For a report, `check_report.py` lists nothing in the section being written, and the user has decided whether rows for its findings elsewhere are filled in now or deferred; the pre-send check (section 8) still needs exit 0.
- [ ] The prose is committed in the paper repo and, with the user's approval, pushed to Overleaf (a report and its provenance file: committed in the code repo); the argument file and outlines are committed in the code repo.

## Stop and ask
- `research.yml` is missing, has no `venue` key, or the venue file doesn't exist (for a report, only a missing `research.yml`).
- A venue rule contradicts a voice rule.
- `git pull` fails or conflicts.
- The paper repo has uncommitted changes in files a section draft would touch, or the code repo in a report or its provenance file.
- An outline or a draft would contradict the argument file.
- A hard rule seems to make a sentence worse.
- A result has no macro (in a report, no source for its provenance row), or a symbol has no `notation.md` entry.
- A citation hasn't been verified against a retrieved source (use `/kit:lit`).
- `check_stale.py` or `check_report.py` exits 2, `latexmk` fails, or the numbers or table check blocks a commit.
