# Held-out results: rules vs AI vs hybrid on AI-generated spreadsheets

**Headline.** On 19 workbooks the code had never seen, with 200 planted errors:

- **The rules-based checker caught 64% (95% CI 54–73%).** That is the same as on the development set, so the rules
  were not overfitted to the workbooks they were written on.
- **A local 7B model reviewing alone caught 23% (11–36%).** On workbooks with no planted error, only 3 of its 20
  findings were real mistakes.
- **Combining them works only when the rules lead.**
  - Letting a 14B model judge the rules' uncertain findings raised precision from 79% to 89%. The cost was
    7 points of recall (−12 to −3, paired).
  - Adding the 7B model's extra findings to the rules raised recall by 4 points (+0 to +10). Precision fell
    to 73%, and the run raised 93 new alarms instead of 7.
- **13 of the 19 workbooks contained mistakes the generating model made by itself.** Every formula in them
  computes, so nothing looks broken.

![Catch rate vs precision for each reviewer, with 95% intervals](heldout-chart.svg)

## Results

| Reviewer | Caught | 95% CI | Caught, high confidence only | New alarms | Precision (hand labels) | 95% CI |
|---|---|---|---|---|---|---|
| rules | 127 (64%) | 54–73% | 107 (54%) | 7 | 74/94 (79%) | 69–86% |
| hybrid: rules, with qwen2.5:14b judging the medium-confidence findings | 113 (56%) | 49–64% | 113 (56%) | 12 | 71/80 (89%) | 80–94% |
| union: rules plus qwen2.5:7b on the cells the rules didn't flag | 136 (68%) | 58–77% | 116 (58%) | 93 | 77/105 (73%) | 64–81% |
| ai alone: qwen2.5:7b | 46 (23%) | 11–36% | 46 (23%) | 116 | 3/20 (15%) | 5–36% |

How to read the table:

- **Caught** is a planted error that the reviewer flagged in the right cell. The interval resamples whole workbooks
  (cluster bootstrap, 2,000 draws), because errors planted in the same workbook succeed or fail together.
- **New alarms** are findings on other cells of a workbook that has a planted error.
- **Precision** covers every issue raised on the 19 untouched workbooks. I labelled each one by hand as a real
  mistake or a false alarm. The interval is a Wilson interval.

Difference from the rules, paired error by error. An interval that excludes 0 is a real difference:

| Reviewer | Caught | Caught, high confidence only |
|---|---|---|
| hybrid (14B) | −7 pts (−12 to −3) | **+3 pts (+1 to +6)** |
| union (7B) | +4 pts (+0 to +10) | +4 pts (+0 to +10) |
| ai alone (7B) | **−40 pts (−51 to −28)** | −30 pts (−41 to −19) |

### Development set vs held-out set

| Reviewer | Caught: dev → held-out | Precision: dev → held-out |
|---|---|---|
| rules | 64% → 64% | 9/9 → 79% |
| hybrid | 56% → 56% | 9/9 → 89% |
| union | 70% → 68% | 69% → 73% |
| ai alone | 29% → 23% | 44% → 15% |

The catch rates held up. The rules' precision did not stay at 9/9. That figure came from only 9 issues, and its
interval was already 70–100%.

## Where each reviewer helps and hurts

Planted errors caught, by type:

| Error type | Planted | Rules | Hybrid (14B) | AI alone (7B) |
|---|---|---|---|---|
| `circular_ref` | 11 | **11 (100%)** | 11 | 6 |
| `absolute_ref_lost` | 26 | **24 (92%)** | 24 | 9 |
| `wrong_cross_sheet_ref` | 35 | **31 (89%)** | 31 | 9 |
| `sign_error` | 30 | **25 (83%)** | 16 | 5 |
| `hardcoded_value` | 37 | **19 (51%)** | 19 | 5 |
| `range_off_by_one` | 20 | **9 (45%)** | 9 | 6 |
| `wrong_function` | 24 | 5 (21%) | 0 | **6 (25%)** |
| `unit_mismatch` | 17 | **3 (18%)** | 3 | 0 |

- **Structural errors belong to the rules.** These are cycles, references that lost their `$`, and references
  pointing at the wrong input. They break a pattern that neighbouring cells share, which code can see exactly.
  The 7B model, reading the same workbook as text, finds about a third of them.
- **Semantic errors are the gap.** Examples are `SUM` turned into `AVERAGE`, a typed value standing in for a
  formula, or a unit ×1000. The rules flag few of these. `wrong_function` is the only type where the AI alone
  edges ahead, and even there it finds 1 in 4.
- **The hybrid's trade-off sits in two types.** The 14B judge called 9 real sign errors and all 5 caught
  `wrong_function` errors intended. Those were medium-confidence findings, since a different operator *may* be
  deliberate. On the untouched workbooks the judge dropped 14 rule issues: **11 false alarms and 3 real mistakes**.
  - The hybrid suits a reviewer who wants every flag to count.
  - The rules alone suit a reviewer who would rather check a few more flags than miss a sign error.

