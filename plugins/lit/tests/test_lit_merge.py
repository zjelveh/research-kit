"""Papers from records (lit spec §5.4): the same-paper rules, stable IDs, merges, --distinct, notices, fields,
versions, disagreements, retractions, possible versions and `lit link`."""
import csv
import random
import time
from collections import Counter
from itertools import combinations

import pytest

import lit_cli
import lit_merge
from lit_fake import make_run
from lit_match import surname, title_words
from lit_store import Store

T = "An Invented Study of Widgets in Small Towns"                        # longer than 25 characters


def rec(source, sid, **f):
    return {"source": source, "source_id": sid, "fields": f}


@pytest.fixture
def run(tmp_path):
    return make_run(tmp_path)


def papers(store):
    return {w: row["records"].split() for w, row in store.works().items()}


def row_of(store, w="W0001"):
    return store.works()[w]


@pytest.mark.parametrize("a,b", [
    (dict(doi="10.1/a"), dict(doi="10.1/A")),
    (dict(openalex="W5"), dict(openalex="W5")),
    (dict(pmid="77"), dict(pmid="77")),
    (dict(title=T, year=2019), dict(title=T.upper() + "!", year=2020)),
])
def test_each_same_paper_rule(run, a, b):
    with Store.open(run, "merge") as store:
        store.add_records([rec("openalex", "W1", **a), rec("crossref", "x", **b)])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"]}


@pytest.mark.parametrize("a,b", [
    (dict(title="Widgets in Towns", year=2019), dict(title="Widgets in Towns", year=2019)),   # 16 characters
    (dict(title=T, year=2019), dict(title=T, year=2021)),
    (dict(title=T, year=2019), dict(title=T)),
])
def test_short_titles_or_years_apart_stay_apart(run, a, b):
    with Store.open(run, "merge") as store:
        store.add_records([rec("openalex", "W1", **a), rec("crossref", "x", **b)])
        lit_merge.merge(store)
        assert len(store.works()) == 2


def test_ids_are_stable_and_a_record_that_joins_two_papers_merges_them(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a"), rec("pubmed", "77", pmid="77"),
                           rec("s2", "p", title=T, year=2019)])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001"], "W0002": ["R00002"], "W0003": ["R00003"]}
        lit_merge.merge(store)
        assert list(store.works()) == ["W0001", "W0002", "W0003"]              # stable across reruns
        store.add_records([rec("openalex", "W9", doi="10.1/a", pmid="77")])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002", "R00004"], "W0003": ["R00003"]}
        assert store.resolve("W0002") == "W0001"
    (row,) = list(csv.DictReader((run / "retired.csv").open()))
    assert (row["id"], row["merged_into"], row["why"]) == ("W0002", "W0001", "same PMID 77")


def test_papers_never_split(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("openalex", "W1", doi="10.1/a"), rec("crossref", "10.1/a", doi="10.1/a")])
        lit_merge.merge(store)
        store.add_records([rec("openalex", "W1", doi="10.1/b")])               # its DOI changed upstream
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"]}


def test_distinct_pairs_are_never_merged_and_the_record_is_listed(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a"), rec("pubmed", "77", pmid="77")])
        lit_merge.merge(store)
        store.add_distinct("W0001", "W0002")
        store.add_records([rec("openalex", "W9", doi="10.1/a", pmid="77")])
        result = lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00003"], "W0002": ["R00002"]}
        assert result["blocked"] == [{"record": "R00003", "papers": ["W0001", "W0002"], "why": "same PMID 77"}]
        assert lit_merge.group(store).blocked == result["blocked"]             # what status.md lists


def test_a_notice_is_never_merged_into_its_paper(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a", title=T, year=2019),
                           rec("crossref", "10.1/n", doi="10.1/n", title=T, year=2019, update_to=["10.1/a"]),
                           rec("openalex", "W7", doi="10.1/n")])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001"], "W0002": ["R00002", "R00003"]}


def test_a_paper_that_retired_csv_names_folds_into_its_kept_paper(run):
    """A crash between `lit link`'s two writes leaves the retired paper in works.csv; merge and the views fold it."""
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", f"10.1/{x}", doi=f"10.1/{x}") for x in "ab"])
        lit_merge.merge(store)
        store.retire("W0002", "W0001", "lit link")
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"]} and store.next_work_number() == 3


