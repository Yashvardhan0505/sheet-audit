import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from sheet_audit import review as rv
from sheet_audit.check import Finding, report
from sheet_audit.label import run as label_run
from sheet_audit.score import format_score, load_labels, load_records, precision, score
from sheet_audit.spec import build_workbook

FIXTURE = Path(__file__).parent / "fixtures" / "cloud_cost.json"


class FakeOllama:
    """Stands in for ollama.chat: returns canned answers and records the prompts."""

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def __call__(self, **kw):
        assert kw["options"]["temperature"] == 0 and kw["options"]["num_predict"] > 0
        self.prompts.append(kw["messages"][0]["content"])
        return SimpleNamespace(done_reason="stop", message=SimpleNamespace(content=json.dumps(self.answers.pop(0))))


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "cloud.xlsx"
    build_workbook(json.loads(FIXTURE.read_text())).save(path)
    return path


def test_render_shows_formulas_with_their_values(book):
    text = rv.render_workbook(book)
    assert "## Sheet: Costs" in text
    assert "E2: =B2*Inputs!$B$2*Inputs!$B$4 -> 280.32" in text
    assert 'A2: "web" | B2: 8 |' in text
    part = rv.render_workbook(book, rows=(5, 6), sheet="Costs")
    assert part.splitlines()[1].startswith('A5: "database"') and "## Sheet: Inputs" not in part and len(part.splitlines()) == 3


def test_ai_review_keeps_only_real_cells_once(book, monkeypatch, tmp_path):
    fake = FakeOllama({"findings": [
        {"cell": "Costs!$H$9", "problem": "p", "fix": "x", "confidence": "high"},
        {"cell": "'costs'!H9", "problem": "dup", "fix": "x", "confidence": "medium"},
        {"cell": "Costs!Z99", "problem": "empty cell", "fix": "x", "confidence": "high"},
        {"cell": "Nope!A1", "problem": "no such sheet", "fix": "x", "confidence": "high"},
        {"cell": "H8", "problem": "no sheet, two sheets", "fix": "x", "confidence": "high"},
        {"cell": "Inputs!B5", "problem": "q", "fix": "y", "confidence": "medium"},
    ]})
    monkeypatch.setattr(rv.ollama, "chat", fake)
    found = rv.ai_review(book, "m", tmp_path / "reviews")
    assert [(f.sheet, f.cell, f.confidence) for f in found] == [("Costs", "H9", "high"), ("Inputs", "B5", "medium")]
    assert "H9: =AVERAGE(H2:H5) -> 701.945" in fake.prompts[0]
    # cached: a second run asks the model nothing
    assert rv.ai_review(book, "m", tmp_path / "reviews") == found and len(fake.prompts) == 1


def test_cache_is_invalidated_when_the_workbook_changes(book, monkeypatch, tmp_path):
    fake = FakeOllama({"findings": []}, {"findings": []})
    monkeypatch.setattr(rv.ollama, "chat", fake)
    rv.ai_review(book, "m", tmp_path / "reviews")
    wb = load_workbook(book)
    wb["Costs"]["H9"] = "=AVERAGE(H2:H4)"
    wb.save(book)
    rv.ai_review(book, "m", tmp_path / "reviews")
    assert len(fake.prompts) == 2


def test_hybrid_confirms_or_drops_rule_findings(book, monkeypatch, tmp_path):
    wb = load_workbook(book)
    wb["Costs"]["E4"] = 1121.28        # hardcoded where a copied formula belongs
    wb["Costs"]["H9"] = "=AVERAGE(H2:H4)"  # range stops one short
    wb["Costs"]["H11"] = "=H11+1"     # cycle: a fact, never sent to the model
    wb.save(book)
    fake = FakeOllama({"verdicts": [
        {"id": 0, "reason": "should be the formula", "verdict": "mistake"},
        {"id": 1, "reason": "first three only on purpose", "verdict": "intended"},
    ]})
    monkeypatch.setattr(rv.ollama, "chat", fake)
    found = {(f.cell, f.rule): f.confidence for f in rv.hybrid(book, "m", tmp_path / "reviews", judge="all")}
    assert found == {("H11", "circular_ref"): "high", ("E4", "hardcoded_number"): "high",
                     ("H9", "range_omits_cell"): "low"}
    assert "H11" not in fake.prompts[0].split("flagged these cells:")[1]
    text = report(book, rv.hybrid(book, "m", tmp_path / "reviews", judge="all"))
    assert "judged intended and dropped: Costs!H9" in text and "2 issue(s) found" in text


