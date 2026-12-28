"""Computes the paper's numbers that come from Python.

Run on its own from the project root (python analysis/numbers/make_numbers.py, or uv run --locked python ...), it
writes them to the paper's numbers.tex (the numbers_tex parameter); the kit's numbers_build.py also runs it and
keeps the claims ledger (research-kit languages spec §5).
With the kit: kit numbers_build.py --project .
"""

import importlib.util
import sys

_emit = "analysis/numbers/numbers_emit.py"  # the project's copy of the kit's emitter (research-kit)
_spec = importlib.util.spec_from_file_location("numbers_emit", _emit)
numbers_emit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(numbers_emit)
sys.path.insert(0, "analysis")
from params import param  # noqa: E402  - reads analysis/params.yml (/kit:code): paths are never typed here

entries = [
    # dict(name="biasMain", value=float(summary["bias"][0]), format="%.3f",
    #      src=param("sims_summary")),
]

numbers_emit.emit_numbers(entries)
