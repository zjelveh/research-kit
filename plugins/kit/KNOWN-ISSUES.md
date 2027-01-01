# Known issues

These are rare edge cases that have been accepted rather than fixed. The bar for fixing something is a real bug: valid LaTeX that blocks a commit, or a hand-typed result that slips through. Everything below falls short of that bar; most cases have a workaround (`%num-ok`).

## Numbers lint (`plugins/kit/scripts/lint_numbers.py`)

### False positives (fix by ending the line with `%num-ok`)

- **TeX dimensions in prose** count as numbers: `\fontsize{10}{12}`, `\captionsetup{skip=5pt}`.
- **Colour, width and layout arguments of commands outside the policy tables** count as numbers: `\cellcolor{gray!6}`, tabularray `tblr` keys, `\newgeometry{margin=1in}`, `\animategraphics`.
- **`\addplot` outside an `axis` environment** counts as numbers.
- **`2SLS`** counts as a number. The refined name rule exempts only digits preceded by a letter and the ordinal or plural suffixes st, nd, rd, th and s.
- **`thebibliography` / `\bibitem` text** is linted. Policy item P12 (skip it) was not adopted.
- **Stargazer-style cells and notes** are flagged, for example `p$<$0.1`. That is correct under the rule. Whether generated table files are linted at all depends on `lint.paper.globs`.

### False negatives (accepted)

- **Optional arguments of listed commands** are never linted, as the spec requires. Examples: `\item[0.94]`, `\section[Short 0.5]`, and the notes in cite commands.
- **`\item` followed by a newline and then `[..]`** treats the bracket as the item label, the same way LaTeX does.
- **Integers in math** are ignored, as the spec requires, for example `$N = 1{,}204$`. The numbers skill states the rule that every result is a macro.
- **`1e-5` in math** is ignored because it has no decimal point. `2.5e-3` is flagged.
- **Decimals with an ordinal or plural suffix** count as names: "97.5th percentile", "a 0.5s delay".
- **Version-like tokens after a letter** count as names, for example `v2.1`.
- **`\code{}` is always read raw.** In a non-JSS paper that defines its own `\code`, numbers inside it are hidden.

### Valid LaTeX that still raises (rare; usually preamble-only)

- **`$$` inside a table cell**, for example `$$-$0.003$`. Inside a cell TeX reads this as an empty formula followed by a new one.
- **Known commands that really are missing an argument**, for example a `\section` with nothing after it at the end of a file. This is typical of a preamble, which is never scanned. A command passed as a token in braces, as in `\patchcmd{\section}…`, is handled.
- **URL commands from other packages** (`\doi`, `\nolinkurl`, `\path`, `\qrcode`) are not read raw, so a `%` inside them raises.

### Diagnostics

- The "`\[` inside math" error does not name the line where the open math began.

### Behaviour notes

- In `\textcolor` and `\hyperref`, the text argument keeps the surrounding mode, so it stays math inside math.

## Numbers lint CLI (`lint_numbers.py --gate …`)

- `--write-baseline` ignores `--git-ref` and `--index` and always counts the working tree.
- `git()` calls inherit `GIT_INDEX_FILE` and `GIT_DIR`. The checks rely on this: inside a hook they read the commit's own index, so a commit of named paths, or one made from a worktree, checks the files that commit stages.
- A new project's first commit must stage `.lint_baseline` before the hook runs, because in index mode the baseline is read from the index. The scaffold already does this.

## Small checks

- `check_stale.py`: a blank or whitespace-only phrase is reported as found everywhere instead of raising a usage error.
- `check_bib.py`: citation keys are compared case-sensitively.
- `notation_tex.py`: a macro name that LaTeX already defines (for example `\theta`) passes, then fails when the paper compiles. The separator row is not validated.
- `decisions_index.py`: a `### D-…` line inside a fenced code block is treated as a decision heading.
- `check_pointers.py`: a bare filename such as `numbers.tex` is resolved against the project root only. Use full relative paths.

## Reference lookup (`check_bib.py --lookup`)

- **It runs in the lit plugin** since kit 0.19.0 (`lit lookup`). Without lit installed, `--lookup` exits 2 and says how to get it, and session start says lit is missing. Its cache moved to lit's (`~/.cache/lit/bib_lookup`), copied once from the kit's.
- **Thin coverage.** OpenAlex covers working papers, reports, books, data and law thinly, so a correct entry of those kinds is often `not confirmed`; open its URL or DOI. A journal that registers no DOIs, or none in the entry's year, is `OpenAlex covers <venue> only in part`, never `not found`. A journal counts as covered in a year when OpenAlex holds any of its works with a DOI that year, so an issue it misses in a covered year can still give `not found`.
- **Record authors.** A record author that names no one (Editors, Anonymous, Unknown) is ignored, and through a DOI a record with the entry's title and year but other authors is `partial`, so a wrong first author on an entry with a correct DOI is reported but doesn't fail the check.
- **Wrong matches.** Two works that share a main title, first author and year can verify against each other. The lenient author rule (any word of the first author's surname) can also accept a wrong author with a common surname. A name written without a comma matches on any word but its first, and on its first word when that is a record author's last word; one of four or more words is taken as an institution and not compared; and a two-word name ending in Banks, Board, Center or Office is read as a person ("Carter Center" too).
- **Languages.** Non-English titles match less well.
- **Two readers of the `.bib`.** `check_bib.py` finds keys with a simple pattern and the lookup with a fuller parser; an entry the first reads but the second can't parse shows as `unchecked: <key>: could not read the entry`.
- **Stale verdicts.** Cached verdicts last up to 180 days, so a record corrected upstream needs `--refresh`.
- **Visibility.** OpenAlex and arXiv see the machine's IP address alongside the list of titles, which together describe the paper's topic. Crossref sees the DOI of an entry that OpenAlex answers with another DOI's record (a book merged with a review of it), since Crossref's record of that DOI is judged instead, and lit's `contact_email` when it is set. Nothing from the draft is sent, and private entries (`@unpublished`, a mimeo, a draft) are never looked up.
- **OpenAlex's daily budget.** Without a key, OpenAlex gives a small free budget a day, shared by everyone on the same network address (a university's network shares one). When it runs out, the lookup stops asking, names it, and exits 2; the cache keeps what finished. A free key of your own (help.openalex.org/api/authentication), set as `OPENALEX_API_KEY` in the environment, has its own budget.

## Sources (`sources.py`, the WebFetch hook)

