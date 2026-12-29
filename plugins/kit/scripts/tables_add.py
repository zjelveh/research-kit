#!/usr/bin/env python3
"""Add research-kit's two table files to a project: `scaffold.py add-tables r|python` (table writer spec; plain tables
spec, section 6).

It copies the table writer (templates/tables/tex_tables.R or .py) and the plain tables file (plain_tables), which calls
the writer's functions, into one folder of the project's library. It appends the table_* settings analysis/params.yml
lacks, from the table style in effect: the personal table-style.yml entry by entry over the kit's. It commits those
files alone, and either finishes or leaves the project as it was. A copy the project has already is never overwritten,
and an edit of the project's is never committed. A run that was interrupted is finished by the next one: this kit's copy
of a file goes into the commit when the last one doesn't have it.
TABLE_SETTINGS names the writer's settings, which both writers have too, and PLAIN_TABLE_SETTINGS the second file's.
The kit's defaults/table-style.yml has all but the two star entries, which each project chooses.
"""
from __future__ import annotations

import ast
import importlib
import os
import re
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_format  # noqa: E402
import kit_params  # noqa: E402
import near_copy  # noqa: E402
import scaffold  # noqa: E402
from code_scan import PLAIN_TABLES, classify, in_scope, library_folders, parse_python, r_file  # noqa: E402
from kitlib import DEFAULTS, PLUGIN_ROOT, KitError, find_project, git, load_config, personal_dir  # noqa: E402

TABLE_SETTINGS = (
    "table_star_thresholds", "table_star_markers", "table_decimals", "table_thousands", "table_se_brackets",
    "table_interval_brackets", "table_interval_sep", "table_p_decimals", "table_p_floor", "table_p_leading_zero",
    "table_missing", "table_size", "table_placement", "table_caption_period", "table_notes_lead",
    "table_notes_size", "table_notes_width", "table_notes_skip", "table_tabcolsep", "table_arraystretch",
)
PLAIN_TABLE_SETTINGS = ("table_numbers_folder", "table_below_size", "table_row_gap", "table_interval_units")
# What plain_tables calls in the project's table writer, and the two functions a driver calls for the paper's labels.
WRITER_FUNCTIONS = (
    "table_style", "tex_number", "star_marker", "star_legend", "p_cell", "interval_cell", "tex_text", "label_key",
    "table_label", "table_row", "header_band", "tex_table", "write_tex",
)
STARS = ("table_star_thresholds", "table_star_markers")
STAR_COMMENTS = {"table_star_thresholds": "# p-value thresholds for the table stars, any order; [] for no stars",
                 "table_star_markers": "# The stars' markers, in the order of the thresholds (*, **, ***, \\dagger "
                                       "or \\ddagger); [] for no stars"}
STYLE_FILE = "table-style.yml"
TEMPLATES = PLUGIN_ROOT / "templates" / "tables"
WRITERS = {"r": "tex_tables.R", "python": "tex_tables.py"}
SECTION = ("# The paper's table style, read with plain_table_style(param, param_path), or with table_style(param) for "
           "the table writer alone; a table overrides a setting in its driver.")
NAMESPACE = "pkg/r/NAMESPACE"
INTERRUPTED = "; an interrupted run of this command leaves its changes there"


def style_entries(text: str, label: str) -> dict[str, tuple[str, list[str]]]:
    """{name: (value as written, its comment lines)} of a table-style file, checked with the params rules."""
    entries, problems = kit_params.read_text(text, label)
    if problems:
        raise KitError("; ".join(problems))
    settings = TABLE_SETTINGS + PLAIN_TABLE_SETTINGS
    unknown = sorted(set(entries) - set(settings))
    if unknown:
        raise KitError(f"{label}: {', '.join(unknown)} {'is' if len(unknown) == 1 else 'are'} not a table setting; "
                       f"the settings are {', '.join(settings)}")
    out, comment = {}, []
    for line in text.removeprefix("﻿").splitlines():
        if not line.strip():
            comment = []
        elif line.startswith("#"):
            comment.append(line)
        else:
            name, raw = kit_params.ENTRY.fullmatch(line).groups()
            out[name], comment = (raw.strip(), comment), []
    return out


