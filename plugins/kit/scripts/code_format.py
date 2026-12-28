#!/usr/bin/env python3
"""Formatting (code rules spec §4): Air lays out R and ruff lays out Python, each at the version the kit's
requirements pin, by the settings each finds for a file from its own path.

  code_format.py <file>...      lay out each file (kit format <file>...)

The commit check (lint_code.py) sends a file's text to the formatter on standard input with the file's real path, so a
nested settings file applies to the files under it, as it does for kit format and for editors. A project turns the
check on for a language with its settings at the top folder: air.toml or .air.toml for R; ruff.toml, .ruff.toml or
[tool.ruff] in pyproject.toml for Python. The scaffold writes air.toml and ruff.toml, with lines up to 120 characters.
"""
from __future__ import annotations

import argparse
import functools
import importlib.metadata
import os
import re
import subprocess
import sys
import sysconfig
import tomllib
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import PLUGIN_ROOT, KitError  # noqa: E402

REQUIREMENTS = PLUGIN_ROOT / "requirements.txt"
SETUP = "run kit setup"
TURN_ON = "scaffold.py add-format turns {what} on, when the user says so"     # where the check is off


@dataclass(frozen=True)
class Tool:
    lang: str                   # r or python, as research.yml names it
    label: str                  # R or Python
    program: str                # the command
    package: str                # its package on PyPI, pinned in the kit's requirements
    settings: tuple             # the top-level files that hold its settings
    written: str                # the file the scaffold writes
    text: str                   # what the scaffold writes there
    unparsable: re.Pattern      # its message for text that doesn't parse (a broken settings file exits the same way)

    def args(self, path: Path, check: bool) -> list[str]:
        """The arguments that read a file's text from standard input as the file at `path`."""
        if self.program == "air":
            return ["format", *(["--check"] if check else []), "--stdin-file-path", str(path)]
        return ["format", *(["--check"] if check else []), "--stdin-filename", str(path), "-"]


TOOLS = {
    "r": Tool("r", "R", "air", "air-formatter", ("air.toml", ".air.toml"), "air.toml",
              "# The layout of the project's R code, read by Air (kit format) and by RStudio and Positron.\n"
              "[format]\nline-width = 120\n",
              re.compile(r"^.+:\d+:\d+ parse\b", re.M)),
    "python": Tool("python", "Python", "ruff", "ruff", ("ruff.toml", ".ruff.toml"), "ruff.toml",
                   "# The layout of the project's Python code, read by ruff (kit format) and by editors.\n"
                   "line-length = 120\n",
                   re.compile(r"^error: Failed to parse ", re.M)),
}


def language(rel: str) -> str | None:
    """r or python for a code file, by its suffix; None for any other file."""
    return "python" if rel.endswith(".py") else "r" if rel.endswith((".R", ".r")) else None


def has_settings(project: Path, lang: str) -> bool:
    """Whether the project has its settings for this language's formatter at its top folder: the switch that turns
    the formatting check on (spec §4), and what keeps the scaffold from writing its own."""
    tool = TOOLS[lang]
    if any((project / name).is_file() for name in tool.settings):
        return True
    return lang == "python" and _ruff_in_pyproject(project / "pyproject.toml")


