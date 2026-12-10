"""lit verify (lit spec §5.3). Each known.csv row is resolved by its DOI (OpenAlex), else Crossref's
query.bibliographic on its citation, else an OpenAlex search on its title or its citation's first 300 characters.
A row with a title is judged by the kit's judge() (title, first author, year), its DOI's record with another title
being a mismatch; a row with only a citation by the citation rule, except its DOI's record, judged by first author
and year (the citation may describe the paper). A titled row's DOI verdict stands: a `verified` or `partial` ends
its calls, and a `mismatch` is replaced only by a search's `verified`. An untitled row's is provisional: the searches
still run, and a search's `verified` of another paper replaces it. `verified`, or `partial` through
the row's own DOI, resolves the row: its record joins the store with the row's key, and so does Crossref's record of
its DOI (for updated-by). A `partial` from a search (Crossref or OpenAlex) doesn't join, because generic titles match
too much (lit spec §1): its record becomes a paper of its own, which recall.md names so a person can join the two with
`lit link`. Every row also gets a record of source `known` holding its verdict, flagged `unverified` when nothing
resolved it, so every row is a paper, once each step has answered: a 404 or an empty result is an answer, but a call
that failed (an error, a block, a timeout, another 4xx, a refused key, LIT_NO_NETWORK) is not, so its row writes
nothing, isn't settled, and is queued as a failure (exit 2). A deferred row waits for the queue and writes nothing."""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lit_crossref  # noqa: E402
import lit_merge  # noqa: E402
import lit_openalex  # noqa: E402
import lit_plan  # noqa: E402
from lit_http import Deferred, Stopped  # noqa: E402
from lit_match import (CITATION_YEAR_RE, RANK, SUFFIXES, as_work, citation_verdict, fold, judge,  # noqa: E402
                       surname, title_in_citation)

VERDICTS = ("verified", "partial", "mismatch", "not found", "deferred", "failed")
BY_DOI = "judged by DOI, author and year (the row has no title)"
DOI_ELSEWHERE = "the row's DOI points to another paper"
HOLDS_TITLE = "the citation holds the record's title"
DOI_MAYBE = "the row's DOI may point to another paper"


def judge_row(row: dict, cand: dict, how: str) -> tuple[str | None, list[str]]:
    """judge_by_rules, and a note when a row typed book or book-chapter is judged against an article (the verdict
    stands)."""
    verdict, differs = judge_by_rules(row, cand, how)
    kind = cand["fields"].get("type")
    if verdict and row["type"] in ("book", "book-chapter") and kind == "article":
        differs = differs + [f"type differs ({row['type']} vs article)"]
    return verdict, differs


def judge_by_rules(row: dict, cand: dict, how: str) -> tuple[str | None, list[str]]:
    """(verdict, what differs) for one candidate record, or (None, []) when it isn't the row's paper. A row with a
    title: judge(); its DOI's record with another title (judge()'s title test) is a mismatch, even by the same author
    in the same year: the classic wrong DOI. A row without a title: its DOI's record by first author and year, a
    search's by the citation rule."""
    if row["title"]:
        ref = {"title": row["title"], "authors": [row["first_author"]] if row["first_author"] else [],
               "first_author": row["first_author"], "year": row["year"], "editors_only": False}
        j = judge(ref, as_work(cand["fields"]), "doi" if how == "doi" else "title")
        if j is None:
            return None, []
        if how == "doi" and not j["title_agrees"]:
            return "mismatch", [f"the DOI's record has another title: “{j['record']['title']}”", DOI_ELSEWHERE]
        return j["verdict"], j["reasons"] + j["notes"]
    if how != "doi":
        return citation_verdict(row["citation"], cand["fields"]) or (None, [])
    return by_author_and_year(row, cand["fields"])


def _words(name: str, umlauts: bool) -> list[str]:
    return [w for w in (t.strip(".") for t in fold(name, umlauts).split()) if w]


