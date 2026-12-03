"""AI reviewers, run on a local open-weight model through Ollama.

- ai_review:  the model reads the whole workbook (formulas and computed values)
              and lists the cells it thinks are wrong. No rules involved.
- hybrid:     the rules find candidates; the model reads the workbook and judges
              the medium-confidence ones a mistake or intended. Mistakes become
              high confidence, intended ones are dropped. High-confidence findings
              and facts (a cycle, a formula that does not compute) skip the model.
- judge-all:  the first hybrid: the model judges every rule finding.
- union:      rules plus AI findings on cells the rules did not flag.

Model answers are cached in <data>/reviews/<model>/<mode>/, keyed by a hash of
the workbook, so an interrupted run resumes and `score` can be rerun for free.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import ollama
from openpyxl import load_workbook

from openpyxl.utils.cell import column_index_from_string, coordinate_from_string

from .check import Finding, _canon, check, grouped
from .spec import evaluate, snapshot

DEFAULT_REVIEW_MODEL = "qwen2.5:7b"

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "cell": {"type": "string"},
                    "problem": {"type": "string"},
                    "fix": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium"]},
                },
                "required": ["cell", "problem", "fix", "confidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["findings"],
    "additionalProperties": False,
}

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "reason": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["mistake", "intended"]},
                },
                "required": ["id", "reason", "verdict"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}

REVIEW_PROMPT = """You are an experienced software engineer reviewing a spreadsheet that an AI assistant built. Each line below is one row: cells as REF: value. Formulas are followed by -> and the value they compute.

{workbook}

Find cells that are wrong. Typical mistakes: a typed number where the neighbouring cells use a copied formula; a SUM/AVERAGE range that misses a row; a reference that should be absolute ($B$2) but shifts when copied; the wrong function (MIN instead of MAX); a sign error (+ instead of -); an input in the wrong unit (thousands vs units, 15 instead of 0.15); a reference to the wrong cell or sheet; a formula that depends on itself; a formula that reads an empty cell.

Rules:
- "cell" is one cell as Sheet!A1, using a sheet name from above.
- Report only cells you believe are actually wrong, each once. If nothing is wrong, return an empty list.
- "confidence" is high when you are sure, medium when it could be intended."""

VERDICT_PROMPT = """You are an experienced software engineer reviewing a spreadsheet that an AI assistant built. Each line below is one row: cells as REF: value. Formulas are followed by -> and the value they compute.

{workbook}

An automated checker flagged these cells:
{candidates}

