"""Hand-written files (lit spec §4): plan.md's toml block, known.csv, selected.txt, and `lit init`."""
import pytest

import lit_cli
import lit_plan
from lit_paths import LitError

PLAN = '''# A search

Prose for people.

```toml
[settings]
languages = ["en"]
grey = false

[[strand]]
id = "s1"
source = "openalex"
query = "widgets, towns"
field = "fulltext"
filters = { from_publication_date = "2015-01-01" }
cap = 400

[[strand]]
id = "w1"
source = "web"
query = "state reports on widgets"
filters = { kinds = ["report", "chapter"] }
allowance = 6
```
'''


def write_plan(folder, text):
    folder.mkdir(exist_ok=True)
    (folder / "plan.md").write_text(text)
    return folder / "plan.md"


def test_the_toml_block_is_read_with_defaults(tmp_path):
    plan = lit_plan.read_plan(write_plan(tmp_path, PLAN))
    assert plan["settings"] == {"languages": ["en"], "types": [], "years": "", "grey": False}
    s1, w1 = plan["strands"]
    assert s1 == {"id": "s1", "source": "openalex", "query": "widgets, towns", "field": "fulltext",
                  "filters": {"from_publication_date": "2015-01-01"}, "cap": 400, "allowance": None}
    assert w1["allowance"] == 6 and w1["cap"] is None and w1["filters"] == {"kinds": ["report", "chapter"]}


@pytest.mark.parametrize("old,new,where", [
    ('source = "openalex"', 'source = "scholar"', ":12: source: "),
    ('cap = 400', 'cap = -1', ":16: cap: "),
    ('allowance = 6', 'allowance = "six"', ":23: allowance: "),
    ('id = "w1"', 'id = "s1"', ":19: id: "),
    ('grey = false', 'grey = "no"', ":8: grey: "),
    ('field = "fulltext"', 'field = "abstract"', ":14: field: "),
    ('query = "widgets, towns"', 'query = ""', ":13: query: "),
    ('allowance = 6', '', ":18: allowance: "),
    ('languages = ["en"]', 'languages = "en"', ":7: languages: "),
    ('cap = 400', 'cap = 400\nallowance = 3', ":17: allowance: "),
    ('cap = 400', 'cap = = 400', ":16: "),
    ('[settings]', '[[settings]]', ":6: settings: "),
    ('filters = { from_publication_date = "2015-01-01" }', 'filters = { type = ["article", "book"] }',
     ":15: filters: type: one value"),
    ('filters = { kinds = ["report", "chapter"] }', 'filters = { kinds = "report" }', ":22: filters: kinds: "),
])
def test_a_bad_value_stops_with_its_line_and_key(tmp_path, old, new, where):
    with pytest.raises(LitError, match=f"plan.md{where}"):
        lit_plan.read_plan(write_plan(tmp_path, PLAN.replace(old, new)))


def test_the_line_is_found_past_a_comment_after_a_table_s_name(tmp_path):
    text = PLAN.replace('[[strand]]\nid = "w1"', '[[strand]]   # the web\nid = "w1"')
    with pytest.raises(LitError, match="plan.md:23: allowance: "):
        lit_plan.read_plan(write_plan(tmp_path, text.replace("allowance = 6", "allowance = 0")))


def test_a_plan_that_isnt_utf_8_says_so(tmp_path):
    write_plan(tmp_path, PLAN).write_bytes(PLAN.replace("Prose", "Pros\u00e9").encode("latin-1"))
    with pytest.raises(LitError, match="plan.md: not UTF-8"):
        lit_plan.read_plan(tmp_path / "plan.md")


def test_the_plan_needs_exactly_one_toml_block(tmp_path):
    with pytest.raises(LitError, match="exactly one"):
        lit_plan.read_plan(write_plan(tmp_path, "# nothing\n"))


KNOWN = ("key,citation,doi,title,year,first_author,type\n"
         'seed1,"Doe, J. (2019). Widgets in towns. Journal of Widgets, 4(2).",,,,,\n'
         "seed2,,https://doi.org/10.1234/AB.5,Counting Widgets,2020,Roe,article\n")


def test_known_rows(tmp_path):
    (tmp_path / "known.csv").write_text(KNOWN)
    rows = lit_plan.read_known(tmp_path / "known.csv")
    assert rows[0] == {"key": "seed1", "citation": "Doe, J. (2019). Widgets in towns. Journal of Widgets, 4(2).",
                       "doi": "", "title": "", "year": None, "first_author": "", "type": ""}
    assert rows[1]["doi"] == "10.1234/ab.5" and rows[1]["year"] == 2020
    assert lit_plan.read_known(tmp_path / "none.csv") == []


