"""Which projects are in the collection (collection spec §2.6): a project declares itself in lit.toml, committed with
it, so a clone and a worktree carry the same answer; no declaration means out; the name is computed inside git (a
worktree and a subfolder take the repository's name), given with --project outside git, and refused inside it; what
can't be computed is out. lit never writes a lit.toml: every test checks that none appeared that it didn't write."""
import subprocess

import pytest

import lit_project
from build_fixture import git, write
from collection_kit import coll, project, roots  # noqa: F401 - coll is a fixture
from lit_paths import LitError


def tomls(tmp_path) -> list:
    return sorted(tmp_path.rglob("lit.toml"))


def test_in_out_and_undeclared(tmp_path, coll):
    ps = {d: project(tmp_path, n, d) for n, d in (("proj-a", "in"), ("proj-b", "out"), ("proj-c", None))}
    before = tomls(tmp_path)
    for declared, p in ps.items():
        got = lit_project.project_of(p / "README.md")
        assert got.declared == declared and got.name == p.name and got.roots == roots(p) and got.git
        assert got.where == p and got.root == p and got.why == ""
        assert got.in_ is (declared == "in")
        assert got.ident == {"name": p.name, "roots": list(roots(p))}
    assert tomls(tmp_path) == before


def test_a_clone_and_a_worktree_carry_the_declaration(tmp_path, coll):
    a = project(tmp_path, "proj-a", "in")
    copy = tmp_path / "elsewhere" / "copy"
    copy.parent.mkdir()
    subprocess.run(["git", "clone", "-q", str(a), str(copy)], check=True, capture_output=True)
    git(a, "worktree", "add", "-q", str(tmp_path / "wt"))
    before = tomls(tmp_path)
    got = lit_project.project_of(copy)
    assert (got.name, got.declared, got.roots, got.root) == ("copy", "in", roots(a), copy)
    got = lit_project.project_of(tmp_path / "wt" / "README.md")
    assert (got.name, got.declared, got.roots, got.root) == ("proj-a", "in", roots(a), tmp_path / "wt")
    assert got.in_ and tomls(tmp_path) == before


def test_a_subfolder_takes_the_repository_s_name(tmp_path, coll):
    a = project(tmp_path, "proj-a", "in")
    (a / "analysis" / "notes").mkdir(parents=True)
    before = tomls(tmp_path)
    path = a / "analysis" / "notes" / "x.pdf"
    got = lit_project.project_of(path)
    assert got.name == "proj-a" and got.declared == "in" and got.root == a
    assert got.rel(path) == "analysis/notes/x.pdf"
    assert tomls(tmp_path) == before


def test_out_when_the_project_can_t_be_computed(tmp_path, coll):
    a = project(tmp_path, "proj-a", "in")
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(a), str(bare)], check=True, capture_output=True)
    git(bare, "worktree", "add", "-q", str(tmp_path / "bare-wt"))
    sep = tmp_path / "sep"
    sep.mkdir()
    write(sep / "lit.toml", 'collection = "in"\n')
    subprocess.run(["git", "init", "-q", "--separate-git-dir", str(tmp_path / "sep-git"), str(sep)], check=True,
                   capture_output=True)
    temp = project(tmp_path / "shm", "proj-t", "in")                  # coll's lit_paths.TEMPORARY
    plain = tmp_path / "plain"
    plain.mkdir()
    before = tomls(tmp_path)
    cases = {bare / "objects": "bare repository", tmp_path / "bare-wt": "kept apart from the checkout",
             sep: "kept apart from the checkout", temp: "temporary folder",
             plain: "outside git, and no --project gives its name", a / ".git" / "objects": "inside a git folder"}
    for path, why in cases.items():
        got = lit_project.project_of(path)
        assert got.name is None and not got.in_ and why in got.why, (path, got)
    assert tomls(tmp_path) == before


def test_outside_git_the_name_is_given_and_lit_toml_found_above(tmp_path, coll):
    plain = tmp_path / "plain"
    papers = plain / "papers"
    papers.mkdir(parents=True)
    got = lit_project.project_of(papers / "a.pdf", "proj-d")
    assert got.declared is None and got.where == papers and not got.in_ and got.name == "proj-d" and not got.git
    write(plain / "lit.toml", 'collection = "in"\n')
    before = tomls(tmp_path)
    got = lit_project.project_of(papers / "a.pdf", "proj-d")
    assert got.in_ and got.root == plain and got.where == plain and got.roots == () and not got.git
    assert got.rel(papers / "a.pdf") == "papers/a.pdf" and got.ident == {"name": "proj-d", "roots": []}
    assert tomls(tmp_path) == before


