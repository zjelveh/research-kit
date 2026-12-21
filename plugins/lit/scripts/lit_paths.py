"""lit's folders, version, settings, secrets and fixed path (lit spec §3). Standard library only; Python 3.11+."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import tempfile
import tomllib
import urllib.parse
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SETTINGS_DEFAULTS = {"contact_email": "", "library_proxy": "", "library_search": "",
                     "user_agent_name": "research-kit-lit", "collection": ""}
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
LONE_SURROGATE_RE = re.compile("[\ud800-\udfff]")
SECRET_PARAM_RE = re.compile(r"((?:api_key|mailto|email)=)[^&\s\"'<>\\]+", re.I)   # \ ends it: a JSON \" stays
SETTINGS_TEMPLATE = '''# lit's settings (lit spec §3). lit writes this file once and never changes it; Claude never fills it in.

# Your email, sent as `mailto` to OpenAlex and Crossref only (their polite pools), and by the kit's reference
# lookup to OpenAlex. Leave it empty to send none.
contact_email = ""

# A library proxy prefix; DOI links in the library list go through it. For example:
# library_proxy = "https://proxy.example.edu/login?url="
library_proxy = ""

# A catalogue search URL with {query}, for papers without a DOI (books, chapters) in the library list.
library_search = ""

# The user agent's name; lit adds its version. No address goes in it.
user_agent_name = "research-kit-lit"
'''


TEMPORARY = ("/tmp", "/var/tmp", "/dev/shm")              # emptied at a restart, or by a cleanup


class LitError(Exception):
    """A fail-hard error whose message is meant for the user; exit_code is the command's exit."""
    exit_code = 2


def env_dir(var: str, xdg: str, fallback: Path) -> Path:
    """$var, which must be absolute; else $xdg/lit when $xdg is absolute (the XDG spec ignores a relative one);
    else fallback/lit."""
    if os.environ.get(var):
        p = Path(os.environ[var]).expanduser()
        if not p.is_absolute():
            raise LitError(f"{var}={os.environ[var]!r} must be an absolute path")
        return p
    base = os.environ.get(xdg)
    return (Path(base) if base and Path(base).is_absolute() else fallback) / "lit"


def config_dir() -> Path:
    return env_dir("LIT_CONFIG_DIR", "XDG_CONFIG_HOME", Path.home() / ".config")


def data_dir() -> Path:
    return env_dir("LIT_DATA_DIR", "XDG_DATA_HOME", Path.home() / ".local" / "share")


def cache_dir() -> Path:
    return env_dir("LIT_CACHE_DIR", "XDG_CACHE_HOME", Path.home() / ".cache")


def state_dir() -> Path:
    return env_dir("LIT_STATE_DIR", "XDG_STATE_HOME", Path.home() / ".local" / "state")


def temporary(path: Path) -> bool:
    """Whether a path, its symlinks followed, is in a folder that the system empties: the usual ones, its own (TMPDIR),
    and Claude Code's own folder for its scratchpads (claude-<uid>) under CLAUDE_CODE_TMPDIR, when that moves them."""
    path = Path(path).resolve()
    moved = os.environ.get("CLAUDE_CODE_TMPDIR")
    claude = [Path(moved).expanduser() / f"claude-{os.getuid()}"] if moved else []
    return any(path.is_relative_to(Path(root).expanduser().resolve())
               for root in (*TEMPORARY, tempfile.gettempdir(), *claude))


def version() -> str:
    try:
        return json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "unknown"


def settings() -> dict:
    """<config>/settings.toml over the defaults; a bad value stops lit with its key."""
    path = config_dir() / "settings.toml"
    if not path.is_file():
        return dict(SETTINGS_DEFAULTS)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise LitError(f"{path}: {e}") from None
    out = dict(SETTINGS_DEFAULTS)
    for key, value in data.items():
        if key not in SETTINGS_DEFAULTS:
            raise LitError(f"{path}: {key}: not a setting (settings: {', '.join(SETTINGS_DEFAULTS)})")
        if not isinstance(value, str):
            raise LitError(f"{path}: {key}: must be a quoted string")
        out[key] = value.strip()
    if out["contact_email"] and not EMAIL_RE.fullmatch(out["contact_email"]):
        raise LitError(f"{path}: contact_email: not an email address")
    if not NAME_RE.fullmatch(out["user_agent_name"]):
        raise LitError(f"{path}: user_agent_name: letters, digits, '.', '_' and '-' only (no address)")
    if out["library_search"] and "{query}" not in out["library_search"]:
        raise LitError(f"{path}: library_search: needs {{query}} where the title goes")
    if out["library_proxy"] and not out["library_proxy"].startswith(("https://", "http://")):
        raise LitError(f"{path}: library_proxy: a URL prefix starting with https://")
    if out["collection"]:
        folder = Path(out["collection"]).expanduser()
        if not folder.is_absolute():
            raise LitError(f'{path}: collection: an absolute path to the collection\'s folder, such as '
                           f'"~/Dropbox/lit-collection"')
        if temporary(folder):
            raise LitError(f"{path}: collection: {out['collection']} is in a temporary folder, which the system "
                           "empties; choose a folder that lasts")
    return out


