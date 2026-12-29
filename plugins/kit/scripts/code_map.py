#!/usr/bin/env python3
"""Map a project's shared code and parameters, and where scripts go around them (code spec section 4).

  code_map.py --project P                the map: the summary, the library's functions and the parameters
  code_map.py --project P --files F ... [--base REV]
                                         the checks on these files: typed values on the lines changed
                                         since REV (default HEAD; none: whole files), repeats, near copies,
                                         paper outputs with several writers, and direct reads of the library's
                                         data
  code_map.py --project P --all          every list for the whole project

Caller counts, parameter users and writers are found by text, not by running the code. A label (label_<key> or
texlabel_<key>, tables spec section 4.2) is used where its variable's name is quoted, or is an item of a list
parameter, the key computed by the table writer's label_key(); the map counts labels on one line and --all lists
them. Nothing is saved.
Exit: 0 report printed, 2 config or project error.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frozen  # noqa: E402
import inputs  # noqa: E402
import kit_params  # noqa: E402
import lint_code  # noqa: E402
import near_copy  # noqa: E402
import pipeline  # noqa: E402
from code_scan import (CALL, CODE_SUFFIXES, ENTRY_POINTS, classify, code_files, kits_reader,  # noqa: E402
                       library_folders, git_names, lines_of, literals, parse_python, py_functions, r_functions,
                       split_comment)
from kitlib import CONFIG_REL, KitError, find_project, load_config  # noqa: E402

REPEAT_LINES = 6
LEVELS = near_copy.BLOCK + near_copy.LIST          # what the map lists; the gate blocks at near_copy.BLOCK
TRIVIAL = re.compile(r"[\s{}()\[\],;]*")
DATA_EXT = re.compile(r"\.(csv|tsv|txt|parquet|feather|rds|rda|rdata|dta|xls|xlsx|json|pkl|pickle|sqlite|db|gz|"
                      r"zip)$", re.I)
READER = re.compile(r"(?<![\w.])(?:read\.csv|read\.table|read\.dta|read_csv|read_tsv|read_delim|fread|readRDS|"
                    r"read_rds|read_parquet|read_feather|read_dta|read_sav|read_excel|open_dataset|"
                    r"(?:pd\.|pandas\.)?read_(?:csv|parquet|feather|stata|excel|pickle|json|table|fwf|spss|hdf|sas)|"
                    r"pq\.read_table|np\.load|pickle\.load)\s*\(")


LABELS = ("label_", "texlabel_")


def is_label(name: str) -> bool:
    return name.startswith(LABELS)


@functools.lru_cache(maxsize=1)
def label_key():
    """The table writer template's own label_key(), so the map and the writers map names alike."""
    import tables_add
    return tables_add.writer_module().label_key


def label_uses(users: dict, lits: dict, params: dict) -> None:
    """Add the files that use each label: a quoted name whose key has one, or the users of a list parameter that
    holds the name."""
    known = {n for n in params if is_label(n)}
    if not known:
        return

    def labels_of(name) -> list[str]:
        try:
            key = label_key()(name)
        except (TypeError, ValueError):
            return []
        return [n for n in (f"label_{key}", f"texlabel_{key}") if n in known]
    for f, found in lits.items():
        for _, s in found:
            for n in labels_of(s):
                users.setdefault(n, set()).add(f)
    for name, (value, *_) in params.items():
        if isinstance(value, list) and not is_label(name):
            for item in value:
                if isinstance(item, str):
                    for n in labels_of(item):
                        users.setdefault(n, set()).update(users.get(name, ()))


def significant(lines: list[str]) -> list[tuple[int, str]]:
    out = []
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if s and not s.startswith("#") and not TRIVIAL.fullmatch(s):
            out.append((n, re.sub(r"\s+", " ", s)))
    return out


