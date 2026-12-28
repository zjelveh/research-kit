"""Check the files the paper starts from against analysis/inputs.yml (research-kit; declared inputs spec §4).

Run it from the project root, before the pipeline: python analysis/check_inputs.py. Each entry's path is its
param's value in analysis/params.yml, read through the project's parameter reader. It names every input that is
missing, or whose size or SHA-256 differs from the version accepted, and exits 1; with all matching it exits 0. A
folder entry (one with `files:`, folder inputs spec) is checked file by file against its listing in
analysis/inputs/<param>.sha256. A replicator runs it after obtaining the files; the run-all script runs it first.
Standard library only.
"""

# research-kit check_inputs: folder entries
from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import sys
from pathlib import Path

KEYS = ("param", "made_by", "why", "access", "sha256", "bytes", "accepted")
OPTIONAL = ("files",)  # a folder entry's patterns (folder inputs spec §1)
TEXT = ("made_by", "why", "access")
MARKER = "# research-kit check_inputs: folder entries"  # a copy without this line can't read a folder entry
LISTINGS = "inputs"  # literal: the listings' folder, beside the manifest (analysis/inputs/)
LISTING_LINE = re.compile(r"([0-9a-f]{64})  (.*)")
HEADER = (
    "# The files the paper starts from that git doesn't hold (research-kit). Each path is the param's value in\n"
    "# analysis/params.yml. Every run checks them first (analysis/check_inputs.*); kit inputs.py accept records "
    "a new version.\n"
)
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
                    raise InputsError(f'{where}: an escape other than \\" or \\\\: {text}')
                out.append(body[i + 1])
                i += 2
            else:
                out.append(body[i])
                i += 1
        return "".join(out)
    return re.split(r"\s#", t, maxsplit=1)[0].rstrip()  # a plain value ends where a comment starts, as in YAML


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
        if key not in KEYS + OPTIONAL or key in entry:
            raise InputsError(f"{where}:{n}: {'an unknown' if key not in KEYS + OPTIONAL else 'a second'} key {key}")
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
            raise InputsError(
                f"{at}: {e['param']} needs a 64-hex sha256, a whole bytes count and an accepted date (YYYY-MM-DD)"
            )
        e["bytes"] = int(e["bytes"])
        if "files" in e:
            try:
                patterns(e["files"])
            except InputsError as err:
                raise InputsError(f"{at}: {e['param']}: {err}") from None
    return entries


# --- folder entries: the walk, the match and the listing (folder inputs spec §1) ----------------------------------


def patterns(text: str) -> list[str]:
    """The patterns of a files: value, separated by " | ", each checked."""
    out = [s.strip() for s in text.split(" | ")]
    for pat in out:
        segs = pat.split("/")
        if not pat or pat.startswith("/") or any(not s for s in segs):
            raise InputsError(f"pattern {pat!r}: a path inside the folder, with no leading or doubled /")
        if any(s in (".", "..") for s in segs):
            raise InputsError(f"pattern {pat!r}: no . or .. segments")
        if any("**" in s and s != "**" for s in segs) or segs[-1] == "**":
            raise InputsError(f"pattern {pat!r}: ** only as a whole segment followed by /")
    return out


