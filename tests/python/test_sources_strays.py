"""sources.py strays (source library spec §4.7, §10.5): which folders it looks in, what it lists and what it leaves out,
--ignore and --names. Claude Code's folders are invented."""
import os
import shutil

import pytest

import source_strays
from build_fixture import git
from sources_kit import FILLER, Claude, html, linked, pdf, project, put, reasons, rows, run

BIG = 40 * 1024
LONG = html("A saved page", " ".join(FILLER * 12))


@pytest.fixture
def p(tmp_path):
    return project(tmp_path)


@pytest.fixture
def claude(tmp_path, monkeypatch):
    return Claude(tmp_path, monkeypatch)


def strays(p, capsys, *args):
    capsys.readouterr()
    code = run(p, "strays", *args)
    out = capsys.readouterr()
    return code, out.out + out.err


def doc(text, **more):
    return pdf(text, pad=BIG, **more)


def listed(out):
    return sorted(x.strip().rsplit(" (", 1)[0] for x in out.splitlines() if x.startswith("  ") and " KB)" in x)


def test_documents_of_this_session_are_listed_by_folder(p, claude, capsys):
    s = claude.scratch(p)
    put(s / "a.pdf", doc("One"))
    put(s / "deep" / "download", doc("Two"))                                # a PDF by its bytes, whatever its name
    put(s / "page.html", LONG)
    put(s / "book.epub", epub())
    put(claude.results(p) / "webfetch-1.pdf", doc("Three"))
    put(claude.scratch(p, "s-2") / "other.pdf", doc("Of another session"))
    code, out = strays(p, capsys)
    assert code == 1 and listed(out) == ["a.pdf", "book.epub", "download", "page.html", "webfetch-1.pdf"]
    assert "only in a temporary folder (5)" in out and f"{s}:\n" in out and f"{s / 'deep'}:\n" in out
    code, out = strays(p, capsys, "--all")
    assert code == 1 and len(listed(out)) == 6


def epub():
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("text", "x" * BIG)
    return buf.getvalue()


def test_what_is_left_out_is_counted(p, claude, tmp_path, capsys):
    s = claude.scratch(p)
    put(s / "small.pdf", pdf("Small"))
    put(s / "short.html", html(text="Short."))
    kept = put(tmp_path / "kept.pdf", doc("In the library"))
    assert run(p, "add", kept, "--name", "kept") == 0
    shutil.copy(kept, s / "kept.pdf")
    shutil.copy(put(p / "notes" / "lit" / "searches" / "r" / "pdfs" / "W0001.pdf", doc("In a lit run")), s / "run.pdf")
    shutil.copy(put(p / "paper" / "figures" / "f.pdf", doc("In the paper")), s / "f.pdf")
    put(s / "first.pdf", doc("Twice"))
    put(s / "second.pdf", doc("Twice"))
    put(s / "draft.pdf", doc("Compiled"))
    put(s / "draft.tex", b"\\documentclass{article}")
    put(s / "plot.pdf", doc("Plot", info="/Producer (Matplotlib pdf backend v3.8.2)"))
    put(s / "rplot.pdf", doc("Plot of R", info="/Creator (R) /Producer (R 4.3.1)"))
    put(s / "cairo.pdf", doc("Plot of cairo", info="/Producer (cairo 1.16.0 \\(https://cairographics.org\\))"))
    put(s / "repo" / "docs" / "manual.pdf", doc("A manual"))
    git(s / "repo", "init", "-q")
    put(s / "notes.txt", b"A text that names <html>" + b" " * BIG)
    (s / "link.pdf").symlink_to(kept)
    code, out = strays(p, capsys)
    assert code == 1 and listed(out) == ["first.pdf"]
    assert "left out: 2 smaller, 3 in the project, 1 with the same bytes as another, 1 beside a .tex of the same " \
        "name, 3 made by plotting software, 1 inside a git checkout\n" in out


def test_a_document_that_a_browser_or_a_word_processor_printed_is_no_plot(p, claude, capsys):
    s = claude.scratch(p)
    for name, info, pages in (("firefox.pdf", "/Creator (Mozilla Firefox 120) /Producer (cairo 1.17.4)", 1),
                              ("mac.pdf", "/Creator (Safari) /Producer (macOS Version 14 Quartz PDFContext)", 1),
                              ("long.pdf", "/Producer (macOS Version 14 Quartz PDFContext)", 3)):
        put(s / name, doc(name, info=info, pages=pages))
    put(s / "plot.pdf", doc("plot", info="/Producer (macOS Version 14 Quartz PDFContext)"))
    assert listed(strays(p, capsys)[1]) == ["firefox.pdf", "long.pdf", "mac.pdf"]


