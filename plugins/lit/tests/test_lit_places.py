"""Whose a file is (lit_places): the project that a folder is in, also where git doesn't answer and outside git; what
is taken from another project; which places are a project's own files; and the marks on the lines of the runs near a
file. Every project and file here is invented."""
import json
import os
import shutil

import pytest

import lit_places
import lit_project
import lit_where
from build_fixture import git, write
from collection_kit import coll, project, set_collection  # noqa: F401 - coll
from lit_paths import LitError


def folder(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


def a_run(path):
    """A folder that has a lit run's two files."""
    write(path / "plan.md", "# An invented plan\n")
    write(path / "records.jsonl", "")
    return path


def no_answer(p) -> None:
    """The project's .git leads nowhere, as a worktree's does when its repository moved."""
    shutil.rmtree(p / ".git")
    (p / ".git").write_text("gitdir: /nowhere/.git/worktrees/x\n")


# -- the project that a folder is in -----------------------------------------------------------------------------------

def test_home_is_the_folder_of_the_project(tmp_path):
    p, home = project(tmp_path / "work"), lit_places.home
    assert home(folder(p / "a" / "b")) == home(p) == p
    no_answer(p)
    assert home(p / "a" / "b") == p
    assert home(folder(tmp_path / "downloads" / "today")) is None
    plain = folder(tmp_path / "plain")
    assert home(folder(plain / "notes" / "lit" / "sources")) == plain
    assert home(a_run(plain / "notes" / "lit" / "searches" / "run") / "pdfs") == plain
    assert home(a_run(tmp_path / "runs" / "one") / "inbox") == tmp_path / "runs" / "one"
    write(plain / "lit.toml", 'collection = "out"\n')
    write(tmp_path / "lit.toml", 'collection = "in"\n')
    assert home(plain / "notes" / "lit" / "sources") == plain and home(tmp_path / "downloads" / "today") == tmp_path


@pytest.mark.parametrize("how", ["leads nowhere", "a link to nowhere", "not a repository", "git isn't there"])
def test_a_folder_with_a_git_that_doesn_t_answer_has_no_project_that_lit_can_tell(coll, tmp_path, monkeypatch, how):
    """Not one outside git either, for which --project would give a name; nor the repository that it is in."""
    outer = project(tmp_path / "work")
    p = project(outer, "secret", None)
    if how == "leads nowhere":
        no_answer(p)
    elif how == "a link to nowhere":
        shutil.rmtree(p / ".git")
        (p / ".git").symlink_to(tmp_path / "moved")
    elif how == "not a repository":
        (p / ".git" / "HEAD").unlink()                                  # git goes on up, to the outer repository
    else:
        monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    for name in (None, "proj-x"):
        got = lit_project.project_of(p / "README.md", name)
        assert (got.name, got.declared, got.git) == (None, None, True)
        assert f"there is a .git in {p}, and git doesn't answer there" in got.why
    assert lit_where.use(p).state == "undeclared"


def test_a_shallow_clone_s_project_can_t_be_told(coll, tmp_path, monkeypatch):
    """Its first commit isn't the project's, so a project that went out would be another one to lit."""
    p = project(tmp_path / "work")
    write(p / "README.md", "More.\n")
    git(p, "commit", "-qam", "more")
    copy = tmp_path / "copy" / p.name
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{p}", str(copy))
    use = lit_where.use(copy)
    assert use.state == "undeclared" and "git fetch --unshallow" in use.why
    git(copy, "fetch", "-q", "--unshallow")
    assert lit_where.use(copy).state == "in"
    real = lit_project._git                                             # a git that doesn't know the question
    monkeypatch.setattr(lit_project, "_git", lambda *a: None if "--is-shallow-repository" in a else real(*a))
    assert lit_where.use(copy).state == "undeclared"


# -- what is taken from another project --------------------------------------------------------------------------------

def test_another_project_s_files_are_taken_only_when_it_is_in(coll, tmp_path):
    mine = project(tmp_path / "work")

    def why(path) -> str:
        return lit_places.other_project(path, mine)
    assert why(folder(mine / "drafts")) == why(folder(tmp_path / "downloads")) == ""
    assert why(project(tmp_path / "work", "proj-b")) == ""
    assert "proj-c is declared out" in why(project(tmp_path / "work", "proj-c", "out"))
    assert "proj-d hasn't declared" in why(project(tmp_path / "work", "proj-d", None))
    bad = project(tmp_path / "work", "proj-e")
    write(bad / "lit.toml", 'collection = "perhaps"\n')
    assert "declaration can't be read" in why(bad)
    lost = project(tmp_path / "work", "proj-f", None)
    no_answer(lost)
    assert "git doesn't answer" in why(lost)
    set_collection("")
    assert why(mine) == "" and "no collection is set" in why(tmp_path / "work" / "proj-b")


def test_the_reason_names_the_repository_that_decided(coll, tmp_path):
    """A home folder kept in git is a project that hasn't declared itself, and its downloads are its files: the reason
    names the repository's full path, so that the user sees which .git decided (review finding P6)."""
    mine, home = project(tmp_path / "work"), project(tmp_path, "home", None)
    why = lit_places.other_project(folder(home / "Downloads" / "today"), mine)
    assert "home hasn't declared" in why and f"the git repository {home}" in why


@pytest.mark.parametrize("commits", [True, False])
def test_a_project_of_the_same_name_is_another_one(coll, tmp_path, commits):
    """Its files are taken as those of any other project: when it is in."""
    mine, other = tmp_path / "one" / "paper", tmp_path / "two" / "paper"
    for p, said in ((mine, "in"), (other, "out")):
        write(p / "lit.toml", f'collection = "{said}"\n')
        git(p, "init", "-q")
        if commits:
            git(p, "add", "-A")
            git(p, "commit", "-qm", f"the paper of {p.parent.name}")
    assert "paper is declared out" in lit_places.other_project(other, mine)


def test_another_checkout_of_this_project_is_asked_too(coll, tmp_path):
    mine = project(tmp_path / "work")
    clone, tree = tmp_path / "private" / mine.name, tmp_path / "tree"
    git(tmp_path, "clone", "-q", str(mine), str(clone))
    git(mine, "worktree", "add", "-q", "-b", "side", str(tree))
    for other in (clone, tree):
        assert lit_places.other_project(other, mine) == ""
        write(other / "lit.toml", 'collection = "out"\n')
        assert "proj-a is declared out" in lit_places.other_project(other, mine)


def test_a_project_outside_git_is_asked_by_its_lit_toml(coll, tmp_path):
    mine, plain = project(tmp_path / "work"), folder(tmp_path / "plain")
    library, run = folder(plain / "notes" / "lit" / "pdfs"), a_run(tmp_path / "runs" / "one")
    for path in (library, folder(run / "pdfs")):
        assert "outside git" in lit_places.other_project(path, mine)
    assert lit_places.other_project(plain, mine) == ""                  # downloads
    for said, taken in (("in", True), ("out", False), ("perhaps", False)):
        write(plain / "lit.toml", f'collection = "{said}"\n')
        assert [bool(lit_places.other_project(path, mine)) for path in (library, plain)] == [not taken] * 2


# -- a project's own files ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path, own", [
    ("drafts/x.pdf", True), ("x.pdf", True), ("notes/lit/sources/x.pdf", True), ("notes/lit/pdfs/x--old-2.pdf", True),
    ("notes/lit/inbox/x.pdf", True), ("notes/lit/pdfs/new/x.pdf", True), ("pdfs/x.pdf", True), ("inbox/x.pdf", True),
    ("notes/lit/searches/run/x.pdf", True), ("notes/lit/searches/run/inbox/new/x.pdf", True),
    ("notes/lit/searches/run/drafts/x.pdf", True), ("notes/lit/pdfs/.x.pdf", True), ("notes/lit/pdfs/x.docx", True),
    ("notes/lit/pdfs/x.pdf", False), ("paper/notes/lit/pdfs/x.pdf", False),
    ("notes/lit/searches/run/inbox/x.pdf", False), ("notes/lit/searches/run/pdfs/W0001.pdf", False),
    ("notes/lit/searches/run/pdfs/rejected/x.pdf", False)])