def test_hybrid_judges_a_cell_flagged_by_two_rules_once(book, monkeypatch):
    wb = load_workbook(book)
    wb["Costs"]["E6"] = "=SUM(E2:E4)"  # both range_omits_cell and inconsistent_formula
    wb.save(book)
    fake = FakeOllama({"verdicts": [{"id": 0, "reason": "misses E5", "verdict": "mistake"}]})
    monkeypatch.setattr(rv.ollama, "chat", fake)
    found = rv.hybrid(book, "m", judge="all")
    assert {f.rule for f in found} == {"range_omits_cell", "inconsistent_formula"}
    assert {f.confidence for f in found} == {"high"}
    assert "\n0. Costs!E6: " in fake.prompts[0] and "\n1. " not in fake.prompts[0]


def test_hybrid_without_candidates_does_not_call_the_model(book, monkeypatch):
    monkeypatch.setattr(rv.ollama, "chat", FakeOllama())
    assert rv.hybrid(book, "m") == []


def test_cut_off_answer_counts_as_no_findings(book, monkeypatch):
    monkeypatch.setattr(rv.ollama, "chat", lambda **kw: SimpleNamespace(
        done_reason="length", message=SimpleNamespace(content='{"findings": [')))
    assert rv.ai_review(book, "m") == []


def _planted(tmp_path, book):
    clean, injected = tmp_path / "clean", tmp_path / "injected"
    clean.mkdir()
    injected.mkdir()
    book.rename(clean / "cloud.xlsx")
    recs = []
    for k, cell in enumerate(["H9", "H10", "E3", "F4"]):
        name = f"cloud__t{k % 2}__{k}.xlsx"
        (injected / name).write_bytes((clean / "cloud.xlsx").read_bytes())
        recs.append({"file": name, "source": "cloud.xlsx", "type": f"t{k % 2}", "sheet": "Costs",
                     "cell": cell, "before": "a", "after": "b"})
    (injected / "ground_truth.jsonl").write_text("\n".join(json.dumps(r) for r in recs))
    return clean, injected


def test_score_ignores_findings_judged_intended(book, tmp_path):
    clean, injected = _planted(tmp_path, book)

    def reviewer(path):
        if path.parent.name == "clean":
            return [Finding("x", "Costs", "A1", "m", group="g"), Finding("x", "Costs", "A2", "m", group="g"),
                    Finding("y", "Costs", "B1", "m", confidence="low")]
        return [Finding("x", "Costs", "H9", "m"), Finding("x", "Costs", "E3", "m", confidence="low")]

    seen = []
    result = score(clean, injected, reviewer, progress=seen.append)
    assert result["by_type"]["t0"]["caught"] == 1 and result["by_type"]["t0"]["n"] == 2
    assert len(seen) == 5 and seen[0] == "[1/5] cloud.xlsx"
    labels = {("cloud.xlsx", "Costs", "A2", "x"): "mistake"}
    assert precision(result["clean_findings"], labels) == {"mistake": 1, "false_alarm": 0, None: 0}
    text = format_score(result, labels)
    assert "2 finding(s), 1 issue(s)" in text and "1 real mistake(s), 0 false alarm(s)" in text
    assert len(load_records(injected, limit=2)) == 2 and load_records(injected, 2) == load_records(injected, 2)


