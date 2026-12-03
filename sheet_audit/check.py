"""Rules-based spreadsheet checker.

Each rule is a standard spreadsheet-auditing check, written without reference to
how errors are planted, so its results on planted errors are a fair test:

- circular_ref         a formula depends on itself, directly or through other cells
- eval_error           a formula fails to compute (root causes only, not knock-on failures)
- inconsistent_formula a formula breaks the pattern its neighbours share when copied (not a
                       series' first formula, nor a total of the column above it)
- hardcoded_number     a typed number sits where its neighbours have a copied formula
- range_omits_cell     SUM/AVERAGE/... stops one short of a value next to its range
- ref_to_empty         a formula reads an empty cell, which silently counts as 0
- unit_outlier         an input is ~100x off the other inputs to the same copied formula

Cells are read from a snapshot (spec.snapshot), never with ws[coord], which in
openpyxl creates the cell it reads.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, get_column_letter

from .spec import CELL_RE, REF_RE, area_bounds, cells_in, evaluate, failing_formulas, is_ref, snapshot, tokens

AGGREGATES = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "SUMPRODUCT"}


@dataclass
class Finding:
    rule: str
    sheet: str
    cell: str
    message: str
    suggestion: str = ""
    confidence: str = "high"  # "medium" when the evidence is also consistent with intent
    group: str = ""  # findings sharing rule and group are one mistake copied to several cells


# ---- helpers --------------------------------------------------------------

def _is_formula(v) -> bool:
    return isinstance(v, str) and v.startswith("=")


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _tokens(f: str):
    try:
        return tokens(f)
    except Exception:  # malformed formula; eval_error reports it
        return []


def _canon(f: str) -> str:
    return "=" + "".join(t.value for t in _tokens(f) if t.type != "WHITE-SPACE").upper()


def _shape(f: str) -> tuple:
    """The formula with every cell reference blanked out."""
    return tuple("REF" if is_ref(t) else (t.type, t.value.upper()) for t in _tokens(f) if t.type != "WHITE-SPACE")


def _families(f: str) -> frozenset:
    names = {t.value[:-1].upper() for t in _tokens(f) if t.type == "FUNC" and t.subtype == "OPEN"}
    return frozenset("AGG" if n in AGGREGATES else n for n in names)


def _copy(formula: str, src: str, dst: str) -> str | None:
    """The formula Excel would show in dst if formula were copied there from src."""
    try:
        return Translator(formula, origin=src).translate_formula(dst)
    except Exception:  # copying would push a reference off the sheet
        return None


def _same_pattern(f1: str, c1: str, f2: str, c2: str) -> bool:
    moved = _copy(f1, c1, c2)
    return moved is not None and _canon(moved) == _canon(f2)


def _rc(coord: str) -> tuple[int, int]:
    col, row = coordinate_from_string(coord)
    return row, column_index_from_string(col)


def _offset(coord: str, dr: int, dc: int) -> str | None:
    r, c = _rc(coord)
    r, c = r + dr, c + dc
    return f"{get_column_letter(c)}{r}" if c >= 1 and r >= 1 else None


def _refs(f: str, sheet: str):
    """(target_sheet, a, b) for every cell or area reference in f; b is None for a single cell."""
    for t in _tokens(f):
        if is_ref(t):
            m = REF_RE.match(t.value)
            yield (m.group("sheet") or sheet).strip("'"), m.group("a"), m.group("b"), t.value


class Book:
    def __init__(self, wb, values):
        self.sheets = wb.sheetnames
        self.grid = snapshot(wb)
        self.values = values

    def get(self, sheet, coord):
        return self.grid.get((sheet, coord)) if coord else None

    def formulas(self):
        return [(s, c, v) for (s, c), v in self.grid.items() if _is_formula(v)]

    def numbers(self):
        return [(s, c, v) for (s, c), v in self.grid.items() if _is_number(v)]

    def formula_at(self, sheet, coord):
        v = self.get(sheet, coord)
        return (coord, v) if _is_formula(v) else None

    def pattern_neighbours(self, sheet, coord):
        """Pairs of formula neighbours that share a copied pattern, nearest first:
        the two sides of the cell (above/below, left/right), then two in a row on one side."""
        def at(dr, dc):
            return self.formula_at(sheet, _offset(coord, dr, dc))

        pairs = [("sides", at(-1, 0), at(1, 0)), ("sides", at(0, -1), at(0, 1))]
        steps = [(-1, 0), (1, 0), (0, -1), (0, 1)]
        pairs += [("one_side", at(dr, dc), at(2 * dr, 2 * dc), at(3 * dr, 3 * dc)) for dr, dc in steps]
        for kind, n1, n2, *rest in pairs:
            if not (n1 and n2):
                continue
            if _same_pattern(n1[1], n1[0], n2[1], n2[0]):
                expected, strict = _copy(n1[1], n1[0], coord), True
            elif kind == "one_side":
                # Written the same way in every row, though not as Excel would copy
                # it: Inputs!B2 typed without $ in each row, or SUM(C$5:C5), SUM(C$6:C6).
                # Only between neighbouring cells: rows two apart can line up by
                # coincidence (B4 = B3*Inputs!$B$3, B6 = B5*Inputs!$B$5).
                # Three cells in a row must agree, so that one wrong cell next to a
                # right one cannot pass for a pattern of its own.
                n3 = rest[0]
                modes = _written_pattern(n1[1], n1[0], n2[1], n2[0])
                if not (n3 and modes and _written_pattern(n2[1], n2[0], n3[1], n3[0]) == modes):
                    continue
                expected, strict = modes and _apply_written(n1[1], n1[0], coord, modes), False
            else:
                continue
            if expected:
                yield kind, n1, n2, (expected, strict)


# ---- patterns written by hand ----------------------------------------------
#
# An Excel copy shifts relative references and keeps $-anchored ones. A model
# (or a person) often writes each row by hand instead, so the $ signs do not say
# what stays fixed. Two formulas share a written pattern when they have the same
# tokens and every reference is either identical in both ("same") or moved by
# exactly the offset between the two cells ("shift"), whatever its $ signs.

def _clean_tokens(f: str):
    return [t for t in _tokens(f) if t.type != "WHITE-SPACE"]


def _move(ref: str, dr: int, dc: int) -> str | None:
    """'C$5:C5' moved by (dr, dc) whatever its $ signs, which are kept as written;
    None if it leaves the sheet."""
    m = REF_RE.match(ref)
    parts = []
    for cell in (m.group("a"), m.group("b")):
        if cell is None:
            continue
        d1, _, d2, _ = CELL_RE.match(cell).groups()
        r, c = _rc(cell.replace("$", ""))
        if r + dr < 1 or c + dc < 1:
            return None
        parts.append(f"{d1}{get_column_letter(c + dc)}{d2}{r + dr}")
    return ((m.group("sheet") + "!") if m.group("sheet") else "") + ":".join(parts)


def _plain(ref: str) -> str:
    return ref.replace("$", "").upper()


def _anchors(ref: str) -> tuple:
    """Where the $ signs sit in a reference: ('$', '', '', '') for $C5."""
    m = REF_RE.match(ref)
    return tuple(CELL_RE.match(c).group(1, 3) for c in (m.group("a"), m.group("b")) if c)


def _written_pattern(f1, c1, f2, c2) -> list | None:
    t1, t2 = _clean_tokens(f1), _clean_tokens(f2)
    if not t1 or len(t1) != len(t2):
        return None
    (r1, k1), (r2, k2) = _rc(c1), _rc(c2)
    modes = []
    for a, b in zip(t1, t2):
        if is_ref(a) and is_ref(b):
            if _anchors(a.value) != _anchors(b.value):
                return None  # written differently ($B$6 in one row, B7 in the next)
            if _plain(a.value) == _plain(b.value):
                modes.append("same")
            elif _plain(_move(a.value, r2 - r1, k2 - k1) or "") == _plain(b.value):
                modes.append("shift")
            else:
                return None
        elif is_ref(a) or is_ref(b) or a.value.upper() != b.value.upper():
            return None
        else:
            modes.append(None)
    return modes if "shift" in modes else None  # identical formulas are not a copied block


def _apply_written(f, src, dst, modes) -> str | None:
    (r1, k1), (r2, k2) = _rc(src), _rc(dst)
    out = []
    for t, mode in zip(_clean_tokens(f), modes):
        if mode == "shift":
            moved = _move(t.value, r2 - r1, k2 - k1)
            if moved is None:
                return None
            out.append(moved)
        else:
            out.append(t.value)
    return "=" + "".join(out)


# ---- rules ----------------------------------------------------------------

def circular_refs(book: Book):
    """Cells that can reach themselves through the formulas they read."""
    deps = defaultdict(set)
    formulas = {(s, c): f for s, c, f in book.formulas()}
    for (s, c), f in formulas.items():
        for target, a, b, _ in _refs(f, s):
            if b is None:
                cell = (target, a.replace("$", ""))
                if cell in formulas:
                    deps[(s, c)].add(cell)
            else:
                deps[(s, c)].update((target, x) for x, v in cells_in(book.grid, target, area_bounds(a, b))
                                    if _is_formula(v))
    for start in formulas:
        seen, stack = set(), list(deps[start])
        while stack:
            node = stack.pop()
            if node == start:
                yield Finding("circular_ref", *start, f"{formulas[start]} depends on its own result",
                              "Remove the reference that leads back to this cell.")
                break
            if node not in seen:
                seen.add(node)
                stack.extend(deps[node])


def eval_errors(book: Book, wb, skip):
    for x in failing_formulas(wb, book.values, book.grid):
        if x["root"] and (x["sheet"], x["cell"]) not in skip:
            yield Finding("eval_error", x["sheet"], x["cell"],
                          f"{x['formula']} does not compute: {x['result'].lstrip('#')}",
                          "Check the cells it reads: " + "; ".join(x["details"]) if x["details"] else "")


def _matches_an_adjacent_formula(book: Book, sheet, coord, f) -> bool:
    """The cell is a copy of the formula above, below, left or right of it."""
    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        n = book.formula_at(sheet, _offset(coord, dr, dc))
        if n and _same_pattern(n[1], n[0], f, coord):
            return True
    return False


def _total_of_column_above(sheet, coord, f) -> bool:
    """=SUM(F3:F4) in F5: an aggregate of the block directly above it."""
    refs = list(_refs(f, sheet))
    if len(refs) != 1 or refs[0][2] is None or refs[0][0] != sheet or "AGG" not in _families(f):
        return False
    c1, r1, c2, r2 = area_bounds(refs[0][1], refs[0][2])
    here_r, here_c = _rc(coord)
    return c1 == c2 == here_c and r1 < r2 == here_r - 1


def _starts_the_series(sheet, coord, f, n1, expected) -> bool:
    """B6 = B2*(1+B$3) under B7 = B6*(1+B$3): the first formula of a chain reads
    its seed from elsewhere. Exempt only when the one difference is the reference
    the next formula uses to point back at this cell."""
    got, want, nxt = (_clean_tokens(x) for x in (f, expected, n1[1]))
    if len(got) != len(want) and _reads_cell(n1[1], n1[0], sheet, coord) and not _reads_cell(f, coord, sheet, None):
        # A seed of another shape (B2 = Inputs!B3 under B3 = B2*(1+rate)): the
        # next formula builds on it and it reads nothing on its own row or column chain.
        return True
    if not len(got) == len(want) == len(nxt):
        return False
    diff = [i for i, (a, b) in enumerate(zip(got, want)) if _plain(a.value) != _plain(b.value)]
    if not diff:
        return False
    for i in diff:
        t = nxt[i]
        if not is_ref(t):
            return False
        m = REF_RE.match(t.value)
        target = (m.group("sheet") or sheet).strip("'")
        if m.group("b") or target != sheet or m.group("a").replace("$", "") != coord:
            return False
    return True


def _reads_cell(f, at, sheet, target) -> bool:
    """f (in cell `at`) reads target directly; target None: reads a cell next to `at`."""
    r, c = _rc(at)
    for s, a, b, _ in _refs(f, sheet):
        if b is None and s == sheet:
            rr, cc = _rc(a.replace("$", ""))
            if target is None and abs(rr - r) + abs(cc - c) == 1:
                return True
            if target is not None and a.replace("$", "") == target:
                return True
    return False


def inconsistent_formulas(book: Book):
    for sheet, coord, f in book.formulas():
        # Part of a copied block already: an edge row compared across the row
        # with neighbours of another pattern.
        if _matches_an_adjacent_formula(book, sheet, coord, f):
            continue
        for kind, n1, _, (expected, strict) in book.pattern_neighbours(sheet, coord):
            # From one side only, compare like with like: a total row under a
            # block of row formulas is a different formula, not a broken copy.
            if kind == "one_side" and _families(n1[1]) != _families(f):
                continue
            # A hand-written pattern says nothing about $ signs, so compare without them.
            same = _canon(expected) == _canon(f) if strict else _plain(_canon(expected)) == _plain(_canon(f))
            if not same:
                if kind == "one_side" and _starts_the_series(sheet, coord, f, n1, expected):
                    break
                # A total row under row formulas (F5 = SUM(F3:F4) under F4 = SUM(B4:E4))
                # is a different formula. Compared with the totals beside it, it is not.
                if (kind == "one_side" and _rc(n1[0])[1] == _rc(coord)[1]
                        and _total_of_column_above(sheet, coord, f)):
                    break
                # Only references differ: almost always a slip. A different function
                # or operator may be intended (MAX for a peak next to SUM for a cost).
                refs_only = _shape(expected) == _shape(f)
                yield Finding("inconsistent_formula", sheet, coord,
                              f"{f} differs from the pattern of {n1[0]} ({n1[1]})",
                              f"If it should follow the pattern: {expected}",
                              "high" if refs_only else "medium")
            break


def hardcoded_numbers(book: Book):
    for sheet, coord, v in book.numbers():
        for _, n1, n2, (expected, _strict) in book.pattern_neighbours(sheet, coord):
            # A starting value that the next formula builds on (B2, C2=B2*1.08...) is fine.
            if any(t == sheet and b is None and a.replace("$", "") == coord for t, a, b, _ in _refs(n1[1], sheet)):
                break
            yield Finding("hardcoded_number", sheet, coord,
                          f"typed number {v} where {n1[0]} and {n2[0]} hold a copied formula",
                          f"Replace with the formula: {expected}")
            break


def ranges_omitting_cells(book: Book):
    for sheet, coord, f in book.formulas():
        items = _tokens(f)
        here_r, here_c = _rc(coord)
        for prev, t in zip(items, items[1:]):
            if not (prev.type == "FUNC" and prev.subtype == "OPEN"
                    and prev.value[:-1].upper() in AGGREGATES and is_ref(t)):
                continue
            m = REF_RE.match(t.value)
            if not m.group("b") or (m.group("sheet") and m.group("sheet").strip("'") != sheet):
                continue
            c1, r1, c2, r2 = area_bounds(m.group("a"), m.group("b"))
            # A one-cell range (=SUM(C$3:C3), a running total's first row) runs in no direction.
            if c1 == c2 == here_c and r1 < r2 < here_r - 1:      # a column above the formula
                nxt = f"{get_column_letter(c2)}{r2 + 1}"
            elif r1 == r2 == here_r and c1 < c2 < here_c - 1:    # a row left of the formula
                nxt = f"{get_column_letter(c2 + 1)}{r2}"
            else:
                continue
            raw = book.get(sheet, nxt)
            # A subtotal right after a block is meant to be left out of it.
            if _is_formula(raw) and "AGG" in _families(raw):
                continue
            v = book.values.get((sheet, nxt), raw)
            if _is_number(v):
                yield Finding("range_omits_cell", sheet, coord,
                              f"{t.value} stops just before {nxt} ({v:g}), which sits between the range and this formula",
                              f"Extend the range to include {nxt}.")


def refs_to_empty(book: Book):
    for sheet, coord, f in book.formulas():
        for target, a, b, text in _refs(f, sheet):
            cell = a.replace("$", "")
            if b is None and target in book.sheets and book.get(target, cell) is None:
                yield Finding("ref_to_empty", sheet, coord, f"{f} reads {text}, which is empty and counts as 0",
                              "Point the reference at the intended input.", group=f"{target}!{cell}")


def unit_outliers(book: Book):
    """Group formulas copied along a row or column; the cells feeding the same
    relative reference in each copy should be comparable quantities."""
    seen = set()
    for group in _copied_groups(book):
        parsed = [_tokens(book.get(s, c)) for s, c in group]
        if len({len(p) for p in parsed}) != 1:
            continue
        for i, t in enumerate(parsed[0]):
            if not is_ref(t) or ":" in t.value or t.value.count("$") == 2:
                continue
            inputs = []
            for (sheet, _), items in zip(group, parsed):
                m = REF_RE.match(items[i].value)
                target, cell = (m.group("sheet") or sheet).strip("'"), m.group("a").replace("$", "")
                v = book.get(target, cell)
                if _is_number(v) and v != 0:
                    inputs.append((target, cell, v))
            if len(inputs) < 3:
                continue
            med = statistics.median(abs(v) for *_, v in inputs)
            for target, cell, v in inputs:
                ratio = abs(v) / med
                if (ratio >= 100 or ratio <= 0.01) and (target, cell) not in seen:
                    seen.add((target, cell))
                    size = f"{ratio:.0f}x" if ratio >= 1 else f"1/{1 / ratio:.0f} of"
                    yield Finding("unit_outlier", target, cell,
                                  f"{v:g} is {size} the typical value ({med:g}) of the inputs it is used alongside",
                                  "Check the unit (thousands vs units, % vs fraction).")


def _copied_groups(book: Book):
    """Runs of 3+ adjacent formula cells (along a row or a column) sharing one pattern."""
    lines = defaultdict(list)
    for sheet, coord, _ in book.formulas():
        r, c = _rc(coord)
        lines[(sheet, "col", c)].append((r, coord))
        lines[(sheet, "row", r)].append((c, coord))
    groups = []
    for (sheet, _, _), cells in lines.items():
        cells.sort()
        run = []
        for pos, coord in cells + [(None, None)]:
            f = book.get(sheet, coord)
            if run and pos == run[-1][0] + 1 and _same_pattern(book.get(sheet, run[0][1]), run[0][1], f, coord):
                run.append((pos, coord))
                continue
            if len(run) >= 3:
                groups.append([(sheet, c) for _, c in run])
            run = [(pos, coord)] if coord else []
    return groups


def check(path: Path) -> list[Finding]:
    wb = load_workbook(path)
    book = Book(wb, evaluate(path))
    cycles = list(circular_refs(book))
    findings = cycles + list(eval_errors(book, wb, skip={(f.sheet, f.cell) for f in cycles}))
    for rule in (inconsistent_formulas, hardcoded_numbers, ranges_omitting_cells, refs_to_empty, unit_outliers):
        findings.extend(rule(book))
    return findings


def grouped(findings: list[Finding]) -> list[list[Finding]]:
    """One entry per mistake: findings that share a rule and group are one
    mistake copied to several cells; every other finding stands alone."""
    groups: dict = {}
    for i, f in enumerate(findings):
        groups.setdefault((f.rule, f.group) if f.group else i, []).append(f)
    return list(groups.values())


def report(path: Path, findings: list[Finding]) -> str:
    """Markdown report: what is wrong, where, and what to do about it."""
    lines = [f"# Review of {Path(path).name}", ""]
    dropped = [f for f in findings if f.confidence == "low"]  # judged intended by the AI
    findings = [f for f in findings if f.confidence != "low"]
    if dropped:
        lines += [f"({len(grouped(dropped))} flagged issue(s) judged intended and dropped: "
                  + "; ".join(f"{g[0].sheet}!{g[0].cell} {g[0].suggestion}" for g in grouped(dropped)) + ")", ""]
    if not findings:
        return "\n".join(lines + ["No issues found."])
    issues = grouped(findings)
    lines += [f"{len(issues)} issue(s) found, in {len({(f.sheet, f.cell) for f in findings})} cell(s).", "",
              "| Cell | Check | Confidence | Problem | Suggested fix |", "|---|---|---|---|---|"]
    for group in issues:
        f = group[0]
        where = f"{f.sheet}!{f.cell}"
        message = f.message
        if len(group) > 1:
            where += f" and {len(group) - 1} more"
            message = f"{f.group} is empty but {len(group)} formulas read it, e.g. {f.message.split(' reads ')[0]}"
        row = [where, f.rule, f.confidence, message, f.suggestion]
        lines.append("| " + " | ".join(x.replace("|", "\\|") for x in row) + " |")
    return "\n".join(lines)
