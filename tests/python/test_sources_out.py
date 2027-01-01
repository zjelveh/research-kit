"""A project declared out of lit's collection behaves as one without a collection (collection wiring spec §8.1). The
switch KIT_TEST_COLLECTION_OUT runs any test that way: a collection is set, lit is read as 0.8.0, and every repository
that the tests make declares itself out in a committed lit.toml (conftest, shared_kit.declared_out). These tests check
that the switch does that, and run a few of the source library's suites with it, so that it isn't forgotten."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from build_fixture import OUT, git
from shared_kit import declared_out
from sources_kit import WIDGETS, names, project, put, record, run, sha

KIT = Path(__file__).resolve().parents[2]
SUITES = ("tests/python/test_sources_check.py", "tests/python/test_sources_strays.py",
          "tests/python/test_check_bib.py")


def test_the_switch_declares_every_project_out_and_asks_lit(tmp_path, monkeypatch):
    monkeypatch.setenv(OUT, "1")
    coll = declared_out(tmp_path / "c", monkeypatch)
    p = project(tmp_path / "proj")
    assert (p / "lit.toml").read_text() == 'collection = "out"\n'
    assert git(p, "status", "--porcelain") == "" and "lit.toml" in git(p, "ls-files")
    assert json.loads(coll.lit("collection", "path", "--project-dir", p, "--json"))["project"]["state"] == "out"
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    assert any(c.startswith("collection path ") for c in coll.calls)            # lit was asked, and said out
    assert names(p) == ["pdfs/smith2019.pdf"] and not coll.path(WIDGETS).exists()
    assert [x["sha256"] for x in record(p) if x.get("file")] == [sha(WIDGETS)]
    assert not any(x.get("collected") or x.get("storing") for x in record(p))


@pytest.mark.skipif(bool(os.environ.get(OUT)), reason="this test runs the switch itself")
def test_the_source_suites_pass_with_every_project_declared_out():
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts=", *SUITES],
                          cwd=KIT, env={**os.environ, OUT: "1"}, capture_output=True, text=True, timeout=1200)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
