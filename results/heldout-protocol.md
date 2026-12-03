# Held-out evaluation: protocol

Written and committed **before** any held-out workbook existed, so the plan
can't be bent to fit the results.

## Why

Every rule and exemption in the checker was written while looking at the
development set (`data_14b`, 11 workbooks, 137 planted errors). Its numbers are
optimistic for that reason. The held-out set is the honest measurement: new
topics, never looked at while the code was written, scored once.

## Frozen before the run

- **Code**: the commit tagged `heldout-freeze`. Every results table prints the
  git version it ran on (`git v...` in the header). A `-dirty` suffix or a
  later commit means it doesn't count.
- **Workbooks**: `generate --set heldout --model qwen2.5:14b`, 80 topics listed in
  `HELDOUT_TOPICS` (`sheet_audit/generate.py`), none of them in the development list, with
  seeds 1000–1079. Same generator model and prompt as the development set.
- **Planted errors**: `inject --per-type 2 --seed 0`, the same as the development set.
  Only workbooks whose formulas all compute are used, as before.
- **Reviewers**, in this order (the first is the baseline for differences):
  `rules`, `hybrid@qwen2.5:14b`, `union@qwen2.5:7b`, `ai@qwen2.5:7b`.
- **Headline numbers**: catch rate with a 95% cluster-bootstrap interval
  (resampling whole workbooks), precision on hand-labelled issues with a 95%
  Wilson interval, and paired differences from `rules`.

## Labels

- Same policy as the development set: is the formula *in that cell* wrong?
  A correct formula that reads an empty input is a false alarm for that cell.
- Labelling happens after scoring, so a label can't change a rule. It can only
  change precision.
- A blind second pass at least two days later (`label --second`) gives Cohen's
  kappa. Disagreements are then settled (`label --settle`), and precision
  uses the settled labels. Kappa is reported from the two passes before settling.

## Allowed after the run

- Fixing a crash. That gets reported, with what it changed.
- Anything else (new rules, new exemptions, prompt changes) is development
  work. Its effect would need a new held-out set, so the numbers here stay as
  they were run.
