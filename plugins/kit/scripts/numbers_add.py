"""scaffold.py add-numbers: move a project's numbers onto its own copy of the emitter, so each make_numbers script
also runs without the kit (numbers without the kit spec §7).

Copies numbers_emit.R / .py into analysis/numbers/ for each language in research.yml, adds the numbers_tex parameter
to analysis/params.yml, and rewrites each make_numbers script's lines that load the kit's emitter, in one commit
of those files; a script whose lines it doesn't recognise is left as it is, with the lines to change printed.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_format  # noqa: E402
import kit_params  # noqa: E402
import scaffold  # noqa: E402
from kitlib import KitError, find_project, git, load_config  # noqa: E402
from tables_add import uncommitted, write_exact  # noqa: E402

SCRIPTS = {"r": "analysis/numbers/make_numbers.R", "python": "analysis/numbers/make_numbers.py"}
EMITTERS = {"r": "analysis/numbers/numbers_emit.R", "python": "analysis/numbers/numbers_emit.py"}
KIT = Path(__file__).resolve().parent
PARAM = "numbers_tex"
COMMENT = "# The paper's numbers.tex, which the make_numbers scripts write (research-kit)"
# The comment after the new loading line, spaced as ruff and Air space a trailing comment.
MARK = {"python": "  # emit_numbers() writes numbers.tex (a file from research-kit)",
        "r": " # emit_numbers() writes numbers.tex (a file from research-kit)"}
# The loading lines the kit wrote, and what they become (spec §7, step 4). Air writes R's stop() in braces.
PY_ENV = re.compile(r'^_emit = os\.environ\.get\("KIT_NUMBERS_EMIT"\)[^\n]*\n'
                    r'if not _emit:[^\n]*\n'
                    r'[ \t]+raise SystemExit\([^\n]*KIT_NUMBERS_EMIT[^\n]*\)[^\n]*\n', re.M)
R_ENV = re.compile(r'^emit <- Sys\.getenv\("KIT_NUMBERS_EMIT"\)[^\n]*\n'
                   r'if \(!nzchar\(emit\)\) (?:stop\([^\n]*\)[^\n]*\n|\{[ \t]*\n(?:[ \t]+[^\n]*\n)+?\}[^\n]*\n)'
                   r'source\(emit\)[^\n]*\n', re.M)
KIT_PATH = {lang: re.compile(r'(["\'])[^"\'\n]*/numbers_emit\.' + ext + r'\1')   # the kit's or its stable path
            for lang, ext in (("r", "R"), ("python", "py"))}
DOC_OLD = "Running it directly stops with an error."
DOC_NEW = "It also runs on its own from the project root, writing numbers.tex."


def rewrite(lang: str, text: str) -> str:
    """The script with its loading lines pointed at the project's emitter; unchanged when none match."""
    nl = "\r\n" if "\r\n" in text else "\n"
    out = text.replace("\r\n", "\n")
    if lang == "python":
        out = PY_ENV.sub(f'_emit = "{EMITTERS["python"]}"{MARK["python"]}\n', out)
    else:
        out = R_ENV.sub(f'source("{EMITTERS["r"]}"){MARK["r"]}\n', out)
    out = KIT_PATH[lang].sub(lambda m: m.group(1) + EMITTERS[lang] + m.group(1), out)
    if out != text.replace("\r\n", "\n"):
        out = out.replace(DOC_OLD, DOC_NEW)
    return out.replace("\n", nl) if nl != "\n" else out


def loads_project_emitter(text: str, lang: str) -> bool:
    return EMITTERS[lang] in text


def param_text(text: str, value: str) -> str:
    nl = "\r\n" if "\r\n" in text else "\n"
    end = "" if not text or text.endswith(("\n", "\r")) else nl
    return text + end + nl + COMMENT + nl + f"{PARAM}: '" + value.replace("'", "''") + "'" + nl