def _pair_runs(windows: dict) -> list:
    """Pairs of matching runs of windows: ((file, first, last), (file, first, last)). Windows that overlap
    themselves within one file are left out."""
    diagonals = defaultdict(set)
    for locs in windows.values():
        locs = sorted(set(locs))
        for i in range(len(locs)):
            for j in range(i + 1, len(locs)):
                (fa, ka), (fb, kb) = locs[i], locs[j]
                if not (fa == fb and kb - ka < REPEAT_LINES):
                    diagonals[(fa, fb, kb - ka)].add(ka)
    out = []
    for (fa, fb, off), ks in diagonals.items():
        ks = sorted(ks)
        start = prev = ks[0]
        for k in ks[1:] + [None]:
            if k is not None and k == prev + 1:
                prev = k
                continue
            out.append(((fa, start, prev), (fb, start + off, prev + off)))
            if k is not None:
                start = prev = k
    return out


def _clusters(pairs: list) -> list[set]:
    """Groups runs that share an identical span into one repeated block."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in pairs:
        parent[find(a)] = find(b)
    groups = defaultdict(set)
    for x in parent:
        groups[find(x)].add(x)
    return list(groups.values())


def block_repeats(sigs: dict[str, list[tuple[int, str]]], classes: dict[str, str]) -> list[dict]:
    """Repeated blocks of code; archived code isn't tracked."""
    windows = defaultdict(list)
    for f, sig in sigs.items():
        if classes[f] == "archive":
            continue
        for k in range(len(sig) - REPEAT_LINES + 1):
            chunk = "\n".join(s for _, s in sig[k:k + REPEAT_LINES])
            windows[hashlib.sha1(chunk.encode()).hexdigest()].append((f, k))
    windows = {h: locs for h, locs in windows.items() if len(locs) > 1}
    blocks = []
    for group in _clusters(_pair_runs(windows)):
        spans = sorted((f, sigs[f][a][0], sigs[f][z + REPEAT_LINES - 1][0]) for f, a, z in group)
        blocks.append({"spans": spans, "size": max(z - a for _, a, z in group) + REPEAT_LINES,
                       "classes": {classes[f] for f, _, _ in spans}})
    blocks.sort(key=lambda b: (not ({"library", "pipeline"} & b["classes"]), -b["size"], b["spans"]))
    return blocks


def output_writers(project: Path, cfg: dict, lits: dict[str, list[tuple[int, str]]], params: dict,
                   users: dict, included, counted: set | None = None) -> dict | None:
    """The paper's results whose name appears in two or more files: as a string literal, or as the value of a
    parameter those files read. included: pipeline.paper_included's results (None: no paper folder); lits and
    users hold no tests or archived files; counted: the files that may count (with a run-all, the files the
    pipeline runs and explore files), None: all. Each by its path in the paper folder, or from the project root
    outside it. Not the commands file, which every script that calls write_plain_table() writes."""
    if included is None:
        return None
    if counted is not None:
        lits = {f: found for f, found in lits.items() if f in counted}
        users = {name: set(fs) & counted for name, fs in users.items()}
    paper = (project / cfg["paper_dir"]).resolve()
    tails = {f: {t for _, s in found for t in (s, s.rsplit("/", 1)[-1])} for f, found in lits.items()}
    named = [(name, v.rsplit("/", 1)[-1]) for name, (v, *_) in params.items() if isinstance(v, str) and
             not is_label(name)]
    out = {}
    for x in included.files:
        if x.rel is None or x.commands:           # outside the project and the paper folder
            continue
        p = x.path
        who = {f for f, t in tails.items() if p.name in t or p.stem in t}
        who |= {f for name, tail in named if tail in (p.name, p.stem) for f in users.get(name, ())}
        if len(who) > 1:
            out[p.relative_to(paper).as_posix() if paper in p.parents else x.rel] = sorted(who)
    return out


