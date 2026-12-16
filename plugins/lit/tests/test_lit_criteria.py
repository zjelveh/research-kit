"""criteria.md (screening spec §3): every bad value stops with its line and key, what makes a new version, the log of
versions, which decisions a change makes stale, and a broken file that stops only `lit screen`."""
import pytest

import lit_cli
import lit_criteria
from lit_fake import make_run
from lit_paths import LitError
from lit_store import Store

CRITERIA = '''# Criteria

Prose for people.

```toml
question = "Do widgets help small towns?"

[settings]
readers = 1
pilot = 4

[[include]]         # every one must hold
what = "The paper studies widgets."

[[include]]
what = "It reports an estimate."

[[exclude]]         # in this order
code = "not-empirical"
what = "No data and no estimates."
stage = "abstract"
examples = ["an editorial"]
from_title = true

[[exclude]]
code = "no-towns"
what = "No towns in the sample."
stage = "both"

[[exclude]]
code = "no-comparison"
what = "No comparison group."
stage = "fulltext"

[[quote]]
field = "design"
what = "how the comparison group was formed"
```
'''


def write(folder, text=CRITERIA):
    folder.mkdir(exist_ok=True)
    (folder / "criteria.md").write_text(text, encoding="utf-8")
    return folder / "criteria.md"


def read(tmp_path, old="", new=""):
    assert old in CRITERIA
    return lit_criteria.read(write(tmp_path, CRITERIA.replace(old, new, 1) if old else CRITERIA))


def test_the_block_is_read_with_defaults(tmp_path):
    c = read(tmp_path)
    assert c["question"] == "Do widgets help small towns?"
    assert c["settings"] == {"readers": 1, "pilot": 4, "sample": 50, "sample_fulltext": 10, "max_errors": 2}
    assert c["include"] == [{"what": "The paper studies widgets."}, {"what": "It reports an estimate."}]
    assert c["exclude"][0] == {"code": "not-empirical", "what": "No data and no estimates.", "stage": "abstract",
                               "examples": ["an editorial"], "exceptions": [], "from_title": True}
    assert c["exclude"][1]["examples"] == [] and c["exclude"][1]["from_title"] is False
    assert c["quote"] == [{"field": "design", "what": "how the comparison group was formed"}]
    assert [x["code"] for x in lit_criteria.codes(c, "abstract")] == ["not-empirical", "no-towns"]
    assert [x["code"] for x in lit_criteria.codes(c, "fulltext")] == ["no-towns", "no-comparison"]


def test_the_template_can_be_read(tmp_path):
    c = lit_criteria.read(write(tmp_path, lit_criteria.TEMPLATE))
    assert c["settings"] == lit_criteria.SETTINGS
    assert [x["code"] for x in c["exclude"]] == ["not-empirical"] and c["quote"][0]["field"] == "design"
    for stage in lit_criteria.STAGES:                                                # an editorial is one in full, too
        assert [x["code"] for x in lit_criteria.codes(c, stage)] == ["not-empirical"]


@pytest.mark.parametrize("old,new,where", [
    ('question = "Do widgets help small towns?"', 'question = ""', ":6: question: "),
    ('question = "Do widgets help small towns?"', 'question = "Q"\ntopic = "T"', ":7: topic: "),
    ("readers = 1", "readers = 3", ":9: readers: "),
    ("readers = 1", "readers = true", ":9: readers: "),
    ("pilot = 4", "pilot = -1", ":10: pilot: "),
    ("pilot = 4", 'pilot = "all"', ":10: pilot: "),
    ("pilot = 4", "pilot = 4\nsample = 2.5", ":11: sample: "),
    ("pilot = 4", "pilot = 4\nmax_errors = -2", ":11: max_errors: "),
    ("pilot = 4", "pilot = 4\nsample_fulltext = -1", ":11: sample_fulltext: "),
    ("pilot = 4", "pilot = 4\nsamples = 2", ":11: samples: not a setting"),
    ('what = "The paper studies widgets."', 'what = " "', ":13: what: "),
    ('what = "It reports an estimate."', 'why = "It reports an estimate."', ":16: why: "),
    ('what = "It reports an estimate."', "", ":15: what: "),
    ('code = "not-empirical"', 'code = "Not empirical"', ":19: code: "),
    ('code = "not-empirical"', f'code = "{"x" * 41}"', ":19: code: "),
    ('code = "not-empirical"', 'code = "unsure"', ":19: code: unsure is reserved"),
    ('code = "not-empirical"', 'code = "no-abstract"', ":19: code: no-abstract is reserved"),
    ('code = "no-towns"', 'code = "not-empirical"', ":26: code: not-empirical is used twice"),
    ('what = "No towns in the sample."', "what = 3", ":27: what: "),
    ('stage = "both"', 'stage = "title"', ":28: stage: "),
    ('stage = "both"', "", ":25: stage: "),
    ('examples = ["an editorial"]', 'examples = "an editorial"', ":22: examples: "),
    ('from_title = true', 'from_title = "yes"', ":23: from_title: "),
    ('from_title = true', 'exceptions = [1]', ":23: exceptions: "),
    ('from_title = true', 'note = "x"', ":23: note: "),
    ('field = "design"', 'field = "exclude"', ":36: field: "),
    ('field = "design"', f'field = "{"x" * 41}"', ":36: field: "),
    ('field = "design"', "", ":35: field: "),
    ('what = "how the comparison group was formed"', "", ":35: what: "),
    ('what = "how the comparison group was formed"', 'what = "w"\n[[quote]]\nfield = "design"\nwhat = "w"',
     ":39: field: design is used twice"),
    ("readers = 1", "readers = = 1", ":9: "),
    ("[[quote]]", "[quote]", ":35: quote: "),
    ("[[quote]]", "[[quotes]]", ":35: quotes: "),
    ("[settings]", "[[settings]]", ":8: settings: "),
    ('question = "Do widgets help small towns?"', '\n[question]\nx = 1', ":7: question: "),
])
def test_a_bad_value_stops_with_its_line_and_key(tmp_path, old, new, where):
    with pytest.raises(LitError, match=f"criteria.md{where}".replace("[", r"\[")):
        read(tmp_path, old, new)


