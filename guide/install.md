# Install in full

This page lists what the kit and lit need, how to set up lit, how to change a project after it is made, how to update and how to uninstall. Back to the [front page](../README.md).

## Prerequisites

| Program | Needed for |
|---|---|
| Claude Code, git and [uv](https://docs.astral.sh/uv/) | Everything |
| Python 3.11 or later as `python3`, or set `LIT_PYTHON` to one | lit |
| R, with renv in your user library (`install.packages("renv")`) | R projects |
| TeX with `latexmk` | Building the paper and the talks |
| An Overleaf project with Git access (Overleaf menu, Git) | The paper |
| Optional: the [Codex CLI](https://github.com/openai/codex), signed in | `/kit:review` |
| Optional: Chrome or Chromium | Testing a page that `/kit:explainer` made |
| Optional: poppler (`pdftotext`, `pdftoppm`, `pdfinfo`): `apt install poppler-utils`, or `brew install poppler` | lit's retrieval (`/lit:retrieve`) and full-text screening (`/lit:screen`); the kit's check that a stored PDF is the reference |
| Optional: [bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`), Linux only: `apt install bubblewrap` | Checking a cleanup of old code (`kit cleanup.py rerun`) |
| Optional: a free [OpenAlex API key](https://help.openalex.org/api/authentication/), set as `OPENALEX_API_KEY` in your shell | The reference lookup on a long bibliography, and lit's searches |

Without an OpenAlex key, OpenAlex gives a small daily budget shared by everyone on your network. The lookup stops when the budget runs out.

The kit is tested on Linux, where it needs glibc 2.28 or later. Windows is not supported.

## Install

The three install commands are on the [front page](../README.md#install-and-quick-start). They add the marketplace, then install `kit@research-kit` and `lit@research-kit`.

- The `/kit:` skills are available in every project.
- The kit's two hooks, at session start and after a web fetch, run only in kit projects (folders with `.claude/research.yml`). Everywhere else they are silent.
- lit's skills are available where lit is enabled. The kit's project template enables lit.
- The kit's reference lookup needs lit installed. lit need not be enabled for the lookup.

## The first project

In Claude Code, run `/kit:new-project <name>`.

1. The first time, it runs `kit setup`, which creates a small Python environment, with the two code formatters, in `~/.local/share/research-kit`. This step needs uv.
2. It asks which languages the paper uses and which folder the project goes in. To skip the folder question, set `projects_root` (see [Where new projects go](customizing.md#where-new-projects-go)).
3. It creates the project and walks you through attaching the Overleaf clone.

## lit's settings

`/lit:search` runs `lit setup` the first time. `lit setup` writes lit's settings template to `~/.config/lit/settings.toml`.

| Setting | What it holds |
|---|---|
| `contact_email` | An address for OpenAlex and Crossref. Fill it in only if you want it sent to them. |
| `library_proxy` | Your library's proxy prefix for DOI links, for `/lit:retrieve`'s library list |
| `library_search` | A catalogue search URL with `{query}`, for books and chapters on the same list |
| `collection` | The folder of lit's collection (see `/lit:collection`); none when the line is left out |

lit never downloads through `library_proxy` or `library_search`.

## Changing a project later

Run these in the project, with `kit` as in [Running the commands](customizing.md#running-the-commands).

| Command | What it does |
|---|---|
| `kit scaffold.py add-language r\|python` | Adds a language to the project. For a language the project already lists, it sets up the missing environment files. |
| `kit scaffold.py add-package r\|python` | Gives the project its own R or Python package, under `pkg/` |
| `kit scaffold.py add-tables r\|python` | Adds the [table files](numbers-tables-figures.md#the-table-files) and their settings |
| `kit scaffold.py add-numbers` | Lets a project made before kit 0.9 rebuild its numbers without the kit |
| `kit scaffold.py install-hooks` | Reinstalls the commit hooks after the project folder moves, or when session start says a repo's merge hook is missing or out of date. It keeps the code gate off in a project without the kit's `analysis/params.yml`. |
| `kit scaffold.py add-params` | Adds the parameter files and the code gate to an older project (see [Projects made before these files](code-and-parameters.md#projects-made-before-these-files)) |
| `kit scaffold.py add-loader analysis/R` | Writes the loader for an R library folder (see [The library](code-and-parameters.md#the-library)) |
| `kit scaffold.py add-format` | Turns on the [layout check](code-and-parameters.md#layout): writes and commits `air.toml` for R and `ruff.toml` for Python |

## Updating

```
claude plugin marketplace update research-kit
claude plugin update kit@research-kit
claude plugin update lit@research-kit
```

After an update:

- An update that adds a package to the kit's environment, as 0.22.0 adds the formatters, needs `kit setup` once. It needs uv and the network.
- A project made before the parameter files gets them, and the code gate, with `kit scaffold.py add-params`. Running it again refreshes the kit's readers. See [Code and parameters](code-and-parameters.md).
- A paper attached before 0.5.0 needs nothing for the table check. Its first paper commit sets the table baseline from the last commit's count.

## Uninstall

```
claude plugin uninstall kit@research-kit
claude plugin uninstall lit@research-kit
claude plugin marketplace remove research-kit
rm -rf ~/.local/share/research-kit
rm -rf ~/.local/share/lit ~/.cache/lit ~/.local/state/lit
```

- Your personal folder, `~/.config/research-kit`, is left alone.
- lit's settings, `~/.config/lit`, are left alone too.
- Kit projects keep working as plain git repositories, except for their commit hooks. Remove `.git/hooks/pre-commit` in the project and in its `paper/` clone.
- The parameter files and their readers are ordinary project files and keep working.
