"""research-kit: the run-all script. It rebuilds everything the paper uses, in order:
the input check first (when the project declares its inputs), then each step, then the numbers scripts, which write
numbers.tex. Each runs as its own process from the project root, and the run stops at the first that fails.
The project owns this file: a new driver goes into STEPS, in order. Attach the paper before the first run
(scaffold.py attach-paper): the numbers scripts write into paper/, and attach-paper won't use a paper/ that exists.
Run from the project root, in the project's environment: uv run --locked python analysis/run_all.py
"""

import os
import subprocess
import sys
from pathlib import Path

# So that each step uses only the project's own packages.
ENV = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "R_PROFILE_USER")}


def run(script: str) -> None:
    """Runs one script, Python, R or shell, given as a path from the project root, in a process of its own. A failure
    stops the whole run."""
    cmd = (
        [sys.executable, script]
        if script.endswith(".py")
        else ["bash", script]
        if script.endswith(".sh")
        else ["Rscript", script]
    )
    print(f"run_all: {script}", file=sys.stderr, flush=True)
    status = subprocess.run(cmd, env=ENV).returncode
    if status != 0:
        sys.exit(f"run_all: {script} failed (exit {status})")


if not Path("analysis/run_all.py").is_file():
    sys.exit("run_all: run this from the project root: uv run --locked python analysis/run_all.py")
if Path("analysis/check_inputs.py").is_file():
    run("analysis/check_inputs.py")
STEPS = [
    # each driver, in order, as a path from the project root
]
for step in STEPS:
    run(step)
{{NUMBERS}}