For each id, decide whether the flagged cell is a real mistake that would give a wrong number, or intended (the spreadsheet is fine as it is there). Give a short reason first, then the verdict. Answer every id once."""

# eval_error and circular_ref are facts about the workbook, not judgements.
FACT_RULES = {"eval_error", "circular_ref"}


# ---- rendering ------------------------------------------------------------

def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, str) and not v.startswith("="):
        return json.dumps(v)
    return str(v)


def render_workbook(path: Path, values: dict | None = None, rows: tuple[int, int] | None = None,
                    sheet: str | None = None) -> str:
    """The workbook as text, one line per row, formulas with their computed value."""
    wb = load_workbook(path)
    values = evaluate(path) if values is None else values
    by_row: dict = {}
    for (s, coord), v in snapshot(wb).items():
        col, row = coordinate_from_string(coord)
        if sheet and s != sheet or rows and not rows[0] <= row <= rows[1]:
            continue
        by_row.setdefault(s, {}).setdefault(row, []).append((column_index_from_string(col), coord, v))
    out = []
    for s in wb.sheetnames:
        if s not in by_row:
            continue
        out.append(f"## Sheet: {s}")
        for row in sorted(by_row[s]):
            cells = []
            for _, coord, v in sorted(by_row[s][row]):
                text = f"{coord}: {_fmt(v)}"
                if isinstance(v, str) and v.startswith("="):
                    text += f" -> {_fmt(values.get((s, coord)))}"
                cells.append(text)
            out.append(" | ".join(cells))
        out.append("")
    return "\n".join(out).strip()


# ---- the model call, cached ----------------------------------------------

def _ask(model: str, prompt: str, schema: dict) -> dict:
    try:
        response = ollama.chat(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            format=schema,
            # temperature 0 + a fixed seed: the same workbook gets the same review.
            options={"num_ctx": 16384, "temperature": 0, "seed": 0, "num_predict": 4000},
        )
    except ollama.ResponseError as e:
        # Ollama stops a model stuck repeating itself ("prediction aborted, token
        # repeat limit reached"). That is the model's answer for this workbook,
        # not an outage: record it and go on. Anything else (model not found,
        # out of memory) stops the run.
        if "prediction aborted" in str(e).lower():
            return {"error": f"aborted by Ollama ({e.error})"}
        raise
    if response.done_reason == "length":
        return {"error": "output cut off"}
    try:
        return json.loads(response.message.content or "")
    except json.JSONDecodeError as e:
        return {"error": f"invalid JSON ({e})"}


class Cache:
    """Model answers on disk: <root>/<model>/<mode>/<file>.json"""

    counts = {"asked": 0, "reused": 0}  # over the whole run, for the summary line

    def __init__(self, root: Path | None, model: str, mode: str):
        self.dir = root / re.sub(r"[^A-Za-z0-9_.-]", "_", model) / mode if root else None

    def get(self, path: Path, key: str, compute, legacy_keys: tuple[str, ...] = ()):
        """The saved answer if its key matches, else compute() and save it.
        An answer saved under a legacy key (version 2 hashed the .xlsx file,
        whose bytes change on every rebuild) is reused and re-saved under the
        current key."""
        if self.dir is None:
            return compute()
        f = self.dir / f"{Path(path).stem}.json"
        if f.exists():
            saved = json.loads(f.read_text())
            if saved.get("key") == key:
                Cache.counts["reused"] += 1
                return saved["answer"]
            if saved.get("key") in legacy_keys:
                f.write_text(json.dumps({"key": key, "answer": saved["answer"]}, indent=1))
                Cache.counts["reused"] += 1
                return saved["answer"]
        Cache.counts["asked"] += 1
        answer = compute()
        self.dir.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"key": key, "answer": answer}, indent=1))
        return answer


def unusable_answers(cache_root: Path, model: str, mode: str) -> tuple[int, int]:
    """(answers the model gave that could not be used, all answers) in the cache."""
    d = Cache(cache_root, model, mode).dir
    answers = [json.loads(f.read_text())["answer"] for f in d.glob("*.json")] if d and d.exists() else []
    bad = sum(not isinstance(a, dict) or "error" in a or not isinstance(a.get(
        "findings" if mode == "ai" else "verdicts"), list) for a in answers)
    return bad, len(answers)


def _key(*parts: str) -> str:
    """Key of a model answer: the model and the exact prompt it was sent, so a
    rebuilt or re-cloned workbook with the same content reuses the answer."""
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode())
        h.update(b"\0")
    return h.hexdigest()[:16]


def _file_key(path: Path, *parts: str) -> str:
    """Version 2 key (file bytes + prompt template), kept to reuse old answers."""
    h = hashlib.sha256(Path(path).read_bytes())
    for p in parts:
        h.update(p.encode())
    return h.hexdigest()[:16]


# ---- reviewers ------------------------------------------------------------

CELL_IN_TEXT = re.compile(r"(?:('[^']+'|[^\s!'\"(),:;]+)\s*!\s*)?\$?([A-Za-z]{1,3})\$?(\d+)\b")


def _parse_cell(text, sheets: list[str], grid_cells: set) -> tuple[str, str] | None:
    """The first cell named in the model's text: 'Costs!$C$5', "'Cost Plan'!C5",
    'Costs!C5:C9' (its first cell), 'Costs!C5 (should be absolute)', or 'C5'
    when the workbook has one sheet -> (sheet, 'C5'). None if no such cell."""
    if not isinstance(text, str):
        return None
    for m in CELL_IN_TEXT.finditer(text):
        sheet, cell = (m.group(1) or "").strip("'\" "), f"{m.group(2).upper()}{m.group(3)}"
        if not sheet:
            if len(sheets) != 1:
                continue
            sheet = sheets[0]
        match = [s for s in sheets if s.lower() == sheet.lower()]
        if match and (match[0], cell) in grid_cells:
            return match[0], cell
    return None  # a cell that does not exist cannot hold the mistake


def _fix_is_no_change(fix, current) -> bool:
    """The model flagged a cell, then proposed the formula already in it (a small
    model's most common false alarm on the development set: 10 of 16 issues)."""
    if not isinstance(fix, str) or not isinstance(current, str) or not current.startswith("="):
        return False
    m = re.search(r"=\s*[^=\s].*", fix)
    if not m:
        return False
    proposed = m.group(0).strip().rstrip(".").strip("`'\" ")
    return _canon(proposed) == _canon(current)


def _items(answer, key: str) -> list[dict]:
    """answer[key] as a list of dicts, whatever shape the model actually returned."""
    items = answer.get(key) if isinstance(answer, dict) else None
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def ai_review(path: Path, model: str = DEFAULT_REVIEW_MODEL, cache_root: Path | None = None) -> list[Finding]:
    """The model reviews the whole workbook on its own."""
    values = evaluate(path)
    text = render_workbook(path, values)
    prompt = REVIEW_PROMPT.format(workbook=text)
    answer = Cache(cache_root, model, "ai").get(
        path, _key(model, prompt), lambda: _ask(model, prompt, REVIEW_SCHEMA),
        legacy_keys=(_file_key(path, model, REVIEW_PROMPT),))
    wb = load_workbook(path)
    cells = set(snapshot(wb))
    out, seen = [], set()
    grid = snapshot(wb)
    for item in _items(answer, "findings"):
        where = _parse_cell(item.get("cell"), wb.sheetnames, cells)
        if where is None or where in seen or _fix_is_no_change(item.get("fix"), grid.get(where)):
            continue
        seen.add(where)
        out.append(Finding("ai", *where, str(item.get("problem", "")), str(item.get("fix", "")),
                           "high" if str(item.get("confidence", "")).lower() == "high" else "medium"))
    return out


def hybrid(path: Path, model: str = DEFAULT_REVIEW_MODEL, cache_root: Path | None = None,
           judge: str = "medium") -> list[Finding]:
    """Rule findings, confirmed or dropped by the model.

    judge="medium": the model judges only the medium-confidence findings; high
    ones are kept as they are. judge="all": it judges every finding (version 1;
    on the development set a 7B model called 80% of them intended, real ones
    included, so this lost half of what the rules caught)."""
    findings = check(path)
    issues = _merge_by_cell(grouped([f for f in findings if f.rule not in FACT_RULES]))
    if judge == "medium":
        issues = [g for g in issues if all(f.confidence == "medium" for f in g)]
    judged = {id(f) for g in issues for f in g}
    if not issues:
        return findings
    lines = []
    for i, g in enumerate(issues):
        cells = list(dict.fromkeys(f"{f.sheet}!{f.cell}" for f in g))
        where = ", ".join(cells[:5]) + (f" (+{len(cells) - 5} more)" if len(cells) > 5 else "")
        lines.append(f"{i}. {where}: " + "; ".join(dict.fromkeys(f.message for f in g)))
    candidates = "\n".join(lines)
    text = render_workbook(path)
    prompt = VERDICT_PROMPT.format(workbook=text, candidates=candidates)
    answer = Cache(cache_root, model, "hybrid" if judge == "all" else "hybrid-medium").get(
        path, _key(model, prompt), lambda: _ask(model, prompt, VERDICT_SCHEMA),
        legacy_keys=(_file_key(path, model, VERDICT_PROMPT, candidates),))
    verdicts = {}
    for v in _items(answer, "verdicts"):
        try:
            i = int(v.get("id"))  # small models write "3" or 3.0
        except (TypeError, ValueError):
            continue
        verdict = str(v.get("verdict", "")).strip().lower()
        if verdict in {"mistake", "intended"}:
            verdicts.setdefault(i, {"verdict": verdict, "reason": str(v.get("reason", ""))})
    out = [f for f in findings if id(f) not in judged]
    for i, g in enumerate(issues):
        v = verdicts.get(i)
        for f in g:
            if v is None:
                out.append(f)  # no verdict: keep what the rules said
            elif v.get("verdict") == "mistake":
                out.append(Finding(f.rule, f.sheet, f.cell, f.message, f.suggestion, "high", f.group))
            else:  # judged intended: dropped from scoring, kept for inspection
                out.append(Finding(f.rule, f.sheet, f.cell, f.message,
                                   f"AI: intended ({v.get('reason', '')})", "low", f.group))
    return out


def _merge_by_cell(groups: list[list[Finding]]) -> list[list[Finding]]:
    """Two rules flagging the same cell describe one candidate: the model judges it once."""
    merged: list[list[Finding]] = []
    for g in groups:
        cells = {(f.sheet, f.cell) for f in g}
        hit = [m for m in merged if cells & {(f.sheet, f.cell) for f in m}]
        for m in hit:
            merged.remove(m)
            g = m + g
        merged.append(g)
    return merged


def union(path: Path, model: str = DEFAULT_REVIEW_MODEL, cache_root: Path | None = None) -> list[Finding]:
    """Everything the rules find, plus what the AI finds on cells the rules did not flag."""
    findings = check(path)
    flagged = {(f.sheet, f.cell) for f in findings}
    return findings + [f for f in ai_review(path, model, cache_root) if (f.sheet, f.cell) not in flagged]


REVIEWERS = ("rules", "ai", "hybrid", "judge-all", "union")


def make_reviewer(name: str, model: str = DEFAULT_REVIEW_MODEL, cache_root: Path | None = None):
    if name == "rules":
        return check
    if name == "ai":
        return lambda p: ai_review(p, model, cache_root)
    if name == "hybrid":
        return lambda p: hybrid(p, model, cache_root, judge="medium")
    if name == "judge-all":
        return lambda p: hybrid(p, model, cache_root, judge="all")
    if name == "union":
        return lambda p: union(p, model, cache_root)
    raise ValueError(f"unknown reviewer {name!r}; choose from {REVIEWERS}")
