"""The library under the commands (source library spec §3, §4.3, §10.1-3): which checkout holds the files, what git
sees, a stop at each write and then `index`, branches and their merge, and what `index` makes of files that are
there."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import source_library
from build_fixture import git, init_repo, minimal_project, write
from source_library import Library
from sources_kit import (BIB, GIZMOS, WIDGETS, all_rows, check_out, html, ids, linked, names, pdf, project, put,
                         reasons, record, rows, run, sha, stop_at)


@pytest.fixture
def p(tmp_path):
    return project(tmp_path)


def lit(p):
    return p / "notes" / "lit"


def staged(p):
    git(p, "add", "-A")
    return git(p, "diff", "--cached", "--name-only").split()


# -- checkouts -------------------------------------------------------------------------------------------------------

def test_a_linked_worktree_keeps_the_file_in_the_main_checkout_and_the_row_in_its_branch(p, tmp_path, capsys):
    wt = linked(p)
    assert run(wt, "where") == 0 and capsys.readouterr().out == f"{lit(p) / 'sources'}\n"
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(wt, "add", f, "--key", "smith2019") == 0                    # the main checkout's paper/ has the .bib
    assert f"pdfs/smith2019.pdf of the main checkout ({p})" in capsys.readouterr().out
    assert names(p) == ["pdfs/smith2019.pdf"] and names(wt) == []
    assert list(rows(wt)) == ["pdfs/smith2019.pdf"] and rows(p) == {}
    assert staged(wt) == ["notes/lit/.gitattributes", "notes/lit/sources.csv"]
    git(wt, "commit", "-q", "-m", "a source")
    git(p, "worktree", "remove", "--force", str(wt))
    assert (lit(p) / "pdfs" / "smith2019.pdf").read_bytes() == WIDGETS
    assert run(p, "check", "smith2019") == 0                               # found before the branch is merged
    git(p, "merge", "-q", "wt")
    assert list(rows(p)) == ["pdfs/smith2019.pdf"] and staged(p) == []


def test_a_file_in_a_worktrees_own_folder_moves_to_the_main_checkout(p, tmp_path, capsys):
    wt = linked(p)
    a, b = put(lit(wt) / "sources" / "a.pdf", WIDGETS), put(lit(wt) / "sources" / "deep" / "b.pdf", GIZMOS)
    assert run(wt, "check") == 1
    assert "sources/a.pdf: in this worktree's own folder, and lost with it" in capsys.readouterr().out
    assert staged(wt) == []                                                # kept out of git there too
    assert run(wt, "add", a, "--key", "smith2019") == 0 and not a.exists()
    assert run(wt, "index") == 0 and not b.exists()
    assert names(p) == ["pdfs/smith2019.pdf", "sources/deep/b.pdf"] == list(rows(wt)) and names(wt) == []
    again = put(lit(wt) / "sources" / "again.pdf", WIDGETS)
    assert run(wt, "index") == 0 and not again.exists() and len(names(p)) == 2


def test_a_worktree_whose_main_checkout_is_no_kit_project_stops(tmp_path, capsys):
    p = init_repo(tmp_path / "repo")
    git(p, "worktree", "add", "-q", "-b", "wt", str(tmp_path / "wt"))
    write(tmp_path / "wt" / ".claude" / "research.yml", "venue: x\n")
    assert run(tmp_path / "wt", "where") == 2
    assert "its main checkout has no .claude/research.yml" in capsys.readouterr().err


def test_a_project_in_a_subfolder_of_its_repository_and_its_worktree(tmp_path):
    repo = tmp_path / "repo"
    p = project(repo, repo=False)
    other = minimal_project(repo / "second")
    init_repo(repo)
    git(repo, "worktree", "add", "-q", "-b", "wt", str(tmp_path / "wt"))
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w") == 0 and run(tmp_path / "wt" / "proj", "add", f, "--name", "w") == 0
    assert names(p) == ["sources/w.pdf"] and names(tmp_path / "wt" / "proj") == []
    assert list(rows(p)) == list(rows(tmp_path / "wt" / "proj")) == ["sources/w.pdf"]
    assert {x["project"] for x in record(p)} == {"proj"}
    assert Library(p).record_file == repo / ".git" / "research-kit" / "sources.jsonl" == Library(other).record_file
    (lit(p) / "sources" / "w.pdf").unlink()
    assert run(other, "check") == 1                                         # only its own gap: no paper
    lib = Library(other)
    lib.read_record()
    assert lib.record.own == {}                                             # one repository, two projects


def test_a_submodule_and_a_separate_git_folder_use_their_own_folders(tmp_path):
    (tmp_path / "a").mkdir()
    origin = project(tmp_path / "a")
    outer = init_repo(tmp_path / "outer")
    git(outer, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(origin), "paperwork")
    sub = outer / "paperwork"
    separate = tmp_path / "separate"
    subprocess.run(["git", "clone", "-q", "--separate-git-dir", str(tmp_path / "gitdir"), str(origin), str(separate)],
                   check=True)
    f = put(tmp_path / "w.pdf", WIDGETS)
    for checkout, common in ((sub, outer / ".git" / "modules" / "paperwork"), (separate, tmp_path / "gitdir")):
        assert run(checkout, "add", f, "--name", "w") == 0
        assert names(checkout) == list(rows(checkout)) == ["sources/w.pdf"]
        assert Library(checkout).record_file == common / "research-kit" / "sources.jsonl"
    git(sub, "worktree", "add", "-q", "-b", "wt", str(tmp_path / "subwt"))       # a submodule's worktree: core.worktree
    assert Library(tmp_path / "subwt").home == sub


def test_without_git_the_record_is_beside_the_files_and_still_read_once_there_is_git(tmp_path):
    p = project(tmp_path, repo=False)
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w") == 0
    assert Library(p).record_file == lit(p) / "sources" / ".record.jsonl" and len(record(p)) == 1
    init_repo(p)
    (lit(p) / "sources" / "w.pdf").unlink()
    lib = Library(p)
    lib.read_record()
    assert [n for n, _ in lib.record.own] == ["sources/w.pdf"]
    assert git(p, "ls-files", "notes/lit").split() == ["notes/lit/.gitattributes", "notes/lit/map.md",
                                                       "notes/lit/sources.csv"]


def test_a_git_error_is_never_read_as_no_git(tmp_path, capsys):
    p = project(tmp_path, repo=False)
    (p / ".git").write_text("gitdir: /nowhere/at/all\n")
    assert run(p, "where") == 2 and "not a git repository" in capsys.readouterr().err


def test_git_add_all_never_stages_a_source_in_an_older_project(p, tmp_path):
    """Its .gitignore knows nothing of the library."""
    assert "notes" not in (p / ".gitignore").read_text()
    put(lit(p) / "sources" / "w.pdf", WIDGETS)                              # there before any command ran
    assert run(p, "index") == 0 and run(p, "needs") == 0
    put(lit(p) / "inbox" / "new.pdf", GIZMOS)
    assert staged(p) == ["notes/lit/.gitattributes", "notes/lit/sources.csv"]


def test_an_index_that_git_ignores_is_said(p, tmp_path, capsys):
    (p / ".gitignore").write_text("paper/\n*.csv\n")
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 0
    assert "git ignores notes/lit/sources.csv (.gitignore:2:*.csv)" in capsys.readouterr().err
    (p / ".gitignore").write_text("paper/\n*.csv\n!notes/lit/sources.csv\n")
    assert run(p, "index") == 0 and "git ignores" not in capsys.readouterr().err


# -- a stop at each write --------------------------------------------------------------------------------------------

STOPS = {"while copying": (source_library.shutil, "copyfileobj"), "before the rename": (Library, "_claim"),
         "before the record": (Library, "log"), "before the index": (Library, "set_row"),
         "while writing the index": (source_library, "atomic_write")}


@pytest.mark.parametrize("stop", STOPS)
def test_an_add_that_stops_anywhere_loses_nothing_and_index_finishes_it(p, tmp_path, monkeypatch, stop):
    f = put(tmp_path / "w.pdf", WIDGETS)
    restore = stop_at(monkeypatch, *STOPS[stop])
    with pytest.raises(KeyboardInterrupt):
        run(p, "add", f, "--key", "smith2019", "--url", "https://example.org/w.pdf", "--origin", "user")
    restore()
    assert f.read_bytes() == WIDGETS
    stored, indexed = stop not in ("while copying", "before the rename"), stop == "before the record"
    assert names(p) == (["pdfs/smith2019.pdf"] if stored else []) and list(rows(p)) == names(p)[:indexed]
    assert record(p) == []                                                  # the record's line comes last
    assert run(p, "index") == 0
    if stored:
        row = rows(p)["pdfs/smith2019.pdf"]
        assert (row["key"], row["sha256"]) == ("smith2019", sha(WIDGETS))
        assert (row["origin"], row["url"]) == (("user", "https://example.org/w.pdf") if indexed else ("found", ""))
        assert len(record(p)) == 1 and len(all_rows(p)) == 1
    assert run(p, "add", f, "--key", "smith2019") == 0 and names(p) == list(rows(p)) == ["pdfs/smith2019.pdf"]
    assert not [x for x in (lit(p) / "pdfs").iterdir() if x.name.startswith(source_library.TEMPORARY)]


@pytest.mark.parametrize("stop", ["before the old name goes", "before the record", "before the index"])
def test_a_source_that_becomes_a_cited_one_survives_a_stop(p, tmp_path, monkeypatch, stop, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w", "--url", "https://example.org/w.pdf") == 0
    owner, name = {"before the old name goes": (source_library.Path, "unlink"), "before the record": (Library, "log"),
                   "before the index": (Library, "set_row")}[stop]
    restore = stop_at(monkeypatch, owner, name, when=lambda *a, **k: stop[-1] != "s" or a[0].name == "w.pdf")
    with pytest.raises(KeyboardInterrupt):
        run(p, "add", lit(p) / "sources" / "w.pdf", "--key", "smith2019")
    restore()
    assert "pdfs/smith2019.pdf" in names(p) and all((lit(p) / n).read_bytes() == WIDGETS for n in names(p))
    assert run(p, "index") == 0
    row = rows(p)["pdfs/smith2019.pdf"]
    assert (row["key"], row["url"]) == ("smith2019", "https://example.org/w.pdf")
    gone = ["sources/w.pdf"] if stop == "before the index" else []       # the old row stays: index removes none
    assert list(rows(p)) == sorted(names(p) + gone)
    capsys.readouterr()
    run(p, "check")
    assert "lost (" not in capsys.readouterr().out                       # its bytes are here, under the new name


@pytest.mark.parametrize("stop", ["put", "log", "set_row"])
@pytest.mark.parametrize("nth", [1, 2])
def test_a_replace_that_stops_keeps_both_files(p, tmp_path, monkeypatch, stop, nth):
    new = pdf("Widgets in Small Towns: A Field Study", "second edition")
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    f, calls = put(tmp_path / "n.pdf", new), []
    restore = stop_at(monkeypatch, Library, stop, when=lambda *a, **k: calls.append(1) or len(calls) == nth)
    if (stop, nth) == ("put", 2):
        assert run(p, "add", f, "--key", "smith2019", "--replace") == 0      # it copies once
    else:
        with pytest.raises(KeyboardInterrupt):
            run(p, "add", f, "--key", "smith2019", "--replace")
    restore()
    here = {(lit(p) / n).read_bytes() for n in names(p)}
    assert WIDGETS in here and f.read_bytes() == new
    assert run(p, "index") == 0 and run(p, "add", f, "--key", "smith2019", "--replace") == 0
    assert {n: (lit(p) / n).read_bytes() for n in names(p)} == {"pdfs/smith2019--old-1.pdf": WIDGETS,   # its own
                                                               "pdfs/smith2019.pdf": new}      # moved pair frees it
    assert set(names(p)) <= set(rows(p)) and "lost (" not in check_out(p)


def test_a_worktrees_file_goes_only_once_it_is_stored(p, monkeypatch):
    wt = linked(p)
    f = put(lit(wt) / "sources" / "w.pdf", WIDGETS)
    for owner, name in ((Library, "put"), (Library, "log"), (Library, "set_row")):
        restore = stop_at(monkeypatch, owner, name)
        with pytest.raises(KeyboardInterrupt):
            run(wt, "add", f, "--name", "w")
        restore()
        assert f.read_bytes() == WIDGETS
    assert run(wt, "add", f, "--name", "w") == 0 and not f.exists() and names(p) == ["sources/w.pdf"]


def test_a_copy_that_differs_from_its_file_is_not_stored(p, tmp_path, monkeypatch, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    real = source_library.shutil.copyfileobj
    monkeypatch.setattr(source_library.shutil, "copyfileobj", lambda a, b, n: (real(a, b, n), b.seek(0), b.write(b"!")))
    assert run(p, "add", f, "--name", "w") == 2 and "nothing was stored" in capsys.readouterr().err
    assert names(p) == [] and rows(p) == {} and record(p) == []


def test_a_line_of_the_record_that_was_cut_off_is_skipped_and_stays_alone(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 0
    path = Library(p).record_file
    with path.open("a") as fh:
        fh.write('{"file": "sources/hal')
    assert run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--name", "g") == 0
    assert "is cut off" in capsys.readouterr().err
    lines = path.read_text().splitlines()
    assert len(lines) == 3 and json.loads(lines[2])["file"] == "sources/g.pdf"


# -- index -----------------------------------------------------------------------------------------------------------

def test_index_starts_an_existing_project(p, capsys):
    put(lit(p) / "pdfs" / "Smith2019.pdf", WIDGETS)                         # the key's name, in another case
    put(lit(p) / "pdfs" / "smith2019--appendix.pdf", pdf("An appendix"))
    put(lit(p) / "pdfs" / "unknown.pdf", GIZMOS)
    put(lit(p) / "sources" / "law.html", html())
    put(lit(p) / "sources" / ".DS_Store", b"x")
    assert run(p, "index") == 0
    assert "4 rows added (4 of files found without a record), 4 in notes/lit/sources.csv" in capsys.readouterr().out
    got = rows(p)
    assert {n: (r["key"], r["origin"]) for n, r in got.items()} == {
        "pdfs/Smith2019.pdf": ("smith2019", "found"), "pdfs/smith2019--appendix.pdf": ("smith2019", "found"),
        "pdfs/unknown.pdf": ("", "found"), "sources/law.html": ("", "found")}
    assert got["pdfs/Smith2019.pdf"]["title"] == "Widgets in Small Towns: A Field Study"
    before = (lit(p) / "sources.csv").read_bytes(), len(record(p))
    assert run(p, "index") == 0 and ((lit(p) / "sources.csv").read_bytes(), len(record(p))) == before    # nothing new


def test_index_gives_a_key_that_came_into_the_bib_later(p):
    put(lit(p) / "pdfs" / "poe2022.pdf", GIZMOS)
    assert run(p, "index") == 0 and rows(p)["pdfs/poe2022.pdf"]["key"] == ""
    write(p / "paper" / "refs.bib", BIB + "@misc{poe2022, title = {Gizmos of the Rural North}}\n")
    assert run(p, "index") == 0 and rows(p)["pdfs/poe2022.pdf"]["key"] == "poe2022"


def test_index_follows_a_file_renamed_by_hand(p, tmp_path):
    """The renamed file gets a row of its own, from what this computer wrote of its bytes; the old row stays (index
    removes none), and reads as moved here, not lost."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w", "--url", "https://example.org/w.pdf") == 0
    os.rename(lit(p) / "sources" / "w.pdf", lit(p) / "sources" / "widgets.pdf")
    assert run(p, "index") == 0
    assert list(rows(p)) == ["sources/w.pdf", "sources/widgets.pdf"]
    assert rows(p)["sources/widgets.pdf"]["url"].endswith("w.pdf")
    out = check_out(p)
    assert "lost (" not in out and "another computer" not in out and "not in the index" not in out


