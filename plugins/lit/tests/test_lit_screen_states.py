"""Where each paper stands at title and abstract (screening spec §4, §6): the two screeners combined, the version
whose decisions count, a person's decision, papers that merged, the second pass, what a change makes stale, agreement,
and the forwarded papers in selected()."""
import itertools

import pytest

import lit_criteria
import lit_merge
import lit_screen
from lit_fake import oa_work, ok, paper_pdf, pdf, status
from lit_store import Store
from screen_kit import UNSAMPLED, change, judge, lit, make, record, settings, split, state

FORWARD = ("include", "unsure")


@pytest.fixture
def run(tmp_path):
    r = make(tmp_path, criteria=UNSAMPLED)
    sync(r)
    return r


def sync(run) -> str:
    with Store.open(run, "screen") as store:
        return lit_criteria.sync(store)["version"]


def put(run, wid, *args, **kw):
    with Store.open(run, "screen") as store:
        judge(store, wid, *args, **kw)


def link(run, a, b, *more):
    assert lit("link", run, *more, a, b) == 0


def loaded(run, what):
    with Store.open(run, "status") as store:
        return what(lit_screen.load(store))


ANSWERS = ("include", "unsure", "review", "exclude:no-towns")


@pytest.mark.parametrize("a,b", itertools.product(ANSWERS, ANSWERS))
def test_every_pair_of_decisions(run, a, b):
    put(run, "W0001", a, b)
    s = state(run, "W0001")
    forwards = [x in FORWARD for x in (a, b)]
    kind = "forward" if any(forwards) else "review" if "review" in (a, b) else "exclude"
    assert (s.kind, s.by, s.waiting) == (kind, "agents", False)
    assert s.code == ("no-towns" if kind == "exclude" else "") and s.ids == ("D00001", "D00002")
    assert s.why == ("disagreement" if len(set(forwards)) == 2 else "")


def test_the_reason_is_the_first_code_in_the_criteria_s_order(run):
    put(run, "W0001", "exclude:no-towns", "exclude:not-empirical")
    put(run, "W0002", "exclude:not-empirical", "exclude:no-towns")
    assert state(run, "W0001").code == state(run, "W0002").code == "not-empirical"


def test_one_screener_alone_decides_nothing(run):
    put(run, "W0001", "exclude:no-towns")
    put(run, "W0002", None, "include")
    assert state(run, "W0001") == state(run, "W0002") == state(run, "W0003") == lit_screen.State("undecided")


def test_a_person_wins_over_agents_whatever_the_version_and_the_latest_of_them(run):
    old = sync(run)
    put(run, "W0001", "include", "include", person="exclude:no-towns")
    assert state(run, "W0001")[:4] == ("exclude", False, "person", "no-towns")
    put(run, "W0001", person="review")
    assert state(run, "W0001").kind == "review"
    change(run, "No towns in the sample.", "No small towns.")
    assert sync(run) != old
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")
    s = state(run, "W0001")
    assert (s.kind, s.by, s.version) == ("review", "person", old)
    put(run, "W0001", person="unsure")                                        # unsure brings a paper forward
    assert state(run, "W0001").kind == "forward"


def test_the_current_version_first_then_the_latest_full_set(run):
    one = sync(run)
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")
    change(run, "No towns in the sample.", "No small towns.")
    two = sync(run)
    assert (state(run, "W0001").kind, state(run, "W0001").version) == ("exclude", one)     # the older set stands
    put(run, "W0001", "include")
    assert state(run, "W0001").kind == "exclude"                                            # half a set isn't one
    put(run, "W0001", None, "include")
    assert (state(run, "W0001").kind, state(run, "W0001").version) == ("forward", two)
    change(run, "No small towns.", "No tiny towns.")
    sync(run)
    assert state(run, "W0001").version == two                                               # the latest full set
    change(run, "No tiny towns.", "No towns in the sample.")                                # back to the first rules
    assert sync(run) == one
    assert (state(run, "W0001").kind, state(run, "W0001").version) == ("exclude", one)


def test_out_of_scope_comes_first_and_ends_when_the_settings_change(tmp_path):
    run = make(tmp_path, settings='languages = ["en"]\nyears = "2010-"\n',
               special={1: {"language": "fr", "year": 1990}})
    sync(run)
    put(run, "W0001", "include", "include")
    assert state(run, "W0001") == lit_screen.State("out", why="language, year")
    settings(run, 'languages = ["en"]\nyears = "2010-"', "languages = []")
    assert state(run, "W0001").kind == "forward"


