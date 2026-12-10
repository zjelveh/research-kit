"""lit's tests (lit spec §10): HOME and every lit and kit folder temporary; LIT_NO_NETWORK and KIT_NO_NETWORK set;
the kit's loopback-only socket guard. Later tasks add `net` (a replayed network) and the in-process lookup."""
import json  # noqa: F401 - used by fixtures added in later tasks
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "plugins" / "lit" / "scripts"))
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import net_guard  # noqa: E402

UNSET = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "LIT_HOME", "LIT_PYTHON",
         "OPENALEX_API_KEY", "S2_API_KEY", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR", "LIT_CLAUDE_PROJECTS")


def pytest_runtest_setup(item):
    """A test marked needs_poppler is skipped where pdftotext or pdftoppm is missing."""
    if item.get_closest_marker("needs_poppler") and not (shutil.which("pdftotext") and shutil.which("pdftoppm")):
        pytest.skip("needs poppler (pdftotext and pdftoppm)")


@pytest.fixture(autouse=True)
def lit_env(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("lit-home")
    monkeypatch.setenv("HOME", str(home))
    for var in ("CONFIG", "DATA", "CACHE", "STATE"):
        monkeypatch.setenv(f"LIT_{var}_DIR", str(home / "lit" / var.lower()))
    for var in UNSET:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LIT_NO_NETWORK", "1")
    monkeypatch.setenv("KIT_NO_NETWORK", "1")
    for var in ("PERSONAL", "DATA", "CACHE"):           # the kit's folders, for the tests that drive check_bib
        monkeypatch.setenv(f"KIT_{var}_DIR", str(home / "kit" / var.lower()))
    net_guard.install(monkeypatch)
    return home


@pytest.fixture(autouse=True)
def lookup_in_process(monkeypatch):
    """check_bib.run_lit -> lit_lookup.lookup in this process, the payload round-tripped through JSON (lit spec §7):
    the moved lookup tests drive check_bib.main and replace lit_lookup.fetch, as they replaced bib_lookup.fetch."""
    check_bib = sys.modules.get("check_bib")
    if check_bib is not None:
        import lit_lookup
        monkeypatch.setattr(check_bib, "run_lit",
                            lambda lit_dir, payload: lit_lookup.lookup(json.loads(json.dumps(payload))))


@pytest.fixture
def net(monkeypatch):
    """The network, replayed: lit_http.transport answers from a FakeNet, LIT_NO_NETWORK is lifted, and waits are
    recorded, not slept."""
    import lit_download
    import lit_fake
    import lit_http
    fake = lit_fake.FakeNet()
    monkeypatch.delenv("LIT_NO_NETWORK")
    monkeypatch.setattr(lit_http, "transport", fake)
    monkeypatch.setattr(lit_download, "hop", fake.hop)
    monkeypatch.setattr(lit_download, "resolve", fake.resolve)
    monkeypatch.setattr(lit_http, "_sleep", fake.sleeps.append)
    return fake
