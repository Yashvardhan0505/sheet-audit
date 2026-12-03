import json
from pathlib import Path
from types import SimpleNamespace

from openpyxl import load_workbook

from sheet_audit import generate as gen

FIXTURE = Path(__file__).parent / "fixtures" / "cloud_cost.json"


def fake_chat(content, done_reason="stop"):
    def chat(**kwargs):
        assert kwargs["format"] == gen.SPEC_SCHEMA
        assert kwargs["options"]["num_predict"] > 0  # a looping model must stop
        return SimpleNamespace(done_reason=done_reason, message=SimpleNamespace(content=content))
    return chat


def test_generate_one_parses_spec(monkeypatch):
    monkeypatch.setattr(gen.ollama, "chat", fake_chat(FIXTURE.read_text()))
    spec = gen.generate_one("some-model", "a topic", seed=3)
    assert spec["sheets"][0]["name"] == "Inputs"
    assert spec["_meta"] == {"topic": "a topic", "model": "some-model", "seed": 3}


def test_generate_one_skips_truncated_and_invalid(monkeypatch):
    monkeypatch.setattr(gen.ollama, "chat", fake_chat("{}", done_reason="length"))
    assert gen.generate_one("m", "t", 0) is None
    monkeypatch.setattr(gen.ollama, "chat", fake_chat('{"title": "x", "sheets": ['))
    assert gen.generate_one("m", "t", 0) is None


def test_build_repairs_small_model_slips_and_records_them(tmp_path):
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "good.json").write_text(FIXTURE.read_text())
    messy = {"title": "messy", "sheets": [{"name": "S", "cells": [
        {"ref": "A1", "type": "number", "value": "15%"},
        {"ref": "A2", "type": "number", "value": "$1,200"},
        {"ref": "A3", "type": "number", "value": ">$B$2*1.05"},
        {"ref": "A4", "type": "number", "value": ""},
        {"ref": "B", "type": "number", "value": "3"},
        {"ref": "A5", "type": "formula", "value": "SUM(A1:A2)"},
        {"ref": "A6", "type": "number", "value": ">=0.0125"},
        {"ref": "A7", "type": "number", "value": ">$A$2*1.05"},
        {"ref": "A8", "type": "number", "value": ">6"},
        {"ref": "A9", "type": "number", "value": "see notes"},
    ]}]}
    (specs / "messy.json").write_text(json.dumps(messy))
    gen.build_all(specs, tmp_path / "clean")
    index = {e["id"]: e for e in json.loads((tmp_path / "clean" / "index.json").read_text())}
    assert index["good"]["spec_issues"] == [] and index["good"]["eval_problems"] == []
    # A3 '>'+formula (2 repairs), A4 empty, B invalid ref, A6-A8 '>' (3), A7 formula, A9 text
    assert len(index["messy"]["spec_issues"]) == 9
    ws = load_workbook(tmp_path / "clean" / "messy.xlsx")["S"]
    assert ws["A1"].value == 0.15 and ws["A2"].value == 1200
    assert ws["A3"].value == "=$B$2*1.05"
    assert ws["A6"].value == 0.0125 and ws["A8"].value == 6
    assert ws["A7"].value == "=$A$2*1.05"
    assert ws["A9"].value == "see notes"
    assert ws["A5"].value == "=SUM(A1:A2)"


def test_explain_shows_what_failing_formulas_read(tmp_path):
    from openpyxl import Workbook
    from sheet_audit.spec import explain
    wb = Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["A2"], ws["A3"] = "Q1", 5, "=A1*A2"
    ws["B1"] = "=SUM(A1:A2)+Nope!C3"
    ws["B2"] = "=A3+1"  # fails only because A3 fails
    ws["B3"] = "=$S!A1*2"  # '$' before a sheet name is not valid Excel; A1 is text
    wb.save(tmp_path / "w.xlsx")
    lines = explain(tmp_path / "w.xlsx")
    assert "S!A3  =A1*A2  ->  #VALUE!  [ROOT]" in lines
    assert "    A1 = 'Q1'" in lines and "    A2 = 5" in lines
    assert "    Nope!C3: sheet 'Nope' does not exist" in lines
    assert "S!B2  =A3+1  ->  #VALUE!" in lines
    assert "    $S!A1 = 'Q1'  ('$' before a sheet name is not valid Excel)" in lines


def test_dollar_before_sheet_name_counts_as_a_problem(tmp_path):
    from openpyxl import Workbook
    from sheet_audit.spec import evaluate, problems
    wb = Workbook()
    wb.active.title = "S"
    wb.active["A1"], wb.active["A2"] = 3, "=$S!A1*2"  # pycel would compute 6
    wb.save(tmp_path / "w.xlsx")
    assert problems(evaluate(tmp_path / "w.xlsx")) == ["S!A2: #SYNTAX: '$' before a sheet name is not valid Excel"]


def test_version_matches_pyproject():
    import re
    import sheet_audit
    toml = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert re.search(r'^version = "(.+)"', toml, re.M).group(1) == sheet_audit.__version__


def test_heldout_topics_are_new_and_use_their_own_ids_and_seeds(tmp_path, monkeypatch):
    assert not set(gen.HELDOUT_TOPICS) & set(gen.TOPICS)
    seen = []

    def chat(**kwargs):
        seen.append(kwargs["options"]["seed"])
        return SimpleNamespace(done_reason="stop", message=SimpleNamespace(content=FIXTURE.read_text()))
    monkeypatch.setattr(gen.ollama, "chat", chat)
    gen.generate(tmp_path, "m", limit=2, topic_set="heldout")
    assert sorted(p.name for p in (tmp_path / "specs").glob("*.json")) == ["ho000.json", "ho001.json"]
    assert seen == [1000, 1001]
    meta = json.loads((tmp_path / "specs" / "ho001.json").read_text())["_meta"]
    assert meta["topic"] == gen.HELDOUT_TOPICS[1]


def test_generate_refuses_to_mix_sets_in_one_folder(tmp_path, monkeypatch):
    import pytest
    (tmp_path / "specs").mkdir()
    (tmp_path / "specs" / "ws000.json").write_text(FIXTURE.read_text())
    with pytest.raises(SystemExit, match="another set"):
        gen.generate(tmp_path, "m", limit=1, topic_set="heldout")