def build(project: Path, near: str | None = None) -> dict:
    """Everything the reports need. Near copies only when asked: "files" reads every function for the changed
    files' comparisons, and "all" also groups them, which compares every pair."""
    cfg = load_config(project)
    library = library_folders(project, cfg)
    files, ignored = code_files(project, cfg, library)
    classes = {f: classify(f, library) for f in files}
    pipe, expl, param_problems = kit_params.load(project)
    data_params = {n for n, (v, _, _) in pipe.items() if isinstance(v, str) and DATA_EXT.search(v)}
    funcs, outside, unparsed = [], {}, []
    calls, lits, sigs, defs = defaultdict(set), {}, {}, defaultdict(set)
    users, reads, passed, loader_files = defaultdict(set), [], [], set()
    kit_words = set()                             # the kit's plain_tables files, whose quoted words name no result
    bodies = []                                   # (class, function) for the near-copy lists
    for f in files:
        cls = classes[f]
        if cls == "test":
            continue
        text = (project / f).read_text(encoding="utf-8", errors="replace")
        lines = lines_of(text)
        if f.endswith(".py"):
            tree = parse_python(text)
            if tree is None:
                unparsed.append(f)
            fs = py_functions(f, tree) if tree is not None else []
        else:
            fs = r_functions(f, lines)
        sigs[f] = significant(lines)
        if cls == "archive":
            continue
        if kits_reader(f, text):
            fs = []                           # the kit's param() reader; a project's own file of that name is code
        elif near:
            bodies += [(cls, b) for b in near_copy.bodies(f, text)]
        if cls == "library":
            funcs += fs
        elif not pipeline.is_run_all(f, cfg):   # a run-all may keep a small step-runner, as the gate allows
            names = [x.name for x in fs if x.name not in ENTRY_POINTS]
            if names:
                outside[f] = names
        for x in fs:
            if x.name not in ENTRY_POINTS:
                defs[x.name].add(f)
        code_lines = [split_comment(line)[0] for line in lines]
        lits[f] = [(n, s) for n, c in enumerate(code_lines, 1) for s in literals(c)]
        if pipeline.kits_plain_tables(f, text):
            kit_words.add(f)
        by_line = defaultdict(set)
        for n, name in lint_code.param_calls(f, text):
            by_line[n].add(name)
            users[name].add(f)
        if lint_code.reads_params_by_name(f, text):   # a quoted name it may pass to param() counts as a use
            for _, s in lits[f]:
                if s in pipe or s in expl:
                    users[s].add(f)
        for n, c in enumerate(code_lines, 1):
            names = {x for name in CALL.findall(c) for x in (name, name.rsplit(".", 1)[-1])}
            calls[f].update(names)
            if cls == "library" and READER.search(c):
                loader_files.add(f)
            if cls != "library" and by_line[n] & data_params:
                passed.append((names, by_line[n] & data_params))
            if cls != "library" and READER.search(c) and (hit := sorted(by_line[n] & data_params)):
                reads.append((f, n, hit))     # kept below only for data the library itself loads
    label_uses(users, lits, {**pipe, **expl})
    callers = {fn.name: sum(1 for f in calls if f != fn.file and fn.name in calls[f]) for fn in funcs}
    # the library's data: what it reads with param(), or what scripts pass to its loaders (a package can't
    # call param(), so its loaders take the path as an argument); a helper that only writes doesn't count
    library_names = {fn.name for fn in funcs if fn.file in loader_files}
    library_data = {n for n in data_params if any(classes[f] == "library" for f in users[n])}
    library_data |= {n for names, used in passed if names & library_names for n in used}
    reads = [(f, n, hit) for f, n, names in reads if (hit := sorted(set(names) & library_data))]
    name_repeats = sorted(((n, sorted(fs)) for n, fs in defs.items() if len(fs) > 1),
                          key=lambda x: (not ({"library", "pipeline"} & {classes[f] for f in x[1]}), x[0]))
    blocks = block_repeats(sigs, classes)
    params = {**{n: (*v, "pipeline") for n, v in pipe.items()}, **{n: (*v, "explore") for n, v in expl.items()}}
    plain = lambda ps: {n: v for n, (v, *_) in ps.items() if isinstance(v, str) and not is_label(n)}  # noqa: E731
    core = [b for cls, b in bodies if cls in ("library", "pipeline")]
    groups = _clusters([(a, b) for _, a, b in near_copy.pairs(core, LEVELS)]) if near == "all" else None
    paper = project / cfg["paper_dir"]           # the manuscript, walked once for both paper sections
    included = pipeline.paper_included(project, cfg, paper) if paper.is_dir() else None
    pl = pipeline_report(project, cfg, library, plain(params), plain(pipe), None if included is None else included.doc)
    g = pl["graph"]                              # with a run-all, a result's writers are pipeline or explore files
    counted = None if g is None else {f for f in lits if f in g.run or classes[f] == "explore"}
    return {"library": library, "ignored": ignored, "classes": classes, "funcs": funcs, "callers": callers,
            "params": params,
            "param_problems": param_problems, "foreign": kit_params.foreign(project), "users": users,
            "outside": outside,
            "name_repeats": name_repeats, "blocks": blocks,
            "bodies": bodies, "core": core, "near": None if groups is None else sorted(groups, key=lambda g: (
                not any(classes[b.file] == "library" for b in g), -len(g), min((b.file, b.line) for b in g))),
            "writers": output_writers(project, cfg, {f: x for f, x in lits.items() if f not in kit_words}, params,
                                      users, included, counted), "reads": reads,
            "unparsed": unparsed, "pipeline": pl}


