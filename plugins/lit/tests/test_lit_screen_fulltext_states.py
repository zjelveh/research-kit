"""Where each paper stands at full text (screening spec §5, §6): one reader and a checker, or two readers, and a change
between them; quotes that fail, once and twice; what goes to the user; the version, the order and the person's decision,
as on title and abstract; the paper's current file; merged papers; the second pass; what a change makes stale; the
sample's population; and what is read next."""
import hashlib
import itertools

import pytest

import lit_criteria
import lit_fulltext
import lit_screen
from lit_store import Store
from screen_kit import FULL, change, file, full, full_state, judge, lit, read, record, settings

OUT = "exclude:no-comparison"
READS = ("include", "review", OUT, "unsure", "wrong-document", "duplicate")


@pytest.fixture
def run(tmp_path):
    return full(tmp_path)


def put(run, wid, *args, **kw):
    with Store.open(run, "screen") as store:
        read(store, wid, *args, **kw)


def sync(run) -> str:
    with Store.open(run, "screen") as store:
        return lit_criteria.sync(store)["version"]


def readers(run, n):
    """The setting changed, as the user and the next batch would."""
    change(run, f"readers = {3 - n}", f"readers = {n}")
    sync(run)


def loaded(run, what):
    with Store.open(run, "status") as store:
        return what(lit_screen.load(store))


def to_read(run) -> dict:
    return loaded(run, lambda scr: {by: scr.to_read(by) for by in ("reader", "reader-2", "checker")})


def stands(run, wid) -> tuple:
    """(kind, why when it waits for the user)."""
    s = full_state(run, wid)
    assert bool(s.why) == s.waiting
    return s.kind, s.why


# -- one reader, and a checker -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said", READS)
def test_one_reader_settles_all_but_an_exclusion(run, said):
    put(run, "W0001", said)
    kind = said if said in ("include", "review") else "undecided"
    assert stands(run, "W0001") == (kind, said if said in ("unsure", "wrong-document", "duplicate") else "")
    assert ("W0001" in to_read(run)["checker"]) == (said == OUT) and "W0001" not in to_read(run)["reader"]


@pytest.mark.parametrize("check,stand", [("uphold", ("exclude", "")), ("overturn", ("undecided", "overturned")),
                                         ("unsure", ("undecided", "overturned"))])
def test_the_checker_s_three_answers(run, check, stand):
    put(run, "W0001", OUT, check=check)
    s = full_state(run, "W0001")
    assert stands(run, "W0001") == stand and (s.by, len(s.ids)) == ("agents", 2)
    assert s.code == ("no-comparison" if check == "uphold" else "") and to_read(run)["checker"] == []


def test_an_exclusion_by_an_absence_goes_to_the_checker_too(run):
    put(run, "W0001", OUT, absent="no comparison group")
    assert to_read(run)["checker"] == ["W0001"] and stands(run, "W0001") == ("undecided", "")


def test_a_check_is_of_the_decision_it_was_made_on(run):
    """The reader read the paper again after the check: the new exclusion has none yet."""
    put(run, "W0001", OUT, check="uphold")
    put(run, "W0001", "exclude:no-towns")
    assert stands(run, "W0001") == ("undecided", "") and to_read(run)["checker"] == ["W0001"]
    put(run, "W0001", check="uphold")
    assert (full_state(run, "W0001").kind, full_state(run, "W0001").code) == ("exclude", "no-towns")


# -- quotes --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said", ["include", OUT, "review"])
def test_a_failed_quote_sends_the_paper_out_once_more_and_then_to_the_user(run, said):
    put(run, "W0001", said, quote="fail")
    assert stands(run, "W0001") == ("undecided", "")
    assert "W0001" in to_read(run)["reader"] and to_read(run)["checker"] == []
    put(run, "W0001", said, quote="fail")
    assert stands(run, "W0001") == ("undecided", "quotes") and "W0001" not in to_read(run)["reader"]


def test_a_second_reading_whose_quotes_are_there_counts(run):
    put(run, "W0001", OUT, quote="fail")
    put(run, "W0001", "include", quote="near")
    assert stands(run, "W0001") == ("include", "")
    put(run, "W0002", "unsure", quote="fail")                                   # it goes to the user anyway
    assert stands(run, "W0002") == ("undecided", "unsure")