def test_known_and_web_records_join_only_through_a_known_key(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("known", "seed", title=T, doi="10.1/a", year=2019)], known="seed")
        store.add_records([rec("web", "h1", citation=T + " (2019)")])
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a", title=T, year=2019)])
        lit_merge.merge(store)
        assert len(store.works()) == 3
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a")], known="seed")
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00003"], "W0002": ["R00002"]}


def test_lit_merge_command(run, capsys):
    with Store.open(run, "search") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a"), rec("openalex", "W1", doi="10.1/a")])
    assert lit_cli.main(["merge", str(run)]) == 0
    assert "papers: 1 from 2 records" in capsys.readouterr().out


def test_the_published_version_first_then_the_most_complete(run):
    with Store.open(run, "merge") as store:
        store.add_records([
            rec("arxiv", "2101.00007", title="Widgets in Towns", year=2020, authors=["Jane Doe", "Rob Roe"],
                type="preprint", preprint=True, version_dois=["10.1/pub"], abstract="a" * 90),
            rec("crossref", "10.1/pub", doi="10.1/pub", title="Widgets in Towns", year=2021, type="article",
                venue="Town Studies", authors=["Jane Doe", "Rob Roe"]),
            rec("s2", "p1", doi="10.1/pub", title="Widgets in towns", year=2021, venue="Town Studies")])
        lit_merge.merge(store)
        row = row_of(store)
    assert row["records"] == "R00001 R00002 R00003"
    assert (row["title"], row["title_source"], row["year"], row["year_source"]) == \
        ("Widgets in Towns", "crossref", "2021", "crossref")
    assert (row["authors"], row["abstract_source"], row["doi"]) == ("Jane Doe; Rob Roe", "arxiv", "10.1/pub")
    assert row["versions"] == "R00001 arxiv" and row["disagree"] == "" and row["flags"] == ""


def test_books_keep_isbn_and_edition(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/bk", doi="10.1/bk", type="book", isbn="978-0-00-000000-1",
                               edition="2")])
        lit_merge.merge(store)
        assert (row_of(store)["isbn"], row_of(store)["edition"]) == ("978-0-00-000000-1", "2")


def test_disagreements_list_each_sources_value(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("openalex", "W1", doi="10.1/a", year=2019, venue="Town Studies",
                               authors=["Jane Doe"], title=T),
                           rec("crossref", "10.1/a", doi="10.1/a", year=2020, venue="Town Studies (Online)",
                               authors=["Rob Roe", "Jane Doe"], title=T)])
        lit_merge.merge(store)
        assert row_of(store)["disagree"] == (
            "year: openalex R00001 2019, crossref R00002 2020; venue: openalex R00001 Town Studies, crossref R00002 "
            "Town Studies (Online); first author: openalex R00001 Jane Doe, crossref R00002 Rob Roe; author count: "
            "openalex R00001 1, crossref R00002 2")


def test_retraction_kinds(run):
    with Store.open(run, "merge") as store:
        store.add_records([
            rec("crossref", "10.1/a", doi="10.1/a", updated_by=[{"kind": "retraction", "doi": "10.1/n"},
                                                                {"kind": "Expression-of-Concern", "doi": "10.1/e"},
                                                                {"kind": "new_version", "doi": "10.1/v"}]),
            rec("openalex", "W2", doi="10.1/b", is_retracted=True)])
        lit_merge.merge(store)
        assert row_of(store)["retraction"] == "retraction 10.1/n; expression_of_concern 10.1/e"
        assert row_of(store, "W0002")["retraction"] == "retraction (openalex)"


def test_unverified_papers_and_a_citation_for_a_title(run):
    with Store.open(run, "merge") as store:
        store.add_records([{**rec("known", "seed", citation="Doe (2019) Widgets in towns"), "flags": ["unverified"]}],
                          known="seed")
        store.add_records([rec("web", "h1", citation="A state report on widgets", url="https://example.org/r.pdf")])
        lit_merge.merge(store)
        r1, r2 = row_of(store), row_of(store, "W0002")
    assert (r1["known"], r1["flags"], r1["title"], r1["title_source"]) == \
        ("seed", "unverified", "Doe (2019) Widgets in towns", "known citation")
    assert r2["flags"] == "unverified" and r2["title_source"] == "web citation"


