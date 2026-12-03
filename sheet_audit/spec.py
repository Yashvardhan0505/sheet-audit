"""Workbook spec: the JSON shape the generator asks the model for, and helpers to
turn it into an .xlsx file and compute its values."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, range_boundaries
from pycel import ExcelCompiler

# pycel logs every failing formula; we collect failures in problems() instead.
logging.getLogger("pycel").setLevel(logging.CRITICAL)

# JSON schema used for structured output. Every cell is a string plus a type so
# the model can't blur "a number" and "a formula that looks like a number".
SPEC_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "sheets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "cells": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "ref": {"type": "string"},
                                "type": {"type": "string", "enum": ["text", "number", "formula"]},
                                "value": {"type": "string"},
                            },
                            "required": ["ref", "type", "value"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["name", "cells"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "sheets"],
    "additionalProperties": False,
}


def _to_number(text: str):
    """Parse '1,200', '$40' or '15%' the way Excel would on typing. None if not a number."""
    t = text.strip().replace(",", "").replace("$", "")
    scale = 1
    if t.endswith("%"):
        t, scale = t[:-1], 0.01
    try:
        v = float(t) * scale
    except ValueError:
        return None
    return int(v) if v.is_integer() else v


def _looks_like_formula(formula: str) -> bool:
    try:
        items = tokens(formula)
    except Exception:
        return False
    return any(is_ref(t) or t.type == "FUNC" for t in items)


def build_workbook(spec: dict, issues: list[str] | None = None) -> Workbook:
    """Build the workbook, tolerating what small models get wrong. Each repair is
    appended to `issues`, since those slips are errors the model made itself."""
    issues = [] if issues is None else issues
    wb = Workbook()
    wb.remove(wb.active)
    for sheet in spec["sheets"]:
        ws = wb.create_sheet(sheet["name"][:31])
        for cell in sheet["cells"]:
            ref, kind, value = cell["ref"].strip().upper(), cell["type"], cell["value"]
            where = f"{ws.title}!{ref}"
            if value.strip() == "":
                issues.append(f"{where}: empty {kind} cell skipped")
                continue
            if value.startswith(">"):
                # qwen2.5:7b under schema-constrained output prefixes values with '>'
                issues.append(f"{where}: stray '>' prefix removed from {value!r}")
                value = value[1:]
            if kind == "number":
                num = _to_number(value.removeprefix("="))
                formula = value if value.startswith("=") else "=" + value
                if num is not None:
                    value = num
                elif _looks_like_formula(formula):
                    issues.append(f"{where}: number cell holds formula {formula!r}, kept as formula")
                    value = formula
                else:
                    issues.append(f"{where}: number cell holds {value!r}, kept as text")
            elif kind == "formula" and not value.startswith("="):
                value = "=" + value
            try:
                ws[ref] = value
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                issues.append(f"{where}: invalid cell reference skipped ({e})")
        _fit_columns(ws)
    return wb


def _fit_columns(ws) -> None:
    """Widen columns to fit labels, so the sheet is readable when reviewed by hand."""
    for col in ws.iter_cols():
        width = max((len(str(c.value)) for c in col
                     if c.value is not None and not str(c.value).startswith("=")), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(max(width, 10) + 2, 50)


def formula_cells(wb: Workbook):
    """Yield (sheet_name, coordinate, formula) for every formula cell."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    yield ws.title, c.coordinate, c.value


def evaluate(path: Path) -> dict[tuple[str, str], object]:
    """Compute every formula cell. Errors come back as strings starting with '#'
    or as the exception text, so callers can spot broken workbooks."""
    xl = ExcelCompiler(filename=str(path))
    wb = load_workbook(path)
    values = {}
    for sheet, coord, f in formula_cells(wb):
        try:
            items = tokens(f)
        except Exception as e:  # e.g. an extra ')' or an unclosed '"'; Excel rejects these too
            values[(sheet, coord)] = f"#SYNTAX: formula cannot be parsed ({type(e).__name__})"
            continue
        try:
            values[(sheet, coord)] = xl.evaluate(f"'{sheet}'!{coord}")
        except Exception as e:  # pycel raises on unsupported functions and cycles
            last = (str(e).strip().splitlines() or [""])[-1]  # pycel includes a traceback
            values[(sheet, coord)] = f"#EXC {type(e).__name__}: {last}"
            # After an error (a cycle especially) pycel's state is left broken and
            # later, unrelated cells fail too. Start a fresh compiler.
            xl = ExcelCompiler(filename=str(path))
        # pycel reads '$Inputs!B4' as Inputs!B4, but Excel rejects the formula.
        if any(t.type == "OPERAND" and t.subtype == "RANGE" and t.value.startswith("$") and "!" in t.value
               for t in items):
            values[(sheet, coord)] = "#SYNTAX: '$' before a sheet name is not valid Excel"
    return values