def test_a_checker_s_failed_quote_is_checked_once_more(run):
    put(run, "W0001", OUT)
    put(run, "W0001", check="uphold", quote="fail")
    assert stands(run, "W0001") == ("undecided", "") and to_read(run)["checker"] == ["W0001"]
    put(run, "W0001", check="uphold", quote="fail")
    assert stands(run, "W0001") == ("undecided", "quotes") and to_read(run)["checker"] == []
    put(run, "W0002", OUT)
    put(run, "W0002", check="overturn", quote="fail")
    assert stands(run, "W0002") == ("undecided", "overturned")


def test_what_nothing_could_check_goes_to_the_user_when_it_excludes(run):
    put(run, "W0001", OUT, quote="unchecked")
    put(run, "W0002", "include", quote="unchecked")
    assert stands(run, "W0001") == ("undecided", "unchecked") and stands(run, "W0002") == ("include", "")
    assert to_read(run)["checker"] == []


# -- two readers ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("a,b", itertools.product(READS, READS))
def test_every_pair_of_two_readers(tmp_path, a, b):
    run = full(tmp_path, n=1, criteria=FULL.replace("readers = 1", "readers = 2"))
    put(run, "W0001", a, readers=2)
    asks = [x for x in (a, b) if x in ("unsure", "wrong-document", "duplicate")]
    assert to_read(run) == {"reader": [], "reader-2": ["W0001"], "checker": []}           # whatever the first one says
    assert stands(run, "W0001") == ("undecided", "")
    put(run, "W0001", None, b, readers=2)
    why = asks[0] if asks else "" if a == b else "disputed"                        # both saying review settles it too
    assert stands(run, "W0001") == ("undecided" if why else a.split(":")[0], why)
    assert to_read(run) == {"reader": [], "reader-2": [], "checker": []}
    assert loaded(run, lambda scr: scr.pairs("fulltext")) == [tuple(x.split(":")[0] for x in (a, b))]


def test_the_reason_of_two_readers_is_the_first_code_in_the_criteria_s_order(tmp_path):
    run = full(tmp_path, criteria=FULL.replace("readers = 1", "readers = 2"))
    put(run, "W0001", OUT, "exclude:no-towns", readers=2)
    assert full_state(run, "W0001").code == "no-towns"


def test_a_failed_quote_of_one_reader_is_that_reader_s_to_give_again(tmp_path):
    run = full(tmp_path, n=1, criteria=FULL.replace("readers = 1", "readers = 2"))
    put(run, "W0001", "include", readers=2)
    put(run, "W0001", None, "include", quote="fail", readers=2)
    assert to_read(run) == {"reader": [], "reader-2": ["W0001"], "checker": []}
    put(run, "W0001", None, "include", readers=2)
    assert stands(run, "W0001") == ("include", "")


@pytest.mark.parametrize("second", ["unsure", OUT])
def test_both_readers_finish_before_the_user_is_asked(tmp_path, capsys, second):
    """A reader whose quote failed once gives it again first, also where the other one's word goes to the user anyway."""
    run = full(tmp_path, n=1, criteria=FULL.replace("readers = 1", "readers = 2"))
    put(run, "W0001", "include", quote="fail", readers=2)
    put(run, "W0001", None, second, quote="unchecked" if second == OUT else "ok", readers=2)
    assert stands(run, "W0001") == ("undecided", "") and to_read(run)["reader"] == ["W0001"]
    assert lit("screen", run, "review") == 0 and "also in a second reading" not in (run / "review.csv").read_text()
    put(run, "W0001", "include", readers=2)
    assert stands(run, "W0001") == ("undecided", "unsure" if second == "unsure" else "unchecked")
    put(run, "W0001", "include", quote="fail", readers=2)
    put(run, "W0001", "include", quote="fail", readers=2)
    assert stands(run, "W0001") == ("undecided", "unsure" if second == "unsure" else "quotes")


# -- a change of readers (§5) ----------------------------------------------------------------------------------------------