def test_merged_papers_with_one_outcome_go_on_and_with_two_wait_for_the_user(run):
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")
    put(run, "W0002", "exclude:not-empirical", "exclude:not-empirical")
    put(run, "W0003", "include", "include")
    link(run, "W0001", "W0002")
    s = state(run, "W0002")                                                   # a retired ID is the paper it now is
    assert (s.kind, s.waiting, s.code, len(s.ids)) == ("exclude", False, "not-empirical", 4)
    link(run, "W0001", "W0003")
    s = state(run, "W0001")
    assert (s.kind, s.waiting, s.why, len(s.ids)) == ("forward", True, "merged", 6)       # counted as forwarded
    put(run, "W0001", person="exclude:no-towns")
    assert state(run, "W0001")[:4] == ("exclude", False, "person", "no-towns")


def test_a_paper_merged_with_one_not_judged_keeps_its_decision(run):
    put(run, "W0002", "include", "include")
    put(run, "W0001", "exclude:no-towns")
    link(run, "W0001", "W0002")
    assert state(run, "W0001")[:3] == ("forward", False, "agents")


def test_a_person_s_decision_before_the_merge_settles_only_the_paper_it_was_made_on(run):
    put(run, "W0001", person="exclude:no-towns")
    put(run, "W0002", "include", "include")
    link(run, "W0001", "W0002")
    s = state(run, "W0001")
    assert (s.kind, s.waiting, s.why) == ("forward", True, "merged")
    put(run, "W0001", person="exclude:no-towns")
    assert state(run, "W0001")[:3] == ("exclude", False, "person")


@pytest.mark.parametrize("first,then", [("W0001", "W0002"), ("W0002", "W0001")])
def test_of_two_decisions_by_the_user_on_merged_papers_the_latest_counts(run, first, then):
    old = sync(run)
    put(run, first, person="exclude:no-towns")
    change(run, "No towns in the sample.", "No small towns.")
    new = sync(run)
    put(run, then, person="exclude:not-empirical")
    link(run, "W0001", "W0002")
    s = state(run, "W0001")
    assert (s.kind, s.waiting, s.by, s.code, s.version) == ("exclude", False, "person", "not-empirical", new) != old
    assert loaded(run, lambda scr: scr.older()) == []
    assert loaded(run, lambda scr: (scr.person("W0001")["code"], scr.person("W0001")["paper"])) == ("not-empirical", then)


@pytest.mark.parametrize("first,then", [("W0001", "W0002"), ("W0002", "W0001")])
def test_agreement_takes_a_merged_paper_s_latest_pair(run, first, then):
    put(run, first, "include", "exclude:no-towns")
    late = written(run, then, "include")
    put(run, then, "unsure", "include")
    link(run, "W0001", "W0002")
    comes_in(run, late, "exclude:no-towns")
    assert loaded(run, lambda scr: scr.pairs()) == [("unsure", "include")]


@pytest.mark.parametrize("first,then", [("W0001", "W0002"), ("W0002", "W0001")])
def test_of_two_pairs_that_end_with_one_decision_the_kept_paper_s_counts(run, first, then):
    """The include lens read both papers before they merged; the codes lens, the merged paper."""
    said = {"W0001": "include", "W0002": "exclude:no-towns"}
    for w in (first, then):
        put(run, w, said[w])
    link(run, "W0001", "W0002")
    put(run, "W0001", None, "unsure")
    assert loaded(run, lambda scr: scr.pairs()) == [("include", "unsure")]


def test_the_user_s_decision_stands_when_a_merged_paper_is_screened_again(run):
    put(run, "W0001", "include", "exclude:no-towns", person="include")
    put(run, "W0002", "include", "include")
    link(run, "W0001", "W0002")
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")
    s = state(run, "W0001")
    assert (s.kind, s.waiting, s.by, s.why) == ("forward", False, "person", "")


def test_a_pair_completed_after_the_merge_says_nothing_against_the_user(run):
    """One lens had read W0001 before it merged with the paper that the user decided; the other reads the merged one."""
    put(run, "W0001", None, "exclude:no-towns")
    put(run, "W0002", person="include")
    link(run, "W0001", "W0002")
    put(run, "W0001", "exclude:no-towns")
    assert state(run, "W0001")[:3] == ("forward", False, "person")


