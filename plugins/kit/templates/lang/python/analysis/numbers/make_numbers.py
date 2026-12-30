"""Computes the paper's numbers that come from Python and writes them to numbers.tex, which the paper reads.

The path of numbers.tex is the parameter numbers_tex. Run it from the project root:
python analysis/numbers/make_numbers.py, or uv run --locked python analysis/numbers/make_numbers.py
The authors can also run it with their project tool, research-kit: kit numbers_build.py --project .
"""

import importlib.util
import sys

_emit = "analysis/numbers/numbers_emit.py"  # emit_numbers() writes numbers.tex (a file from research-kit)
_spec = importlib.util.spec_from_file_location("numbers_emit", _emit)
numbers_emit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(numbers_emit)
sys.path.insert(0, "analysis")
from params import param  # noqa: E402  - param("name") reads a value or a path from analysis/params.yml

entries = [
    # dict(name="biasMain", value=float(summary["bias"][0]), format="%.3f",
    #      src=param("sims_summary")),
]

numbers_emit.emit_numbers(entries)
