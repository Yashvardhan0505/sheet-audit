import json
import random
from pathlib import Path

import pytest
from openpyxl import load_workbook

from sheet_audit.inject import INJECTORS, inject_dir
from sheet_audit.spec import build_workbook, evaluate, formula_cells, problems, render, tokens

FIXTURE = Path(__file__).parent / "fixtures" / "cloud_cost.json"


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    d = tmp_path_factory.mktemp("clean")
    path = d / "cloud_cost.xlsx"
    build_workbook(json.loads(FIXTURE.read_text())).save(path)
    return path


def all_cells(wb):
    return {(ws.title, c.coordinate): c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row}


def test_fixture_evaluates_cleanly(clean):
    assert problems(evaluate(clean)) == []


def test_tokenizer_round_trip(clean):
    for _, _, f in formula_cells(load_workbook(clean)):
        assert render(tokens(f)) == f


@pytest.mark.parametrize("type_", INJECTORS)
def test_each_injector_changes_exactly_the_recorded_cell(clean, type_):
    values = evaluate(clean)
    before = all_cells(load_workbook(clean))
    for seed in range(5):
        wb = load_workbook(clean)
        rec = INJECTORS[type_](wb, values, random.Random(seed))
        assert rec is not None, f"fixture should support {type_}"
        diff = {k for k, v in all_cells(wb).items() if before.get(k) != v}
        assert diff == {(rec["sheet"], rec["cell"])}
        assert rec["before"] == before[(rec["sheet"], rec["cell"])]
        assert rec["after"] != rec["before"]


def test_injected_formulas_still_parse(clean):
    values = evaluate(clean)
    for type_, fn in INJECTORS.items():
        wb = load_workbook(clean)
        rec = fn(wb, values, random.Random(1))
        if isinstance(rec["after"], str):
            assert render(tokens(rec["after"])) == rec["after"], type_


def test_circular_ref_makes_a_cycle(clean, tmp_path):
    wb = load_workbook(clean)
    INJECTORS["circular_ref"](wb, evaluate(clean), random.Random(0))
    wb.save(tmp_path / "circ.xlsx")
    assert problems(evaluate(tmp_path / "circ.xlsx")), "a circular reference should not evaluate cleanly"


def test_a_cycle_does_not_break_unrelated_formulas(clean, tmp_path):
    wb = load_workbook(clean)
    wb["Costs"]["E6"] = "=SUM(E2:E6)"  # nothing else reads E6
    wb.save(tmp_path / "circ.xlsx")
    failing = problems(evaluate(tmp_path / "circ.xlsx"))
    assert [p.split(":")[0] for p in failing] == ["Costs!E6"]


def test_inject_dir_is_deterministic(clean, tmp_path):
    a = inject_dir(clean.parent, tmp_path / "a", per_type=2, seed=7)
    b = inject_dir(clean.parent, tmp_path / "b", per_type=2, seed=7)
    assert a == b
    assert {r["type"] for r in a} == set(INJECTORS)
    lines = (tmp_path / "a" / "ground_truth.jsonl").read_text().splitlines()
    assert len(lines) == len(a)
    assert all((tmp_path / "a" / r["file"]).exists() for r in a)


def test_inject_dir_skips_workbooks_that_already_fail(clean, tmp_path):
    from openpyxl import Workbook
    d = tmp_path / "clean"
    d.mkdir()
    wb = Workbook()
    wb.active["A1"] = "Q1"
    wb.active["A2"] = "=A1/100"  # text divided by a number: #VALUE!
    wb.save(d / "broken.xlsx")
    assert inject_dir(d, tmp_path / "out", per_type=1, seed=0) == []
