"""Workbook spec: the JSON shape the generator asks the model for, and helpers to
turn it into an .xlsx file and compute its values."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formula import Tokenizer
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
    return wb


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
    for sheet, coord, _ in formula_cells(wb):
        try:
            values[(sheet, coord)] = xl.evaluate(f"'{sheet}'!{coord}")
        except Exception as e:  # pycel raises on unsupported functions and cycles
            values[(sheet, coord)] = f"#EXC {type(e).__name__}: {e}"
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
