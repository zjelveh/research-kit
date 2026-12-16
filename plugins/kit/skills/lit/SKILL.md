---
name: lit
description: Use when adding, citing or organizing references, or editing the .bib or map.md, in a research-kit project; to search for, screen or retrieve papers, use /lit:search, /lit:screen and /lit:retrieve.
---

# Literature

**No citation from memory (hard rule).** Every reference is verified against a retrieved source (the publisher's page, `https://doi.org/<doi>`, or the PDF) before it enters the `.bib`, `notes/lit/map.md`, the notes, the paper or the slides. Authors, year, title, venue and DOI come from that source, never from memory. If no source can be retrieved, stop and report.

## The `.bib`

The `.bib` that the manuscript's main file names (with `\bibliography` or `\addbibresource`; the main file may be in a subfolder such as `paper/draft/`) is the only reference store.

1. Each new entry is built from its retrieved source and carries a `doi` or `url` field from that source.
2. After any `.bib` edit or new `\cite`, run:
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" check_bib.py --project "${CLAUDE_PROJECT_DIR}"
   ```
   - `missing from .bib: <key>` (exit 1): add the verified entry, or fix the `\cite`.
   - `no DOI or URL: <key>`: add the field from the retrieved source.
   - Exit 2: stop and ask.
3. The `.bib` is in the paper repo. Commit it there, and push to Overleaf with approval.

## The lookup: `check_bib.py --lookup`

A second check, after the hard rule's own verification: it looks the cited entries up in OpenAlex and arXiv, and asks Crossref for a DOI that OpenAlex answers with another DOI's record. It never replaces retrieving the source: `verified` means an index agrees on the title, the first author and the year, not that the source was retrieved and read. It reports and never edits the `.bib`. Run it after adding or editing entries, and before a submission (the referee read in `/kit:writing` runs it):
```
"${CLAUDE_PLUGIN_ROOT}/bin/kit" check_bib.py --project "${CLAUDE_PROJECT_DIR}" --lookup
```
The lookup runs in the lit plugin, which must be installed (not enabled): `claude plugin install lit@research-kit`. Without lit, it exits 2 and says so; say that to the user.

Run it with a 600-second timeout, or in the background when the bibliography has more than 300 cited entries. Without a key, OpenAlex allows a small free daily budget shared by everyone on the same network, and it can run out partway: the lookup then says so and exits 2. A free key of the user's own (help.openalex.org/api/authentication) has its own budget; the user sets it as `OPENALEX_API_KEY` in the environment. Never print the key or write it into the project. If it times out, rerun: the cache keeps the finished entries. Before the first run in a project, tell the user what leaves the machine: each looked-up entry's DOI, arXiv id, title and year, and the cited journals' names, sent to `api.openalex.org` and `export.arxiv.org`; the DOI of an entry that OpenAlex answers with another DOI's record, sent to `api.crossref.org`, whose record of that DOI is judged instead; and, when the user has set `contact_email` in lit's settings, that address as `mailto` to OpenAlex and Crossref. Those services also see the machine's IP address alongside the list of titles, which together describe the paper's topic. Nothing from the draft is sent. An `@unpublished` entry, or one whose note, howpublished, type, journal, pubstate, addendum or annotation says mimeo, manuscript, draft, preliminary, in preparation, in progress, under review, submitted, revise and resubmit, R&R, unpublished, do not cite or do not circulate, is never looked up; `--skip <key>` leaves out another. Verdicts are cached outside the project (for up to 180 days); `--refresh` looks every entry up again, and `--refresh <key> ...` only those.

What each line asks:
- `mismatch` or `partial`: the record disagrees with the entry. Show the user the entry and the record. For `year differs`, find which version the text cites: a working paper cited at its own year is right. Fix the entry from the retrieved source, never from the record alone, with approval.
- `not found`: retrieve the source, as the hard rule says. If no source confirms the entry, remove it along with its citation, with approval.
- `not confirmed`: the index may simply lack the entry (a newspaper, book, report, working paper, dataset, law or forthcoming paper). Open its URL or DOI. If it loads and matches, nothing more is needed.
- `unchecked`, or exit 2: say why. The lookup can wait; it doesn't block other work.
- `not looked up`: nothing to do; the entry is private by design.
- `duplicate`: keep one entry, with approval.
- `not cited`: leave the entries, unless the user wants the `.bib` trimmed (`--list-uncited` lists them).

## The literature map: `notes/lit/map.md`

Entries are grouped by strand (`##` headings). One line per reference:

```markdown
- `key` — one-line claim — threads: RQ1, RQ3 — unread | skimmed | read
```

Every key in the map is in the `.bib`. A new strand is added with approval.

## Searches: `notes/lit/searches/`

Searches for papers run through `/lit:search` (the lit plugin), one run folder per search: `notes/lit/searches/<YYYY-MM-DD-topic>/`. For a systematic review, `/lit:screen` screens a run's papers by written criteria and reports the PRISMA flow. `/lit:retrieve` gets the full texts of the papers selected in a run. A run's store is never edited by hand, and its views (`status.md`, `recall.md`, `needs_download.md`, `prisma.md`) are generated: edit its `plan.md`, `known.csv`, `selected.txt`, `criteria.md` or `notes.md` instead. A deep-research run (the `deep-research` skill) is saved as `notes/lit/searches/YYYY-MM-DD-topic.md`, with the question, the date and every source with its URL, and is never rewritten. A reference moves from a search into `map.md` and the `.bib` only after the user has reviewed it, and only after it is verified against a retrieved source as above.

## PDFs

Save PDFs to `notes/lit/pdfs/<key>.pdf`. Git ignores that folder. A run's `pdfs/` holds what `/lit:retrieve` filed (`W0012.pdf`) and isn't committed: copy a cited paper's PDF to `notes/lit/pdfs/<key>.pdf`.

## Done when
- [ ] Every new reference was verified against a retrieved source, whose URL or DOI is in its `.bib` entry.
- [ ] `check_bib.py` (the run without `--lookup`) exits 0 and lists no new entry without a DOI or URL.
- [ ] New map entries and strands were approved, and their keys are in the `.bib`.
- [ ] Search results reached `map.md` only after the user's review.
- [ ] `.bib` changes were committed, and pushed unless the user declined.

## Stop and ask
- No source can be retrieved for a reference.
- The retrieved source, or a `mismatch` or `partial` from the lookup, disagrees with an existing `.bib` entry.
- `check_bib.py` exits 2 without `--lookup`.
