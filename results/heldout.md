# Results on data_heldout (sheet-audit 3.0.0.dev0, git heldout-freeze-1-gdf99bc8)

200 planted errors in 19 workbooks. Intervals are 95%: catch rates resample whole workbooks (2,000 bootstrap draws); precision is a Wilson interval over hand-labelled issues.

| Reviewer | Caught | 95% CI | Caught (high only) | New alarms | Issues on untouched | Precision (hand labels) | 95% CI |
|---|---|---|---|---|---|---|---|
| rules | 127 (64%) | 54%–73% | 107 (54%) | 7 | 94 | n/a |  |
| hybrid (qwen2.5:14b) | 113 (56%) | 49%–64% | 113 (56%) | 12 | 80 | n/a |  |
| union (qwen2.5:7b) | 136 (68%) | 58%–77% | 116 (58%) | 93 | 105 | n/a |  |
| ai (qwen2.5:7b) | 46 (23%) | 11%–36% | 46 (23%) | 116 | 20 | n/a |  |

Difference from rules, on the same planted errors (paired; an interval that excludes 0 is a real difference, not noise):

| Reviewer | Caught | 95% CI | Caught (high only) | 95% CI |
|---|---|---|---|---|
| hybrid (qwen2.5:14b) | -7 pts | -12 to -3 pts | +3 pts | +1 to +6 pts |
| union (qwen2.5:7b) | +4 pts | +0 to +10 pts | +4 pts | +0 to +10 pts |
| ai (qwen2.5:7b) | -40 pts | -51 to -28 pts | -30 pts | -41 to -19 pts |

Notes:
- rules: 94 issue(s) not labelled yet (`label --reviewer rules`)
- hybrid (qwen2.5:14b): 80 issue(s) not labelled yet (`label --reviewer hybrid --model qwen2.5:14b`)
- union (qwen2.5:7b): 105 issue(s) not labelled yet (`label --reviewer union --model qwen2.5:7b`)
- union (qwen2.5:7b): 2 of 219 saved model answers could not be used (cut off, invalid JSON, wrong shape); those workbooks count as 'nothing found'
- ai (qwen2.5:7b): 20 issue(s) not labelled yet (`label --reviewer ai --model qwen2.5:7b`)
- ai (qwen2.5:7b): 2 of 219 saved model answers could not be used (cut off, invalid JSON, wrong shape); those workbooks count as 'nothing found'
- model answers this run: 219 reused from data/reviews, 274 newly asked
