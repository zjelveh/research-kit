"""check_bib --lookup runs the lit plugin's `lit lookup` (lit spec §3, §7): finding lit, the contract through a stub
lit, a missing lit, and one real run under KIT_NO_NETWORK. The lookup's own tests live with lit."""
import json
import shutil
import sys
from pathlib import Path

import pytest

import check_bib
import kitlib
from build_fixture import minimal_project, write
from check_bib import main

SCRIPTS = Path(check_bib.__file__).resolve().parent
LIT = SCRIPTS.parents[1] / "lit"
LIT_MISSING_LINE = ("check_bib: ERROR: the lookup needs the lit plugin (research-kit marketplace); install it, run "
                    "<lit>/bin/lit setup, or set LIT_HOME")
BIB = ("@article{good, author = {Card, David}, title = {A Study of Firms}, journal = {Econometrica}, year = {2015}, "
       "doi = {10.1/x}}\n@book{bk, title = {B}}\n")


def project(tmp_path, tex="\\cite{good,bk}"):
    p = minimal_project(tmp_path)
    write(p / "paper" / "refs.bib", BIB)
    write(p / "paper" / "main.tex", "\\bibliography{refs}\n" + tex)
    return p


def fake_lit(root: Path) -> Path:
    write(root / "bin" / "lit", "#!/bin/sh\nexit 0\n")
    (root / "bin" / "lit").chmod(0o755)
    return root


def stub_lit(tmp_path, code=0, out="lookup: from the stub\\n"):
    """A lit whose `lookup` saves its stdin and LIT_PYTHON, prints `out` and a stderr line, and exits `code`."""
    home = tmp_path / "stub-lit"
    write(home / "bin" / "lit", f"""#!/bin/sh
[ "$1" = lookup ] || exit 9
cat > "{tmp_path}/payload.json"
printf '%s' "$LIT_PYTHON" > "{tmp_path}/python.txt"
printf '{out}'
echo "lit stub on stderr" >&2
exit {code}
""")
    (home / "bin" / "lit").chmod(0o755)
    return home


# --- finding lit -----------------------------------------------------------------------------------------------------
def test_a_checkout_beside_the_kit_is_found():
    assert kitlib.find_lit() == kitlib.PLUGIN_ROOT.parent / "lit"


def test_lit_home_wins_and_is_exclusive(tmp_path, monkeypatch):
    monkeypatch.setenv("LIT_HOME", str(fake_lit(tmp_path / "mine")))
    assert kitlib.find_lit() == tmp_path / "mine"
    monkeypatch.setenv("LIT_HOME", str(tmp_path / "empty"))
    assert kitlib.find_lit() is None                            # and nowhere else


def test_the_plugin_cache_highest_version_compared_as_numbers(tmp_path):
    cache = tmp_path / "cache" / "research-kit"
    kit = cache / "kit" / "0.19.0"
    kit.mkdir(parents=True)
    for v in ("0.9.0", "0.10.0", "notes"):
        fake_lit(cache / "lit" / v)
    assert kitlib.find_lit(kit) == cache / "lit" / "0.10.0"


def test_the_fixed_path_comes_last(tmp_path, monkeypatch):
    kit = tmp_path / "plugins" / "kit"
    kit.mkdir(parents=True)
    assert kitlib.find_lit(kit) is None
    data = tmp_path / "lit-data"
    data.mkdir()
    (data / "plugin").symlink_to(fake_lit(tmp_path / "somewhere"))
    monkeypatch.setenv("LIT_DATA_DIR", str(data))
    assert kitlib.find_lit(kit) == data / "plugin"
    monkeypatch.setenv("LIT_DATA_DIR", "relative")
    assert kitlib.find_lit(kit) is None


# --- the contract ----------------------------------------------------------------------------------------------------
def test_the_payload_the_python_and_the_order_of_lines(tmp_path, capfd, monkeypatch):
    monkeypatch.setenv("LIT_HOME", str(stub_lit(tmp_path)))
    p = project(tmp_path)
    code = main(["--project", str(p), "--lookup", "--skip", "bk", "--refresh", "good", "--list-uncited", "-v"])
    out, err = capfd.readouterr()
    assert code == 0
    assert out == "no DOI or URL: bk\nno stored copy: 2 cited references (sources.py check lists them)\n" \
        "lookup: from the stub\n"           # the check's lines, then lit's
    assert "lit stub on stderr" in err
    bib = str((p / "paper" / "refs.bib").resolve())
    assert json.loads((tmp_path / "payload.json").read_text()) == {
        "project": str(p.resolve()), "lists": [[bib], [bib]], "cited": ["bk", "good"], "cite_all": False,
        "skip": ["bk"], "refresh": ["good"], "list_uncited": True, "verbose": True}
    assert (tmp_path / "python.txt").read_text() == sys.executable


@pytest.mark.parametrize("args,refresh", [([], None), (["--refresh"], [])])
def test_refresh_is_null_or_a_list(tmp_path, capfd, monkeypatch, args, refresh):
    monkeypatch.setenv("LIT_HOME", str(stub_lit(tmp_path)))
    main(["--project", str(project(tmp_path)), "--lookup", *args])
    assert json.loads((tmp_path / "payload.json").read_text())["refresh"] == refresh


@pytest.mark.parametrize("lit_code,expected", [(0, 0), (1, 1), (2, 2), (9, 2), (77, 2)])
def test_lits_exit_code(tmp_path, capfd, monkeypatch, lit_code, expected):
    monkeypatch.setenv("LIT_HOME", str(stub_lit(tmp_path, code=lit_code)))
    assert main(["--project", str(project(tmp_path)), "--lookup"]) == expected
    err = capfd.readouterr().err
    assert (f"check_bib: ERROR: the lookup failed: lit exited {lit_code}" in err) == (lit_code > 2)