def _ruff_in_pyproject(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False
    return isinstance(data.get("tool"), dict) and "ruff" in data["tool"]


@functools.lru_cache(maxsize=1)
def pins() -> dict[str, str]:
    """{package: version} for each exact pin in the kit's requirements.txt."""
    out = {}
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        name, eq, version = line.split("#", 1)[0].strip().partition("==")
        if eq:
            out[name.strip().lower()] = version.strip()
    return out


def executable(lang: str) -> Path:
    """The formatter in the kit's environment, beside the Python running this."""
    return Path(sysconfig.get_path("scripts")) / TOOLS[lang].program


def problem(lang: str) -> str | None:
    """Why the kit's environment can't run this language's formatter at its pinned version, or None."""
    tool = TOOLS[lang]
    want = pins().get(tool.package)
    try:
        have = importlib.metadata.version(tool.package)
    except importlib.metadata.PackageNotFoundError:
        have = None
    exe = executable(lang)
    if have is None or not (exe.is_file() and os.access(exe, os.X_OK)):
        return f"the kit's environment has no {tool.program} ({tool.package} {want})"
    if have != want:
        return f"the kit's environment has {tool.package} {have}, not the pinned {want}"
    return None


def need(lang: str) -> None:
    """A KitError naming kit setup when this language's formatter can't run."""
    if (p := problem(lang)) is not None:
        raise KitError(f"{p}; {SETUP}")


def _run(project: Path, rel: str, text: str, check: bool) -> subprocess.CompletedProcess | None:
    """The formatter run on `text` as the file `rel` in the project; None when the text doesn't parse."""
    tool = TOOLS[language(rel)]
    path = project / rel
    proc = subprocess.run([str(executable(tool.lang)), *tool.args(path, check)], input=text.encode("utf-8"),
                          capture_output=True, cwd=project, env={**os.environ, "NO_COLOR": "1"})
    err = proc.stderr.decode("utf-8", "replace")
    if proc.returncode in (0, 1) and (check or proc.returncode == 0):
        return proc
    if tool.unparsable.search(err):
        return None
    raise KitError(f"{tool.program} failed on {rel} (exit {proc.returncode}): {err.strip()}")


def is_formatted(project: Path, rel: str, text: str) -> bool | None:
    """Whether `text` is what the formatter makes of it as the file `rel` (its settings found from that path); None
    when it doesn't parse."""
    proc = _run(project, rel, text, check=True)
    return None if proc is None else proc.returncode == 0


def formatted(project: Path, rel: str, text: str) -> str | None:
    """The formatter's version of `text` as the file `rel`; None when it doesn't parse."""
    proc = _run(project, rel, text, check=False)
    return None if proc is None else proc.stdout.decode("utf-8")


def as_copied(project: Path, rel: str, text: str) -> str:
    """A file the kit copies into a project, laid out by the project's settings where it has turned the check on for
    the file's language, so the copy passes the check (spec §4); unchanged elsewhere."""
    lang = language(rel)
    if lang is None or not has_settings(project, lang):
        return text
    need(lang)
    out = formatted(project, rel, text)
    if out is None:
        raise KitError(f"{TOOLS[lang].program} can't parse the kit's copy of {rel}")
    return out


def for_languages(langs: list[str], of: list[str]) -> str:
    """" for R" when the languages named are some of the project's languages `of`, and "" when they are all of them."""
    return "" if set(langs) >= set(of) else " for " + " and ".join(TOOLS[lang].label for lang in langs)


def status(project: Path, langs: list[str]) -> list[str]:
    """Session start's lines on the check (spec §4): off for the project's languages without their settings, and the
    formatter the kit's environment can't run where the check is on."""
    off = [lang for lang in langs if not has_settings(project, lang)]
    out = [f"formatting check off{for_languages(off, langs)}: {TURN_ON.format(what='it')}"] if off else []
    return out + [f"formatting check: {p}; {SETUP}" for lang in langs
                  if lang not in off and (p := problem(lang)) is not None]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kit format", description="Lay out R files with Air and Python files with ruff, "
                                 "by the settings each formatter finds for the file.")
    ap.add_argument("files", nargs="+", metavar="file")
    a = ap.parse_args(argv)
    groups: dict[str, list[str]] = {}
    for f in a.files:
        lang = language(f)
        if lang is None:
            print(f"kit format: {f} is not an R or Python file", file=sys.stderr)
            return 2
        if not Path(f).is_file():
            print(f"kit format: no file {f}", file=sys.stderr)
            return 2
        groups.setdefault(lang, []).append(f)
    for lang in groups:
        if (p := problem(lang)) is not None:
            print(f"kit format: {p}; {SETUP}", file=sys.stderr)
            return 2
    status = 0
    for lang, files in groups.items():
        proc = subprocess.run([str(executable(lang)), "format", *files])
        status = status or (1 if proc.returncode else 0)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
