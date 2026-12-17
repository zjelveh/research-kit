# lit

lit is the second plugin in the research-kit marketplace. It searches the literature, keeps a record of every call, screens papers for a systematic review, retrieves the papers you select, and runs the kit's reference lookup. The kit's `check_bib.py --lookup` needs lit installed; lit need not be enabled for the lookup. Back to the [research-kit front page](../../README.md).

## Install

Install lit with `claude plugin install lit@research-kit`, after adding the marketplace as the [front page](../../README.md#install-and-quick-start) shows.

- lit needs Python 3.11 or later as `python3`, or set `LIT_PYTHON` to one.
- `/lit:retrieve`, and `/lit:screen` at full text, need poppler (`pdftotext`, `pdftoppm`): `apt install poppler-utils`, or `brew install poppler`.
- A free [OpenAlex API key](https://help.openalex.org/api/authentication/), set as `OPENALEX_API_KEY` in your shell, is optional. It helps lit's searches and the reference lookup on a long bibliography. Without one, OpenAlex gives a small daily budget shared by everyone on your network.
- lit's skills are available where lit is enabled. The kit's project template enables lit.

[Install in full](../../guide/install.md) has every prerequisite, and how to update and uninstall.

## `/lit:search`

Use `/lit:search` for a literature review, a meta-analysis or a reading list.

1. It plans the search with you.
2. It checks a list of known papers against the indexes.
3. It runs strands on OpenAlex, Crossref, Semantic Scholar, PubMed and arXiv.
4. It sends agents after the reports, chapters and books the indexes miss.
5. It fills abstracts and merges records into papers.

Throughout, it keeps a record of every call. OpenAlex's limits are caught and calls queued. The services see your machine's IP address, along with the topic the queries reveal.

The first time, `/lit:search` runs `lit setup`, which writes the [settings](#settings) template.

## `/lit:screen`

Use `/lit:screen` after a search, for a systematic review or a meta-analysis. It screens the papers on title and abstract, and then reads the ones that went forward in full.

On title and abstract:

1. It writes the criteria with you, in `criteria.md`: what a paper must meet, and the reasons to exclude one, in order.
2. You and two agents judge the same small pilot. lit shows where you differ, and you revise the criteria.
3. The two agents judge every paper, each with its own way of reading. Neither sees the other's decisions.
4. A paper goes forward when either agent includes it or is unsure. It is excluded when both exclude it.
5. You settle the papers they disagree on, and judge a random sample of the exclusions without seeing the agents' reasons. You do this in a spreadsheet, `review.csv`.
6. lit reports how many exclusions in the sample were wrong, with a 95% interval.

The papers that go forward join `/lit:retrieve`'s list. On the full text of those it gets:

1. An agent reads each paper and decides, with quotes from the paper and their pages. A script looks every quote up in the paper's text. A paper with a quote that isn't there is read once more.
2. Another agent checks each exclusion against the paper. Or you choose two independent readers for every paper (`readers = 2` in `criteria.md`), and lit reports how often they agree.
3. You settle what is left: a paper the reader is unsure of, an exclusion the checker doesn't uphold, two readers who differ, a PDF that is another document.
4. You judge a random sample of the exclusions again. At this stage each one means reading a PDF, so the sample is 10 unless you change it.

Before any agents start, it says how many the work takes and waits for your approval: two for every 100 papers on title and abstract, and one for up to 5 papers or 200 pages on the full text. The readers and the checkers run on the model of your session.

### What screening writes

| File in the run folder | What it holds |
|---|---|
| `criteria.md` | Your rules. lit writes a template once and never changes the file again. |
| `review.csv` | The papers that wait for you |
| `decisions.jsonl` | Every decision by an agent or by you, with the criteria it was made under. A line is never changed. |
| `prisma.md` | The PRISMA flow: a diagram, the counts, the exclusions by reason, the agents' agreement and the samples' error rates. Each paper excluded on its full text is listed with the reason and the quote behind it. |
| `included.csv` | The included papers, with their citations and files |
| `prisma.tex`, `prisma.json` | The diagram for a paper, and every count for a script |
| `screen/` | The agents' batches and answers, and the papers' text. Git ignores it. |

The counts in `prisma.md` come from the record of the search and the decisions, and they add up at any moment.

The `lit screen` actions send nothing, and the agents read only the files in the run folder. They read the papers as part of your Claude Code session, like any file Claude reads. Before them, `/lit:screen` runs `lit abstracts`, which asks four services for the abstracts that are missing:

| Sent, for the papers without an abstract | To |
|---|---|
| OpenAlex IDs, or DOIs | OpenAlex |
| PubMed IDs | PubMed |
| DOIs | Crossref |
| DOIs, PubMed IDs or arXiv IDs | Semantic Scholar |
| `contact_email`, only when you set it | OpenAlex and Crossref |

Each service sees your machine's IP address, along with which papers you ask for.

## `/lit:retrieve`

Use `/lit:retrieve` to get the full texts for a review or a reading list. It gets the papers you select, and the ones that screening brought forward:

1. It downloads free copies and checks that each PDF is the paper. One that isn't goes to `pdfs/rejected/` in the run folder; no PDF it has read is deleted.
2. It sends agents after copies on the web.
3. It lists the rest for a library download.
4. It files the PDFs you download.

The sites it asks see your machine's IP address, along with which papers it asks for.

## The reference lookup

`lit lookup` is the lookup that the kit's `check_bib.py --lookup` runs.

- It checks each cited entry against OpenAlex and arXiv, and against Crossref an entry whose DOI OpenAlex answers with another DOI's record.
- It finds a DOI that leads to another work, a title, author or year that disagrees, or an article missing from a journal OpenAlex covers.
- It reports and never edits the `.bib`.
- Without an OpenAlex key, the lookup stops when OpenAlex's daily budget runs out.

### What leaves the machine

| Sent | To |
|---|---|
| Each looked-up entry's DOI, arXiv id, title and year, and the cited journals' names | OpenAlex and arXiv |
| The DOI of an entry that OpenAlex answers with another DOI's record | Crossref |
| `contact_email`, only when you set it | OpenAlex and Crossref |
| Your machine's IP address, alongside the titles; together they describe the paper's topic | OpenAlex and arXiv |
| Your machine's IP address, alongside those DOIs | Crossref |

Nothing from the draft is sent, and entries marked unpublished are never sent.

The lookup is adapted from Research Desk (github.com/najikay/claude-research-skills) by Naji Kayal, under the Apache License 2.0. Its licence and notice ship in [`licenses/research-desk/`](licenses/research-desk/).

## Time and tokens

`lit usage` reports what each skill run cost: how long it took, and how many tokens the main session and its agents used.

- It reads Claude Code's own session files, in the `projects` folder in `~/.claude` (or in `CLAUDE_CONFIG_DIR`).
- It takes only numbers, ids and times from them, never the text.
- It writes nothing in Claude Code's folder and sends nothing anywhere.

```
lit usage [--all | --project DIR] [--since YYYY-MM-DD] [--skill PREFIX ...] [--runs]
lit usage --run <run> [--since YYYY-MM-DD]
```

| Option | What it does |
|---|---|
| (none) | Covers the project at the current folder |
| `--all` | Covers every project |
| `--project DIR` | Covers another project |
| `--since YYYY-MM-DD` | Keeps the runs started on or after a date |
| `--skill kit: lit:` | Keeps the skills whose names start with those prefixes |
| `--runs` | Adds a line per run |
| `--run <run>` | The whole cost of one lit run |

For each skill, the table gives:

- its runs;
- its working time: Claude Code's own turn times, which leave out time spent waiting for your answers;
- its elapsed time;
- its new input, cache read and output tokens;
- the agents' share of the output;
- the models.

### What a skill's numbers cover

- A skill's numbers cover its own turns: the one it starts in, its agents, and the turns that begin with its agents' or background commands' reports.
- When a skill stops to ask you something, as `/lit:search` does before you approve the plan, the turns after your reply aren't counted.
- For a lit run, `lit usage --run <run>` gives the whole cost: every turn and agent segment that ran one of its commands, in a skill run or not.
- The run's `status.md` has a Time section too: how long each lit command took, and how much of that was waiting on rate limits, retries and pacing.

### Old sessions

- Claude Code deletes session files after `cleanupPeriodDays` (30 by default).
- lit's cache keeps the numbers of the runs it has read, so the report still counts them.
- Deleting lit's cache folder, `~/.cache/lit` (see [Uninstall](../../guide/install.md#uninstall)), loses them.
- After a lit update that changes the cache's format, the runs of sessions already deleted remain in the cache but aren't counted. The report's Notes say how many entries were kept that way.

## Settings

`lit setup` writes lit's settings template to `~/.config/lit/settings.toml`.

| Setting | What it holds |
|---|---|
| `contact_email` | An address for OpenAlex and Crossref. Fill it in only if you want it sent to them. |
| `library_proxy` | Your library's proxy prefix for DOI links, for `/lit:retrieve`'s library list |
| `library_search` | A catalogue search URL with `{query}`, for books and chapters on the same list |

lit never downloads through `library_proxy` or `library_search`.

## Folders

lit's launcher in a terminal is `~/.local/share/lit/plugin/bin/lit`. This fixed path is set by `lit setup` and by lit's session-start hook.

| Folder | Default | Moved by | Set directly by |
|---|---|---|---|
| Settings | `~/.config/lit` | `XDG_CONFIG_HOME` | `LIT_CONFIG_DIR` |
| Data | `~/.local/share/lit` | `XDG_DATA_HOME` | `LIT_DATA_DIR` |
| Cache | `~/.cache/lit` | `XDG_CACHE_HOME` | `LIT_CACHE_DIR` |
| State | `~/.local/state/lit` | `XDG_STATE_HOME` | `LIT_STATE_DIR` |

## Known issues

See [KNOWN-ISSUES.md](KNOWN-ISSUES.md).