def style_in_effect() -> dict[str, tuple[str, list[str]]]:
    """The kit's table style with the personal file's entries over it, entry by entry."""
    default = DEFAULTS / STYLE_FILE
    merged = style_entries(default.read_text(encoding="utf-8"), str(default))
    personal = personal_dir() / STYLE_FILE
    if personal.is_file():
        merged |= style_entries(personal.read_text(encoding="utf-8"), str(personal))
    return merged


def parse_stars(spec: str) -> dict[str, tuple[str, list[str]]]:
    """--stars '*:0.1,**:0.05,***:0.01' as the two star entries."""
    pairs = []
    for part in spec.split(","):
        marker, colon, threshold = part.strip().rpartition(":")
        if not colon or not marker.strip():
            raise KitError(f"--stars: {part.strip()!r} is not marker:threshold; write --stars '*:0.1,**:0.05,***:0.01'")
        try:
            value = kit_params.parse_value(threshold)
        except ValueError:
            value = None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise KitError(f"--stars: {threshold.strip()!r} is not a number")
        pairs.append((marker.strip(), threshold.strip()))
    return {"table_star_thresholds": ("[" + ", ".join(t for _, t in pairs) + "]",
                                      [STAR_COMMENTS["table_star_thresholds"]]),
            "table_star_markers": ("[" + ", ".join("'" + m.replace("'", "''") + "'" for m, _ in pairs) + "]",
                                   [STAR_COMMENTS["table_star_markers"]])}


def _template_module(name: str):
    """One of the kit's Python table files, loaded in a package of its own, since plain_tables imports the writer."""
    if "kit_tables" not in sys.modules:
        package = types.ModuleType("kit_tables")
        package.__path__ = [str(TEMPLATES)]
        sys.modules["kit_tables"] = package
    return importlib.import_module(f"kit_tables.{name}")


def writer_module():
    """The kit's Python writer, for its label_key()."""
    return _template_module("tex_tables")


def check_style(values: dict[str, object]) -> None:
    """Refuse a style that the two files refuse, by the checks the files make (the same ones in both languages)."""
    try:
        _template_module("plain_tables").plain_table_style(lambda name: values[name], lambda name: values[name])
    except (KeyError, TypeError, ValueError) as e:
        raise KitError(str(e).strip('"')) from None


def candidates(project: Path, cfg: dict, lang: str) -> list[str]:
    """The library folders that could have this language's table files (table writer spec: Where)."""
    packages, out = cfg["packages"], []
    for f in library_folders(project, cfg):
        folder = project / f
        if not folder.is_dir():
            continue
        if f == f"pkg/{lang}" or f.startswith(f"pkg/{lang}/"):
            if lang not in packages:
                continue
            target = "pkg/r/R" if lang == "r" else f"pkg/python/src/{packages['python']}"
        elif f.startswith("pkg/"):
            continue
        else:
            names = [p.name for p in folder.iterdir() if p.is_file()]
            has_r = any(r_file(n) and n != ".Rprofile" for n in names)
            has_py = any(n.endswith(".py") for n in names)
            if not ((has_r if lang == "r" else has_py) or not (has_r or has_py)):
                continue
            target = f
        if target not in out:
            out.append(target)
    return out


def kits_copies(project: Path, cfg: dict, lang: str) -> list[str]:
    """The kit's table files for this language that the library has, in one of its folders or below it."""
    library = library_folders(project, cfg)
    paths = {p for entry in library for name in (WRITERS[lang], PLAIN_TABLES[lang])
             for p in (project / entry).rglob(name) if p.is_file() and scaffold.kits_file(p)}
    found = sorted(p.relative_to(project).as_posix() for p in paths)
    return [f for f in found if in_scope(f, cfg) and classify(f, library) == "library"]