def collection_dir() -> Path | None:
    """The collection's folder (collection spec §2.1), ~ expanded; None when no collection is set. Nothing in lit
    does anything with the collection, or says anything of it, when this is None, outside `lit collection`."""
    value = settings()["collection"]
    return Path(value).expanduser() if value else None


def user_agent() -> str:
    """<user_agent_name>/<lit version>: no address, name or URL."""
    return f"{settings()['user_agent_name']}/{version()}"


def write_settings_template() -> Path | None:
    """Write the commented template once; never overwrite. Returns the path when it wrote it."""
    path = config_dir() / "settings.toml"
    if path.exists():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SETTINGS_TEMPLATE, encoding="utf-8")
    return path


def secrets() -> list[str]:
    """The values never written or printed: the keys and the contact email."""
    found = [os.environ.get("OPENALEX_API_KEY"), os.environ.get("S2_API_KEY")]
    with contextlib.suppress(LitError):
        found.append(settings()["contact_email"])
    return [s for s in found if s and len(s) >= 4]


def utf8_safe(text: str) -> str:
    """Text that encodes as UTF-8: a lone surrogate (an answer's or an agent's \\ud800 escape, which json.loads keeps)
    becomes U+FFFD, so writing or hashing it can't stop lit."""
    return LONE_SURROGATE_RE.sub("\ufffd", text)


def scrub(text: str, found: list[str] | None = None) -> str:
    """Every secret (as is and URL-quoted) and every api_key=, mailto= and email= value replaced by `[removed]`, which
    leaves JSON and XML bodies readable (`<removed>` would break XML)."""
    for s in sorted(secrets() if found is None else found, key=len, reverse=True):
        for form in dict.fromkeys((s, urllib.parse.quote(s, safe=""), urllib.parse.quote_plus(s))):
            text = text.replace(form, "[removed]")
    return SECRET_PARAM_RE.sub(r"\1[removed]", text)


def in_linked_worktree(path: Path) -> bool:
    """Whether `path` is in a git linked worktree, told without running git: the first .git found walking up is a file
    whose first line is `gitdir: <path>` (relative to that file's folder) with a `worktrees` part, as in
    <common>/.git/worktrees/<name>. A .git folder, a submodule's .git file (<super>/.git/modules/...), no .git, or one
    that can't be read: not a worktree."""
    path = Path(path).resolve()
    for folder in (path, *path.parents):
        dot = folder / ".git"
        try:
            if dot.is_dir():
                return False
            if not dot.is_file():
                continue
            with dot.open(encoding="utf-8", errors="replace", newline="\n") as fh:
                first = fh.readline().removesuffix("\n")   # as the lit hook's sh `read`: a \r or a space stays
        except OSError:
            return False
        if not first.startswith("gitdir:"):
            return False
        gitdir = first.removeprefix("gitdir:").lstrip(" \t")
        return bool(gitdir) and "worktrees" in (folder / gitdir).parts
    return False


def _has_lit(cand: Path) -> bool:
    """Whether cand/bin/lit is a file; a folder that can't be read is not a working copy."""
    try:
        return (cand / "bin" / "lit").is_file()
    except OSError:
        return False


def link_fixed_path(plugin: Path = PLUGIN_ROOT) -> Path | None:
    """Point <data>/plugin at `plugin`, atomically (the fixed path, lit spec §3). A copy in a git linked worktree leaves
    a link that already leads to a working copy (<link>/bin/lit is a file) alone, since the worktree may be removed;
    the folder it leads to is returned. Else None: the link now leads to `plugin`."""
    link = data_dir() / "plugin"
    if link.is_symlink() and Path(os.readlink(link)) == plugin:
        return None
    if link.exists() and not link.is_symlink():
        raise LitError(f"{link} exists and is not a symlink; remove it")
    if link.is_symlink() and _has_lit(link) and in_linked_worktree(plugin):
        target = link.resolve()
        return None if target == Path(plugin).resolve() else target
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(f".plugin.{os.getpid()}")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    os.symlink(plugin, tmp, target_is_directory=True)
    try:
        os.replace(tmp, link)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    return None


def setup() -> int:
    """`lit setup`: the settings template (once), the fixed path, and whether poppler is there."""
    try:
        written = write_settings_template()
        kept = link_fixed_path(PLUGIN_ROOT)
    except (LitError, OSError) as e:
        print(f"lit setup: ERROR: {e}", file=sys.stderr)
        return 2
    where = config_dir() / "settings.toml"
    print(f"lit: settings template written to {where}; the user fills in contact_email, or leaves it empty"
          if written else f"lit: settings kept at {where}")
    link = data_dir() / "plugin"
    print(f"lit: {link} -> {PLUGIN_ROOT}" if kept is None else
          f"lit: {link} left at {kept}; this plugin ({PLUGIN_ROOT}) is in a git worktree, so commands through the "
          "fixed path run that copy")
    if kept is None and in_linked_worktree(PLUGIN_ROOT):
        print("lit: this plugin is in a git worktree; before removing the worktree, point the fixed path at another "
              "copy with that copy's `bin/lit setup`")
    if shutil.which("pdftotext") and shutil.which("pdftoppm"):
        print("lit: poppler (pdftotext, pdftoppm) found")
    else:
        print("lit: poppler (pdftotext, pdftoppm) missing; /lit:retrieve, and /lit:screen at full text, need it: "
              "apt install poppler-utils, or brew install poppler")
    return 0