def test_index_never_takes_changed_bytes_for_the_ones_that_were_saved(p, tmp_path, capsys):
    f = put(tmp_path / "w.pdf", WIDGETS)
    assert run(p, "add", f, "--name", "w") == 0
    (lit(p) / "sources" / "w.pdf").write_bytes(GIZMOS)
    assert run(p, "index") == 1 and "changed since it was saved" in capsys.readouterr().out      # left out
    assert rows(p)["sources/w.pdf"]["sha256"] == sha(WIDGETS)
    assert run(p, "add", lit(p) / "sources" / "w.pdf", "--name", "w") == 0     # its own row of the old bytes goes
    assert ids(p) == [("sources/w.pdf", sha(GIZMOS))] and run(p, "check", "x") == 1
    assert record(p)[-1]["replaces"] == [["sources/w.pdf", sha(WIDGETS)]]           # replaced on purpose: no loss
    assert "lost (" not in check_out(p)


def test_names_that_the_user_gave(p, capsys):
    """Spaces and commas stay; two names that differ by case alone are two files, each under its own name (no file is
    renamed); a name that is no text is said."""
    folder = lit(p) / "sources"
    put(folder / "Town  report, 2020.pdf", pdf("One"))
    put(folder / "Screenshot at 5\u202fPM.pdf", pdf("Six"))
    put(folder / "survey.pdf", pdf("Two"))
    put(folder / "Survey.pdf", pdf("Three"))
    put(folder / "line\nbreak.pdf", pdf("Four"))
    put(folder / os.fsdecode(b"bytes\xff.pdf"), pdf("Five"))
    assert run(p, "index") == 1                                             # it left two out
    out = capsys.readouterr().out
    assert "sources/line\\nbreak.pdf: left out: rename it" in out and "sources/bytes" in out
    want = ["sources/Screenshot at 5\u202fPM.pdf", "sources/Survey.pdf", "sources/Town  report, 2020.pdf",
            "sources/survey.pdf"]
    assert sorted(rows(p)) == want and {n: r["sha256"] for n, r in rows(p).items()} == \
        {n: sha((lit(p) / n).read_bytes()) for n in want}
    before = (lit(p) / "sources.csv").read_bytes()
    assert run(p, "index") == 1 and (lit(p) / "sources.csv").read_bytes() == before
    capsys.readouterr()
    assert run(p, "check") == 1 and "break.pdf: rename it" in capsys.readouterr().out
    assert run(p, "add", folder / "Town  report, 2020.pdf", "--name", "town report") == 0
    assert "sources/town-report.pdf" in rows(p) and "sources/Town  report, 2020.pdf" not in rows(p)


# -- branches --------------------------------------------------------------------------------------------------------

def commit(p, message="work"):
    git(p, "add", "-A")
    git(p, "commit", "-q", "-m", message)


def two_branches(p, tmp_path, first, second):
    """first() on main, second() on a branch, both from one commit; then the branch is merged into main."""
    git(p, "checkout", "-q", "-b", "side")
    second()
    commit(p)
    git(p, "checkout", "-q", "main")
    first()
    commit(p)
    git(p, "merge", "-q", "--no-edit", "side")


@pytest.mark.parametrize("start", ["no index yet", "an index"])
def test_two_branches_rows_merge_without_a_conflict(p, tmp_path, start):
    docs = {n: put(tmp_path / f"{n}.pdf", pdf(f"Report {n}")) for n in "abcde"}
    if start == "an index":
        assert run(p, "add", docs["c"], "--name", "c") == 0
        commit(p)
    two_branches(p, tmp_path, lambda: [run(p, "add", docs[n], "--name", n) for n in "bd"],
                 lambda: [run(p, "add", docs[n], "--name", n) for n in "ae"])
    assert run(p, "index") == 0
    text = (lit(p) / "sources.csv").read_text().splitlines()
    want = [f"sources/{n}.pdf" for n in ("abcde" if start == "an index" else "abde")]
    assert [x.split(",")[0] for x in text] == ["file", *want] and list(rows(p)) == want