def surname_agrees(name: str, record_name: str) -> bool:
    """verify's author compare: the row's surname against the record's, never a given name (the lookup's
    author_agrees takes any word of the record's name, so "Thomas, K." would match Thomas Piketty). The row's surname
    is the part before its comma, or its first word when the rest are initials (Doe J, Doe JM), or its last word; its
    last word is compared (van der Berg, J.: berg). The record's family words are those before its comma, or every
    word but the first (Jan van der Berg, Gabriel García Márquez). ä, ö and ü also match ae, oe and ue."""
    if "," in name:
        part = name.split(",")[0]
    else:
        tokens = [t for t in name.split() if fold(t).strip(".") not in SUFFIXES]
        if not tokens:
            return False
        initials = len(tokens) > 1 and all(re.fullmatch(r"[A-Z]{1,2}\.?|[A-Za-z]\.", t) for t in tokens[1:])
        part = tokens[0] if initials else tokens[-1]
    for umlauts in (False, True):
        mine = _words(part, umlauts)
        theirs = _words(record_name.split(",")[0], umlauts) if "," in record_name else _words(record_name, umlauts)
        family = theirs if "," in record_name or len(theirs) < 2 else theirs[1:]
        if mine and mine[-1] in family:
            return True
    return False


def named(citation: str, name: str) -> bool:
    """Whether a name's surname is a whole word of the citation ("Doerr" doesn't name Doe)."""
    sur = surname(name)
    return bool(sur) and re.search(rf"(?<!\w){re.escape(sur)}(?!\w)", fold(citation or "")) is not None


def author_check(row: dict, fields: dict) -> bool | None:
    """The DOI record's first author against a row without a title: its first_author, surname against surname; when
    empty, the record's surname in the citation, which can only confirm. None when it can't be checked."""
    authors = fields.get("authors") or []
    if not authors or not authors[0]:
        return None
    if row["first_author"]:
        return surname_agrees(row["first_author"], authors[0])
    return True if named(row["citation"], authors[0]) else None


def by_author_and_year(row: dict, fields: dict) -> tuple[str, list[str]]:
    """The record of the DOI of a row with no title (its citation may describe the paper rather than hold its title).
    The author: author_check (the row's first_author, surname against surname; when empty, the record's surname as
    a whole word of the citation, which can only confirm). The
    year: within one of the row's year; when the row has none, of a year in the citation. Both agree: verified. A
    filled first_author that disagrees: mismatch, whatever the year (another author's paper). The year alone
    disagreeing: partial when the author agrees (online and print years differ), mismatch when the author is unknown.
    Otherwise (the author or the year agrees, or nothing can be checked): partial. A wrong join can't be undone and a
    mismatch lets the searches run; but a mismatch is partial when the citation holds the record's title (80% of 3
    or more title words), since the title and the DOI agree (lit spec §5.3)."""
    cite = fold(row["citation"] or "")
    authors = fields.get("authors") or []
    first = authors[0] if authors else ""
    author = author_check(row, fields)
    years = [row["year"]] if row["year"] else [int(y) for y in CITATION_YEAR_RE.findall(cite)]
    year = fields.get("year")
    year_ok = None if not (year and years) else any(abs(int(year) - y) <= 1 for y in years)
    differs = ([f"first author {first}"] if author is False else []) + ([f"year {year}"] if year_ok is False else [])
    other = author is False or (author is None and year_ok is False)          # another author's, or nothing agrees
    verdict = "verified" if author and year_ok else "mismatch" if other else "partial"
    share, n = title_in_citation(row["citation"], fields.get("title"))
    if verdict == "mismatch" and author is not False and share >= 0.8 and n >= 3:
        verdict, differs = "partial", differs + [HOLDS_TITLE]
    return verdict, differs + [BY_DOI]