def choose_folder(project: Path, cfg: dict, lang: str, into: str | None) -> str:
    """The library folder for both files: the one that has a copy of either, or else the only candidate or --into."""
    what = scaffold.LANG_NAMES[lang]
    rel = None if into is None else Path(os.path.normpath(into)).as_posix()
    copies = kits_copies(project, cfg, lang)
    if homes := sorted({f.rsplit("/", 1)[0] for f in copies}):
        if lang == "r" and len(homes) > 1:
            raise KitError("an R library has one copy of each of the kit's table files, in one folder (two copies "
                           f"would replace each other's functions), and this one has {', '.join(copies)}: delete the "
                           "copies in all folders but one, then rerun add-tables")
        if rel is None and len(homes) > 1:
            raise KitError(f"several library folders have the kit's table files ({', '.join(homes)}); choose one with "
                           "--into")
        if rel is not None and rel not in homes:
            raise KitError(f"the kit's two table files go in one folder, and the library already has "
                           f"{', '.join(copies)}: rerun add-tables with --into {' or '.join(homes)}")
        return rel or homes[0]
    found = candidates(project, cfg, lang)
    if rel is not None:
        if rel not in found:
            raise KitError(f"{into} is not a library folder for {what} code (the candidates: "
                           f"{', '.join(found) if found else 'none'})")
        return rel
    if len(found) == 1:
        return found[0]
    if not found:
        raise KitError(f"the project has no library folder for {what} code: add a folder to library: in "
                       f".claude/research.yml, or a package (scaffold.py add-package {lang}), then rerun add-tables")
    raise KitError(f"several library folders could have the table files ({', '.join(found)}); choose one with --into")


def template_text(name: str) -> str:
    return (TEMPLATES / name).read_bytes().decode("utf-8")


def definitions(rel: str, text: str) -> dict[str, set[str]]:
    """{name: the names its definition uses} for each name a file defines at its top level, private names included. The
    text is parsed, never run."""
    return _python_definitions(rel, text) if rel.endswith(".py") else _r_definitions(text)


def _python_definitions(rel: str, text: str) -> dict[str, set[str]]:
    tree = parse_python(text)
    if tree is None:
        raise KitError(f"{rel} is Python that does not parse; fix it, then rerun add-tables")
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.asname or a.name for a in node.names]
        elif isinstance(node, ast.Assign):
            names = [n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name)]
        else:
            continue
        out |= dict.fromkeys(names, {n.id for n in ast.walk(node) if isinstance(n, ast.Name)})
    return out


def _r_definitions(text: str) -> dict[str, set[str]]:
    """What R assigns outside every bracket, at the start of a statement; a definition ends where the next starts."""
    out, name, depth, toks = {}, None, 0, near_copy._r_tokens(text)
    for k, (kind, t, _) in enumerate(toks):
        if kind == "op":
            depth = max(0, depth + (t in near_copy.OPEN) - (t in near_copy.CLOSE))
        elif kind == "id":
            starts = depth == 0 and (k == 0 or toks[k - 1][1] in ("\n", ";"))
            if starts and k + 1 < len(toks) and toks[k + 1][1] in ("<-", "<<-", "="):
                name = t.strip("`")
                out[name] = set()
            elif name is not None:
                out[name].add(t.strip("`"))
    return out


def r_names(text: str) -> set[str]:
    """The names an R file assigns at the top level, private ones included."""
    return set(_r_definitions(text))