def suggest_fixture(store):
    store.add_records(
        [rec("crossref", "10.1/a", doi="10.1/a", title="Widgets, gizmos and sprockets in rural towns",
             authors=["Jane Doe"], year=2015),
         rec("crossref", "10.1/b", doi="10.1/b", title="Sprockets and gizmos in rural towns: new evidence",
             authors=["J. Doe"], year=2019),
         rec("crossref", "10.1/c", doi="10.1/c", title="Gizmos and sprockets in rural towns", authors=["Rob Roe"],
             year=2019)]
        + [rec("crossref", f"10.1/f{i}", doi=f"10.1/f{i}", title=f"Filler paper on topic {i} about towns",
               year=2000) for i in range(60)])
    lit_merge.merge(store)


def test_possible_versions_only_for_selected_or_known_papers(run):
    with Store.open(run, "merge") as store:
        suggest_fixture(store)
        assert row_of(store)["possible_versions"] == ""                        # neither selected nor known
    (run / "selected.txt").write_text("W0001\n")
    with Store.open(run, "merge") as store:
        lit_merge.merge(store)
        assert row_of(store)["possible_versions"] == "W0002"
        assert row_of(store, "W0002")["possible_versions"] == "W0001"
        assert row_of(store, "W0003")["possible_versions"] == ""               # another first author


def test_possible_versions_for_a_known_paper(run):
    with Store.open(run, "merge") as store:
        suggest_fixture(store)
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a")], known="seed")     # W0001 is known, not selected
        lit_merge.merge(store)
        assert row_of(store)["known"] == "seed" and row_of(store)["possible_versions"] == "W0002"


def every_pair(rows, focus, distinct):
    """The rule of possible_versions over every pair of rows, as lit spec §5.4 says it."""
    words = {w: title_words(r["title"]) for w, r in rows.items()}
    limit = max(2, 0.05 * len(rows))
    count = Counter(x for ws in words.values() for x in ws)
    rare = {w: {x for x in ws if count[x] <= limit} for w, ws in words.items()}
    out = {w: set() for w in rows}
    for a, b in combinations(rows, 2):
        names = [surname(rows[w]["authors"].split("; ")[0]) if rows[w]["authors"] else "" for w in (a, b)]
        years = [rows[w]["year"] for w in (a, b)]
        shared, both = rare[a] & rare[b], rare[a] | rare[b]
        if {a, b} & focus and frozenset((a, b)) not in distinct and names[0] and names[0] == names[1] and all(years) \
                and abs(int(years[0]) - int(years[1])) <= 8 and len(shared) >= 2 and len(shared) / len(both) >= 0.5:
            out[a].add(b)
            out[b].add(a)
    return {w: " ".join(sorted(vs)) for w, vs in out.items()}