def test_a_row_that_only_one_branch_completed_is_one_row_after_the_merge(p, tmp_path):
    a, b = put(tmp_path / "a.pdf", WIDGETS), put(tmp_path / "b.pdf", GIZMOS)
    assert run(p, "add", a, "--name", "a") == 0
    commit(p)
    two_branches(p, tmp_path, lambda: run(p, "add", a, "--name", "a", "--url", "https://example.org/a.pdf"),
                 lambda: run(p, "add", b, "--name", "b"))
    assert run(p, "index") == 0 and list(rows(p)) == ["sources/a.pdf", "sources/b.pdf"]
    assert rows(p)["sources/a.pdf"]["url"] == "https://example.org/a.pdf"


def test_a_name_that_a_merge_brought_back_stays_and_is_never_taken_for_lost(p, tmp_path, capsys):
    """No command drops a row because of a merge (a coauthor may have the file under that name): here, where `add`
    renamed the file, the old row is no loss."""
    a, b = put(tmp_path / "a.pdf", WIDGETS), put(tmp_path / "b.pdf", GIZMOS)
    assert run(p, "add", a, "--name", "a") == 0
    commit(p)
    two_branches(p, tmp_path, lambda: run(p, "add", lit(p) / "sources" / "a.pdf", "--key", "smith2019"),
                 lambda: run(p, "add", b, "--name", "b"))
    assert run(p, "index") == 0 and names(p) == ["pdfs/smith2019.pdf", "sources/b.pdf"]
    assert list(rows(p)) == ["pdfs/smith2019.pdf", "sources/a.pdf", "sources/b.pdf"]
    capsys.readouterr()
    run(p, "check")
    out = capsys.readouterr().out                      # this computer replaced (a.pdf, its bytes) with `add`: the row
    assert "lost (" not in out and "1 file is on another computer" in out          # isn't its own any more


@pytest.mark.parametrize("change", [{"title": "Another title"}, {"key": "other"}])
def test_two_different_rows_for_one_file_both_stay_and_read_as_one(p, tmp_path, capsys, change):
    """No command chooses between them, edits or drops one: they are read as one, each column the first that isn't
    empty in the index's order, and every key on them counts; the index's text is the same whatever their order."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w", "--title", "Widgets") == 0
    path = lit(p) / "sources.csv"
    row = rows(p)["sources/w.pdf"]
    if "key" in change:
        row = {**row, "key": "smith2019"}
        path.write_text(source_library.dump([row]))
    other = {**row, **change}
    for first, second in ((row, other), (other, row)):
        path.write_text(",".join(source_library.COLUMNS) + "\n" + "".join(source_library.line(r) + "\n"
                                                                         for r in (first, second)))
        capsys.readouterr()
        assert run(p, "check", "smith2019") in (0, 1)
        out, text = capsys.readouterr().out, path.read_text()
        assert "two rows" not in out and len(text.splitlines()) == 3 and text == source_library.dump([row, other])
    lib = Library(p)
    lib.read_index(save=False)
    assert lib.row("sources/w.pdf", sha(WIDGETS))["title"] == min(row["title"], other["title"])
    if "key" in change:
        assert said(capsys, p, "check", "smith2019", "other")[1] == "smith2019: sources/w.pdf\nother: sources/w.pdf\n"


def test_the_order_of_rows_is_the_same_whatever_order_they_came_in():
    """Rows that differ only by their note, or by being a reason, sort the same on every computer (M20)."""
    row = source_library.new_row
    rows_ = [row(file="sources/a.pdf", sha256="1" * 64, saved="2026-01-01", note="b"),
             row(file="sources/a.pdf", sha256="1" * 64, saved="2026-01-01", note="a"),
             row(file="sources/a.pdf", sha256="1" * 64, saved="2026-01-01", note="a", origin="none"),
             row(file="sources/a.pdf", sha256="1" * 64, saved="2026-01-02", note="a")]
    texts = {source_library.dump(list(order)) for order in __import__("itertools").permutations(rows_)}
    assert len(texts) == 1


def test_rows_of_other_bytes_under_one_name_both_stay(p, tmp_path, capsys):
    """A row is a file's (name, sha256): another computer's row of other bytes at the same name is normal. Nothing
    moves, nothing is renamed, and nothing is said of it but that it is on another computer."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 0
    path = lit(p) / "sources.csv"
    mine = rows(p)["sources/w.pdf"]
    theirs = {**mine, "sha256": sha(GIZMOS), "saved": "2000-01-01", "url": "https://example.org/theirs"}
    path.write_text(path.read_text() + source_library.line(theirs) + "\n")
    capsys.readouterr()
    assert run(p, "check", "smith2019") in (0, 1)
    run(p, "check")
    out = capsys.readouterr().out
    assert "two rows" not in out and "1 file is on another computer" in out and "sources/w.pdf" not in out
    assert ids(p) == sorted([("sources/w.pdf", sha(WIDGETS)), ("sources/w.pdf", sha(GIZMOS))])
    assert run(p, "index") == 0 and names(p) == ["sources/w.pdf"] and len(ids(p)) == 2


def test_two_computers_with_other_files_under_one_name_settle_in_one_round(p, tmp_path, capsys):
    """Each stored its own report as sources/report.pdf: after the merges both rows are in both indexes, each file keeps
    its name, and no computer rewrites the other's row."""
    b = tmp_path / "b"
    subprocess.run(["git", "clone", "-q", str(p), str(b)], check=True)
    shutil.copytree(p / "paper", b / "paper")
    mine, theirs = pdf("The report as computer a has it"), pdf("The report as computer b has it")
    assert run(p, "add", put(tmp_path / "a.pdf", mine), "--name", "report") == 0
    commit(p, "a's report")
    assert run(b, "add", put(tmp_path / "b.pdf", theirs), "--name", "report") == 0
    commit(b, "b's report")
    a2, b2 = tmp_path / "a2", tmp_path / "b2"                               # the same, for a criss-cross
    for there, src in ((a2, p), (b2, b)):
        subprocess.run(["git", "clone", "-q", str(src), str(there)], check=True)
        shutil.copytree(p / "paper", there / "paper")
        put(lit(there) / "sources" / "report.pdf", mine if src == p else theirs)
        assert run(there, "index") == 0

    def settle(here, other):
        git(here, "pull", "-q", "--no-rebase", "--no-edit", str(other), "main")
        capsys.readouterr()
        run(here, "check")
        assert run(here, "index") == 0
        git(here, "add", "-A")
        git(here, "commit", "-q", "--allow-empty", "-m", "settled")
        return capsys.readouterr().out

    def head(here, other):
        git(here, "fetch", "-q", str(other), "main")
        return git(here, "rev-parse", "FETCH_HEAD").strip()
    for x, y in ((p, b), (b, p), (p, b)):
        assert "two rows" not in settle(x, y)
    of_a2, of_b2 = head(b2, a2), head(a2, b2)
    for here, other_head in ((a2, of_b2), (b2, of_a2)):
        git(here, "merge", "-q", "--no-edit", other_head)
    for x, y in ((a2, b2), (b2, a2), (a2, b2)):
        settle(x, y)
    want = sorted([("sources/report.pdf", sha(mine)), ("sources/report.pdf", sha(theirs))])
    for here, data in ((p, mine), (b, theirs), (a2, mine), (b2, theirs)):
        assert names(here) == ["sources/report.pdf"] and (lit(here) / "sources" / "report.pdf").read_bytes() == data
        assert ids(here) == want
    assert (lit(p) / "sources.csv").read_text() == (lit(b) / "sources.csv").read_text()
    assert (lit(a2) / "sources.csv").read_text() == (lit(b2) / "sources.csv").read_text()


# -- third review round: a settled loss never deletes a row ---------------------------------------------------------

def clone_of(src, dst):
    subprocess.run(["git", "clone", "-q", str(src), str(dst)], check=True)
    shutil.copytree(src / "paper", dst / "paper")                           # ignored there: never committed
    return dst


def pull(here, other):
    git(here, "pull", "-q", "--no-rebase", "--no-edit", str(other), "main")


def said(capsys, *args):
    capsys.readouterr()
    code = run(*args)
    out = capsys.readouterr()
    return code, out.out + out.err


def commit_any(here, message="work"):
    git(here, "add", "-A")
    git(here, "commit", "-q", "--allow-empty", "-m", message)