def require_functions(project: Path, lang: str, writer: str) -> None:
    """Refuse a project's copy of the writer that lacks a function plain_tables or a driver calls, with what to copy
    from the kit's writer: those functions, and the names they use that the project's copy lacks too."""
    have = definitions(writer, (project / writer).read_text(encoding="utf-8", errors="replace"))
    lacks = [n for n in WRITER_FUNCTIONS if n not in have]
    if not lacks:
        return
    kits = definitions(WRITERS[lang], template_text(WRITERS[lang]))
    needed, todo = set(lacks), list(lacks)
    while todo:
        used = {n for n in kits[todo.pop()] if n in kits and n not in have} - needed
        needed |= used
        todo += used
    others = sorted(needed - set(lacks))
    also = f", with {listing(others, 'and')}, which they use" if others else ""
    raise KitError(f"{writer} has no {listing([f'{n}()' for n in lacks], 'or')}, which {PLAIN_TABLES[lang]} and the "
                   f"paper's drivers call: copy {'it' if len(lacks) == 1 else 'them'} into it from "
                   f"{TEMPLATES / WRITERS[lang]}{also}; commit it, then rerun add-tables")


def listing(words: list[str], last: str) -> str:
    """a, b and c."""
    return f" {last} ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


def r_clashes(project: Path, cfg: dict, targets: list[str]) -> list[str]:
    """The names the two files define that the project's own files in the R library define too."""
    mine = r_names(template_text(WRITERS["r"])) | r_names(template_text(PLAIN_TABLES["r"]))
    hits = []
    for folder in dict.fromkeys([*candidates(project, cfg, "r"), targets[0].rsplit("/", 1)[0]]):
        for p in sorted((project / folder).iterdir()):
            rel = f"{folder}/{p.name}"
            if p.is_file() and r_file(p.name) and rel not in targets:
                hits += [f"{rel}: {n}" for n in sorted(r_names(p.read_text(encoding="utf-8", errors="replace")) & mine)]
    return hits


def namespace_text(text: str, public: list[str]) -> str | None:
    """NAMESPACE with an export() line for each of these functions it lacks; None when it has them all or exports by
    pattern. A file roxygen wrote (its header, one directive per line) is laid out as roxygen writes it, so a later
    roxygen run leaves no diff; any other file gets the lines at its end."""
    if re.search(r"(?m)^\s*exportPattern\(", text):
        return None
    have = {name.strip().strip("\"'`") for inside in re.findall(r"\bexport\(([^)]*)\)", text, re.S)
            for name in inside.split(",")}
    new = [f"export({n})" for n in public if n not in have]
    if not new:
        return None
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    header = [line for line in lines if line.startswith("#")]
    directives = [line for line in lines if line.strip() and not line.startswith("#")]
    roxygen = bool(lines) and lines[0].startswith("# Generated by roxygen2") and \
        all(re.fullmatch(r"[A-Za-z0-9_.]+\([^()]*\)", d.strip()) for d in directives)
    if roxygen:
        return nl.join(header + [""] + sorted(set(directives + new))) + nl
    return text + ("" if not text or text.endswith(("\n", "\r")) else nl) + nl.join(new) + nl


def write_exact(path: Path, text: str) -> None:
    """Write the text as given: no newline translation on any platform."""
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def uncommitted(project: Path, rel: str) -> bool:
    return bool(git(project, "status", "--porcelain", "--", rel).strip())


def file_state(project: Path, rel: str, content: bytes) -> str:
    """new, current (as this kit's copy would be) or kept (it differs); a file of that name that isn't the kit's is
    refused."""
    path = project / rel
    if not (path.exists() or path.is_symlink()):
        return "new"
    if not path.is_file() or not scaffold.kits_file(path):
        raise KitError(f"{rel} already exists and is not the kit's file; rename or move it, then rerun add-tables")
    return "current" if path.read_bytes() == content else "kept"


def is_in_head(project: Path, rel: str) -> bool:
    """Whether the last commit has the file with the text it has on disk, whatever is staged."""
    return scaffold.in_head(project, rel) and \
        git(project, "rev-parse", f"HEAD:{rel}") == git(project, "hash-object", "--", rel)


