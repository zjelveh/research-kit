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

In a project that uses lit's collection, the PDFs go into the collection and not into the run folder, and `/lit:retrieve` looks there before it downloads. `lit path <run> <W>` says where a paper's PDF is on this computer.

The sites it asks see your machine's IP address, along with which papers it asks for.

## `/lit:collection`

lit's collection is one store of the papers across your projects: each file once, its text, and every paper a lit search found, downloaded or not, with what each project decided about it. It is mostly a resource for Claude. Before a search, `/lit:search` checks what the collection already has. When you ask what you have on a topic, or what a paper says, Claude searches the collection first.

### Setting it up

1. Make a folder for it, for example `~/Dropbox/lit-collection/`, where every computer you work on sees it.
2. Add its path to lit's [settings](#settings) file, `~/.config/lit/settings.toml`:
   ```toml
   collection = "~/Dropbox/lit-collection"
   ```
3. In each project you want in the collection, add a file `lit.toml` at the root of its repository, and commit it:
   ```toml
   collection = "in"
   ```

A project without `lit.toml`, or with `collection = "out"`, stays out: lit writes none of its files, runs or papers to the collection, and its lit searches don't use the collection. Every clone and worktree of a project has its answer. lit never writes a `lit.toml`.

### What it does

- `/lit:collection` imports a project's papers. It reads and copies, and changes nothing in the project. It never follows a link to a file or a folder.
- In a project that is in, `/lit:search`, `/lit:screen` and `/lit:retrieve` add what they find and decide as they go.
- Such a project's new PDFs go into the collection and not into its folders, and so do the PDF and Word files that its research-kit library stores, unless they are private. The project's records say which file each paper has, and lit finds it in the collection. A file that another computer stored and that hasn't synced here yet is reported as "not synced here yet", and no second copy is downloaded.
- Before it downloads a paper, `/lit:retrieve` looks for it in the collection. It takes only a file that has only ever been a paper's full text in a run or a library, so a draft kept in one project never becomes another project's copy of a paper.
- A file that came from a project that is out stays in the project that filed it.
- While the collection's folder can't be reached, a command that would store a PDF stops, and stores it in no other place.
- The files in the collection are read-only, so that a PDF viewer can't save notes over the one copy.
- Each file gets the paper it is. When only one candidate's title stands on lines of its own on the file's first page, with its first author and year, lit decides, unless the page opens as a correction, a retraction, a comment, a reply or a review. Otherwise an agent compares the first page with the candidates, quoting what it checked. What stays unsure goes on a short list for you, `review/<computer>.csv` in the collection folder.
- `lit collection find`, `text` and `show` search the records and the papers' text, from any folder. They match words, not meaning.
- A search plan can name the collection as a strand (`source = "collection"`). `prisma.md` counts its records as "own collection", under other methods.

### A project's older copies

The PDFs that a project had before it came in stay where they are until you move them:

- `lit collection collect <run>` adds what a run has and the collection lacks, and deletes no file.
- `lit collection collect <run> --delete` counts the old copies that could go, with their size, and says why the others stay. With `--yes` it deletes them. It deletes only a file that the collection has had for a day or more and that matches it byte for byte, and checks each one again just before it goes. lit can't see whether Dropbox has finished uploading, which is why a file waits a day.
- `lit collection restore <run>` copies a run's PDFs back out of the collection, never over another file.

In a research-kit project, the kit's `sources.py collect` and `sources.py restore` do the same for the library and every run.

### What leaves the machine

| Sent | To |
|---|---|
| The DOIs printed in a file, and the identifiers you type in your list | OpenAlex and Crossref |
| The title-like lines of a file's first page, with emails, addresses, links and download stamps removed; never for a file in a project's `notes/lit/sources/` | OpenAlex, and Crossref when OpenAlex has no match |
| For a file an agent read without finding a candidate that is it, the title and the first author's surname the agent quoted from its first page; never for a file in a project's `notes/lit/sources/` | OpenAlex and Crossref |
| When an agent says that a file is another version of a candidate paper but their titles differ, the candidate's DOI, or its OpenAlex ID, PMID or arXiv ID when it has no DOI, to get its abstract; for a file in a project's `notes/lit/sources/`, only a DOI that is printed in the file | OpenAlex, and Crossref when OpenAlex has no abstract for the DOI |
| `contact_email`, only when you set it | OpenAlex and Crossref |

lit sends no request when it joins two files of the same paper, or when it shows an agent other files of the collection as candidates. Your keys go with the calls when you set them, and are never logged. Each service sees your machine's IP address, along with which papers it is asked about. Agents read first pages, and the files they compare, as part of your Claude Code session, like any file Claude reads.

### What Dropbox receives

The whole collection folder: every file, its full text, and the projects' names, the runs, the papers and their screening decisions. For a project that is in, that includes every PDF and Word file that its runs and its research-kit library store, the project's own files among them, but not its private sources. Choose the folder with that in mind.

When a project goes out later (`collection = "out"`), lit hides it on every computer: its runs, and the files that only it has, drop out of every search. Its records and files stay in the folder. lit can't remove them, or any file, from the collection. `lit collection restore` copies the project's PDFs back out of it.

The collection's database is on each computer, in lit's cache folder, and never in the collection folder. Delete it, and lit builds it again from the folder.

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
| `collection` | The folder of lit's collection (see `/lit:collection`); none when the line is left out |

lit never downloads through `library_proxy` or `library_search`.

## Folders

lit's launcher in a terminal is `~/.local/share/lit/plugin/bin/lit`. This fixed path is set by `lit setup` and by lit's session-start hook.

| Folder | Default | Moved by | Set directly by |
|---|---|---|---|
| Settings | `~/.config/lit` | `XDG_CONFIG_HOME` | `LIT_CONFIG_DIR` |
| Data | `~/.local/share/lit` | `XDG_DATA_HOME` | `LIT_DATA_DIR` |
| Cache | `~/.cache/lit` | `XDG_CACHE_HOME` | `LIT_CACHE_DIR` |
| State | `~/.local/state/lit` | `XDG_STATE_HOME` | `LIT_STATE_DIR` |

The collection's database is in the cache folder's `collection/`. Its call log, saved answers, queue and agents' batches are in the state folder's `collection/`, beside this computer's ID, `collection-computer`.

## Known issues

See [KNOWN-ISSUES.md](KNOWN-ISSUES.md).
