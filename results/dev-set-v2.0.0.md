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

## Hand labels (development set, rules v2.0.0 + one-cell range fix)

12 issues on the untouched workbooks, labelled by hand: 8 real mistakes the
generating model made, 3 false alarms, 1 a judgement call. The checker was right
for the wrong reason twice (it flagged a pattern break; the real fault was
elsewhere in the same formula).

Real mistakes, all in workbooks where every formula computes:

| Workbook | Mistake | Effect |
|---|---|---|
| ws004 | month 2 uses month 1's index (`$A2` in row 3), total reads the wrong row | month 2 repeats month 1; projection off by a month |
| ws019 | Tool C's price reads an empty input | Tool C looks free in a vendor comparison |
| ws021 | "inputs" `$B$5`, `$B$7`, `$B$9` point at the Sprint column | ideal burndown = 3 × 5; backlog starts at −23 |
| ws024 | assumptions labelled but never filled in | the whole credit forecast is 0 |
| ws024 | month 1 total uses current credits, not the forecast | month 1 computed unlike the rest |
| ws041 | growth rate reads an empty input; a 5% rate counted as "Low Bugs" | 0% growth; a rate added to bug counts |

False alarms, each fixed after labelling (rules unchanged on 455 planted errors
over 4 seeds): an edge row compared across the row instead of down its column
(ws002 ×2), and a Total row compared with the row formulas above it (ws040).
A series' first formula reading its seed from elsewhere (ws024) is also exempt now.

## AI reviewers, first trial (qwen2.5:7b, 16 planted errors, fixed sample)

| Reviewer | Caught | Caught (high) | New alarms | Issues on untouched | Precision (labels) |
|---|---|---|---|---|---|
| rules | 6 (38%) | 3 (19%) | 0 | 11 | 73% |
| judge-all hybrid | 3 (19%) | 2 (12%) | 12 | 10 | 70% |
| ai alone | 3 (19%) | 3 (19%) | 16 | 18 | mostly unlabelled |

- The model judged 40 of 50 rule findings "intended", real ones included, so the
  judge-all hybrid lost half of what the rules caught.
- Its verdicts were unstable: the 12 cells reading the empty growth rate in ws041
  were "intended" in the original and "mistake" in a copy with one unrelated change.
- 0 of 41 model answers were unusable (structured output held).
- The AI alone caught 2 sign errors and 1 typed number, which the rules miss or
  rate medium, at the cost of 16 alarms on other cells.

Changed after this trial: the hybrid now asks the model only about medium
findings (`judge-all` keeps the first design for comparison), and `union` adds
the AI's findings to the rules'.

## Hand labels of the AI's findings (qwen2.5:7b, untouched workbooks in the trial)

16 issues the AI raised on cells the rules did not flag:

| Verdict | Count | Examples |
|---|---|---|
| Real mistake | 2 | ws017 F2, G2: "costs" multiply by `$D$3` / `$C$3`, February's MTTR and incident count, as if they were hourly rates. The rules miss this: every row is wrong the same way |
| False alarm: the "fix" is the formula already there | 10 | ws025 F2–F7, ws017 D2/E2, ws019 C2, ws002 F9 |
| False alarm: the fix would add an error | 2 | remove `$` from fixed inputs (ws002 B2); `AVERAGE(B6:B16)` in B16, a circular reference (ws024) |
| False alarm / judgement call | 2 | ws004 E5 (assumes a running total), ws024 B12 |

- Precision of the AI's own findings: 2 of 16 (13%).
- Where it was right, its fixes were wrong too (`$B$2` is the text "Jan").
- Changed after labelling: a finding whose proposed fix equals the current
  formula is dropped (removes 10 of the 14 false alarms, no real ones).

Mistakes no reviewer flagged, found while labelling: ws024 row 11 (month 10
has no formulas, so the 10-month total covers 9); ws041 E2 (a 5% rate summed
with bug counts).

## Full development run: five reviewers, 137 planted errors

11 workbooks, 137 planted errors, labels on the 11 untouched workbooks.
AI answers: 431 model calls, 0 unusable. Times on a laptop RTX 5050 (8 GB):
the 7B reviews a workbook in about 3.6 s; the 14B hybrid needs a call only
for workbooks with medium findings.

| Reviewer | Caught | Caught (high only) | New alarms | Issues on untouched | Precision (labels) |
|---|---|---|---|---|---|
| rules | 80 (58%) | 62 (45%) | 3 | 8 | 8/8 |
| **hybrid, qwen2.5:14b judges medium findings** | 70 (51%) | **70 (51%)** | 4 | 7 | 7/7 |
| union, rules + qwen2.5:7b | **89 (65%)** | 71 (52%) | 77 | 15 | 10/15 (67%) |
| ai alone, qwen2.5:7b | 40 (29%) | 40 (29%) | 96 | 9 | 4/9 (44%) |
| judge-all, qwen2.5:7b judges every finding | 32 (23%) | 28 (20%) | 59 | 5 | 5/5 |

Per error type, caught (high only):