def require_committed(project: Path, rel: str, why: str = "", note: str = INTERRUPTED) -> None:
    """Refuse a file that has an edit the last commit lacks: this command's commit would take it, or say that all is
    there while the repository lacks it."""
    if not scaffold.in_head(project, rel):                     # untracked or ignored: git status hides an ignored file
        problem, remedy = "is not in the last commit", "commit it"
    elif uncommitted(project, rel):
        problem, remedy = "has uncommitted changes", "commit or discard them"
    else:
        return
    raise KitError(f"{rel} {problem}{why}: {remedy}, then rerun add-tables{note}")


def index_entry(project: Path, rel: str) -> str:
    """The file's lines in git's index, as `git update-index --index-info` reads them; empty when it isn't there."""
    return git(project, "ls-files", "-s", "-z", "--", rel)


def files_now(project: Path, rels: list[str]) -> dict[str, tuple[bytes | None, str]]:
    """{file: (its bytes, or None without one; its lines in git's index)}, for put_back()."""
    return {rel: ((project / rel).read_bytes() if (project / rel).is_file() else None, index_entry(project, rel))
            for rel in rels}


def put_back(project: Path, before: dict[str, tuple[bytes | None, str]]) -> None:
    """Each file as files_now() read it, on disk and in git's index. No other file, staged or not, is touched."""
    for rel, (content, _) in before.items():
        path = project / rel
        if content is None:
            path.unlink(missing_ok=True)
        elif not path.is_file() or path.read_bytes() != content:
            path.write_bytes(content)
    for rel, (_, entry) in before.items():
        if index_entry(project, rel) != entry:
            git(project, "update-index", "--force-remove", "--", rel)
            subprocess.run(["git", "-C", str(project), "update-index", "-z", "--index-info"], input=entry, text=True,
                           capture_output=True, check=True)


def missing_settings(project: Path, stars: str | None, no_stars: bool) -> dict[str, tuple[str, list[str]]]:
    """{name: (value as written, its comment lines)} for the table settings analysis/params.yml lacks, once the whole
    style, the paper's own entries included, passes the two files' checks."""
    if not (project / kit_params.PIPELINE).is_file():
        raise KitError(f"{kit_params.PIPELINE} is missing; run scaffold.py add-params first")
    require_committed(project, str(kit_params.PIPELINE))
    if kit_params.foreign(project):
        raise KitError("; ".join(kit_params.foreign(project)))
    pipe, expl, problems = kit_params.load(project)
    if problems:
        raise KitError("fix the parameter files first: " + "; ".join(problems))
    in_explore = sorted(n for n in expl if n.startswith("table_"))
    if in_explore:
        raise KitError(f"{', '.join(in_explore)} {'is' if len(in_explore) == 1 else 'are'} in "
                       f"{kit_params.EXPLORE}; the table settings belong in {kit_params.PIPELINE} (move "
                       f"{'it' if len(in_explore) == 1 else 'them'} there, with approval)")
    have = [n for n in STARS if n in pipe]
    if len(have) == 1:
        missing = next(n for n in STARS if n not in pipe)
        raise KitError(f"{kit_params.PIPELINE} has {have[0]} but not {missing}; add it, with approval, then rerun")
    if have and (stars is not None or no_stars):
        raise KitError(f"{kit_params.PIPELINE} already sets the star rule; changing a parameter needs approval, so "
                       "edit it there instead of passing --stars or --no-stars")
    effect = style_in_effect()
    if stars is not None:
        effect |= parse_stars(stars)
    elif no_stars:
        effect |= {n: ("[]", [STAR_COMMENTS[n]]) for n in STARS}
    if not have and sum(n in effect for n in STARS) == 1:
        raise KitError(f"{personal_dir() / STYLE_FILE} sets only one of {' and '.join(STARS)}; set both, or neither")
    if not have and not all(n in effect for n in STARS):
        raise KitError("choose a star rule: --stars '<marker>:<threshold>,...' (as '*:0.1,**:0.05,***:0.01') or "
                       "--no-stars")
    settings = TABLE_SETTINGS + PLAIN_TABLE_SETTINGS
    check_style({n: pipe[n][0] if n in pipe else kit_params.parse_value(effect[n][0]) for n in settings})
    return {n: effect[n] for n in settings if n not in pipe}


