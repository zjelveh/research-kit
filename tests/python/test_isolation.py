import os
import sys
from pathlib import Path


def test_tests_never_see_the_users_personal_layer_or_stable_path(tmp_path):
    for var in ("KIT_PERSONAL_DIR", "KIT_DATA_DIR", "KIT_VENV"):
        assert os.environ.get(var), f"{var} not set by conftest"
    home = Path.home()
    assert not Path(os.environ["KIT_PERSONAL_DIR"]).is_relative_to(home / ".config")
    data = Path(os.environ["KIT_DATA_DIR"])
    assert not data.is_relative_to(home / ".local")
    assert (data / "plugin" / "bin").resolve().parent.name == "kit"
    assert Path(os.environ["KIT_VENV"]) == Path(sys.prefix)


def test_tests_never_see_the_users_lit_folders():
    for var in ("LIT_CONFIG_DIR", "LIT_DATA_DIR", "LIT_CACHE_DIR", "LIT_STATE_DIR"):
        p = Path(os.environ[var])
        assert p.is_absolute() and not p.is_relative_to(Path.home() / ".config"), var
        assert not p.is_relative_to(Path.home() / ".local") and not p.is_relative_to(Path.home() / ".cache"), var
    assert "LIT_HOME" not in os.environ
