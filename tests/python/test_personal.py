import os
import shutil
from pathlib import Path

import pytest

import kitlib
from kitlib import DEFAULTS, PLUGIN_ROOT, KitError, in_effect, item_rel, personal_config, personal_dir


def personal():
    return Path(os.environ["KIT_PERSONAL_DIR"])


def test_plugin_root_is_the_folder_holding_scripts():
    assert (PLUGIN_ROOT / "scripts" / "kitlib.py").is_file() and DEFAULTS == PLUGIN_ROOT / "defaults"


def test_personal_dir_overrides(monkeypatch, tmp_path):
    assert personal_dir() == personal()
    monkeypatch.delenv("KIT_PERSONAL_DIR")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert personal_dir() == tmp_path / "xdg" / "research-kit"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert personal_dir() == Path.home() / ".config" / "research-kit"


def test_data_dir_overrides(monkeypatch, tmp_path):
    monkeypatch.delenv("KIT_DATA_DIR")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert kitlib.data_dir() == tmp_path / "xdg" / "research-kit"
    assert kitlib.stable_kit() == tmp_path / "xdg" / "research-kit" / "plugin" / "bin" / "kit"
    monkeypatch.delenv("XDG_DATA_HOME")
    assert kitlib.data_dir() == Path.home() / ".local" / "share" / "research-kit"


def test_default_in_effect_until_a_personal_file_exists():
    assert in_effect("rules") == (DEFAULTS / "rules.md", "default")
    (personal()).mkdir()
    (personal() / "rules.md").write_text("# mine\n")
    assert in_effect("rules") == (personal() / "rules.md", "personal")


def test_venues_resolve_by_name_and_a_personal_venue_can_be_new():
    assert in_effect("venue", "undecided") == (DEFAULTS / "venues" / "undecided.md", "default")
    with pytest.raises(KitError, match="no venues/my-journal.md"):
        in_effect("venue", "my-journal")
    (personal() / "venues").mkdir(parents=True)
    (personal() / "venues" / "my-journal.md").write_text("# my-journal\n")
    assert in_effect("venue", "my-journal")[1] == "personal"


@pytest.mark.parametrize("item,name", [("voice", None), ("rules", "x"), ("venue", None), ("venue", "../x"),
                                       ("venue", "My-Journal")])
def test_bad_items(item, name):
    with pytest.raises(KitError):
        item_rel(item, name)


def test_personal_config():
    assert personal_config() == {}
    personal().mkdir()
    (personal() / "config.yml").write_text("projects_root: /somewhere\n")
    assert personal_config() == {"projects_root": "/somewhere"}
    (personal() / "config.yml").write_text("projects_root: /x\ncolour: blue\n")
    with pytest.raises(KitError, match="unknown keys"):
        personal_config()


def test_link_stable_is_atomic_and_refuses_a_real_folder(tmp_path):
    link = kitlib.data_dir() / "plugin"
    link.unlink()
    link.symlink_to(tmp_path)                           # points elsewhere
    kitlib.link_stable()
    assert link.resolve() == PLUGIN_ROOT.resolve()
    kitlib.link_stable()                                # idempotent
    link.unlink()
    link.mkdir()
    with pytest.raises(KitError, match="not a symlink"):
        kitlib.link_stable()
    link.rmdir()
    link.symlink_to(PLUGIN_ROOT)                        # leave the fixture's state


def plugin_copy(root):
    """A working copy of the plugin: a folder with bin/kit."""
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "kit").write_text("#!/bin/sh\n")
    return root


def git_file(folder, gitdir):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".git").write_text(f"gitdir: {gitdir}\n")


def worktree_plugin(tmp_path):
    """A plugin inside a git linked worktree: its .git file names <main>/.git/worktrees/wt."""
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    git_file(tmp_path / "wt", main / ".git" / "worktrees" / "wt")
    return plugin_copy(tmp_path / "wt" / "plugins" / "kit")


def no_git_above(path):
    return not any(os.path.lexists(p / ".git") for p in path.parents)