@pytest.mark.parametrize("text,msg", [
    ("key,title\nk,T\n", "known.csv:1: citation: missing column"),
    ("key,citation,colour\nk,c,red\n", "known.csv:1: colour: not a column"),
    ("key,citation\n,c\n", "known.csv:2: key: "),
    ("key,citation\nk,c\nk,d\n", "known.csv:3: key: k is used twice"),
    ("key,citation,title\nk,,\n", "known.csv:2: citation: "),
    ("key,citation,year\nk,c,soon\n", "known.csv:2: year: "),
])
def test_a_bad_known_row_names_its_line_and_column(tmp_path, text, msg):
    (tmp_path / "known.csv").write_text(text)
    with pytest.raises(LitError, match=msg):
        lit_plan.read_known(tmp_path / "known.csv")


def test_selected(tmp_path):
    (tmp_path / "selected.txt").write_text("# the first pass\nW0012 1\nW0003   # no priority: 2\nW0012 3\n\n")
    assert lit_plan.read_selected(tmp_path / "selected.txt") == {"W0012": 1, "W0003": 2}
    (tmp_path / "selected.txt").write_text("W0012 4\n")
    with pytest.raises(LitError, match="selected.txt:1: "):
        lit_plan.read_selected(tmp_path / "selected.txt")
    assert lit_plan.read_selected(tmp_path / "none.txt") == {}


def test_init_makes_the_run_and_never_overwrites(tmp_path):
    run = tmp_path / "searches" / "2026-12-09-widgets"
    assert lit_cli.main(["init", str(run)]) == 0
    for name in ("plan.md", "known.csv", "selected.txt", "notes.md", ".gitignore", "status.md", "recall.md"):
        assert (run / name).is_file(), name
    assert (run / "agents").is_dir() and (run / "inbox").is_dir()
    assert (run / ".gitignore").read_text().split() == ["responses/", "pdfs/", "inbox/", ".lit.lock"]
    assert lit_plan.read_plan(run / "plan.md")["strands"][0]["source"] == "openalex"
    assert lit_plan.read_known(run / "known.csv") == []
    (run / "notes.md").write_text("mine\n")
    (run / ".gitignore").write_text("responses/\n")
    assert lit_cli.main(["init", str(run)]) == 0
    assert (run / "notes.md").read_text() == "mine\n" and (run / ".gitignore").read_text() == "responses/\n"


def test_the_template_names_every_source():
    """Review fix I-M9 (collection, 2026-12-21): the comment on the template's source line names each source."""
    [line] = [x for x in lit_plan.PLAN_TEMPLATE.splitlines() if x.startswith("source = ")]
    named = line.split("#", 1)[1]
    assert [s for s in lit_plan.SOURCES if s not in named] == []
    assert named.strip() == "openalex, crossref, s2, pubmed, arxiv, web or collection"


@pytest.mark.parametrize("name", ["verify", "abstracts", "ingest", "lookup", "merge", "link", "status", "search",
                                  "resume", "init", "setup", "fetch", "find", "inbox", "screen"])
def test_a_strand_id_that_is_a_commands_purpose_is_refused(tmp_path, name):
    with pytest.raises(LitError, match=f"plan.md:11: id: {name} is reserved"):
        lit_plan.read_plan(write_plan(tmp_path, PLAN.replace('id = "s1"', f'id = "{name}"')))


def test_an_unknown_table_is_named_with_its_own_line(tmp_path):
    plan = tmp_path / "plan.md"
    for head in ("[[strands]]", "[extra]"):
        plan.write_text(f'# Plan\n\n```toml\n[settings]\nyears = ""\n\n{head}\nid = "a"\n```\n', encoding="utf-8")
        with pytest.raises(lit_plan.LitError, match=r"^plan\.md:7: .*not a table lit reads"):
            lit_plan.read_plan(plan)


COLLECTION = '''# Plan

```toml
[settings]
years = ""

[[strand]]
id = "c1"
source = "collection"
query = "widgets in towns"
cap = 200
```
'''


def test_a_collection_strand_takes_no_filters(tmp_path):
    [c1] = lit_plan.read_plan(write_plan(tmp_path, COLLECTION))["strands"]
    assert c1 == {"id": "c1", "source": "collection", "query": "widgets in towns", "filters": {}, "cap": 200,
                  "allowance": None, "field": None}
    for extra, msg in (("filters = { year = 2020 }", "filters: a collection strand takes none"),
                       ('field = "fulltext"', "field: an OpenAlex strand's search field"),
                       ("allowance = 3", "allowance: only web strands have an allowance")):
        with pytest.raises(LitError, match=msg):
            lit_plan.read_plan(write_plan(tmp_path, COLLECTION.replace("cap = 200", f"cap = 200\n{extra}")))
