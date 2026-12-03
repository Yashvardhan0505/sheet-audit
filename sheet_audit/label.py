"""Hand-label what a reviewer flags on the untouched workbooks.

A finding on a workbook nobody planted an error in is either a false alarm or
a mistake the generating model made by itself. Only a person can say which.
Labels go to <data>/labels.jsonl, one line per cell, so they are shared by
every reviewer (a cell the rules and the AI both flag is labelled once) and
kept in git as part of the results.
"""

from __future__ import annotations

import json
from pathlib import Path

from openpyxl.utils.cell import coordinate_from_string

from .check import grouped
from .review import render_workbook
from .score import issue_label, load_labels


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


def run(data: Path, reviewer, ask=input, show=print) -> int:
    """Ask about every unlabelled issue. Returns how many were labelled."""
    labels_path = data / "labels.jsonl"
    labels = load_labels(labels_path)
    todo = []
    for path in sources(data):
        findings = [f for f in reviewer(path) if f.confidence != "low"]
        todo += [(path, g) for g in grouped(findings) if issue_label(path.name, g, labels) is None]
    if not todo:
        show("Nothing left to label.")
        return 0
    show(f"{len(todo)} issue(s) to label. Open the workbook in Excel alongside if it helps.\n"
         "Answer m (real mistake), f (false alarm), s (skip) or q (quit); "
         "add a note after a space, e.g. 'm growth reads an empty cell'.\n")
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
