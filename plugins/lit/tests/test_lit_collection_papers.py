"""The collection as papers (collection spec §2.3): records grouped by identifiers, never by title or ISBN; a notice
joining only by its own DOI; `link` and `distinct`; the key rule, the same on every computer and whatever the order the
events came in; a key that changes; a run's absorbed lit IDs; and the identifiers every command accepts."""
import random

import pytest

from collection_kit import A, B, event, rec, seen
from lit_collection_papers import View, parse_identifier
from lit_paths import LitError

RUN = "notes/lit/searches/run"


def shape(view) -> dict:
    """What every computer must agree on: each paper's key, identifiers, records, sightings and files."""
    return {k: (tuple(p.identifiers), tuple((r["source"], r["source_id"]) for r in p.records),
                tuple(sorted((s.project["name"], s.run, s.lit_id) for s in p.sightings)), tuple(p.files))
            for k, p in view.papers.items()}


def relabelled(events, computer="c-0000000b") -> list[dict]:
    return [{**e, "id": f"{computer}:{e['id'].rsplit(':', 1)[1]}"} for e in events]


def same_whatever_the_order(events) -> dict:
    """The papers of these events, checked to be the same over three shuffles and as another computer's."""
    want = shape(View(events))
    for n in range(3):
        mixed = list(events)
        random.Random(n).shuffle(mixed)
        assert shape(View(mixed)) == want
    assert shape(View(relabelled(events))) == want
    return want


def test_records_join_by_identifier_not_by_title_or_isbn():
    events = [seen(A, lit_id="W0001", records=[rec("openalex", "W9001", doi="10.5555/w.1")]),
              seen(B, lit_id="W0007", records=[rec("crossref", "10.5555/w.1", doi="10.5555/w.1")])]
    papers = same_whatever_the_order(events)
    assert list(papers) == ["doi:10.5555/w.1"]
    assert len(View(events).papers["doi:10.5555/w.1"].sightings) == 2

    title = "An invented study of widgets in small towns"
    events = [seen(A, lit_id="W0001", records=[rec("openalex", "W9001", title=title, doi="10.5555/w.1")]),
              seen(B, lit_id="W0001", records=[rec("openalex", "W9002", title=title, doi="10.5555/w.2")])]
    assert sorted(same_whatever_the_order(events)) == ["doi:10.5555/w.1", "doi:10.5555/w.2"]

    chapter = {"title": "A chapter on widgets", "isbn": "9780000000001", "authors": ["Jane Doe"], "year": 2019}
    events = [seen(A, lit_id="W0001", records=[{"source": "crossref", "source_id": "chapter-1", "fields": chapter}]),
              seen(B, lit_id="W0001", records=[{"source": "crossref", "source_id": "chapter-2", "fields": chapter}])]
    assert sorted(same_whatever_the_order(events)) == [f"run:proj-a/{RUN}/W0001", f"run:proj-b/{RUN}/W0001"]


def test_a_notice_joins_only_by_its_own_doi():
    article = rec("openalex", "W9001", doi="10.5555/w.1", pmid="77")
    notice = rec("crossref", "10.5555/n.1", doi="10.5555/n.1", pmid="77", update_to=["10.5555/w.1"],
                 title="Correction: invented widget study")
    events = [seen(A, lit_id="W0001", records=[article]), seen(A, lit_id="W0002", records=[notice])]
    assert sorted(same_whatever_the_order(events)) == ["doi:10.5555/n.1", "doi:10.5555/w.1"]

    again = {"source": "openalex", "source_id": "W9050", "fields": {"title": "Correction", "doi": "10.5555/n.1",
                                                                    "openalex": "W9050"}}
    events.append(seen(B, lit_id="W0003", records=[again]))
    papers = same_whatever_the_order(events)
    assert sorted(papers) == ["doi:10.5555/n.1", "doi:10.5555/w.1"]
    view = View(events)
    assert {r["source_id"] for r in view.papers["doi:10.5555/n.1"].records} == {"10.5555/n.1", "W9050"}
    assert view.paper_of("pmid:77").key == "doi:10.5555/w.1"
    assert view.paper_of("doi:10.5555/n.1").key == "doi:10.5555/n.1"


def test_link_and_distinct_whatever_the_order():
    one = seen(A, lit_id="W0001", records=[rec("openalex", "W9001", doi="10.5555/w.1")])
    two = seen(A, lit_id="W0002", records=[rec("openalex", "W9002", doi="10.5555/w.2")])
    linked = [one, two, event("link", a="doi:10.5555/w.1", b="doi:10.5555/w.2")]
    assert list(same_whatever_the_order(linked)) == ["doi:10.5555/w.1"]

    shared = [seen(A, lit_id="W0001", records=[rec("openalex", "W9001", doi="10.5555/w.1", pmid="77")]),
              seen(A, lit_id="W0002", records=[rec("crossref", "10.5555/w.2", doi="10.5555/w.2", pmid="77")])]
    assert list(same_whatever_the_order(shared)) == ["doi:10.5555/w.1"]
    apart = shared + [event("distinct", a="doi:10.5555/w.2", b="doi:10.5555/w.1")]
    assert sorted(same_whatever_the_order(apart)) == ["doi:10.5555/w.1", "doi:10.5555/w.2"]

    later_distinct = [one, two, event("link", at=10, a="doi:10.5555/w.1", b="doi:10.5555/w.2"),
                      event("distinct", at=20, a="doi:10.5555/w.2", b="doi:10.5555/w.1")]
    assert sorted(same_whatever_the_order(later_distinct)) == ["doi:10.5555/w.1", "doi:10.5555/w.2"]
    later_link = [one, two, event("distinct", at=10, a="doi:10.5555/w.1", b="doi:10.5555/w.2"),
                  event("link", at=20, a="doi:10.5555/w.2", b="doi:10.5555/w.1")]
    assert list(same_whatever_the_order(later_link)) == ["doi:10.5555/w.1"]