def test_label_writes_one_line_per_cell_and_resumes(book, tmp_path):
    clean, _ = _planted(tmp_path, book)
    flagged = [Finding("ref_to_empty", "Costs", "E2", "reads Inputs!B9", group="Inputs!B9"),
               Finding("ref_to_empty", "Costs", "E3", "reads Inputs!B9", group="Inputs!B9"),
               Finding("ai", "Costs", "H9", "average misses a row"),
               Finding("ai", "Costs", "H10", "dropped", confidence="low")]
    answers, shown = iter(["x", "m growth is zero", "s"]), []
    assert label_run(tmp_path, lambda p: flagged, ask=lambda _: next(answers), show=shown.append) == 1
    assert any('E2: =B2*Inputs!$B$2*Inputs!$B$4 -> 280.32' in s for s in shown)
    labels = load_labels(tmp_path / "labels.jsonl")
    assert labels == {("cloud.xlsx", "Costs", "E2", "ref_to_empty"): "mistake",
                      ("cloud.xlsx", "Costs", "E3", "ref_to_empty"): "mistake"}
    # next time only the skipped issue is asked about
    answers = iter(["f"])
    label_run(tmp_path, lambda p: flagged, ask=lambda _: next(answers), show=shown.append)
    assert load_labels(tmp_path / "labels.jsonl")[("cloud.xlsx", "Costs", "H9", "ai")] == "false_alarm"
    assert label_run(tmp_path, lambda p: flagged, ask=lambda _: "q", show=shown.append) == 0


@pytest.mark.parametrize("content", [None, "hello", "[1, 2]", '{"x": 1}', '{"findings": "Costs!H9"}',
                                     '{"findings": [5, null, "s", {"cell": 7}]}'])
def test_malformed_answers_mean_nothing_found(book, monkeypatch, content):
    monkeypatch.setattr(rv.ollama, "chat", lambda **kw: SimpleNamespace(
        done_reason="stop", message=SimpleNamespace(content=content)))
    assert rv.ai_review(book, "m") == []


@pytest.mark.parametrize("text", ["Costs!H9", "costs!h9", "Costs ! H9", "'Costs'!$H$9", "Costs!H9:H10",
                                  "Costs!H9 (should cover H5)", "Nope!A1 or Costs!H9"])
def test_cell_names_the_way_small_models_write_them(book, text):
    wb = load_workbook(book)
    from sheet_audit.spec import snapshot
    assert rv._parse_cell(text, wb.sheetnames, set(snapshot(wb))) == ("Costs", "H9")


@pytest.mark.parametrize("text", ["H9", "Costs!Z99", "the total row", "", None, 5])
def test_cells_that_cannot_be_placed_are_dropped(book, text):
    wb = load_workbook(book)
    from sheet_audit.spec import snapshot
    assert rv._parse_cell(text, wb.sheetnames, set(snapshot(wb))) is None


def test_verdicts_are_read_leniently_and_unknown_ones_keep_the_rule_finding(book, monkeypatch):
    wb = load_workbook(book)
    wb["Costs"]["E4"] = 1121.28
    wb["Costs"]["H9"] = "=AVERAGE(H2:H4)"
    wb.save(book)

    def run(verdicts):
        monkeypatch.setattr(rv.ollama, "chat", FakeOllama({"verdicts": verdicts}))
        return {f.cell: f.confidence for f in rv.hybrid(book, "m", judge="all")}

    # "Mistake" with a capital once counted as intended and dropped a real finding
    assert run([{"id": "0", "reason": "", "verdict": "Mistake"}, {"id": 1.0, "reason": "", "verdict": "INTENDED"}]) \
        == {"E4": "high", "H9": "low"}
    assert run([{"id": 0, "reason": "", "verdict": "unsure"}, None, {"id": None}]) == {"E4": "high", "H9": "high"}
    assert run([{"id": 0, "reason": "", "verdict": "intended"}, {"id": 0, "reason": "", "verdict": "mistake"}])["E4"] == "low"


def test_unusable_answers_are_counted(book, monkeypatch, tmp_path):
    for content in ['{"findings": []}', "oops"]:
        monkeypatch.setattr(rv.ollama, "chat", lambda **kw: SimpleNamespace(
            done_reason="stop", message=SimpleNamespace(content=content)))
        rv.ai_review(book, "m", tmp_path)
        book.write_bytes(book.read_bytes())
        (tmp_path / "m" / "ai" / "cloud.json").rename(tmp_path / "m" / "ai" / f"answer{len(content)}.json")
    assert rv.unusable_answers(tmp_path, "m", "ai") == (1, 2)