def test_none_keeps_the_file_row_and_each_computer_reads_the_pair_for_itself(p, tmp_path, capsys):
    """`none` adds a reason row with the lost bytes' sha256 and deletes nothing. The computer that settled the loss
    says so, and so does any other that lacks the bytes; one that has them stores them."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    assert run(p, "add", put(tmp_path / "r.pdf", pdf("A report")), "--name", "r") == 0
    commit(p)
    has, other = clone_of(p, tmp_path / "has"), clone_of(p, tmp_path / "other")
    put(lit(has) / "pdfs" / "smith2019.pdf", WIDGETS)
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    (lit(p) / "sources" / "r.pdf").unlink()
    assert run(p, "none", "smith2019", "--why", "the only copy was lost") == 0
    assert run(p, "none", "sources/r.pdf", "--why", "a duplicate, deleted") == 0
    assert "pdfs/smith2019.pdf" in rows(p) and "sources/r.pdf" in rows(p)
    assert reasons(p) == sorted([("smith2019", "pdfs/smith2019.pdf", sha(WIDGETS), "the only copy was lost"),
                                 ("", "sources/r.pdf", sha(pdf("A report")), "a duplicate, deleted")])
    commit(p)
    code, out = said(capsys, p, "check", "smith2019")
    assert code == 0 and out == "smith2019: settled: the only copy was lost\n"
    code, out = said(capsys, p, "check")
    assert "lost (" not in out and "on another computer" not in out and "2 lost files settled with `none`" in out
    assert run(p, "needs") in (0, 1) and "smith2019" not in (lit(p) / "inbox" / "needs_download.md").read_text()
    for here in (has, other):
        pull(here, p)
    code, out = said(capsys, has, "check", "smith2019")
    assert code == 0 and out == "smith2019: pdfs/smith2019.pdf\n"
    code, out = said(capsys, other, "check", "smith2019")                # the reason row settles it there too
    assert code == 0 and out == "smith2019: settled: the only copy was lost\n"


def test_none_and_a_readd_on_the_same_day_on_two_computers_settle_in_one_round(tmp_path, capsys):
    """a loses smith2019 and settles it; b downloads the same PDF the same day and adds it. No row is ever lost, and
    after one more round of merges both indexes are the same."""
    a = project(tmp_path / "a")
    assert run(a, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    commit(a, "a adds")
    b = clone_of(a, tmp_path / "b")
    (lit(a) / "pdfs" / "smith2019.pdf").unlink()
    assert run(a, "none", "smith2019", "--why", "lost") == 0
    commit(a, "a none")
    assert run(b, "add", put(tmp_path / "again.pdf", WIDGETS), "--key", "smith2019") == 0
    commit_any(b, "b re-adds")
    for _ in range(3):
        pull(a, b)
        assert said(capsys, a, "check", "smith2019") == (0, "smith2019: settled: lost\n")
        commit_any(a, "a")
        pull(b, a)
        assert said(capsys, b, "check", "smith2019") == (0, "smith2019: pdfs/smith2019.pdf\n")
        assert run(b, "index") == 0
        commit_any(b, "b")
    assert all_rows(a) == all_rows(b) and ids(a) == [("pdfs/smith2019.pdf", sha(WIDGETS))]
    assert reasons(a) == [("smith2019", "pdfs/smith2019.pdf", sha(WIDGETS), "lost")]


def test_a_coauthors_copy_of_a_settled_loss_stays_on_every_computer(tmp_path, capsys):
    a = project(tmp_path / "a")
    assert run(a, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    commit(a, "a adds")
    c = clone_of(a, tmp_path / "c")
    put(lit(c) / "pdfs" / "smith2019.pdf", WIDGETS)
    assert run(c, "index") == 0
    commit_any(c, "c index")
    (lit(a) / "pdfs" / "smith2019.pdf").unlink()
    assert run(a, "none", "smith2019", "--why", "lost") == 0
    commit(a, "a none")
    seen = []
    for _ in range(3):
        pull(c, a)
        assert run(c, "index") == 0
        commit_any(c, "c")
        pull(a, c)
        assert said(capsys, a, "check", "smith2019") == (0, "smith2019: settled: lost\n")
        commit_any(a, "a")
        seen.append((sorted(rows(a)), sorted(rows(c))))
    assert seen[0] == seen[-1] and ids(a) == ids(c) == [("pdfs/smith2019.pdf", sha(WIDGETS))]


def test_a_merge_conflict_and_a_damaged_row_are_named_by_line(p, tmp_path, capsys):
    path = lit(p) / "sources.csv"
    head = ",".join(source_library.COLUMNS)
    for text, why in ((f"{head}\n<<<<<<< HEAD\n", "sources.csv:2: a merge conflict"),
                      (f"{head}\na,b\n", "sources.csv:2: 2 columns; a row has 9"),
                      (f"{head}\nsources/../../x.pdf,,,,,,,,\n", "isn't a file of pdfs/ or sources/")):
        path.write_text(text)
        assert run(p, "check") == 2 and why in capsys.readouterr().err


def test_a_source_of_one_branch_is_found_from_another(p, tmp_path, capsys):
    git(p, "checkout", "-q", "-b", "side")
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    commit(p)
    git(p, "checkout", "-q", "main")
    assert rows(p) == {} and run(p, "check", "smith2019") == 0
    run(p, "check")
    assert "pdfs/smith2019.pdf: its row isn't in this index (it is on another branch" in capsys.readouterr().out
    assert run(p, "index") == 0 and rows(p)["pdfs/smith2019.pdf"]["origin"] == "web"
    commit(p)
    git(p, "merge", "-q", "--no-edit", "side")
    assert list(rows(p)) == ["pdfs/smith2019.pdf"]


def test_none_rows_of_two_branches(p):
    two_branches(p, None, lambda: run(p, "none", "roe2001", "--why", "a book, read in the library"),
                 lambda: run(p, "none", "roe2001", "--why", "out of print"))
    assert run(p, "check", "roe2001") == 0                              # both reasons stay, side by side
    assert [r[3] for r in reasons(p)] == ["a book, read in the library", "out of print"]


def test_the_folder_names_of_the_shell_are_never_needed(p, tmp_path):
    """A project reached through a symlink is the same project."""
    (tmp_path / "ln").symlink_to(p)
    assert run(tmp_path / "ln", "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 0
    assert run(tmp_path / "ln", "add", lit(tmp_path / "ln") / "sources" / "w.pdf", "--key", "smith2019") == 0
    assert names(p) == list(rows(p)) == ["pdfs/smith2019.pdf"]


# -- review fixes: links, tracked files, a record from before git, odd layouts ---------------------------------------

@pytest.mark.parametrize("how", ["pdfs is a link to the main checkout's", "notes/lit is a link", "pdfs is a link out"])
def test_a_worktree_whose_library_folder_is_a_link_is_refused(p, tmp_path, capsys, how):
    """Its files are the main checkout's (or a synced folder's): read as the worktree's own, they would be removed."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    assert run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--key", "roe2001") == 0
    wt = linked(p)
    outside = tmp_path / "synced"
    put(outside / "own.pdf", pdf("A file of the synced folder"))
    if how == "notes/lit is a link":
        (wt / "notes" / "lit").rename(tmp_path / "lit-of-wt")
        (wt / "notes" / "lit").symlink_to(lit(p))
    else:
        lit(wt).mkdir(parents=True, exist_ok=True)
        (lit(wt) / "pdfs").symlink_to(lit(p) / "pdfs" if "main" in how else outside)
    through = lit(wt) / "pdfs" / ("own.pdf" if how.endswith("out") else "smith2019.pdf")
    for args in (("index",), ("check",), ("where",), ("add", through, "--key", "smith2019")):
        capsys.readouterr()
        assert run(wt, *args) == 2
        assert "is a link, or leads out of the worktree" in capsys.readouterr().err
    assert names(p) == ["pdfs/roe2001.pdf", "pdfs/smith2019.pdf"] and (outside / "own.pdf").is_file()