def steps(client, row: dict):
    """(how, candidates, the record OpenAlex answered the row's DOI with when it carries another DOI) for each step in
    order; lazy, so a step that resolves the row ends its calls. OpenAlex can merge a work with another (a book with a
    review of it): a record whose DOI isn't the row's, nor one of its version DOIs, isn't the row's DOI record, and
    Crossref's record of the row's DOI, if any, stands in for it."""
    if row["doi"]:
        rec, other = lit_openalex.by_doi(client, row["doi"], "verify", strict=True), None
        if rec and rec["fields"].get("doi") and not answers(rec["fields"], row["doi"]):
            rec, other = lit_crossref.by_doi(client, row["doi"], "verify", strict=True), rec
        yield "doi", [rec] if rec else [], other
    yield "crossref", lit_crossref.bibliographic(client, row["citation"] or row["title"], "verify", strict=True), None
    yield "openalex", lit_openalex.search_title(client, row["title"] or row["citation"][:300], "verify",
                                                strict=True), None


ARXIV_DOI = "10.48550/arxiv."


def answers(fields: dict, doi: str) -> bool:
    """Whether a record answers for this DOI: its own DOI, one of its version DOIs (compared in lower case), or, for
    an arXiv DOI (10.48550/arxiv.<id>), its arXiv id: OpenAlex answers a preprint's DOI with its published version,
    and Crossref holds no arXiv DOIs to check it against."""
    doi = doi.lower()
    if doi in {str(d).lower() for d in [fields.get("doi"), *(fields.get("version_dois") or [])] if d}:
        return True
    return doi.startswith(ARXIV_DOI) and bool(fields.get("arxiv")) and \
        lit_merge.arxiv_key(fields["arxiv"]) == lit_merge.arxiv_key(doi.removeprefix(ARXIV_DOI))


def known_record(row: dict, verdict: str, differs: list[str], rec_id: str | None, how, cand,
                 candidate_record: str | None = None, other_doi: str | None = None) -> dict:
    fields = {"title": row["title"], "citation": row["citation"], "doi": row["doi"], "year": row["year"],
              "type": row["type"], "authors": [row["first_author"]] if row["first_author"] else None}
    return {"source": "known", "source_id": row["key"], "flags": [] if rec_id else ["unverified"],
            "fields": {k: v for k, v in fields.items() if v not in (None, "", [])},
            "verify": {"verdict": verdict, "differs": differs, "record": rec_id, "by": how,
                       "candidate": cand["fields"].get("title") if cand else None,
                       "candidate_record": candidate_record, "other_doi": other_doi}}


def joins(best) -> bool:
    """`verified`, or `partial` through the row's DOI: the candidate is the row's paper."""
    return best is not None and (best[0] == "verified" or (best[0] == "partial" and best[3] == "doi"))


def same_record(a: dict, b: dict) -> bool:
    """Whether two records' fields name the same paper by DOI or OpenAlex id."""
    return any(a.get(k) and str(a[k]).lower() == str(b.get(k) or "").lower() for k in ("doi", "openalex"))


def pick(row: dict, cands: list[dict], how: str):
    """(verdict, differs, candidate, how) for one step's best candidate, or None."""
    best = None
    for cand in cands:
        verdict, differs = judge_row(row, cand, how)
        if verdict and (best is None or RANK[verdict] > RANK[best[0]]):
            best = (verdict, differs, cand, how)
    return best


def cited_elsewhere(row: dict, cands: list[dict], how: str, doi_rec: dict):
    """A search's candidate for another paper than the DOI's record whose title words pass in the citation and whose
    author the citation names (the citation rule's partial with its author confirmed), or None."""
    for cand in cands:
        if same_record(cand["fields"], doi_rec["fields"]):
            continue
        verdict, differs = judge_row(row, cand, how)
        authors = cand["fields"].get("authors") or []
        if verdict == "partial" and authors and named(row["citation"], authors[0]):
            return verdict, differs, cand, how
    return None