def test_plots_are_told_without_poppler_too(p, claude, capsys, monkeypatch):
    monkeypatch.setattr(source_strays, "have", lambda tool: False)
    s = claude.scratch(p)
    put(s / "plot.pdf", doc("Plot", info="/Producer (Matplotlib pdf backend v3.8.2)"))
    put(s / "paper.pdf", doc("Paper", info="/Producer (pdfTeX-1.40)"))
    assert listed(strays(p, capsys)[1]) == ["paper.pdf"]


def test_a_file_that_only_a_worktree_or_a_link_has_is_still_listed(p, claude, tmp_path, capsys):
    """The worktree goes, and a link keeps nothing."""
    s, wt = claude.scratch(p), linked(p)
    put(wt / "notes" / "a.pdf", doc("Only there"))
    put(s / "a.pdf", doc("Only there"))
    b = put(s / "b.pdf", doc("Linked"))
    (p / "notes" / "b.pdf").symlink_to(b)
    assert listed(strays(p, capsys)[1]) == ["a.pdf", "b.pdf"]


def test_the_worktrees_sessions_count_and_another_projects_are_never_opened(p, claude, tmp_path, capsys, monkeypatch):
    wt = linked(p, "feature.x")
    put(claude.scratch(wt) / "wt.pdf", doc("From the worktree"))
    put(claude.results(wt, "s-9") / "webfetch-2.pdf", doc("From another session there"))
    gone = p / ".claude" / "worktrees" / "gone"
    put(claude.scratch(gone, "s-8") / "gone.pdf", doc("From a worktree that was removed"))
    other = claude.root / (claude.name(p) + "-other")                       # /.../proj-other, or a folder of this one
    put(other / "s-1b" / "scratchpad" / "secret.pdf", doc("Another project's"))
    put(claude.config / "projects" / (claude.name(p) + "-other") / "s-1b" / "tool-results" / "x.pdf", doc("And there"))
    opened = watch(monkeypatch)
    assert listed(strays(p, capsys)[1]) == ["wt.pdf"]
    code, out = strays(p, capsys, "--all")
    assert listed(out) == ["gone.pdf", "webfetch-2.pdf", "wt.pdf"] and "not read" not in out
    assert listed(strays(wt, capsys)[1]) == ["wt.pdf"]
    theirs = [x for x in opened if claude.name(p) + "-other" in x]
    assert all(x.endswith(("/s-1/scratchpad", "/s-1/tool-results")) for x in theirs), theirs


def watch(monkeypatch) -> list[str]:
    """Every folder that is listed, walked or looked up, from now on: a folder that is opened is listed."""
    seen = []
    real_listdir, real_scandir, real_isdir = os.listdir, os.scandir, os.path.isdir

    def listdir(path="."):
        seen.append(str(path))
        return real_listdir(path)

    def scandir(path="."):
        seen.append(str(path))
        return real_scandir(path)

    def isdir(path):
        seen.append(str(path))
        return real_isdir(path)
    monkeypatch.setattr(os, "listdir", listdir)
    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(os.path, "isdir", isdir)
    return seen


def test_two_projects_in_one_repository_never_see_each_others_sessions(tmp_path, claude, capsys, monkeypatch):
    """R/a and R/b, and a Claude Code worktree of R: a's --all lists a's sessions only, never one at the worktree's top
    or in b."""
    from build_fixture import init_repo, minimal_project
    repo = tmp_path / "R"
    a, b = minimal_project(repo / "a"), minimal_project(repo / "b")
    init_repo(repo)
    wt = repo / ".claude" / "worktrees" / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
    gone = repo / ".claude" / "worktrees" / "gone"
    for folder, session, name in ((wt / "b" / "proj", "s-9", "b-in-worktree.pdf"), (wt, "s-8", "worktree-top.pdf"),
                                  (b, "s-7", "b-main.pdf"), (gone / "b" / "proj", "s-6", "b-gone.pdf"),
                                  (wt / "a" / "proj", "s-5", "a-in-worktree.pdf"), (a, "s-3", "a-main.pdf"),
                                  (gone / "a" / "proj", "s-4", "a-gone.pdf"), (repo, "s-2", "repo-top.pdf"),
                                  (repo / "a", "s-1x", "a-bare-prefix.pdf")):
        put(claude.scratch(folder, session) / name, doc(name))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    code, out = strays(a, capsys, "--all")
    assert listed(out) == ["a-in-worktree.pdf", "a-main.pdf"], out              # a removed worktree's: not opened