@pytest.mark.parametrize("old,new", [
    ('what = "No data and no estimates."', 'what = """No data:\n[[exclude]]\nstage = "both"\n"""'),
    ('examples = ["an editorial"]', 'examples = [\n  "x", # ]\n  "a \\" [",\n\'[[exclude]]\'\n]'),
    ('what = "No data and no estimates."', "what = \'\'\'\n[[exclude]]\ncode = 1\u2028\'\'\'"),
])
def test_a_later_error_keeps_its_line_past_a_text_over_several_lines(tmp_path, old, new):
    text = CRITERIA.replace(old, new, 1).replace('stage = "both"\n\n', 'stage = "title"\n\n', 1)
    line = text[:text.index('stage = "title"')].count("\n") + 1
    with pytest.raises(LitError, match=f"criteria.md:{line}: stage: "):
        lit_criteria.read(write(tmp_path, text))


def test_an_include_and_a_code_are_needed(tmp_path):
    head, _, rest = CRITERIA.partition("[[include]]")
    with pytest.raises(LitError, match=r"criteria.md: no \[\[include\]\]"):
        lit_criteria.read(write(tmp_path, head + "[[exclude]]" + rest.split("[[exclude]]", 1)[1]))
    with pytest.raises(LitError, match=r"criteria.md: no \[\[exclude\]\]"):
        lit_criteria.read(write(tmp_path, CRITERIA.split("[[exclude]]")[0] + "```\n"))


def test_a_missing_file_says_how_to_get_one(tmp_path):
    with pytest.raises(LitError, match="lit screen .* init"):
        lit_criteria.read(tmp_path / "criteria.md")


@pytest.mark.parametrize("old,new", [
    ("Prose for people.", "Other prose."), ("Do widgets help small towns?", "Do widgets help?"),
    ("pilot = 4", "pilot = 9\nsample = 5"), ("readers = 1", "readers = 2"),
    ("# every one must hold", "# all of them"),
    ("from_title = true", "from_title = true\nexceptions = []"),                         # a default, spelled out
])
def test_prose_the_question_and_settings_make_no_version(tmp_path, old, new):
    assert read(tmp_path, old, new)["version"] == read(tmp_path)["version"]


@pytest.mark.parametrize("old,new", [
    ("The paper studies widgets.", "The paper studies gizmos."), ("No data and no estimates.", "No data."),
    ('code = "no-towns"', 'code = "no-places"'), ('stage = "both"', 'stage = "abstract"'),
    ('["an editorial"]', "[]"), ("from_title = true", "from_title = false"),
    ("how the comparison group was formed", "how groups were formed"),
    ('what = "The paper studies widgets."\n\n[[include]]\nwhat = "It reports an estimate."',
     'what = "It reports an estimate."\n\n[[include]]\nwhat = "The paper studies widgets."'),         # the order
])
def test_a_rule_makes_a_version(tmp_path, old, new):
    first = read(tmp_path)["version"]
    assert len(first) == 12 and set(first) <= set("0123456789abcdef")
    assert read(tmp_path, old, new)["version"] != first


def test_sync_logs_the_block_when_anything_in_it_changed(tmp_path):
    run = make_run(tmp_path)
    with Store.open(run, "screen") as store:
        assert lit_criteria.current(store) is None and lit_criteria.by_version(store) == {}
        write(run)
        one = lit_criteria.sync(store)
        assert one["version"] == lit_criteria.read(run / "criteria.md")["version"] and one["time"]
        assert lit_criteria.sync(store) == one == lit_criteria.current(store) and len(store.criteria_log()) == 1
        write(run, CRITERIA.replace("Prose for people.", "Other prose."))
        lit_criteria.sync(store)
        assert len(store.criteria_log()) == 1
        write(run, CRITERIA.replace("pilot = 4", "pilot = 0"))                            # a setting: one more line
        assert lit_criteria.sync(store)["version"] == one["version"]
        assert lit_criteria.current(store)["settings"]["pilot"] == 0 and len(store.criteria_log()) == 2
        write(run, CRITERIA.replace("No data and no estimates.", "No data."))
        two = lit_criteria.sync(store)
        assert two["version"] != one["version"]
        assert set(lit_criteria.by_version(store)) == {one["version"], two["version"]}
        write(run)                                                                          # back to the first rules
        assert lit_criteria.sync(store)["version"] == one["version"] and len(store.criteria_log()) == 4