def test_a_file_is_never_removed_when_it_is_the_stored_copy(p, tmp_path, monkeypatch):
    """Should a link get past the refusal, the file that is the library's copy is never unlinked."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    wt = linked(p)
    lit(wt).mkdir(parents=True, exist_ok=True)
    (lit(wt) / "pdfs").symlink_to(lit(p) / "pdfs")
    monkeypatch.setattr(Library, "guard", lambda self: None)
    run(wt, "index")
    run(wt, "add", lit(wt) / "pdfs" / "smith2019.pdf", "--key", "smith2019", "--url", "https://example.org/w")
    assert names(p) == ["pdfs/smith2019.pdf"]


def test_a_file_that_git_tracks_is_never_moved_or_deleted(p, tmp_path, capsys):
    """An older project that committed its PDFs."""
    put(lit(p) / "pdfs" / "smith2019.pdf", WIDGETS)
    put(lit(p) / "pdfs" / "roe2001.pdf", GIZMOS)
    git(p, "add", "-f", "notes/lit/pdfs")
    commit(p, "papers")
    wt = linked(p)
    assert run(wt, "index") == 0
    assert not [x for x in git(wt, "status", "--short").splitlines() if x.startswith(" D")]
    assert sorted(x.name for x in (lit(wt) / "pdfs").iterdir() if not x.name.startswith(".")) == \
        ["roe2001.pdf", "smith2019.pdf"]
    capsys.readouterr()
    run(p, "check")
    assert "in the worktree" not in capsys.readouterr().out                 # tracked there: in the branch
    capsys.readouterr()
    assert run(p, "add", lit(p) / "pdfs" / "smith2019.pdf", "--name", "widgets") == 1          # a rename
    assert "git tracks" in capsys.readouterr().err
    assert not [x for x in git(p, "status", "--short").splitlines() if x.startswith(" D")]
    put(lit(wt) / "pdfs" / "new.pdf", pdf("Only in the branch"))
    git(wt, "add", "-f", "notes/lit/pdfs/new.pdf")
    capsys.readouterr()
    assert run(wt, "index") == 1 and "new.pdf: git tracks it in this worktree" in capsys.readouterr().out
    assert (lit(wt) / "pdfs" / "new.pdf").is_file()


def test_a_second_copy_that_git_tracks_stays(tmp_path, capsys):
    p = project(tmp_path)
    put(lit(p) / "pdfs" / "roe2001.pdf", GIZMOS)
    git(p, "add", "-f", "notes/lit/pdfs")
    commit(p, "papers")
    (lit(p) / "pdfs" / "roe2001.pdf").unlink()
    assert run(p, "add", put(lit(p) / "sources" / "copy.pdf", GIZMOS), "--name", "copy") == 0     # its own row
    git(p, "checkout", "--", "notes/lit/pdfs/roe2001.pdf")
    capsys.readouterr()
    assert run(p, "add", lit(p) / "pdfs" / "roe2001.pdf", "--name", "gizmos") == 0
    assert "stays: git tracks it" in capsys.readouterr().out and (lit(p) / "pdfs" / "roe2001.pdf").is_file()


@pytest.mark.parametrize("where", ["the repository's top", "a subfolder of the repository"])
def test_a_project_that_gets_git_later_keeps_its_record_through_git_clean(tmp_path, capsys, where):
    repo = tmp_path / "repo"
    p = project(repo / "sub" if "subfolder" in where else tmp_path, repo=False)
    for key, data in (("smith2019", WIDGETS), ("roe2001", GIZMOS)):
        assert run(p, "add", put(tmp_path / f"{key}.pdf", data), "--key", key) == 0
    assert run(p, "none", "act1998", "--why", "a law") == 0
    init_repo(repo if "subfolder" in where else p)
    assert run(p, "check") == 0 and run(p, "check") == 0
    assert len(record(p)) == 3                                              # copied once
    git(p, "clean", "-fdxq", "--", "notes")
    capsys.readouterr()
    assert run(p, "check") == 1 and "lost (2)" in capsys.readouterr().out


def test_git_dir_in_the_environment_never_moves_the_library(p, monkeypatch):
    """A git hook sets GIT_DIR: the folder at hand still says which checkout it is."""
    wt = linked(p)
    monkeypatch.setenv("GIT_DIR", str(p / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(p))
    lib = Library(wt)
    assert lib.linked and lib.home == p and lib.project == wt


def test_a_worktree_of_a_separate_git_folder_and_of_a_bare_repository(tmp_path, capsys):
    origin = project(tmp_path / "o")
    separate = tmp_path / "separate"
    subprocess.run(["git", "clone", "-q", "--separate-git-dir", str(tmp_path / "gitdir"), str(origin), str(separate)],
                   check=True)
    git(separate, "worktree", "add", "-q", "-b", "wt", str(tmp_path / "sepwt"))
    capsys.readouterr()
    assert run(tmp_path / "sepwt", "where") == 2                            # git doesn't say where its main checkout is
    err = capsys.readouterr().err
    assert "kept apart from its main checkout" in err and str(tmp_path / "gitdir") in err
    assert run(separate, "where") == 0 and capsys.readouterr().out.strip() == str(lit(separate) / "sources")
    bare = tmp_path / "proj.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(origin), str(bare)], check=True)
    git(bare, "worktree", "add", "-q", str(tmp_path / "main"), "main")
    assert run(tmp_path / "main", "where") == 2
    err = capsys.readouterr().err
    assert "bare repository" in err and str(bare) in err


def test_a_worktree_whose_branch_is_no_kit_project_never_writes_the_main_checkouts_index(p, tmp_path, capsys):
    git(p, "checkout", "-q", "-b", "plain")
    git(p, "rm", "-q", "-r", ".claude")
    commit(p, "no kit here")
    git(p, "checkout", "-q", "main")
    there = p / ".claude" / "worktrees" / "plain"
    git(p, "worktree", "add", "-q", str(there), "plain")
    assert run(there, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 2
    assert "has no .claude/research.yml" in capsys.readouterr().err and rows(p) == {} and names(p) == []


def test_check_in_the_main_checkout_names_a_worktrees_own_files(p, tmp_path, capsys):
    wt = linked(p)
    put(lit(wt) / "sources" / "saved-there.pdf", pdf("Saved in the worktree"))
    capsys.readouterr()
    assert run(p, "check") == 1
    assert f"sources/saved-there.pdf: in the worktree {wt}, and lost with it" in capsys.readouterr().out


def test_a_name_that_appears_meanwhile_is_never_overwritten_on_a_disk_without_hard_links(p, tmp_path, monkeypatch):
    import errno
    real = os.link

    def no_links(src, dst, *a, **k):
        if Path(dst).name == "w.pdf" and not calls:
            Path(dst).write_bytes(b"%PDF-1.4 a download that came in just now")
        calls.append(dst)
        raise OSError(errno.EPERM, "no hard links here")
    calls = []
    monkeypatch.setattr(os, "link", no_links)
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 2
    assert (lit(p) / "sources" / "w.pdf").read_bytes() == b"%PDF-1.4 a download that came in just now"
    (lit(p) / "sources" / "w.pdf").unlink()
    assert run(p, "add", tmp_path / "w.pdf", "--name", "w") == 0 and names(p) == ["sources/w.pdf"]
    monkeypatch.setattr(os, "link", real)


def test_a_worktrees_file_that_changes_while_it_is_moved_stays(p, monkeypatch):
    wt = linked(p)
    mine = put(lit(wt) / "sources" / "w.pdf", WIDGETS)
    real = Library.put

    def put_then_change(self, src, name, sha_):
        real(self, src, name, sha_)
        mine.write_bytes(WIDGETS + b"annotated")
    monkeypatch.setattr(Library, "put", put_then_change)
    run(wt, "index")
    assert mine.read_bytes() == WIDGETS + b"annotated" and names(p) == ["sources/w.pdf"]


def test_three_computers_with_other_files_under_one_name_settle_in_one_round(tmp_path, capsys):
    a = project(tmp_path / "a")
    b, c = clone_of(a, tmp_path / "b"), clone_of(a, tmp_path / "c")
    data = {a: pdf("The report as a has it"), b: pdf("The report as b has it"), c: pdf("The report as c has it")}
    for here in (a, b, c):
        assert run(here, "add", put(tmp_path / f"{here.name}.pdf", data[here]), "--name", "report") == 0
        commit(here, f"{here.name}'s report")

    def settle(here, other):
        pull(here, other)
        run(here, "check")
        code, out = said(capsys, here, "index")
        commit_any(here, "settled")
        return out
    for x, y in ((a, b), (c, b), (a, c), (b, a), (c, a)):
        settle(x, y)
    texts = [(lit(x) / "sources.csv").read_text() for x in (a, b, c)]
    for x, y in ((a, b), (b, c), (c, a), (b, a), (a, c)):
        settle(x, y)
    assert texts == [(lit(x) / "sources.csv").read_text() for x in (a, b, c)] and len(set(texts)) == 1
    for here in (a, b, c):
        assert names(here) == ["sources/report.pdf"]
        assert (lit(here) / "sources" / "report.pdf").read_bytes() == data[here]
    assert ids(a) == sorted(("sources/report.pdf", sha(x)) for x in data.values())


def test_a_name_taken_on_a_third_branch_takes_nothing_from_anyone(tmp_path, capsys):
    a = project(tmp_path / "a")
    b, c = clone_of(a, tmp_path / "b"), clone_of(a, tmp_path / "c")
    data = {a: pdf("a's report"), b: pdf("b's report"), c: pdf("c's second report")}
    assert run(a, "add", put(tmp_path / "a.pdf", data[a]), "--name", "report") == 0
    assert run(b, "add", put(tmp_path / "b.pdf", data[b]), "--name", "report") == 0
    assert run(c, "add", put(tmp_path / "c.pdf", data[c]), "--name", "report-2") == 0
    for here in (a, b, c):
        commit(here, here.name)
    for x, y in ((a, b), (c, a), (b, c), (a, b), (b, a), (c, b), (a, c)):
        pull(x, y)
        assert run(x, "index") == 0
        commit_any(x, "s")
    assert (lit(a) / "sources.csv").read_text() == (lit(b) / "sources.csv").read_text() == \
        (lit(c) / "sources.csv").read_text()
    for here, name in ((a, "sources/report.pdf"), (b, "sources/report.pdf"), (c, "sources/report-2.pdf")):
        assert names(here) == [name] and (name, sha(data[here])) in ids(here)
    assert len(ids(a)) == 3


def test_a_criss_cross_where_both_replace(tmp_path, capsys):
    a = project(tmp_path / "a")
    assert run(a, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    commit(a, "base")
    b = clone_of(a, tmp_path / "b")
    put(lit(b) / "pdfs" / "smith2019.pdf", WIDGETS)
    assert run(b, "index") == 0
    commit_any(b, "b index")
    va = pdf("Widgets in Small Towns: A Field Study", "version a")
    vb = pdf("Widgets in Small Towns: A Field Study", "version b")
    assert run(a, "add", put(tmp_path / "va.pdf", va), "--key", "smith2019", "--replace") == 0
    commit(a, "a replaces")
    assert run(b, "add", put(tmp_path / "vb.pdf", vb), "--key", "smith2019", "--replace") == 0
    commit(b, "b replaces")
    git(a, "fetch", "-q", str(b), "main")
    of_b = git(a, "rev-parse", "FETCH_HEAD").strip()
    git(b, "fetch", "-q", str(a), "main")
    of_a = git(b, "rev-parse", "FETCH_HEAD").strip()
    for here, head in ((a, of_b), (b, of_a)):
        git(here, "merge", "-q", "--no-edit", head)
        run(here, "index")
        commit_any(here, "settled")
    for _ in range(2):
        for x, y in ((a, b), (b, a)):
            pull(x, y)
            assert run(x, "index") == 0
            commit_any(x, "again")
    assert (lit(a) / "sources.csv").read_text() == (lit(b) / "sources.csv").read_text()
    assert ids(a) == sorted([("pdfs/smith2019--old-1.pdf", sha(WIDGETS)), ("pdfs/smith2019.pdf", sha(va)),
                             ("pdfs/smith2019.pdf", sha(vb))])
    for here, mine in ((a, va), (b, vb)):
        assert (lit(here) / "pdfs" / "smith2019.pdf").read_bytes() == mine


def test_tidy_drops_only_exact_copies():
    s1, s2 = "1" * 64, "2" * 64
    row = source_library.new_row
    given = [row(file="sources/report.pdf", saved="2026-01-01", sha256=s1, bytes=1),
             row(file="sources/report.pdf", saved="2026-01-02", sha256=s2, bytes=1),
             row(file="sources/report.pdf", saved="2026-01-01", sha256=s1, bytes=1, url="u"),
             row(file="pdfs/k1.pdf", key="k1", saved="2026-01-01", sha256=s1, bytes=1),
             row(key="roe2001", note="a book; out of print", origin="none"),
             row(key="roe2001", note="a book", origin="none")]
    got = source_library.tidy([*given, given[0], given[4]])
    assert got == source_library.order(given)
    one = source_library.merged([r for r in got if r["file"] == "sources/report.pdf" and r["sha256"] == s1])
    assert (one["url"], one["saved"]) == ("u", "2026-01-01")


def test_a_link_in_a_worktrees_own_folder_is_named_and_never_said_to_move(p, tmp_path, capsys):
    outside = put(tmp_path / "papers" / "x.pdf", GIZMOS)
    wt = linked(p)
    (lit(wt) / "pdfs").mkdir(parents=True, exist_ok=True)
    (lit(wt) / "pdfs" / "roe2001.pdf").symlink_to(outside)
    capsys.readouterr()
    assert run(wt, "index") == 1
    out = capsys.readouterr().out
    assert "pdfs/roe2001.pdf: a link in this worktree's own folder" in out and outside.is_file()
    assert run(wt, "check") == 1
    out = capsys.readouterr().out
    assert "pdfs/roe2001.pdf: a link in this worktree's own folder" in out and "`index` moves it" not in out


def test_a_replace_on_one_branch_and_an_add_on_another_merge_into_rows_that_work(p, tmp_path, capsys):
    new = put(tmp_path / "n.pdf", pdf("Widgets in Small Towns: A Field Study", "published version"))
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    commit(p)
    two_branches(p, tmp_path, lambda: run(p, "add", new, "--key", "smith2019", "--replace"),
                 lambda: run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--key", "roe2001"))
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(p), str(clone)], check=True)
    (clone / "paper").symlink_to(p / "paper")
    for checkout in (p, clone):
        assert run(checkout, "check", "smith2019", "roe2001") == 0 and run(checkout, "index") == 0
        assert rows(checkout)["pdfs/smith2019.pdf"]["sha256"] == sha(new.read_bytes())
        assert rows(checkout)["pdfs/smith2019--old-1.pdf"]["sha256"] == sha(WIDGETS)


def test_a_link_changed_on_one_branch_and_an_add_on_another(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--url", "https://example.org/a") == 0
    commit(p)
    two_branches(p, tmp_path, lambda: run(p, "add", lit(p) / "pdfs" / "smith2019.pdf", "--key", "smith2019",
                                          "--url", "https://doi.org/10.1234/w.1"),
                 lambda: run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--key", "roe2001"))
    assert run(p, "check", "smith2019", "roe2001") == 0                # the merge may bring the old row back: both
    urls = {r["url"] for r in all_rows(p) if r["file"] == "pdfs/smith2019.pdf"}        # stay, read as one
    assert "https://doi.org/10.1234/w.1" in urls and urls <= {"https://doi.org/10.1234/w.1", "https://example.org/a"}


# -- a row is a file and its bytes (fourth review round) -------------------------------------------------------------

def test_settling_one_key_never_settles_another_with_the_same_bytes(p, tmp_path, capsys):
    """One PDF for two references (a volume cited for two chapters), both lost here: `none smith2019` settles that
    file only, and roe2001's copy is still lost."""
    both = pdf("Widgets in Small Towns:", "A Field Study", "Gizmos of the Rural North", "a volume")
    for key in ("smith2019", "roe2001"):
        assert run(p, "add", put(tmp_path / f"{key}.pdf", both), "--key", key) == 0
    for name in names(p):
        (lit(p) / name).unlink()
    assert run(p, "none", "smith2019", "--why", "the volume went back") == 0
    assert said(capsys, p, "check", "smith2019") == (0, "smith2019: settled: the volume went back\n")
    assert said(capsys, p, "check", "roe2001")[0] == 1
    assert run(p, "needs") == 0 and "roe2001" in (lit(p) / "inbox" / "needs_download.md").read_text()