| Error type | Planted | rules | hybrid 14B | union | ai 7B | judge-all 7B |
|---|---|---|---|---|---|---|
| absolute_ref_lost | 10 | 9 (8) | 8 (8) | 9 (8) | 3 (3) | 2 (2) |
| circular_ref | 8 | 8 (8) | 8 (8) | 8 (8) | 4 (4) | 8 (8) |
| hardcoded_value | 22 | 13 (13) | 13 (13) | 14 (14) | 4 (4) | 6 (6) |
| range_off_by_one | 19 | 14 (14) | 14 (14) | 15 (15) | 6 (6) | 4 (4) |
| sign_error | 18 | 11 (4) | 10 (10) | 13 (6) | 9 (9) | 3 (2) |
| unit_mismatch | 20 | 3 (3) | 3 (3) | 4 (4) | 2 (2) | 0 (0) |
| wrong_cross_sheet_ref | 20 | 12 (12) | 12 (12) | 13 (13) | 3 (3) | 6 (6) |
| wrong_function | 20 | 10 (0) | 2 (2) | 13 (3) | 9 (9) | 3 (0) |

Findings:

1. **The 14B hybrid is the most trustworthy reviewer.** Everything it keeps is
   high confidence, with 4 new alarms and no labelled false alarms. It confirmed
   sign errors the rules rated medium (high-confidence sign catches 4 → 10), but
   called 8 of 10 wrong-function catches intended: MAX next to SUM reads as a choice.
2. **Model size decides whether the AI can judge.** The 7B called 80% of rule
   findings intended and flipped verdicts between near-identical workbooks
   (59 new alarms); the 14B, given only medium findings, did neither.
3. **The 7B alone is a noisy finder** (96 new alarms for 40 catches), but it finds
   sign and function errors without any rules, and the ws017 rate mistake no rule sees.
4. **Union finds the most** (65%) at 77 new alarms. Choosing between union and the
   14B hybrid is a recall-versus-reviewer-time decision.
5. **Suggested fixes from the 7B were wrong in nearly every labelled case**, twice
   in a way that would add a planted error type (lost `$`, a circular range).

Caveats: this is the development set, used to tune the rules and the no-change
filter. The three rule fixes made after hand labelling removed all labelled false
alarms but cost 3 planted catches here (83 → 80: one sign error, two wrong
functions) though none on the fixtures. GPU inference is not fully repeatable at
temperature 0 (one 7B answer aborted once and succeeded on rerun). Final numbers
come from the held-out set.

## Rules, after the dev-set review: formulas written by hand in every row

Reproducing the run from the specs showed where the three catches lost to the
label fixes went. Two (ws021 E3/E4) had been caught only by the broken
one-cell-range rule, which flagged every cell of that column, clean or not.
Nothing else caught them because the model writes some columns by hand,
the same in every row but not as Excel would copy them (`E4-SUM(C$5:C5)`,
`E5-SUM(C$6:C6)`, or `Inputs!B2` without `$` in every row of ws004). The
checker now also treats three neighbouring cells as a pattern when each
reference is identical in all of them or moves with the row, written with the
same `$` signs. The seed of such a chain is exempt.

| Rules on the 137 planted errors | Caught | Caught (high) | New alarms | Issues on untouched |
|---|---|---|---|---|
| v2.0.0 | 83 (61%) | 64 (47%) | 4 | 18 (10 false alarms) |
| after the label fixes | 80 (58%) | 62 (45%) | 3 | 8, all real |
| with hand-written patterns | **88 (64%)** | **66 (48%)** | **2** | 9, all real (new: ws004 B3, C3, the `$A2` slip found by hand) |

On the fixtures over 4 seeds: one more catch on each, no new alarms.

## Final development-set comparison (rules with hand-written patterns)

| Reviewer | Caught | Caught (high only) | New alarms | Issues on untouched | Precision (labels) |
|---|---|---|---|---|---|
| rules | 88 (64%) | 66 (48%) | 2 | 9 | 9/9 |
| **hybrid, qwen2.5:14b judges medium findings** | 77 (56%) | **77 (56%)** | 2 | 9 | 9/9 |
| union, rules + qwen2.5:7b | **96 (70%)** | 74 (54%) | 69 | 16 | 11/16 (69%) |
| ai alone, qwen2.5:7b | 40 (29%) | 40 (29%) | 96 | 9 | 4/9 (44%) |
| judge-all, qwen2.5:7b (earlier rules) | 32 (23%) | 28 (20%) | 59 | 5 | 5/5 |

Per error type, caught (high only):

| Error type | Planted | rules | hybrid 14B | union |
|---|---|---|---|---|
| absolute_ref_lost | 10 | 9 (9) | 9 (9) | 9 (9) |
| circular_ref | 8 | 8 (8) | 8 (8) | 8 (8) |
| hardcoded_value | 22 | 14 (14) | 14 (14) | 15 (15) |
| range_off_by_one | 19 | 14 (14) | 14 (14) | 15 (15) |
| sign_error | 18 | 15 (4) | 13 (13) | 16 (5) |
| unit_mismatch | 20 | 3 (3) | 3 (3) | 4 (4) |
| wrong_cross_sheet_ref | 20 | 14 (14) | 14 (14) | 15 (15) |
| wrong_function | 20 | 11 (0) | 2 (2) | 14 (3) |

- The 14B hybrid turns the rules' medium findings into decisions: 9 sign errors
  confirmed to high confidence, at the cost of 9 wrong-function catches it
  judged intended. Same alarms and precision as the rules; 11 more catches a
  reviewer can act on without a second look.
- Union is the recall option: 96 of 137 (70%), for 69 new alarms.
- Unit mismatches stay at 15–20% for every reviewer: an input in the wrong
  unit looks like any other number unless you know what it means.