def test_a_log_from_an_earlier_lit_gets_the_new_setting_s_default(tmp_path):
    """criteria.jsonl from lit 0.4.0 has no sample_fulltext; the same criteria.md is no new line."""
    run = make_run(tmp_path)
    write(run)
    with Store.open(run, "screen") as store:
        block = lit_criteria.read(run / "criteria.md")
        del block["settings"]["sample_fulltext"]
        store.add_criteria(block)
        assert lit_criteria.current(store)["settings"]["sample_fulltext"] == 10
        assert lit_criteria.by_version(store)[block["version"]]["settings"]["sample_fulltext"] == 10
        lit_criteria.sync(store)
        assert len(store.criteria_log()) == 1
        write(run, CRITERIA.replace("pilot = 4", "pilot = 4\nsample_fulltext = 3"))
        assert lit_criteria.sync(store)["settings"]["sample_fulltext"] == 3 and len(store.criteria_log()) == 2


def changed(tmp_path, old, new, stage="abstract"):
    return lit_criteria.affected(read(tmp_path), read(tmp_path, old, new), stage)


NONE = (False, {}, {}, ())


@pytest.mark.parametrize("old,new,stage,expected", [
    ("Do widgets help small towns?", "Do widgets help?", "abstract", NONE),
    ("The paper studies widgets.", "The paper studies gizmos.", "abstract", (True, {}, {}, ())),
    ('[[include]]\nwhat = "It reports an estimate."', "", "abstract", (True, {}, {}, ())),
    ('what = "The paper studies widgets."\n\n[[include]]\nwhat = "It reports an estimate."',
     'what = "It reports an estimate."\n\n[[include]]\nwhat = "The paper studies widgets."', "abstract", NONE),
    ("No data and no estimates.", "No data.", "abstract",
     (False, {"not-empirical": "changed"}, {"not-empirical": "changed"}, ())),
    ("No data and no estimates.", "No data.", "fulltext", NONE),
    ('["an editorial"]', '["a comment"]', "abstract",
     (False, {"not-empirical": "changed"}, {"not-empirical": "changed"}, ())),
    ("from_title = true", "from_title = false", "abstract",
     (False, {"not-empirical": "changed"}, {"not-empirical": "changed"}, ())),
    ("from_title = true", 'from_title = true\nexceptions = ["a protocol"]', "abstract",
     (False, {"not-empirical": "changed"}, {"not-empirical": "changed"}, ())),
    ('[[exclude]]\ncode = "no-towns"\nwhat = "No towns in the sample."\nstage = "both"', "", "abstract",
     (False, {"no-towns": "removed"}, {}, ())),
    ('code = "no-towns"', 'code = "no-places"', "abstract", (False, {"no-towns": "renamed no-places"}, {}, ())),
    ('stage = "both"', 'stage = "fulltext"', "abstract", (False, {"no-towns": "moved out of this stage"}, {}, ())),
    ('stage = "both"', 'stage = "abstract"', "abstract", NONE),
    ('stage = "fulltext"', 'stage = "both"', "abstract", (False, {}, {"no-comparison": "added"}, ())),
    ("No comparison group.", "No group to compare with.", "fulltext",
     (False, {"no-comparison": "changed"}, {"no-comparison": "changed"}, ())),
    ('stage = "both"', 'stage = "abstract"', "fulltext", (False, {"no-towns": "moved out of this stage"}, {}, ())),
    ('stage = "abstract"', 'stage = "both"', "fulltext", (False, {}, {"not-empirical": "added"}, ())),
    ("[[quote]]", '[[exclude]]\ncode = "too-old"\nwhat = "Data before 1950."\nstage = "abstract"\n\n[[quote]]',
     "abstract", (False, {}, {"too-old": "added"}, ())),
    ("how the comparison group was formed", "how groups were formed", "abstract", NONE),
    ("how the comparison group was formed", "how groups were formed", "fulltext", (False, {}, {}, ("design",))),
    ('field = "design"\nwhat = "how the comparison group was formed"',
     'field = "design"\nwhat = "how the comparison group was formed"\n[[quote]]\nfield = "years"\nwhat = "the years"',
     "fulltext", (False, {}, {}, ("years",))),
    ('[[quote]]\nfield = "design"\nwhat = "how the comparison group was formed"', "", "fulltext", NONE),
])
def test_what_a_change_makes_stale(tmp_path, old, new, stage, expected):
    assert tuple(changed(tmp_path, old, new, stage)) == expected


def test_a_broken_criteria_file_stops_only_lit_screen(tmp_path, capsys):
    run = make_run(tmp_path)
    write(run, CRITERIA.replace("readers = 1", "readers = 9"))
    for command in ("merge", "status"):
        assert lit_cli.main([command, str(run)]) == 0
    assert "criteria.md" not in capsys.readouterr().err