def problems(values: dict) -> list[str]:
    return [f"{s}!{c}: {v}" for (s, c), v in values.items() if isinstance(v, str) and v.startswith("#")]


# ---- formula token helpers ------------------------------------------------

REF_RE = re.compile(
    r"^(?:(?P<sheet>'[^']+'|[A-Za-z0-9_.]+)!)?"
    r"(?P<a>\$?[A-Z]{1,3}\$?\d+)(?::(?P<b>\$?[A-Z]{1,3}\$?\d+))?$"
)
CELL_RE = re.compile(r"^(\$?)([A-Z]{1,3})(\$?)(\d+)$")


def tokens(formula: str):
    return Tokenizer(formula).items


def render(items) -> str:
    return "=" + "".join(t.value for t in items)


def is_ref(tok) -> bool:
    return tok.type == "OPERAND" and tok.subtype == "RANGE" and REF_RE.match(tok.value) is not None


def shift_cell(cell: str, drow: int) -> str | None:
    """Move a cell reference like '$B$4' by drow rows, keeping its $ markers."""
    d1, col, d2, row = CELL_RE.match(cell).groups()
    new = int(row) + drow
    return f"{d1}{col}{d2}{new}" if new >= 1 else None


def snapshot(wb) -> dict[tuple[str, str], object]:
    """The non-empty cells, read once. Look cells up here, never with ws[coord]:
    in openpyxl reading a cell creates it, and one reference to XFD1048576 then
    makes the sheet a million rows by 16k columns."""
    return {(ws.title, c.coordinate): c.value
            for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None}


def area_bounds(a: str, b: str) -> tuple[int, int, int, int]:
    """(min_col, min_row, max_col, max_row) of the area a:b, ignoring $ markers."""
    return range_boundaries(f"{a}:{b}".replace("$", ""))


def cells_in(grid, sheet, bounds):
    """(coord, value) for the non-empty cells of sheet inside bounds."""
    c1, r1, c2, r2 = bounds
    for (s, coord), v in grid.items():
        if s == sheet:
            col, row = coordinate_from_string(coord)
            if c1 <= column_index_from_string(col) <= c2 and r1 <= row <= r2:
                yield coord, v


def is_err(v) -> bool:
    return isinstance(v, str) and v.startswith("#")


def failing_formulas(wb, values, grid=None) -> list[dict]:
    """Every formula that fails, with what the cells it reads hold. A failure is a
    root cause when none of its inputs (other than itself, in a cycle) hold an
    error: that is where the mistake is. The others fail because an input failed."""
    grid = snapshot(wb) if grid is None else grid
    out = []
    for sheet, coord, f in formula_cells(wb):
        result = values[(sheet, coord)]
        if not is_err(result):
            continue
        details, upstream_error = [], False
        try:
            items = tokens(f)
        except Exception:
            items = []
            details.append("the formula cannot be parsed (unbalanced brackets or quotes)")
        for t in items:
            if not (t.type == "OPERAND" and t.subtype == "RANGE"):
                continue
            ref, note = t.value, ""
            if ref.startswith("$") and "!" in ref and REF_RE.match(ref[1:]):
                # Excel rejects '$' before a sheet name; pycel reads past it
                ref, note = ref[1:], "  ('$' before a sheet name is not valid Excel)"
            m = REF_RE.match(ref)
            if m is None:
                details.append(f"{t.value}: not a valid cell reference")
                continue
            target = (m.group("sheet") or sheet).strip("'")
            if target not in wb.sheetnames:
                details.append(f"{t.value}: sheet '{target}' does not exist")
                continue
            if m.group("b"):
                bounds = area_bounds(m.group("a"), m.group("b"))
                size = (bounds[2] - bounds[0] + 1) * (bounds[3] - bounds[1] + 1)
                vals = [values.get((target, c), v) for c, v in cells_in(grid, target, bounds)
                        if (target, c) != (sheet, coord)]
                errs = sum(is_err(v) for v in vals)
                text = sum(isinstance(v, str) and not is_err(v) for v in vals)
                upstream_error |= errs > 0
                details.append(f"{t.value}: {size} cells, {text} text, {size - len(vals)} empty, {errs} errors{note}")
            else:
                c = m.group("a").replace("$", "")
                v = values.get((target, c), grid.get((target, c)))
                upstream_error |= is_err(v) and (target, c) != (sheet, coord)
                details.append(f"{t.value} = {v!r}{note}")
        out.append({"sheet": sheet, "cell": coord, "formula": f, "result": result,
                    "details": details, "root": not upstream_error})
    return out


def explain(path: Path) -> list[str]:
    """Readable version of failing_formulas, marking root causes [ROOT]."""
    out = []
    for x in failing_formulas(load_workbook(path), evaluate(path)):
        tag = "  [ROOT]" if x["root"] else ""
        out.append(f"{x['sheet']}!{x['cell']}  {x['formula']}  ->  {x['result']}{tag}")
        out.extend("    " + d for d in x["details"])
    return out
