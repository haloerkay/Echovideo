"""Exercise the offline verifier with saved reports. No service or model is needed."""

import copy
import hashlib
import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = runpy.run_path(str(ROOT / "scripts/summarize_tasks.py"))
ARCHIVE = ROOT.parent / "docs/round9-qwen-regression.json"


def save(path, report):
    path.write_text(json.dumps(report), encoding="utf-8")
    return str(path)


def test_two_files_and_two_modes_preserve_failed_date_check(tmp_path, capsys):
    report = json.loads(ARCHIVE.read_bytes())
    standard = report["standard"] = copy.deepcopy(report["guided"])
    for name, check in (("daily", "native"), ("negative", "days")):
        row = next(t for t in standard["turns"] if t["id"] == name)
        assert row["passed"]
        row["checks"][check] = row["passed"] = False
        for group in ("all", "positive"):
            standard["summary"][group]["passed"] -= 1
    path = save(tmp_path / "both.json", report)
    SCRIPT["main"]([path, str(ARCHIVE.with_name("round9-qwen-plain.json"))])
    table = capsys.readouterr().out
    assert "both.json | v8 | 普通工具 | 1/9 | 2/9 | 5/5 | 5 | 0 | 1 | 8/13 | 3426 | 257.2" in table
    assert "both.json | v8 | 结构化分步 | 3/9 | 3/9" in table
    assert "round9-qwen-plain.json | v9 | 分步工具 | 1/9 | 1/9 | 5/5 | 6 | 0 | 2" in table


def test_rules_keep_unreported_tokens_distinct_from_zero(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "fixture.json"
    save(fixture, [{"id": "deny", "expect": "deny"}])
    monkeypatch.setitem(SCRIPT["SUITES"], "phase3", fixture)
    report = json.loads(ARCHIVE.read_bytes())
    denied = next(t for t in report.pop("guided")["turns"] if t["expected"] == "deny")
    denied["id"] = "deny"
    report.update(
        model=None,
        transport="none",
        suite="phase3",
        fixture_sha256=hashlib.sha256(fixture.read_bytes()).hexdigest(),
        structured_guided=False,
        rules=dict(
            turns=[denied],
            summary=dict(
                all=dict(passed=1, total=1),
                positive=dict(passed=0, total=0),
                refusal=dict(passed=1, total=1),
                calls=0,
                reported_calls=0,
                reported_tokens=None,
                elapsed_ms=denied["elapsed_ms"],
                errors={"FORBIDDEN": 1},
            ),
        ),
    )
    SCRIPT["main"]([save(tmp_path / "rules.json", report)])
    assert "规则 | 0/0 | 0/0 | 1/1 | 0 | 0 | 0 | 0/0 | —" in capsys.readouterr().out


@pytest.mark.parametrize(
    "field,value",
    [
        (("fixture_sha256",), "invalid"),
        (("guided", "turns", 0, "id"), "wrong"),
        (("guided", "turns", 0, "expected"), "deny"),
        (("guided", "turns", 0, "checks"), {}),
        (("guided", "turns", 0, "passed"), True),
        (("guided", "turns", 0, "calls"), 2),
        (("guided", "turns", 0, "usage", "usage.total_tokens"), 0),
        (("guided", "turns", 0, "usage", "usage.reported_calls"), 3),
        (("guided", "summary", "positive", "passed"), 9),
        (("guided", "summary", "errors"), {}),
        (("guided", "summary", "elapsed_ms"), 0),
    ],
)
def test_bad_report_aborts_without_partial_output(field, value, tmp_path, capsys):
    report = json.loads(ARCHIVE.read_bytes())
    parent = report
    for key in field[:-1]:
        parent = parent[key]
    parent[field[-1]] = value
    with pytest.raises(SystemExit) as exc:
        SCRIPT["main"]([str(ARCHIVE), save(tmp_path / "bad.json", report)])
    captured = capsys.readouterr()
    assert exc.value.code == 2 and not captured.out and "bad.json" in captured.err
