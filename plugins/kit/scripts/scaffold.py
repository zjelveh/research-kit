#!/usr/bin/env python3
"""Create a research-kit project (`new`), attach its Overleaf clone (`attach-paper`), add a language or package
(`add-language`, which also sets up the missing environment of a language research.yml already lists; `add-package`),
add the parameter files (`add-params`), an R loader (`add-loader`), the two table files (`add-tables`, in tables_add.py)
or the numbers emitter (`add-numbers`, in numbers_add.py), start a talk (`new-talk`), rewrite a project's git hooks
(`install-hooks`), and turn the formatting check on (`add-format`). Specs: kit design §5.7, §5.8; languages and
packages §3; code §6; table writer; code rules §4.

Where a project has turned the formatting check on for a language, every R or Python file these commands copy is laid
out by the project's settings before their commit (code_format.as_copied), so the copy passes the check."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitlib import (CONFIG_REL, LANGUAGES, PLUGIN_ROOT, KitError, find_project, git, load_config,  # noqa: E402
                    package_name_problem, paper_folders, personal_config, personal_dir, stable_kit)
from code_scan import library_folders  # noqa: E402
import code_format  # noqa: E402
import lint_numbers  # noqa: E402
import kit_params  # noqa: E402
import lint_tables  # noqa: E402

TEMPLATES = PLUGIN_ROOT / "templates"


def git_config(key: str) -> str:
    out = subprocess.run(["git", "config", "--get", key], capture_output=True, text=True).stdout.strip()
    if not out:
        raise KitError(f"git config {key} is not set; set it before scaffolding")
    return out


def render(text: str, values: dict[str, str]) -> str:
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    left = sorted(set(re.findall(r"\{\{[A-Z_]+\}\}", text)))
    if left:
        raise KitError(f"unrendered template placeholders: {left}")
    return text


def copy_tree(src: Path, dst: Path, values: dict[str, str], keep: bool = False, project: Path | None = None) -> None:
    """Copy a template folder, filling in values; with keep, a file that exists is left as it is. Given the project
    the folder is in, its R and Python files are laid out by the project's settings where the check is on."""
    for path in sorted(src.rglob("*")):
        out = dst / render(str(path.relative_to(src)), values)
        if path.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        if keep and out.exists():
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        text = render(path.read_text(encoding="utf-8"), values)
        if project is not None:
            text = code_format.as_copied(project, out.relative_to(project).as_posix(), text)
        out.write_text(text, encoding="utf-8")


def copy_code(src: Path, project: Path, rel: str) -> None:
    """Copy one of the kit's files into the project at rel, laid out by the project's settings where the formatting
    check is on, and byte for byte elsewhere."""
    (project / rel).write_bytes(code_format.as_copied(project, rel, src.read_bytes().decode("utf-8")).encode("utf-8"))


def require_formatters(project: Path, langs) -> None:
    """Refuse, before anything changes, when a copy in one of these languages needs a formatter the kit's environment
    can't run: where the project has turned the check on for it."""
    for lang in dict.fromkeys(langs):
        if lang is not None and code_format.has_settings(project, lang):
            code_format.need(lang)


def write_settings(project: Path, lang: str) -> str | None:
    """Write the formatter's settings for a language at the project's top folder, which turns the formatting check on
    for it, unless the project has settings of its own (code rules spec §4); the path written, or None."""
    if code_format.has_settings(project, lang):
        return None
    tool = code_format.TOOLS[lang]
    (project / tool.written).write_text(tool.text, encoding="utf-8")
    return tool.written


def hooks_dir(repo: Path) -> Path:
    """The repo's own hooks folder, <common git dir>/hooks, which its worktrees share. A repo with
    core.hooksPath set is refused: that folder may serve other repos, and the kit never writes there."""
    if git(repo, "config", "--get", "core.hooksPath", check=False).strip():
        raise KitError(f"{repo}: core.hooksPath is set; the kit installs its hook only in the repo's own "
                       "hooks folder, so unset it for this repo or add the hook by hand")
    common = Path(git(repo, "rev-parse", "--git-common-dir").strip())
    return (common if common.is_absolute() else Path(repo) / common).resolve() / "hooks"


MERGE_HOOK = "pre-merge-commit"
MERGE_TEMPLATES = {"slides": "pre-merge-commit", "paper": "pre-merge-commit-paper"}   # by gate: stop, or warn


def install_hook(repo: Path, project_dir: Path, gate: str, code_gate: bool = True) -> None:
    """The code repo's hook (gate slides) runs the code gate first, unless code_gate is False; the paper clone's
    runs the paper gate. A merge that commits on its own runs pre-merge-commit instead, so that hook runs
    pre-commit: in the code repo it stops the merge; in the paper clone (an Overleaf pull) it warns and lets the
    merge commit, as the next commit is blocked anyway. One the kit didn't write is left alone, with a note."""
    code_gate = (f'"{stable_kit()}" lint_code.py --project "{project_dir}" --precommit || exit $?\n'
                 if gate == "slides" and code_gate else "")
    text = render((TEMPLATES / "hooks" / "pre-commit").read_text(encoding="utf-8"),
                  {"KIT": str(stable_kit()), "PROJECT_DIR": str(project_dir), "GATE": gate, "CODE_GATE": code_gate})
    d = hooks_dir(repo)
    d.mkdir(parents=True, exist_ok=True)
    hook = d / "pre-commit"
    hook.write_text(text, encoding="utf-8")
    hook.chmod(0o755)
    merge = d / MERGE_HOOK
    if merge.exists() and "research-kit" not in merge.read_text(encoding="utf-8", errors="replace"):
        print(f"note: {merge} is not the kit's, so a merge that commits on its own skips the kit's checks; make it run "
              f"{hook} too")
        return
    merge.write_text((TEMPLATES / "hooks" / MERGE_TEMPLATES[gate]).read_text(encoding="utf-8"), encoding="utf-8")
    merge.chmod(0o755)


def set_group(root: Path, gid: int) -> None:
    for p in [root, *root.rglob("*")]:
        os.chown(p, -1, gid, follow_symlinks=False)
        if p.is_dir() and not p.is_symlink():
            p.chmod(p.stat().st_mode | stat.S_ISGID)


LANG_NAMES = {"r": "R", "python": "Python"}
# Paths each command creates. add-language/add-package refuse if any exists, and remove exactly
# these on failure (spec §3); for a language already listed, add-language creates only the missing ones.
LANG_PATHS = {"r": [".Rprofile", "renv", "renv.lock", "analysis/numbers/make_numbers.R",
                    "analysis/numbers/numbers_emit.R"],
              "python": ["pyproject.toml", "uv.lock", ".python-version", ".venv",
                         "analysis/numbers/make_numbers.py", "analysis/numbers/numbers_emit.py"]}
