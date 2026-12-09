# Known issues (lit)

## Limits and the queue

- **OpenAlex's costs** are the table as of 2026-12 (a single-record lookup 0, a list or search page 10) until a call's fall in `x-ratelimit-remaining` shows the true cost. Two runs at once on one key share the budget file, so a learned cost can include the other run's calls.
- **The daily limit** holds every OpenAlex call for that key, in every run, until its reset; `lit status` prints it. A different key has its own budget and its own limit.
- **A budget too low for a list call** defers that call to the budget's reset (midnight UTC when OpenAlex sent no reset time) without blocking single-record lookups, which cost nothing. A budget checked before the last midnight UTC is out of date and ignored. Only a successful reply or a daily-limit 429 updates the budget: a burst 429 can report 0 left while the day's budget is fine.
- **Burst waits** stop at 5 minutes per command; the call is then queued without a sentinel and is due 10 minutes later.
- **Other services' 429s and 5xx** are retried within the command (3 times, following a `Retry-After` of up to 60 s); a call still refused is queued, due 10 minutes later. A `Retry-After` longer than 60 s queues the call at once, without retrying, due when it says.
- **Saved answers are reused for good** within a run: a 404 or an empty page isn't asked again there; a new run asks afresh, and so does a changed query or `known.csv` row. Crossref's cursor pages are the exception: a cursor expires, so they are never saved.
- **A failed page** (an error, a block, an answer of the wrong shape) stops its strand, queues the rest as a failure, and makes the command exit 2 unless a limit deferred something; `status.md` shows the strand queued with the reason, or failed after three tries (by `lit resume` or by running the strand again).
- **The lock** is `flock`; on a network or synced folder that doesn't honor it, two commands could run at once.

## Search

- **OpenAlex paging:** a strand with more than 10,000 results (and no cap under it) restarts with cursor paging after its first page, so that page is asked twice (and counted once).
- **Crossref paging:** by offset below 10,000 results; past that, the strand pages again from the start by a fresh cursor (100 records a call), and a strand queued mid-cursor starts that walk over. `status.md` notes a strand paged by cursor.
- **Semantic Scholar** search stops at 1,000 results; `status.md` says when a strand stopped there while the search reported more. Calls go 3 s apart without `S2_API_KEY`, 1.1 s with it.
- **PubMed** esearch returns only a search's first 9,999 PMIDs, so a strand stops there; `status.md` says so when the search reported more. An esearch answer that reports an `ERROR` is a failed page, not the end.
- **arXiv queries** with a `:` are sent as written; others are searched as `all:` words joined by AND. An empty page before the reported total is a failed page, not the end, and isn't saved, so `lit resume` asks again.
- **Strand ids** can't be the names lit logs its own calls under (`verify`, `abstracts`, `ingest`, `lookup`, `merge`, `link`, `status`, `search`, `resume`, `init`, `setup`, `fetch`, `find`, `inbox`); `plan.md` is refused with the line.
- **Types** are mapped from each source's own list onto lit's (article, book, book-chapter, report, dissertation, preprint, conference-paper, dataset, review, other); an unusual type becomes `other`.

## Records and papers

- **The same-paper rules**, in order: DOI, OpenAlex id, PMID, arXiv id (lower case, without `arXiv:` or a version), known key, then the title.
- **The title rule** joins records whose normalized titles match and are longer than 25 characters, when the first authors' surnames agree wherever both records name one and the year fits: a published record's within one of every published record already in the paper (of its preprints when it has only those), a preprint's within one of every record there. So published records don't chain (2010, 2011 and 2012 make two papers), and a 2019 preprint doesn't keep a 2021 published record from joining its 2021 version; a preprint arriving by title alone joins only a paper whose every year is within one of its own. It errs toward keeping records apart, since a wrong merge can't be undone: the same paper listed under two first authors, or with years further apart, stays two papers until `lit link` joins them. Two papers sharing a long, generic title, in adjacent years and with no first author named, can still merge. `lit link --distinct` keeps a pair apart for good, also after one of them merges into a third paper, and must come before the record that would link them.
- **Papers never split:** a wrong merge stays. Mark the pair distinct early, or start a new run.
- **Possible versions** are suggested only for selected or known papers. A word counts as distinctive when it is in no more than 5% of the run's titles (and in no more than 2 titles in a run under 40), so a small run suggests little.
- **Disagreements** compare titles, first authors and author counts across every record, preprints included, so a preprint whose title changed on publication is listed.
- **Retractions** come from OpenAlex's `is_retracted`, PubMed's publication types and Crossref's `updated-by` (a notice without a DOI still flags the paper); `updated-by` is read for known papers in `verify` (and for selected papers in `fetch`, from lit 0.2.0).
- **Records of source `known` or `web`** join papers only through a known key, never by DOI, id or title. An agent's unverified find that is really a strand's paper stays a separate paper until `lit link` merges them.

## Verify

- **Resolved** means `verified`, or `partial` through the row's own DOI. A `partial` from a search (Crossref's `query.bibliographic` or an OpenAlex search) is kept apart: the candidate becomes a paper of its own, the row keeps its unverified paper, and `recall.md` names the candidate and the fields that differ, to join with `lit link`. A `mismatch` or `not found` row becomes an unverified paper too.
- **Short titles:** by the citation rule, a candidate title of fewer than 3 words is `partial` at most, since a generic title appears in many citations.
- **A row with a title but no first author** is at best `partial` ("the entry has no authors").
- **A later verify** asks the indexes again only for rows that changed (a DOI added, a title corrected); unchanged rows are answered from the saved responses.
- **A lookup that gets no answer** (an error, a block, a timeout, a 4xx other than 404, a refused key, or `LIT_NO_NETWORK`) leaves its row unwritten and unsettled: the row is queued as a failure, the command exits 2, and `lit resume` or the next `lit verify` tries it again. A 404 or an empty result is an answer, and makes `not found`.

## Web strands

- **Agent files** must be inside the run folder (`agents/`); `lit ingest` refuses others.
- **Only `verified`** by the citation rule confirms an agent's find; anything less becomes a `web` record, flagged `unverified`, with its URL. A find whose lookup gets no answer writes nothing: its file is queued as a failure (exit 2).
- **A DOI in a find's URL** loses its `?query`, `#fragment` and a trailing `.pdf`; when OpenAlex finds nothing for it, the citation's title is searched instead.
- **Agents' status lines** are logged with the outcomes `ok` (found), `not-found` (nothing) and `deferred` (not searched), the agent's own word kept as `agent_status`. A file ingested again counts its status line once in `status.md`.

## The reference lookup

- **Its cache** is `~/.cache/lit/bib_lookup` (`LIT_CACHE_DIR`), copied once from the kit's old cache when lit's is empty.
- **The contact email**, when set in lit's settings, goes to OpenAlex as `mailto` on the lookup's calls too.
- **A crash inside lit** (a broken install, a bug) exits 2 with one line, `check_bib: ERROR: the lookup failed: <type>: <message>`, never 1, which means a cited entry is wrong. A folder lit can't read (`LIT_HOME`, the plugin cache) counts as not there.