def some_rows(n, names, rng):
    """Invented rows, about two to a topic: a title has three of its topic's four words, and one that many share."""
    def word(k):
        return "gizmo" + "".join(chr(97 + k // 26 ** i % 26) for i in range(4))

    def title():
        topic = rng.randrange(n // 2)
        return " ".join([*rng.sample([word(4 * topic + i) for i in range(4)], 3), rng.choice(["towns", "widgets"])])
    return {f"W{i:04d}": {"title": title(), "title_source": "crossref", "possible_versions": "",
                          "authors": rng.choice(names), "year": rng.choice(["", "2001", "2008", "2012", "2019"])}
            for i in range(1, n + 1)}


def test_possible_versions_are_those_of_every_pair_compared():
    rng = random.Random(7)
    names = ["Jane Doe; Rob Roe", "J. Doe", "Rob Roe", "Zo\u00eb Doe", "Ann de la Poe", ""]
    found = 0
    for _ in range(5):
        rows = some_rows(150, names, rng)
        focus = set(rng.sample(sorted(rows), 60)) | {"W9999"}
        want = every_pair(rows, focus, set())
        first = next((frozenset((w, v.split()[0])) for w, v in want.items() if v), None)
        distinct = {first} if first else set()
        want = every_pair(rows, focus, distinct)
        lit_merge.possible_versions(rows, focus, distinct)
        assert {w: r["possible_versions"] for w, r in rows.items()} == want
        found += sum(map(bool, want.values()))
    assert found > 20


def test_possible_versions_of_ten_thousand_papers_take_no_time():
    """A screening can bring half of them forward. Every pair would take tens of seconds."""
    rows = some_rows(10_000, [f"Jane Doe{n}" for n in range(2000)], random.Random(7))
    start = time.monotonic()
    lit_merge.possible_versions(rows, set(sorted(rows)[:5000]), set())
    assert time.monotonic() - start < 5


def test_a_crash_inside_link_leaves_a_state_link_accepts(run, capsys):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", f"10.1/{x}", doi=f"10.1/{x}") for x in "ab"])
        lit_merge.merge(store)
        store.retire("W0002", "W0001", "lit link")             # retired.csv written; works.csv not, as after a crash
    assert lit_cli.main(["link", str(run), "W0002", "W0001"]) == 2
    assert "one paper already" in capsys.readouterr().err


def test_link_merges_keeping_the_lower_id_and_distinct_rejects(run, capsys):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", f"10.1/{x}", doi=f"10.1/{x}") for x in "abc"])
        lit_merge.merge(store)
        rows = store.works()
        rows["W0003"]["retrieval"] = "ok (library)"
        store.write_works(rows)
    assert lit_cli.main(["link", str(run), "W0003", "W0001"]) == 0
    assert lit_cli.main(["link", str(run), "--distinct", "W0001", "W0002"]) == 0
    with Store.open(run, "merge") as store:
        assert papers(store) == {"W0001": ["R00001", "R00003"], "W0002": ["R00002"]}
        assert store.works()["W0001"]["retrieval"] == "ok (library)"
        assert store.distinct() == {frozenset({"W0001", "W0002"})}
    capsys.readouterr()
    assert lit_cli.main(["link", str(run), "W0003", "W0001"]) == 2              # W0003 is W0001 now
    err = capsys.readouterr().err
    assert "W0003 merged into W0001" in err and "one paper already" in err
    assert lit_cli.main(["link", str(run), "W0001", "W0002"]) == 2              # marked distinct
    assert lit_cli.main(["link", str(run), "W0001", "W0099"]) == 2


def test_a_distinct_pair_holds_after_one_of_its_papers_is_retired(run, capsys):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a"), rec("pubmed", "77", pmid="77"),
                           rec("crossref", "10.1/c", doi="10.1/c")])
        lit_merge.merge(store)
    assert lit_cli.main(["link", str(run), "--distinct", "W0001", "W0003"]) == 0
    assert lit_cli.main(["link", str(run), "W0002", "W0003"]) == 0              # W0003 is W0002 now
    capsys.readouterr()
    assert lit_cli.main(["link", str(run), "W0001", "W0003"]) == 2
    assert "were marked as different papers" in capsys.readouterr().err
    with Store.open(run, "merge") as store:
        assert store.distinct() == {frozenset({"W0001", "W0002"})}
        store.add_records([rec("openalex", "W9", doi="10.1/a", pmid="77")])     # would join W0001 and W0002
        result = lit_merge.merge(store)
        assert set(store.works()) == {"W0001", "W0002"}
        assert result["blocked"] == [{"record": "R00004", "papers": ["W0001", "W0002"], "why": "same PMID 77"}]


def test_a_distinct_pair_through_a_retired_id_is_not_suggested_as_versions(run):
    with Store.open(run, "merge") as store:
        suggest_fixture(store)
    assert lit_cli.main(["link", str(run), "--distinct", "W0001", "W0004"]) == 0
    assert lit_cli.main(["link", str(run), "W0002", "W0004"]) == 0              # W0004 is W0002 now
    (run / "selected.txt").write_text("W0001\n")
    with Store.open(run, "merge") as store:
        lit_merge.merge(store)
        assert row_of(store)["possible_versions"] == ""


def test_the_title_rule_does_not_chain_across_years(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("openalex", "W1", title=T, year=2010), rec("crossref", "x", title=T, year=2011),
                           rec("s2", "p", title=T, year=2012)])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"], "W0002": ["R00003"]}