EMITTERS = {"r": "analysis/numbers/numbers_emit.R", "python": "analysis/numbers/numbers_emit.py"}
SCRIPTS_OF = {"r": "analysis/numbers/make_numbers.R", "python": "analysis/numbers/make_numbers.py"}
INPUT_CHECKS = {"r": "analysis/check_inputs.R", "python": "analysis/check_inputs.py"}
RUN_ALL = {"r": "analysis/run_all.R", "python": "analysis/run_all.py"}   # the starting run-all, by first language
NUMBERS_PARAM = "numbers_tex"
RENV_FILES = [".Rprofile", "renv", "renv.lock"]   # renv's setup: all of them or none
UNTRACKED_ENV = {".venv"}                           # git ignores it, so a fresh clone lacks it
# The parameter files and their readers (code spec §2, §6). A file the kit wrote says research-kit in its
# first lines; one that doesn't is the project's own, which the kit never overwrites.
PARAM_FILES = ["analysis/params.yml", "analysis/explore/params.yml"]
READERS = {"r": "analysis/params.R", "python": "analysis/params.py"}
EXPLORE_OUT = "analysis/explore/out/"


def kits_file(path: Path) -> bool:
    return "research-kit" in "".join(path.read_text(encoding="utf-8", errors="replace").splitlines(True)[:5])


def write_emitter(project: Path, lang: str) -> str | None:
    """Copy the kit's numbers emitter beside make_numbers unless the project has one (numbers without the kit
    spec §4); the path written, or None."""
    rel = EMITTERS[lang]
    if (project / rel).exists():
        return None
    (project / rel).parent.mkdir(parents=True, exist_ok=True)
    copy_code(Path(__file__).resolve().parent / Path(rel).name, project, rel)
    return rel


def add_numbers_param(project: Path) -> bool:
    """Give a kit-written analysis/params.yml the numbers_tex parameter, from research.yml, when it lacks one;
    True when written."""
    from numbers_add import param_text
    params = project / kit_params.PIPELINE
    if not params.is_file() or NUMBERS_PARAM in kit_params.load(project)[0] or kit_params.foreign(project):
        return False
    params.write_bytes(param_text(params.read_bytes().decode("utf-8"),
                                  load_config(project)["numbers_tex"]).encode("utf-8"))
    return True


def write_reader(project: Path, lang: str) -> str | None:
    """Write the language's parameter reader unless the project has one; the path written, or None."""
    rel = READERS[lang]
    if (project / rel).exists():
        if not kits_file(project / rel):
            print(f"note: kept your own {rel}; the kit's param() reader needs that name, so rename yours and run "
                  "scaffold.py add-params")
        return None
    (project / rel).parent.mkdir(parents=True, exist_ok=True)
    copy_code(TEMPLATES / "params" / Path(rel).name, project, rel)
    return rel


UNSTAGED = {".venv"}  # created but ignored by git
UV_ENV = {"UV_PYTHON_DOWNLOADS": "never", "UV_LINK_MODE": "copy"}
R_PKG_RULE = ('- After changing `pkg/r/`, run `renv::install("./pkg/r")` and `renv::snapshot()` '
              "before running analysis code.")
R_MISSING = (  # Run with --no-init-file, so .libPaths() is the user's library, not the project's.
    'own <- Sys.getenv("KIT_OWN_RPKG"); lib <- renv::paths$library(project = getwd()); '
    'cols <- c("Source", "Package"); d <- renv::dependencies(quiet = TRUE)[cols]; '
    'if (dir.exists("pkg/r")) d <- rbind(d, renv::dependencies("pkg/r", quiet = TRUE)[cols]); '
    'deps <- setdiff(unique(d$Package), c(own, "renv", rownames(installed.packages(priority = "base")))); '
    "have <- function(p) nzchar(system.file(package = p)) || dir.exists(file.path(lib, p)); "
    "missing <- deps[!vapply(deps, have, logical(1))]; "
    'if (length(missing)) { for (p in missing) cat(p, ": ", paste(unique(d$Source[d$Package == p]), '
    'collapse = ", "), "\\n", sep = ""); quit(status = 3) }')
R_SYNC = ('own <- Sys.getenv("KIT_OWN_RPKG"); '
          'if (nzchar(own)) { imp <- setdiff(unique(renv::dependencies("pkg/r", quiet = TRUE)$Package), '
          'c(own, "renv")); if (length(imp)) renv::hydrate(packages = imp, prompt = FALSE); '
          'renv::install("./pkg/r", prompt = FALSE) }; '
          "renv::hydrate(prompt = FALSE); renv::snapshot(prompt = FALSE); "
          "if (!isTRUE(renv::status()$synchronized)) { "
          'cat("KIT: renv::status() is not synchronized after hydrate and snapshot; '
          'a package could not be installed\\n"); quit(status = 4) }')


INSTALL_HINTS = {"uv": "install uv (https://docs.astral.sh/uv/getting-started/installation/)",
                 "Rscript": "install R (https://cran.r-project.org/)"}


