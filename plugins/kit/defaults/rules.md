# Rules (research-kit; for every session of this project)

- Fail hard: no fallbacks, approximations or workarounds without explicit approval; fix the root cause.
- Verify the premises before claiming a mechanism; check files and numbers, don't recall them.
- Show every prose change (paper, slides, notes, rules) for approval before applying it: a whole section read in context, or a full before/after. Before writing or rewriting a paragraph, show its argument in plain sentences (/kit:writing).
- No citation from memory: every reference is checked against a retrieved source before it enters the .bib, notes, paper or slides. Each source is stored with /kit:lit, never only in a temp folder.
- Report outcomes faithfully: what failed, was skipped or is unverified.
- Say exactly what each quantity is and how it is computed ("the SD of the ATT across the 500 draws", not "spread"); never allude.
- Every result in the paper or slides, integers included, is a generated macro, never hand-typed; in a report, written out with a provenance row.
- Procedures live in /kit: skills; project rules in CLAUDE.md. Route every new lesson or preference through /kit:learn, never auto-memory.
- If the Codex CLI is installed, before reporting a change to 2+ code files or a finished plan task as done: run `/kit:review` and wait for it. Its own fixes go into the next review. Skip it only if the user waives it.
- Analysis code goes through /kit:code: reuse the project's library; numbers, dates and paths live in params.yml, never in code.
