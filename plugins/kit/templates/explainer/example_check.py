"""The page's results, computed without its code. `explainer.py check` compares the two.

The page adds two parts of the error with a formula. Here the error, the variance of the sample's average, is added up
pupil by pupil: two pupils in one school have a correlation, two in different schools have none. A sample picked at
random with the same variance has 1 / variance pupils."""

import csv
import sys


def variance(schools, pupils, alike):
    pairs = sum(1 if a == b else alike for a in range(pupils) for b in range(pupils))
    return pairs / pupils**2 / schools


COLUMNS = ["total", "between", "within", "fromSchools", "fromPupils", "error", "times", "worth", "most", "each"]
with open(sys.argv[1], newline="", encoding="utf-8") as fh:
    points = [{name: float(value) for name, value in row.items()} for row in csv.DictReader(fh)]
with open(sys.argv[2], "w", newline="", encoding="utf-8") as fh:
    out = csv.DictWriter(fh, COLUMNS)
    out.writeheader()
    for p in points:
        schools, pupils, alike = int(p["schools"]), int(p["pupils"]), p["alike"]
        error = variance(schools, pupils, alike)
        # with every pupil of a school sampled, only the schools' own averages vary
        from_schools = alike / schools
        out.writerow(
            {
                "total": schools * pupils,
                "between": alike,
                "within": 1 - alike,
                "fromSchools": from_schools,
                "fromPupils": error - from_schools,
                "error": error,
                "times": error * schools * pupils,
                "worth": 1 / error,
                "most": 1 / from_schools,
                "each": 1 / error / (schools * pupils),
            }
        )
