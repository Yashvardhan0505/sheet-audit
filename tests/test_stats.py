import pytest

from sheet_audit.stats import bootstrap, cohen_kappa, paired_difference, rate, wilson


def test_wilson_is_sensible_at_the_edges():
    lo, hi = wilson(9, 9)
    assert hi == 1.0 and 0.65 < lo < 0.75
    assert wilson(0, 3)[0] == 0.0 and wilson(0, 0) == (0.0, 1.0)
    lo, hi = wilson(50, 100)
    assert lo < 0.5 < hi and abs((0.5 - lo) - (hi - 0.5)) < 1e-9


def test_bootstrap_resamples_whole_workbooks():
    # every error in workbook a is caught, none in b: the spread must be wide
    rows = [{"source": "a", "caught": 1}] * 20 + [{"source": "b", "caught": 0}] * 20
    lo, hi = bootstrap(rows, rate("caught"))
    assert lo == 0.0 and hi == 1.0
    same = [{"source": s, "caught": 1} for s in "abcdef"]
    assert bootstrap(same, rate("caught")) == (1.0, 1.0)
    assert bootstrap([], rate("caught")) == (0.0, 0.0)


def test_paired_difference_matches_by_file():
    a = [{"file": f"f{i}", "source": f"s{i % 3}", "caught": 0} for i in range(9)]
    b = [{**r, "caught": 1} for r in reversed(a)]
    est, (lo, hi) = paired_difference(a, b)
    assert est == 1.0 and lo == hi == 1.0


def test_cohen_kappa():
    assert cohen_kappa([("m", "m"), ("f", "f")] * 5) == 1.0
    assert cohen_kappa([("m", "f"), ("f", "m")]) == -1.0
    assert cohen_kappa([("m", "m")] * 4) is None  # one category: undefined
    assert cohen_kappa([]) is None
    k = cohen_kappa([("m", "m")] * 8 + [("f", "f")] + [("m", "f")])
    assert k == pytest.approx((0.9 - (0.9 * 0.8 + 0.1 * 0.2)) / (1 - (0.9 * 0.8 + 0.1 * 0.2)))