def test_screening_after_a_merge_replaces_both_papers_decisions(run):
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")
    put(run, "W0002", "exclude:no-towns", "exclude:no-towns")
    link(run, "W0001", "W0002")
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    put(run, "W0001", "include", "include")
    assert state(run, "W0001")[:2] == ("forward", False)


def test_a_batch_written_before_the_merge_judged_only_its_own_paper(run):
    """Its decisions come in under the retired ID, after the merge: they are that paper's, and don't speak for both."""
    with Store.open(run, "screen") as store:
        version = lit_criteria.current(store)["version"]
        bids = [store.add_batch(stage="abstract", purpose="screen", lens=by, criteria=version,
                                papers=["W0001", "W0002"], no_abstract=[], file="x") for by in ("include", "codes")]
    link(run, "W0001", "W0002")
    with Store.open(run, "screen") as store:
        for bid, by in zip(bids, ("include", "codes")):
            for wid, decision, code in (("W0001", "include", ""), ("W0002", "exclude", "no-towns")):
                store.add_decision(paper=wid, stage="abstract", batch=bid, by=by, criteria=version, decision=decision,
                                   code=code)
    s = state(run, "W0001")
    assert (s.kind, s.waiting, s.why) == ("forward", True, "merged")


def test_a_second_pass_that_would_bring_a_paper_forward_waits_for_the_user(run):
    for wid, second in (("W0001", "unsure"), ("W0002", "exclude:no-towns"), ("W0003", "review")):
        put(run, wid, "exclude:no-towns", "exclude:no-towns", second=second)
    s = state(run, "W0001")
    assert (s.kind, s.waiting, s.by, s.why, s.ids) == ("exclude", True, "agents", "second-pass",
                                                       ("D00001", "D00002", "D00003"))
    assert [state(run, w)[:2] for w in ("W0002", "W0003")] == [("exclude", False)] * 2
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")                 # screened again since: it's of no use
    assert state(run, "W0001")[:2] == ("exclude", False)
    put(run, "W0002", second="include", person="exclude:no-towns")
    assert state(run, "W0002")[:3] == ("exclude", False, "person")


def written(run, wid, by) -> str:
    """A batch for one reader and one paper, whose file hasn't come in."""
    with Store.open(run, "screen") as store:
        return store.add_batch(stage="abstract", purpose="second-pass" if by == "second-pass" else "screen",
                               lens="include" if by == "second-pass" else by, papers=[wid], no_abstract=[], file="x",
                               criteria=lit_criteria.current(store)["version"])


def comes_in(run, bid, answer) -> None:
    with Store.open(run, "screen") as store:
        b = store.batches()[bid]
        store.add_decision(paper=b["papers"][0], stage="abstract", batch=bid, by=lit_screen.role(b),
                           criteria=b["criteria"], **split(answer))


def test_a_late_file_doesnt_outrank_a_newer_batch_of_its_lens(run):
    late = written(run, "W0001", "include")
    put(run, "W0001", "include", "exclude:no-towns")
    comes_in(run, late, "exclude:no-towns")
    assert state(run, "W0001")[:2] == ("forward", False) and state(run, "W0001").ids == ("D00001", "D00002")


def test_a_late_file_doesnt_make_an_older_version_the_latest(run):
    late = written(run, "W0001", "include")
    put(run, "W0001", None, "exclude:no-towns")
    change(run, "No towns in the sample.", "No small towns.")
    two = sync(run)
    put(run, "W0001", "include", "include")
    change(run, "No small towns.", "No tiny towns.")
    sync(run)
    comes_in(run, late, "exclude:no-towns")                                   # the first version's pair is whole now
    assert (state(run, "W0001").kind, state(run, "W0001").version) == ("forward", two)


def test_a_second_pass_counts_by_when_its_batch_was_written(run):
    out = ("exclude:no-towns", "exclude:no-towns")
    put(run, "W0001", *out)
    late = written(run, "W0001", "second-pass")
    put(run, "W0001", *out)                                                   # screened again since
    comes_in(run, late, "include")
    assert state(run, "W0001")[:2] == ("exclude", False)
    assert loaded(run, lambda scr: scr.unchecked()) == ["W0001"]              # its newer pair has had no second pass
    late = written(run, "W0002", "include")
    put(run, "W0002", *out, second="include")
    comes_in(run, late, "exclude:no-towns")                                   # a file from before the pair it checked
    assert state(run, "W0002")[:2] == ("exclude", True)