def test_a_linked_worktree_is_told_by_its_git_file(tmp_path):
    assert kitlib.in_linked_worktree(worktree_plugin(tmp_path))
    (tmp_path / "repo" / ".git").mkdir(parents=True)                            # a main checkout
    assert not kitlib.in_linked_worktree(plugin_copy(tmp_path / "repo" / "plugins" / "kit"))
    git_file(tmp_path / "rel", "../main/.git/worktrees/wt")                     # relative, to the .git's folder
    assert kitlib.in_linked_worktree(plugin_copy(tmp_path / "rel" / "plugins" / "kit"))
    git_file(tmp_path / "super" / "sub", "../.git/modules/sub")                 # a submodule
    assert not kitlib.in_linked_worktree(plugin_copy(tmp_path / "super" / "sub" / "plugins" / "kit"))
    (tmp_path / "odd").mkdir()
    (tmp_path / "odd" / ".git").write_text("not a gitdir line\n")
    assert not kitlib.in_linked_worktree(tmp_path / "odd")
    (tmp_path / "wt" / "nested" / ".git").mkdir(parents=True)                   # the first .git above wins
    assert not kitlib.in_linked_worktree(tmp_path / "wt" / "nested")
    if no_git_above(tmp_path):
        assert not kitlib.in_linked_worktree(plugin_copy(tmp_path / "loose"))


@pytest.mark.parametrize("line,worktree", [("gitdir: {m}/.git/worktrees/wt\r\n", True), (" gitdir: {m}/.git/worktrees/wt\n", False),
                                           ("gitdir: {m}/.git/worktrees\r\n", False), ("gitdir:\t{m}/.git/worktrees/wt", True),
                                           ("gitdir: \n", False)])
def test_a_git_files_line_is_read_as_the_lit_hook_reads_it(tmp_path, line, worktree):
    root = tmp_path / ("worktrees" if line == "gitdir: \n" else "plain")  # an empty gitdir joins to the .git's folder
    plugin = worktree_plugin(root)
    (root / "wt" / ".git").write_bytes(line.format(m=root / "main").encode())
    assert kitlib.in_linked_worktree(plugin) is worktree


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_git_file_that_cant_be_read_is_not_a_worktree(tmp_path):
    plugin = worktree_plugin(tmp_path)
    (tmp_path / "wt" / ".git").chmod(0)
    try:
        assert not kitlib.in_linked_worktree(plugin)
    finally:
        (tmp_path / "wt" / ".git").chmod(0o644)


def test_a_worktree_plugin_leaves_a_link_to_a_working_copy_alone(tmp_path):
    link = kitlib.data_dir() / "plugin"
    plugin = worktree_plugin(tmp_path)
    other = plugin_copy(tmp_path / "installed")
    link.unlink()
    link.symlink_to(other)
    assert kitlib.link_stable(plugin) == other
    assert Path(os.readlink(link)) == other
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


def test_a_kept_link_is_told_by_the_folder_it_leads_to_and_one_to_this_copy_is_no_kept_link(tmp_path):
    link = kitlib.data_dir() / "plugin"
    plugin = worktree_plugin(tmp_path)
    other = plugin_copy(tmp_path / "installed")
    link.unlink()
    link.symlink_to(os.path.relpath(other, link.parent))                    # relative to the link's folder
    assert kitlib.link_stable(plugin) == other.resolve()
    (tmp_path / "alias").symlink_to(tmp_path / "wt")                        # this copy, by another name
    link.unlink()
    link.symlink_to(tmp_path / "alias" / "plugins" / "kit")
    assert kitlib.link_stable(plugin) is None
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


@pytest.mark.parametrize("before", ["none", "dangling", "no launcher"])
def test_a_worktree_plugin_repairs_a_link_that_leads_to_no_working_copy(tmp_path, before):
    link = kitlib.data_dir() / "plugin"
    plugin = worktree_plugin(tmp_path)
    link.unlink()
    if before == "dangling":
        link.symlink_to(tmp_path / "removed-worktree")
    elif before == "no launcher":
        (tmp_path / "empty").mkdir()
        link.symlink_to(tmp_path / "empty")
    assert kitlib.link_stable(plugin) is None
    assert Path(os.readlink(link)) == plugin
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


