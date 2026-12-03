"""Uncertainty for small evaluation sets.

- Catch rates use a cluster bootstrap: whole source workbooks are resampled,
  since the planted errors in one workbook are not independent (a workbook
  with no copied formulas hides every planted error in it alike).
- Precision uses the Wilson interval, which stays sensible at 9/9 or 0/3.
- Agreement between two labelling passes uses Cohen's kappa.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion k/n."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, mid - half), min(1.0, mid + half))


def _clusters(rows: list[dict], key: str) -> list[list[dict]]:
    by = defaultdict(list)
    for r in rows:
        by[r[key]].append(r)
    return [by[k] for k in sorted(by)]


def bootstrap(rows: list[dict], stat, cluster: str = "source", n: int = 2000,
              seed: int = 0) -> tuple[float, float]:
    """95% percentile interval of stat(rows), resampling whole clusters."""
    groups = _clusters(rows, cluster)
    if not groups:
        return (0.0, 0.0)
    rng = random.Random(seed)
    draws = []
    for _ in range(n):
        sample = [r for _ in groups for r in rng.choice(groups)]
        draws.append(stat(sample))
    draws.sort()
    return (draws[int(0.025 * n)], draws[int(0.975 * n) - 1])


def rate(field: str):
    return lambda rows: sum(r[field] for r in rows) / len(rows) if rows else 0.0


def paired_difference(a: list[dict], b: list[dict], field: str = "caught", **kw):
    """Catch rate of b minus a on the same planted errors, with a 95% interval.
    Rows are matched by file, so both reviewers are resampled together."""
    by_file = {r["file"]: r for r in a}
    rows = [{"source": r["source"], "d": r[field] - by_file[r["file"]][field]}
            for r in b if r["file"] in by_file]
    est = rate("d")(rows)
    return est, bootstrap(rows, rate("d"), **kw)


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Agreement beyond chance between two label lists; None if undefined."""
    n = len(pairs)
    if n == 0:
        return None
    cats = sorted({x for p in pairs for x in p})
    observed = sum(a == b for a, b in pairs) / n
    expected = sum((sum(a == c for a, _ in pairs) / n) * (sum(b == c for _, b in pairs) / n) for c in cats)
    if expected == 1:
        return None  # one category only: kappa is undefined (agreement is trivially total)
    return (observed - expected) / (1 - expected)


def pct(x: float) -> str:
    return f"{x:.0%}"


def interval(lo: float, hi: float, signed: bool = False) -> str:
    if signed:
        return f"{lo * 100:+.0f} to {hi * 100:+.0f} pts"
    return f"{lo:.0%}–{hi:.0%}"
