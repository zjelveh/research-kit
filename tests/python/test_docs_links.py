"""The front page, the guide pages and lit's README link to files and headings that exist (README overhaul spec)."""
import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("export_public", REPO / "bin" / "export_public.py")
export_public = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export_public)
GUIDE_PAGES = ("install", "how-it-works", "code-and-parameters", "numbers-tables-figures", "writing", "replication",
               "customizing")
FENCE = re.compile(r"^\s*(```|~~~)")
CODE_SPAN = re.compile(r"(`+)(.+?)\1")
LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")


def docs():
    return [REPO / "README.md", *sorted((REPO / "guide").glob("*.md")), REPO / "plugins" / "lit" / "README.md"]


def prose_lines(path):
    """The lines outside fenced code blocks."""
    inside = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            inside = not inside
        elif not inside:
            yield line


def slug(heading):
    """GitHub's anchor for a heading: link text kept, lowercase, punctuation but hyphens and underscores dropped,
    spaces to hyphens."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path):
    seen, out = {}, set()
    for line in prose_lines(path):
        m = HEADING.match(line)
        if m:
            base = slug(m.group(2))
            n = seen.get(base, 0)
            out.add(base if n == 0 else f"{base}-{n}")
            seen[base] = n + 1
    return out


def links(path):
    for line in prose_lines(path):
        for target in LINK.findall(CODE_SPAN.sub("", line)):
            if not re.match(r"[a-z][a-z0-9+.-]*:", target, re.I):          # http:, https:, mailto: are outside
                yield target


def test_the_slug_follows_githubs_rules():
    assert slug("The paper's checks") == "the-papers-checks"
    assert slug("`/kit:figures`") == "kitfigures"
    assert slug("Install and quick start") == "install-and-quick-start"
    assert slug("Folders and environment variables") == "folders-and-environment-variables"
    assert slug("What `check_bib.py --lookup` sends") == "what-check_bibpy---lookup-sends"


def test_every_page_exists_and_the_front_page_links_to_each():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    for page in GUIDE_PAGES:
        assert (REPO / "guide" / f"{page}.md").is_file(), page
        assert f"](guide/{page}.md)" in readme, page
        assert "](../README.md)" in (REPO / "guide" / f"{page}.md").read_text(encoding="utf-8"), page
    assert "](plugins/lit/README.md)" in readme
    assert "](../../README.md)" in (REPO / "plugins" / "lit" / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("path", docs(), ids=lambda p: p.relative_to(REPO).as_posix())
def test_relative_links_and_anchors_resolve(path):
    bad = []
    for target in links(path):
        file, _, anchor = target.partition("#")
        dest = (path.parent / file).resolve() if file else path
        if not dest.exists():
            bad.append(f"{target}: no such file")
        elif dest.is_relative_to(REPO) and export_public.excluded(dest.relative_to(REPO).as_posix()):
            bad.append(f"{target}: the public copy leaves this out (bin/export_public.py EXCLUDE)")
        elif anchor and dest.suffix == ".md" and anchor not in anchors(dest):
            bad.append(f"{target}: no heading #{anchor} in {dest.relative_to(REPO).as_posix()}")
        elif anchor and dest.suffix != ".md":
            bad.append(f"{target}: an anchor into a file that isn't Markdown")
    assert not bad, bad
    assert list(links(path)), "no relative links found: the pattern may be wrong"
