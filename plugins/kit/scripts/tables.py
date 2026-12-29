#!/usr/bin/env python3
"""Render one paper table to images with the manuscript's own preamble, to look at it (tables spec section 7).

  tables.py render --project P --out DIR [--main FILE] [--engine auto|pdflatex|xelatex|lualatex] <table>

<table> is a name (<table>.tex in the paper's tables folder) or a path to a .tex file. The manuscript is the paper's
root file (\\documentclass and \\begin{document}; not subfiles or standalone) that inputs the table; for a new table,
the root that inputs numbers.tex and the most tables. --main names it (a path in the paper clone) when that isn't
one file. The engine is the manuscript's % !TEX program line, else the clone's latexmkrc, else lualatex for a
preamble with \\directlua or luacode and xelatex for one that loads fontspec, else pdflatex.

A path may be a draft float in a scratch folder: its caption, the \\input of its table (as the manuscript writes it) and
its notes. When the preamble defines neither \\tabnotes nor \\starlegend, the wrapper has the text of the
table_commands.tex that write_plain_table() writes beside a table, and a warning says that the manuscript doesn't load
the file. The file is the one beside a table the draft inputs, else beside the draft itself, else in the paper's tables
folder.

The wrapper in DIR holds the manuscript's preamble with endfloat disabled, an empty page style and the table. It
compiles without shell escape from the manuscript's folder, with that folder and the clone's root on TEXINPUTS,
and each page becomes DIR/<table>-<page>.png; it warns when there is more than one page or the table is taller than
the page. Citations and cross-references print as ? and ??, since no BibTeX runs. Nothing is written in the
project or the clone: DIR may not be inside either.
Exit: 0 images written, 2 error (no engine, no table, no manuscript or several, a failed compile).
"""
from __future__ import annotations

import argparse
import os
import posixpath
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lint_numbers  # noqa: E402
import lint_tables  # noqa: E402
import pipeline  # noqa: E402
from check_bib import DEF_RE, INPUT_RE  # noqa: E402
from kitlib import KitError, find_project, load_config, paper_folders  # noqa: E402

ENGINES = ("pdflatex", "xelatex", "lualatex")
MAGIC = re.compile(r"^\s*%\s*!\s*TEX\s+(?:TS-)?program\s*=\s*([A-Za-z]+)", re.I | re.M)
MAGIC_LINES = 20                     # literal: where a % !TEX program line is looked for
PDF_MODE = re.compile(r"^\s*\$pdf_mode\s*=\s*(\d)", re.M)
LATEXMK_ENGINES = {"1": "pdflatex", "4": "lualatex", "5": "xelatex"}
CLASS = re.compile(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{\s*([^}\s]+)\s*\}")
LUA = re.compile(r"\\directlua\b|\{luacode\*?\}|\{luacode\}")
FONTSPEC = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{[^}]*\b(?:fontspec|unicode-math)\b[^}]*\}")
PACKAGES = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
DEPTH = 10                           # literal: how deep the preamble's own files are followed
NOT_ROOTS = ("subfiles", "standalone")
DPI = "150"                          # literal: image resolution for looking at a table
TIMEOUT = 300                        # literal: seconds one compile may take
RERUN = re.compile(r"Rerun to get|Table widths have changed|Rerun LaTeX")
UNSAFE = re.compile(r"[%#{}\\~^$&]")
COMMANDS = re.compile(r"\\(?:tabnotes|starlegend)(?![A-Za-z])")     # what table_commands.tex defines
INPUT_COMMANDS = re.compile(r"\\(?:input|include)\b[^\n]*\btable_commands\b")   # a manuscript that loads the file
LOADED = "kit render: table commands defined"                      # the log's line when the wrapper defines them
MISSING = "kit render: not defined: "                              # its line for a command the preamble doesn't define
UNDEFINED = re.compile(r"^! Undefined control sequence\.\n.*(\\[A-Za-z]+)[ \t]*$", re.M)
TOO_TALL = re.compile(r"Float too large for page by ([\d.]+pt)")


def paper_of(project: Path, cfg: dict) -> Path:
    paper = (project / cfg["paper_dir"]).resolve()
    if not paper.is_dir():
        raise KitError(f"no paper clone at {paper}: attach the paper first (scaffold.py attach-paper)")
    return paper


def inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def table_file(name: str, project: Path, cfg: dict, paper: Path) -> Path:
    """A table name (in the tables folder) or a path to a .tex file, resolved."""
    folder = paper_folders(project, cfg, paper)[-1]
    if name.endswith(".tex") or "/" in name or os.sep in name:
        p = Path(name).expanduser()
        p = (p if p.is_absolute() else Path.cwd() / p).resolve()
        if not p.is_file() and "/" not in name and os.sep not in name:
            p = folder / name                 # effects.tex: the tables folder's file, when the current folder has none
    else:
        p = folder / f"{name}.tex"
    if not p.is_file():
        raise KitError(f"no table {p}")
    return p


def roots(src: lint_tables.Source, globs: list[str]) -> list[str]:
    """The paper's root files: \\documentclass and \\begin{document} outside comments, not subfiles or standalone."""
    out = []
    for rel in sorted({r for g in globs for r in src.glob(g)}):
        text = src.read(rel)
        cls = CLASS.search(lint_tables.without_comments(text))
        if cls and cls.group(1) not in NOT_ROOTS and lint_numbers._document_body(text) is not None:
            out.append(rel)
    return out


def manuscript(project: Path, cfg: dict, paper: Path, table: Path, main: str | None) -> Path:
    if main is not None:
        p = Path(main).expanduser()
        p = (p if p.is_absolute() else paper / p).resolve()
        if not p.is_file():
            raise KitError(f"--main: no file {p}")
        return p
    src = lint_tables.Source(paper)
    globs = list(cfg["lint"]["paper"]["globs"])
    cands = roots(src, globs)
    if not cands:
        raise KitError(f"no manuscript: no file matching lint.paper.globs {globs} has \\documentclass and "
                       "\\begin{document}; name the manuscript with --main")
    docs = {doc.files[0]: doc for doc in lint_tables._documents(src, globs) if doc.files[0] in cands}
    tables = paper_folders(project, cfg, paper)[-1].relative_to(paper).as_posix()
    numbers = (project / cfg["numbers_tex"]).resolve().relative_to(paper).as_posix()
    rel = table.relative_to(paper).as_posix() if inside(table, paper) else None
    pool = [r for r in cands if rel in docs[r].files] or [r for r in cands if numbers in docs[r].files] or cands
    count = {r: len({f for f in docs[r].files if posixpath.dirname(f) == tables}) for r in pool}
    best = [r for r in pool if count[r] == max(count.values())]
    if len(best) > 1:
        raise KitError(f"several manuscripts could hold this table ({', '.join(best)}): name one with --main")
    return paper / best[0]


def preamble_files(preamble: str, here: Path, paper: Path) -> str:
    """The preamble with the text of the files it inputs and the clone's own packages (.sty) appended, so an engine
    signal in a preamble file or a local style is seen."""
    out, seen, todo = [preamble], set(), [(preamble, 0)]
    while todo:
        text, depth = todo.pop()
        plain = lint_tables.without_comments(text)
        names = [((m.group(1) or m.group(2)).strip(), ".tex") for m in INPUT_RE.finditer(plain)]
        names += [(n.strip(), ".sty") for m in PACKAGES.finditer(plain) for n in m.group(1).split(",")]
        for name, ext in names:
            for d in (here, paper):
                f = next((c for c in (d / name, d / f"{name}{ext}") if c.is_file()), None)
                if f is not None and f.resolve() not in seen and depth < DEPTH:
                    seen.add(f.resolve())
                    body = f.read_text(encoding="utf-8", errors="replace")
                    out.append(body)
                    todo.append((body, depth + 1))
                    break
    return "\n".join(out)


def latexmk_mode(rc: Path) -> str | None:
    """The engine a latexmkrc sets: its last uncommented $pdf_mode."""
    text = "\n".join(line.split("#", 1)[0] for line in rc.read_text(encoding="utf-8", errors="replace").splitlines())
    modes = [m.group(1) for m in PDF_MODE.finditer(text) if m.group(1) in LATEXMK_ENGINES]
    return LATEXMK_ENGINES[modes[-1]] if modes else None


def engine_of(choice: str, text: str, preamble: str, paper: Path, here: Path | None = None) -> str:
    if choice != "auto":
        return choice
    m = MAGIC.search("\n".join(text.splitlines()[:MAGIC_LINES]))
    if m:
        name = m.group(1).lower()
        if name not in ENGINES:
            raise KitError(f"the manuscript's % !TEX program is {m.group(1)}: name one of {', '.join(ENGINES)} "
                           "with --engine")
        return name
    for rc in (paper / "latexmkrc", paper / ".latexmkrc"):
        if rc.is_file() and (mode := latexmk_mode(rc)):
            return mode
    plain = lint_tables.without_comments(preamble_files(preamble, here or paper, paper))
    if LUA.search(plain):
        return "lualatex"
    if FONTSPEC.search(plain):
        return "xelatex"
    return "pdflatex"