def test_a_project_s_own_places(tmp_path, path, own):
    p, plain = project(tmp_path / "work"), folder(tmp_path / "plain")
    for top in (p, plain):
        a_run(top / "notes" / "lit" / "searches" / "run")
    write(plain / "lit.toml", 'collection = "in"\n')
    assert lit_places.own_place(p / path) is own and lit_places.own_place(plain / path) is own
    assert not lit_places.own_place(tmp_path / "downloads" / "x.pdf")


# -- the marks of the runs near a file ---------------------------------------------------------------------------------

def test_the_runs_near_a_folder(tmp_path):
    p = tmp_path / "proj"
    one, two = (a_run(p / "notes" / "lit" / "searches" / n) for n in ("one", "two"))
    aside, apart = (a_run(tmp_path / "runs" / n) for n in ("aside", "apart"))
    folder(p / "notes" / "lit" / "searches" / "not-a-run")
    assert lit_places.runs_near(folder(one / "pdfs")) == lit_places.runs_near(p / "drafts") == [one, two]
    assert lit_places.runs_near(aside) == [apart, aside] and lit_places.runs_near(tmp_path / "downloads") == []


def test_the_marks_on_the_lines(tmp_path):
    one, two = (a_run(tmp_path / "notes" / "lit" / "searches" / n) for n in ("one", "two"))
    lines = [{"sha256": "a", "stays": "why"}, {"sha256": "b", "own": True}, {"sha256": "c", "note": "it stays"},
             {"sha256": "d", "own": False}, {"stays": "why"}, ["stays"], {"sha256": "a"}]
    (one / "calls.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines) + '{"sha256": "e", "stays": "w')
    assert lit_places.marked([two], "stays") == {"a"} and lit_places.marked([tmp_path, two], "own") == {"b"}


def test_the_kit_s_record_marks_files_too(tmp_path):
    """It is in the git folder, which worktrees share, and is found whether git answers or not; before the project had
    git it was in the library's sources/."""
    p, tree = project(tmp_path / "work"), tmp_path / "tree"
    git(p, "worktree", "add", "-q", "-b", "side", str(tree))
    write(p / ".git" / "research-kit" / "sources.jsonl",
          json.dumps({"sha256": "a", "file": "sources/x.pdf", "stays": "why"}) + "\n" + '{"sha256": "b", "stays": "w')
    write(p / "notes" / "lit" / "sources" / ".record.jsonl", json.dumps({"sha256": "c", "stays": "why"}) + "\n")
    inner = project(p, "inner")
    for folder in (p, p / "notes" / "lit" / "sources", inner):
        assert lit_places.marked([folder], "stays") == {"a", "c"} and lit_places.marked([folder], "own") == set()
    assert lit_places.marked([tree / "drafts"], "stays") == {"a"}
    assert lit_places.marked([tmp_path / "downloads"], "stays") == set()
    kept = tmp_path / "git-folder"                                       # a separate git folder
    (p / ".git").rename(kept)
    (p / ".git").write_text(f"gitdir: {kept}\n")
    assert lit_places.marked([p], "stays") == {"a", "c"}
    (p / ".git").write_text("gitdir: /nowhere\n")
    assert lit_places.marked([p], "stays") == {"c"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_record_of_the_kit_s_that_can_t_be_read(tmp_path):
    p = project(tmp_path / "work")
    record = write(p / ".git" / "research-kit" / "sources.jsonl", json.dumps({"sha256": "a", "stays": "why"}) + "\n")
    record.chmod(0)
    with pytest.raises(LitError, match="sources.jsonl can't be opened, so lit can't tell"):
        lit_places.marked([p], "stays")


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every folder")
def test_a_folder_beside_a_run_that_can_t_be_opened(tmp_path, monkeypatch):
    """Another user's is no run of this one's; in this user's own, a line could say that a file has to stay out."""
    one, shut = (a_run(tmp_path / "runs" / n) for n in ("one", "shut"))
    shut.chmod(0)
    try:
        with pytest.raises(LitError, match="shut can't be opened, so lit can't tell"):
            lit_places.runs_near(one)
        monkeypatch.setattr(lit_places.os, "geteuid", lambda: shut.stat().st_uid + 1)
        assert lit_places.runs_near(one) == [one]
    finally:
        shut.chmod(0o755)
    log = one / "calls.jsonl"
    log.write_text(json.dumps({"sha256": "a", "stays": "why"}) + "\n")
    log.chmod(0)
    with pytest.raises(LitError, match="calls.jsonl can't be opened, so lit can't tell"):
        lit_places.marked([one], "stays")
