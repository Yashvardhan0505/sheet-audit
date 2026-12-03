import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from sheet_audit.check import check, report
from sheet_audit.inject import inject_dir
from sheet_audit.score import score
from sheet_audit.spec import build_workbook

FIXTURES = Path(__file__).parent / "fixtures"


def build(tmp_path, name):
    path = tmp_path / f"{name}.xlsx"
    build_workbook(json.loads((FIXTURES / f"{name}.json").read_text())).save(path)
    return path


def sheet(tmp_path, cells, title="S"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for ref, v in cells.items():
        ws[ref] = v
    path = tmp_path / "w.xlsx"
    wb.save(path)
    return path


def found(path):
    return {(f.cell, f.rule): f for f in check(path)}


@pytest.mark.parametrize("name", ["cloud_cost", "hiring_plan"])
def test_no_findings_on_clean_fixtures(tmp_path, name):
    assert check(build(tmp_path, name)) == []


def test_alternating_sum_and_max_is_only_a_medium_finding(tmp_path):
    # The capacity plan's total column mixes MAX (peaks) and SUM (costs) on purpose.
    assert {f.confidence for f in check(build(tmp_path, "capacity_plan"))} == {"medium"}


ROWS = {"A1": 1, "A2": 2, "A3": 3, "A4": 4}


def test_inconsistent_reference_is_high_confidence(tmp_path):
    cells = {**ROWS, **{f"B{r}": f"=A{r}*2" for r in range(1, 5)}, "B3": "=A2*2"}
    f = found(sheet(tmp_path, cells))[("B3", "inconsistent_formula")]
    assert f.confidence == "high" and f.suggestion.endswith("=A3*2")


def test_changed_operator_is_medium_confidence(tmp_path):
    cells = {**ROWS, **{f"B{r}": f"=A{r}+1" for r in range(1, 5)}, "B3": "=A3-1"}
    assert found(sheet(tmp_path, cells))[("B3", "inconsistent_formula")].confidence == "medium"


def test_typed_number_among_copied_formulas(tmp_path):
    cells = {**ROWS, **{f"B{r}": f"=A{r}*2" for r in range(1, 5)}, "B4": 8}
    assert found(sheet(tmp_path, cells))[("B4", "hardcoded_number")].suggestion.endswith("=A4*2")


def test_starting_value_of_a_growth_series_is_not_hardcoded(tmp_path):
    cells = {"B1": 100, "C1": "=B1*1.1", "D1": "=C1*1.1", "E1": "=D1*1.1"}
    assert check(sheet(tmp_path, cells)) == []


def test_range_stopping_short(tmp_path):
    cells = {**ROWS, "A5": "=SUM(A1:A3)"}
    assert ("A5", "range_omits_cell") in found(sheet(tmp_path, cells))


def test_range_leaving_out_a_subtotal_is_fine(tmp_path):
    cells = {**ROWS, "A5": "=SUM(A1:A4)", "A6": "=AVERAGE(A1:A4)"}
    assert check(sheet(tmp_path, cells)) == []


def test_reference_to_empty_cell(tmp_path):
    assert ("B1", "ref_to_empty") in found(sheet(tmp_path, {"A1": 5, "B1": "=A1*C9"}))


def test_unit_outlier_among_inputs_to_a_copied_formula(tmp_path):
    cells = {"A1": 10, "A2": 12, "A3": 9000, "A4": 11, **{f"B{r}": f"=A{r}*2" for r in range(1, 5)}}
    assert ("A3", "unit_outlier") in found(sheet(tmp_path, cells))


def test_only_the_root_of_a_failure_is_reported(tmp_path):
    cells = {"A1": "Q1", "A2": "=A1*2", "A3": "=A2+1", "A4": "=A3+1"}
    errors = [f for f in check(sheet(tmp_path, cells)) if f.rule == "eval_error"]
    assert [f.cell for f in errors] == ["A2"]


def test_cycle_is_reported_as_circular_ref(tmp_path):
    cells = {"A1": 1, "A2": 2, "A3": "=SUM(A1:A3)"}
    assert ("A3", "circular_ref") in found(sheet(tmp_path, cells))


def test_report_is_a_markdown_table(tmp_path):
    path = sheet(tmp_path, {"A1": 5, "B1": "=A1*C9"})
    text = report(path, check(path))
    assert "| S!B1 | ref_to_empty | high |" in text
    assert report(path, []).endswith("No issues found.")


def test_score_on_fixtures(tmp_path):
    """Regression guard for the whole pipeline: build, plant, check, score."""
    clean = tmp_path / "clean"
    clean.mkdir()
    for name in ["cloud_cost", "capacity_plan", "hiring_plan"]:
        build(clean, name)
    inject_dir(clean, tmp_path / "injected", per_type=2, seed=0)
    result = score(clean, tmp_path / "injected")
    n = sum(r["n"] for r in result["by_type"].values())
    caught = sum(r["caught"] for r in result["by_type"].values())
    assert caught / n >= 0.75
    assert sum(r["new_alarms"] for r in result["by_type"].values()) == 0


def test_far_reference_does_not_blow_up_the_sheet(tmp_path):
    # Reading XFD1048576 through openpyxl would create it and make every
    # later loop walk a million rows; the checker must stay instant.
    assert [f.rule for f in check(sheet(tmp_path, {"A1": 5, "B1": "=XFD1048576+1"}))] == ["ref_to_empty"]


def test_failure_that_is_not_a_cycle_is_not_called_one(tmp_path):
    # pycel fails =SUM(A:A) with a RecursionError although nothing is circular.
    assert [f.rule for f in check(sheet(tmp_path, {"A1": 5, "B1": "=SUM(A:A)"}))] == ["eval_error"]


def test_cycle_through_another_cell(tmp_path):
    cells = {"A1": "=B1+1", "B1": "=A1*2", "C1": 3}
    assert {(f.cell, f.rule) for f in check(sheet(tmp_path, cells))} == {("A1", "circular_ref"), ("B1", "circular_ref")}


@pytest.mark.parametrize("formula", ["=SUM(A1:A3))", '="abc'])
def test_unparseable_formula_is_reported_not_a_crash(tmp_path, formula):
    from sheet_audit.spec import evaluate, problems
    path = sheet(tmp_path, {"A1": 1, "A2": 2, "A3": 3, "B1": formula})
    assert problems(evaluate(path)) == ["S!B1: #SYNTAX: formula cannot be parsed"
                                        + (" (IndexError)" if formula.endswith("))") else " (TokenizerError)")]
    assert [f.rule for f in check(path)] == ["eval_error"]


def test_inject_skips_a_workbook_with_an_unparseable_formula(tmp_path):
    clean = tmp_path / "clean"
    clean.mkdir()
    wb = Workbook()
    wb.active["A1"], wb.active["A2"] = 1, "=SUM(A1:A1))"
    wb.save(clean / "bad.xlsx")
    assert inject_dir(clean, tmp_path / "out", per_type=1, seed=0) == []


def test_running_total_first_row_is_not_a_short_range(tmp_path):
    # E3 =SUM(C$3:C3) is a running total's first row, not a range stopping before D3.
    cells = {"C3": 5, "D3": 7, "E3": "=SUM(C$3:C3)"}
    assert check(sheet(tmp_path, cells)) == []


def test_report_groups_one_empty_input_read_by_many_formulas(tmp_path):
    cells = {**{f"A{r}": r for r in range(1, 5)}, **{f"B{r}": f"=A{r}*(1+$D$1)" for r in range(1, 5)}}
    path = sheet(tmp_path, cells)
    findings = check(path)
    assert len([f for f in findings if f.rule == "ref_to_empty"]) == 4
    text = report(path, findings)
    assert "1 issue(s) found, in 4 cell(s)." in text
    assert "S!D1 is empty but 4 formulas read it" in text


# ---- false alarms found by hand-labelling the development set ---------------

def test_edge_row_matching_its_column_is_not_inconsistent(tmp_path):
    # ws002: D = B+C, E = D*rate, F = D+E. E2 (first row) was compared with its
    # left/right neighbours, which share a pattern of their own, and flagged.
    cells = {"A1": 0.1}
    for r in range(2, 8):
        cells.update({f"B{r}": 100, f"C{r}": 20, f"D{r}": f"=B{r}+C{r}", f"E{r}": f"=D{r}*$A$1", f"F{r}": f"=D{r}+E{r}"})
    assert [f for f in check(sheet(tmp_path, cells)) if f.rule == "inconsistent_formula"] == []


def test_edge_row_that_breaks_its_column_is_still_inconsistent(tmp_path):
    cells = {"A1": 0.1}
    for r in range(2, 8):
        cells.update({f"B{r}": 100, f"C{r}": 20, f"D{r}": f"=B{r}+C{r}", f"E{r}": f"=D{r}*$A$1", f"F{r}": f"=D{r}+E{r}"})
    cells["E7"] = "=D6*$A$1"  # last row reads the row above: a real slip
    assert ("E7", "inconsistent_formula") in found(sheet(tmp_path, cells))


def test_first_formula_of_a_series_is_not_inconsistent(tmp_path):
    # ws024: B6 = B2*(1+B$3) starts the series; B7 = B6*(1+B$3) builds on it.
    cells = {"B2": 100, "B3": 0.05, "B6": "=B2*(1+B$3)", "B7": "=B6*(1+B$3)", "B8": "=B7*(1+B$3)", "B9": "=B8*(1+B$3)"}
    assert [f for f in check(sheet(tmp_path, cells)) if f.rule == "inconsistent_formula"] == []


def test_total_of_the_column_above_is_not_inconsistent(tmp_path):
    # ws040: F3 = SUM(B3:E3), F4 = SUM(B4:E4), then the Total row F5 = SUM(F3:F4).
    cells = {"A5": "Total"}
    for r in (3, 4):
        cells.update({f"{c}{r}": 10 for c in "BCDE"} | {f"F{r}": f"=SUM(B{r}:E{r})"})
    cells["F5"] = "=SUM(F3:F4)"
    assert [f for f in check(sheet(tmp_path, cells)) if f.rule == "inconsistent_formula"] == []


def test_off_by_one_row_is_still_caught_at_a_series_start(tmp_path):
    # ws004: E3 = SUM(D2:D2) among E4 = SUM(D4:D4), E5 = SUM(D5:D5): a real slip.
    cells = {f"D{r}": r * 10 for r in range(2, 7)} | {f"E{r}": f"=SUM(D{r}:D{r})" for r in range(4, 7)}
    cells["E3"] = "=SUM(D2:D2)"
    assert ("E3", "inconsistent_formula") in found(sheet(tmp_path, cells))


# ---- formulas written by hand in every row, not copied by Excel ---------------

def test_hand_written_rows_are_a_pattern(tmp_path):
    # ws004: Inputs!B2 typed without $ in every row; row 3 uses month 1's index.
    cells = {f"A{r}": r - 1 for r in range(2, 9)} | {"B2": 100}
    cells |= {f"B{r}": f"=Inputs!B2*(1+Inputs!$B$3)^($A{r}-1)" for r in range(3, 9)}
    cells["B3"] = "=Inputs!B2*(1+Inputs!$B$3)^($A2-1)"
    path = tmp_path / "w.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    for ref, v in cells.items():
        ws[ref] = v
    wb.create_sheet("Inputs")
    wb["Inputs"]["B2"], wb["Inputs"]["B3"] = 100, 0.05
    wb.save(path)
    f = found(path)[("B3", "inconsistent_formula")]
    assert f.confidence == "high" and f.suggestion.endswith("=Inputs!B2*(1+Inputs!$B$3)^($A3-1)")


def test_hand_written_running_balance_catches_a_flipped_sign(tmp_path):
    # ws021: E4 = E3-SUM(C$4:C4), E5 = E4-SUM(C$5:C5), ... is not an Excel copy.
    cells = {f"C{r}": 30 for r in range(3, 12)} | {"E3": 100}
    cells |= {f"E{r}": f"=E{r - 1}-SUM(C${r}:C{r})" for r in range(4, 12)}
    cells["E6"] = "=E5+SUM(C$6:C6)"
    assert found(sheet(tmp_path, cells))[("E6", "inconsistent_formula")].confidence == "medium"


def test_seed_of_a_hand_written_chain_is_not_inconsistent(tmp_path):
    # ws041: B2 = Inputs!B3 starts B3 = B2*(1+Inputs!D3), B4 = B3*(1+Inputs!D3), ...
    cells = {"B2": "=Inputs!B3"} | {f"B{r}": f"=B{r - 1}*(1+Inputs!D3)" for r in range(3, 7)}
    path = tmp_path / "w.xlsx"
    wb = Workbook()
    wb.active.title = "S"
    for ref, v in cells.items():
        wb.active[ref] = v
    wb.create_sheet("Inputs")
    wb["Inputs"]["B3"], wb["Inputs"]["D3"] = 150, 0.1
    wb.save(path)
    assert [f for f in check(path) if f.rule == "inconsistent_formula"] == []


def test_one_wrong_cell_beside_a_right_one_is_not_a_hand_written_pattern(tmp_path):
    # A planted =C3*$B$2 above =C4*$B$3 looks like a two-row pattern; it must not
    # make the correct cell next to it an alarm.
    cells = {"B2": 0.1, "B3": 0.2} | {f"C{r}": 10 for r in range(2, 7)}
    cells |= {f"F{r}": f"=C{r}*$B$3" for r in range(2, 7)}
    cells["F3"] = "=C3*$B$2"
    assert {c for c, rule in found(sheet(tmp_path, cells)) if rule == "inconsistent_formula"} == {"F3"}