def test_a_late_file_without_the_abstract_doesnt_make_the_paper_unjudged(tmp_path):
    run = make(tmp_path, n=1, special={1: {"abstract": ""}})
    version = sync(run)
    with Store.open(run, "screen") as store:
        late = store.add_batch(stage="abstract", purpose="screen", lens="include", papers=["W0001"], file="x",
                               no_abstract=["W0001"], criteria=version)
        store.add_records([record(1)])
        lit_merge.merge(store)
    put(run, "W0001", "include", "include")
    comes_in(run, late, "unsure")
    assert loaded(run, lambda scr: scr.judged("W0001", "include")) and stale(run) == {}


def stale(run):
    return loaded(run, lambda scr: scr.stale("abstract"))


def six(run):
    """Papers decided every way: excluded by each code, forwarded, a review, by a person, and not yet."""
    put(run, "W0001", "exclude:not-empirical", "exclude:not-empirical")
    put(run, "W0002", "exclude:no-towns", "exclude:no-towns")
    put(run, "W0003", "include", "exclude:no-towns")
    put(run, "W0004", "review", "review")
    put(run, "W0005", "exclude:no-towns", "exclude:no-towns", person="exclude:no-towns")


@pytest.mark.parametrize("old,new,expected", [
    ("Do widgets help small towns?", "Do widgets help?", {}),
    ("No comparison group.", "No control group.", {}),                                  # a full-text code
    ("The paper studies widgets.", "The paper studies gizmos.", dict.fromkeys(
        ("W0001", "W0002", "W0003", "W0004", "W0005"), "an [[include]] changed")),
    ("No data and no estimates.", "No data.", {
        "W0001": "excluded by not-empirical (changed)", "W0003": "not excluded, and not-empirical was changed",
        "W0004": "not excluded, and not-empirical was changed"}),
    ('[[exclude]]\ncode = "no-towns"\nwhat = "No towns in the sample."\nstage = "both"\n', "", dict.fromkeys(
        ("W0002", "W0005"), "excluded by no-towns (removed)")),
    ('code = "no-towns"', 'code = "no-places"', dict.fromkeys(
        ("W0002", "W0005"), "excluded by no-towns (renamed no-places)")),
    ('stage = "both"', 'stage = "fulltext"', dict.fromkeys(
        ("W0002", "W0005"), "excluded by no-towns (moved out of this stage)")),
    ('stage = "fulltext"', 'stage = "both"', {"W0003": "not excluded, and no-comparison was added",
                                              "W0004": "not excluded, and no-comparison was added"}),
])
def test_what_is_stale_after_a_change(run, old, new, expected):
    six(run)
    assert stale(run) == {}
    change(run, old, new)
    sync(run)
    assert stale(run) == expected
    if expected:
        for wid in expected:
            put(run, wid, "include", "include")
        assert stale(run) == {}


def test_a_paper_the_user_decided_is_stale_by_its_screeners_pair(run):
    """The sample and the agreement go by the screeners' decisions, so those follow the rules; the user's stands. A
    paper that only the user judged has nothing to bring up to date, and the pilot goes out with --pilot."""
    with Store.open(run, "screen") as store:
        store.set_screening({"seed": "ab" * 16, "pilot": ["W0004"]})
    for wid in ("W0001", "W0002", "W0004"):
        put(run, wid, "exclude:no-towns", "exclude:no-towns", person="include")
    put(run, "W0003", person="include")
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    assert stale(run) == dict.fromkeys(("W0001", "W0002"), "excluded by no-towns (changed)")
    assert loaded(run, lambda scr: set(scr.population())) == {"W0001", "W0002"}
    put(run, "W0001", "include", "unsure")
    put(run, "W0002", "exclude:no-towns", "exclude:no-towns")
    assert stale(run) == {} and loaded(run, lambda scr: scr.population()) == ["W0002"]
    assert loaded(run, lambda scr: scr.pairs()) == [("include", "unsure"), ("exclude", "exclude")]
    assert [state(run, w)[:3] for w in ("W0001", "W0002")] == [("forward", False, "person")] * 2


