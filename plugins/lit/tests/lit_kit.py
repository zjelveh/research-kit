"""For lit's tests that drive the kit's check_bib (the moved lookup tests, lit spec §7): the kit's scripts and test
helpers on sys.path."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
for path in (REPO / "plugins" / "kit" / "scripts", REPO / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
