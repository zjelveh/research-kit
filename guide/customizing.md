# Customizing

This page covers how to replace the kit's defaults with your own, where new projects go, how to run the `kit` and `lit` commands, and where both plugins keep their files. Back to the [front page](../README.md).

## Changing the defaults

The rules and the writing voice the kit ships are defaults. The writing voice is an example of what a voice file holds, meant to be replaced with your own. You can replace any default.

- Each default below is a file in the kit's `plugins/kit/defaults/` folder.
- `kit customize <item>` copies the file into your personal folder, `~/.config/research-kit/`. Edit the copy there.
- Your copy then replaces the default. The two are not merged, except `table-style`, which is read entry by entry.
- `kit which <item>` prints the file in effect, and `kit where` prints the personal folder.

| Item | What it sets | Command |
|---|---|---|
| `rules` | The rules loaded at every session start in a kit project (at most 1,536 bytes) | `kit customize rules` |
| `writing-voice` | An example voice for prose and slide text, with its pre-send checks, to replace with your own | `kit customize writing-voice` |
| `writing-patterns` | How paragraphs and sections are built: results in words against the baseline, a synthesis after a series, the usual section sequence | `kit customize writing-patterns` |
| `slides-style` | The slide conventions on top of the kit's fixed slide rules | `kit customize slides-style` |
| `figure-style` | The colour, label and size conventions for figures | `kit customize figure-style` |
| `referee-checklist` | The questions the referee read asks of a draft, for empirical social science | `kit customize referee-checklist` |
| `table-style` | The table settings `add-tables` gives a new paper, such as the star rule, decimals, brackets and units on intervals; read entry by entry, so your copy may keep only what it changes | `kit customize table-style` |
| `idiom <id>` | One idiom in the figures catalogue; a new id adds an idiom of your own | `kit customize idiom <id>` |
| `venue <name>` | Rules for a target journal. The kit ships `undecided`; set a project's venue in its `.claude/research.yml` | `kit customize venue <name>` |

## Where new projects go

Put `projects_root: /path/to/projects` in `~/.config/research-kit/config.yml`. Without it, `/kit:new-project` asks.

## Running the commands

- Inside Claude Code, ask Claude to run the `kit` commands in the README and these guide pages.
- In a terminal, after `kit setup`, the kit's launcher is `~/.local/share/research-kit/plugin/bin/kit`.
- lit's launcher in a terminal is `~/.local/share/lit/plugin/bin/lit`. This fixed path is set by `lit setup` and by lit's session-start hook.

## Folders and environment variables

An `XDG_` variable moves a folder; the plugin's own variable sets it directly.

| Folder | Default | Moved by | Set directly by |
|---|---|---|---|
| kit's personal folder | `~/.config/research-kit` | `XDG_CONFIG_HOME` | `KIT_PERSONAL_DIR` |
| kit's data folder | `~/.local/share/research-kit` | `XDG_DATA_HOME` | `KIT_DATA_DIR` |
| lit's settings | `~/.config/lit` | `XDG_CONFIG_HOME` | `LIT_CONFIG_DIR` |
| lit's data | `~/.local/share/lit` | `XDG_DATA_HOME` | `LIT_DATA_DIR` |
| lit's cache | `~/.cache/lit` | `XDG_CACHE_HOME` | `LIT_CACHE_DIR` |
| lit's state | `~/.local/state/lit` | `XDG_STATE_HOME` | `LIT_STATE_DIR` |

## Lessons in your personal folder

`/kit:learn` edits these personal files for you. If the personal folder is a git repository, `/kit:learn` commits each change.

A lesson about how Claude works with you in every project, kit or not, goes in Claude Code's own `~/.claude/CLAUDE.md` instead (under `CLAUDE_CONFIG_DIR` when that is set). Claude Code loads that file in every session; the kit's rules load only in kit projects. `/kit:learn` keeps a lesson in one of the two, and it doesn't commit that file.