## Silent mistakes the generator made by itself

All 19 workbooks compute without a single error value. 13 of them still give wrong numbers:
ho003, ho015, ho016, ho017, ho020, ho026, ho028, ho032, ho037, ho065, ho067, ho071 and ho074. Typical cases:

- **Inputs with labels but no values.** In ho015, ho017, ho020, ho032, ho065, ho067 and ho074, the input sheet
  names each assumption and leaves its value empty. Every total then computes to 0. ho026's input sheet is
  empty, and ho037 put its labels in column C and its values nowhere.
- **A missing bracket.** ho067 B2 computes `^A2-1` without brackets, so a site count comes out as −1. Its year
  column is stuck at 2.
- **The right shape, the wrong input.** ho016's on-call load multiplies by the growth rate (Inputs!B3) where the
  load factor (Inputs!B2) belongs. The formula is consistent down the column and references a real, filled
  input, so **no reviewer found it**. It surfaced during labelling. The AI flagged that cell, but for a
  different reason.
- **A broken sequence.** In ho003 a year is missing in A4, so the year count restarts at 1.
- **A plausible but meaningless column.** In ho071, "New Subscribers" is 1 in every row, so the column holds
  growth factors, not subscribers.

None of these show up as an error value. That is the main lesson for anyone reviewing AI-built spreadsheets:
*computes* is not *correct*. The rules found most of them with one check, `ref_to_empty` (a formula reading an
empty cell). Every issue that check raised was labelled a real mistake. The rules' false alarms all came from
the pattern checks, mostly `inconsistent_formula`. The remaining cases could only be found by reading what the
cells mean.

## Method

- **Workbooks.** qwen2.5:14b generated a workbook for each of 80 engineering topics that are not in the
  development list (seeds 1000–1079), using the same prompt as the development set.
  - 78 produced a valid spec.
  - 59 contained a formula that fails to compute and were set aside, as on the development set.
  - That leaves 19 workbooks.
- **Planted errors.** Each workbook got up to 2 variants per error type, where the type had a place to act, with
  one planted error per file (`inject --per-type 2 --seed 0`). That gives 200 planted errors in total.
- **Reviewers.** Models run locally with Ollama, at temperature 0 with a fixed seed. Every model answer is
  saved in `data_heldout/reviews/`, so the tables reproduce without a model.
- **Frozen code.** The plan was committed before any held-out workbook existed
  ([protocol](heldout-protocol.md)). The code was tagged `heldout-freeze` first, and the table header shows the
  version it ran on (`heldout-freeze-2-g38bc4a4`).
  - `git diff heldout-freeze -- sheet_audit tests pyproject.toml` is empty for every result here.
  - No rule, prompt or threshold changed after the run.
- **Labels.** Every issue that a reviewer raised on an untouched workbook was labelled: 105 for the rules and
  union, then 9 more that only the AI raised.
  - The question asked was "is the formula *in this cell* wrong?" A correct formula that reads an empty input
    is a false alarm for that cell; the empty input is counted once, where it is.
  - The author labelled the issues, with suggested answers from an AI assistant, and reviewed each one.

## Limitations

- **Labels.** Precision rests on one person's labels. A blind second pass, done two or more days later, will give
  Cohen's kappa, as the protocol requires. Disagreements will then be settled, and precision updated if any
  label changes. Until then, precision is provisional.
- **Sample size.** There are 19 workbooks, so the intervals are wide. Rules vs union on recall (+0 to +10) is
  at the edge of significance.
- **Small models.** The models are 7B and 14B, running on an 8 GB laptop GPU. A frontier model would build
  richer workbooks and review them better. The result here is the gap between rules and a *local* model.
- **Planted errors.** One planted error per file, from 8 types. Real errors interact, and `unit_mismatch` only
  models a ×1000 slip.
- **Selection.** Only workbooks that compute cleanly are scored. Those are 19 of 78, so the set leans towards
  simpler workbooks.
- **Unusable answers.** 2 of 219 AI answers could not be used, and those workbooks count as "nothing found".

## Reproduce

No model needed: every answer is saved.

```bash
git clone https://github.com/Yashvardhan0505/sheet-audit
cd sheet-audit
pip install -e ".[dev]"
python -m sheet_audit --data data_heldout build                       # workbooks from the saved specs
python -m sheet_audit --data data_heldout inject --per-type 2 --seed 0  # the same 200 planted errors
python -m sheet_audit --data data_heldout compare rules hybrid@qwen2.5:14b union@qwen2.5:7b ai@qwen2.5:7b
```

The run ends with "0 newly asked". Per-type numbers: `python -m sheet_audit --data data_heldout score --reviewer rules`.