def test_what_one_reader_settled_stays_settled_under_two(run):
    put(run, "W0001", "include")
    put(run, "W0002", OUT, check="uphold")
    put(run, "W0003", OUT)
    readers(run, 2)
    assert stands(run, "W0001") == ("include", "") and stands(run, "W0002") == ("exclude", "")
    assert to_read(run) == {"reader": ["W0004", "W0005", "W0006"], "reader-2": ["W0003", "W0004", "W0005", "W0006"],
                            "checker": []}                                    # the unchecked exclusion: a second reader
    put(run, "W0003", None, OUT, readers=2)
    assert stands(run, "W0003") == ("exclude", "")


def test_what_two_readers_settled_stays_settled_under_one(tmp_path):
    run = full(tmp_path, n=4, criteria=FULL.replace("readers = 1", "readers = 2"))
    put(run, "W0001", OUT, OUT, readers=2)
    put(run, "W0002", OUT, "include", readers=2)
    put(run, "W0003", OUT, readers=2)
    put(run, "W0004", "include", readers=2)
    readers(run, 1)
    assert stands(run, "W0001") == ("exclude", "") and stands(run, "W0002") == ("undecided", "disputed")
    assert stands(run, "W0004") == ("include", "")                              # one reader is enough now
    assert to_read(run) == {"reader": [], "reader-2": [], "checker": ["W0003"]}


@pytest.mark.parametrize("first,then", [("include", ("include", "")), (OUT, ("undecided", "")), ("unsure", ("undecided", "unsure"))])
def test_a_second_reader_s_failed_quote_is_dropped_when_one_reader_is_enough(tmp_path, first, then):
    run = full(tmp_path, n=2, criteria=FULL.replace("readers = 1", "readers = 2"))
    put(run, "W0001", first, readers=2)
    put(run, "W0001", None, "include", quote="fail", readers=2)
    put(run, "W0002", None, "include", quote="fail", readers=2)
    readers(run, 1)
    assert stands(run, "W0001") == then
    assert to_read(run) == {"reader": ["W0002"], "reader-2": [], "checker": ["W0001"] if first == OUT else []}
    if first == OUT:
        put(run, "W0001", check="uphold")
        readers(run, 2)                                                            # a full set still, under two readers
        assert stands(run, "W0001") == ("exclude", "")


def test_a_check_under_way_when_the_setting_changed(run):
    """Its exclusion gets a second reader too. Upheld, it changes nothing; overturned, the user decides."""
    put(run, "W0001", OUT)
    put(run, "W0002", OUT)
    readers(run, 2)
    for w, check in (("W0001", "uphold"), ("W0002", "overturn")):
        put(run, w, check=check)
        put(run, w, None, OUT, readers=2)
    assert stands(run, "W0001") == ("exclude", "") and stands(run, "W0002") == ("undecided", "overturned")


# -- the file ------------------------------------------------------------------------------------------------------------

def test_a_replaced_file_makes_its_decisions_lapse(run):
    put(run, "W0001", "include")
    put(run, "W0002", OUT, check="uphold")
    put(run, "W0003", person="exclude:no-towns")
    put(run, "W0004", "unsure")
    file(run, 1, 2, 3, 4, data=b"%PDF another file")
    for w in ("W0001", "W0002", "W0003", "W0004"):
        assert full_state(run, w) == lit_screen.State("undecided")
    assert to_read(run)["reader"] == [f"W000{n}" for n in range(1, 7)]
    put(run, "W0001", "review")
    assert stands(run, "W0001") == ("review", "")
    file(run, 1)                                                                  # the first file is back
    assert stands(run, "W0001") == ("include", "")


def test_a_paper_without_a_file_isn_t_decided_or_read(run):
    put(run, "W0001", "wrong-document")
    assert stands(run, "W0001") == ("undecided", "wrong-document")
    assert lit("confirm", run, "W0001", "no") == 0
    assert full_state(run, "W0001") == lit_screen.State("undecided") and "W0001" not in to_read(run)["reader"]
    file(run, 1, data=b"%PDF the right one")
    assert "W0001" in to_read(run)["reader"]


def test_a_file_that_waits_for_confirm_isn_t_read(run):
    with Store.open(run, "fetch") as store:
        store.set_retrieval("W0001", "check")
        store.set_retrieval("W0002", "scan")
        store.set_retrieval("W0003", "missing: paywalled")
    assert to_read(run)["reader"] == ["W0004", "W0005", "W0006"]