def test_either_screener_s_code_makes_an_exclusion_stale(run):
    put(run, "W0001", "exclude:not-empirical", "exclude:no-towns")
    change(run, "No towns in the sample.", "No small towns.")
    sync(run)
    assert stale(run) == {"W0001": "excluded by no-towns (changed)"}


def test_a_return_to_earlier_rules_is_stale_only_for_what_was_screened_since(run):
    six(run)
    change(run, "No data and no estimates.", "No data.")
    sync(run)
    put(run, "W0006", "exclude:not-empirical", "exclude:not-empirical")
    change(run, "No data.", "No data and no estimates.")
    sync(run)
    assert stale(run) == {"W0006": "excluded by not-empirical (changed)"}


def test_papers_decided_without_an_abstract_are_stale_once_they_have_one(tmp_path):
    run = make(tmp_path, special={1: {"abstract": ""}, 2: {"abstract": ""}})
    sync(run)
    for wid in ("W0001", "W0002"):
        put(run, wid, "unsure", "unsure", blind=True)
    assert stale(run) == {}
    with Store.open(run, "abstracts") as store:
        store.add_records([record(1)])
        lit_merge.merge(store)
    assert stale(run) == {"W0001": "decided without an abstract"}


def test_papers_waiting_for_the_user_are_not_stale(run):
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns", second="include")
    change(run, "The paper studies widgets.", "The paper studies gizmos.")
    sync(run)
    assert stale(run) == {}


def test_kappa():
    pairs = [("y", "y")] * 20 + [("y", "n")] * 5 + [("n", "y")] * 10 + [("n", "n")] * 15
    assert lit_screen.kappa(pairs) == pytest.approx(0.4)
    assert lit_screen.kappa([("y", "y"), ("n", "n"), ("r", "r")]) == 1
    assert lit_screen.kappa([("y", "n"), ("n", "y")]) == -1
    assert lit_screen.kappa([("y", "y")] * 9) is None and lit_screen.kappa([]) is None


def test_agreement_is_over_the_pairs_in_force_without_the_pilot_and_second_passes(run):
    with Store.open(run, "screen") as store:
        store.set_screening({"seed": "ab" * 16, "pilot": ["W0001"]})
    six(run)
    put(run, "W0002", second="include")
    put(run, "W0003", person="exclude:no-towns")                   # settled by the user: the screeners still split
    assert loaded(run, lambda scr: scr.pairs()) == [("exclude", "exclude"), ("include", "exclude"),
                                                    ("review", "review"), ("exclude", "exclude")]


def test_a_bad_plan_is_named_and_screening_goes_on_without_its_scope(run):
    put(run, "W0001", "include", "include")
    (run / "plan.md").write_text("# no block\n")
    assert "plan.md" in loaded(run, lambda scr: scr.error)
    assert state(run, "W0001").kind == "forward"


# -- retrieval: Store.selected() (screening spec §6) -----------------------------------------------------------------

def selected(run):
    with Store.open(run, "status") as store:
        return store.selected()


def test_without_decisions_selected_is_selected_txt(tmp_path, monkeypatch):
    run = make(tmp_path, selected="W0002 1\nW0003\n")
    sync(run)
    with Store.open(run, "status") as store, monkeypatch.context() as m:
        m.setattr(lit_screen, "load", lambda store: pytest.fail("no decisions to read"))
        assert store.selected() == {"W0002": 1, "W0003": 2}


def test_forwarded_papers_join_selected_txt_at_priority_3(tmp_path):
    run = make(tmp_path, selected="W0002 1\nW0006\n", settings='years = "2000-"\n', special={5: {"year": 1990}})
    sync(run)
    put(run, "W0001", "exclude:no-towns", "exclude:no-towns")
    for wid in ("W0002", "W0003", "W0005"):
        put(run, wid, "include", "unsure")
    put(run, "W0004", person="include")
    assert selected(run) == {"W0002": 1, "W0006": 2, "W0003": 3, "W0004": 3}       # W0005 is out of scope
    link(run, "W0001", "W0003")                                                  # one excluded, one forwarded
    assert selected(run) == {"W0002": 1, "W0006": 2, "W0001": 3, "W0004": 3}
    assert (run / "selected.txt").read_text() == "W0002 1\nW0006\n"


