"""Check the files the paper starts from against analysis/inputs.yml (research-kit; declared inputs spec §4).

Run it from the project root, before the pipeline: python analysis/check_inputs.py. Each entry's path is its
param's value in analysis/params.yml, read through the project's parameter reader. It names every input that is
missing, or whose size or SHA-256 differs from the version accepted, and exits 1; with all matching it exits 0. A
replicator runs it after obtaining the files; the run-all script runs it first. Standard library only.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from pathlib import Path

KEYS = ("param", "made_by", "why", "access", "sha256", "bytes", "accepted")
TEXT = ("made_by", "why", "access")
HEADER = ("# The files the paper starts from that git doesn't hold (research-kit). Each path is the param's value in\n"
          "# analysis/params.yml. Every run checks them first (analysis/check_inputs.*); kit inputs.py accept records "
          "a new version.\n")
LINE = re.compile(r"(?P<lead>- |  )(?P<key>[a-z][a-z0-9_]*):(?: (?P<value>.*))?")
WHERE = "analysis/inputs.yml"  # literal: the manifest, as messages name it
SHA = re.compile(r"[0-9a-f]{64}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")  # literal: YYYY-MM-DD
COUNT = re.compile(r"[0-9]+")


class InputsError(Exception):
    pass


def scalar(text: str, where: str) -> str:
    """A value as YAML writes a simple one: 'single-quoted' ('' is a quote), "double-quoted" (\\" and \\\\), or
    plain."""
    t = text.strip()
    if t.startswith("'"):
        if len(t) < 2 or not t.endswith("'") or "'" in t[1:-1].replace("''", ""):
            raise InputsError(f"{where}: unbalanced single quotes: {text}")
        return t[1:-1].replace("''", "'")
    if t.startswith('"'):
        if len(t) < 2 or not t.endswith('"'):
            raise InputsError(f"{where}: unbalanced double quotes: {text}")
        out, i, body = [], 0, t[1:-1]
        while i < len(body):
            if body[i] == "\\":
                if i + 1 >= len(body) or body[i + 1] not in '"\\':
                    raise InputsError(f"{where}: an escape other than \\\" or \\\\: {text}")
                out.append(body[i + 1])
                i += 2
            else:
                out.append(body[i])
                i += 1
        return "".join(out)
    return re.split(r"\s#", t, maxsplit=1)[0].rstrip()   # a plain value ends where a comment starts, as in YAML


def lines(text: str) -> list[str]:
    """The manifest's lines, as R's readLines() gives them: a BOM dropped, and CRLF, CR and LF all line ends."""
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def parse(text: str, where: str = WHERE) -> list[dict]:
    """The manifest's entries, checked: every key once, a param once, a SHA-256, a size and a date."""
    entries: list[dict] = []
    for n, line in enumerate(lines(text), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = LINE.fullmatch(line.rstrip())
        if not m or (m["lead"] == "  " and not entries):
            raise InputsError(f"{where}:{n}: not a manifest line: {line}")
        if m["lead"] == "- ":
            entries.append({"_line": n})
        key, entry = m["key"], entries[-1]
        if key not in KEYS or key in entry:
            raise InputsError(f"{where}:{n}: {'an unknown' if key not in KEYS else 'a second'} key {key}")
        entry[key] = scalar(m["value"] or "", f"{where}:{n}")
    seen = set()
    for e in entries:
        at = f"{where}:{e.pop('_line')}"
        missing = [k for k in KEYS if k not in e]
        if missing:
            raise InputsError(f"{at}: the entry lacks {', '.join(missing)}")
        if e["param"] in seen:
            raise InputsError(f"{at}: {e['param']} is listed twice")
        seen.add(e["param"])
        if not SHA.fullmatch(e["sha256"]) or not COUNT.fullmatch(e["bytes"]) or not DATE.fullmatch(e["accepted"]):
            raise InputsError(f"{at}: {e['param']} needs a 64-hex sha256, a whole bytes count and an accepted date "
                              "(YYYY-MM-DD)")
        e["bytes"] = int(e["bytes"])
    return entries


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):  # literal: 1 MiB reads
            h.update(block)
    return h.hexdigest()


def problems(entries: list[dict], path_of, hashes: bool = True) -> list[str]:
    """One line per input that is missing or differs from the version accepted; empty when all match."""
    out = []
    for e in entries:
        try:
            path = Path(path_of(e["param"]))
        except (KeyError, TypeError) as err:
            out.append(f"{e['param']}: no path parameter of that name ({err.args[0] if err.args else err})")
            continue
        if not path.is_file():
            out.append(f"{e['param']}: missing ({path})")
        elif path.stat().st_size != e["bytes"]:
            out.append(f"{e['param']}: {path.stat().st_size} bytes, but {e['bytes']} were accepted on {e['accepted']} "
                       f"({path})")
        elif hashes and sha256(path) != e["sha256"]:
            out.append(f"{e['param']}: its contents differ from the version accepted on {e['accepted']} ({path})")
    return out


def main() -> int:
    here = Path(__file__).resolve().parent
    try:
        spec = importlib.util.spec_from_file_location("_kit_project_params", here / "params.py")
        params = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(params)
        entries = parse((here / "inputs.yml").read_text(encoding="utf-8-sig"))  # literal: the manifest beside it
    except (OSError, InputsError) as err:
        print(f"check_inputs: ERROR: {err}", file=sys.stderr)
        return 2
    found = problems(entries, params.param_path)
    if found:
        print("check_inputs: these inputs don't match analysis/inputs.yml; obtain the accepted versions, or accept the "
              "new ones (research-kit's inputs.py accept) with the user's agreement:\n  " + "\n  ".join(found),
              file=sys.stderr)
        return 1
    print(f"inputs: {len(entries)} match analysis/inputs.yml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