def run(cmd: list[str], cwd: Path, extra_env: dict[str, str] | None = None) -> str:
    if shutil.which(cmd[0]) is None:
        raise KitError(f"{cmd[0]} is not on the PATH; {INSTALL_HINTS.get(cmd[0], 'install it')} and rerun")
    proc = subprocess.run(cmd, cwd=cwd, env=dict(os.environ, **(extra_env or {})),
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", (proc.stdout + proc.stderr).strip())
        raise KitError(f"{' '.join(cmd)} failed (exit {proc.returncode}) in {cwd}:\n{text}")
    return proc.stdout


def require_renv(project: Path) -> None:
    if shutil.which("Rscript") is None:
        raise KitError(f"Rscript is not on the PATH; {INSTALL_HINTS['Rscript']} and rerun")
    proc = subprocess.run(["Rscript", "--no-init-file", "-e",
                           'if (!requireNamespace("renv", quietly = TRUE)) quit(status = 3)'],
                          cwd=project, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if proc.returncode == 3:
        raise KitError("renv is not installed in your R library; install it once with "
                       "Rscript -e 'install.packages(\"renv\")' and rerun")
    if proc.returncode != 0:
        raise KitError(f"checking for renv failed:\n{(proc.stdout + proc.stderr).strip()}")


def require_renv_library_ignored(project: Path) -> None:
    if subprocess.run(["git", "-C", str(project), "check-ignore", "-q", "renv/library/x"]).returncode != 0:
        raise KitError("renv/library is not git-ignored (renv's renv/.gitignore missing?); "
                       "refusing to commit the library")


def r_init(project: Path) -> None:
    """renv::init(bare = TRUE): .Rprofile, renv/ (spec §4.2 step 1)."""
    require_renv(project)
    run(["Rscript", "--no-init-file", "-e", "renv::init(bare = TRUE)"], project)


def r_check_synced(project: Path) -> None:
    """Refuse to touch an R environment that is out of sync with renv.lock (spec §3)."""
    require_renv(project)
    proc = subprocess.run(["Rscript", "-e", "if (!isTRUE(renv::status()$synchronized)) quit(status = 4)"],
                          cwd=project, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if proc.returncode == 4:
        report = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", (proc.stdout + proc.stderr).strip())
        raise KitError("the R environment is out of sync with renv.lock (renv::status() below). Typical "
                       "fixes: renv::hydrate() or renv::install() for packages the code uses but the project "
                       "library lacks (including untracked scripts), then renv::snapshot(); or "
                       "renv::restore() to match renv.lock. Then rerun.\n" + report)
    if proc.returncode != 0:
        raise KitError(f"checking the R environment failed:\n{(proc.stdout + proc.stderr).strip()}")


def r_sync(project: Path, own: str | None) -> None:
    """Install the project's own R package (if any), hydrate from the user library, snapshot (§4.2)."""
    require_renv(project)
    env = {"KIT_OWN_RPKG": own or ""}
    proc = subprocess.run(["Rscript", "--no-init-file", "-e", R_MISSING], cwd=project,
                          env=dict(os.environ, **env), capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)
    if proc.returncode == 3:
        raise KitError("R packages this project's code uses are in neither your R library nor the "
                       "project library:\n" + proc.stdout.strip()
                       + "\nInstall them first, or remove the code that uses them.")
    if proc.returncode != 0:
        raise KitError(f"checking R dependencies failed:\n{(proc.stdout + proc.stderr).strip()}")
    run(["Rscript", "-e", R_SYNC], project, env)


def py_init(project: Path) -> None:
    """uv lock + uv sync for the analysis environment (spec §4.1)."""
    run(["uv", "lock"], project, UV_ENV)
    run(["uv", "sync"], project, UV_ENV)


def py_install_pkg(project: Path) -> None:
    """Install pkg/python into the analysis environment, editable (spec §4.1)."""
    run(["uv", "add", "--no-workspace", "--editable", "./pkg/python"], project, UV_ENV)


def setup_language(project: Path, lang: str, packages: dict[str, str]) -> None:
    if lang == "python":
        py_init(project)
        if "python" in packages:
            py_install_pkg(project)
    else:
        r_init(project)
        r_sync(project, packages.get("r"))


def default_package_name(lang: str, project_name: str) -> str:
    if lang == "r":
        return re.sub(r"[-_]", "", project_name.lower())
    return project_name.lower().replace("-", "_")


def package_name(lang: str, project_name: str, override: str | None, hint: str) -> str:
    name = override or default_package_name(lang, project_name)
    problem = package_name_problem(lang, name)
    if problem:
        raise KitError(f"'{name}' is {problem}; " + ("choose another name" if override else f"pass {hint}"))
    if lang == "python" and re.sub(r"_+", "-", name) == analysis_dist_name(project_name):
        raise KitError(f"'{name}' collides with the analysis environment's project name; "
                       f"pass {hint} with another name")
    return name


def analysis_dist_name(project_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", project_name.lower()).strip("-")
    if not slug:
        raise KitError(f"cannot derive a Python project name from {project_name!r}")
    return f"{slug}-analysis"


def base_values(project_name: str) -> dict[str, str]:
    return {"PROJECT": project_name, "DATE": dt.date.today().isoformat(), "KIT": str(stable_kit()),
            "GIT_NAME": git_config("user.name"), "GIT_EMAIL": git_config("user.email"),
            "ANALYSIS_DIST": analysis_dist_name(project_name)}


def pkg_values(lang: str, name: str) -> dict[str, str]:
    return {"RPKG": name} if lang == "r" else {"PYPKG": name}


def flow_languages(langs: list[str]) -> str:
    return "[" + ", ".join(langs) + "]"


def flow_packages(packages: dict[str, str]) -> str:
    return "{" + ", ".join(f'{k}: "{v}"' for k, v in packages.items()) + "}"


def set_config_line(project: Path, key: str, value: str) -> None:
    cfg = project / CONFIG_REL
    text = cfg.read_text(encoding="utf-8")
    new, n = re.subn(rf"(?m)^{key}: .*$", f"{key}: {value}", text)
    if n != 1:
        raise KitError(f"{cfg}: expected exactly one '{key}: ...' line, found {n}")
    cfg.write_text(new, encoding="utf-8")


def add_rule(project: Path, rule: str) -> None:
    path = project / "CLAUDE.md"
    text = path.read_text(encoding="utf-8")
    if rule in text:
        return
    text = text.replace("(none yet)", rule, 1) if "(none yet)" in text else text.rstrip("\n") + "\n" + rule + "\n"
    path.write_text(text, encoding="utf-8")


def write_run_all(target: Path, langs: list[str]) -> None:
    """The starting run-all (run-all rules spec §4), in the first language: the input check when the project has
    one, an empty list of steps, and each language's numbers script last (R's block first, as numbers_build)."""
    numbers = "\n".join(f'run("{SCRIPTS_OF[lang]}")' for lang in ("r", "python") if lang in langs)
    rel = RUN_ALL[langs[0]]
    text = render((TEMPLATES / "run_all" / Path(rel).name).read_text(encoding="utf-8"), {"NUMBERS": numbers})
    (target / rel).write_text(code_format.as_copied(target, rel, text), encoding="utf-8")


def cmd_new(name: str, root: Path, langs: list[str], packages: dict[str, str | None] | None = None) -> Path:
    root = Path(root).resolve()
    """Languages keep their given order, then languages implied by packages are appended; the CLI passes
    them in first-named order via parse_specs."""
    packages = dict(packages or {})
    if not root.is_dir():
        raise KitError(f"--root {root} is not a directory")
    if not stable_kit().is_file():
        raise KitError(f"{stable_kit()} not found; run {PLUGIN_ROOT / 'bin' / 'kit'} setup first "
                       "(the pre-commit hook needs it)")
    if not name or name in (".", "..") or "/" in name:
        raise KitError(f"invalid project name {name!r}")
    target = root / name
    if target.exists():
        raise KitError(f"{target} already exists")
    langs = list(dict.fromkeys(list(langs) + list(packages)))  # --package <lang> implies --lang <lang>
    if not langs:
        raise KitError("give at least one language: --lang r|python, or --package r|python")
    for lang in langs:
        if lang not in LANGUAGES:
            raise KitError(f"unknown language {lang!r}; use r or python")
    names = {lang: package_name(lang, name, override, f"--package {lang}=NAME")
             for lang, override in packages.items()}
    if "python" in langs and shutil.which("uv") is None:
        raise KitError(f"uv is not on the PATH; {INSTALL_HINTS['uv']} and rerun")
    if "r" in langs:
        require_renv(root)
    for lang in langs:                    # the new project's formatting check is on from its first commit
        code_format.need(lang)
    values = base_values(name) | {"LANGUAGES": flow_languages(langs), "PACKAGES": flow_packages(names)}
    try:
        target.mkdir()
    except OSError as e:
        raise KitError(f"cannot create {target}: {e}") from None
    try:
        copy_tree(TEMPLATES / "project", target, values)
        (target / "notes" / "lit" / "pdfs").mkdir()  # ignored by git, so not in the template tree
        for lang in langs:
            write_settings(target, lang)
        for lang in langs:
            copy_tree(TEMPLATES / "lang" / lang, target, values, project=target)
            write_reader(target, lang)
            write_emitter(target, lang)
        add_numbers_param(target)
        write_run_all(target, langs)
        for lang, pkg in names.items():
            copy_tree(TEMPLATES / "pkg" / lang, target / "pkg" / lang, values | pkg_values(lang, pkg), project=target)
        if "r" in names:
            add_rule(target, R_PKG_RULE)
        git(target, "init", "-q", "-b", "main")
        install_hook(target, target, "slides")
        for lang in langs:
            setup_language(target, lang, names)
        if "r" in langs:
            require_renv_library_ignored(target)
        git(target, "add", "-A")
        git(target, "commit", "-q", "-m", f"Scaffold {name} with research-kit")
        set_group(target, root.stat().st_gid)
    except BaseException as e:
        shutil.rmtree(target, ignore_errors=True)
        if isinstance(e, (KitError, OSError)):
            raise KitError(f"{e} — removed the partial project at {target}; fix and rerun") from None
        raise
    pk = ", ".join(f"{k}={v}" for k, v in names.items()) or "none"
    print(f"Created {target} (languages: {', '.join(langs)}; packages: {pk}).\n"
          f"Next: create the Overleaf project, then run\n"
          f"  {shlex.quote(str(stable_kit()))} scaffold.py attach-paper <overleaf-git-url> "
          f"--project {shlex.quote(str(target))}\n"
          f"before the first run of {RUN_ALL[langs[0]]}, whose numbers scripts write into the paper.")
    return target


def parse_specs(specs: list[tuple[str, str]]) -> tuple[list[str], dict[str, str | None]]:
    """--lang/--package values in command-line order -> (languages in first-named order, packages)."""
    langs: list[str] = []
    packages: dict[str, str | None] = {}
    for kind, value in specs:
        lang, eq, override = value.partition("=") if kind == "package" else (value, "", "")
        if lang not in LANGUAGES:
            raise KitError(f"unknown language {lang!r} in --{kind}; use r or python")
        if kind == "package":
            if lang in packages:
                raise KitError(f"--package {lang} given twice")
            if eq and not override:
                raise KitError(f"--package {lang}= needs a name after '='")
            packages[lang] = override or None
        if lang not in langs:
            langs.append(lang)
    return langs, packages


def require_clean(project: Path) -> None:
    if git(project, "status", "--porcelain", "--untracked-files=no").strip():
        raise KitError(f"{project} has uncommitted changes to tracked files; commit them first, "
                       "so this command's commit holds only its own change")


def refuse_existing(project: Path, rels: list[str], cmd: str) -> None:
    for rel in rels:
        path = project / rel
        if path.exists() or path.is_symlink():
            raise KitError(f"{path} already exists; {cmd} never edits or deletes a file it didn't make")


OWN_TRACKED = [str(CONFIG_REL), "CLAUDE.md", ".gitignore", "pyproject.toml", "uv.lock", "renv.lock"]


def require_toplevel(project: Path) -> None:
    top = Path(git(project, "rev-parse", "--show-toplevel").strip()).resolve()
    if top != project:
        raise KitError(f"{project} is not the top of its own git repository (git would act on {top})")


def refuse_hidden_tracked(project: Path) -> None:
    hidden = [e[2:] for e in git(project, "ls-files", "-v", "-z").split("\0")
              if e and (e[0].islower() or e[0] == "S")]
    if hidden:
        raise KitError(f"{project} has assume-unchanged or skip-worktree files, whose changes git would "
                       f"not see: {', '.join(hidden)}; clear them (git update-index --no-assume-unchanged "
                       "--no-skip-worktree) and rerun")


def require_flow_config(project: Path) -> None:
    cfg = project / CONFIG_REL
    text = cfg.read_text(encoding="utf-8")
    for key, opener in (("languages", "["), ("packages", "{")):
        lines = re.findall(rf"(?m)^{key}: .*$", text)
        if len(lines) != 1 or not lines[0][len(key) + 2:].lstrip().startswith(opener):
            raise KitError(f'{cfg}: write languages: and packages: each on one line, '
                           'e.g. languages: [r] and packages: {r: "mypkg"}')


def refuse_ignored(project: Path, paths: list[str]) -> None:
    """Refuse, before anything changes, a path that `git add` would refuse: one an ignore rule covers, or one
    inside an ignored folder, which git won't stage even when it tracks the file. A `!` exception counts."""
    probes = [f"{rel}/.kit-probe" if rel == "renv" or rel.startswith("pkg/") else rel
              for rel in paths if rel not in UNSTAGED]
    for rel in probes:
        dry = subprocess.run(["git", "-C", str(project), "add", "--dry-run", "--ignore-missing", "--", rel],
                             capture_output=True, text=True)
        if dry.returncode != 0:
            proc = subprocess.run(["git", "-C", str(project), "check-ignore", "-v", "--no-index", "--", rel],
                                  capture_output=True, text=True)
            rule = proc.stdout.split("\t")[0] if proc.returncode == 0 else dry.stderr.strip().splitlines()[0]
            raise KitError(f"{rel.removesuffix('/.kit-probe')} would be ignored by git ({rule}); fix the ignore "
                           "rule first. A file inside an ignored folder can't be staged even when git tracks it: "
                           "ignore the folder's contents instead (`folder/*`) and add a `!` line for the file")


def require_slides_gate_passing(project: Path, cfg: dict) -> None:
    count, baseline, _ = lint_numbers.run_gate(project, cfg, "slides", "index")
    if count > baseline:
        raise KitError(f"the slides numbers check already fails at HEAD ({count} > {baseline}); "
                       "fix that first, or this commit would be blocked")


def in_head(project: Path, rel: str) -> bool:
    return subprocess.run(["git", "-C", str(project), "cat-file", "-e", f"HEAD:{rel}"],
                          capture_output=True).returncode == 0


def rollback(project: Path, own: list[str], created: list[str]) -> None:
    """Undo only this command's own files; never reset --hard or clean, so other edits stay."""
    git(project, "reset", "-q", "--", *own)
    for rel in own:
        if in_head(project, rel):
            git(project, "checkout", "HEAD", "--", rel)
    for rel in created:
        path = project / rel
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
    for rel in ("pkg", "analysis/numbers"):
        d = project / rel
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()  # this command left it empty


def _add(project: Path, lang: str, override: str | None, package: bool) -> None:
    project = Path(project).resolve()
    if lang not in LANGUAGES:
        raise KitError(f"unknown language {lang!r}; use r or python")
    cfg = load_config(project)
    langs, pkgs = list(cfg["languages"]), dict(cfg["packages"])
    need_lang = lang not in langs
    cmd = f"add-{'package' if package else 'language'} {lang}"
    repair = not package and not need_lang      # a declared language: set up the environment it lacks
    missing = [rel for rel in LANG_PATHS[lang] if not (project / rel).exists() and rel != EMITTERS[lang]] \
        if repair else []                           # the emitter belongs to add-numbers, unless the script is new
    if repair and SCRIPTS_OF[lang] in missing and not (project / EMITTERS[lang]).exists():
        missing.append(EMITTERS[lang])
    if repair and not [rel for rel in missing if rel not in UNTRACKED_ENV]:
        raise KitError(f"'{lang}' is already in languages in {project / CONFIG_REL}, and its environment is there")
    renv_missing = [rel for rel in RENV_FILES if rel in missing] if repair and lang == "r" else []
    if renv_missing and len(renv_missing) < len(RENV_FILES):
        there = [rel for rel in RENV_FILES if rel not in renv_missing]
        raise KitError(f"R's environment is partly there: {', '.join(there)} exist, {', '.join(renv_missing)} "
                       f"{'is' if len(renv_missing) == 1 else 'are'} missing; restore the missing ones from git, or "
                       "remove the rest, then rerun")
    if package and lang in pkgs:
        raise KitError(f"a {LANG_NAMES[lang]} package ({pkgs[lang]}) already exists in packages")
    require_toplevel(project)
    require_clean(project)
    refuse_hidden_tracked(project)
    created = (LANG_PATHS[lang] if need_lang else missing) + ([f"pkg/{lang}"] if package else [])
    refuse_existing(project, created, cmd)
    check = INPUT_CHECKS[lang]                     # a project with declared inputs checks them in every language
    if (need_lang or repair) and (project / "analysis" / "inputs.yml").is_file() and not (project / check).exists():
        created.append(check)
    if (need_lang or repair) and not (project / READERS[lang]).exists():
        created.append(READERS[lang])
    settings = code_format.TOOLS[lang].written if need_lang and not code_format.has_settings(project, lang) else None
    if settings:                                   # a new language's formatting check is on from this commit
        created.append(settings)
    if settings or code_format.has_settings(project, lang):
        code_format.need(lang)
    pkg = package_name(lang, project.name, override, "--name NAME") if package else None
    require_flow_config(project)
    if lang == "python":
        if shutil.which("uv") is None:
            raise KitError(f"uv is not on the PATH; {INSTALL_HINTS['uv']} and rerun")
    else:
        require_renv(project)
    if lang == "r" and not need_lang and not repair:
        r_check_synced(project)  # refuse drift before creating anything (review I3)
    own = list(dict.fromkeys([rel for rel in OWN_TRACKED if in_head(project, rel)] + created))
    refuse_ignored(project, own)
    require_slides_gate_passing(project, cfg)
    values = base_values(project.name)
    orig = git(project, "rev-parse", "HEAD").strip()
    try:
        if settings:
            write_settings(project, lang)
        if need_lang:
            copy_tree(TEMPLATES / "lang" / lang, project, values, project=project)
            write_reader(project, lang)
            write_emitter(project, lang)
            langs.append(lang)
            set_config_line(project, "languages", flow_languages(langs))
        if repair:
            copy_tree(TEMPLATES / "lang" / lang, project, values, keep=True, project=project)
            if EMITTERS[lang] in created:
                write_emitter(project, lang)
            if READERS[lang] in created:
                write_reader(project, lang)
        if check in created:
            copy_code(Path(__file__).resolve().parent / Path(check).name, project, check)
        if (need_lang or repair) and add_numbers_param(project):
            own.append(str(kit_params.PIPELINE))
        if package:
            copy_tree(TEMPLATES / "pkg" / lang, project / "pkg" / lang, values | pkg_values(lang, pkg), project=project)
            pkgs[lang] = pkg
            set_config_line(project, "packages", flow_packages(pkgs))
            if lang == "r":
                add_rule(project, R_PKG_RULE)
        load_config(project)  # the edited file must still validate
        if need_lang:
            setup_language(project, lang, {lang: pkg} if package else {})
        elif repair:
            if lang == "python":
                py_init(project)
            elif renv_missing:
                r_init(project)
                r_sync(project, pkgs.get("r"))
        elif lang == "python":
            py_install_pkg(project)
        else:
            r_sync(project, pkg)
        if (need_lang or renv_missing) and lang == "r":
            require_renv_library_ignored(project)
        outside = [f for f in git(project, "diff", "--name-only", "HEAD").splitlines()
                   if f not in own and not any(f.startswith(rel + "/") for rel in created)]
        if outside:
            raise KitError(f"tracked files outside {cmd} changed while it ran: {', '.join(outside)}; "
                           "nothing was committed and those edits are untouched")
        git(project, "add", "--", *[rel for rel in own if rel not in UNSTAGED and (project / rel).exists()])
        what = f"package {pkg}" if package else "environment"
        git(project, "commit", "-q", "-m", f"Add {LANG_NAMES[lang]} {what} (research-kit)")
    except BaseException as e:
        err = str(e) or type(e).__name__
        head = git(project, "rev-parse", "HEAD").strip()
        if head != orig:  # the commit landed: there is nothing to undo
            if isinstance(e, (KitError, OSError)):
                raise KitError(f"{err} — the commit {head[:7]} already landed, so nothing was rolled back") from None
            print(f"{cmd}: interrupted after commit {head[:7]} landed; nothing was rolled back", file=sys.stderr)
            raise
        try:
            rollback(project, own, created)
        except (KitError, OSError) as re_:
            keep = [rel for rel in own if in_head(project, rel)]
            raise KitError(f"{err}; ROLLBACK FAILED: {re_}. To undo by hand: git -C {project} reset -q -- "
                           f"{' '.join(own)}, then git -C {project} checkout HEAD -- {' '.join(keep)}, "
                           f"then remove {', '.join(created)}") from None
        if isinstance(e, (KitError, OSError)):
            raise KitError(f"{err} — rolled back {cmd}; fix and rerun") from None
        raise
    sha = git(project, "rev-parse", "HEAD").strip()
    subject = git(project, "log", "-1", "--format=%s").strip()
    print(f"{cmd}: committed {sha[:7]} '{subject}' in {project} (not pushed)")
    if repair:
        print(f"{lang} was already in languages; set up its missing environment: {', '.join(created)}")
    if package and need_lang:
        print(f"also added {LANG_NAMES[lang]} to languages")
    if package and lang == "r":
        print('R loads the installed copy: after changing pkg/r/, run renv::install("./pkg/r") and '
              "renv::snapshot() (rule added to CLAUDE.md)")
    if lang == "python":
        print("run code with: uv run --locked python ...")
    else:
        print("renv.lock records packages used by any R script in the project, including untracked ones")


def cmd_add_language(lang: str, project: Path) -> None:
    _add(project, lang, None, package=False)


def cmd_add_package(lang: str, project: Path, name: str | None = None) -> None:
    _add(project, lang, name, package=True)


def cmd_add_params(project: Path) -> list[str]:
    """Bring a project made before the code spec up to it (code spec §6): write the parameter files and the
    readers for its languages that it lacks, refresh any kit reader from an older kit (whatever its
    language), ignore analysis/explore/out/, and commit only those files; then rewrite the code repo's kit
    hook so the code gate runs. A file of the same name that the kit didn't
    write is the project's own: nothing is written, and the user renames it first."""
    project = find_project(Path(os.path.abspath(project)))
    require_toplevel(project)
    cfg = load_config(project)
    wanted = {rel: TEMPLATES / "project" / rel for rel in PARAM_FILES}
    wanted |= {rel: TEMPLATES / "params" / Path(rel).name for lang, rel in READERS.items()
               if lang in cfg["languages"]}
    # a kit reader already there is kept current even for a language the project doesn't declare
    wanted |= {rel: TEMPLATES / "params" / Path(rel).name for rel in READERS.values()
               if rel not in wanted and (project / rel).exists() and kits_file(project / rel)}
    foreign = [rel for rel in wanted if (project / rel).exists() and not kits_file(project / rel)]
    if foreign:
        raise KitError(f"{', '.join(foreign)} already exist{'s' if len(foreign) == 1 else ''} and "
                       f"{'is' if len(foreign) == 1 else 'are'} not the kit's; rename or move "
                       f"{'it' if len(foreign) == 1 else 'them'}, then rerun add-params")
    require_formatters(project, [code_format.language(rel) for rel in wanted])
    content = {rel: code_format.as_copied(project, rel, src.read_bytes().decode("utf-8")).encode("utf-8")
               for rel, src in wanted.items()}     # a reader as this kit writes it, laid out as the project's code
    created = [rel for rel in wanted if not (project / rel).exists()]
    stale = []                                     # kit readers from an older kit, refreshed unless being edited
    for rel in (r for r in wanted if r in READERS.values() and (project / r).exists()):
        if git(project, "status", "--porcelain", "--", rel).strip():
            print(f"add-params: {rel} has uncommitted changes, so it was left as it is")
        elif (project / rel).read_bytes() != content[rel]:
            stale.append(rel)
    refuse_ignored(project, created + stale)
    for rel in stale:
        (project / rel).write_bytes(content[rel])
        print(f"add-params: updated the kit's reader {rel} to this kit version")
    created += stale
    for rel in created:
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_bytes(content[rel])
    if str(kit_params.PIPELINE) in created and any((project / rel).exists() for rel in EMITTERS.values()) and \
            add_numbers_param(project):     # the project's emitter reads numbers_tex (numbers without the kit)
        print(f"add-params: added {NUMBERS_PARAM} to {kit_params.PIPELINE}, for the project's numbers emitter")
    ignore = project / ".gitignore"
    probe = subprocess.run(["git", "-C", str(project), "check-ignore", "-q", "--no-index", EXPLORE_OUT + "x"])
    if probe.returncode != 0:
        if git(project, "status", "--porcelain", "--", ".gitignore").strip():
            print(f"add-params: .gitignore has uncommitted changes, so add the line {EXPLORE_OUT} to it yourself")
        else:
            text = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
            ignore.write_text(text + ("" if not text or text.endswith("\n") else "\n") + EXPLORE_OUT + "\n",
                              encoding="utf-8")
            created.append(".gitignore")
    if created:
        git(project, "add", "--", *created)
        git(project, "commit", "-q", "-m", "Add the parameter files and readers (research-kit)", "--", *created)
        print(f"add-params: committed {', '.join(created)} in {project} (not pushed)")
    else:
        print("add-params: the parameter files, readers and ignore line are all there")
    try:                                  # the files are committed; the hook is a further step that may not apply
        main_checkout = main_checkout_if_linked(project)
        if main_checkout is not None:
            print(f"add-params: this is a linked worktree, whose hook is its main checkout's; once this branch is "
                  f"merged there, run scaffold.py install-hooks there ({main_checkout}) to turn the code gate on")
        elif kit_hook(project) is not None:
            install_hook(project, project, "slides")
            print(f"add-params: the code gate is on in {hooks_dir(project) / 'pre-commit'}")
        else:
            print("add-params: no kit hook in this repo, so the code gate is off; run scaffold.py install-hooks "
                  "from the project's main checkout")
    except KitError as e:
        print(f"add-params: the code gate is off: {e}")
    return created


LOADER = "load.R"


def cmd_add_loader(folder: str, project: Path) -> str | None:
    """Write the kit's R loader into a library folder (code spec section 4) and commit only it: every .R file there
    is then loaded by one source() of load.R. Refreshes a loader from an older kit; refuses a load.R the kit didn't
    write. The path committed, or None when the loader is already current."""
    project = find_project(Path(os.path.abspath(project)))
    require_toplevel(project)
    cfg = load_config(project)
    if "r" not in cfg["languages"]:
        raise KitError("add-loader writes an R loader, and languages in research.yml has no r")
    rel = Path(os.path.normpath(folder)).as_posix().rstrip("/")
    folders = [f for f in library_folders(project, cfg) if (project / f).is_dir()]
    if rel not in folders:
        raise KitError(f"{folder} is not a library folder in research.yml"
                       + (f" (library folders: {', '.join(folders)})" if folders else " (it lists none)"))
    target = f"{rel}/{LOADER}"
    src = TEMPLATES / "lib" / LOADER
    require_formatters(project, ["r"])
    content = code_format.as_copied(project, target, src.read_bytes().decode("utf-8")).encode("utf-8")
    if (project / target).exists():
        if not kits_file(project / target):
            raise KitError(f"{target} already exists and is not the kit's; rename or move it, then rerun add-loader")
        if (project / target).read_bytes() == content:
            print(f"add-loader: {target} is current")
            return None
        if git(project, "status", "--porcelain", "--", target).strip():
            raise KitError(f"{target} has uncommitted changes; commit or discard them, then rerun add-loader")
    refuse_ignored(project, [target])
    (project / target).write_bytes(content)
    git(project, "add", "--", target)
    git(project, "commit", "-q", "-m", f"Add the R library loader {target} (research-kit)", "--", target)
    print(f"add-loader: committed {target} in {project} (not pushed). Scripts load the library with "
          f'source("analysis/params.R") and then source("{target}").')
    return target


def cmd_add_format(project: Path) -> list[str]:
    """Turn the formatting check on in an existing project (code rules spec §4): write the formatter's settings for
    each of its languages that lacks them, and commit only those files. Nothing is formatted, and a project's own
    settings are kept. The paths committed ([] when the check is on already)."""
    project = find_project(Path(os.path.abspath(project)))
    require_toplevel(project)
    cfg = load_config(project)
    langs = [lang for lang in cfg["languages"] if not code_format.has_settings(project, lang)]
    if not langs:
        names = " and ".join(code_format.TOOLS[lang].label for lang in cfg["languages"])
        print(f"add-format: the formatting check is already on for {names}: the project has the formatters' settings")
        return []
    for lang in langs:
        code_format.need(lang)
    written = [code_format.TOOLS[lang].written for lang in langs]
    refuse_existing(project, written, "add-format")
    refuse_ignored(project, written)
    orig = git(project, "rev-parse", "HEAD").strip()
    try:
        for lang in langs:
            write_settings(project, lang)
        git(project, "add", "--", *written)
        git(project, "commit", "-q", "-m", "Turn the formatting check on: the formatters' settings (research-kit)",
            "--", *written)
    except BaseException as e:
        landed = git(project, "rev-parse", "HEAD").strip() != orig
        if not landed:
            rollback(project, written, written)
        if isinstance(e, (KitError, OSError)):
            raise KitError(f"{e}; " + ("its commit already landed" if landed else "add-format committed nothing")) \
                from None
        raise
    names = " and ".join(code_format.TOOLS[lang].label for lang in langs)
    print(f"add-format: committed {', '.join(written)} in {project} (not pushed). The formatting check is on for "
          f"{names}: a new file, or one formatted before, must be laid out as kit format lays it out. Nothing was "
          "formatted, and old files stay as they are.")
    return written


def set_paper_branch(project: Path, branch: str) -> None:
    cfg = project / ".claude" / "research.yml"
    text = cfg.read_text(encoding="utf-8")
    new, n = re.subn(r"(?m)^paper_branch: .*$", f"paper_branch: {branch}", text)
    if n != 1:
        raise KitError(f"{cfg}: expected exactly one 'paper_branch:' line, found {n}")
    cfg.write_text(new, encoding="utf-8")
    print(f"research.yml: paper_branch set to {branch} (uncommitted in the code repo)")


def kit_hook(repo: Path) -> Path | None:
    """The repo's pre-commit hook if research-kit installed it (the last step of a successful attach)."""
    try:
        hook = hooks_dir(repo) / "pre-commit"
    except KitError:
        return None
    if hook.is_file() and "research-kit" in hook.read_text(encoding="utf-8", errors="replace"):
        return hook
    return None


def reusable_clone(paper: Path, url: str) -> bool:
    """True for a clone an earlier attach-paper kept after stopping: origin is `url`, nothing changed, no kit
    hook yet. Rerunning then needs no second clone, so no second token prompt. Scaffold files already on
    Overleaf (a paper attached before) don't count as attached: only the local hook does."""
    try:
        top = Path(git(paper, "rev-parse", "--show-toplevel").strip()).resolve()
        origin = git(paper, "remote", "get-url", "origin").strip()
        changes = git(paper, "status", "--porcelain", "--ignored").strip()
    except KitError:
        return False
    return top == paper and origin == url and not changes and kit_hook(paper) is None


def restore_clone(paper: Path, start: str, created: list[Path]) -> None:
    """Undo this run's changes to the clone: its commit, .gitignore edit, created files and hook. The clone
    was clean (fresh or checked) when the run began, so only this run's own changes are touched; -x because
    the clone's .gitignore may ignore a folder this run created."""
    hook = kit_hook(paper)
    if hook:
        hook.unlink()
    git(paper, "reset", "-q", "--hard", start)
    existing = [str(p.relative_to(paper)) for p in created if p.exists()]
    if existing:
        git(paper, "clean", "-q", "-fdx", "--", *existing)


def cmd_attach(url: str, project: Path) -> Path:
    project = Path(project).resolve()
    cfg = load_config(project)
    paper = (project / cfg["paper_dir"]).resolve()
    folders = paper_folders(project, cfg, paper)
    _, globs, base_rel = lint_numbers.gate_paths(project, cfg, "paper")
    tables_rel = lint_tables.paper_paths(project, cfg)[-1]
    if paper.exists():
        if not reusable_clone(paper, url):
            raise KitError(f"{paper} already exists (a rerun reuses it only if it is an untouched clone of {url}: "
                           "same origin, no changes, not attached yet)")
        print(f"Reusing the clone at {paper}, kept by an earlier attach-paper")
    else:
        proc = subprocess.run(["git", "clone", url, str(paper)])  # interactive: first clone may prompt for the token
        if proc.returncode != 0:
            raise KitError(f"git clone {url} failed (exit {proc.returncode}); see the message above")
    start = git(paper, "rev-parse", "HEAD").strip()
    created = [d for d in folders if not d.exists()] + [p for p in [paper / base_rel, paper / tables_rel]
                                                        if not p.exists()]
    try:
        branch = git(paper, "rev-parse", "--abbrev-ref", "HEAD").strip()
        if branch != cfg["paper_branch"]:
            set_paper_branch(project, branch)
            cfg = load_config(project)
        files = lint_numbers.collect(paper, globs, "worktree")
        if not files:
            raise KitError(f"no files match lint.paper.globs {globs} in the clone; edit .claude/research.yml")
        for d in folders:
            if not (d / ".gitkeep").exists():
                created.append(d / ".gitkeep")
            d.mkdir(parents=True, exist_ok=True)
            (d / ".gitkeep").touch()
        ignore = paper / ".gitignore"
        wanted = (TEMPLATES / "paper.gitignore").read_text(encoding="utf-8").splitlines()
        have = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
        if not ignore.exists():
            created.append(ignore)
        ignore.write_text("\n".join(have + [w for w in wanted if w not in have]) + "\n", encoding="utf-8")
        count = sum(len(lint_numbers.lint_text(t, n)) for n, t in files.items())
        (paper / base_rel).write_text(f"{count}\n", encoding="utf-8")
        table_count = lint_tables.check(project, cfg, "worktree").count
        (paper / tables_rel).write_text(f"{table_count}\n", encoding="utf-8")
        git(paper, "add", "-A")
        if git(paper, "status", "--porcelain").strip():   # a paper attached before may need nothing new
            git(paper, "commit", "-q", "-m",
                "Add research-kit scaffolding (generated/, figures/, tables/, .gitignore, number and table baselines)")
        install_hook(paper, project, "paper")
    except BaseException as e:
        try:
            restore_clone(paper, start, created)
            kept = (f"kept the clone at {paper}, unchanged; fix that and rerun the same attach-paper command, "
                    "which reuses it")
        except (KitError, OSError) as r:
            kept = f"could not undo this run's changes in {paper} ({r}); delete {paper} and rerun attach-paper"
        if isinstance(e, (KitError, OSError)):
            raise KitError(f"{e} — {kept}") from None
        print(f"attach-paper: {kept}", file=sys.stderr)
        raise
    print(f"Attached {paper} (branch {branch}, numbers baseline {count}, table baseline {table_count}). "
          f"Committed locally, NOT pushed.\n"
          f"Review, then push with: git -C {paper} push\n"
          f"Optional GitHub backup: git -C {paper} remote add github <url> && git -C {paper} push github {branch}")
    return paper


TALK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
LATEX_SPECIAL = re.compile(r"[%#{}\\$&^~]")


def cmd_new_talk(talk: str, project: Path) -> Path:
    """slides/<talk>/talk.tex from the Beamer template, with relative paths to the paper's generated inputs,
    figures/ and tables/ taken from research.yml, so a manuscript in a subfolder (draft/) works too."""
    if not TALK_NAME.fullmatch(talk):
        raise KitError(f"talk name {talk!r}: use letters, digits, '.', '_' and '-', starting with a letter or digit")
    project = Path(os.path.abspath(project))  # not resolved: the paths in talk.tex follow the project's own layout
    cfg = load_config(project)
    paper = (project / cfg["paper_dir"]).resolve()
    if not paper.is_dir():
        raise KitError(f"{cfg['paper_dir']}/ isn't attached; run attach-paper first")
    out = project / "slides" / talk / "talk.tex"
    if out.exists():
        raise KitError(f"{out} already exists")
    *_, figures, tables = paper_folders(project, cfg, paper)

    def rel(path: Path) -> str:
        return Path(os.path.relpath(path, out.parent)).as_posix()

    values = {"FIGURES": rel(project / cfg["paper_dir"] / figures.relative_to(paper)),
              "TABLES": rel(project / cfg["paper_dir"] / tables.relative_to(paper)),
              "NUMBERS_TEX": rel(project / cfg["numbers_tex"]), "NOTATION_TEX": rel(project / cfg["notation_tex"])}
    bad = {k: v for k, v in values.items() if LATEX_SPECIAL.search(v)}
    if bad:
        raise KitError(f"a path to the paper contains a LaTeX special character: {bad}")
    text = render((TEMPLATES / "beamer" / "talk.tex").read_text(encoding="utf-8"), values)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise KitError(f"cannot create {out.parent}: {e}") from None
    created = False
    try:
        with open(out, "x", encoding="utf-8") as fh:
            created = True
            fh.write(text)
    except FileExistsError:
        raise KitError(f"{out} already exists") from None
    except OSError as e:
        if created:
            with contextlib.suppress(OSError):
                out.unlink()
        raise KitError(f"cannot write {out}: {e}") from None
    print(f"Created {out}")
    return out


def default_root() -> Path:
    root = personal_config().get("projects_root")
    cfg = personal_dir() / "config.yml"
    if not root:
        raise KitError(f"no folder for new projects: pass --root <folder>, or set projects_root in {cfg}")
    path = Path(str(root)).expanduser()
    if not path.is_absolute():
        raise KitError(f"projects_root in {cfg} must be an absolute path, got {root!r}")
    if not path.is_dir():
        raise KitError(f"projects_root {path} (from {cfg}) is not a directory")
    return path


def main_checkout_if_linked(repo: Path) -> Path | None:
    """The main checkout when `repo` is a linked worktree, else None. A worktree shares the main checkout's
    hooks, so a hook written from it would carry the worktree's path (shareable-kit spec §4)."""
    common = hooks_dir(repo).parent
    if Path(git(repo, "rev-parse", "--absolute-git-dir").strip()).resolve() != common:
        return common.parent
    return None


def cmd_install_hooks(project: Path) -> list[Path]:
    """Rewrite the kit's git hooks to call the stable launcher: the code repo's (slides gate) and, once the
    paper is attached, the clone's (paper gate). The code gate is on when the checkout has the kit's
    analysis/params.yml or the hook already ran it; otherwise a refresh leaves it off. Run it on a
    project's main checkout, not a worktree."""
    project = find_project(Path(os.path.abspath(project)))
    if (main_checkout := main_checkout_if_linked(project)) is not None:
        raise KitError(f"{project} is a linked worktree; its hooks are its main checkout's, so run "
                       f"install-hooks there ({main_checkout})")
    cfg = load_config(project)
    old_hook = kit_hook(project)
    has_params = (project / PARAM_FILES[0]).is_file() and kits_file(project / PARAM_FILES[0])
    code_gate = has_params or (old_hook is not None and
                                "lint_code.py" in old_hook.read_text(encoding="utf-8", errors="replace"))
    targets = [(project, "slides")]
    paper = project / cfg["paper_dir"]
    if (paper / ".git").exists():
        targets.append((paper, "paper"))
    todo = []
    for repo, gate in targets:            # check every hook before writing any
        hook = hooks_dir(repo) / "pre-commit"
        ours = kit_hook(repo) is not None
        if hook.exists() and not ours:
            raise KitError(f"{hook} is not the kit's hook; leaving it alone")
        if gate == "paper" and not ours:
            print(f"skipped {hook}: no kit hook there yet; attach-paper installs it as its last step")
            continue
        todo.append((repo, gate, hook))
    for repo, gate, hook in todo:
        install_hook(repo, project, gate, code_gate)
        print(f"installed {hook}")
    if not code_gate:
        print(f"note: the code gate stays off: no kit {PARAM_FILES[0]} here; scaffold.py add-params turns it on (if "
              "a branch already has the parameter files, merge it, then run install-hooks again)")
        return [hook for _, _, hook in todo]
    missing = [rel for rel in [*PARAM_FILES, *(READERS[lang] for lang in cfg["languages"])]
               if not (project / rel).exists()]
    if missing:
        print(f"note: the code gate is on, but {', '.join(missing)} {'is' if len(missing) == 1 else 'are'} missing; "
              "run scaffold.py add-params so that param() exists")
    return [hook for _, _, hook in todo]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("name")
    n.add_argument("--root", type=Path)
    n.add_argument("--lang", dest="specs", action="append", metavar="LANG", type=lambda s: ("lang", s),
                   help="r or python; repeat for both")
    n.add_argument("--package", dest="specs", action="append", metavar="LANG[=NAME]", type=lambda s: ("package", s),
                   help="r or python, optionally =NAME; implies --lang")
    at = sub.add_parser("attach-paper")
    at.add_argument("url")
    at.add_argument("--project", type=Path, default=Path.cwd())
    al = sub.add_parser("add-language", help="add a language, or set up the missing environment of one "
                                             "research.yml already lists")
    al.add_argument("lang", choices=LANGUAGES)
    al.add_argument("--project", type=Path, default=Path.cwd())
    ak = sub.add_parser("add-package")
    ak.add_argument("lang", choices=LANGUAGES)
    ak.add_argument("--name")
    ak.add_argument("--project", type=Path, default=Path.cwd())
    nt = sub.add_parser("new-talk")
    nt.add_argument("talk")
    nt.add_argument("--project", type=Path, default=Path.cwd())
    ih = sub.add_parser("install-hooks")
    ih.add_argument("--project", type=Path, default=Path.cwd())
    ap_ = sub.add_parser("add-params")
    ap_.add_argument("--project", type=Path, default=Path.cwd())
    tb = sub.add_parser("add-tables", help="add the two table files, the table writer and plain_tables, to the "
                                          "library, and the settings they read to params.yml")
    tb.add_argument("lang", choices=LANGUAGES)
    tb.add_argument("--into", help="the library folder to put them in, when several could have them")
    stars = tb.add_mutually_exclusive_group()
    stars.add_argument("--stars", help="the star rule as marker:threshold pairs, e.g. '*:0.1,**:0.05,***:0.01'")
    stars.add_argument("--no-stars", action="store_true", help="tables carry no significance stars")
    tb.add_argument("--project", type=Path, default=Path.cwd())
    an = sub.add_parser("add-numbers", help="copy the numbers emitter into the project, so make_numbers also runs "
                                            "without the kit")
    an.add_argument("--project", type=Path, default=Path.cwd())
    af = sub.add_parser("add-format", help="turn the formatting check on: write the formatters' settings the project "
                                           "lacks, and commit them")
    af.add_argument("--project", type=Path, default=Path.cwd())
    lo = sub.add_parser("add-loader")
    lo.add_argument("folder", help="an R library folder named in research.yml's library key")
    lo.add_argument("--project", type=Path, default=Path.cwd())
    a = ap.parse_args(argv)
    try:
        if a.cmd == "new":
            langs, packages = parse_specs(a.specs or [])
            cmd_new(a.name, a.root or default_root(), langs, packages)
        elif a.cmd == "attach-paper":
            cmd_attach(a.url, a.project)
        elif a.cmd == "add-language":
            cmd_add_language(a.lang, a.project)
        elif a.cmd == "new-talk":
            cmd_new_talk(a.talk, a.project)
        elif a.cmd == "install-hooks":
            cmd_install_hooks(a.project)
        elif a.cmd == "add-params":
            cmd_add_params(a.project)
        elif a.cmd == "add-loader":
            cmd_add_loader(a.folder, a.project)
        elif a.cmd == "add-format":
            cmd_add_format(a.project)
        elif a.cmd == "add-tables":
            from tables_add import cmd_add_tables
            cmd_add_tables(a.lang, a.project, a.into, a.stars, a.no_stars)
        elif a.cmd == "add-numbers":
            from numbers_add import cmd_add_numbers
            cmd_add_numbers(a.project)
        else:
            cmd_add_package(a.lang, a.project, a.name)
    except KitError as e:
        print(f"scaffold: ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
