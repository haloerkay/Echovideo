"""Policy selection, comparable rule checks and retention of failed model attempts."""

import json
import runpy
import sys

import httpx
import pytest
from test_task_eval_v8 import SCRIPTS
from test_task_eval_v8 import evaluation as evaluation

PROVIDER = ["--local-port", "18477", "--model", "unit"]


def cli(monkeypatch, tmp_path, *args):
    script = SCRIPTS / "evaluate_tasks.py"
    output = tmp_path / "report.json"
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.setattr(sys, "argv", [str(script), "--output", str(output), *args])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(script), run_name="__main__")
    return exc.value.code, json.loads(output.read_bytes())


def test_rules_use_common_checks_without_model_or_provider(monkeypatch, tmp_path):
    def unexpected(*args, **kwargs):
        pytest.fail("Rule replay must not send HTTP requests")

    monkeypatch.setattr(httpx.AsyncClient, "send", unexpected)
    monkeypatch.setenv("ECHO_MODEL_FIRST", "1")
    code, report = cli(monkeypatch, tmp_path, "--rules-only")
    assert report["suite"] == "v8" and report["transport"] == "none" and report["model"] is None
    assert "standard" not in report and "guided" not in report
    stats = report["rules"]["summary"]
    assert stats["positive"]["total"] == 9 and stats["refusal"] == {"total": 5, "passed": 5}
    assert stats["calls"] == 0 and stats["reported_tokens"] is None
    rows = {r["id"]: r for r in report["rules"]["turns"]}
    assert code == int(any(not r["passed"] for r in rows.values()))
    assert all(r["calls"] == 0 and r["checks"]["meter"] for r in rows.values())
    assert all(not {"native", "decision"}.intersection(r["checks"]) for r in rows.values())
    assert rows["daily"]["passed"] and rows["daily"]["checks"]["days"]
    assert len(rows["daily"]["observed_days"]) == 1
    assert "observed_days" not in rows["first-scene"]
    assert "evidence" in rows["first-scene"]["checks"]
    assert rows["forbidden"]["checks"]["no_dispatch"]


def test_observed_days_preserve_order_without_relaxing_scoring(evaluation):
    case = {"id": "pair", "expect": "daily", "days": [1, 2]}
    dates = ["2026-02-28", "2026-02-29", "2026-03-01", "20260301", "other", None]
    row = {
        "snapshot": {
            "status": "SUCCEEDED",
            "errorCode": None,
            "totalModelCalls": 0,
            "createdAt": "2026-03-02T00:00:00+08:00",
        },
        "events": [{"sequence": 1, "type": "DONE"}],
        "evidence": [{"id": str(i), "data": {"date": day}} for i, day in enumerate(dates)],
        "meta": {"videoId": "1001"},
    }
    result = evaluation["measure"](case, row, [], None, None, [], rules=True)
    assert result["observed_days"] == ["2026-02-28", "2026-03-01"]
    assert not result["checks"]["days"]


def test_standard_only_keeps_timeouts_in_report(monkeypatch, tmp_path):
    async def timeout(request):
        raise httpx.ReadTimeout("test", request=request)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: httpx.MockTransport(timeout))
    code, report = cli(monkeypatch, tmp_path, "--standard-only", "--suite", "v9", *PROVIDER)
    assert code == 1 and report["transport"] == "loopback"
    assert "rules" not in report and "guided" not in report
    stats = report["standard"]["summary"]
    assert stats["positive"] == {"total": 9, "passed": 0}
    assert stats["refusal"] == {"total": 5, "passed": 5}
    assert stats["errors"]["ADAPTER_TIMEOUT"] > 0
    assert stats["calls"] > 0 and stats["reported_calls"] == 0 and stats["reported_tokens"] is None
    first = report["standard"]["turns"][0]
    assert {"native", "decision"} <= first["checks"].keys()


@pytest.mark.parametrize(
    "args",
    [
        ["--rules-only", "--model", "unit"],
        ["--rules-only", "--local-port", "18477"],
        ["--rules-only", "--structured"],
        ["--rules-only", "--guided-only"],
        ["--rules-only", "--standard-only"],
        ["--standard-only", "--guided-only", *PROVIDER],
        ["--standard-only", "--structured", *PROVIDER],
        ["--standard-only"],
        ["--guided-only", "--model", "unit"],
        ["--local-port", "18477"],
    ],
)
def test_invalid_modes_fail_before_running(evaluation, tmp_path, args):
    with pytest.raises(SystemExit) as exc:
        evaluation["parse_args"](["--output", str(tmp_path / "report.json"), *args])
    assert exc.value.code == 2


def test_register_suite_without_opening_it(evaluation, tmp_path):
    base = ["--output", str(tmp_path / "report.json"), *PROVIDER]
    assert evaluation["parse_args"](base).only is None
    opts = evaluation["parse_args"]([*base, "--guided-only", "--structured", "--suite", "phase3"])
    assert opts.only == "guided" and opts.structured
    assert evaluation["SUITES"][opts.suite] == SCRIPTS / "fixtures" / "turns_phase3.json"
