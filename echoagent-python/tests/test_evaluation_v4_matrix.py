"""Assure the evaluator cannot report an incomplete or stale run as a pass."""

import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/evaluate.py"
matrix = runpy.run_path(str(SCRIPT))


def test_pinned_inventory(monkeypatch, tmp_path):
    drafts, fixtures = matrix["inputs"]()
    assert len(drafts["cases"]) == 24 and len(fixtures["cases"]) == 7
    drafts["cases"][0]["prompt_template"] = "changed"
    for name, data in [("scenarios.json", drafts), ("engineering-cases.json", fixtures)]:
        (tmp_path / name).write_text(json.dumps(data))
    reader = matrix["inputs"]
    monkeypatch.setitem(reader.__globals__, "SPECS", tmp_path)
    with pytest.raises(ValueError, match="Inventory changed"):
        reader()


def test_skips_teardown_and_duplicates_are_not_passes():
    log = matrix["Log"]()

    def step(phase, outcome):
        log.pytest_runtest_logreport(SimpleNamespace(nodeid="case", when=phase, outcome=outcome))

    assert log.result("case") == "NOT_VERIFIED"
    step("setup", "passed")
    step("call", "skipped")
    step("teardown", "passed")
    assert log.result("case") == "NOT_VERIFIED"
    log = matrix["Log"]()
    step("setup", "passed")
    step("call", "passed")
    assert log.result("case") == "NOT_VERIFIED"
    step("teardown", "passed")
    assert log.result("case") == "PASS"
    step("teardown", "passed")
    assert log.result("case") == "FAIL"
    assert matrix["combine"](["PASS", "NOT_VERIFIED"]) == "NOT_VERIFIED"


def test_refuses_optimized_run_and_protects_unrelated_files(tmp_path):
    output = tmp_path / "report.json"
    cmd = [sys.executable, "-O", str(SCRIPT), "--output", str(output)]
    output.write_text("unrelated")
    assert subprocess.run(cmd, capture_output=True).returncode == 2
    assert output.read_text() == "unrelated"
    matrix["emit"]({"schema": matrix["SCHEMA"], "status": "PASS"}, output)
    assert subprocess.run(cmd, capture_output=True).returncode == 1
    assert json.loads(output.read_bytes())["status"] == "FAIL"