def cmd_add_numbers(project: Path) -> list[str]:
    """Move the project's numbers onto its own emitter, in one commit; the paths committed ([] if none)."""
    project = find_project(Path(os.path.abspath(project)))
    scaffold.require_toplevel(project)
    cfg = load_config(project)
    langs = list(cfg["languages"])
    params = project / kit_params.PIPELINE
    if not params.is_file():
        raise KitError(f"{kit_params.PIPELINE} is missing; run scaffold.py add-params first")
    if kit_params.foreign(project):
        raise KitError("; ".join(kit_params.foreign(project)))
    pipe, _, problems = kit_params.load(project)
    if problems:
        raise KitError("fix the parameter files first: " + "; ".join(problems))
    for lang in langs:
        if not (project / SCRIPTS[lang]).is_file():
            raise KitError(f"{SCRIPTS[lang]} is missing, but '{lang}' is in research.yml languages")
    want = cfg["numbers_tex"]
    if PARAM in pipe:
        value = pipe[PARAM][0]
        if not isinstance(value, str) or (project / value).resolve() != (project / want).resolve():
            raise KitError(f"{kit_params.PIPELINE} has {PARAM}: {value!r} but research.yml has numbers_tex: {want!r}; "
                           "make them name the same file, then rerun")

    new_emitters, kept = [], []
    scaffold.require_formatters(project, langs)
    content = {lang: code_format.as_copied(project, EMITTERS[lang], (KIT / Path(EMITTERS[lang]).name).read_bytes()
                                           .decode("utf-8")).encode("utf-8") for lang in langs}
    for lang in langs:
        rel, path = EMITTERS[lang], project / EMITTERS[lang]
        if not path.exists():
            new_emitters.append(rel)
        elif path.read_bytes() != content[lang]:
            if not scaffold.kits_file(path):
                raise KitError(f"{rel} exists and is not the kit's emitter; rename or move it, then rerun")
            kept.append(rel)
    scripts = {}
    manual = []
    for lang in langs:
        rel = SCRIPTS[lang]
        text = (project / rel).read_bytes().decode("utf-8")
        new = rewrite(lang, text)
        if new != text:
            scripts[rel] = new
        elif not loads_project_emitter(text, lang):
            manual.append((lang, rel))
    own = new_emitters + ([str(kit_params.PIPELINE)] if PARAM not in pipe else []) + sorted(scripts)
    for rel in own:
        if rel not in new_emitters and uncommitted(project, rel):
            raise KitError(f"{rel} has uncommitted changes; commit or discard them, then rerun add-numbers")
    for rel in kept:
        print(f"add-numbers: kept {rel}: it differs from this kit's copy (an older kit, or the project's edits); to "
              "take this kit's copy, delete it and rerun")
    show_manual(manual)
    others = [f for f in git(project, "grep", "-l", "--fixed-strings", "KIT_NUMBERS_EMIT", check=False).split("\n")
              if f and f not in SCRIPTS.values()]
    if others:
        print(f"add-numbers: these files also use KIT_NUMBERS_EMIT, which only numbers_build.py sets; point them at "
              f"the project's emitter ({', '.join(EMITTERS[lang] for lang in langs)}) by hand: {', '.join(others)}")
    if not own:
        print("add-numbers: the emitters, the numbers_tex parameter and the scripts' loading lines are all there")
        return []
    scaffold.refuse_ignored(project, own)
    scaffold.require_slides_gate_passing(project, cfg)

    orig = git(project, "rev-parse", "HEAD").strip()
    try:
        for lang in langs:
            if EMITTERS[lang] in new_emitters:
                (project / EMITTERS[lang]).write_bytes(content[lang])
        if PARAM not in pipe:
            write_exact(params, param_text(params.read_bytes().decode("utf-8"), want))
        for rel, text in scripts.items():
            write_exact(project / rel, text)
        git(project, "add", "--", *own)
        git(project, "commit", "-q", "-m", "Numbers run without the kit: the project's own emitter (research-kit)",
            "--", *own)
    except BaseException as e:
        err = str(e) or type(e).__name__
        head = git(project, "rev-parse", "HEAD").strip()
        if head != orig:
            raise KitError(f"{err} — the commit {head[:7]} already landed, so nothing was rolled back") from None
        scaffold.rollback(project, own, new_emitters)
        if isinstance(e, (KitError, OSError)):
            raise KitError(f"{err}\nadd-numbers: rolled back; nothing was changed") from None
        raise
    sha = git(project, "rev-parse", "HEAD").strip()
    print(f"add-numbers: committed {sha[:7]} in {project} (not pushed): {', '.join(own)}")
    print("add-numbers: now run numbers_build.py once: numbers.tex is rewritten in the new layout (its macros don't "
          "change), a paper commit")
    return own


def show_manual(manual: list[tuple[str, str]]) -> None:
    for lang, rel in manual:
        line = (f'source("{EMITTERS["r"]}")' if lang == "r" else
                f'spec_from_file_location("numbers_emit", "{EMITTERS["python"]}")')
        print(f"add-numbers: {rel} loads the emitter in a way this command doesn't recognise: change it by hand to "
              f"load the project's copy, with {line}, run from the project root")