def test_the_current_file_is_the_one_in_pdfs_or_else_the_log_s(run, monkeypatch):
    import lit_retrieval
    real, hashed = lit_retrieval.sha256, []
    monkeypatch.setattr(lit_retrieval, "sha256", lambda p: hashed.append(p.name) or real(p))
    pdfs = run / "pdfs"

    def current(w):
        return loaded(run, lambda scr: scr.current_pdf(w))
    one = current("W0001")
    assert one == current("W0001") == real(pdfs / "W0001.pdf") and hashed == ["W0001.pdf"]       # read once
    (pdfs / "W0001.pdf").unlink()                                                # a computer without the PDFs
    assert current("W0001") == one and hashed == ["W0001.pdf"]
    put(run, "W0002", "include")
    body = (pdfs / "W0002.pdf").read_bytes()
    (pdfs / "W0002.pdf").write_bytes(body[::-1])                                 # put there by hand, of the same size
    assert current("W0002") == real(pdfs / "W0002.pdf") != hashlib.sha256(body).hexdigest()
    assert full_state(run, "W0002").kind == "undecided" and "W0002" in to_read(run)["reader"]
    with Store.open(run, "fetch") as store:
        store.set_retrieval("W0003", "missing: wrong-paper")
    assert current("W0003") == ""


# -- before it, the title and abstract ---------------------------------------------------------------------------------

def test_only_a_forwarded_paper_stands_at_full_text(tmp_path):
    run = full(tmp_path, n=4, settings='languages = ["en"]\n')
    with Store.open(run, "screen") as store:
        for w in ("W0001", "W0002", "W0003"):
            read(store, w, "include")
        judge(store, "W0001", person="exclude:no-towns")
        judge(store, "W0002", person="review")
        store.add_records([record(3, language="fr")])
    assert lit("merge", run) == 0
    assert full_state(run, "W0001") == full_state(run, "W0002") == lit_screen.State("out", why="not forwarded")
    assert full_state(run, "W0003").kind == "out" and to_read(run)["reader"] == ["W0004"]
    with Store.open(run, "screen") as store:
        judge(store, "W0001", person="unsure")                                    # its decision is in the record still
    assert stands(run, "W0001") == ("include", "")


# -- whose decision counts, and under which version (§6) -------------------------------------------------------------------

def test_a_person_wins_over_agents_and_the_latest_of_them(run):
    old = sync(run)
    put(run, "W0001", OUT, check="uphold", person="include")
    s = full_state(run, "W0001")
    assert (s.kind, s.by, s.version) == ("include", "person", old)
    put(run, "W0001", person="exclude:no-towns")
    change(run, "No comparison group.", "No group to compare with.")
    sync(run)
    put(run, "W0001", "include")
    s = full_state(run, "W0001")
    assert (s.kind, s.by, s.code, s.version) == ("exclude", "person", "no-towns", old)
    assert loaded(run, lambda scr: scr.older("fulltext")) == ["W0001"]
    put(run, "W0002", "unsure", person="unsure")                                 # no decision that a person can make
    assert stands(run, "W0002") == ("undecided", "unsure")


def test_the_current_version_first_then_the_latest_full_set(run):
    one = sync(run)
    put(run, "W0001", OUT, check="uphold")
    change(run, "No comparison group.", "No group to compare with.")
    two = sync(run)
    assert (full_state(run, "W0001").kind, full_state(run, "W0001").version) == ("exclude", one)
    put(run, "W0001", OUT, purpose="stale")                                       # no set until it is checked
    assert full_state(run, "W0001").version == one and to_read(run)["checker"] == ["W0001"]
    put(run, "W0001", check="uphold")
    assert (full_state(run, "W0001").kind, full_state(run, "W0001").version) == ("exclude", two)
    put(run, "W0002", "include", version=one)
    put(run, "W0002", "unsure")                                                   # what waits under the current rules
    assert stands(run, "W0002") == ("undecided", "unsure")


def test_an_exclusion_under_earlier_rules_is_read_again_before_it_is_checked(run):
    put(run, "W0001", OUT)
    change(run, "No comparison group.", "No group to compare with.")
    sync(run)
    assert to_read(run)["checker"] == [] and "W0001" in to_read(run)["reader"]


