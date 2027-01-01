# Writing

This page covers how the kit drafts and checks prose, Markdown reports and references. Back to the [front page](../README.md).

## `/kit:writing`

Use `/kit:writing` when you draft or edit manuscript prose or a report, or before a submission. It works from the paper's argument down, with the voice, the writing patterns and the venue rules:

1. a short argument file;
2. an outline you approve, with each paragraph's argument in plain sentences;
3. the whole section drafted from the outline, and read by a fresh agent that sees only the text;
4. line edits last.

When you say that a paragraph's logic is off, Claude first shows you a new argument for that paragraph, and rewrites the paragraph once you approve it. Abstracts and texts drafted in chat go through the same steps.

## The referee read

For a finished draft, a fresh subagent gives a referee's read.

- It checks each claim against its evidence.
- It ranks the issues a referee would raise, each with a fix.
- You decide them in one batch.

The questions it asks come from the `referee-checklist` default, written for empirical social science (see [Customizing](customizing.md#changing-the-defaults)). The referee read is adapted from Research Desk; see the [credits](../README.md#credits).

## Markdown reports

A Markdown report (`reports:` in `.claude/research.yml`) goes through the same levels.

- Each number is written out.
- Each number has a row in a provenance file beside the report, `<stem>_provenance.md`, that gives its source.
- `check_report.py` checks the report against its provenance file.
- `reports:` lists the reports as globs from the project root. A kit project's `docs/` folder is the usual place for them and their provenance files.

## References

`/kit:lit` keeps the literature map, verified `.bib` entries, saved searches and a copy of every source. Use it when you search for, add or cite literature. Searches for papers, their screening and their retrieval run in lit's [`/lit:search`, `/lit:screen` and `/lit:retrieve`](../plugins/lit/README.md).

- `/kit:lit` builds each `.bib` entry from a retrieved source, never from memory.
- It stores that source as `notes/lit/pdfs/<key>.pdf`, in the project or, in a project that uses lit's collection, in the collection, and checks that a PDF has the reference's title in its first pages. A reference with no copy to be had gets a reason that you approve. [What is stored, and where](how-it-works.md#what-is-stored-and-where) has the folders.
- `check_bib.py` flags a cited key the `.bib` lacks, or an entry with no DOI or URL. It also counts the cited references without a stored copy, and `sources.py check` lists them.

### The reference lookup

`check_bib.py --lookup` also checks each cited entry against OpenAlex and arXiv, and against Crossref an entry whose DOI OpenAlex answers with another DOI's record. It finds:

- a DOI that leads to another work;
- a title, author or year that disagrees;
- an article missing from a journal OpenAlex covers.

The lookup reports and never edits the `.bib`. Entries marked unpublished are never sent.

What leaves the machine, and to whom:

| Sent | To |
|---|---|
| Each looked-up entry's DOI, arXiv id, title and year, and the cited journals' names | OpenAlex and arXiv |
| The DOI of an entry that OpenAlex answers with another DOI's record | Crossref |
| `contact_email`, only when you set it in lit's settings | OpenAlex and Crossref |
| Your machine's IP address, alongside the titles; together they describe the paper's topic | OpenAlex and arXiv |
| Your machine's IP address, alongside those DOIs | Crossref |

Nothing from the draft is sent.

The lookup runs in lit, the marketplace's second plugin, so lit has to be installed. For a long bibliography, set a free OpenAlex API key: without one, the lookup stops when OpenAlex's small shared daily budget runs out (see [Install in full](install.md#prerequisites)). [lit's README](../plugins/lit/README.md#the-reference-lookup) has the lookup's details.
