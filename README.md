# sheet-audit

[![tests](https://github.com/Yashvardhan0505/sheet-audit/actions/workflows/tests.yml/badge.svg)](https://github.com/Yashvardhan0505/sheet-audit/actions/workflows/tests.yml)

When an AI model builds a spreadsheet, what goes wrong, and what catches it best:
a rules-based checker, an AI reviewer, or both together?

This repo builds a test set of AI-generated engineering spreadsheets, plants
known errors in them, and measures how many errors each reviewer catches and how
often its flags are right.

## Results (held-out set)

These are 19 workbooks the code never saw, with 200 planted errors. The models
are local and free (qwen2.5 7B and 14B). Each figure has a 95% interval. The full
write-up is [results/heldout-v3.0.0.md](results/heldout-v3.0.0.md).

| Reviewer | Caught | Precision (hand labels) |
|---|---|---|
| rules | 64% (54–73%) | 79% (69–86%) |
| **hybrid**: rules, with a 14B model judging the uncertain findings | 56% (49–64%) | **89% (80–94%)** |
| union: rules plus 7B findings | **68% (58–77%)** | 73% (64–81%) |
| AI alone (7B) | 23% (11–36%) | 15% (5–36%) |

![Catch rate vs precision for each reviewer](results/heldout-chart.svg)

- **Rules beat a local model by 40 points** (paired, −51 to −28 for the model).
  They catch the same share as on the development set, so they generalise.
- **The hybrid trades 7 points of recall for 10 points of precision.** It drops
  11 false alarms and 3 real mistakes.
- **13 of 19 workbooks are silently wrong.** Every formula computes, but the
  numbers are wrong: empty inputs, a missing bracket, the wrong input in a
  consistent column.
- Precision rests on the author's labels. A blind second pass for Cohen's
  kappa is pending ([protocol](results/heldout-protocol.md)).

## Status

| Week | Stage | State |
|---|---|---|
| 1 | Generate spreadsheets, plant errors with ground truth | **done** |
| 2 | Rules-based checker and scoring | **done**; first real numbers in [results/dev-set-v2.0.0.md](results/dev-set-v2.0.0.md) |
| 3 | AI reviewer, hybrid reviewer, hand labels | **done** on the development set: [results](results/dev-set-v2.0.0.md) |
| 4 | Held-out evaluation with confidence intervals, write-up | **done**: [write-up](results/heldout-v3.0.0.md), following the [protocol](results/heldout-protocol.md); label-agreement pass pending |

## How it works

1. **Generate** (`sheet_audit/generate.py`). A local open-weight model, run
   with [Ollama](https://ollama.com), gets one of 50 engineering topics (cloud
   cost estimate, capacity plan, hiring budget...) and returns the workbook as
   JSON constrained to a schema: every cell is `{ref, type, value}`. No paid
   API is needed, and a fixed seed per topic makes reruns reproducible.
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

## The rules-based checker

`python -m sheet_audit check file.xlsx` prints a review as a Markdown table:
cell, check, confidence, problem and a suggested fix. The checks are standard
spreadsheet-auditing rules, written without reference to how errors are
planted:

| Check | Flags |
|---|---|
| `circular_ref` | a formula that depends on its own result (found from the formulas, not from evaluator errors) |
| `eval_error` | a formula that fails to compute; only the root cause, not every formula downstream of it |
| `inconsistent_formula` | a formula that breaks the pattern its neighbours share when copied. **High** confidence when only references differ; **medium** when a function or operator differs, since that may be intended (MAX for a peak next to SUM for a cost) |
| `hardcoded_number` | a typed number where neighbours hold a copied formula (but not a starting value the next formula builds on) |
| `range_omits_cell` | SUM/AVERAGE/... stopping one short of a value between the range and the formula (subtotals excepted) |
| `ref_to_empty` | a reference to an empty cell, which silently counts as 0 |
| `unit_outlier` | an input ~100x off the other inputs to the same copied formula |

Example, for a planted `absolute_ref_lost` (the suggested fix restores the original):

| Cell | Check | Confidence | Problem | Suggested fix |
|---|---|---|---|---|
| Hires!E3 | inconsistent_formula | high | `=B3*Inputs!B3*D3/12*(1+Inputs!B7)` differs from the pattern of E2 | `=B3*Inputs!B3*D3/12*(1+Inputs!$B$6)` |
| Hires!E3 | ref_to_empty | high | reads Inputs!B7, which is empty and counts as 0 | Point the reference at the intended input. |

`python -m sheet_audit score` runs the checker on every planted-error file and
reports, per error type, how many it caught and how many new alarms it raised
on other cells. `--misses` lists what it missed.

### First results (hand-written fixtures only)

On the 3 fixtures in `tests/fixtures/` with 114 planted errors: **80% caught,
61% at high confidence, 0 new alarms**, and 2 medium findings on the untouched
workbooks (a column that deliberately mixes MAX and SUM). The misses are the
semantic cases: `MAX` turned into `MIN` under "Most expensive role", or a 10%
discount typed as 100. Spotting those needs to know what a cell *means*, which
is what the AI reviewer (week 3) will be tested on.

These numbers are optimistic: the same person wrote the fixtures and the
rules. The real measurement is on the generated corpus.

## Development-set results

137 planted errors in 11 AI-generated workbooks; precision from hand labels of
what each reviewer flags on the untouched workbooks.

| Reviewer | Caught | Caught (high only) | New alarms | Precision |
|---|---|---|---|---|
| rules | 64% | 48% | 2 | 9/9 |
| **hybrid (qwen2.5:14b judges medium findings)** | 56% | **56%** | 2 | 9/9 |
| union (rules + qwen2.5:7b) | **70%** | 54% | 69 | 69% |
| ai alone (qwen2.5:7b) | 29% | 29% | 96 | 44% |

At least 6 of the 11 workbooks whose formulas all compute give wrong numbers
anyway (an empty growth rate, a forecast that is all zeros, a vendor priced at
$0). Details and caveats: [results/dev-set-v2.0.0.md](results/dev-set-v2.0.0.md).
These are **development-set** numbers: the rules were tuned on these
workbooks, so they are optimistic. The numbers to quote come from a held-out
set of 80 new topics, scored once with the code frozen beforehand
([protocol](results/heldout-protocol.md)); see [Results](#results-held-out-set) above.
Dev table with intervals: [results/dev-set-compare.md](results/dev-set-compare.md).

## Reviewers

| Reviewer | How it works | Cost |
|---|---|---|
| `rules` | the checks above | instant |
| `ai` | a local model reads the whole workbook (each row as `REF: value`, formulas with the value they compute) and lists the cells it thinks are wrong | one model call per workbook |
| `hybrid` | the rules find candidates. High-confidence ones are kept; the model reads the workbook and judges each **medium** one a mistake (kept, raised to high) or intended (dropped). A cycle or a formula that fails to compute is a fact and skips the model | one shorter call per workbook with medium findings |
| `judge-all` | the first hybrid: the model judges every rule finding. Kept for comparison: a 7B model called 80% of findings intended, real ones included | one call per workbook with findings |
| `union` | the rules, plus what the AI flags on cells the rules did not | reuses the `ai` answers |

All are scored the same way, on the same planted errors. Model answers
are cached in `data/reviews/<model>/<reviewer>/`, keyed by a hash of the
model and the exact prompt (which holds the workbook as text), so an interrupted
run resumes, rescoring is free, and a fresh clone reproduces the tables without
running a model.
The model runs at temperature 0 with a fixed seed.

### Hand labels

A finding on a workbook nobody planted an error in is either a false alarm or
a mistake the generating model made by itself. `label` shows each one with the
rows around it and asks: **m** real mistake, **f** false alarm, **s** skip,
**q** quit. The question is whether the formula *in that cell* is wrong: a correct
formula that shows 0 because an input is empty is a false alarm for that cell;
the empty input is the mistake, and it counts once. Labels are saved per issue
(cell and check) in `data/labels.jsonl`, and `score` then reports precision.

To check that the labels are repeatable, `label --second` asks about every
labelled issue again, blind and in a new order. `label --agreement` then gives
Cohen's kappa between the two passes, and `label --settle` decides the
disagreements (saved separately, so the agreement figure stays as measured).

## Statistics

The sets are small, so every headline number carries a 95% interval:

- **Catch rate**: a cluster bootstrap that resamples whole workbooks, not
  single errors. Errors planted in the same workbook succeed or fail together
  (no copied formulas means no inconsistency to find), so treating them as
  independent would make the interval falsely narrow.
- **Precision**: a Wilson interval. 9/9 is "70–100%", not "100%".
- **Reviewer vs reviewer**: paired on the same planted errors, so the noise
  shared by both cancels out.

`compare` prints all of it in one table:

```bash
python -m sheet_audit --data data_14b compare rules hybrid@qwen2.5:14b union ai --out results/dev.md
```

## Run it

Python 3.10–3.13.

Use it as a tool, without cloning:

```bash
pip install "git+https://github.com/Yashvardhan0505/sheet-audit"
python -m sheet_audit --help
```

Or clone it to work on the code:

```bash
git clone https://github.com/Yashvardhan0505/sheet-audit
cd sheet-audit
pip install -e ".[dev]"
python -m pytest
```

Generating needs [Ollama](https://ollama.com) installed and running, plus a model:

```bash
ollama pull qwen2.5:7b
python -m sheet_audit generate --limit 3   # try a few first
python -m sheet_audit generate             # all 50 topics; resumes where it stopped
python -m sheet_audit inject --per-type 2
python -m sheet_audit score
```

Review with the AI and the hybrid:

```bash
python -m sheet_audit review data/clean/ws002.xlsx                     # one workbook, AI reviewer
python -m sheet_audit score --reviewer hybrid --limit 16               # quick trial on 16 planted errors
python -m sheet_audit score --reviewer ai                              # everything; resumes if stopped
python -m sheet_audit label                                            # hand-label what the rules flag
python -m sheet_audit label --reviewer ai                              # then what the AI flags
```

### The held-out set

Follow [results/heldout-protocol.md](results/heldout-protocol.md): the code is
tagged `heldout-freeze` first, then:

```bash
python -m sheet_audit --data data_heldout generate --set heldout --model qwen2.5:14b
python -m sheet_audit --data data_heldout inject --per-type 2 --seed 0
python -m sheet_audit --data data_heldout compare rules hybrid@qwen2.5:14b union ai --out results/heldout.md
python -m sheet_audit --data data_heldout label --reviewer union
python -m sheet_audit --data data_heldout label --reviewer ai
```

Use another model with `--model`, e.g. `--model llama3.1:8b`. Small models slip
(a `%` inside a number cell, an empty value, an invalid cell reference). The
build repairs what Excel would accept on typing, keeps the rest as text or
skips it, and records every repair under `spec_issues` in
`data/clean/index.json`, since those slips are errors the model made itself.

## Tests

- Every injector changes exactly one cell, and it is the cell in the ground truth.
- Injected formulas still parse.
- A planted circular reference really fails to evaluate.
- Injection is deterministic for a given seed.
- Generation parses model output and skips cut-off or invalid JSON (Ollama is mocked).
- Each checker rule has a positive case and the false-alarm cases found while building it
  (a growth series' starting value, a subtotal after a block, alternating MAX/SUM).
- Malformed model output (Python in a formula, `$` before a sheet name, a reference
  to XFD1048576, an unclosed bracket) is reported, never crashes or hangs the checker.
- End to end: build, plant, check and score the fixtures; at least 75% caught, no new alarms.
- AI and hybrid reviewers (Ollama is mocked): cells the model names are matched to real cells
  once each; a model answer is reused until the workbook changes; the hybrid keeps or drops
  each rule finding by verdict, judges a cell flagged by two rules once, and never sends facts
  (cycles, failing formulas) to the model.
- Labelling writes one line per cell, resumes where it stopped, and gives precision per issue.
  The second pass is blind and only asks about labelled issues; settling leaves both passes unchanged.
- A rebuilt workbook (new file bytes, same cells) reuses the saved answer, and answers saved
  under the old file-hash key are reused and re-keyed.
- Statistics: Wilson at 0/n and n/n, a bootstrap that resamples workbooks and not single
  errors, paired differences, and Cohen's kappa including the undefined case.

## How this was built

- **Me:** I chose the problem and ran every generation and review on my own laptop (an 8 GB GPU,
  local models only). I hand-labelled every finding the reviewers raised, using suggested answers
  from an AI assistant and checking each one myself, and I checked the results.
- **Claude Code** (an AI coding assistant): helped design the evaluation, wrote most of the code
  and tests, and drafted the write-ups with me.
- **Commits:** the ones it helped with carry a `Co-Authored-By: Claude` line.

## Known limitations

- Spreadsheets come from a 14B local model, so they are simpler than
  what a frontier model would build and may contain more errors of their own.
- The generation prompt asks for an inputs sheet, cross-sheet references and
  absolute references, so injectors have somewhere to act. That makes the
  corpus more structured than typical spreadsheets.
- One planted error per file. Real spreadsheets can have several interacting errors.
- `unit_mismatch` only models a ×1000 slip.
- The fixtures in `tests/fixtures/` are hand-written, so the tests don't need a model.
