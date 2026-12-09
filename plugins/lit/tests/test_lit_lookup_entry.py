"""`lit lookup` (lit spec §7): one JSON object on stdin, run()'s output and exit codes, check_bib's error lines, the
cache's new place, the user agent, one set of matching rules, and the licence. The moved lookup tests
(test_lit_lookup*.py) cover run() itself."""
import io
import json
import re
from pathlib import Path

import pytest

import lit_cli
import lit_lookup
import lit_match
import lit_paths

LIT = Path(__file__).resolve().parents[1]
BIB = ("@article{good, author = {Card, David}, title = {A Study of Firms}, journal = {Econometrica}, year = {2015}}\n"
       "@unpublished{mine, author = {Me, A.}, title = {My Draft}, year = {2026}}\n")


def payload(tmp_path, **over):
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB)
    return {"project": str(tmp_path), "lists": [[str(bib)], [str(bib)]], "cited": ["good", "mine"],
            "cite_all": False, "skip": [], "refresh": None, "list_uncited": False, "verbose": False, **over}


def lookup_cli(monkeypatch, data):
    monkeypatch.setattr("sys.stdin", io.StringIO(data if isinstance(data, str) else json.dumps(data)))
    return lit_cli.main(["lookup"])


def test_the_payload_runs_the_lookup(tmp_path, capsys, monkeypatch):
    assert lookup_cli(monkeypatch, payload(tmp_path)) == 2                     # KIT_NO_NETWORK is set
    out = capsys.readouterr().out.splitlines()
    assert "unchecked: good: KIT_NO_NETWORK is set" in out and "not looked up: mine (unpublished)" in out
    assert "lookup: 1 entries unchecked: KIT_NO_NETWORK is set" in out


@pytest.mark.parametrize("data,msg", [("not json", "the lookup's input is not JSON"),
                                      ({"project": "x"}, "the lookup's input lacks or mistypes lists")])
def test_a_bad_payload_is_exit_two_in_one_line(monkeypatch, capsys, data, msg):
    assert lookup_cli(monkeypatch, data) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("check_bib: ERROR: ") and msg in err[0]


def test_an_error_in_the_lookup_keeps_check_bibs_line(tmp_path, capsys, monkeypatch):
    def boom(self, ref):
        raise ValueError("something odd")
    monkeypatch.setattr(lit_lookup.Session, "check", boom)
    assert lit_lookup.lookup(payload(tmp_path)) == 2
    assert capsys.readouterr().err.strip() == "check_bib: ERROR: the lookup failed: ValueError: something odd"


def test_the_kit_cache_is_copied_once_into_lits(tmp_path, monkeypatch):
    old = tmp_path / "kit-cache"
    (old / "bib_lookup" / "ab").mkdir(parents=True)
    (old / "bib_lookup" / "ab" / "abc.json").write_text("{}")
    monkeypatch.setenv("KIT_CACHE_DIR", str(old))
    lit_lookup.migrate_kit_cache()
    new = lit_paths.cache_dir() / "bib_lookup"
    assert (new / "ab" / "abc.json").read_text() == "{}" and new == lit_lookup.cache_dir()
    (old / "bib_lookup" / "ab" / "abd.json").write_text("{}")
    lit_lookup.migrate_kit_cache()                         # lit's cache isn't empty now: nothing copied
    assert not (new / "ab" / "abd.json").exists()


def test_a_relative_or_missing_kit_cache_is_skipped(monkeypatch):
    monkeypatch.setenv("KIT_CACHE_DIR", "relative")
    lit_lookup.migrate_kit_cache()
    assert not (lit_paths.cache_dir() / "bib_lookup").exists()


def test_a_kit_cache_that_cannot_be_copied_warns_and_goes_on(tmp_path, monkeypatch, capsys):
    old = tmp_path / "kit-cache"
    (old / "bib_lookup" / "ab").mkdir(parents=True)
    (old / "bib_lookup" / "ab" / "abc.json").write_text("{}")
    monkeypatch.setenv("KIT_CACHE_DIR", str(old))
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where lit's cache folder would be\n")
    monkeypatch.setenv("LIT_CACHE_DIR", str(blocked))
    lit_lookup.migrate_kit_cache()                         # no exception: the lookup's exit codes stay as they were
    assert "the kit's old lookup cache couldn't be copied" in capsys.readouterr().err


def test_the_real_fetch_refuses_under_either_switch(monkeypatch):
    monkeypatch.delenv("KIT_NO_NETWORK")                   # LIT_NO_NETWORK alone stops it too (lit spec §3)
    assert tuple(lit_lookup.fetch("https://api.openalex.org/works", {"search": "x"}, {})) == \
        (0, "LIT_NO_NETWORK is set")


def test_the_user_agent_is_lits():
    assert re.fullmatch(r"research-kit-lit/\d+\.\d+\.\d+", lit_lookup.user_agent())


def test_the_matching_rules_live_in_lit_match():
    for name in ("fold", "titles_agree", "judge", "record_of", "institutional", "year_of", "RANK"):
        assert getattr(lit_lookup, name) is getattr(lit_match, name), name       # one set of rules


@pytest.mark.parametrize("name", ["lit_lookup.py", "lit_match.py"])
def test_the_research_desk_notice_and_licence(name):
    head = (LIT / "scripts" / name).read_text(encoding="utf-8")[:3000]
    assert "Research Desk" in head and "Copyright 2026 Naji Kayal" in head and "Apache License 2.0" in head
    assert "plugins/lit/licenses/research-desk/LICENSE" in head and "commit 38a618d" in head
    lic = LIT / "licenses" / "research-desk"
    assert "Apache License" in (lic / "LICENSE").read_text() and "Naji Kayal" in (lic / "NOTICE").read_text()


def test_a_lit_cache_in_an_unreadable_folder_warns_and_goes_on(tmp_path, monkeypatch, capsys):
    old = tmp_path / "kit-cache"
    (old / "bib_lookup" / "ab").mkdir(parents=True)
    monkeypatch.setenv("KIT_CACHE_DIR", str(old))
    locked = tmp_path / "locked"
    (locked / "lit" / "bib_lookup").mkdir(parents=True)
    monkeypatch.setenv("LIT_CACHE_DIR", str(locked / "lit"))
    locked.chmod(0)
    try:
        lit_lookup.migrate_kit_cache()                     # no exception: the lookup's exit codes stay as they were
    finally:
        locked.chmod(0o755)
    assert "the kit's old lookup cache couldn't be copied" in capsys.readouterr().err