def test_a_missing_key_still_exits_one(tmp_path, capfd, monkeypatch):
    monkeypatch.setenv("LIT_HOME", str(stub_lit(tmp_path)))
    assert main(["--project", str(project(tmp_path, "\\cite{good,ghost}")), "--lookup"]) == 1


def test_a_missing_lit_exits_two_with_its_message(tmp_path, capfd, monkeypatch):
    monkeypatch.setenv("LIT_HOME", str(tmp_path / "empty"))
    assert main(["--project", str(project(tmp_path)), "--lookup"]) == 2
    assert ("check_bib: ERROR: the lookup needs the lit plugin (research-kit marketplace); install it, run "
            "<lit>/bin/lit setup, or set LIT_HOME") in capfd.readouterr().err
    assert main(["--project", str(project(tmp_path / "b"))]) == 0          # without --lookup, lit isn't needed


def test_one_real_run_under_kit_no_network(tmp_path, capfd):
    code = main(["--project", str(project(tmp_path)), "--lookup"])
    out, err = capfd.readouterr()
    assert code == 2, err
    assert "unchecked: good: KIT_NO_NETWORK is set" in out.splitlines()
    assert "lookup: 2 entries unchecked: KIT_NO_NETWORK is set" in out.splitlines()


def test_the_kit_has_no_lookup_code_of_its_own():
    assert not (SCRIPTS / "bib_lookup.py").exists()
    assert "bib_lookup" not in (SCRIPTS / "check_bib.py").read_text()


def test_the_search_order(tmp_path, monkeypatch):
    """One tree with every place lit can be; each removed in turn, the next one is found."""
    cache = tmp_path / "cache" / "research-kit"
    kit = cache / "kit" / "0.19.0"
    kit.mkdir(parents=True)
    sibling = fake_lit(cache / "kit" / "lit")                              # <kit>/../lit
    newer, older = fake_lit(cache / "lit" / "0.10.0"), fake_lit(cache / "lit" / "0.9.0")
    data = tmp_path / "lit-data"
    data.mkdir()
    (data / "plugin").symlink_to(fake_lit(tmp_path / "somewhere"))
    monkeypatch.setenv("LIT_DATA_DIR", str(data))
    for found, remove in ((sibling, sibling), (newer, newer), (older, older), (data / "plugin", data / "plugin")):
        assert kitlib.find_lit(kit) == found
        shutil.rmtree(remove) if not remove.is_symlink() else remove.unlink()
    assert kitlib.find_lit(kit) is None


@pytest.fixture
def locked(tmp_path):
    """A folder of mode 000 (its mode restored afterwards, so the temporary folder can be removed)."""
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0)
    yield folder
    folder.chmod(0o755)


def test_an_unreadable_place_is_not_here(tmp_path, monkeypatch, locked, capfd):
    monkeypatch.setenv("LIT_HOME", str(locked / "lit"))
    assert kitlib.find_lit() is None
    assert main(["--project", str(project(tmp_path)), "--lookup"]) == 2
    assert LIT_MISSING_LINE in capfd.readouterr().err
    monkeypatch.delenv("LIT_HOME")
    cache = tmp_path / "cache" / "research-kit"
    kit = cache / "kit" / "0.19.0"
    kit.mkdir(parents=True)
    (cache / "lit").symlink_to(locked)                                     # the plugin cache can't be read
    data = tmp_path / "lit-data"
    data.mkdir()
    (data / "plugin").symlink_to(fake_lit(tmp_path / "somewhere"))
    monkeypatch.setenv("LIT_DATA_DIR", str(data))
    assert kitlib.find_lit(kit) == data / "plugin"


def test_an_oserror_looking_for_lit_exits_2(tmp_path, monkeypatch, capfd):
    def boom():
        raise PermissionError(13, "Permission denied", "/somewhere/lit")
    monkeypatch.setattr(check_bib, "find_lit", boom)
    assert main(["--project", str(project(tmp_path)), "--lookup"]) == 2
    assert "check_bib: ERROR: couldn't look for the lit plugin: [Errno 13] Permission denied" in capfd.readouterr().err


def test_a_lit_that_crashes_is_a_failed_lookup_not_a_wrong_entry(tmp_path, monkeypatch, capfd):
    lit = tmp_path / "lit-copy"
    for part in ("bin", "scripts", ".claude-plugin"):
        shutil.copytree(LIT / part, lit / part, ignore=shutil.ignore_patterns("__pycache__"))
    (lit / "scripts" / "lit_match.py").unlink()
    assert check_bib.run_lit(lit, {}) == 2
    err = capfd.readouterr().err
    assert "check_bib: ERROR: the lookup failed: ModuleNotFoundError: No module named 'lit_match'" in err
    assert "Traceback" not in err
    monkeypatch.setenv("LIT_HOME", str(lit))
    assert main(["--project", str(project(tmp_path)), "--lookup"]) == 2


def test_a_lit_missing_a_module_its_launcher_loads_is_a_failed_lookup(tmp_path, monkeypatch, capfd):
    lit = tmp_path / "lit-copy"
    for part in ("bin", "scripts", ".claude-plugin"):
        shutil.copytree(LIT / part, lit / part, ignore=shutil.ignore_patterns("__pycache__"))
    (lit / "scripts" / "lit_paths.py").unlink()
    assert check_bib.run_lit(lit, {}) == 2
    err = capfd.readouterr().err
    assert "check_bib: ERROR: the lookup failed: ModuleNotFoundError: No module named 'lit_paths'" in err
    assert "Traceback" not in err
    monkeypatch.setenv("LIT_HOME", str(lit))
    assert main(["--project", str(project(tmp_path)), "--lookup"]) == 2