def test_one_cell_can_be_a_mistake_for_one_check_and_a_false_alarm_for_another(book, tmp_path):
    clean, _ = _planted(tmp_path, book)
    flagged = [Finding("inconsistent_formula", "Inputs", "B6", "differs from the pattern"),
               Finding("ref_to_empty", "Inputs", "B6", "reads B2", group="Inputs!B2")]
    answers = iter(["f series start", "m start value missing"])
    label_run(tmp_path, lambda p: flagged, ask=lambda _: next(answers), show=lambda _: None)
    labels = load_labels(tmp_path / "labels.jsonl")
    assert labels[("cloud.xlsx", "Inputs", "B6", "inconsistent_formula")] == "false_alarm"
    assert labels[("cloud.xlsx", "Inputs", "B6", "ref_to_empty")] == "mistake"
    assert precision({"cloud.xlsx": flagged}, labels) == {"mistake": 1, "false_alarm": 1, None: 0}


def test_hybrid_asks_only_about_medium_findings(book, monkeypatch):
    wb = load_workbook(book)
    wb["Costs"]["E4"] = 1121.28            # hardcoded_number: high, kept without asking
    wb["Costs"]["H3"] = "=E3+F3-G3"        # sign flip: inconsistent, medium -> asked
    wb.save(book)
    fake = FakeOllama({"verdicts": [{"id": 0, "reason": "", "verdict": "intended"}]})
    monkeypatch.setattr(rv.ollama, "chat", fake)
    found = {(f.cell, f.rule): f.confidence for f in rv.hybrid(book, "m")}
    assert found[("E4", "hardcoded_number")] == "high"
    assert found[("H3", "inconsistent_formula")] == "low"
    asked = fake.prompts[0].split("flagged these cells:")[1]
    assert "H3" in asked and "E4" not in asked


def test_union_adds_ai_findings_on_cells_the_rules_missed(book, monkeypatch):
    wb = load_workbook(book)
    wb["Costs"]["E4"] = 1121.28
    wb.save(book)
    monkeypatch.setattr(rv.ollama, "chat", FakeOllama({"findings": [
        {"cell": "Costs!E4", "problem": "typed", "fix": "", "confidence": "high"},
        {"cell": "Inputs!B5", "problem": "10% looks high", "fix": "", "confidence": "medium"}]}))
    found = [(f.cell, f.rule) for f in rv.union(book, "m")]
    assert found == [("E4", "hardcoded_number"), ("B5", "ai")]


def test_a_fix_that_repeats_the_formula_is_not_a_finding(book, monkeypatch):
    monkeypatch.setattr(rv.ollama, "chat", FakeOllama({"findings": [
        {"cell": "Costs!F2", "problem": "should reference the input", "fix": "Change to =C2*Inputs!$B$3", "confidence": "high"},
        {"cell": "Costs!H9", "problem": "p", "fix": "=average(H2:H5).", "confidence": "high"},
        {"cell": "Costs!H6", "problem": "misses a row", "fix": "=SUM(H2:H6)", "confidence": "high"},
        {"cell": "Costs!B2", "problem": "typed", "fix": "=B3", "confidence": "high"},
    ]}))
    # F2 and H9 already hold the 'fix'; H6 is a real proposal; B2 holds a number
    assert [f.cell for f in rv.ai_review(book, "m")] == ["H6", "B2"]


def test_label_ignores_a_pasted_prompt_marker(book, tmp_path):
    _planted(tmp_path, book)
    flagged = [Finding("ai", "Costs", "H9", "average misses a row")]
    label_run(tmp_path, lambda p: flagged, ask=lambda _: "> f fine", show=lambda _: None)
    assert load_labels(tmp_path / "labels.jsonl")[("cloud.xlsx", "Costs", "H9", "ai")] == "false_alarm"


def test_a_model_stuck_repeating_itself_is_an_unusable_answer_not_a_crash(book, monkeypatch, tmp_path):
    import ollama

    def chat(**kw):
        raise ollama.ResponseError("prediction aborted, token repeat limit reached", 500)
    monkeypatch.setattr(rv.ollama, "chat", chat)
    assert rv.ai_review(book, "m", tmp_path) == []
    assert rv.unusable_answers(tmp_path, "m", "ai") == (1, 1)

    def missing(**kw):
        raise ollama.ResponseError('model "m" not found, try pulling it first', 404)
    monkeypatch.setattr(rv.ollama, "chat", missing)
    with pytest.raises(ollama.ResponseError):
        rv.ai_review(book, "m")  # no cache: a missing model must still stop the run