def add_settings(params: Path, settings: dict[str, tuple[str, list[str]]]) -> None:
    """Append the settings, each under its comment, with the file's own line endings."""
    text = params.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in text else "\n"
    blocks = [nl.join((comment or [f"# {n}"]) + [f"{n}: {value}"]) for n, (value, comment) in settings.items()]
    end = "" if not text or text.endswith(("\n", "\r")) else nl
    write_exact(params, text + end + nl + SECTION + nl + nl + (nl + nl).join(blocks) + nl)


def cmd_add_tables(lang: str, project: Path, into: str | None = None, stars: str | None = None,
                   no_stars: bool = False) -> list[str]:
    """Add the two table files and the settings the project lacks, in one commit; the paths committed ([] if none)."""
    project = find_project(Path(os.path.abspath(project)))
    scaffold.require_toplevel(project)
    scaffold.refuse_hidden_tracked(project)
    cfg = load_config(project)
    if lang not in cfg["languages"]:
        raise KitError(f"languages in .claude/research.yml has no {lang}")
    if stars is not None and no_stars:
        raise KitError("give --stars or --no-stars, not both")
    folder = choose_folder(project, cfg, lang, into)
    scaffold.require_formatters(project, [lang])
    files = [f"{folder}/{name}" for name in (WRITERS[lang], PLAIN_TABLES[lang])]
    writer, plain = files
    content = {f: code_format.as_copied(project, f, template_text(f.rsplit("/", 1)[-1])).encode("utf-8") for f in files}
    state = {f: file_state(project, f, content[f]) for f in files}
    settings = missing_settings(project, stars, no_stars)
    if lang == "r" and (clashes := r_clashes(project, cfg, files)):
        raise KitError("the R library already defines names the kit's table files use (a folder library loads every "
                       f"file into one environment, so one would replace the other): {'; '.join(clashes)}; rename "
                       "the project's, then rerun add-tables")
    if state[writer] == "kept":
        require_functions(project, lang, writer)
    for f in files:
        if state[f] == "kept":
            why = f", and {PLAIN_TABLES[lang]} calls its functions" if f == writer else ""
            require_committed(project, f, why, "; to take this kit's copy instead, delete the file first")

    new = [f for f in files if state[f] == "new"]
    added = [f for f in files if f in new or (state[f] == "current" and not is_in_head(project, f))]
    namespace = None
    if folder == "pkg/r/R" and (project / NAMESPACE).is_file():
        require_committed(project, NAMESPACE)
        public = [n for f in files for n in r_names(template_text(f.rsplit("/", 1)[-1])) & r_names(
            content[f].decode("utf-8") if f in new else (project / f).read_text(encoding="utf-8", errors="replace"))
            if not n.startswith(".")]
        namespace = namespace_text((project / NAMESPACE).read_bytes().decode("utf-8"), sorted(public))
    own = added + ([str(kit_params.PIPELINE)] if settings else []) + ([NAMESPACE] if namespace is not None else [])
    for f in files:
        if state[f] == "kept":
            print(f"add-tables: kept {f}: it differs from this kit's copy (an older kit, or the project's edits); to "
                  "take this kit's copy, delete it and rerun")
        elif f in added and f not in new:
            print(f"add-tables: {f} is this kit's copy, and the last commit doesn't have it: it goes into this one")
        elif state[f] == "current":
            print(f"add-tables: {f} is current")
    if not own:
        print("add-tables: both files and their settings are all there; nothing was changed")
        notes(project, lang, folder)
        return []
    scaffold.refuse_ignored(project, own)
    scaffold.require_slides_gate_passing(project, cfg)

    orig = git(project, "rev-parse", "HEAD").strip()
    before = files_now(project, own)
    try:
        for f in new:
            (project / f).parent.mkdir(parents=True, exist_ok=True)
            (project / f).write_bytes(content[f])
        if settings:
            add_settings(project / kit_params.PIPELINE, settings)
        if namespace is not None:
            write_exact(project / NAMESPACE, namespace)
        git(project, "add", "--", *own)
        changed = git(project, "diff", "--cached", "--name-only", "HEAD", "--", *own).strip()
        if changed:
            git(project, "commit", "-q", "-m", commit_message(added, bool(settings)), "--", *own)
    except BaseException as e:
        err = str(e) or type(e).__name__
        head = git(project, "rev-parse", "HEAD").strip()
        if head != orig:
            raise KitError(f"{err}; the commit {head[:7]} is there, so nothing was rolled back") from None
        put_back(project, before)
        if isinstance(e, (KitError, OSError)):
            raise KitError(f"{err}\nadd-tables: rolled back; nothing was changed. Fix what the message above names, "
                           "then rerun add-tables") from None
        raise
    if not changed:                                        # a deleted file whose text in the last commit is this kit's
        print(f"add-tables: put back {', '.join(added)}, as it is in the last commit")
        notes(project, lang, folder)
        return []
    sha = git(project, "rev-parse", "HEAD").strip()
    print(f"add-tables: committed {sha[:7]} in {project} (not pushed): {', '.join(own)}")
    if settings:
        print(f"add-tables: added {len(settings)} table setting{'s' if len(settings) != 1 else ''} to "
              f"{kit_params.PIPELINE}: {', '.join(settings)}")
    notes(project, lang, folder)
    if plain in added:
        print(f"add-tables: the commit check now refuses new table LaTeX in the project's {scaffold.LANG_NAMES[lang]} "
              "code outside these two files; table code that was there before may stay")
    return own


