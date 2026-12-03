"""Score a reviewer against the planted errors.

For each injected workbook the reviewer's findings are compared with the one
planted error:
- caught:     some finding is on the planted cell
- new alarms: findings on other cells that the same reviewer did not already
              raise on the untouched source workbook (knock-on effects of the
              planted error, or noise)
Findings on the untouched source workbooks are reported separately: they are
false alarms, or errors the generating model made itself.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .check import check


def _keys(findings, min_conf="medium"):
    keep = {"high"} if min_conf == "high" else {"high", "medium"}
    return {(f.sheet, f.cell) for f in findings if f.confidence in keep}


def score(clean_dir: Path, injected_dir: Path, reviewer=check) -> dict:
    records = [json.loads(l) for l in (injected_dir / "ground_truth.jsonl").read_text().splitlines()]
    sources = sorted({r["source"] for r in records})
    on_clean = {s: reviewer(clean_dir / s) for s in sources}

    rows = defaultdict(lambda: {"n": 0, "caught": 0, "caught_high": 0, "new_alarms": 0})
    misses = []
    for r in records:
        found = reviewer(injected_dir / r["file"])
        target = (r["sheet"], r["cell"])
        row = rows[r["type"]]
        row["n"] += 1
        row["caught"] += target in _keys(found)
        row["caught_high"] += target in _keys(found, "high")
        row["new_alarms"] += len(_keys(found) - {target} - _keys(on_clean[r["source"]]))
        if target not in _keys(found):
            misses.append(r)
    return {
        "by_type": dict(rows),
        "clean_findings": {s: len(f) for s, f in on_clean.items()},
        "misses": misses,
    }


def format_score(result: dict) -> str:
    lines = ["| Error type | Planted | Caught | Caught (high only) | New alarms elsewhere |",
             "|---|---|---|---|---|"]
    tot = defaultdict(int)
    for t, r in sorted(result["by_type"].items()):
        lines.append(f"| {t} | {r['n']} | {r['caught']} ({r['caught'] / r['n']:.0%}) | "
                     f"{r['caught_high']} ({r['caught_high'] / r['n']:.0%}) | {r['new_alarms']} |")
        for k, v in r.items():
            tot[k] += v
    if tot["n"]:
        lines.append(f"| **all** | {tot['n']} | {tot['caught']} ({tot['caught'] / tot['n']:.0%}) | "
                     f"{tot['caught_high']} ({tot['caught_high'] / tot['n']:.0%}) | {tot['new_alarms']} |")
    clean = result["clean_findings"]
    lines += ["", f"Findings on the {len(clean)} untouched source workbook(s): {sum(clean.values())} "
                  "(false alarms, or errors the generating model made itself)"]
    return "\n".join(lines)
