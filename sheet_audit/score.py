"""Score a reviewer against the planted errors.

For each injected workbook the reviewer's findings are compared with the one
planted error:
- caught:     some finding is on the planted cell
- new alarms: findings on other cells that the same reviewer did not already
              raise on the untouched source workbook (knock-on effects of the
              planted error, or noise)
Findings on the untouched source workbooks are reported separately: they are
false alarms, or errors the generating model made itself. Hand labels
(labels.jsonl, written by `label`) say which, and give the reviewer's precision.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

from .check import check, grouped
from .stats import bootstrap, interval, pct, rate, wilson


def _keys(findings, min_conf="medium"):
    keep = {"high"} if min_conf == "high" else {"high", "medium"}
    return {(f.sheet, f.cell) for f in findings if f.confidence in keep}


def load_records(injected_dir: Path, limit: int | None = None) -> list[dict]:
    gt = injected_dir / "ground_truth.jsonl"
    if not gt.exists():
        raise SystemExit(f"No planted errors in {injected_dir}: run `generate` and `inject` first "
                         "(with the same --data).")
    records = [json.loads(l) for l in gt.read_text().splitlines() if l.strip()]
    if not records:
        raise SystemExit(f"{gt} is empty: no workbook had all its formulas computing, so nothing was planted.")
    if limit and limit < len(records):
        # a fixed random sample, so a quick trial run covers every error type
        records = sorted(random.Random(0).sample(records, limit), key=lambda r: r["file"])
    return records


def load_labels(path: Path) -> dict:
    """(file, sheet, cell, check) -> "mistake" | "false_alarm"; later lines win.
    Keyed by the check as well as the cell: one cell can hold a real mistake
    for one check (it reads an empty input) and a false alarm for another."""
    labels = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                x = json.loads(line)
                labels[(x["file"], x["sheet"], x["cell"], x["rule"])] = x["label"]
    return labels


def final_labels(data: Path) -> dict:
    """The labels to score with: the first pass, then any answers settled after
    a second pass disagreed with it (labels-settled.jsonl wins)."""
    labels = load_labels(data / "labels.jsonl")
    labels.update(load_labels(data / "labels-settled.jsonl"))
    return labels


def issue_label(source: str, group, labels: dict) -> str | None:
    """One mistake copied to several cells is one issue: real if any cell is."""
    got = {labels.get((source, f.sheet, f.cell, f.rule)) for f in group} - {None}
    if "mistake" in got:
        return "mistake"
    return "false_alarm" if got else None


def score(clean_dir: Path, injected_dir: Path, reviewer=check, limit: int | None = None,
          progress=None) -> dict:
    records = load_records(injected_dir, limit)
    sources = sorted({r["source"] for r in records})
    todo = len(sources) + len(records)
    step = 0

    def review(path):
        nonlocal step
        step += 1
        if progress:
            progress(f"[{step}/{todo}] {path.name}")
        return reviewer(path)

    on_clean = {s: review(clean_dir / s) for s in sources}
    rows = defaultdict(lambda: {"n": 0, "caught": 0, "caught_high": 0, "new_alarms": 0})
    misses, outcomes = [], []
    for r in records:
        found = review(injected_dir / r["file"])
        target = (r["sheet"], r["cell"])
        o = {"file": r["file"], "source": r["source"], "type": r["type"],
             "caught": int(target in _keys(found)), "caught_high": int(target in _keys(found, "high")),
             "new_alarms": len(_keys(found) - {target} - _keys(on_clean[r["source"]]))}
        outcomes.append(o)
        row = rows[r["type"]]
        row["n"] += 1
        for k in ("caught", "caught_high", "new_alarms"):
            row[k] += o[k]
        if not o["caught"]:
            misses.append(r)
    return {
        "by_type": dict(rows),
        "outcomes": outcomes,
        "clean_findings": {s: [f for f in fs if f.confidence != "low"] for s, fs in on_clean.items()},
        "misses": misses,
    }


def precision(clean_findings: dict, labels: dict) -> dict:
    """Issues raised on the untouched workbooks, by hand label."""
    counts = {"mistake": 0, "false_alarm": 0, None: 0}
    for source, findings in clean_findings.items():
        for group in grouped(findings):
            counts[issue_label(source, group, labels)] += 1
    return counts


def format_score(result: dict, labels: dict | None = None) -> str:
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
    out = result.get("outcomes")
    if out:
        lo, hi = bootstrap(out, rate("caught"))
        hlo, hhi = bootstrap(out, rate("caught_high"))
        lines += ["", f"Caught {pct(rate('caught')(out))} (95% CI {interval(lo, hi)}), "
                      f"high only {pct(rate('caught_high')(out))} ({interval(hlo, hhi)}); "
                      f"intervals resample whole source workbooks ({len({o['source'] for o in out})})"]
    clean = result["clean_findings"]
    n_find = sum(len(f) for f in clean.values())
    n_issues = sum(len(grouped(f)) for f in clean.values())
    lines += ["", f"On the {len(clean)} untouched source workbook(s): {n_find} finding(s), "
                  f"{n_issues} issue(s) once copies of one mistake are grouped"]
    if labels is not None and n_issues:
        c = precision(clean, labels)
        judged = c["mistake"] + c["false_alarm"]
        prec = (f"precision {c['mistake'] / judged:.0%} (95% CI {interval(*wilson(c['mistake'], judged))})"
                if judged else "precision n/a")
        lines.append(f"Hand labels: {c['mistake']} real mistake(s), {c['false_alarm']} false alarm(s), "
                     f"{c[None]} not labelled yet -> {prec}"
                     + (" (run `label` to finish)" if c[None] else ""))
    return "\n".join(lines)