def pages(out: Path, stem: str) -> list[Path]:
    """The page images of one table in `out`, in page order (pdftoppm pads the numbers from ten pages)."""
    found = [(int(m.group(1)), p) for p in out.glob("*.png") if (m := re.fullmatch(re.escape(stem) + r"-(\d+)\.png",
                                                                                  p.name))]
    return [p for _, p in sorted(found)]


def first_error(log: Path) -> str:
    if not log.is_file():
        return "no log written"
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("!"):
            where = next((x.strip() for x in lines[i + 1:i + 8] if re.match(r"l\.\d+", x)), "")
            return " ".join(t for t in (line, where) if t)
    return "no error line in the log"


def inputs_of(table: Path, preamble: str, here: Path, paper: Path) -> list[Path]:
    """The files a table's file inputs, found as LaTeX finds them (from the manuscript's folder, then the clone's root),
    with a path macro of the preamble (\\papertables in a talk) written out."""
    macros = dict(DEF_RE.findall(preamble_files(preamble, here, paper)))
    plain, out = lint_tables.without_comments(table.read_text(encoding="utf-8", errors="replace")), []
    for m in INPUT_RE.finditer(plain):
        name = re.sub(r"\\([A-Za-z]+)", lambda d: macros.get(d.group(1), d.group(0)), m.group(1) or m.group(2)).strip()
        out += [f for d in (here, paper) for f in (d / f"{name}.tex", d / name) if f.is_file()][:1]
    return out


def undefined_command(log: Path, ms: Path, table: Path, load: str) -> str | None:
    """What to do when the compile stopped at \\tabnotes or \\starlegend; None when it stopped elsewhere. load: the
    \\input name of the commands file, from the manuscript."""
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    m = UNDEFINED.search(text)
    if not m or not COMMANDS.fullmatch(missing := m.group(1)):
        return None
    other = "\\starlegend" if missing == "\\tabnotes" else "\\tabnotes"
    if MISSING + other[1:] not in text:
        return (f"{ms.name} defines {other} but not {missing}, which {table.name} uses: write {missing} beside "
                f"{other}, or take {other} out and have the preamble \\input{{{load}}}, which defines both")
    return (f"{ms.name} doesn't define {missing}, which {table.name} uses, and no {pipeline.COMMANDS_FILE} that "
            f"{pipeline.TABLE_CALL}() wrote, which defines it, is beside the table or in the tables folder: run the "
            f"script that writes the table, or define {missing} in the preamble")