def test_a_late_file_never_outranks_a_newer_batch(run):
    with Store.open(run, "screen") as store:
        pdf, version = lit_screen.load(store).current_pdf("W0001"), lit_criteria.current(store)["version"]
        late = store.add_batch(stage="fulltext", purpose="read", lens="reader", criteria=version, papers=["W0001"],
                               pdfs={"W0001": pdf}, readers=1, file="x")
        store.close_batch(late, "closed")
        read(store, "W0001", "include")
        store.add_decision(paper="W0001", stage="fulltext", batch=late, by="reader", criteria=version, decision="unsure",
                           pdf=pdf, quotes={})
    assert stands(run, "W0001") == ("include", "")


# -- merged papers -------------------------------------------------------------------------------------------------------

def test_merged_papers_go_by_the_kept_paper_s_file(run):
    put(run, "W0001", "include")
    put(run, "W0002", OUT, check="uphold")
    put(run, "W0004", "review")
    assert lit("link", run, "W0001", "W0002") == 0                               # two files: W0002's is set aside
    assert stands(run, "W0001") == stands(run, "W0002") == ("include", "")
    assert lit("confirm", run, "W0003", "no") == 0
    assert lit("link", run, "W0003", "W0004") == 0                               # W0004's file is W0003's now
    assert stands(run, "W0003") == ("review", "") and to_read(run)["reader"] == ["W0005", "W0006"]


def test_papers_with_one_file_and_two_decisions_wait_once_they_merge(run):
    file(run, 1, 2, 3, data=b"%PDF one file under three citations")
    put(run, "W0001", "include")
    put(run, "W0002", OUT, check="uphold")
    put(run, "W0003", "include")
    assert lit("link", run, "W0001", "W0003") == 0 and stands(run, "W0001") == ("include", "")
    assert lit("link", run, "W0001", "W0002") == 0
    assert stands(run, "W0001") == ("undecided", "merged") and "W0001" not in to_read(run)["reader"]
    put(run, "W0001", person="include")
    assert stands(run, "W0001") == ("include", "")


def test_the_user_s_decision_stands_when_a_merged_paper_is_read_again(run):
    """W0001 decided by the user, W0002 by agents, and the two joined: what agents say of the paper since is of the paper
    that the user decided."""
    file(run, 1, 2, data=b"%PDF one file under two citations")
    put(run, "W0001", "include", person="include")
    put(run, "W0002", "include")
    assert lit("link", run, "W0001", "W0002") == 0 and stands(run, "W0001") == ("include", "")
    change(run, "No comparison group.", "No group to compare with.")
    sync(run)
    put(run, "W0001", OUT, check="uphold", purpose="stale")
    s = full_state(run, "W0001")
    assert (s.kind, s.waiting, s.by, s.why) == ("include", False, "person", "")


def duplicate(run, wid, of):
    with Store.open(run, "screen") as store:
        pdf, version = lit_screen.load(store).current_pdf(wid), lit_criteria.current(store)["version"]
        bid = store.add_batch(stage="fulltext", purpose="read", lens="reader", criteria=version, papers=[wid],
                              pdfs={wid: pdf}, readers=1, file="x")
        store.add_decision(paper=wid, stage="fulltext", batch=bid, by="reader", criteria=version, decision="duplicate",
                           of=of, pdf=pdf, quotes={})
        store.close_batch(bid, "done")


@pytest.mark.parametrize("one,other", [("W0002", "W0001"), ("W0001", "W0002")])
def test_a_link_settles_a_duplicate(run, one, other):
    """Both papers have the same file, so the reader's `duplicate` would be about the merged paper's file too."""
    file(run, 1, 2, data=b"%PDF one file under two citations")
    duplicate(run, one, of=other)
    assert stands(run, one) == ("undecided", "duplicate")
    put(run, other, "include")
    assert lit("link", run, "W0001", "W0002") == 0
    assert stands(run, "W0001") == ("include", "")
    duplicate(run, "W0003", of="W0004")                                             # not read yet, under either citation
    assert lit("link", run, "W0003", "W0004") == 0
    assert stands(run, "W0003") == ("undecided", "") and "W0003" in to_read(run)["reader"]
    assert loaded(run, lambda scr: lit_fulltext.reason(scr, "W0003")) == "not read yet"