def test_the_key_rule_with_several_dois():
    article = rec("openalex", "W9001", doi="10.5555/z.9", pmid="55")
    pre = rec("crossref", "10.48550/arxiv.2101.00001", doi="10.48550/arxiv.2101.00001", type="preprint", pmid="55")
    events = [seen(A, lit_id="W0001", records=[article]), seen(B, lit_id="W0004", records=[pre])]
    assert list(same_whatever_the_order(events)) == ["doi:10.5555/z.9"]
    assert list(same_whatever_the_order([events[1]])) == ["doi:10.48550/arxiv.2101.00001"]

    no_doi = [seen(A, lit_id="W0001", records=[rec("openalex", "W9002", pmid="77")])]
    assert list(same_whatever_the_order(no_doi)) == ["openalex:W9002"]
    pmid_only = [seen(A, lit_id="W0001", records=[rec("pubmed", "77", pmid="77")])]
    assert list(same_whatever_the_order(pmid_only)) == ["pmid:77"]

    mine = [seen(A, lit_id="W0001", records=[article], by="c-00000001"),
            seen(B, lit_id="W0004", records=[pre], by="c-00000001")]
    theirs = [seen(A, lit_id="W0001", records=[article], by="c-00000002", at=5),
              seen(B, lit_id="W0004", records=[pre], by="c-00000002", at=5)]
    assert list(View(mine).papers) == list(View(theirs).papers) == list(View(mine + theirs).papers)


def test_a_key_changes_and_no_stored_key_goes_stale():
    events = [seen(A, lit_id="W0001", records=[rec("pubmed", "77", pmid="77")])]
    assert list(View(events).papers) == ["pmid:77"]
    events.append(seen(B, lit_id="W0002", records=[rec("openalex", "W9003", doi="10.5555/w.3", pmid="77")]))
    view = View(events)
    assert list(view.papers) == ["doi:10.5555/w.3"]
    assert view.paper_of("pmid:77").key == "doi:10.5555/w.3"
    assert view.paper_of("pmid:77") is view.paper_of("openalex:W9003")


def test_a_run_s_absorbed_ids_are_followed():
    r = rec("openalex", "W9001", doi="10.5555/w.1")
    events = [seen(A, lit_id="W0012", records=[r], at=0),
              seen(A, lit_id="W0005", records=[r], absorbed=["W0012"], at=10)]
    view = View(events)
    assert [s.lit_id for s in view.sightings] == ["W0005"]
    assert [s.lit_id for s in view.paper_of("doi:10.5555/w.1").sightings] == ["W0005"]
    assert view.paper_of(f"run:proj-a/{RUN}/W0005").key == "doi:10.5555/w.1"


def test_records_of_a_strand_from_the_collection_join_by_their_fields():
    events = [seen(A, lit_id="W0001", records=[rec("openalex", "W9001", doi="10.5555/w.1")]),
              seen(B, lit_id="W0002", records=[{"source": "collection", "source_id": "doi:10.5555/w.1",
                                               "fields": {"title": "Invented", "doi": "10.5555/w.1"}}])]
    papers = same_whatever_the_order(events)
    assert list(papers) == ["doi:10.5555/w.1"]
    assert {r["source"] for r in View(events).papers["doi:10.5555/w.1"].records} == {"openalex", "collection"}


def test_identifiers_are_parsed():
    for text in ("10.5555/W.1", "https://doi.org/10.5555/w.1", "doi:10.5555/w.1"):
        assert parse_identifier(text) == "doi:10.5555/w.1"
    for text in ("https://openalex.org/W9001", "openalex:w9001"):
        assert parse_identifier(text) == "openalex:W9001"
    assert parse_identifier("pmid:77") == "pmid:77"
    assert parse_identifier("arxiv:2101.00001v2") == "arxiv:2101.00001"
    sha = "AB" * 32
    assert parse_identifier(sha) == f"sha256:{sha.lower()}"
    assert parse_identifier(f"sha256:{sha}") == f"sha256:{sha.lower()}"
    assert parse_identifier(f"file:{'c' * 64}") == f"file:{'c' * 64}"
    assert parse_identifier("run:proj-a/x/W0001") == "run:proj-a/x/W0001"
    for text in ("W0012", "hello"):
        with pytest.raises(LitError, match="not an identifier"):
            parse_identifier(text)
