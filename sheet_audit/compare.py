"""Several reviewers on the same planted errors, in one table with 95% intervals,
and each reviewer's difference from the first one, paired error by error."""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import __version__
from .check import grouped
from .review import DEFAULT_REVIEW_MODEL, Cache, REVIEWERS, make_reviewer, unusable_answers
from .score import final_labels, precision, score
from .stats import bootstrap, interval, paired_difference, pct, rate, wilson

CACHE_MODE = {"judge-all": "hybrid", "hybrid": "hybrid-medium", "union": "ai", "ai": "ai"}


def parse(spec: str, default_model: str = DEFAULT_REVIEW_MODEL) -> tuple[str, str]:
    """'hybrid@qwen2.5:14b' -> ('hybrid', 'qwen2.5:14b'); 'rules' -> ('rules', default)."""
    name, _, model = spec.partition("@")
    if name not in REVIEWERS:
        raise SystemExit(f"unknown reviewer {name!r} in {spec!r}; choose from {', '.join(REVIEWERS)}")
    return name, model or default_model


def label(name: str, model: str) -> str:
    return name if name == "rules" else f"{name} ({model})"


def version() -> str:
    v = __version__
    try:
        commit = subprocess.run(["git", "describe", "--always", "--dirty", "--tags"], capture_output=True,
                                text=True, cwd=Path(__file__).parent, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = ""
    return f"sheet-audit {v}" + (f", git {commit}" if commit else "")


def compare(data: Path, specs: list[str], default_model: str = DEFAULT_REVIEW_MODEL,
            limit: int | None = None, progress=None) -> str:
    labels = final_labels(data)
    runs = []
    for name, model in [parse(spec, default_model) for spec in specs]:  # all checked before any run
        if progress:
            progress(f"== {label(name, model)}")
        reviewer = make_reviewer(name, model, data / "reviews")
        result = score(data / "clean", data / "injected", reviewer, limit,
                       progress=progress if name != "rules" else None)
        runs.append((name, model, result))

    out = runs[0][2]["outcomes"]
    n = len(out)
    n_books = len({o["source"] for o in out})
    lines = [f"# Results on {data} ({version()})", "",
             f"{n} planted errors in {n_books} workbooks. Intervals are 95%: catch rates resample whole "
             "workbooks (2,000 bootstrap draws); precision is a Wilson interval over hand-labelled issues.", "",
             "| Reviewer | Caught | 95% CI | Caught (high only) | New alarms | Issues on untouched | "
             "Precision (hand labels) | 95% CI |",
             "|---|---|---|---|---|---|---|---|"]
    notes = []
    for name, model, r in runs:
        o = r["outcomes"]
        caught = sum(x["caught"] for x in o)
        high = sum(x["caught_high"] for x in o)
        alarms = sum(x["new_alarms"] for x in o)
        issues = sum(len(grouped(f)) for f in r["clean_findings"].values())
        c = precision(r["clean_findings"], labels)
        judged = c["mistake"] + c["false_alarm"]
        prec, pci = ("n/a", "")
        if judged:
            prec, pci = f"{c['mistake']}/{judged} ({pct(c['mistake'] / judged)})", interval(*wilson(c["mistake"], judged))
        lines.append(f"| {label(name, model)} | {caught} ({pct(caught / n)}) | "
                     f"{interval(*bootstrap(o, rate('caught')))} | {high} ({pct(high / n)}) | {alarms} | {issues} | "
                     f"{prec} | {pci} |")
        if c[None]:
            notes.append(f"- {label(name, model)}: {c[None]} issue(s) not labelled yet "
                         f"(`label --reviewer {name}" + (f" --model {model}`)" if name != "rules" else "`)"))
        if name != "rules":
            bad, total = unusable_answers(data / "reviews", model, CACHE_MODE[name])
            if bad:
                notes.append(f"- {label(name, model)}: {bad} of {total} saved model answers could not be used "
                             "(cut off, invalid JSON, wrong shape); those workbooks count as 'nothing found'")
    if len(runs) > 1:
        base = label(runs[0][0], runs[0][1])
        lines += ["", f"Difference from {base}, on the same planted errors (paired; an interval that "
                      "excludes 0 is a real difference, not noise):", "",
                  "| Reviewer | Caught | 95% CI | Caught (high only) | 95% CI |", "|---|---|---|---|---|"]
        for name, model, r in runs[1:]:
            d, ci = paired_difference(out, r["outcomes"])
            dh, cih = paired_difference(out, r["outcomes"], "caught_high")
            lines.append(f"| {label(name, model)} | {d * 100:+.0f} pts | {interval(*ci, signed=True)} | "
                         f"{dh * 100:+.0f} pts | {interval(*cih, signed=True)} |")
    c = Cache.counts
    if c["asked"] or c["reused"]:
        notes.append(f"- model answers this run: {c['reused']} reused from data/reviews, {c['asked']} newly asked")
    if notes:
        lines += ["", "Notes:", *notes]
    return "\n".join(lines)