# -- the second pass, the sample and what is stale -----------------------------------------------------------------------

@pytest.mark.parametrize("said,waits", [("include", True), ("unsure", True), ("wrong-document", True),
                                        ("duplicate", True), ("exclude:no-towns", False), ("review", False)])
def test_a_second_pass_over_an_exclusion(tmp_path, said, waits):
    run = full(tmp_path, n=2, criteria=FULL.replace("readers = 1", "readers = 1\nsample_fulltext = 0"))
    put(run, "W0001", OUT, check="uphold")
    assert loaded(run, lambda scr: scr.unchecked("fulltext")) == ["W0001"]
    put(run, "W0001", second=said)
    s = full_state(run, "W0001")
    assert (s.kind, s.waiting, s.why, s.code) == ("exclude", waits, "second-pass" if waits else "", "no-comparison")
    assert loaded(run, lambda scr: scr.unchecked("fulltext")) == []
    change(run, "sample_fulltext = 0", "sample_fulltext = 1")
    sync(run)
    assert loaded(run, lambda scr: scr.for_user("fulltext")) == [("sample", "W0001")]         # blind, whatever it says
    assert full_state(run, "W0001")[:2] == ("exclude", False) and full_state(run, "W0001").why == ""


def test_the_sample_is_of_the_agents_exclusions_at_full_text(run):
    change(run, "pilot = 0", "pilot = 0\nsample_fulltext = 2")
    sync(run)
    for w in ("W0001", "W0002", "W0003"):
        put(run, w, OUT, check="uphold")
    put(run, "W0004", OUT)                                                       # not checked yet
    put(run, "W0005", OUT, check="overturn", person="exclude:no-towns")          # the user's, not the agents'
    put(run, "W0001", person="include")                                          # overturned by the user: still in
    assert sorted(loaded(run, lambda scr: scr.population("fulltext"))) == ["W0001", "W0002", "W0003"]
    assert loaded(run, lambda scr: scr.population()) == []
    sample = loaded(run, lambda scr: scr.sample("fulltext"))
    assert len(sample) == 2 and loaded(run, lambda scr: scr.sample_left("fulltext")) == [w for w in sample
                                                                                         if w != "W0001"]


def test_the_pilot_s_papers_count_at_full_text(tmp_path):
    """The pilot judged them on title and abstract only, so at full text they are papers like the rest."""
    run = full(tmp_path, n=4, criteria=FULL.replace("readers = 1", "readers = 2").replace("pilot = 0", "pilot = 2"))
    with Store.open(run, "screen") as store:
        store.set_screening({"seed": "ab" * 16, "pilot": ["W0001", "W0002"]})
        for w in ("W0001", "W0002"):
            judge(store, w, person="include")
    for n in range(1, 5):
        put(run, f"W000{n}", OUT, OUT, readers=2)
    assert loaded(run, lambda scr: sorted(scr.population("fulltext"))) == ["W0001", "W0002", "W0003", "W0004"]
    assert loaded(run, lambda scr: (len(scr.pairs("fulltext")), len(scr.pairs()))) == (4, 2)


def test_what_waits_for_the_user_at_full_text(tmp_path):
    run = full(tmp_path, n=8, criteria=FULL.replace("readers = 1", "readers = 1\nsample_fulltext = 0"),
               known="citation,doi\nInvented widget study number 8,10.5555/w.8\n")
    with Store.open(run, "screen") as store:
        rows = store.works()
        rows["W0008"]["known"] = "yes"
        rows["W0007"]["retraction"] = "retraction (10.5555/r.7, 2020)"
        store.write_works(rows)
    for w, *said in (("W0001", "unsure"), ("W0002", OUT, None, "overturn"), ("W0003", "duplicate"),
                     ("W0004", "include"), ("W0007", "include"), ("W0008", OUT, None, "uphold")):
        put(run, w, *said)
    put(run, "W0005", "include", quote="fail")
    put(run, "W0005", "include", quote="fail")
    assert loaded(run, lambda scr: scr.for_user("fulltext")) == [
        ("known-excluded", "W0008"), ("fulltext", "W0001"), ("fulltext", "W0002"), ("fulltext", "W0003"),
        ("fulltext", "W0005"), ("retracted", "W0007")]
    assert loaded(run, lambda scr: scr.for_user()) == []                         # the retraction is asked about once