def test_a_session_started_in_a_subfolder_is_found_from_the_root(p, claude, capsys, monkeypatch):
    put(claude.scratch(p / "slides") / "report.pdf", doc("Below"))
    monkeypatch.chdir(p)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(p / "slides"))
    assert listed(strays(p, capsys)[1]) == ["report.pdf"]


def test_a_cut_name_that_a_sibling_folder_shares_is_never_opened(tmp_path_factory, claude, capsys, monkeypatch):
    base = tmp_path_factory.mktemp("c")
    room = 200 - len(source_strays.folder_name(base)) - 1
    if room < 20:
        pytest.skip("the temporary folder's path is too long for this test")
    mine = "a" * (room + 10)                                                # the cut falls 10 characters before its end
    p = project(base / mine)
    sibling = project(base / (mine[:-3] + "zzz"))
    name = claude.name(p)
    assert name[:200] == claude.name(sibling)[:200] and len(name) > 200
    put(claude.root / f"{name[:200]}-x1y2" / "s-2" / "scratchpad" / "theirs.pdf", doc("Perhaps the sibling's"))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    code, out = strays(p, capsys, "--all")
    assert code == 1 and listed(out) == [] and "not looked through" in out and str(base / (mine[:-3] + "zzz")) in out


def test_a_session_that_was_started_in_a_folder_below_or_above(p, claude, capsys, monkeypatch):
    put(claude.scratch(p / "slides") / "below.pdf", doc("Below"))
    put(claude.scratch(p.parent) / "above.pdf", doc("Above"))
    put(claude.scratch(p.parent, "s-7") / "not-ours.pdf", doc("Another session, above"))
    monkeypatch.chdir(p / "slides")
    assert listed(strays(p, capsys)[1]) == ["above.pdf", "below.pdf"]
    assert listed(strays(p, capsys, "--all")[1]) == []
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "../s-7")
    assert listed(strays(p, capsys)[1]) == []                               # an id that leads elsewhere opens nothing


def test_a_long_project_path_has_a_cut_name(tmp_path, claude, capsys):
    deep = tmp_path / ("a" * 90) / ("b" * 90)
    deep.mkdir(parents=True)
    p = project(deep)
    name = claude.name(p)
    assert len(name) > 200
    put(claude.root / f"{name[:200]}-x1y2" / "s-1" / "scratchpad" / "a.pdf", doc("One"))
    assert listed(strays(p, capsys)[1]) == ["a.pdf"]


def test_ignore_a_file_by_its_bytes_and_a_folder_by_its_path(p, claude, capsys):
    s = claude.scratch(p)
    a = put(s / "a.pdf", doc("One"))
    put(s / "tests" / "b.pdf", doc("Two"))
    assert run(p, "strays", "--ignore", a) == 0 and run(p, "strays", "--ignore", s / "tests") == 0
    code, out = strays(p, capsys)
    assert code == 0 and "left out: 2 ignored" in out and "no document only in a temporary folder" in out
    shutil.copy(a, s / "again.pdf")                                         # the same bytes
    a.write_bytes(doc("Another document under that name"))
    put(s / "tests" / "c.pdf", doc("Three"))
    assert listed(strays(p, capsys)[1]) == ["a.pdf"]
    assert run(p, "strays", "--ignore", s / "none.pdf") == 2


def test_twenty_names_a_folder_unless_names(p, claude, capsys):
    for n in range(23):
        put(claude.scratch(p) / f"{n:02d}.pdf", doc(f"Report {n}"))
    out = strays(p, capsys)[1]
    assert len(listed(out)) == 20 and "and 3 more (--names)" in out and "(23)" in out
    assert len(listed(strays(p, capsys, "--names")[1])) == 23