def render(project: Path, out: Path, name: str, main: str | None = None, engine: str = "auto") \
        -> tuple[list[Path], list[str]]:
    """The page images, and warnings about what they may not show."""
    cfg = load_config(project)
    paper = paper_of(project, cfg)
    out = out.expanduser().resolve()
    for folder, what in ((paper, "the paper clone"), (project.resolve(), "the project")):
        if inside(out, folder):
            raise KitError(f"--out {out} is inside {what}: render writes only outside it")
    table = table_file(name, project, cfg, paper)
    if UNSAFE.search(table.as_posix()):
        raise KitError(f"{table}: a path with TeX's special characters can't be \\input; copy the table elsewhere")
    ms = manuscript(project, cfg, paper, table, main)
    try:
        text = ms.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise KitError(f"{ms}: not valid UTF-8") from None
    body = lint_numbers._document_body(text)
    if body is None:
        raise KitError(f"{ms}: no \\begin{{document}}")
    preamble = text[:body[0]]
    loads = INPUT_COMMANDS.search(lint_tables.without_comments(text))
    folder = paper_folders(project, cfg, paper)[-1]
    inputs = inputs_of(table, preamble, ms.parent, paper)
    beside = [*(f.parent for f in inputs), table.parent, folder]
    commands = next((d / pipeline.COMMANDS_FILE for d in beside
                     if pipeline.is_commands_file(d / pipeline.COMMANDS_FILE)), None)
    # after \\begin{document}, where what the preamble leaves for it is defined too
    load = ""
    uses = any(COMMANDS.search(lint_tables.without_comments(f.read_text(encoding="utf-8", errors="replace")))
               for f in (table, *inputs))
    if uses:
        load = "".join(f"\\ifdefined\\{c}\\else\\typeout{{{MISSING}{c}}}\\fi\n" for c in ("tabnotes", "starlegend"))
    if commands is not None:
        load += ("\\ifdefined\\tabnotes\\else\\ifdefined\\starlegend\\else\\typeout{" + LOADED + "}\n"
                 + commands.read_text(encoding="utf-8").rstrip("\n") + "\n\\fi\\fi\n")
    # the name the manuscript inputs it by: a draft outside the clone gets its file in the tables folder
    at = commands.resolve() if commands is not None and inside(commands.resolve(), paper) else \
        folder / pipeline.COMMANDS_FILE
    load_name = Path(os.path.relpath(at, ms.parent)).with_suffix("").as_posix()
    program = engine_of(engine, text, preamble, paper, ms.parent)
    if shutil.which(program) is None:
        raise KitError(f"no {program} on PATH")
    out.mkdir(parents=True, exist_ok=True)
    stem = table.stem
    job = f"render-{stem}"
    for old in [*pages(out, stem), out / f"{job}.pdf", out / f"{job}-crop.pdf"]:
        old.unlink(missing_ok=True)
    path = table.as_posix()
    (out / f"{job}.tex").write_text(
        "\\PassOptionsToPackage{disable}{endfloat}\n" + preamble.rstrip("\n") + "\n\\begin{document}\n"
        "\\pagestyle{empty}\n" + load + "\\input{" + (f'"{path}"' if " " in path else path)
        + "}\n\\end{document}\n", encoding="utf-8")
    old = os.environ.get("TEXINPUTS", "").strip(os.pathsep)
    env = dict(os.environ, TEXINPUTS=os.pathsep.join([str(ms.parent), str(paper), *([old] if old else []), ""]),
               MISSFONT_LOG=str(out / "missfont.log"))   # kpathsea writes it in the current folder otherwise
    cmd = [program, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", f"-output-directory={out}",
           str(out / f"{job}.tex")]
    log = out / f"{job}.log"
    for _ in range(2):                # a second pass when LaTeX asks for one (longtable's column widths)
        try:
            done = subprocess.run(cmd, cwd=ms.parent, env=env, capture_output=True, text=True, errors="replace",
                                  timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise KitError(f"{program} ran past {TIMEOUT} seconds (log: {log})") from None
        pdf = out / f"{job}.pdf"
        if done.returncode != 0 or not pdf.is_file():
            hint = undefined_command(log, ms, table, load_name)
            if hint is None and engine == "auto":
                hint = "if the paper compiles with another engine (Overleaf's setting), pass --engine"
            raise KitError(f"{program} failed: {first_error(log)} (log: {log})" + (f"; {hint}" if hint else ""))
        if not (log.is_file() and RERUN.search(log.read_text(encoding="utf-8", errors="replace"))):
            break
    if shutil.which("pdfcrop"):
        crop = subprocess.run(["pdfcrop", pdf.name, f"{job}-crop.pdf"], cwd=out, capture_output=True, text=True,
                              errors="replace", timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        if crop.returncode == 0 and (out / f"{job}-crop.pdf").is_file():
            pdf = out / f"{job}-crop.pdf"
    if shutil.which("pdftoppm") is None:
        raise KitError(f"no pdftoppm on PATH (poppler-utils) to make images of {pdf}")
    done = subprocess.run(["pdftoppm", "-png", "-r", DPI, pdf.name, stem], cwd=out, capture_output=True, text=True,
                          errors="replace", timeout=TIMEOUT, stdin=subprocess.DEVNULL)
    images = pages(out, stem)
    if done.returncode != 0 or not images:
        raise KitError(f"pdftoppm made no image of {pdf}: {done.stderr.strip()}")
    warnings = [f"{len(images)} pages: a long table, or a float the preamble sends to the end; look at each"] \
        if len(images) > 1 else []
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    warnings += [f"the table is taller than the page by {m.group(1)}: the image cuts it off (a smaller font, a "
                 "landscape page, or a split)" for m in TOO_TALL.finditer(text)]
    if LOADED in text and uses and not loads:
        warnings.append(f"{ms.name} doesn't load {pipeline.COMMANDS_FILE}, which defines \\tabnotes and "
                        f"\\starlegend: this image has them, but {ms.name} won't compile with this table until its "
                        f"preamble has \\input{{{load_name}}}")
    return images, warnings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render a table to images with the manuscript's preamble")
    r.add_argument("--project", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True, help="a folder outside the project and the paper clone")
    r.add_argument("--main", help="the manuscript, a path in the paper clone")
    r.add_argument("--engine", choices=("auto", *ENGINES), default="auto")
    r.add_argument("table", help="a name in the paper's tables folder, or a path to a .tex file")
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        images, warnings = render(project, a.out, a.table, a.main, a.engine)
    except KitError as e:
        print(f"tables.py: ERROR: {e}", file=sys.stderr)
        return 2
    for p in images:
        print(p)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
