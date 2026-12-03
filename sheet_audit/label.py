"""Hand-label what a reviewer flags on the untouched workbooks.

A finding on a workbook nobody planted an error in is either a false alarm or
a mistake the generating model made by itself. Only a person can say which.
Labels go to <data>/labels.jsonl, one line per cell, so they are shared by
every reviewer (a cell the rules and the AI both flag is labelled once) and
kept in git as part of the results.
"""

from __future__ import annotations

import dataclasses
import json
import random
from pathlib import Path

from openpyxl.utils.cell import coordinate_from_string

from .check import grouped
from .review import render_workbook
from .score import issue_label, load_labels
from .stats import cohen_kappa


def sources(data: Path) -> list[Path]:
    """The development-set workbooks: those that errors were planted in."""
    gt = data / "injected" / "ground_truth.jsonl"
    if not gt.exists():
        raise SystemExit("No planted errors yet: run `inject` first.")
    names = sorted({json.loads(l)["source"] for l in gt.read_text().splitlines()})
    return [data / "clean" / n for n in names]


def context(path: Path, sheet: str, cell: str, around: int = 3) -> str:
    """The rows around the cell, with the header row, as the model sees them."""
    row = coordinate_from_string(cell)[1]
    first = max(1, row - around)
    text = render_workbook(path, rows=(first, row + around), sheet=sheet)
    if first > 1:
        header = render_workbook(path, rows=(1, 1), sheet=sheet).splitlines()[1:]
        head, *rest = text.splitlines()
        text = "\n".join([head, *header, "...", *rest])
    return text


def _issues(data: Path, reviewer) -> list:
    """Every (workbook, issue) the reviewer raises on the untouched workbooks."""
    out = []
    for path in sources(data):
        findings = [f for f in reviewer(path) if f.confidence != "low"]
        out += [(path, g) for g in grouped(findings)]
    return out


def _ask_all(todo, labels_path: Path, ask, show) -> int:
    done = 0
    for i, (path, group) in enumerate(todo, 1):
        f = group[0]
        cells = [f"{g.sheet}!{g.cell}" for g in group]
        show(f"--- [{i}/{len(todo)}] {path.name}  {', '.join(cells[:6])}"
             + (f" (+{len(cells) - 6} more)" if len(cells) > 6 else ""))
        show(f"{f.rule}: {f.message}")
        if f.suggestion:
            show(f"suggested: {f.suggestion}")
        show(context(path, f.sheet, f.cell))
        while True:
            try:
                answer = ask("> ").strip().lstrip("> ").strip()  # a pasted prompt marker
            except (EOFError, KeyboardInterrupt):
                answer = "q"
            key, _, note = answer.partition(" ")
            if key.lower() in {"m", "f", "s", "q"}:
                break
            show("Type m, f, s or q.")
        key = key.lower()
        if key == "q":
            break
        if key == "s":
            continue
        label = "mistake" if key == "m" else "false_alarm"
        with open(labels_path, "a") as fh:
            for g in group:
                fh.write(json.dumps({"file": path.name, "sheet": g.sheet, "cell": g.cell,
                                     "label": label, "rule": g.rule, "note": note}) + "\n")
        done += 1
        show("")
    show(f"Saved {done} label(s) to {labels_path}")
    return done


INTRO = ("Answer m (real mistake), f (false alarm), s (skip) or q (quit); "
         "add a note after a space, e.g. 'm growth reads an empty cell'.\n")


def run(data: Path, reviewer, ask=input, show=print) -> int:
    """Ask about every unlabelled issue. Returns how many were labelled."""
    labels_path = data / "labels.jsonl"
    labels = load_labels(labels_path)
    todo = [(p, g) for p, g in _issues(data, reviewer) if issue_label(p.name, g, labels) is None]
    if not todo:
        show("Nothing left to label.")
        return 0
    show(f"{len(todo)} issue(s) to label. Open the workbook in Excel alongside if it helps.\n" + INTRO)
    return _ask_all(todo, labels_path, ask, show)


SECOND = "labels-second.jsonl"


def second_pass(data: Path, reviewer, ask=input, show=print) -> int:
    """Label the already-labelled issues again, blind and in a new order, into
    labels-second.jsonl. Comparing the two passes (`agreement`) shows how
    repeatable the labels are. Best done a few days after the first pass."""
    first = load_labels(data / "labels.jsonl")
    second = load_labels(data / SECOND)
    todo = [(p, g) for p, g in _issues(data, reviewer)
            if issue_label(p.name, g, first) is not None and issue_label(p.name, g, second) is None]
    if not todo:
        show("Nothing left to label a second time.")
        return 0
    random.Random(1).shuffle(todo)
    show(f"Second pass: {len(todo)} issue(s) you labelled before, in a new order and without your "
         "earlier answers. Judge each afresh.\n" + INTRO)
    return _ask_all(todo, data / SECOND, ask, show)


def agreement(data: Path, reviewer) -> str:
    """Cohen's kappa between the first and second labelling passes."""
    first = load_labels(data / "labels.jsonl")
    second = load_labels(data / SECOND)
    pairs, differ = [], []
    for path, g in _issues(data, reviewer):
        a, b = issue_label(path.name, g, first), issue_label(path.name, g, second)
        if a and b:
            pairs.append((a, b))
            if a != b:
                differ.append(f"  {path.name} {g[0].sheet}!{g[0].cell} ({g[0].rule}): first {a}, second {b}")
    if not pairs:
        return "No issue has both a first and a second label yet: run `label --second`."
    k = cohen_kappa(pairs)
    same = sum(a == b for a, b in pairs)
    lines = [f"Issues labelled twice: {len(pairs)}; same answer both times: {same} ({same / len(pairs):.0%})",
             "Cohen's kappa: " + (f"{k:.2f}" if k is not None else
                                  "undefined (every answer was the same label, so chance agreement is total)")]
    if differ:
        lines += ["Answers that changed (run `label --settle` to decide them):", *differ]
    return "\n".join(lines)


def settle(data: Path, reviewer, ask=input, show=print) -> int:
    """Decide the issues whose two labels disagree, seeing both earlier answers.
    The decision goes to labels-settled.jsonl and is what `score` uses; the two
    passes stay as they were, so the agreement figure is not changed by it."""
    first = load_labels(data / "labels.jsonl")
    second = load_labels(data / SECOND)
    settled = load_labels(data / "labels-settled.jsonl")
    todo = []
    for path, g in _issues(data, reviewer):
        a, b = issue_label(path.name, g, first), issue_label(path.name, g, second)
        if a and b and a != b and issue_label(path.name, g, settled) is None:
            todo.append((path, g))
            g[0] = dataclasses.replace(g[0], message=f"{g[0].message}  [first pass: {a}; second pass: {b}]")
    if not todo:
        show("Nothing to settle.")
        return 0
    show(f"{len(todo)} issue(s) where your two passes disagree. Decide each one.\n" + INTRO)
    return _ask_all(todo, data / "labels-settled.jsonl", ask, show)