def test_with_a_plan_that_cant_be_read_no_forwarded_paper_is_selected(tmp_path, capsys):
    """Its settings can't say which of them are out of scope; selected.txt is the user's own choice."""
    run = make(tmp_path, selected="W0002 1\n", settings='years = "2000-"\n', special={5: {"year": 1990}})
    sync(run)
    for wid in ("W0003", "W0005"):
        put(run, wid, "include", "include")
    settings(run, "```toml", "```")
    capsys.readouterr()
    with Store.open(run, "fetch") as store:
        assert store.selected() == store.selected(warn=False) == {"W0002": 1}
    err = capsys.readouterr().err
    assert err.count("the papers that the screening brought forward are left out: plan.md: needs exactly one") == 1
    assert "W0003" not in (run / "needs_download.md").read_text()
    assert "- selected: 1" in (run / "status.md").read_text().splitlines()
    settings(run, "```", "```toml")
    assert selected(run) == {"W0002": 1, "W0003": 3}


def test_the_screening_is_read_once_until_something_is_written(run, monkeypatch):
    put(run, "W0001", "include", "include")
    with Store.open(run, "status") as store:
        reads = []
        real = store.decisions
        monkeypatch.setattr(store, "decisions", lambda: reads.append(1) or real())
        assert store.selected() == store.selected() == {"W0001": 3} and len(reads) == 1
        judge(store, "W0002", "include", "include")
        assert store.selected() == {"W0001": 3, "W0002": 3}
        store.retire("W0002", "W0001", "x")
        assert store.selected() == {"W0001": 3}


def test_forwarded_papers_reach_the_library_list(run):
    put(run, "W0001", "include", "include")
    text = (run / "needs_download.md").read_text()
    assert "## 1. W0001 (priority 3)" in text and "W0002" not in text


TITLE = "Widgets in Small Towns: A Field Study"


def titled(tmp_path):
    """Two papers forwarded by the screening and nothing in selected.txt; then criteria.md breaks."""
    run = make(tmp_path, n=3, special={1: {"title": TITLE, "openalex": "W1"}, 2: {"openalex": "W2"}})
    sync(run)
    for wid in ("W0001", "W0002"):
        put(run, wid, "include", "unsure")
    (run / "criteria.md").write_text("no block at all\n")
    return run


@pytest.mark.needs_poppler
def test_forwarded_papers_are_fetched_also_with_a_broken_criteria_file(tmp_path, net, capsys):
    run = titled(tmp_path)
    place = {"landing_page_url": "https://pub.example.org/1", "pdf_url": "https://pub.example.org/w1.pdf", "is_oa": True}
    net.add("api.openalex.org", "/works", ok({"results": [oa_work(1, TITLE, doi="10.5555/w.1", primary_location=place)]}))
    net.add("api.semanticscholar.org", "/graph/v1/paper/batch", ok([]))
    net.add("api.crossref.org", "/works/", status(404))
    net.add("pub.example.org", "/w1.pdf", pdf(paper_pdf(TITLE, "Jane Doe")))
    net.add("doi.org", "/", status(404))
    assert lit("fetch", run) == 0
    out = capsys.readouterr().out
    assert "fetch: W0001: ok (script)" in out and "1 ok, 0 check, 0 scan, 1 missing of 2 selected" in out
    assert (run / "pdfs" / "W0001.pdf").exists()


@pytest.mark.needs_poppler
def test_forwarded_papers_are_matched_in_the_inbox(tmp_path):
    run = titled(tmp_path)
    (run / "inbox" / "download.pdf").write_bytes(paper_pdf(TITLE, "Jane Doe", doi="10.5555/w.1"))
    assert lit("inbox", run, "--apply") == 0
    with Store.open(run, "status") as store:
        assert store.works()["W0001"]["retrieval"] == "ok (library)"


def test_a_search_goes_on_with_a_broken_criteria_file(tmp_path, net):
    run = titled(tmp_path)
    net.add("api.openalex.org", "/works", ok({"meta": {"count": 1}, "results": [oa_work(9, "Another invented study")]}))
    assert lit("search", run) == 0 and lit("status", run) == 0
    assert selected(run) == {"W0001": 3, "W0002": 3}
