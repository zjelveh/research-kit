"""The page's results, computed without its code. `explainer.py check` compares the two.

It reads one row of settings per point from the first file and writes one row of results per point to the second."""

import csv
import sys

with open(sys.argv[1], newline="", encoding="utf-8") as fh:
    points = [{name: float(value) for name, value in row.items()} for row in csv.DictReader(fh)]
with open(sys.argv[2], "w", newline="", encoding="utf-8") as fh:
    out = csv.DictWriter(fh, ["area", "double"])
    out.writeheader()
    for p in points:
        out.writerow({"area": p["side"] * p["side"], "double": 4 * p["side"] * p["side"]})