def test_a_rebuilt_workbook_with_the_same_content_reuses_the_saved_answer(book, monkeypatch, tmp_path):
    fake = FakeOllama({"findings": [{"cell": "Costs!H9", "problem": "p", "fix": "x", "confidence": "high"}]})
    monkeypatch.setattr(rv.ollama, "chat", fake)
    first = rv.ai_review(book, "m", tmp_path / "reviews")
    build_workbook(json.loads(FIXTURE.read_text())).save(book)  # new file bytes, same cells
    assert rv.ai_review(book, "m", tmp_path / "reviews") == first and len(fake.prompts) == 1


def test_an_answer_saved_under_the_version_2_key_is_reused_and_rekeyed(book, monkeypatch, tmp_path):
    saved = tmp_path / "reviews" / "m" / "ai" / "cloud.json"
    saved.parent.mkdir(parents=True)
    answer = {"findings": [{"cell": "Costs!H9", "problem": "p", "fix": "x", "confidence": "high"}]}
    saved.write_text(json.dumps({"key": rv._file_key(book, "m", rv.REVIEW_PROMPT), "answer": answer}))
    monkeypatch.setattr(rv.ollama, "chat", FakeOllama())  # would fail if asked
    assert [f.cell for f in rv.ai_review(book, "m", tmp_path / "reviews")] == ["H9"]
    assert json.loads(saved.read_text())["key"] != rv._file_key(book, "m", rv.REVIEW_PROMPT)
    assert [f.cell for f in rv.ai_review(book, "m", tmp_path / "reviews")] == ["H9"]


def test_second_pass_agreement_and_settle(book, tmp_path):
    from sheet_audit import label as lb
    from sheet_audit.score import final_labels
    _planted(tmp_path, book)
    flagged = [Finding("ai", "Costs", "H9", "a"), Finding("ai", "Costs", "E2", "b"),
               Finding("ai", "Costs", "F2", "c")]
    reviewer = lambda p: flagged
    assert lb.second_pass(tmp_path, reviewer, ask=lambda _: "m", show=lambda _: None) == 0  # nothing labelled yet
    answers = iter(["m", "f", "s"])
    lb.run(tmp_path, reviewer, ask=lambda _: next(answers), show=lambda _: None)
    shown = []
    assert lb.second_pass(tmp_path, reviewer, ask=lambda _: "m", show=shown.append) == 2  # only labelled ones
    assert not any("mistake" in s or "false_alarm" in s for s in shown if s.startswith("ai:"))  # blind
    text = lb.agreement(tmp_path, reviewer)
    assert "labelled twice: 2; same answer both times: 1 (50%)" in text and "Costs!E2" in text
    shown = []
    assert lb.settle(tmp_path, reviewer, ask=lambda _: "f", show=shown.append) == 1
    assert any("[first pass: false_alarm; second pass: mistake]" in s for s in shown)
    assert final_labels(tmp_path)[("cloud.xlsx", "Costs", "E2", "ai")] == "false_alarm"
    assert "labelled twice: 2; same answer both times: 1" in lb.agreement(tmp_path, reviewer)  # passes unchanged
    assert lb.settle(tmp_path, reviewer, ask=lambda _: "m", show=lambda _: None) == 0


def test_compare_pairs_reviewers_on_the_same_errors(book, tmp_path, monkeypatch):
    from sheet_audit import compare as cp
    _planted(tmp_path, book)
    found = {"rules": [Finding("x", "Costs", "H9", "m")],
             "ai": [Finding("ai", "Costs", "H9", "m"), Finding("ai", "Costs", "E3", "m")]}
    monkeypatch.setattr(cp, "make_reviewer", lambda name, model, root: (lambda p: found[name]))
    text = cp.compare(tmp_path, ["rules", "ai@big:model"])
    assert "4 planted errors in 1 workbooks" in text
    assert "| rules | 1 (25%) |" in text and "| ai (big:model) | 2 (50%) |" in text
    assert "| ai (big:model) | +25 pts |" in text
    assert "not labelled yet (`label --reviewer ai --model big:model`)" in text
    with pytest.raises(SystemExit):
        cp.parse("nonsense@m")