ADDED = '''[[quote]]
field = "years"
what = "the years of the data"

[[quote]]
field = "design"'''


@pytest.mark.parametrize("old,new,expected", [
    ("No comparison group.", "No group to compare with.",
     {"W0001": "not excluded, and no-comparison was changed", "W0002": "excluded by no-comparison (changed)",
      "W0004": "not excluded, and no-comparison was changed"}),
    ("No towns in the sample.", "No small towns.",
     {"W0001": "not excluded, and no-towns was changed", "W0003": "excluded by no-towns (changed)",
      "W0004": "not excluded, and no-towns was changed"}),
    ("No data and no estimates.", "No data.", {}),                                # a code of the other stage
    ("The paper studies widgets.", "The paper studies gizmos.",
     {w: "an [[include]] changed" for w in ("W0001", "W0002", "W0003", "W0004")}),
    ("how the comparison group was formed", "who the comparison group were",
     {"W0001": "included, and what to quote changed (design)"}),
    ('[[quote]]\nfield = "design"', ADDED, {"W0001": "included, and what to quote changed (years)"}),
    ("Do widgets help small towns?", "Do widgets help?", {}),
])
def test_what_is_stale_after_a_change(run, old, new, expected):
    put(run, "W0001", "include")
    put(run, "W0002", OUT, check="uphold")
    put(run, "W0003", "exclude:no-towns", check="uphold")
    put(run, "W0004", "review")
    put(run, "W0005", "unsure")                                                   # waiting for the user: not read again
    change(run, old, new)
    sync(run)
    assert loaded(run, lambda scr: scr.stale("fulltext")) == expected


def test_a_stale_paper_the_user_decided_is_read_and_checked_again(run):
    put(run, "W0001", OUT, check="uphold", person="include")
    change(run, "No comparison group.", "No group to compare with.")
    sync(run)
    assert loaded(run, lambda scr: list(scr.stale("fulltext"))) == ["W0001"]
    put(run, "W0001", OUT, purpose="stale")
    assert to_read(run)["checker"] == ["W0001"] and stands(run, "W0001") == ("include", "")
    put(run, "W0001", check="uphold")
    assert loaded(run, lambda scr: scr.stale("fulltext")) == {}
    put(run, "W0002", OUT, person="exclude:no-comparison")                       # settled by the user before its check
    assert to_read(run)["checker"] == []
    put(run, "W0001", OUT, quote="unchecked")                                    # read again: nothing a checker can settle
    assert to_read(run)["checker"] == [] and stands(run, "W0001") == ("include", "")


def test_agreement_is_over_the_two_readers_only(run):
    put(run, "W0001", OUT, check="uphold")
    put(run, "W0002", "include")
    readers(run, 2)
    put(run, "W0003", "include", "include", readers=2)
    put(run, "W0004", "include", OUT, readers=2, person="include")
    assert loaded(run, lambda scr: scr.pairs("fulltext")) == [("include", "include"), ("include", "exclude")]
    assert loaded(run, lambda scr: [scr.judged_by_both(f"W000{n}", "fulltext") for n in (1, 2, 3, 4)]) == \
        [False, False, True, True]
    assert loaded(run, lambda scr: scr.pairs()) == [("include", "include")] * 6


# -- the rest of lit on a run with full-text decisions --------------------------------------------------------------------

def test_every_view_and_command_goes_on(run, capsys):
    settings(run, "```toml", "```toml\n# a comment")
    put(run, "W0001", OUT, check="uphold")
    put(run, "W0002", "include", second="wrong-document")
    put(run, "W0003", "duplicate")
    for args in (("status", run), ("screen", run, "review"), ("screen", run, "apply"), ("merge", run),
                 ("screen", run, "batch", "--stage", "abstract"), ("link", run, "W0003", "W0004")):
        assert lit(*args) == 0, args
    assert "old ones" not in capsys.readouterr().err and (run / "prisma.md").exists()