def verify_row(store, client, row: dict) -> str:
    """Resolve and judge one row, then write its records. Raises Deferred or Stopped (work: this row) before
    writing. A titled row's DOI verdict stands, unless it is a mismatch (the DOI may be wrong) and a search verifies
    another paper. An untitled row's is provisional: the searches still run, and a search's verified replaces it,
    noting that the row's DOI points to another paper, or, when it verifies the DOI's own record, makes it verified.
    An untitled row's DOI partial whose author couldn't be checked doesn't join when a search finds another paper
    whose title and author the citation holds: that candidate is kept apart, and the row's DOI may point to it."""
    try:
        doi_res = verified = from_search = elsewhere = answered = None
        for how, cands, other in steps(client, row):
            if how == "doi":
                doi_res, answered = pick(row, cands, how), other
                if doi_res and row["title"] and joins(doi_res):
                    break                                        # a titled row's DOI verdict stands
                continue
            if answered:                                         # the record OpenAlex mistook for the DOI's
                cands = [c for c in cands if not same_record(c["fields"], answered["fields"])]
            if doi_res:                                          # the DOI's own record first, if a search lists it
                cands = sorted(cands, key=lambda c: not same_record(c["fields"], doi_res[2]["fields"]))
            got = pick(row, cands, how)
            if got and got[0] == "verified":
                verified = got
                break                                            # the row's paper: no further calls
            if got and (from_search is None or RANK[got[0]] > RANK[from_search[0]]):
                from_search = got
            if doi_res and not row["title"] and elsewhere is None:
                elsewhere = cited_elsewhere(row, cands, how, doi_res[2])
        if doi_res is None:
            best = verified or from_search                     # the searches decide
        elif verified and same_record(verified[2]["fields"], doi_res[2]["fields"]):
            best = (verified[0], verified[1], doi_res[2], "doi")
        elif verified:
            best = (verified[0], verified[1] + [DOI_ELSEWHERE], verified[2], verified[3])
        elif elsewhere and doi_res[0] == "partial" and author_check(row, doi_res[2]["fields"]) is None:
            best = (elsewhere[0], elsewhere[1] + [DOI_MAYBE], elsewhere[2], elsewhere[3])
        else:
            best = doi_res
        found = [best[2]] if joins(best) else []
        doi = found[0]["fields"].get("doi") if found else None
        if doi and found[0]["source"] != "crossref":
            notice = lit_crossref.by_doi(client, doi, "verify", strict=True)      # its updated-by (lit spec §5.4)
            found += [notice] if notice else []
    except (Deferred, Stopped) as d:
        d.work = {"command": "verify", "key": row["key"]}
        raise
    ids = store.add_records(found, known=row["key"]) if found else []
    verdict, differs, cand, how = best or ("not found", [], None, None)
    other_doi = answered["fields"]["doi"] if answered else None
    differs = differs + [f"OpenAlex answered the row's DOI with another DOI ({other_doi})"] if other_doi else differs
    apart = store.add_records([cand])[0] if verdict == "partial" and not ids else None   # a search's partial
    store.add_records([known_record(row, verdict, differs, ids[0] if ids else None, how, cand, apart, other_doi)],
                      known=row["key"])
    return verdict


def verify(store, client, plan: dict) -> None:
    counts: Counter = Counter()
    for row in lit_plan.read_known(store.run / "known.csv"):
        try:
            counts[verify_row(store, client, row)] += 1
        except Deferred as d:
            store.defer(d)
            counts["deferred"] += 1
        except Stopped as s:
            store.defer(s)
            counts["failed"] += 1
            print(f"verify: {row['key']}: no answer from {s.service} ({s.reason}); queued for lit resume")
        else:
            store.settle({"command": "verify", "key": row["key"]})
    lit_merge.report(lit_merge.merge(store))
    print("verify: " + ", ".join(f"{counts[v]} {v}" for v in VERDICTS))


def resume(store, client, plan: dict, work: dict) -> None:
    row = next((r for r in lit_plan.read_known(store.run / "known.csv") if r["key"] == work["key"]), None)
    if row is None:
        print(f"lit: the queued verify of {work['key']} was dropped: the key is no longer in known.csv",
              file=sys.stderr)
        return
    print(f"verify: {row['key']}: {verify_row(store, client, row)}")