def test_a_name_is_refused_inside_git(tmp_path, coll):
    a = project(tmp_path, "proj-a", "in")
    before = tomls(tmp_path)
    with pytest.raises(LitError, match="--project is for a folder outside git"):
        lit_project.project_of(a / "x", "other")
    assert tomls(tmp_path) == before


def test_a_bad_lit_toml_names_itself(tmp_path, coll):
    a = project(tmp_path, "proj-a", None)
    write(a / "lit.toml", 'collection = "maybe"\n')
    before = tomls(tmp_path)
    with pytest.raises(LitError, match='lit.toml: collection: "in" or "out"'):
        lit_project.project_of(a)
    write(a / "lit.toml", 'colour = "red"\n')
    with pytest.raises(LitError, match="colour: not a setting of lit.toml"):
        lit_project.project_of(a)
    write(a / "lit.toml", 'collection = "in\n')
    with pytest.raises(LitError, match="lit.toml"):
        lit_project.project_of(a)
    assert tomls(tmp_path) == before


def test_git_s_variables_don_t_move_it(tmp_path, coll, monkeypatch):
    a = project(tmp_path, "proj-a", "in")
    b = project(tmp_path, "proj-b", "out")
    before, want = tomls(tmp_path), roots(a)
    monkeypatch.setenv("GIT_DIR", str(b / ".git"))
    got = lit_project.project_of(a / "README.md")
    assert got.name == "proj-a" and got.declared == "in" and got.roots == want
    assert tomls(tmp_path) == before


def test_the_line_to_add(tmp_path, coll):
    c = project(tmp_path, "proj-c", None)
    before = tomls(tmp_path)
    assert lit_project.line(lit_project.project_of(c)) == (
        f'add the line collection = "in" to {c}/lit.toml, and commit it, in that project\'s own session with the '
        "user's OK")
    assert tomls(tmp_path) == before


def test_projects_are_cached_per_folder(tmp_path, coll, monkeypatch):
    a = project(tmp_path, "proj-a", "in")
    calls = []
    real = lit_project.project_of
    monkeypatch.setattr(lit_project, "project_of", lambda path, name=None: calls.append(path) or real(path, name))
    cache = lit_project.Projects()
    assert cache.of(a / "x.pdf").name == cache.of(a / "y.pdf").name == "proj-a"
    assert len(calls) == 1


# -- review fixes S1, S2, S12, S16 (2026-12-21) ------------------------------------------------------------------------

def _view():
    import lit_collection
    import lit_collection_db
    with lit_collection_db.open_db(lit_collection.open_collection()) as db:
        return db.view


def _marks(folder) -> list:
    from collection_kit import events
    return [e for e in events(folder) if e["kind"] in ("project-out", "project-in")]