- **The files are on this computer only.** Git doesn't track them, so a copy needs a backup of the project folder. `git clean -fdx` deletes them, and so does deleting the main checkout; `check` then lists them as lost, with the links they came from. A project cloned anew has no record of what the old clone had: there, lost files read as "on another computer". In a project that uses lit's collection, the PDF and Word files that `add` stores are in the collection's folder instead; the other kinds and the private files stay on this computer.
- **What the hook can't see:** a file that a shell command, a browser or a connector downloads, and an ordinary web page, of which WebFetch gives Claude only text. `/kit:lit` covers those. The hook knows WebFetch's files by their names (`webfetch-*` in the session's `tool-results/` folder). If Claude Code changes the names, the hook stores nothing and says nothing; `strays` still lists the files, until Claude Code deletes the session.
- **What the hook leaves to `strays`:** it stores only the fetch's own file, in the project of the folder the fetch ran in (the hook input's `cwd`), and nothing where `sources.py` would stop there. A file of an earlier fetch, made while the session was in a folder that is no kit project, is left in `tool-results/` for `strays`, which looks in this session's folders, until Claude Code deletes the session. When the answer names no file, a file saved in the last 15 s is stored too: a fetch in another folder (another project, or one that is none) moments before an ordinary page here can still have its file stored here. Of those files, the one whose size is the size the answer gives counts as this fetch's and gets its link; when Claude Code gives no size, another one (a compressed download), or two files of that size have different bytes, the file is stored without a link, as another file of WebFetch's.
- **A fetch by the web-fetch agent:** a main session fetches through Claude Code's web-fetch agent, so the hook's line goes to that agent, which may not pass it on. The session sees only the agent's note, which names the file in `tool-results/`; the file is stored all the same. `add` of that file with `--key` moves the stored copy; with `--name`, it keeps its name, and `add` prints the command that renames it.
- **What `strays` can't see:** a file put directly in `/tmp`, in a downloads folder, or anywhere else but the sessions' scratchpads and `tool-results/` folders (other projects' files are there too); with `--all`, the sessions that were started in a folder above or below the project; and what is already gone. It reads `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_TMPDIR` when they are set. Two projects whose paths differ only in punctuation share one folder in Claude Code, so `--all` lists both projects' files; a removed worktree's sessions are told by name alone, with the same limit, and are not opened at all in a repository that holds several projects (a project in a subfolder of it): a removed worktree's session files there are found only by `strays` without `--all`, in the session that made them. Claude Code cuts a folder name over 200 characters: when a folder beside the project has the same first 200 characters, `--all` doesn't open such a session folder, since it can be either's, and names it (exit 1).
- **What `strays` leaves out can still be a source:** a PDF under 30 KB, a web page with under 2,000 characters of text, a spreadsheet, and a one-page PDF that cairo or Quartz made and that names no other program (it is taken for a plot). Each is counted, and a folder of them is worth a look when the count surprises you. Images pasted in a session are one line, without their names.
- **A saved web page is its HTML only.** Its images and styles stay on the site, and a page that a browser fills in has no text in its HTML: `add` refuses it, and a print to PDF from a browser keeps it.
- **The title check compares letters and digits in a PDF's first 3 pages.** It refuses a version with another title, and a title that the `.bib` writes with math or symbols: look at the file, and use `--anyway`. A title and subtitle that a page sets apart pass only when each part has 10 letters or more ("Widgets of the North" set apart from "A Study" needs `--anyway`). It passes a comment or a review that prints the title. A scan, or a computer without poppler, isn't checked. A robot check's phrases ("verify you are human", "are you a robot", "challenge page", "attention required", ...) refuse a title whatever else it says; "captcha", "just a moment" and bot, human, browser or robot verification count only in a title, or its part beside a site's name, of at most 4 words: "CAPTCHA: Using Hard AI Problems for Security" is stored, "CAPTCHA | Wikipedia" needs `--anyway`.
- **A link loses each query parameter that can be private** (spec §3): a name that looks like a credential, a signature or a person's (`token`, `key`, `hash`, `user`, ...; any name that ends in `key`, so `monkey` too, or in `code`, but for `lawCode`, `countryCode`, `languageCode`, `langCode`, `currencyCode`, `sectionCode` and `jurisdictionCode`), a value with an `@`, and any long token of letters and digits (a UUID too), also where it is only the document's number or a search's words with a year; a DOI stays. Its fragment always goes. The link in the index then may lead to the site, not to the document. A token in a link's path (`/download/<token>/x.pdf`) isn't recognized. A private share link (OneDrive, SharePoint, Dropbox, Google Drive or Docs, a Box share) and a link with an `@` in its path get no link at all, also when the share is public.
- **One file for two references** is stored once for each, since a file is found by its reference's key.
- **The index keeps a row for every file that was ever stored,** and a reason row beside a lost one, each identified by its file and bytes; one name can have several rows, written by other computers. No command drops or renames a row, or a file, because of a merge or a lost file, and `index` and the hook never edit one: a file renamed or copied by hand gets a row of its own beside the old one, so the index grows. Rows of files that a coauthor renamed or replaced stay, and another computer counts them as on another computer; so does a row of this computer's that `add` renamed and a merge brought back. A row that a reason row names reads as settled on every computer that lacks its bytes, also once another computer stores them again. A reference's "no copy" reason stays when a copy is added later.
- **Two branches' rows** merge through `notes/lit/.gitattributes`. A merge made on a website may not read that file: keep the rows of both sides. Rows of other bytes at one name are no conflict; two rows of one file and bytes that say different things both stay, and are read as one: each column the first that isn't empty in the index's order, which is not always the newer link or title.
- **Worktrees the library can't use:** a worktree of a bare repository has no main checkout to keep the sources in, and git doesn't say where the main checkout of a repository with a separate git folder (`--separate-git-dir`) is; `sources.py` stops in their linked worktrees (exit 2). Run it in the main checkout. A worktree whose own `notes/lit/pdfs/` (or `sources/`) is a link is refused too: remove the link.
- **PDFs that an older project committed** stay tracked: `add` never renames or replaces a tracked file, and `index` leaves one in a worktree. `git rm --cached -r notes/lit/pdfs notes/lit/sources` untracks them once; the files stay.
- **A stop between a file's copy and its row** (in `add` or the hook) leaves a file that `index` takes for new: the link or title the command was given is lost with it. `--private` isn't: the record marks the bytes private before the copy.
- **A lost file replaced by another version** (the same key and part, stored here) is no loss on that computer: `check` names it as replaced, and lists both when the new one goes too. A lost file without a key stays lost, also when a stored file has the same link (cleaning a link can drop the document's id): `check` names that file and the `none` command that settles the loss.
- **An explicit command removes this computer's own rows** (`add --name`, `--key`, `--replace`). A row that another computer wrote too, the very same line (the same file, bytes and fields, the same day), is one line in the index and goes with it; that computer's next `index` adds it again (`check` there says its row isn't in this index).
- **Privacy errs toward more, and can't be undone.** A key is private when a file in `pdfs/` with private bytes, or a name of a private key, is given it: a file of another paper saved by mistake under a private key's name (`pdfs/smith2019--appendix.pdf`) and then given its right key with `add --key` makes that key private too, and later versions of it get no row. A name that ends in `-<digits>` is read with and without them, so with `budget` private, `budget-2019` gets no row either. Nothing makes a private file or key public again, and an `add` without `--private` of such a file still prints "(--private: not in the index)". An `add --private` of a file whose row this computer already wrote leaves that row as it is; remove it from the index by hand before the commit.
- **After a hand rename of a key's file and `add --replace`,** the renamed file is recorded under the key as well, so `check <key>` can name it as the key's copy, and the next `--replace` sets it aside as `--old-<n>`.
- **The lock** is `flock`: on a network or synced folder that doesn't honor it, two commands could write at once.
- **A download still running** in `notes/lit/sources/` when `index` runs gets a row with the bytes it had then. `check` says that its bytes changed, and `add` records it again.
- **A mark to stay out of lit's collection is for good.** A file is marked to stay out when it is a link that `index` met in the library's folders, comes from a project that is out or hasn't said whether it is in, or has bytes that this project has as private under another name. The mark is in this computer's record, and no command removes it: the file stays in the project, also after the other project joins.
- **A folder kept in git counts as a project.** A file under a git repository that hasn't said whether it is in lit's collection belongs to that repository, also when the repository is a home folder with a `.git`. `add` stores such a file in the project only and marks it to stay out; the reason names the repository.
- **A lit run's PDF with notes saved into it** is refused by `add` in a project that uses lit's collection: `add` takes only the file that `lit path` names as the paper's, with the same bytes. Copy it out of the run first, and `add` the copy.
- **A file in lit's collection that isn't whole on this computer** (still syncing, or changed): `add` of the same name stores a copy in the project too.
- **A stopped `add`, then another file under the same name:** `check` lists only the second.
- **A project that leaves lit's collection** (its `lit.toml` no longer says `collection = "in"`): `add` stores new files in the project's folders again. The files that are only in the collection stay there; `restore` copies them back.
- **The day that `collect --delete --yes` waits** is counted by the clock of the computer that stored the file. When that clock was behind and is then set right, a file can look a day old soon after it was stored, and its project copy can go before the synced folder has uploaded the collection's copy.
- **Each `add` in a project that uses lit's collection starts lit once.**
- **A kit older than 0.29.0** on another computer lists the files that are only in lit's collection as lost. Update the kit and lit on every computer before a project joins the collection.

## Reports (`check_report.py`)

- **Reports are not results to the release audit:** the audit, the build and the clean rerun read the paper's tables, figures and numbers, never a report's.
- **The release build leaves `docs/` out** as working material, so a report kept outside `docs/` goes into the replication package.
- **One row covers every equal number in its scope:** a constant and a count with the same value share a row (a 10-point scale and 10 sites under one heading), and a `table N` row covers every prose number under its heading that equals one of the table's.
- **Counts from 1800 to 2099 need a thousands separator** (`1,950`): written `1950`, they are read as years and not checked.
- **Spelled-out quantities aren't read** ("twelve", "a third"). A number in a name after a hyphen is read (`wave-2` gives 2); one right after a letter (`x2`) isn't.
- **A plural reference word's comma list takes a following integer:** in `Tables 2, 45 sites` the 45 is read as a reference. A list ends at its `and`, `or`, `to` or dash, and a number with `%`, a minus or a thousands comma is never a reference.
- **Only `#` headings are headings:** a heading underlined with `===` or `---` is read as prose, so provenance rows can't name it.
- **Only inline images are checked** (`![alt](path)`); a reference-style image or an HTML `<img>` isn't. A path starting with `/` is read from the project root.

## Scaffold (`scaffold.py`)

- A failed `attach-paper` leaves `research.yml` with the detected branch. Rerunning `attach-paper` sets it again, so this is harmless.
- A rerun reuses a kept clone only if its origin URL matches the given one exactly; the same project given as a different URL spelling (a trailing `.git`) is refused as "already exists".
- A branch name that YAML reads specially (`yes`, `null`, `123`) would be written without quotes.
- Group write is not enforced: `set_group` sets only the group and setgid, so the umask decides the mode. The `paper/` clone is not passed through `set_group`.
- Hooks embed the project's absolute path, so moving a project breaks them; rerun `scaffold.py install-hooks` there.
- A `"` in the git user name is not escaped in `DESCRIPTION`.

## Numbers builder (`numbers_build.py`, `numbers_emit.R`/`.py`)

- Only `%` is escaped in values: `_ # & $` in string values are not, and a `|` in a value breaks the ledger table row.
- If the ledger's rename fails, `numbers.tex` is restored. Only if that restore also fails is `numbers.tex` left ahead of the ledger, and the error says so. This is very unlikely.
- **A script run on its own** (without the kit) skips the builder's checks that each source is committed, and updates no ledger; in a kit project use `numbers_build.py`. It must run from the project root, as the builder runs it. Two scripts run at the same time on their own can each write their block over the other's: run them one after the other, as a run-all script does.
- **A project's emitter that differs from the kit's** (an older kit, or edits) may format a value differently on its own than the kit's builder does; the builder notes it, and `add-numbers` takes the kit's copy once the project's is deleted.
- **`add-numbers` recognises three ways a script loads the emitter** (the kit's template's environment variable, and a path to the kit's or the stable plugin's `numbers_emit` file); any other is left as it is, with the line to change printed.

## SessionStart hook (`session_start.py`)

- With more than about three ERROR lines at once, later priority lines go to `state/.hook.log`. The injected text says how many were moved there.
- Session start gives its git checks 20 seconds in all (`git_budget_seconds` in `limits.yml`). In a very large untracked tree, the status lines that didn't finish in time are reported as skipped, and the rules and current state still load.
- The working-tree numbers check walks its globs in Python, outside the git budget; a broad glob such as `**/*.tex` over a large data folder could still slow session start.
- A git process stopped at the deadline is killed, but its own child processes (submodule checks, fsmonitor hooks) may keep running in the background.
- Non-ASCII paths appear octal-escaped (`core.quotepath`).
- `state/.hook.log` grows between checkpoints. `/kit:checkpoint full` trims it to its last 500 lines.
- `state/.sessions/` keeps one small start record per conversation and is never pruned.

## When the kit stops Claude (`hook_rules.py`)

- The kit sees only the files that Claude's edits and commands name. A script that Claude runs can change files without the kit seeing it: a table script run with `Rscript`, or a PDF fetched inside Python. A download made any way but `curl` or `wget`, such as through a browser or a connector, gets no note to store it.
- The kit tells prose from markup by the command around the words. Changed words inside `\emph{...}`, `\caption{...}` or `\footnote{...}` count as prose. Changed words inside other commands (`\textcolor{red}{...}`), in math, or in the preamble (a `\title` there) go in without a stop.
- An edit the number check can't read, such as one that leaves a brace unclosed, gets no stop for prose or for typed numbers. The commit check reads the file again at the next commit.
- Claude Code stops a check that runs longer than 10 seconds. The action then goes ahead, with no stop and no note.
- A check that fails with an error lets the action go ahead. Claude is told once per session, and the error goes to `state/.hook.log`. The same happens when `.claude/research.yml` can't be read.

## Languages and environments (`scaffold.py`, `numbers_build.py`)

- `add-package` on a project that already has the language: if it fails after installing, the package stays in the ignored `renv/library/` or `.venv/` (harmless; nothing references it).
- `add-language`/`add-package`: an edit to one of the command's own files (`research.yml`, `CLAUDE.md`, `.gitignore`, `pyproject.toml`, `uv.lock`, `renv.lock`) made while it runs is overwritten if it fails, or included in its commit if it succeeds. Edits to any other tracked file are detected and left alone.
- `languages:` and `packages:` must each be on one line in `research.yml` (flow style); a block-style `research.yml` makes the `add-` commands refuse.
- renv's cache links packages into `~/.cache/R/renv` (mode 700), so other users can't load a project's R packages.
- renv's snapshot refuses user-library packages of unknown source (built with `R CMD INSTALL`, no Repository/Remote fields), such as a package installed from a local checkout; a project using one fails setup until it is installed from a repository or a remote.
- Python package templates pin `uv_build>=0.9.25,<0.10.0`; uv builds those offline only while it is 0.9.x, and after a uv upgrade the first editable rebuild fetches uv_build (network).
- A newline in a string value breaks its ledger row, as `|` does.
- `numbers_build.py` doesn't require the `make_numbers` script itself to be committed (that would block the edit-then-build loop); the ledger's Script column names it.

## Code review (`codex_review.py`)

- Vendored code in the repo (such as an analyst's code drop) counts toward the changed-code-file count and the status line.
- The /tmp and $TMPDIR exclusions use Codex settings that its help text does not document. Confirmed on codex-cli 0.163.0 (2026-11-11): the log header reads `sandbox: workspace-write [workdir]`, and a script run in a review was blocked from writing to `/tmp`, the copy's parent folder, the project and `$HOME`, while writes in the copy and its `.tmp` worked. `codex_review.py` reads the `sandbox:` line Codex prints first and stops Codex at once (exit 5) unless it reads `sandbox: workspace-write [workdir]`, so a Codex upgrade that changes it, even only its wording, stops reviews until it is rechecked. `codex sandbox -P :workspace` ignores these settings, so it can't be used for the check.
- A review snapshot of uncommitted work is a commit under `refs/kit-reviews/`; `git for-each-ref refs/kit-reviews/` lists them. Only refs of folders in the current reviews folder are pruned. A deleted review folder's ref stays, with its snapshot and any large untracked file in it, until removed with `git update-ref -d`.
- Housekeeping treats any registered worktree at `…/kit-review-*/copy` as a kit copy. Once its run looks dead, it is removed with `git worktree remove -f -f`, files included.
- Under a temp root other than the current one, a dead run's `kit-review-*` folder can keep its `pid` file after its copy is unregistered.
- A changed file whose name isn't valid UTF-8 makes the review status line an ERROR (at session start and in `/kit:checkpoint`) until the file is renamed.
- `finished` in `meta.json` is local time without a UTC offset. "Newest" can misorder reviews written on two machines in different time zones, or across a daylight-saving change.

## Code gate (`lint_code.py`)

### Not caught (accepted; the skill and `/kit:review` cover them)

- **Values that aren't numbers, dates or paths,** such as a clustering variable or a kernel name: no check can tell them from column names.
- **Paths built from pieces** (`file.path("data", "clean")`), **years typed as strings** (`"2019"`), and dates written in words.
- **Functions defined in unusual ways:** R `assign()`, `<<-`, `local(function(...))`, or `function` on the line after `<-`; Python `def` inside a top-level `if`, `try` or `with`. The skill says never to use these to get past the check.
- **A squash merge** has no `MERGE_HEAD`, so every line it brings counts as added.
- **Merges** run git's `pre-merge-commit` hook, which the kit installs to run `pre-commit` (0.9.1); a merge that stops (conflicts, `--no-commit`) is checked when it is committed. In the code repo a finding stops the merge. In the paper clone findings don't (an error still does): the merge commits with a warning, so a coauthor's bare number doesn't stop an Overleaf pull halfway, and the next commit is blocked until it is fixed, since both paper checks count the whole paper. A pull that fast-forwards runs no hook; the next commit or session start's regression line catches what it brought. One gap: a paper clone that doesn't yet track `.lint_baseline_tables` takes its first table baseline from the last commit, so a table problem a merge brought in is counted into it.
- **Archived R code outside the four archive folder names.** `docs/` and `notes/` count as archived code for the other rules, but the `.renvignore` rule covers only `archive/`, `_archive/`, `legacy/` and `retired/`: a `.renvignore` in `docs/` would turn off `.gitignore` there, since renv reads one or the other in each folder. Archived R code no commit touches is not checked either; `lint_code.py --all` lists its folders.
- **Archived R the `.renvignore` check doesn't see:** R-kernel notebooks (`.ipynb`) and extensionless scripts with an R shebang, which renv reads; and a symlinked archive folder, whose files git doesn't track. A `.renvignore` whose later `!` lines or profile sections bring files back in is still accepted. An archive folder holding only files renv reads by name (`.Rproj`, `_quarto.yml`, `_bookdown.yml`, `_pkgdown.yml`, `.lintr`, `renv.lock`) isn't flagged; and R code under folders renv skips anyway (`packrat/`, `revdep/`, `vendor/`) is flagged for nothing.

### Blocked although legitimate (end the line with `# literal: <reason>`, or move the code)

- **Strings with a slash and no spaces** count as paths, so a label like `"Black/White"` is flagged. A URL is flagged on purpose: it is a data location.
- **Command-line functions** (click or typer commands) in a pipeline script are blocked; they belong in the library, with the script calling them.
- **An archive folder that a parent `.renvignore` already leaves out** still needs its own `.renvignore`: the check reads only the archive folder's file.
- **A script moved with heavy edits** (under git's 50% rename similarity) counts as leaving for the archive check, as it counts as new for the other rules: move it first, then edit it.
- **Merges and the archive check:** a merge that stops (conflicts, `--no-commit`) is checked against HEAD only, so merging a branch that adds a reader into a branch that archived the writer isn't caught; merging the other way is.
- **A script blocked from leaving by a wrong match:** the text check can think the pipeline reads a file only the leaving script writes when a basename is shared by two folders, or when the pipeline's real writer names the file in a way the check can't see. There is no comment escape: keep the script, or stop and ask.
- **A file moved with heavy edits** (under git's 50% similarity) counts as new, so its old functions and typed values are flagged too.

### Behaviour notes

- The run-all exemption applies to any file named `run_all.R` or `run_all.py`, wherever it is.
- In R, a one-element list parameter can't be told from a single string, so `param_path()` accepts `['a.csv']` in R and refuses it in Python.
- The readers find their files from their own place. In R that is the innermost `source()` that loaded `params.R`, or else the project folder above the working directory.

## Code rules (`code_rules.py`)

### Not caught (`/kit:review` covers them)

- **People's names in comments.**
- **A unit of time set in a variable first** (`unit <- "month"`, then `floor_date(d, unit)`), passed to the project's own function, or passed to a function the kit doesn't list, such as pandas' `rolling("30D")`.
- **Commented-out R code written unusually.** The check finds R code in comments by pattern, without parsing it, so `# x = mean(y)` passes.
- **Deep nesting in R without braces.** The check counts braces.
- **A replacement in a regular expression,** such as `gsub("ROWS", "\\\\midrule", text)`, where the backslashes are doubled.
- **Table LaTeX put together from pieces,** such as `"\\" + "midrule"`, or a row whose `&` and `\\` are set in different statements.
- **A note's file name without its folder,** such as `window-design.md`. The release audit lists it, since it knows which files the package leaves out.
- **A section number without "plan" or "spec",** such as "§5.2", since it can be the paper's own section.

### Refused although legitimate (end the line with `# allowed: <reason>`, or reword it)

- **History words in their research sense:** "previously treated", "no longer at risk", "FDA-approved", "Phase 3 trials", "referee report".
- **A date in the data written as 2019-07-01.** Write it with its month name (July 1, 2019).
- **A dated file name in a comment,** such as another quick question's script.
- **A model equation in a Python comment** (`# y = a + b * x`), which reads as code. So does R prose that starts like code (`# if (and only if) …`, `# library(x) is loaded in …`).
- **A name that ends like a version suffix but isn't one,** such as `mean_tmp` for a temperature. If the name is also used outside the code, add it to `fixed_names`.
- **A function moved to another file.** The rules on comments, settings words and nesting check its old lines as new ones.
- **An old table function renamed and edited in one commit.** The table LaTeX rule reads it as new. Rename it in one commit and edit it in the next.
- **A table function that a merge moves to another file,** when only the branch being merged has it.
- **A dictionary of regular expressions** with `&` in one and `\\` in another, which reads as a table row.
- **A plan that isn't the authors' own,** such as "treatment plan §2".
- **A reference whose brackets open on one line and close on the next.** Put them on one line.

## Settings and decisions (`settings_check.py`, `decisions.py`)

### Not caught by the commit check

- **A choice in the code that has no setting,** such as rows left out by a condition. `/kit:review` looks for these.
- **A wrong mark:** a choice marked `(look)` or `(technical)`, also one that was `(proposed)` until this commit, or a new setting that names a decision that doesn't give its value. `/kit:review` looks for these too.
- **A new number marked `(moved)`,** when the same commit removes an unrelated line of code with that number.
- **What rested on a replaced decision without naming it.** Claude searches the settings, the decisions, the code and the paper for it.

### Refused although legitimate

- **A changed value that the same decision gives in words,** such as "thirty-five days". Write the number in the decision.
- **A changed true or false setting that names the same decision.** The check can't look for true or false in a text. Mark the setting `(proposed)` in one commit, and name the decision in the next.
- **A decision's number after a word that can't end a sentence,** as in "the year it starts in (D-003)". Reword the comment.
- **A path to a folder that doesn't exist yet,** which the check takes for a setting. Mark it `(technical)`.
- **A decision that a merge gave a new number.** Its list may have to name its own old number.

## Layout check (`code_format.py`)

- Air doesn't break a long string, so a line can be longer than 120 characters.
- An editor with its own Air (Positron includes one) may have another version, which can lay out some lines differently. The commit check uses the kit's version, so run `kit format`.
- The check reads `air.toml` and `ruff.toml` as they are on disk. A file's old version is also judged by the new settings, so a commit that changes the settings can let through a file that was formatted under the old ones and no longer is.

## Cleaning up code (`cleanup.py`)

- `rerun` needs Linux and bubblewrap. Without them, `same` still checks changes to layout and comments.
- `rerun` checks only the scripts you give it, with today's data and settings. It names the other scripts that use the change.
- A changed line counts as run even when only part of it ran, such as one side of `ifelse()`.
- For a line that didn't run, the check looks up each name in it. It can't follow a column or a list item that got a new name, a name put together from parts, or arguments given to `do.call()` in a list.
- A new value counts as used once one line that uses it has run. The check doesn't see it when that line only passes the value on to code that didn't run.
- Results that differ from run to run, such as matplotlib's SVG files, don't pass even with the old code. Leave them out with `--ignore`.
- The copies have links to files over 5 MB, and scripts can't write to those files unless you name them with `--copy`.
- Changed shell, Makefile, Quarto and notebook files are named, but not checked.

## Code map (`code_map.py`)

- Caller counts, parameter users and paper-output writers are found by text, not by running code. A name built at run time is missed. A paper output's writer is a file that quotes its name or stem, or reads a parameter whose value ends in it. With a run-all only the files the pipeline runs and explore files count, so a check outside the pipeline that lists the tables isn't a writer, but a pipeline step that only checks that a result exists is; with no run-all, every code file but tests and archived ones counts.
- Repeats are blocks of six or more lines after spacing and comments are dropped. A copy with a renamed variable doesn't count as a repeat.
- A direct read of library data is reported only for data that a library loader reads, through `param()` or as an argument.
- **What the pipeline runs and makes** is found by text. Missed or wrong when: a file name is built at run time beyond the template forms (`%s`, `{x}`); a variable holds a path through more than one step, or across files; a project names files through its own configuration reader, so a pipeline script seems to write nothing (a parameter named in a string, and a name passed to any call, count as writes for the pipeline's own scripts, which keeps wrong findings down); a basename is shared by two folders (`es.csv` matches `a/es.csv` and `b/es.csv`); a reader or writer the lists don't name; a script run in a way the following rules don't see (a Makefile's pattern rules, a loop over `list.files()`, a bare name under four characters, a name with spaces). Also missed: names joined at run time (`paste0(dir, "/es.csv")`, `OUT + "/es.csv"`), tuple assignments, loops over a literal list of paths, and statements after a triple-quoted string with an unbalanced `(` (up to 30 lines).
- **Shell files and imports:** a script path in a shell file is resolved as a run-all's steps are: after a leading `$VAR/` or `"$(dirname "$0")"/`, from the file's folder and each folder above (`../` included), and otherwise by its ending (after a variable, never an archived copy). A path's folder names aren't bare script names (`data_prep/check_inputs.py` reaches only that file), only an extensionless last part that no folder is named after (`"$SRC"/clean_data`); a data file's name and the folder after `cd` never are. `-m pkg.module` after `python`, `python3` or a `$PY`-like variable is read as an import. Python imports are read with `as`, `*`, several on a line after `;`, a `\` continuation, and relative imports (`from . import m`, `from ..m import f`); one above the project root is ignored.
- **Reads through a helper's parameter:** a function defined in a pipeline file, R or Python, whose body reads one of its parameters (in a read call's first or file argument, as `p.read_text()`, as a copy's source, or passed on to another such function) makes what a call gives that parameter a read. Calls are matched in the same language by the name's last part (`x.f()`, `x$f()`, `pkg::f()`), the calling file's own definition first (a file outside the pipeline, such as a script the gate sees leave, uses its own definitions too); a read parameter's default (`path = param_path("x")`) is read where the function is defined. Not a read: a parameter the body also writes to (a write's target: its path argument, or the frame a `.to_csv()` is called on; not a name it only shows or plots), an `open()` whose mode isn't a literal, or a parameter the body's top level first reassigns from something that doesn't use it (`path = "x.csv"`; `if path is None: path = ...` keeps it). Not followed: a function called through a variable, `do.call`, `functools.partial` or `map`/`lapply` over paths; a constructor (`Panel(path)` reading in `__init__`); R pipes (`param_path("x") |> read_panel()`, `%>%`); an imported alias (`from lib import load as ld`); lambdas, R's `\(x)` and `<<-`, an R function defined inside a call, R's partial argument matching and `...`; a method called on its class with `self` passed; any function in a Python file that doesn't parse. A variable's paths count only where its name is code, not inside a string (except inside `{...}`, as in an f-string or `glue`). A file that reads a file it made first (a checksum of its own output) still makes it.
- **The paper's results** are the files the manuscript includes, read as the release audit reads them (see its section); the map lists those no pipeline file writes, and the includes the kit can't follow, as the audit does, and, among its paper outputs with several writers, those with two or more writers (with a run-all, pipeline and explore files only; see above). Globs in `lint.paper.globs` that match nothing leave these checks silent. Archived material isn't tracked: an archived script, or a test, is never named as a result's writer, and repeats with archived copies aren't counted. The paper's results take no part in the commit block.
- **A pipeline script whose name ends in `_test.py`** (`run_x_test.py`) is classed as a test, pytest's convention, so the code gate's rules skip it. The pipeline check still counts it as a writer.

## Near copies (`near_copy.py`)

The gate blocks a new library function that is 95% or more alike another library function (both at least 10 tokens), or 90% or more (both at least 30 tokens, about three lines), once local names and typed values are set aside. The map lists pairs from 80% (30 tokens or more) for review. The levels were measured on two projects' code: every sampled pair at the blocking levels was a copy to merge, and about three in four of the larger pairs from 80% to 90% were.

### Not caught (accepted; the skill and `/kit:review` cover them)

- **The same idea written differently,** such as a negative-zero rule written two ways, or terciles cut with two different functions.
- **Copies inside larger functions:** a copied block within a longer function lowers the whole function's similarity. The map's six-line repeats catch identical blocks.
- **Small functions below the levels,** such as `avg3(a, b, c)` beside `avg4(a, b, c, d)` (about 90% alike at 15 tokens). The number rule flags their typed 3 and 4, and review sees the rest.
- **Old functions:** pairs that are both already in the library, and an existing library function being edited, aren't blocked; `lint_code.py --all` counts them, as one finding for each function with an earlier near copy (three alike are two findings). A library function moved to another library file, or renamed with no other edit, stays old. A whole script moved into the library with few edits keeps its functions as old.
- **Functions too long or too deep to compare:** over 2,000 tokens (about 200 lines), or Python nested too deeply for the syntax-tree walk (hundreds of `elif` branches). The comparison's cost grows faster than the length.
- **Python columns** count only as direct string subscripts (`d["income"]`); `d.loc[:, "income"]` and lists of columns are strings.
- **Functions defined in unusual ways** (the same cases as the function rule above).

### Blocked although legitimate (end the definition line with `# distinct: <reason>`)

- **Deliberate variants with the same shape,** such as the head and tail of a list, or a mean and a median computed the same way, can reach the levels when they are small.
- **Thin wrappers that fix one argument,** such as two one-line formatters that call `fmt()` with a different suffix, are 100% alike. Calling `fmt()` with the argument is the kit's preference; mark the wrapper when its name carries meaning.
- **R S3 methods and Python overrides** with the same body shape.
- **A function renamed and edited in one commit** counts as new, so if its old version nearly copied another function, it is blocked now.

### Behaviour notes

- **A library file moved with heavy edits** into a file git doesn't pair with it: its functions keep their names, so they stay old for this check, but its lines count as new for the typed-value rule (fixed with parameters or `# literal:`).

- Of two new near copies in one commit, only the later one (by file and line) is checked, so `# distinct:` goes on that one.
- Drivers' `main` and `parse_args` are left out of every comparison.
- A function leaving a file that the same commit drops from research.yml's `library` key counts as moved, because the library before the commit is read with the key as it was then.

## Table checks (`lint_tables.py`)

### Not caught (accepted; review covers them)

- **Legend wordings the check doesn't recognise.** It reads `<symbol> p < <threshold>` (with `$^{*}$`, `\sym{*}`, `\textsuperscript{*}`, `\dagger`, `p-value`, parentheses and percents), "`***` Significant at the 1 percent level", "Significance levels: `*` 10%", fixest's `***: 0.01`, and lists such as "`***`, `**`, `*` denote significance at the 1, 5 and 10 percent levels". Any other wording reads as no legend, so its stars are reported; end the table with `%legend-ok: <reason>`.
- **Only `tabular`, `tabular*`, `tabularx` and `longtable` are read.** `tblr` (tabularray), `tabulary`, `NiceTabular`, `xltabular` and `tabu` are not, and neither are tables built by `\pgfplotstabletypeset` or other commands.
- **Tables reached through a macro** (`\newcommand{\tabinput}[1]{\input{tables/#1}}`) get the cell checks as files the manuscript never inputs, without the legend checks, if they are directly in `tables/`; files elsewhere reached this way, and files in subfolders of `tables/`, aren't checked.
- **An `S` column hidden more than one `\newcolumntype` deep** counts as a text column, so its numbers can be reported as hyphens.
- **Numbers outside cells** (captions, notes) are left to review.

### Blocked although legitimate (end the line with `%table-ok: <reason>`)

- **A cell whose text is a hyphen and digits on purpose,** such as a missing-value code `\texttt{-99}` in a codebook, or an event time `-1` printed in text (`$-1$` is the usual fix).
- **A macro in a generated file whose value is a negative number** counts even if the paper never uses it, or uses it only in math, where it prints correctly. Fix the writer (`\ensuremath{-}`), or end the line with `%table-ok`.

### Behaviour notes

- **`numbers.tex` writes negatives as `\ensuremath{-}1.2`** (0.5.0), and a value that rounds to zero without its sign (`-0.00` becomes `0.00`), so an interval bound's macro needs enough decimals in its format. A negative number macro inside `\num{}`, `\SI{}`, arithmetic (`\pgfmathparse`, `\fpeval`) or an `S`/`D` cell would break; none was found in five projects.
- **One finding per cell:** a cell with two hyphen minus signs (`[-0.5, -0.1]`) is one finding, which names the first.
- **An unresolved input** (one inside a table or figure float, a `longtable` or a `threeparttable`, or one naming a file in `tables/` or `generated/`) holds the baseline while no root of the manuscript resolves it, and the warning names it. Inputs inside `\iffalse … \fi` and `comment` environments are ignored, as are inputs whose name holds a macro parameter (`#1`).
- **A file the number lint's scanner can't parse** (such as `$$-$0.003$` in a cell) is skipped with a warning, and the baseline isn't lowered while it is.
- **An input that is a document of its own** (`subfiles`, `standalone`) is read for its body only.
- **`--report` counts table captions only**, not figure captions.
- **Committing from a worktree of the paper clone:** git points the hook at the worktree's index and HEAD, so the worktree's staged files and baseline are checked. A new or lowered baseline is written to the main clone's file and staged from there, so the worktree's `.lint_baseline_tables` shows as modified (and the main clone's file may change). The numbers check does the same.
- **A commit of named paths** (`git commit <paths>`) leaves a baseline the hook set or lowered out of the real index; `/kit:numbers` says how to stage it. This was already true of the numbers check's `.lint_baseline`.
- **Session start doesn't report table counts.** A table edited on Overleaf first shows up as a blocked local commit.

## Table files (`tex_tables`, `plain_tables`, `tables_add.py`)

- **No alignment on the decimal point.** Cells are plain text in `l`, `c` or `r` columns. siunitx `S` and dcolumn `D` columns set their own minus, and the table check skips their cells.
- **R and Python give the same text** in the tests, on Linux. R prints with the C library's `printf`, Python with its own correctly rounded routine; a platform whose C library rounds differently could differ in the last digit.
- **A negative interval bound within 5e-7 of zero** prints `$-$0.000000`, the most decimals `tex_tables` gives; the table check then warns about a negative zero (a warning, not counted).
- **A float's legend is found by the markers `tex_tables` prints** (`$^{**}$`). A marker typed into a row in another form gets no legend from it; the table check still catches it.
- **`add-tables` checks R name clashes by the assignments at the start of a statement,** outside every bracket, in the R library folders. A name assigned with `assign()` or `->`, or inside `if` or `local()`, isn't seen.
- **`add-tables` lays out a `NAMESPACE` as roxygen writes it** only when roxygen wrote it (its header line, one directive per line); any other `NAMESPACE` gets the new `export()` lines at its end.
- **The code map counts a quoted parameter name as used** in a file that calls `param()` or `param_path()` with a non-literal argument, as the table files do; in such a file, a string that merely equals a parameter's name also counts.
- **An older or edited `tex_tables` file stays as it is.** When it lacks a function that `plain_tables` calls, `add-tables` names the function and stops. An `interval_cell()` from before kit 0.23 passes that check. With it, a table that has a unit and `table_interval_units: true` stops with an error that says what to copy.
- **Two tables with the same file name in different folders** write their numbers to one CSV, so the second replaces the first. Give one of them its own `numbers_folder`.

## Release audit (`release.py audit`)

- **The manuscript is followed by text:** `\input`, `\include`, `\subfile` and `\includegraphics`, with plain path macros and `\graphicspath`; an include inside a macro with arguments (`\newcommand{\fig}[1]{\includegraphics{figures/#1}}`) is listed as one the kit can't follow, and an include in a branch that never compiles is followed anyway. Files in archive folders (`archive/`, `_archive/`, `legacy/`, `retired/`) are never main files, and their includes aren't followed.
- **A result's writer is found by text:** the table's first line, a pipeline file naming the file in a quoted string (its name or stem, not a script's name), or a pipeline file using the parameter that holds its path. Naming counts generously (a script that only mentions the file counts as its writer); the clean rerun will show what isn't remade.
- **Data:** a read is a read call or the use of a parameter whose value is a file on this machine; a read of a file not on this machine is skipped, taken to be made at run time (so a missing input isn't named until the rerun). A folder parameter isn't checked, only filename templates read through it, which a folder input (`--files`) declares.
- **A table's first line names only the script's file name.** A table whose first line names a script with a custom `made_by` that no pipeline file has gets no fallback to the other ways of finding a writer: it is a line.
- **A contents line is cleared by `release_ok:`**, keyed by the file's path, by a path that ends it (as a run-all names a step from its own folder), or by the name a reader writes (`../data/x.csv`), and a read by `# release-ok: <reason>` on the reader's line (the line stays, naming the next reader, while one isn't cleared). The build still leaves the file out, and lists a cleared run-all step as "(not in the package)"; the clean rerun shows whether the package needed it. Lines that still can't be cleared: credentials, the tree, the environment (but for `# release-ok:` on an import line), `release_exclude:` lines and results outside the project.
- **The audit's leak scan reads the working tree, not the last commit:** an uncommitted edit that removes a leak clears the audit's line before the commit does (the tree line names the edit); the build scans the last commit's files themselves, so such a leak still refuses it.
- **Speed:** the audit reads every file the package would hold; a project with large tracked data or logs takes tens of seconds.
- **Paths on this machine only:** string literals starting `/<folder>/`, `~/` or a drive letter, outside comments and docstrings, in the files the pipeline runs and in `analysis/params.yml`; `/dev/` and the folders of interpreters and system programs (`/usr/bin/`, `/bin/`, `/usr/lib/`, `/opt/homebrew/bin/` and the like) are fine, while `/tmp/` and `/var/` count. A path built in code isn't seen. A line that also holds a credential is left to Leaks, which names it by place only.
- **Leaks:** a credential's shape (a name with `api_key`, `access_key`, `secret`, `token`, `password` or `auth` (not `author`), then `(`, `=`, `:` or `<-`, then a quoted value of 16 or more key characters that isn't a path with a file extension; a vendor prefix; a private key block), a home folder path (a user's folder under `home` or `Users`, also under a mount, in a `file://` address, JSON-escaped, or `C:\Users\<user>\`), and an email address outside the root `README.md`, `DESCRIPTION`, `renv.lock` and `pyproject.toml` (and the kit's own package's `pkg/r/DESCRIPTION` and `pkg/python/pyproject.toml`). A file name is scanned too, and a name shaped like a credential is never printed. Text is read as UTF-8, or UTF-16 with its byte-order mark; a `.gz` and each member of a `.zip` are read as text up to 20 MB unpacked; a text file over 20 MB is read in chunks. Every file it can't read as text (binary, an archive over 20 MB, one it can't open) is named in a note.
- **A credential in a shape not listed isn't found:** an unquoted value (`api_key: abc...` in YAML, `export API_TOKEN=abc...` in a shell), a value set through `os.environ[...] = "..."`, a value on the line after its name (a line continuation, R's `<-` on the line before), a value built by concatenation, and a password inside a URL (`postgres://user:secret@host`). A file the scan can't read (a binary file, an encrypted archive) may hold one; the note names those files.
- **For a paper file kept from an earlier run, `release_ok:` clears only "no pipeline file writes it"**; its home paths and email addresses are still lines, cleared only by `% release-ok: <reason>` on their own line.
- **Environment:** R packages from `library()`, `require()` and `pkg::`; Python modules from top-level imports, judged third-party when they are neither in the standard library nor a name among the project's files; `uv.lock` is only checked for locking something besides the project.
- **Some ways of calling `write_plain_table()` aren't seen:** through a library class's method, a lambda or `partial()` in the library, or a module loaded by its path. The audit then says that no pipeline file writes `table_commands.tex`, and a note says the same of the table's plain numbers. Call it through an ordinary library function, or clear the line with `release_ok:`.
- **A script that writes tables to two numbers folders:** the audit can't tell which folder each table's numbers go to, so a script that reads one of those CSVs gets a line. When the path is right, clear it with `# release-ok:`.
- **References are found in code, settings and text files up to 1 MB.** In a longer file they aren't.

## Release build (`release.py build`)

- **The README's labels are found by text:** the `\label` of the table or figure float around a result's include (or around its wrapper's include); a float built by a macro, or a label set elsewhere, leaves the column empty.
- **A result's writer line** is the first line of the writer that names the file's stem or the parameter holding its path; a writer found only through the table's first line is shown without a line.
- **The package's software part** reads `renv.lock` and `uv.lock` as committed; an environment kept elsewhere (conda) isn't described, and the audit's environment line says so first.
- **A link in the code repo** stays only when it points at a file or folder the package keeps; one pointing outside, or at a file left out, is left out and counted. A result that is a link in the paper clone is followed by the audit to its target.
- **The package is scanned before it is written:** the build reads every file it will write (from git, the working copy, or its own texts), scans it, and writes only when the scan has passed; a stop (`SIGTERM`, `SIGHUP`, Ctrl-C) removes the folder it was writing, and a folder an earlier build left (`.<out>.building-*`) is removed, and named, at the next build; a line a draft lists for a file outside the project (its absolute path) is printed as the audit has it, a home folder written `~/`.
- **Run switches** (`release.json`) are the variables a run-all reads by name (`Sys.getenv`, `os.environ`, `$VAR` in a shell run-all other than its own); one read in a step, or through a variable name, isn't listed.
- **A draft takes a result HEAD of the paper clone lacks from the working copy**, and says so; a release build refuses it first (the audit's tree line).
- **Brackets are left out of R, Python and YAML files only.** In another file, such as a shell script, the audit lists the reference, and you take it out by hand.
- **A comment can read badly without its brackets.** `<out>.comments.txt` has each changed comment before and after.

## Fresh reader (`release.py read`)

- **It can miss a term** that it thinks it understands, and it can be wrong about a place. Check each place against the code and the paper.
- **Its sentence on a script doesn't show that it understood the script.** Compare the sentence with what the script should do.
- **It sees no data and runs no code,** so it can't tell whether a comment about the data is true.
- **People's names in comments** are left to the reader. The audit doesn't look for them.
- **Hidden files** (`.Rprofile`, `.github/`) aren't given to it.
- **A script with a space in its name** isn't read. The audit lists it as a file the paper doesn't use.

## Release check (`release.py check`)

- **Figures are compared by presence only:** a remade PDF or PNG differs in its metadata (dates, producer), so the report says made or not made; a wrong figure isn't caught.
- **It trusts the package's `release.json`:** a package built by an older kit (without it, or in another format) is refused; rebuild it.
- **`--link-inputs` links the live files:** a declared input inside the project is copied by default; with `--link-inputs` (for inputs too big to copy) each listed file is linked, so a write through a link reaches the project's real file. The checksum check after the run names any change and fails the check, but doesn't undo it. Deleting a linked file removes only the link. An absolute input is always read where it is, so a run that writes to it changes it too.
- **The restore needs the network and time:** `renv::restore()` and `uv sync --locked` start from empty caches under `--work`, as a replicator's machine would; a package from a source that's gone (a removed GitHub repo) fails there.
- **The environment is cleaned, not isolated:** system libraries, the R and Python versions on the machine, and anything the code reads outside the package and its inputs (a path the audit didn't see) are the machine's own. A conda environment isn't restored. R's site library can stay on the search path: Debian's `Renviron.site` sets `R_LIBS_SITE` itself, so the check's empty site library doesn't hold there; renv's activation (the package's `.Rprofile`) is what isolates an R run, which is why an `Rscript --vanilla` step is an audit line.
- **One run, no retries:** a run-all that fails stops the rest; the report names it and the log holds its output.
- **Changes in the project are notes:** the check can't tell a change the run made in the project (an absolute path into it) from your own work while it ran; it lists both, and fails only on a declared input's checksum.
- **A path with `:` can't be the work folder**, as it breaks R's and Python's search paths there; give `--work` another.

## The run-all rules (the code map's section)

- **Rules 4 and 5 aren't checked:** whether a failed step fails the run, and whether a step is manual, can't be read from the text.
- **The order is the text's:** a loop runs a list where the list is written, and a step built in code (`paste0`, `file.path` pieces, `ANALYSIS / "x.py"`, `os.listdir`) is not seen: an ordinary step then neither breaks nor meets a rule, but a check or numbers script built that way is reported missing, so write those two as whole strings. A step string that names no project file (a typo, an archived script) is ignored; the run fails on it.
- **What counts as a step:** a script path written as a whole string (shell: a whole word); a path inside a message isn't one, but in a shell run-all a path that is a word of an `echo` is; mark such a line `# run-all-ok: <reason>`. Bare names without a suffix (a shell `pool_run fit_a fit_b`) aren't seen. A run-all that `source()`s its steps has none the map reads (a sourced file is setup), so rules 2 and 3 see only its check and numbers lines.
- **A run-all that isn't R, Python or a `.sh` script** (a Makefile, an extensionless script) isn't checked.
- **The starting run-all before `attach-paper`:** its numbers scripts write `paper/generated/numbers.tex`, and `attach-paper` then refuses the existing `paper/`; move it aside and attach. The run-all's header and `new` say to attach first.

## Declared inputs (`inputs.py`, `analysis/check_inputs.*`)

- **R before 4.5 has no SHA-256 of its own:** the R check uses the system's `sha256sum`, `shasum` or (Windows) `certutil`; with none it stops unless run with `--sizes-only`.
- **The code map checks sizes only** (it hashes nothing); the check script and `inputs.py check` compare SHA-256.
- **The one-way check reads each write's target by text:** an input's path counts when `param_path("<param>")`, a variable assigned from a path expression of it, or a literal equal to its path is what a write call writes (wrapped only in path builders such as `file.path` or `Path`), or a path object written to (`.write_text`, `open(..., "w")`). A path a helper function returns, one built in another file, or a variable assigned with `->`, `<<-`, `:=` or in a tuple isn't seen; a variable stops holding an input's path when reassigned or when a function starts. A write that really must touch an input (its maker under another name, say) ends its line with `# input-ok: <reason>`. The full scan, when the manifest itself is staged, reads every code file (about 3 s on a large project).
- **A declared input's maker is checked in this repo only** (input makers spec): a maker in another repo (one in that repo's `exploration/` folder, say) or elsewhere outside the project is the user's to judge. Within the project the kit finds a maker by a path `made_by` names exactly from the project root, and by the one-way rule's write detection on explore code (a literal also read from the writer's folder). A path that names its file only by its ending, or a bare name, is a finding when every file it matches is explore or archived code, and never makes a maker. A maker it can't find that way (a path built at run time, `OUT / "x.feather"` with `OUT` from `__file__`) isn't checked, nor are the reads it can't follow (a loader that takes no path). What a maker runs is followed by its invocations only: the script an interpreter (`python`, `Rscript`, `R CMD BATCH`, `bash`, `sh`, `source`) is given after its options, or a command's first word when it is a script path, in a shell line (quotes respected, after a literal `cd`), in a `subprocess` or `os` call's command, or in R's `system()` and `system2()`; `Rscript -e` is read as R; `runpy.run_path()`, `source()` and `sys.source()`; a script path inside `exec()`, or a script whose text is read into a variable an `exec()` call uses; and imports. An invocation built at run time (a path in a variable, a list of steps looped over elsewhere) isn't followed. What the paper's pipeline runs, for these checks, is what the map follows, less a script a shell word names only by a stem that another code file shares (an ambiguous stem, as `python clean.py` after a `cd` the kit can't follow, with two `clean.py` files); and a file a maker's runner reaches that the pipeline runs (not the library or the kit's reader) is a finding, and never exempt from the one-way gate. A read from an absolute path outside the project (written in the read, or in an earlier assignment it uses) never matches a project file. A call into the library counts in Python when the name comes from an import of a library module or a name its package re-exports (by the syntax tree; an import that may also name a module outside the library doesn't count); in R when the file sources a library file or loads the project's package and calls a function the library defines, or calls `<package>::<function>`. A call through a variable or `getattr` isn't seen. No comment or key clears these lines.
- **`inputs.py add` keeps a check script the project has**, even an unedited one from an older kit; delete it and rerun `add` to take the kit's current copy.
- **A file both frozen and declared as an input** is taken as both; declare a tracked result frozen and an untracked input declared, not both.
- **Folder inputs' patterns are the kit's own**, not the shell's: `*` and `?` within one name, `**/` for any folders, nothing matching a hidden name unless the pattern's name starts with `.`, every other character literal (`[`, `{`), case-sensitive. A symlinked folder inside is never entered. On Windows, R can't tell a symlink (`Sys.readlink` gives nothing there), so it would enter a linked folder.
- **Hashing a folder is CPU-bound:** about 45 s for 4.7 GB through the system's `sha256sum` (R before 4.5), about half that in Python. The check hashes every matching file each run.
- **A kit at 0.12.0 or older can't read a manifest with a folder entry** (`an unknown key files`), and its gate then blocks every commit; update the kit wherever the project is worked on before adding one. A project's check script from an older kit can't read one either: `inputs.py add --files` refuses until it is deleted and taken again.
- **A folder input's `access` should name the deposit's version:** a newer download of the same deposit fails every file's hash.
- **A read named without a folder** (a bare file name or template, the folder joined in code) is looked for at the folder input's top, not in its subfolders; and a read's `*` also takes hidden names, so a hidden file beside the inputs that the read's glob takes keeps the read undeclared (the audit names it).
- **R leaves out FIFOs, sockets and devices with one `find` per folder** (base R can't tell a file's type); without `find` (Windows) it would list them. Under a locale that can't hold a non-ASCII name (C), R hashes such a file through a temporary ASCII-named link (or copy).
- **Which reads a folder entry declares** is decided by the files on disk: on a machine without the folder, its reads aren't counted as declared (the map and the audit skip reads of files not on the machine anyway).

## Tables skill (`/kit:tables`, `tables.py`)

- **Nothing validates a table's record or the paper's table conventions**; the skill writes them and reads them back.
- **The code map counts any quoted string as a use of the label its key names,** so a common word in code (`"n"`, `"yes"`) can count as using `label_n` or `label_yes`. A label it reports as not found in code is unused.
- **`tables.py render` uses the manuscript's preamble for a talk's table too**: the image checks the content, not the slide's design.
- **Render runs no BibTeX,** so citations and cross-references in a table print as `?` and `??`.
- **Overleaf keeps its compiler setting outside the clone,** so render's automatic engine choice can't see it; pass `--engine`.
- **Render exits 2 when two roots input the same table** (a paper and its supplement, say); pass `--main`.
- **`tex_text()` escapes only LaTeX's special characters.** TeX's own ligatures still apply: `--` prints an en dash, `` ?` `` and `` !` `` print ¿ and ¡, and a straight `"` prints as a closing quote under the default encoding. A control character (DEL) stops the compile. Write a label as it should print, or give it a `texlabel_`.

## Explainer pages (`/kit:explainer`, `explainer.py`)

- **The check can't tell whether a sentence on the page is true,** or whether the page explains the idea well.
- **A wrong assumption behind the formula can be in both the page and its check script.** The two then agree, and the check finds no fault.
- **The results are compared at a few values of each setting:** five with up to four settings, three with more. An error between those values isn't found.
- **Each handle is dragged while the other settings are at their start.** Labels can still overlap once the reader has changed two or more settings.
- **Only Chrome or Chromium is used, and touch is simulated.** Other browsers and real phones aren't tried.
- **A label with the word "undefined" or "Infinity" is reported,** since a script writes these when a number is missing. Use another word.
- **A page that opens a peer-to-peer connection (WebRTC) isn't stopped or reported.**
- **An older page keeps its version of the kit's half.** The check prints a note, and no command puts in the new version.
- **No hook enforces `publish_pages: false`.** Claude reads the setting in the check's last line and follows it.
