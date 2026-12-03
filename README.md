# sheet-audit

When an AI model builds a spreadsheet, what goes wrong, and what catches it best:
a rules-based checker, an AI reviewer, or both together?

This repo builds a test set of AI-generated engineering spreadsheets, plants
known errors in them, and (in later stages) measures how many each reviewer
catches.

## Status

| Week | Stage | State |
|---|---|---|
| 1 | Generate spreadsheets, plant errors with ground truth | **done** (generator not yet run on the full 50 topics) |
| 2 | Rules-based checker (formula graph, pattern breaks, recalculation) | next |
| 3 | AI reviewer + human review of 30 sheets | |
| 4 | Evaluation, results site | |

## How it works

1. **Generate** (`sheet_audit/generate.py`). Claude gets one of 50 engineering
   topics (cloud cost estimate, capacity plan, hiring budget...) and returns
   the workbook as JSON (structured output): every cell is `{ref, type, value}`.
   The JSON spec is saved in `data/specs/` and is the source of truth; the
   `.xlsx` is built from it. Every formula is then computed with
   [pycel](https://github.com/dgorissen/pycel), and formulas that don't
   evaluate are logged in `data/clean/index.json`. Those workbooks are kept:
   errors the model makes on its own are part of the study.
2. **Inject** (`sheet_audit/inject.py`). Each variant workbook gets exactly one
   planted error, recorded in `data/injected/ground_truth.jsonl` with sheet,
   cell, before, after and a note.

### Error types

| Type | Example |
|---|---|
| `hardcoded_value` | `=B5*Inputs!$B$2*Inputs!$B$4` → `560.64` |
| `range_off_by_one` | `=SUM(E2:E5)` → `=SUM(E2:E4)` |
| `absolute_ref_lost` | `=C4*Inputs!$B$3` → `=C4*Inputs!B5` |
| `wrong_function` | `=SUM(G2:G5)` → `=AVERAGE(G2:G5)` |
| `sign_error` | `=E3+F3+G3` → `=E3+F3-G3` |
| `unit_mismatch` | input `200` → `200000` |
| `wrong_cross_sheet_ref` | `=D2*Inputs!B6` → `=D2*Inputs!B7` |
| `circular_ref` | `=SUM(H2:H5)` in H6 → `=SUM(H2:H6)` |

Formulas are edited through openpyxl's formula tokenizer, not with string
replacement, so an edit can't land inside a sheet name or a string.

## Run it

```bash
pip install -e ".[dev]"
python -m pytest
```

Generating needs Claude API credentials (`ant auth login`, or set
`ANTHROPIC_API_KEY`):

```bash
python -m sheet_audit generate --limit 3   # try a few first
python -m sheet_audit generate             # all 50 topics; resumes where it stopped
python -m sheet_audit inject --per-type 2
```

## Tests

- Every injector changes exactly one cell, and it is the cell in the ground truth.
- Injected formulas still parse.
- A planted circular reference really fails to evaluate.
- Injection is deterministic for a given seed.

## Known limitations

- The generation prompt asks for an inputs sheet, cross-sheet references and
  absolute references, so injectors have somewhere to act. That makes the
  corpus more structured than typical spreadsheets.
- One planted error per file. Real spreadsheets can have several interacting errors.
- `unit_mismatch` only models a ×1000 slip.
- `tests/fixtures/cloud_cost.json` is hand-written, so the tests don't depend on the API.
