import json
from pathlib import Path
from types import SimpleNamespace

from sheet_audit import generate as gen

FIXTURE = Path(__file__).parent / "fixtures" / "cloud_cost.json"


def fake_chat(content, done_reason="stop"):
    def chat(**kwargs):
        assert kwargs["format"] == gen.SPEC_SCHEMA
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


def test_build_all_records_unbuildable_specs(tmp_path):
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "good.json").write_text(FIXTURE.read_text())
    bad = {"title": "bad", "sheets": [{"name": "S", "cells": [{"ref": "B", "type": "number", "value": "15%"}]}]}
    (specs / "bad.json").write_text(json.dumps(bad))
    gen.build_all(specs, tmp_path / "clean")
    index = {e["id"]: e for e in json.loads((tmp_path / "clean" / "index.json").read_text())}
    assert "build_error" in index["bad"]
    assert index["good"]["eval_problems"] == []
    assert (tmp_path / "clean" / "good.xlsx").exists()