def commit_message(added: list[str], settings: bool) -> str:
    if added:
        names = ", ".join(f.rsplit("/", 1)[-1] for f in added)
        return f"Add the kit's table files{' and their settings' if settings else ''}: {names} (research-kit)"
    return f"Add what the kit's table files need in {kit_params.PIPELINE if settings else NAMESPACE} (research-kit)"


def notes(project: Path, lang: str, folder: str) -> None:
    """What the project does with the files: how R or Python loads them, which functions a table's code calls, and what
    the manuscript needs."""
    if folder == "pkg/r/R":
        print('add-tables: R loads the installed package: run renv::install("./pkg/r") and renv::snapshot()')
    elif lang == "r" and not (project / folder / "load.R").is_file():
        both = f'source("{folder}/{WRITERS["r"]}") and source("{folder}/{PLAIN_TABLES["r"]}")'
        print(f"add-tables: {folder} has no load.R: run scaffold.py add-loader {folder}, or {both} in the scripts "
              "that write tables")
    elif lang == "python" and not folder.startswith("pkg/"):
        print(f"add-tables: import {folder}/{PLAIN_TABLES['python']} the way the project imports its library")
    assign = "<-" if lang == "r" else "="
    print("add-tables: a library function returns plain_table(), with layout_column(), layout_row() and layout_form() "
          "for its layout and table_label(name, param) for the paper's labels (label_<key> in analysis/params.yml); "
          f"its driver calls style {assign} plain_table_style(param, param_path), then write_plain_table(table, path, "
          "style)")
    print("add-tables: the manuscript needs \\input{tables/table_commands} once in its preamble, for \\tabnotes and "
          "\\starlegend; write_plain_table() writes that file beside the tables")
    numbers = kit_params.load(project)[0]["table_numbers_folder"][0]
    if numbers and git(project, "check-ignore", "--no-index", "--", f"{numbers}/table.csv", check=False).strip():
        print(f"add-tables: git ignores {numbers} (table_numbers_folder in {kit_params.PIPELINE}), so the tables' "
              "plain numbers would not be committed: add an exception to the ignore rule, or name another folder there")