def test_a_parts_reason_is_never_the_references_own(p, tmp_path, capsys):
    apx = pdf("Widgets in Small Towns:", "A Field Study", "Online appendix")
    assert run(p, "add", put(tmp_path / "apx.pdf", apx), "--key", "smith2019", "--part", "appendix") == 0
    (lit(p) / "pdfs" / "smith2019--appendix.pdf").unlink()
    assert run(p, "none", "pdfs/smith2019--appendix.pdf", "--why", "not needed") == 0
    assert said(capsys, p, "check", "smith2019") == (1, "smith2019: no stored copy, and no reason\n")
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    run(p, "check")                                                         # the next command keeps the part's reason
    assert reasons(p) == [("smith2019", "pdfs/smith2019--appendix.pdf", sha(apx), "not needed")]


def test_none_of_a_file_settles_this_computers_own_bytes_and_refuses_one_it_never_stored(tmp_path, capsys):
    from sources_kit import two_reports
    a, b, mine_a, mine_b = two_reports(tmp_path)
    (lit(b) / "sources" / "report.pdf").unlink()
    assert run(b, "none", "sources/report.pdf", "--why", "b's copy was deleted") == 0
    assert reasons(b) == [("", "sources/report.pdf", sha(mine_b), "b's copy was deleted")]
    assert said(capsys, a, "none", "sources/other.pdf", "--why", "x")[0] == 1          # a never stored it
    assert "never stored" in said(capsys, b, "none", "sources/report.pdf", "--why", "again")[1]


def test_a_rename_before_index_leaves_no_second_row(tmp_path, capsys):
    from sources_kit import two_reports
    a, b, mine_a, mine_b = two_reports(tmp_path)
    assert run(b, "add", lit(b) / "sources" / "report.pdf", "--name", "b report") == 0
    assert ids(b) == sorted([("sources/b-report.pdf", sha(mine_b)), ("sources/report.pdf", sha(mine_a))])


def test_index_adds_a_row_for_a_hand_renamed_file_and_never_changes_a_coauthors_row(p, tmp_path, capsys):
    """This computer renames its sources/a.pdf by hand; a coauthor stored other bytes as sources/a.pdf: its row stays,
    whichever was saved first."""
    mine, theirs = pdf("This computer's file"), pdf("The coauthor's file")
    d = clone_of(p, tmp_path / "d")
    assert run(p, "add", put(tmp_path / "w.pdf", mine), "--name", "a") == 0
    commit(p, "a")
    assert run(d, "add", put(tmp_path / "y.pdf", theirs), "--name", "a") == 0
    commit(d, "d")
    (lit(p) / "sources" / "a.pdf").rename(lit(p) / "sources" / "b.pdf")
    pull(p, d)
    assert run(p, "index") == 0                                     # every row stays: index removes none
    assert ids(p) == sorted([("sources/a.pdf", sha(theirs)), ("sources/a.pdf", sha(mine)),
                             ("sources/b.pdf", sha(mine))])
    commit_any(p)
    pull(d, p)
    assert run(d, "index") == 0 and (lit(d) / "sources.csv").read_text() == (lit(p) / "sources.csv").read_text()


def test_the_index_text_is_the_same_whatever_order_its_rows_came_in():
    row = source_library.new_row
    rows = [row(file="sources/report.pdf", saved="2026-01-01", sha256=x * 64, bytes=1) for x in "321"]
    rows += [row(key="k", note="b", origin="none"), row(key="k", file="sources/report.pdf", sha256="2" * 64,
                                                         note="a", origin="none")]
    assert source_library.dump(rows) == source_library.dump(rows[::-1])


def test_a_free_name_grows_from_its_stem(p, tmp_path):
    lib = Library(p)
    lib.read_record()
    lib.read_index()
    for name in ("report.pdf", "report-2.pdf", "budget-2019.pdf"):
        put(lit(p) / "sources" / name, pdf(name))
    assert lib.free_name("sources", "report-2", ".pdf") == "sources/report-3.pdf"     # a numbered name goes on
    assert lib.free_name("sources", "budget-2019", ".pdf") == "sources/budget-2019-2.pdf"   # its own number stays
    assert lib.free_name("sources", "report", ".pdf") == "sources/report-3.pdf"
    lib.rows = [source_library.new_row(file="sources/memo.pdf", sha256="1" * 64)]
    assert lib.free_name("sources", "memo", ".pdf", "2" * 64) == "sources/memo-2.pdf"   # a row of other bytes
    assert lib.free_name("sources", "memo", ".pdf", "1" * 64) == "sources/memo.pdf"     # its own bytes' row


def test_a_private_lost_files_name_is_never_taken(p, tmp_path):
    """Its row is in no index, only in this computer's record: the name stays taken."""
    assert run(p, "add", put(tmp_path / "d.pdf", pdf("A private draft")), "--name", "draft", "--private") == 0
    (lit(p) / "sources" / "draft.pdf").unlink()
    assert run(p, "add", put(tmp_path / "o.pdf", pdf("Another document")), "--name", "draft") == 0
    assert names(p) == ["sources/draft-2.pdf"]


def test_a_changed_file_is_no_stored_copy_of_its_key(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "g.pdf", GIZMOS), "--key", "roe2001") == 0
    (lit(p) / "pdfs" / "roe2001.pdf").write_bytes(pdf("cut"))
    assert said(capsys, p, "check", "roe2001")[0] == 1


def test_a_row_of_bytes_this_computer_renamed_with_add_is_no_longer_its_own(p, tmp_path, capsys):
    """`add --name b` replaced this computer's (a.pdf, its bytes): a merge that brings that row back gives a row of
    another computer's, never a loss, whatever happens to b."""
    assert run(p, "add", put(tmp_path / "a.pdf", WIDGETS), "--name", "a") == 0
    old = rows(p)["sources/a.pdf"]
    assert run(p, "add", lit(p) / "sources" / "a.pdf", "--name", "b") == 0
    index = lit(p) / "sources.csv"
    index.write_text(index.read_text() + source_library.line(old) + "\n")            # a merge brings it back
    out = said(capsys, p, "check")[1]
    assert "1 file is on another computer" in out and "lost (" not in out
    (lit(p) / "sources" / "b.pdf").write_bytes(pdf("annotated"))
    out = said(capsys, p, "check")[1]
    assert "sources/b.pdf: its bytes changed" in out and "1 file is on another computer" in out
    assert "sources/a.pdf" not in out