def test_pasted_images_are_one_line(p, claude, capsys):
    claude.scratch(p)
    folder = claude.config / "image-cache" / "s-1"
    put(folder / "1.png", b"x")
    put(folder / "2.png", b"x")
    code, out = strays(p, capsys)
    assert code == 0 and f"2 pasted images (one can be a photographed document): {folder}" in out


def test_a_file_that_cant_be_read_is_named(p, claude, capsys):
    if os.getuid() == 0:
        pytest.skip("root reads everything")
    s = claude.scratch(p)
    put(s / "a.pdf", doc("One")).chmod(0)
    (s / "closed").mkdir()
    (s / "closed").chmod(0)
    try:
        code, out = strays(p, capsys)
    finally:
        (s / "closed").chmod(0o755)
    assert f"not read: {s / 'a.pdf'}" in out and f"not read: {s / 'closed'}" in out and code == 1


def test_without_a_session_and_after_adding(p, claude, capsys, monkeypatch):
    a = put(claude.scratch(p) / "a.pdf", doc("One"))
    assert run(p, "add", a, "--name", "a") == 0 and strays(p, capsys)[0] == 0
    (p / "notes" / "lit" / "sources" / "a.pdf").unlink()
    assert strays(p, capsys)[0] == 1                                        # lost there: the copy here counts again
    assert run(p, "none", "sources/a.pdf", "--why", "not a source") == 0
    code, out = strays(p, capsys)                                           # listed all the same, and said so
    assert code == 1 and "a.pdf (" in out and "a copy of a file whose loss was settled with `none`" in out
    assert list(rows(p)) == ["sources/a.pdf"] and len(reasons(p)) == 1       # the reason beside the file's row
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert run(p, "strays") == 2 and "use strays --all" in capsys.readouterr().err


def several_projects(tmp_path, *folders):
    from build_fixture import init_repo, minimal_project
    repo = tmp_path / "R"
    made = [minimal_project(repo / f) for f in folders]
    init_repo(repo)
    return repo, made


def test_a_project_whose_folder_ends_like_another_one_never_sees_its_sessions(tmp_path, claude, capsys, monkeypatch):
    """R/paper/proj and R/old-paper/proj: with a prefix, a live worktree counts only by its exact name, and a removed
    one's sessions aren't opened (they can't be told apart by name)."""
    repo, (a, b) = several_projects(tmp_path, "paper", "old-paper")
    wt = repo / ".claude" / "worktrees" / "feat"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
    gone = repo / ".claude" / "worktrees" / "gone"
    for folder, session, name in ((wt / "old-paper" / "proj", "s-9", "OTHER-in-worktree.pdf"),
                                  (gone / "old-paper" / "proj", "s-6", "OTHER-gone.pdf"),
                                  (wt / "paper" / "proj", "s-5", "a-in-worktree.pdf"), (a, "s-3", "a-main.pdf")):
        put(claude.scratch(folder, session) / name, doc(name))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert listed(strays(a, capsys, "--all")[1]) == ["a-in-worktree.pdf", "a-main.pdf"]


def test_a_worktree_named_like_the_project_folder_is_not_the_project(tmp_path, claude, capsys, monkeypatch):
    repo, (a, b) = several_projects(tmp_path, "paper", "other")
    wt = repo / ".claude" / "worktrees" / "paper-proj"
    git(repo, "worktree", "add", "-q", "-b", "w", str(wt))
    put(claude.scratch(wt, "s-8") / "worktree-top.pdf", doc("top"))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert listed(strays(a, capsys, "--all")[1]) == []


def test_without_a_prefix_a_removed_worktrees_sessions_still_count(p, claude, capsys, monkeypatch):
    gone = p / ".claude" / "worktrees" / "gone"
    put(claude.scratch(gone, "s-8") / "gone.pdf", doc("From a worktree that was removed"))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert listed(strays(p, capsys, "--all")[1]) == ["gone.pdf"]


def test_an_id_that_climbs_into_another_projects_session_opens_nothing(tmp_path, claude, capsys, monkeypatch):
    p = project(tmp_path / "mine")
    other = tmp_path / "other"
    other.mkdir()
    put(claude.scratch(other, "s-7") / "theirs.pdf", doc("Another project's"))
    put(claude.scratch(p, "s-1") / "mine.pdf", doc("mine"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", f"../{claude.name(other)}/s-7")
    assert listed(strays(p, capsys)[1]) == []
