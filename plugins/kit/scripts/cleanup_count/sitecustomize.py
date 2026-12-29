"""Counts for kit cleanup.py rerun: which lines, functions and default arguments of the chosen files a Python process
runs (cleanup spec §3.4). Python loads this file at its start, from PYTHONPATH, so workers and scripts started by a
script count too.

KIT_RAN_FILES is a file with one chosen file's path per line, and a line with path, function and first line, separated
by tabs, for each function whose defaults matter. It adds to KIT_RAN_LOG one tab-separated line, once in each process,
for each line run (L, path, line), each function called (C, path, name, first line), and each default an argument got
(D, path, name, first line, argument). It uses only what Python 3.8 has. Without KIT_RAN_LOG it does nothing.
"""
import os
import sys

TRIES = 50      # literal: how often to look for a function made anew on each call before giving up on its defaults


def _others():
    """Run the sitecustomize this one hides, if the environment has one."""
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in sys.path:
        path = os.path.join(folder or ".", "sitecustomize.py")
        if os.path.abspath(folder or ".") != here and os.path.isfile(path):
            with open(path, "rb") as f:
                code = compile(f.read(), path, "exec")
            exec(code, {"__name__": "sitecustomize", "__file__": path})
            return


def _count(log, listed):
    import dis
    import gc
    import threading
    import types

    chosen, watched = {}, set()
    with open(listed, encoding="utf-8") as f:
        for line in f.read().split("\n"):
            fields = line.split("\t")
            if len(fields) == 3:
                watched.add((fields[0], fields[1], int(fields[2])))
            elif line:
                chosen[os.path.realpath(line)] = line
    # Python calls the code of two equal functions in two files equal, so each is kept by its path too.
    paths, left = {}, {}                    # each code file's path if chosen; each function's lines not yet run
    owners, seen = {}, set()                # each watched function's objects, how often looked for; the defaults noted

    def note(*fields):
        with open(log, "a", encoding="utf-8") as f:
            f.write("\t".join(map(str, fields)) + "\n")

    def defaults(path, frame, code):
        """Notes the arguments that are their default's own object."""
        found, tries = owners.get((path, code), ((), 0))
        for again in (False, True):
            if again:
                if tries >= TRIES:
                    return
                found = [f for f in gc.get_referrers(code) if isinstance(f, types.FunctionType)]
                owners[(path, code)] = (found, tries + 1)
            waiting = False
            for f in found:
                values = f.__defaults__ or ()
                names = code.co_varnames[code.co_argcount - len(values):code.co_argcount]
                for name, value in list(zip(names, values)) + list((f.__kwdefaults__ or {}).items()):
                    if (path, code, name) in seen:
                        continue
                    if frame.f_locals.get(name, seen) is value:
                        seen.add((path, code, name))
                        note("D", path, code.co_name, code.co_firstlineno, name)
                    else:
                        waiting = True
            if found and not waiting:
                return

    def tracer(frame, event, arg):
        code = frame.f_code
        name = code.co_filename
        if name not in paths:
            paths[name] = chosen.get(os.path.realpath(name))
        path = paths[name]
        if path is None:
            return None
        if (path, code) not in left:
            left[(path, code)] = {n for _, n in dis.findlinestarts(code) if n}
            note("C", path, code.co_name, code.co_firstlineno)
        if (path, code.co_name, code.co_firstlineno) in watched:
            defaults(path, frame, code)
        waiting = left[(path, code)]

        def local(frame, event, arg):
            if event == "line" and frame.f_lineno in waiting:
                waiting.discard(frame.f_lineno)
                note("L", path, frame.f_lineno)
            return local if waiting else None

        return local if waiting else None

    threading.settrace(tracer)
    sys.settrace(tracer)


_others()
if os.environ.get("KIT_RAN_LOG"):
    _count(os.environ["KIT_RAN_LOG"], os.environ["KIT_RAN_FILES"])