def test_a_title_join_needs_every_year_in_the_paper_within_one(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "x", title=T, year=2011), rec("s2", "p", title=T, year=2012)])
        lit_merge.merge(store)
        store.add_records([rec("openalex", "W1", title=T, year=2010)])          # within one of 2011, not of 2012
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"], "W0002": ["R00003"]}


@pytest.mark.parametrize("a,b,n", [
    (["Jane Doe"], ["Rob Roe"], 2),
    (["Jane Doe"], ["Doe, J."], 1),
    (["Jane Müller"], ["J. Mueller"], 1),
    (["Jane Doe"], [], 1),
])
def test_the_title_rule_needs_the_first_authors_to_agree(run, a, b, n):
    title = "Introduction to the special issue"
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/i1", doi="10.1/i1", title=title, year=2019, authors=a),
                           rec("crossref", "10.1/i2", doi="10.1/i2", title=title, year=2020, authors=b)])
        lit_merge.merge(store)
        assert len(store.works()) == n


@pytest.mark.parametrize("raw,key", [("2101.00001", "2101.00001"), ("arXiv:2101.00001v2", "2101.00001"),
                                     ("ARXIV:2101.00001V12", "2101.00001"), ("hep-th/9901001v1", "hep-th/9901001"),
                                     ("Math.GT/0309136", "math.gt/0309136")])
def test_arxiv_ids_are_normalized(raw, key):
    assert lit_merge.arxiv_key(raw) == key


def test_an_arxiv_id_joins_the_preprint_and_the_openalex_work(run):
    import xml.etree.ElementTree as ET

    import lit_arxiv
    import lit_openalex
    from lit_fake import arxiv_feed, oa_work
    feed = ET.fromstring(arxiv_feed(("2101.00001", "Widgets before review", ["Jane Doe"], 2021, None, "A summary.")))
    preprint = lit_arxiv.parse_entry(feed.find("{http://www.w3.org/2005/Atom}entry"))
    work = lit_openalex.parse_work(oa_work(5, "Widgets after review in small towns", doi="10.1/pub", year=2023,
                                           locations=[{"landing_page_url": "https://arxiv.org/abs/2101.00001v3"}]))
    with Store.open(run, "merge") as store:
        store.add_records([preprint, work])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"]}


def preprint_and_published(store):
    """An arXiv preprint (2019) and its published version (2021), joined by the preprint's arxiv:doi."""
    store.add_records([rec("arxiv", "1901.00001", title=T, year=2019, authors=["Jane Doe"], preprint=True,
                           arxiv="1901.00001", version_dois=["10.1/pub"]),
                       rec("crossref", "10.1/pub", doi="10.1/pub", title=T, year=2021, authors=["Jane Doe"])])


def test_a_published_record_joins_by_title_whatever_the_preprints_year(run):
    with Store.open(run, "merge") as store:
        preprint_and_published(store)
        store.add_records([rec("s2", "p1", title=T, year=2021, authors=["Jane Doe"])])     # no DOI
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002", "R00003"]}


def test_a_preprint_joining_by_title_is_checked_against_every_year(run):
    with Store.open(run, "merge") as store:
        preprint_and_published(store)
        store.add_records([rec("crossref", "10.1/pp", doi="10.1/pp", title=T, year=2019, authors=["Jane Doe"],
                               preprint=True)])                                         # by title alone
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002"], "W0002": ["R00003"]}


def test_published_records_still_dont_chain_beside_a_preprint(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("arxiv", "0901.00001", title=T, year=2009, preprint=True, arxiv="0901.00001"),
                           rec("openalex", "W1", title=T, year=2010), rec("crossref", "x", title=T, year=2011),
                           rec("s2", "p", title=T, year=2012)])
        lit_merge.merge(store)
        assert papers(store) == {"W0001": ["R00001", "R00002", "R00003"], "W0002": ["R00004"]}


