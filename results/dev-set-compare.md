# Results on data_14b (sheet-audit 3.0.0.dev0, git v2.0.0-12-gb08aefa-dirty)

137 planted errors in 11 workbooks. Intervals are 95%: catch rates resample whole workbooks (2,000 bootstrap draws); precision is a Wilson interval over hand-labelled issues.

| Reviewer | Caught | 95% CI | Caught (high only) | New alarms | Issues on untouched | Precision (hand labels) | 95% CI |
|---|---|---|---|---|---|---|---|
| rules | 88 (64%) | 53%–74% | 66 (48%) | 2 | 9 | 9/9 (100%) | 70%–100% |
| hybrid (qwen2.5:14b) | 77 (56%) | 46%–65% | 77 (56%) | 2 | 9 | 9/9 (100%) | 70%–100% |
| union (qwen2.5:7b) | 96 (70%) | 58%–81% | 74 (54%) | 69 | 16 | 11/16 (69%) | 44%–86% |
| ai (qwen2.5:7b) | 40 (29%) | 14%–45% | 40 (29%) | 96 | 9 | 4/9 (44%) | 19%–73% |

Difference from rules, on the same planted errors (paired; an interval that excludes 0 is a real difference, not noise):

| Reviewer | Caught | 95% CI | Caught (high only) | 95% CI |
|---|---|---|---|---|
| hybrid (qwen2.5:14b) | -8 pts | -14 to -3 pts | +8 pts | +3 to +13 pts |
| union (qwen2.5:7b) | +6 pts | +1 to +12 pts | +6 pts | +1 to +12 pts |
| ai (qwen2.5:7b) | -35 pts | -46 to -23 pts | -19 pts | -32 to -7 pts |

Notes:
- model answers this run: 318 reused from data/reviews, 0 newly asked