def pipeline_report(project: Path, cfg: dict, library: list[str], params: dict[str, str],
                    pipe_params: dict[str, str], doc=None) -> dict:
    """What the pipeline runs, the files it reads but doesn't make, and the frozen and input entries to check;
    and its graph (None with no run-all). params: the pipeline's and explore parameters; pipe_params: the
    pipeline's own, which decide the paper's results' writers as in the release audit; doc: the manuscript, when
    already read."""
    names = [f for f in git_names(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
             if (project / f).is_file()]
    files = pipeline.code_files(names, cfg)
    out = {"run": None, "unmade": [], "paper": [], "missing": [f for f in cfg.get("run_all", [])
                                                                if not (project / f).is_file()],
           "frozen": None if not (project / frozen.FROZEN).is_file() else 0, "frozen_problems": [],
           "frozen_error": None, "inputs": None, "input_problems": [], "input_error": None, "run_all_rules": [],
           "graph": None}
    declared, found_inputs = [], []              # the declared inputs' paths, as params.yml writes them
    if (project / inputs.MANIFEST).is_file():
        try:
            found_inputs = found = inputs.load(project)[0]
            out["inputs"] = len(found)
            pipe = {n: (v, 0, "") for n, v in params.items()}
            out["input_problems"] = [f"{p} (analysis/inputs.yml)" for p in
                                     inputs.problems(found, inputs.path_of(project, pipe), hashes=False,
                                                     listings=project / inputs.LISTING_DIR)]
            tracked = set(git_names(project, "ls-files", "-z", "--", inputs.LISTING_DIR.as_posix()))
            out["input_problems"] += [f"{e['param']}: its listing {inputs.LISTING_DIR.as_posix()}/{e['param']}.sha256 "
                                      "isn't committed (analysis/inputs.yml)" for e in found if "files" in e
                                      and f"{inputs.LISTING_DIR.as_posix()}/{e['param']}.sha256" not in tracked]
            declared = [(e["param"], params[e["param"]]) for e in found if e["param"] in params]
        except KitError as e:
            out["input_error"] = str(e)
    try:
        entries = frozen.load(project)
        out["frozen_problems"] = frozen.problems(project, entries)
        if out["frozen"] is not None:
            out["frozen"] = len(entries)
    except KitError as e:
        entries, out["frozen_error"] = [], str(e)
    texts = {f: (project / f).read_text(encoding="utf-8", errors="replace") for f in files}
    if found_inputs:                             # inputs flow one way: code reads them; only their maker writes them
        own = {f: t for f, t in texts.items() if classify(f, library) not in ("test", "archive", "explore")}
        out["input_problems"] += [f"{f}:{n} writes {param}'s file, a declared input" for f, n, param in
                                  inputs.input_writes(project, own, found_inputs, params)]
    starts = pipeline.run_alls(cfg, files, library)
    numbers, root = [pipeline.NUMBERS[lang] for lang in cfg["languages"]], str(project.resolve())
    if starts is None:
        out["input_problems"] += inputs.maker_problems(project, cfg, library, texts, found_inputs, pipe_params)
        return out
    g = out["graph"] = pipeline.graph(texts, starts, library, params, numbers, root)
    out["input_problems"] += inputs.maker_problems(     # as the audit reads them: the pipeline's parameters only
        project, cfg, library, texts, found_inputs, pipe_params, starts, lambda: pipeline.reparam(
            g, texts, pipe_params, root, {n for n, v in params.items() if pipe_params.get(n) != v}))
    out["run"] = len(g.run)
    in_folders = sorted(inputs.declared_by_folders(project, g, found_inputs, params))  # reads a folder entry declares
    out["unmade"] = pipeline.unmade(g, [e["path"] for e in entries] + [value for _, value in declared] + in_folders)
    for x in out["unmade"]:                      # show the file as a path from the project root, when it exists
        x.name = next((r for f, _ in x.writers if (project / (r := pipeline.resolve(project, f, x.name))).is_file()),
                      x.name)
    out["paper"] = pipeline.paper_unmade(project, cfg, texts, g, pipe_params, params, doc)
    out["run_all_rules"] = pipeline.run_all_rules(project, cfg, texts, starts, library,
                                                  (project / inputs.MANIFEST).is_file())
    return out


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def summary(m: dict) -> list[str]:
    core = lambda classes: bool({"library", "pipeline"} & set(classes))  # noqa: E731
    pipe_rep = sum(core({m["classes"][f] for f in fs}) for _, fs in m["name_repeats"]) + \
        sum(core(b["classes"]) for b in m["blocks"])
    all_rep = len(m["name_repeats"]) + len(m["blocks"])
    writers = m["writers"]
    plain = [n for n in m["params"] if not is_label(n)]
    labels = [n for n in m["params"] if is_label(n)]
    unused = sum(1 for n in plain if not m["users"].get(n))
    parts = [f"{_n(len(m['funcs']), 'library function')} "
             f"({sum(1 for f in m['funcs'] if m['callers'][f.name] == 0)} with no callers)",
             f"{_n(len(plain), 'parameter')} ({unused} unused)",
             *([f"{_n(len(labels), 'label')} ({sum(1 for n in labels if not m['users'].get(n))} not found in code)"]
               if labels else []),
             f"{_n(sum(len(v) for v in m['outside'].values()), 'function')} outside the library",
             f"{_n(pipe_rep, 'repeat')} in pipeline code ({all_rep - pipe_rep} in explore)",
             *([] if m["near"] is None else [f"{_n(len(m['near']), 'group')} of near copies"]),
             "paper not attached" if writers is None else f"{_n(len(writers), 'output')} with several writers",
             f"{_n(len(m['reads']), 'direct read')} of library data"]
    pl = m["pipeline"]
    parts.append("pipeline: no run-all script (run_all.R, run_all.py, or run_all: in research.yml)"
                 if pl["run"] is None else
                 f"pipeline: {_n(pl['run'], 'file')} run, {_n(len(pl['unmade']) + len(pl['paper']), 'file')} "
                 "read but not made" + (f", {_n(len(pl['run_all_rules']), 'run-all rule')} broken"
                                        if pl["run_all_rules"] else ""))
    if pl["frozen"] is not None:
        parts.append(f"frozen: {pl['frozen']} declared, {len(pl['frozen_problems'])} to check")
    if pl["inputs"] is not None:
        parts.append(f"inputs: {pl['inputs']} declared, {len(pl['input_problems'])} to check")
    lines = [f"code map: {', '.join(parts)}; library: {', '.join(m['library']) or 'none'}"]
    if m["ignored"]:
        lines.append(f"warning: git ignores {_n(len(m['ignored']), 'library code file')}: "
                     f"{', '.join(m['ignored'][:5])}{' ...' if len(m['ignored']) > 5 else ''}")
    lines += [f"warning: {p}" for p in m["param_problems"] + m["foreign"]]
    lines += [f"warning: run_all entry {f} does not exist" for f in m["pipeline"]["missing"]]
    if m["pipeline"]["frozen_error"]:
        lines.append(f"warning: {m['pipeline']['frozen_error']}")
    if m["pipeline"]["input_error"]:
        lines.append(f"warning: {m['pipeline']['input_error']}")
    if m["unparsed"]:
        lines.append(f"note: {_n(len(m['unparsed']), 'Python file')} could not be parsed: "
                     f"{', '.join(m['unparsed'][:5])}{' ...' if len(m['unparsed']) > 5 else ''}")
    return lines


def _where(b) -> str:
    return f"{b.name}() {b.file}:{b.line}" + (f" [distinct: {b.distinct}]" if b.distinct else "")


def _shown(value) -> str:
    return "[" + ", ".join(_shown(v) for v in value) + "]" if isinstance(value, list) else \
        f"{value:g}" if isinstance(value, float) else repr(value)


def _param_line(m: dict, name: str, value, line: int, about: str, where: str, most: int | None) -> str:
    used = sorted(m["users"].get(name, ()))
    shown = used if most is None else used[:most]
    more = " ..." if len(used) > len(shown) else ""
    return (f"{name} = {_shown(value)}  {where}:{line}  used in {len(used)}"
            f"{': ' + ', '.join(shown) + more if used else ''}  {about}")


def report(m: dict, mode: str = "map", only: set[str] | None = None, typed: list[str] | None = None) -> str:
    """mode "map": the summary, the library and the parameters; "files": the checks, limited to `only`;
    "all": everything."""
    out = summary(m)
    if mode in ("map", "all"):
        out += ["", "## Library functions (callers counted by text)"]
        if not m["library"]:
            out.append("no library: name shared-code folders or files in research.yml's library key, or add a package")
        for f in m["funcs"]:
            out.append(f"{f.name}({f.args})  {f.file}:{f.line}  callers: {m['callers'][f.name]}  "
                       f"{f.desc or '(no description)'}")
        out += ["", f"## Parameters ({kit_params.PIPELINE} and {kit_params.EXPLORE}; read with param())"]
        if not m["params"]:
            out.append("none yet")
        labels = [n for n in m["params"] if is_label(n)]
        for name, (value, line, about, where) in m["params"].items():
            if not is_label(name):
                out.append(_param_line(m, name, value, line, about, where, 3))
        if labels and mode == "map":
            missing = sum(1 for n in labels if not m["users"].get(n))
            out.append(f"{_n(len(labels), 'label')} (label_* and texlabel_*), {missing} not found in code: --all "
                       "lists them")
        if labels and mode == "all":
            out += ["", "## Labels (plain text shared by tables and figures; used where the variable's name is quoted "
                        "or listed in a parameter)"]
            out += [_param_line(m, n, *m["params"][n], None) for n in labels]
    if mode in ("map", "all"):
        out += pipeline_section(m["pipeline"])
    if mode == "map":
        out += ["", "Run with --files <changed files> to check new code, or --all for every list."]
        return "\n".join(out)
    if mode == "all":
        out += ["", "## Functions outside the library"]
        out += [f"{f}: {', '.join(names)}" for f, names in sorted(m["outside"].items())]
    keep = (lambda fs: True) if only is None else (lambda fs: bool(only & set(fs)))  # noqa: E731
    if typed is not None:
        out += ["", "## Code check (lint_code.py: typed numbers, dates and paths; functions in pipeline scripts; the code "
                    "rules)"]
        out += typed or ["none"]
    out += ["", "## Repeats"]
    out += [f"{name} defined in {', '.join(fs)}" for name, fs in m["name_repeats"] if keep(fs)]
    out += [f"{b['size']} lines: {', '.join(f'{f}:{a}-{z}' for f, a, z in b['spans'])}"
            for b in m["blocks"] if keep([f for f, _, _ in b["spans"]])]
    out += ["", "## Near copies (functions alike once local names and values are set aside: one function with an "
                "argument would do)"]
    if mode == "all":
        out += [", ".join(_where(b) for b in sorted(g, key=lambda b: (b.file, b.line))) for g in m["near"]]
    else:
        for cls, b in m["bodies"]:
            if b.file in only and cls not in ("test", "archive"):
                out += [f"{_where(b)} is {int(100 * r)}% alike {_where(o)}"
                        for r, o in near_copy.matches(b, m["core"], LEVELS)[:3]]
    out += ["", "## Paper outputs with several writers (names found in strings and parameters)"]
    if m["writers"] is None:
        out.append("paper not attached")
    else:
        out += [f"{o}: {', '.join(ws)}" for o, ws in m["writers"].items() if keep(ws)]
    out += ["", "## Direct reads of the library's data (load it through a library function instead)"]
    out += [f"{f}:{n}  reads {', '.join(names)}" for f, n, names in m["reads"] if keep([f])]
    return "\n".join(out)


def pipeline_section(pl: dict) -> list[str]:
    out = ["", "## Files the pipeline reads but doesn't make (declare a result kept on purpose with frozen.py add, "
                "or data git can't hold with inputs.py add; for the paper's files, release_ok:)"]
    if pl["run"] is None:
        out.append("no run-all script: name the scripts that run the pipeline in research.yml's run_all key")
    at = lambda ws: ", ".join("the paper" if f == "paper" else f"{f}:{n}" for f, n in ws)  # noqa: E731
    for x in pl["unmade"]:
        out.append(f"{x.name}  read by {at(x.readers)}; written only by {at(x.writers)}")
    for x in pl["paper"]:
        if x.kind == "include":                  # an include the kit can't follow, in the audit's words
            out.append(f"{x.name}: {x.note}")
            continue
        said = [x.note] if x.note else []        # a header note first, then the files outside the pipeline
        verb = "called" if x.kind == "commands" else "named"
        said += [f"{verb} only outside the pipeline, by {at(x.writers)}"] if x.writers else \
            [] if x.note else ["no script names it"]
        said += ["if it is part of the text, add it to lint.paper.globs in .claude/research.yml"] if x.prose else []
        out.append(f"{x.name}  used by the paper; " + "; ".join(said))
    if pl["run"] is not None and not pl["unmade"] and not pl["paper"]:
        out.append("none")
    out += [f"run_all entry {f} does not exist" for f in pl["missing"]]
    out += [f"to check: {p}" for p in pl["frozen_problems"] + pl["input_problems"]]
    if pl["run"] is not None:
        out += ["", "## The run-all rules (/kit:code: the input check first, the numbers scripts last)"]
        out += pl["run_all_rules"] or ["met"]
    return out


def relative_files(project: Path, files: list[str]) -> set[str]:
    root, out = project.resolve(), set()
    for f in files:
        p = Path(f)
        p = (p if p.is_absolute() else root / p).resolve()
        if p.is_file() and root in p.parents:
            out.add(p.relative_to(root).as_posix())
    return out


def files_report(project: Path, files: list[str], base: str | None = "HEAD") -> str:
    """The checks on these files; typed values on the lines changed since base (None: the whole files)."""
    only = relative_files(project, files)
    return report(build(project, "files"), "files", only, lint_code.changed(project, sorted(only), base))


def review_section(project: Path, files: list[str], base: str = "HEAD") -> str:
    """The checks on the changed files since the review's start, for /kit:review's brief. Never raises: the
    review goes on."""
    project = Path(project)
    if not (project / CONFIG_REL).is_file():
        return "not a kit project"
    try:
        text = files_report(project, files, base)
    except Exception as e:  # noqa: BLE001 - any failure here must leave the review running
        return f"code map unavailable: {e}"
    return text.replace("\n## ", "\n### ")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    for stream in (sys.stdout, sys.stderr):      # a file name that isn't UTF-8 is shown escaped, not a crash
        getattr(stream, "reconfigure", lambda **_: None)(errors="backslashreplace")
    mode.add_argument("--files", nargs="+", help="check these files (relative to the project): typed values, "
                                                 "repeats, writers and direct reads")
    mode.add_argument("--all", action="store_true", help="every list, for the whole project")
    ap.add_argument("--base", default="HEAD", help="with --files: the commit typed values are compared with "
                                                   "(none: the whole files)")
    a = ap.parse_args(argv)
    try:
        project = find_project(a.project)
        if a.files:
            print(files_report(project, a.files, None if a.base == "none" else a.base))
        elif a.all:
            print(report(build(project, "all"), "all", typed=[lint_code.backlog(project).splitlines()[0]]))
        else:
            print(report(build(project), "map"))
        return 0
    except KitError as e:
        print(f"code_map: ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
