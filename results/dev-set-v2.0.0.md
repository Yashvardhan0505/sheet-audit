# Development set: first measurement (v2.0.0)

Corpus: `qwen2.5:14b`, 44 of 50 topics generated (ws000–ws043). 11 workbooks
evaluate with no failing formulas; errors were planted only in those
(`inject --per-type 2`, seed 0): 137 planted errors.

These 11 workbooks are the **development set**: the rules may be tuned on
them. Final numbers will come from a held-out set generated later.

## Rules-based checker, v2.0.0

| Error type | Planted | Caught | Caught (high only) | New alarms elsewhere |
|---|---|---|---|---|
| absolute_ref_lost | 10 | 9 (90%) | 8 (80%) | 1 |
| circular_ref | 8 | 8 (100%) | 8 (100%) | 0 |
| hardcoded_value | 22 | 13 (59%) | 13 (59%) | 0 |
| range_off_by_one | 19 | 14 (74%) | 14 (74%) | 0 |
| sign_error | 18 | 12 (67%) | 5 (28%) | 0 |
| unit_mismatch | 20 | 3 (15%) | 3 (15%) | 0 |
| wrong_cross_sheet_ref | 20 | 12 (60%) | 12 (60%) | 3 |
| wrong_function | 20 | 12 (60%) | 1 (5%) | 0 |
| **all** | 137 | 83 (61%) | 64 (47%) | 4 |

On the hand-written fixtures the same checker caught 80% (61% high): the
fixtures flattered it.

## Findings on the 11 untouched workbooks: 52

| Check | Findings | Reviewed |
|---|---|---|
| ref_to_empty | 35 | ~6 distinct mistakes copied across cells; all look like real model errors (to be confirmed by hand) |
| range_omits_cell | 10 | False alarms (one-cell ranges); fixed after this run. They sit on a real model error the rules do not catch: a "running total" `=SUM(C$4:C4)` that sums only its own row |
| inconsistent_formula | 7 | Not yet reviewed |

Silent errors in "working" workbooks, pending manual confirmation:

- ws041: 12 growth formulas use `(1+Inputs!D3)`; Inputs!D3 is empty, so growth is 0%.
- ws024: the forecast starts from an empty B2 and grows by an empty B$3; 9 cells read an empty `'Inputs'!B5`.
- ws019: `=Inputs!B5` reads an empty cell.
- ws021: running totals that do not accumulate.

So at least 3 of the 11 workbooks with no visible formula errors compute wrong numbers silently.

## What the checker misses

- `unit_mismatch` (3/20): inputs used by a single formula; nothing structural looks wrong.
- Summary cells on another sheet (`=AVERAGE(OKRs!G2:G7)` → `G6`, `MAX` → `MIN`).
- One-off formulas replaced by a number (`=B11+B13` → `1850.56`).