def test_a_main_checkout_or_a_submodule_still_repoints(tmp_path):
    link = kitlib.data_dir() / "plugin"
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    git_file(tmp_path / "super" / "sub", tmp_path / "super" / ".git" / "modules" / "sub")
    for plugin in (plugin_copy(tmp_path / "repo" / "plugins" / "kit"),
                   plugin_copy(tmp_path / "super" / "sub" / "plugins" / "kit")):
        assert link.resolve() != plugin.resolve() and (link / "bin" / "kit").is_file()
        assert kitlib.link_stable(plugin) is None
        assert Path(os.readlink(link)) == plugin
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


def test_a_worktree_plugin_still_refuses_a_real_folder(tmp_path):
    link = kitlib.data_dir() / "plugin"
    link.unlink()
    plugin_copy(link)
    with pytest.raises(KitError, match="not a symlink"):
        kitlib.link_stable(worktree_plugin(tmp_path))
    shutil.rmtree(link)
    link.symlink_to(PLUGIN_ROOT)


def test_default_rules_within_cap_and_without_personal_lines():
    text = (DEFAULTS / "rules.md").read_text()
    assert len(text.encode()) <= kitlib.load_limits()["rules_cap_bytes"]
    assert "/kit:review" in text and "Codex CLI is installed" in text
    assert "standing request" not in text and "Ask for everything pending" not in text


def test_a_relative_kit_folder_is_an_error_and_a_relative_xdg_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("KIT_PERSONAL_DIR", "rel")
    with pytest.raises(KitError, match="absolute"):
        personal_dir()
    monkeypatch.setenv("KIT_DATA_DIR", "rel")
    with pytest.raises(KitError, match="absolute"):
        kitlib.data_dir()
    monkeypatch.delenv("KIT_PERSONAL_DIR")
    monkeypatch.setenv("XDG_CONFIG_HOME", "relxdg")
    assert personal_dir() == Path.home() / ".config" / "research-kit"


@pytest.mark.parametrize("text", ["", "# projects_root: /x\n"])
def test_an_empty_personal_config_sets_nothing(text):
    personal().mkdir()
    (personal() / "config.yml").write_text(text)
    assert personal_config() == {}


def test_odd_keys_in_the_personal_config_are_reported_not_a_crash():
    personal().mkdir()
    (personal() / "config.yml").write_text("1: a\nfoo: b\n")
    with pytest.raises(KitError, match="unknown keys"):
        personal_config()


def test_a_failed_relink_leaves_no_temporary_link(monkeypatch, tmp_path):
    link = kitlib.data_dir() / "plugin"
    link.unlink()
    link.symlink_to(tmp_path)

    def boom(*a):
        raise OSError("disk full")
    monkeypatch.setattr(kitlib.os, "replace", boom)
    with pytest.raises(OSError):
        kitlib.link_stable()
    assert [p.name for p in link.parent.iterdir()] == ["plugin"]
    monkeypatch.undo()
    link.unlink()
    link.symlink_to(PLUGIN_ROOT)


def test_figure_style_and_idioms_are_items():
    assert item_rel("figure-style") == Path("figure-style.md")
    assert item_rel("idiom", "dot-plot") == Path("idioms") / "dot-plot.md"
    with pytest.raises(KitError, match="idiom name"):
        item_rel("idiom", "Bad Name")
    assert in_effect("figure-style") == (DEFAULTS / "figure-style.md", "default")


def test_writing_patterns_is_an_item():
    assert item_rel("writing-patterns") == Path("writing-patterns.md")
    assert in_effect("writing-patterns") == (DEFAULTS / "writing-patterns.md", "default")


def test_table_style_is_an_item_read_entry_by_entry():
    import tables_add
    assert item_rel("table-style") == Path("table-style.yml")
    assert in_effect("table-style") == (DEFAULTS / "table-style.yml", "default")
    merged = tables_add.style_in_effect()
    assert "table_star_thresholds" not in merged and merged["table_decimals"][0] == "3"
    mine = personal_dir() / "table-style.yml"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text("# Mine.\ntable_decimals: 2\n")
    assert in_effect("table-style") == (mine, "personal")
    merged = tables_add.style_in_effect()
    assert merged["table_decimals"] == ("2", ["# Mine."]) and merged["table_missing"][0] == "'---'"


def test_referee_checklist_is_an_item():
    assert item_rel("referee-checklist") == Path("referee-checklist.md")
    assert in_effect("referee-checklist") == (DEFAULTS / "referee-checklist.md", "default")