def test_a_settled_loss_never_settles_another_computers_row_of_the_same_bytes(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    assert run(p, "none", "smith2019", "--why", "lost") == 0
    theirs = source_library.new_row(file="pdfs/roe2001.pdf", key="roe2001", origin="web", saved="2026-01-01",
                                    bytes=len(WIDGETS), sha256=sha(WIDGETS))
    index = lit(p) / "sources.csv"
    index.write_text(index.read_text() + source_library.line(theirs) + "\n")         # a coauthor's, the same bytes
    assert said(capsys, p, "check", "roe2001") == (0, "roe2001: pdfs/roe2001.pdf, on another computer\n")


def test_none_of_a_file_never_takes_another_computers_row_of_that_name(p, tmp_path):
    assert run(p, "add", put(tmp_path / "r.pdf", pdf("A report")), "--name", "r") == 0
    theirs = source_library.new_row(file="sources/r.pdf", origin="web", saved="2026-01-01", bytes=1, sha256="0" * 64)
    index = lit(p) / "sources.csv"
    head, *rest = index.read_text().splitlines()
    index.write_text("\n".join([head, source_library.line(theirs), *rest]) + "\n")   # read before this one's
    (lit(p) / "sources" / "r.pdf").unlink()
    assert run(p, "none", "sources/r.pdf", "--why", "deleted") == 0
    assert reasons(p) == [("", "sources/r.pdf", sha(pdf("A report")), "deleted")]


# -- every state worked out when read; rows only grow (fifth review round) -------------------------------------------

@pytest.mark.parametrize("how", ["rename", "copy"])
def test_a_private_file_renamed_or_copied_by_hand_never_reaches_the_index(p, tmp_path, how, capsys):
    assert run(p, "add", put(tmp_path / "m.pdf", pdf("A confidential memo")), "--name", "secret-memo", "--title",
               "Confidential memo", "--url", "https://intranet.example.org/memo.pdf", "--private") == 0
    src = lit(p) / "sources" / "secret-memo.pdf"
    (os.rename if how == "rename" else shutil.copy)(src, lit(p) / "sources" / "memo-v1.pdf")
    code, out = said(capsys, p, "index")
    assert code == 0 and all_rows(p) == [] and record(p)[-1]["private"] is True
    assert f"{2 if how == 'copy' else 1} private, in this computer's record only" in out
    out = check_out(p)
    assert "not in the index (" not in out and f"{2 if how == 'copy' else 1} private, not in the index" in out


def test_none_of_a_private_key_or_file_is_in_the_record_only(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--private", "--title",
               "Private draft") == 0
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    assert run(p, "none", "smith2019", "--why", "gone") == 0 and all_rows(p) == []
    assert said(capsys, p, "check", "smith2019") == (0, "smith2019: settled: gone\n")
    assert run(p, "add", put(tmp_path / "m.pdf", pdf("A memo")), "--name", "memo", "--private") == 0
    (lit(p) / "sources" / "memo.pdf").unlink()
    assert run(p, "none", "sources/memo.pdf", "--why", "deleted") == 0 and all_rows(p) == []
    assert "lost (" not in check_out(p)


def test_other_bytes_put_over_a_file_read_as_changed_whoever_has_a_row_of_them(p, tmp_path):
    """b's bytes put over a's file of the same name: a's own bytes are gone from a, and a says so, though b's row of the
    bytes that are there is in a's index."""
    b = clone_of(p, tmp_path / "b")
    mine, theirs = pdf("The report, first printing"), pdf("The report, second printing")
    assert run(p, "add", put(tmp_path / "1.pdf", mine), "--name", "report") == 0
    assert run(b, "add", put(tmp_path / "2.pdf", theirs), "--name", "report") == 0
    commit(p)
    commit(b)
    pull(p, b)
    (lit(p) / "sources" / "report.pdf").write_bytes(theirs)
    out = check_out(p)
    assert "sources/report.pdf: its bytes changed since it was saved" in out and "another computer" not in out
    assert run(p, "index") == 1 and ids(p) == sorted([("sources/report.pdf", sha(mine)),
                                                      ("sources/report.pdf", sha(theirs))])


def test_two_copies_one_deleted_one_renamed_keep_every_row_and_lose_nothing(p, tmp_path, monkeypatch):
    """Both old names read as moved to the new one, whatever the order of a set."""
    assert run(p, "add", put(tmp_path / "x.pdf", pdf("A report")), "--name", "a") == 0
    shutil.copy(lit(p) / "sources" / "a.pdf", lit(p) / "sources" / "b.pdf")
    assert run(p, "index") == 0
    (lit(p) / "sources" / "a.pdf").unlink()
    os.rename(lit(p) / "sources" / "b.pdf", lit(p) / "sources" / "c.pdf")
    assert run(p, "index") == 0 and list(rows(p)) == ["sources/a.pdf", "sources/b.pdf", "sources/c.pdf"]
    lib = Library(p)
    lib.read_record()
    lib.read_index(save=False)
    from source_refs import Shelf
    assert set(Shelf(lib).state.values()) == {("moved", "sources/c.pdf"), ("stored", "sources/c.pdf")}
    assert "lost (" not in check_out(p)


def test_the_same_bytes_added_on_another_computer_never_change_its_row(p, tmp_path):
    b = clone_of(p, tmp_path / "b")
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--url",
               "https://publisher.example.org/w.pdf") == 0
    commit(p)
    pull(b, p)
    before = (lit(b) / "sources.csv").read_text()
    assert run(b, "add", put(tmp_path / "w2.pdf", WIDGETS), "--key", "smith2019") == 0    # says nothing more
    assert (lit(b) / "sources.csv").read_text() == before and names(b) == ["pdfs/smith2019.pdf"]
    assert run(b, "add", lit(b) / "pdfs" / "smith2019.pdf", "--key", "smith2019", "--title", "A title of b's") == 0
    titles = sorted(r["title"] for r in all_rows(b))                    # a row of b's beside a's, which stays
    assert titles == ["A title of b's", "Widgets in Small Towns: A Field Study"]


def test_a_replace_of_a_changed_file_stores_under_the_keys_name_and_replaces_its_first_bytes(p, tmp_path):
    """--replace replaces this computer's own pair of the bytes it first stored there: that pair holds no name for it,
    its row gives way, and nothing reads as lost or as another computer's."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    (lit(p) / "pdfs" / "smith2019.pdf").write_bytes(pdf("Widgets in Small Towns: A Field Study", "with my notes"))
    new = put(tmp_path / "n.pdf", pdf("Widgets in Small Towns: A Field Study", "the publisher's copy"))
    assert run(p, "add", new, "--key", "smith2019", "--replace") == 0
    assert names(p) == ["pdfs/smith2019--old-1.pdf", "pdfs/smith2019.pdf"]
    assert record(p)[-1]["replaces"] == [["pdfs/smith2019.pdf", sha(WIDGETS)]]
    assert sha(WIDGETS) not in {s for _, s in ids(p)}
    out = check_out(p)
    assert "another computer" not in out and "lost (" not in out and "replaced by" not in out


@pytest.mark.parametrize("bytes_", ["other", "the same"])
def test_a_coauthors_row_still_holds_the_keys_name_for_replace(p, tmp_path, bytes_):
    """D1: another computer's row at the key's name, of other bytes or of the very bytes this --replace replaces here
    (its own copy), keeps the name: the new file goes elsewhere."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    theirs = source_library.new_row(file="pdfs/smith2019.pdf", key="smith2019", origin="web", saved="2026-01-01",
                                    url="https://example.org/theirs.pdf", bytes=1,
                                    sha256="0" * 64 if bytes_ == "other" else sha(WIDGETS))
    index = lit(p) / "sources.csv"
    index.write_text(index.read_text() + source_library.line(theirs) + "\n")
    new = put(tmp_path / "n.pdf", pdf("Widgets in Small Towns: A Field Study", "second edition"))
    assert run(p, "add", new, "--key", "smith2019", "--replace") == 0
    assert names(p) == ["pdfs/smith2019--old-1.pdf", "pdfs/smith2019-2.pdf"]
    assert ("pdfs/smith2019.pdf", theirs["sha256"]) in ids(p)


@pytest.mark.parametrize("stop", ["set_row", "log"])
def test_a_private_add_that_stops_after_the_copy_never_reaches_the_index(p, tmp_path, monkeypatch, stop):
    """The record marks the bytes private before the copy: `index` and the hook honour the mark."""
    calls = []
    nth = 2 if stop == "log" else 1                                   # the first line of the record is the mark
    restore = stop_at(monkeypatch, Library, stop, when=lambda *a, **k: calls.append(1) or len(calls) == nth)
    with pytest.raises(KeyboardInterrupt):
        run(p, "add", put(tmp_path / "m.pdf", pdf("A confidential memo")), "--name", "secret-memo", "--private")
    restore()
    assert names(p) == ["sources/secret-memo.pdf"] and [x.get("file") for x in record(p)] == [None]
    assert run(p, "index") == 0 and all_rows(p) == [] and record(p)[-1]["private"] is True
    assert "not in the index (" not in check_out(p)


def test_a_refused_add_settles_nothing(p, tmp_path):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    commit(p)
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    new = put(lit(p) / "sources" / "w2.pdf", pdf("Widgets in Small Towns: A Field Study", "second edition"))
    git(p, "add", "-f", str(new))
    commit(p, "an older project tracked a file")
    assert run(p, "add", new, "--key", "smith2019") == 1                 # git tracks it: never moved
    assert not [x for x in record(p) if x.get("dropped")]
    assert check_out(p, "smith2019") == "smith2019: lost: pdfs/smith2019.pdf is gone from this computer\n"