def test_two_projects_of_one_name_don_t_hide_each_other(tmp_path, coll):
    """S1: two repositories both named proj-p, with different root commits: one going out hides only itself, and the
    other writes no project-in (before, they undid each other on every command)."""
    from collection_kit import lit, run_in
    from build_fixture import init_repo
    a = project(tmp_path / "w1", "proj-p", "in")
    b = tmp_path / "w2" / "proj-p"
    write(b / "lit.toml", 'collection = "in"\n')
    write(b / "README.md", "Another invented project.\n")
    init_repo(b)
    assert roots(a) != roots(b)
    ra, rb = run_in(a), run_in(b)
    (b / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    git(b, "commit", "-qam", "out")
    assert lit("merge", rb) == 0
    assert [e["kind"] for e in _marks(coll)] == ["project-out"]
    shown = {tuple(s.project["roots"]) for s in _view().sightings}
    assert shown == {roots(a)}
    for _ in range(2):
        assert lit("merge", ra) == 0 and lit("merge", rb) == 0
    assert [e["kind"] for e in _marks(coll)] == ["project-out"]
    assert {tuple(s.project["roots"]) for s in _view().sightings} == {roots(a)}


def test_a_clone_s_project_out_is_not_undone_by_the_original(tmp_path, coll, capsys, monkeypatch):
    """S1: a clone under another folder name shares the root commits; its project-out hides the original too, the
    original's commands write no project-in (only the clone's own can undo it), and status names what hides it."""
    from collection_kit import lit, run_in
    a = project(tmp_path, "proj-a", "in")
    ra = run_in(a)
    copy = tmp_path / "elsewhere" / "copy"
    copy.parent.mkdir()
    subprocess.run(["git", "clone", "-q", str(a), str(copy)], check=True, capture_output=True)
    rc = run_in(copy)
    (copy / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    git(copy, "commit", "-qam", "out")
    assert lit("merge", rc) == 0
    assert [(e["kind"], e["project"]["name"]) for e in _marks(coll)] == [("project-out", "copy")]
    assert not _view().sightings
    assert lit("merge", ra) == 0
    assert [e["kind"] for e in _marks(coll)] == ["project-out"]
    assert not _view().sightings
    capsys.readouterr()
    assert lit("collection", "status") == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("projects: "))
    assert line.endswith("; hidden by another project's project-out (a shared root commit): proj-a (by copy)")
    (copy / "lit.toml").write_text('collection = "in"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_COMMITTER_DATE", LATER)            # committed after the project-out (lit_project.declared_since)
    git(copy, "commit", "-qam", "in again")
    assert lit("merge", rc) == 0
    assert [(e["kind"], e["project"]["name"]) for e in _marks(coll)] == [("project-out", "copy"),
                                                                         ("project-in", "copy")]
    assert {s.project["name"] for s in _view().sightings} == {"proj-a", "copy"}


LATER = "2090-01-01 00:00:00 +0000"           # a commit time after any project-out a test writes


def test_a_checkout_made_before_the_project_went_out_writes_nothing(tmp_path, coll, capsys, monkeypatch):
    """S2, as the re-check changed it: project-out names the commit that declared the project out; a worktree on a
    branch made before it still says in, but its lit.toml was last committed before the project-out, so it writes
    nothing of the project (said once); a later commit of lit.toml saying in brings the project back."""
    from collection_kit import events, lit, run_in
    a = project(tmp_path / "w1", "proj-a", "in")
    ra = run_in(a)
    git(a, "add", "-A")
    git(a, "commit", "-qm", "run")
    wt = tmp_path / "wt"
    git(a, "worktree", "add", "-q", "-b", "old", str(wt))
    (a / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    git(a, "commit", "-qam", "out")
    out_at = git(a, "rev-parse", "HEAD").strip()
    (a / "README.md").write_text("Changed after it went out.\n", encoding="utf-8")
    git(a, "commit", "-qam", "later")
    assert lit("merge", ra) == 0
    [mark] = _marks(coll)
    assert mark["kind"] == "project-out" and mark["commit"] == out_at
    assert not _view().sightings
    n = len(events(coll))
    rw = wt / ra.relative_to(a)
    capsys.readouterr()
    assert lit("merge", rw) == 0
    said = [x for x in capsys.readouterr().err.splitlines() if "collection" in x]
    assert len(said) == 1 and "declared out on " in said[0] and "declared in here" in said[0]
    assert "commit a change to its lit.toml here" in said[0]
    assert len(events(coll)) == n and not _view().sightings
    assert lit("collection", "sync", rw) == 2
    assert "declared out on " in capsys.readouterr().out
    from build_fixture import write
    write(wt / "notes" / "paper.pdf", "%PDF-1.4 an invented file\n")
    assert lit("collection", "add", wt / "notes") == 0
    out = capsys.readouterr().out
    assert "proj-a (declared in here, but was declared out on " in out
    assert len(events(coll)) == n

    (a / "lit.toml").write_text('collection = "in"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_COMMITTER_DATE", LATER)
    git(a, "commit", "-qam", "in again")
    assert lit("merge", ra) == 0
    assert [e["kind"] for e in _marks(coll)] == ["project-out", "project-in"]
    assert _view().sightings


def test_the_commit_that_declared_a_project_out(tmp_path, coll):
    """S2: the latest commit that changed lit.toml's collection to out; HEAD when the out isn't committed."""
    a = project(tmp_path, "proj-a", "in")
    (a / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    git(a, "commit", "-qam", "out")
    first = git(a, "rev-parse", "HEAD").strip()
    (a / "lit.toml").write_text('collection = "out"  # still\n', encoding="utf-8")
    git(a, "commit", "-qam", "a comment")
    (a / "README.md").write_text("More.\n", encoding="utf-8")
    git(a, "commit", "-qam", "more")
    assert lit_project.out_commit(lit_project.project_of(a)) == first
    b = project(tmp_path, "proj-b", "in")
    (b / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    assert lit_project.out_commit(lit_project.project_of(b)) == git(b, "rev-parse", "HEAD").strip()
    assert lit_project.declared_since(lit_project.project_of(a)).isoformat() == \
        git(a, "log", "-1", "--format=%cI", "--", "lit.toml").strip()


def test_a_project_comes_back_in_after_its_out_commit_was_rewritten(tmp_path, coll, monkeypatch):
    """The re-check's case: the commit that declared a project out is amended (or rebased, or squashed) after the
    project-out names it; a later commit of lit.toml saying in still brings the project back on every computer."""
    from collection_kit import lit, run_in
    a = project(tmp_path / "w1", "proj-a", "in")
    ra = run_in(a)
    git(a, "add", "-A")
    git(a, "commit", "-qm", "run")
    (a / "lit.toml").write_text('collection = "out"\n', encoding="utf-8")
    git(a, "commit", "-qam", "out")
    assert lit("merge", ra) == 0
    named = _marks(coll)[-1]["commit"]
    git(a, "commit", "-q", "--amend", "-m", "out, reworded")                 # the named commit is gone from HEAD
    assert git(a, "rev-parse", "HEAD").strip() != named
    (a / "lit.toml").write_text('collection = "in"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_COMMITTER_DATE", LATER)
    git(a, "commit", "-qam", "in again")
    assert lit("merge", ra) == 0
    assert [e["kind"] for e in _marks(coll)] == ["project-out", "project-in"]
    assert _view().sightings


def test_a_folder_outside_git_and_a_repository_of_one_name(tmp_path, coll):
    """The re-check's blocker: a folder outside git (no root commits) named paper goes out and hides a repository
    named paper by name; the repository's project-in never undoes the folder's project-out, so the folder's papers stay
    hidden, and the two never alternate."""
    from lit_collection_papers import View, same_project
    folder, repo = {"name": "paper", "roots": []}, {"name": "paper", "roots": ["r1"]}
    assert not same_project(folder, repo) and not same_project(repo, folder)
    assert same_project({"name": "paper", "roots": []}, {"name": "paper", "roots": []})
    assert same_project({"name": "paper", "roots": ["r1"]}, {"name": "paper", "roots": ["r1", "r2"]})
    evs = [{"id": "c-1:1", "time": "2026-01-01T00:00:00.000+00:00", "host": "h", "kind": "project-out",
            "project": folder},
           {"id": "c-2:1", "time": "2026-01-02T00:00:00.000+00:00", "host": "h", "kind": "project-in", "project": repo}]
    v = View(evs)
    assert v.hidden(folder) and v.hidden(repo)          # the repository is hidden by name, as decided (S1)
    assert v.last_marked(repo)["kind"] == "project-in" and v.last_marked(folder)["kind"] == "project-out"
    assert v.hidden_by_others() == {} or "paper" in v.hidden_by_others()


def test_only_the_top_folder_s_lit_toml_counts(tmp_path, coll, capsys):
    """S16: inside git, a lit.toml in a subfolder is ignored, and `project` says so."""
    from collection_kit import lit
    a = project(tmp_path, "proj-a", "in")
    write(a / "analysis" / "lit.toml", 'collection = "out"\n')
    (a / "analysis" / "deeper").mkdir()
    c = project(tmp_path, "proj-c", None)
    write(c / "sub" / "lit.toml", 'collection = "in"\n')
    before = tomls(tmp_path)
    got = lit_project.project_of(a / "analysis" / "deeper" / "x.pdf")
    assert got.declared == "in" and got.where == a
    assert lit_project.project_of(c / "sub" / "x.pdf").declared is None
    assert lit_project.nested(a / "analysis" / "deeper") == [a / "analysis" / "lit.toml"]
    assert lit_project.nested(a) == [a / "analysis" / "lit.toml"]
    capsys.readouterr()
    assert lit("collection", "project", a) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{a}: proj-a, declared in",
        f"{a}: {a / 'analysis' / 'lit.toml'}: ignored: only the lit.toml at the checkout's top folder "
        f"({a / 'lit.toml'}) counts"]
    assert tomls(tmp_path) == before