def _segment(seg: str) -> str:
    """One folder or file name of a pattern as a regex; a hidden name matches only a pattern that starts with a dot."""
    if seg == "**":
        return r"(?:[^/.][^/]*/)*"  # any number of folders, none hidden
    body = "".join("[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch) for ch in seg)
    return ("" if seg.startswith(".") else r"(?!\.)") + body


def pattern_regex(pat: str) -> re.Pattern:
    """A pattern as a regex over a path inside the folder: * and ? within a segment, **/ any folders; none of them
    matches a segment starting with "." unless the pattern's segment does; everything else literal; case-sensitive."""
    segs = pat.split("/")
    out = ""
    for i, seg in enumerate(segs):
        out += _segment(seg) + ("" if seg == "**" or i == len(segs) - 1 else "/")
    return re.compile(out)


def walk(folder: Path) -> tuple[list[str], list[str]]:
    """(files, dangling): every file under the folder as a /-path inside it, in code-point order, never entering a
    symlinked folder (the folder itself may be one); a file symlink counts as its target, a dangling one is listed
    apart."""
    files, dangling = [], []

    def go(d: Path, prefix: str) -> None:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            return
        for name in names:
            p, rel = d / name, prefix + name
            if p.is_symlink():
                if not p.exists():
                    dangling.append(rel)
                elif p.is_file():
                    files.append(rel)
            elif p.is_dir():
                go(p, rel + "/")
            elif p.is_file():
                files.append(rel)

    go(folder, "")
    return sorted(files), sorted(dangling)


def matching(folder: Path, pats: list[str]) -> tuple[list[str], list[str]]:
    """(files, dangling) under the folder that any pattern matches."""
    rx = [pattern_regex(p) for p in pats]
    files, dangling = walk(folder)
    hit = lambda rel: any(r.fullmatch(rel) for r in rx)  # noqa: E731
    return [f for f in files if hit(f)], [f for f in dangling if hit(f)]


def listing_text(hashes: dict[str, str]) -> str:
    """The listing as sha256sum writes it: <sha256>  <path>, in code-point order."""
    return "".join(f"{hashes[rel]}  {rel}\n" for rel in sorted(hashes))


def listing_sha256(text: str) -> str:
    """The listing's own SHA-256, line ends made LF first (a Windows checkout has CRLF)."""
    return hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()


def parse_listing(text: str, where: str) -> dict[str, str]:
    """{path: sha256} from a folder's listing file; `where` names the file in an error."""
    out = {}
    for n, line in enumerate(lines(text), start=1):
        if not line:
            continue
        m = LISTING_LINE.fullmatch(line)
        if not m:
            raise InputsError(f"{where}:{n}: not a listing line (<sha256>  <path>)")
        out[m.group(2)] = m.group(1)
    return out


def sha256(path: Path) -> str:
    """A file's SHA-256 digest, as hexadecimal."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):  # literal: 1 MiB reads
            h.update(block)
    return h.hexdigest()


def folder_problems(e: dict, folder: Path, listings: Path, hashes: bool = True) -> list[str]:
    """A folder entry's problems: the folder missing; its listing missing or not the one accepted; each listed file
    missing, changed, and each matching file not listed (new). Without hashes, names and the total size only."""
    param, when = e["param"], e["accepted"]
    if not folder.is_dir():
        return [f"{param}: missing ({folder})"]
    listing = listings / f"{param}.sha256"
    shown = f"analysis/{LISTINGS}/{param}.sha256"  # literal: the listing, as messages name it
    try:
        text = listing.read_text(encoding="utf-8")
    except OSError:
        return [f"{param}: its listing {shown} is missing"]
    if hashes and listing_sha256(text) != e["sha256"]:
        return [f"{param}: its listing {shown} isn't the one accepted on {when}"]
    try:
        listed = parse_listing(text, shown)
    except InputsError as err:
        return [f"{param}: {err}"]
    files, dangling = matching(folder, patterns(e["files"]))
    out = [f"{param}: {rel} missing ({folder})" for rel in sorted(set(listed) - set(files))]
    out += [
        f"{param}: {rel} is new: it matches {e['files']!r} but isn't in {shown} ({folder})"
        for rel in files
        if rel not in listed
    ]
    if hashes:
        out += [
            f"{param}: {rel}: its contents differ from the version accepted on {when} ({folder})"
            for rel in files
            if rel in listed and sha256(folder / rel) != listed[rel]
        ]
    elif not out and sum((folder / rel).stat().st_size for rel in files) != e["bytes"]:
        out.append(
            f"{param}: its files total {sum((folder / rel).stat().st_size for rel in files)} bytes, but "
            f"{e['bytes']} were accepted on {when} ({folder})"
        )
    return out


def problems(entries: list[dict], path_of, hashes: bool = True, listings: Path | None = None) -> list[str]:
    """One line per input that is missing or differs from the version accepted; empty when all match. listings: the
    folder of the folder entries' listings (analysis/inputs)."""
    out = []
    for e in entries:
        try:
            path = Path(path_of(e["param"]))
        except (KeyError, TypeError) as err:
            out.append(f"{e['param']}: no path parameter of that name ({err.args[0] if err.args else err})")
            continue
        if "files" in e:
            out += folder_problems(e, path, listings if listings is not None else Path(LISTINGS), hashes)
            continue
        if not path.is_file():
            out.append(f"{e['param']}: missing ({path})")
        elif path.stat().st_size != e["bytes"]:
            out.append(
                f"{e['param']}: {path.stat().st_size} bytes, but {e['bytes']} were accepted on {e['accepted']} ({path})"
            )
        elif hashes and sha256(path) != e["sha256"]:
            out.append(f"{e['param']}: its contents differ from the version accepted on {e['accepted']} ({path})")
    return out


def main() -> int:
    """Checks every input inputs.yml declares; 0 when all match, 1 with the problems, 2 when it can't read them."""
    here = Path(__file__).resolve().parent
    try:
        spec = importlib.util.spec_from_file_location("_kit_project_params", here / "params.py")
        params = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(params)
        entries = parse((here / "inputs.yml").read_text(encoding="utf-8-sig"))  # literal: the manifest beside it
    except (OSError, InputsError) as err:
        print(f"check_inputs: ERROR: {err}", file=sys.stderr)
        return 2
    found = problems(entries, params.param_path, listings=here / LISTINGS)
    if found:
        print(
            "check_inputs: these inputs don't match analysis/inputs.yml; obtain the accepted versions, or accept the "
            "new ones (research-kit's inputs.py accept) with the user's agreement:\n  " + "\n  ".join(found),
            file=sys.stderr,
        )
        return 1
    print(f"inputs: {len(entries)} match analysis/inputs.yml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
