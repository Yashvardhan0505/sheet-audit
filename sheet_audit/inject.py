"""Plant one known error in a clean workbook and record exactly where it went.

Each injector takes (workbook, computed values, rng), mutates the workbook in
place, and returns a ground-truth record, or None when the workbook has no
suitable place for that error type.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries, get_column_letter

from .spec import CELL_RE, REF_RE, evaluate, formula_cells, is_ref, problems, render, shift_cell, snapshot, tokens

AGGREGATES = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "SUMPRODUCT"}
SWAPS = {"SUM": "AVERAGE", "AVERAGE": "SUM", "MAX": "MIN", "MIN": "MAX"}


def _record(type_, sheet, cell, before, after, note):
    return {"type": type_, "sheet": sheet, "cell": cell, "before": before, "after": after, "note": note}


def _token_sites(wb, predicate):
    """Every (sheet, coord, formula, token_index) where predicate(token) holds."""
    sites = []
    for sheet, coord, f in formula_cells(wb):
        for i, t in enumerate(tokens(f)):
            if predicate(t):
                sites.append((sheet, coord, f, i))
    return sites


def _rewrite(wb, site, new_value):
    sheet, coord, f, i = site
    items = tokens(f)
    items[i].value = new_value
    after = render(items)
    wb[sheet][coord] = after
    return sheet, coord, f, after


def _is_area(tok):
    return is_ref(tok) and ":" in tok.value


def _agg_area_sites(wb):
    """Area references that are the first argument of an aggregate function."""
    sites = []
    for sheet, coord, f in formula_cells(wb):
        items = tokens(f)
        for i in range(1, len(items)):
            prev = items[i - 1]
            if prev.type == "FUNC" and prev.subtype == "OPEN" and prev.value[:-1].upper() in AGGREGATES and _is_area(items[i]):
                sites.append((sheet, coord, f, i))
    return sites


def _split_area(value):
    m = REF_RE.match(value)
    prefix = value[: m.start("a")]
    return prefix, m.group("a"), m.group("b")


# ---- the eight error types ------------------------------------------------

def hardcoded_value(wb, values, rng):
    cands = [(s, c, f) for s, c, f in formula_cells(wb)
             if isinstance(values.get((s, c)), (int, float)) and not isinstance(values.get((s, c)), bool)]
    if not cands:
        return None
    s, c, f = rng.choice(cands)
    v = values[(s, c)]
    v = round(v, 6) if isinstance(v, float) else v
    wb[s][c] = v
    return _record("hardcoded_value", s, c, f, v, "formula replaced by its current value")


def range_off_by_one(wb, values, rng):
    cands = _agg_area_sites(wb)
    rng.shuffle(cands)
    for site in cands:
        prefix, a, b = _split_area(tokens(site[2])[site[3]].value)
        min_col, min_row, max_col, max_row = range_boundaries(f"{a}:{b}".replace("$", ""))
        if max_row > min_row:
            new_b = shift_cell(b, -1)
        elif max_col > min_col:
            d1, col, d2, row = CELL_RE.match(b).groups()
            new_b = f"{d1}{get_column_letter(max_col - 1)}{d2}{row}"
        else:
            continue
        s, c, before, after = _rewrite(wb, site, f"{prefix}{a}:{new_b}")
        return _record("range_off_by_one", s, c, before, after, f"range end {b} -> {new_b}, last cell dropped")
    return None


def absolute_ref_lost(wb, values, rng):
    def pred(t):
        return is_ref(t) and ":" not in t.value and t.value.count("$") == 2
    cands = _token_sites(wb, pred)
    if not cands:
        return None
    site = rng.choice(cands)
    old = tokens(site[2])[site[3]].value
    prefix, a, _ = _split_area(old)
    drift = rng.randint(1, 3)
    new = prefix + shift_cell(a.replace("$", ""), drift)
    s, c, before, after = _rewrite(wb, site, new)
    return _record("absolute_ref_lost", s, c, before, after, f"{old} lost its $ anchors and drifted {drift} row(s) to {new}")


def wrong_function(wb, values, rng):
    def pred(t):
        return t.type == "FUNC" and t.subtype == "OPEN" and t.value[:-1].upper() in SWAPS
    cands = _token_sites(wb, pred)
    if not cands:
        return None
    site = rng.choice(cands)
    old = tokens(site[2])[site[3]].value[:-1].upper()
    s, c, before, after = _rewrite(wb, site, SWAPS[old] + "(")
    return _record("wrong_function", s, c, before, after, f"{old} replaced by {SWAPS[old]}")


def sign_error(wb, values, rng):
    def pred(t):
        return t.type == "OPERATOR-INFIX" and t.value in "+-"
    cands = _token_sites(wb, pred)
    if not cands:
        return None
    site = rng.choice(cands)
    old = tokens(site[2])[site[3]].value
    new = "-" if old == "+" else "+"
    s, c, before, after = _rewrite(wb, site, new)
    return _record("sign_error", s, c, before, after, f"operator '{old}' flipped to '{new}'")


def _referenced_cells(wb):
    """All (sheet, coord) cells that some formula reads."""
    refs = set()
    for sheet, _, f in formula_cells(wb):
        for t in tokens(f):
            if not is_ref(t):
                continue
            m = REF_RE.match(t.value)
            target = (m.group("sheet") or sheet).strip("'")
            area = m.group("a") + (":" + m.group("b") if m.group("b") else "")
            min_col, min_row, max_col, max_row = range_boundaries(area.replace("$", ""))
            if (max_row - min_row + 1) * (max_col - min_col + 1) > 10_000:
                continue  # a huge range is not a list of inputs worth scaling
            for r in range(min_row, max_row + 1):
                for col in range(min_col, max_col + 1):
                    refs.add((target, f"{get_column_letter(col)}{r}"))
    return refs


def unit_mismatch(wb, values, rng):
    grid = snapshot(wb)
    cands = []
    for s, c in sorted(_referenced_cells(wb)):
        if s in wb.sheetnames:
            v = grid.get((s, c))
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v != 0:
                cands.append((s, c, v))
    if not cands:
        return None
    s, c, v = rng.choice(cands)
    wb[s][c] = v * 1000
    return _record("unit_mismatch", s, c, v, v * 1000, "input entered in the wrong unit (x1000)")


def wrong_cross_sheet_ref(wb, values, rng):
    def pred(t):
        return is_ref(t) and "!" in t.value and ":" not in t.value
    cands = _token_sites(wb, pred)
    if not cands:
        return None
    site = rng.choice(cands)
    old = tokens(site[2])[site[3]].value
    prefix, a, _ = _split_area(old)
    moved = shift_cell(a, rng.choice([-1, 1])) or shift_cell(a, 1)
    s, c, before, after = _rewrite(wb, site, prefix + moved)
    return _record("wrong_cross_sheet_ref", s, c, before, after, f"{old} now points one row off, at {prefix + moved}")


def circular_ref(wb, values, rng):
    """Extend an aggregate range that ends right next to its own cell so it includes itself."""
    cands = []
    for site in _agg_area_sites(wb):
        sheet, coord, f, i = site
        prefix, a, b = _split_area(tokens(f)[i].value)
        if prefix and prefix.rstrip("!").strip("'") != sheet:
            continue
        min_col, min_row, max_col, max_row = range_boundaries(f"{a}:{b}".replace("$", ""))
        _, col, _, row = CELL_RE.match(coord).groups()
        here_col, here_row = range_boundaries(f"{col}{row}")[:2]
        below = min_col == max_col == here_col and max_row == here_row - 1
        right = min_row == max_row == here_row and max_col == here_col - 1
        if below or right:
            cands.append((site, prefix, a))
    if not cands:
        return None
    site, prefix, a = rng.choice(cands)
    s, c, before, after = _rewrite(wb, site, f"{prefix}{a}:{site[1]}")
    return _record("circular_ref", s, c, before, after, "range extended to include the cell itself")


INJECTORS = {f.__name__: f for f in [
    hardcoded_value, range_off_by_one, absolute_ref_lost, wrong_function,
    sign_error, unit_mismatch, wrong_cross_sheet_ref, circular_ref,
]}


def inject_dir(clean_dir: Path, out_dir: Path, per_type: int, seed: int) -> list[dict]:
    """For every clean workbook whose formulas all evaluate, make up to `per_type`
    variants of each error type, each holding exactly one planted error.
    Writes ground_truth.jsonl."""
    out_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for path in sorted(clean_dir.glob("*.xlsx")):
        values = evaluate(path)
        if problems(values):
            # A workbook that is already broken can't serve as a clean baseline:
            # a reviewer's findings there would mix the model's own errors with ours.
            print(f"  {path.stem}: skipped, {len(problems(values))} formula(s) already fail")
            continue
        for type_, fn in INJECTORS.items():
            seen = set()
            for k in range(per_type):
                rng = random.Random(f"{seed}:{path.stem}:{type_}:{k}")
                wb = load_workbook(path)
                rec = fn(wb, values, rng)
                if rec is None:
                    break  # no site for this type in this workbook
                key = (rec["sheet"], rec["cell"], str(rec["after"]))
                if key in seen:
                    continue
                seen.add(key)
                name = f"{path.stem}__{type_}__{k}.xlsx"
                wb.save(out_dir / name)
                records.append({"file": name, "source": path.name, **rec})
    with open(out_dir / "ground_truth.jsonl", "w") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    return records