def test_index_takes_a_hand_renamed_files_row_from_every_row_of_its_old_name(p, tmp_path):
    """M01: what the rows of the old (file, sha256) say, read as one, and not only this computer's record of it."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 0
    row = rows(p)["sources/w.pdf"]
    index = lit(p) / "sources.csv"
    index.write_text(index.read_text() + source_library.line({**row, "url": "https://example.org/w.pdf"}) + "\n")
    os.rename(lit(p) / "sources" / "w.pdf", lit(p) / "sources" / "v.pdf")
    assert run(p, "index") == 0 and rows(p)["sources/v.pdf"]["url"] == "https://example.org/w.pdf"


def test_the_same_bytes_back_under_their_lost_name_write_no_reason(p, tmp_path):
    """M05: nothing was replaced: no reason row, no settled line, and nothing lost or replaced to read."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    assert "lost (" in check_out(p)
    assert run(p, "add", put(tmp_path / "w2.pdf", WIDGETS), "--key", "smith2019") == 0
    assert names(p) == ["pdfs/smith2019.pdf"] and reasons(p) == [] and not [x for x in record(p) if x.get("dropped")]
    out = check_out(p)
    assert "lost (" not in out and "replaced" not in out


def test_the_gitattributes_come_before_the_index(p, tmp_path, monkeypatch):
    attributes = lit(p) / ".gitattributes"
    attributes.unlink(missing_ok=True)
    calls = []
    stop_at(monkeypatch, source_library, "atomic_write", when=lambda *a, **k: calls.append(a[0]) or len(calls) == 2)
    with pytest.raises(KeyboardInterrupt):
        run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019")
    assert calls == [attributes, lit(p) / "sources.csv"] and attributes.is_file() and all_rows(p) == []


def test_a_set_aside_file_never_replaces_the_lost_reference(p, tmp_path):
    """--old-1 is another part of the key: the lost reference itself is lost."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    new = put(tmp_path / "n.pdf", pdf("Widgets in Small Towns: A Field Study", "second edition"))
    assert run(p, "add", new, "--key", "smith2019", "--replace") == 0
    assert names(p) == ["pdfs/smith2019--old-1.pdf", "pdfs/smith2019.pdf"]
    (lit(p) / "pdfs" / "smith2019.pdf").unlink()
    out = check_out(p)
    assert "pdfs/smith2019.pdf: gone" in out and "replaced" not in out


def test_a_private_keys_reason_is_in_the_record_only(p, tmp_path, capsys):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--private") == 0
    assert run(p, "add", lit(p) / "pdfs" / "smith2019.pdf", "--name", "memo") == 0          # no copy of it now
    assert run(p, "none", "smith2019", "--why", "kept as a memo") == 0 and all_rows(p) == []
    assert said(capsys, p, "check", "smith2019") == (0, "smith2019: no copy: kept as a memo\n")


def test_every_pair_of_the_record_counts_not_only_the_last_line_of_a_name(p, tmp_path):
    """A record with two lines of one name and no replacement between them (written by hand, or by an older kit): the
    first bytes, gone, are still read, as changed."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--name", "w") == 0
    lib = Library(p)
    lib.read_record()
    lib.log({**rows(p)["sources/w.pdf"], "sha256": sha(GIZMOS), "bytes": str(len(GIZMOS))})
    (lit(p) / "sources" / "w.pdf").write_bytes(GIZMOS)
    assert "sources/w.pdf: its bytes changed since it was saved" in check_out(p)


def test_the_one_function_that_writes_rows_refuses_private_bytes_and_keys_itself(p, tmp_path):
    """Whatever its caller says: a row of bytes or of a key that this computer holds as private never reaches the
    index."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--private") == 0
    lib = Library(p)
    with lib.writing():
        for row in (source_library.new_row(file="sources/copy.pdf", saved="2026-01-01", bytes=1, sha256=sha(WIDGETS)),
                    source_library.new_row(key="smith2019", note="no copy", origin="none")):
            lib.set_row(row)
    assert all_rows(p) == []


# -- the re-check of round 5 (sixth review round) --------------------------------------------------------------------

def test_a_private_add_of_bytes_a_coauthor_published_writes_no_row(p, tmp_path):
    """N8: --private is never dropped, whatever rows the bytes have; the coauthor's row stays as it is."""
    b = clone_of(p, tmp_path / "b")
    doc = pdf("Annual report of the water board")
    assert run(b, "add", put(tmp_path / "d.pdf", doc), "--name", "water-board-report") == 0
    commit(b)
    pull(p, b)
    before = (lit(p) / "sources.csv").read_text()
    assert run(p, "add", put(tmp_path / "d2.pdf", doc), "--name", "client-memo", "--private", "--title",
               "Confidential memo", "--url", "https://intranet.example.org/77.pdf") == 0
    assert (lit(p) / "sources.csv").read_text() == before and names(p) == ["sources/client-memo.pdf"]
    assert run(p, "index") == 0 and (lit(p) / "sources.csv").read_text() == before


def test_a_file_named_for_a_private_key_gets_no_row_from_add_or_index(p, tmp_path):
    """N4, N7: the key a pdfs/ name gives (smith2019--appendix) is private too: a copy of its bytes that `add` finds,
    and a hand copy that sorts before it in `index`, get no row either."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019", "--private") == 0
    appendix = pdf("Online appendix to Widgets in Small Towns")
    put(lit(p) / "pdfs" / "smith2019--appendix.pdf", appendix)
    shutil.copy(lit(p) / "pdfs" / "smith2019--appendix.pdf", lit(p) / "pdfs" / "copy-1.pdf")
    assert run(p, "index") == 0 and all_rows(p) == []
    assert all(x.get("private") for x in record(p))                 # every line it wrote keeps the private mark
    q = project(tmp_path / "q")
    assert run(q, "add", put(tmp_path / "w2.pdf", WIDGETS), "--key", "smith2019", "--private") == 0
    put(lit(q) / "pdfs" / "smith2019--appendix.pdf", appendix)
    assert run(q, "add", put(tmp_path / "a.pdf", appendix), "--name", "appendix") == 0 and all_rows(q) == []
    r = project(tmp_path / "r")
    assert run(r, "add", put(tmp_path / "w3.pdf", WIDGETS), "--key", "smith2019", "--private") == 0
    put(lit(r) / "pdfs" / "smith2019--appendix.pdf", appendix)
    assert run(r, "add", lit(r) / "pdfs" / "smith2019--appendix.pdf", "--name", "appendix") == 0   # renamed away from
    assert names(r) == ["pdfs/smith2019.pdf", "sources/appendix.pdf"] and all_rows(r) == []          # its private name


def test_index_keeps_the_private_mark_of_a_key_given_by_what_it_is_a_copy_of(p, tmp_path):
    """M20: a hand-renamed file of a key that became private later: its name gives no key, what this computer wrote of
    its bytes does, and the record's line keeps the mark."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    os.rename(lit(p) / "pdfs" / "smith2019.pdf", lit(p) / "pdfs" / "old.pdf")
    assert run(p, "add", put(tmp_path / "x.pdf", pdf("Appendix of Widgets in Small Towns: A Field Study")),
               "--key", "smith2019", "--part", "appendix", "--private") == 0
    assert run(p, "index") == 0 and "pdfs/old.pdf" not in rows(p)
    assert [x.get("private") for x in record(p) if x.get("file") == "pdfs/old.pdf"] == [True]


@pytest.mark.parametrize("how", ["a stop inside set_aside", "a hand rename"])
def test_replace_records_the_moved_key_file_where_it_is_before_it_frees_the_name(p, tmp_path, monkeypatch, how):
    """N1, N1b: the old version, moved to another name (set aside by a --replace that stopped, or renamed by hand), is
    recorded there first, with its row: its later loss is read, never hidden."""
    v2 = pdf("Widgets in Small Towns: A Field Study", "second printing")
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    if how == "a hand rename":
        moved = "pdfs/old-printing.pdf"
        os.rename(lit(p) / "pdfs" / "smith2019.pdf", lit(p) / moved)
        assert "pdfs/old-printing.pdf: it was pdfs/smith2019.pdf" in check_out(p)
    else:
        moved = "pdfs/smith2019--old-1.pdf"
        restore = stop_at(monkeypatch, Library, "log")
        with pytest.raises(KeyboardInterrupt):
            run(p, "add", put(tmp_path / "v2.pdf", v2), "--key", "smith2019", "--replace")
        restore()
    assert run(p, "add", put(tmp_path / "v2.pdf", v2), "--key", "smith2019", "--replace") == 0
    assert names(p) == sorted([moved, "pdfs/smith2019.pdf"]) and moved in rows(p)
    assert (moved, sha(WIDGETS)) in Library_own(p)
    (lit(p) / moved).unlink()
    out = check_out(p)
    assert f"{moved}: gone" in out or f"{moved}: replaced by pdfs/smith2019.pdf" in out


def Library_own(p):
    lib = Library(p)
    lib.read_record()
    return set(lib.record.own)


def test_check_never_calls_a_file_the_same_as_a_name_that_holds_other_bytes(p, tmp_path):
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    shutil.copy(lit(p) / "pdfs" / "smith2019.pdf", lit(p) / "pdfs" / "copy.pdf")
    assert "pdfs/copy.pdf: the same bytes as pdfs/smith2019.pdf" in check_out(p)
    (lit(p) / "pdfs" / "smith2019.pdf").write_bytes(pdf("Widgets in Small Towns: A Field Study", "annotated"))
    out = check_out(p)
    assert "pdfs/copy.pdf: it was pdfs/smith2019.pdf" in out and "the same bytes as" not in out


def test_a_lost_file_without_a_key_is_never_replaced_by_one_of_the_same_link(p, tmp_path):
    """N2: two documents whose links differ only by an id that cleaning drops: one is lost, and stays lost; check
    names the other, and the exact command that settles the loss if it is a version of it."""
    for name, doc, n in (("water-memo", pdf("Ministry memo on water rights"), 123),
                         ("land-order", pdf("Court order in a land case"), 456)):
        assert run(p, "add", put(tmp_path / f"{name}.pdf", doc), "--name", name,
                   "--url", f"https://portal.example.gov/GetDocument?docKey={n}") == 0
    (lit(p) / "sources" / "water-memo.pdf").unlink()
    out = check_out(p)
    assert "sources/water-memo.pdf: gone" in out and "replaced by another version" not in out
    assert "`sources.py none sources/water-memo.pdf --why 'replaced by sources/land-order.pdf'`" in out


def test_replace_keeps_the_name_of_a_moved_key_file_it_could_not_record(p, tmp_path):
    """The moved file stands at a name where this computer stored other bytes (index leaves such a file out): it can't
    be recorded there, so its old pair keeps the key's name, and the new file takes another."""
    assert run(p, "add", put(tmp_path / "w.pdf", WIDGETS), "--key", "smith2019") == 0
    assert run(p, "add", put(tmp_path / "n.pdf", pdf("Notes of a meeting")), "--name", "notes") == 0
    (lit(p) / "sources" / "notes.pdf").unlink()
    os.rename(lit(p) / "pdfs" / "smith2019.pdf", lit(p) / "sources" / "notes.pdf")
    v2 = put(tmp_path / "v2.pdf", pdf("Widgets in Small Towns: A Field Study", "second printing"))
    assert run(p, "add", v2, "--key", "smith2019", "--replace") == 0
    assert names(p) == ["pdfs/smith2019-2.pdf", "sources/notes.pdf"]
    assert ("pdfs/smith2019.pdf", sha(WIDGETS)) in Library_own(p)
