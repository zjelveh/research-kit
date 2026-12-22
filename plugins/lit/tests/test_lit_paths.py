"""lit's metadata, folders, version and settings (lit spec §3)."""
import json
from pathlib import Path

import pytest

import lit_paths
from collection_kit import coll, set_collection  # noqa: F401 - coll is a fixture
from lit_paths import LitError

REPO = Path(__file__).resolve().parents[3]


def test_the_plugin_and_the_marketplace():
    plugin = json.loads((REPO / "plugins" / "lit" / ".claude-plugin" / "plugin.json").read_text())
    kit = json.loads((REPO / "plugins" / "kit" / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["name"] == "lit" and plugin["version"] == lit_paths.version() == "0.7.1"
    assert plugin["license"] == "MIT AND Apache-2.0" and plugin["author"] == kit["author"]
    market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())
    entry = next(p for p in market["plugins"] if p["name"] == "lit")
    assert entry["source"] == "./plugins/lit" and entry["description"]


@pytest.mark.parametrize("fn,var,xdg,fallback", [
    ("config_dir", "LIT_CONFIG_DIR", "XDG_CONFIG_HOME", ".config"),
    ("data_dir", "LIT_DATA_DIR", "XDG_DATA_HOME", ".local/share"),
    ("cache_dir", "LIT_CACHE_DIR", "XDG_CACHE_HOME", ".cache"),
    ("state_dir", "LIT_STATE_DIR", "XDG_STATE_HOME", ".local/state")])
def test_the_folders(monkeypatch, tmp_path, fn, var, xdg, fallback):
    get = getattr(lit_paths, fn)
    monkeypatch.setenv(var, str(tmp_path / "set"))
    assert get() == tmp_path / "set"
    monkeypatch.delenv(var)
    monkeypatch.setenv(xdg, str(tmp_path / "xdg"))
    assert get() == tmp_path / "xdg" / "lit"
    monkeypatch.setenv(xdg, "relative")                     # the XDG spec ignores a relative path
    assert get() == Path.home() / fallback / "lit"
    monkeypatch.setenv(var, "relative")
    with pytest.raises(LitError, match=f"{var}='relative' must be an absolute path"):
        get()


def test_settings_default_when_there_is_no_file():
    assert lit_paths.settings() == {"contact_email": "", "library_proxy": "", "library_search": "",
                                    "user_agent_name": "research-kit-lit", "collection": ""}
    assert lit_paths.user_agent() == "research-kit-lit/0.7.1"


def test_the_collection_setting(coll):
    assert lit_paths.collection_dir() == coll
    (lit_paths.config_dir() / "settings.toml").unlink()
    assert lit_paths.collection_dir() is None                  # no file: no collection
    set_collection("~/Dropbox/lit-collection")                 # the README's example; the folder need not exist
    assert lit_paths.collection_dir() == Path.home() / "Dropbox" / "lit-collection"


def test_the_template_is_written_once_and_reads_as_the_defaults():
    path = lit_paths.write_settings_template()
    assert path == lit_paths.config_dir() / "settings.toml" and lit_paths.settings()["contact_email"] == ""
    path.write_text(path.read_text().replace('contact_email = ""', 'contact_email = "someone@example.org"'))
    assert lit_paths.write_settings_template() is None                      # never overwritten
    assert lit_paths.settings()["contact_email"] == "someone@example.org"


@pytest.mark.parametrize("text,msg", [
    ('contact_email = 5\n', "contact_email: must be a quoted string"),
    ('contact_email = "not an address"\n', "contact_email: not an email address"),
    ('colour = "blue"\n', "colour: not a setting"),
    ('user_agent_name = "me@example.org"\n', "user_agent_name: letters, digits"),
    ('library_search = "https://catalog.example.edu/search"\n', "library_search: needs {query}"),
    ('library_proxy = "proxy.example.edu"\n', "library_proxy: a URL"),
    ('collection = "notes/lit-collection"\n', "collection: an absolute path"),
    ('collection = "/tmp/lit-collection"\n', "collection: /tmp/lit-collection is in a temporary folder"),
    ('collection = 5\n', "collection: must be a quoted string"),
    ('contact_email = "\n', "settings.toml")])
def test_a_bad_setting_names_its_key(text, msg):
    lit_paths.config_dir().mkdir(parents=True)
    (lit_paths.config_dir() / "settings.toml").write_text(text)
    with pytest.raises(LitError, match=msg):
        lit_paths.settings()


def test_secrets_are_scrubbed(monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "k-secret-1")
    monkeypatch.setenv("S2_API_KEY", "s2-secret-2")
    lit_paths.config_dir().mkdir(parents=True)
    (lit_paths.config_dir() / "settings.toml").write_text('contact_email = "someone@example.org"\n')
    text = ("https://api.openalex.org/works?api_key=k-secret-1&mailto=someone%40example.org&email=x@y.z "
            "x-api-key: s2-secret-2 someone@example.org")
    out = lit_paths.scrub(text, lit_paths.secrets())
    for secret in ("k-secret-1", "s2-secret-2", "someone@example.org", "someone%40example.org", "x@y.z"):
        assert secret not in out, secret
    assert "api_key=[removed]" in out and "mailto=[removed]" in out and lit_paths.scrub(text) == out


def test_a_scrubbed_json_body_with_an_escaped_quote_still_parses():
    body = json.dumps({"echo": json.dumps({"u": "https://x.org/?email=abc"})})
    assert '\\"https://x.org/?email=abc\\"' in body
    out = lit_paths.scrub(body, [])
    assert json.loads(json.loads(out)["echo"]) == {"u": "https://x.org/?email=[removed]"}