def test_title_joins_beside_preprints_are_stable_across_reruns(run):
    with Store.open(run, "merge") as store:
        preprint_and_published(store)
        lit_merge.merge(store)
        store.add_records([rec("s2", "p1", title=T, year=2021, authors=["Jane Doe"])])
        lit_merge.merge(store)
        first = papers(store)
        for _ in range(2):
            lit_merge.merge(store)
            assert papers(store) == first == {"W0001": ["R00001", "R00002", "R00003"]}
        assert not store.retired()


def test_a_citation_standing_in_for_a_title_is_not_compared_for_possible_versions(run):
    """An unverified known paper's title is its citation (a sentence about the paper, say): recall.md matches it by
    the citation rule; possible versions compare titles only."""
    with Store.open(run, "merge") as store:
        store.add_records([rec("openalex", "W1", title="Peddler Permits and Power", authors=["Jane Doe"], year=2019),
                           rec("openalex", "W2", title="Small Towns", authors=["Sam Roe"], year=2011),
                           rec("openalex", "W3", title="Small Towns and Their Markets", authors=["Pat Poe"], year=2015)])
        store.add_records([{**rec("known", "k1", citation="Doe on peddler permits in small towns.", authors=["Doe"],
                                  year=2019), "flags": ["unverified"]}], known="k1")
        lit_merge.merge(store)
        assert row_of(store, "W0004")["title_source"] == "known citation"
        assert [row["possible_versions"] for row in store.works().values()] == ["", "", "", ""]


def test_a_merge_keeps_the_retrieval_of_the_file_the_kept_paper_gets(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a"), rec("crossref", "10.1/b", doi="10.1/b")])
        lit_merge.merge(store)
        rows = store.works()
        rows["W0001"]["retrieval"] = "missing: paywalled"
        rows["W0002"]["retrieval"] = "ok (agent link)"
        store.write_works(rows)
        (run / "pdfs").mkdir()
        (run / "pdfs" / "W0002.pdf").write_text("two")
        store.add_records([rec("openalex", "W9", doi="10.1/a", version_dois=["10.1/b"])])
        lit_merge.merge(store)
        assert store.works()["W0001"]["retrieval"] == "ok (agent link)"
    assert (run / "pdfs" / "W0001.pdf").read_text() == "two"


def test_a_crash_between_retire_and_write_works_loses_no_retrieval(run):
    with Store.open(run, "merge") as store:
        store.add_records([rec("crossref", "10.1/a", doi="10.1/a"), rec("crossref", "10.1/b", doi="10.1/b")])
        lit_merge.merge(store)
        rows = store.works()
        rows["W0001"]["retrieval"] = "missing: paywalled"
        rows["W0002"]["retrieval"] = "ok (script)"
        store.write_works(rows)
        (run / "pdfs").mkdir()
        (run / "pdfs" / "W0002.pdf").write_text("two")
        store.retire("W0002", "W0001", "lit link")             # retired.csv written, works.csv not: a crash
        lit_merge.merge(store)
        works = store.works()
    assert list(works) == ["W0001"] and works["W0001"]["retrieval"] == "ok (script)"
    assert (run / "pdfs" / "W0001.pdf").read_text() == "two"


def test_join_is_group_s_rules():
    recs = [{**rec("openalex", "W1", doi="10.1/a", title=T, year=2019), "id": "R00001", "known": []},
            {**rec("crossref", "x", doi="10.1/A"), "id": "R00002", "known": []},
            {**rec("s2", "p", title=T.upper() + "!", year=2020), "id": "R00003", "known": []},
            {**rec("s2", "q", title=T, year=2022), "id": "R00004", "known": []},
            {**rec("pubmed", "9", title="Widgets in Towns", year=2019), "id": "R00005", "known": []}]
    g = lit_merge.join(lit_merge.Groups(recs, {}, set()), recs)
    assert g.find("R00002") == g.find("R00001") == g.find("R00003")       # by DOI, then by the title rule
    assert g.find("R00004") == "R00004" and g.find("R00005") == "R00005"   # years apart; a title of 16 characters
