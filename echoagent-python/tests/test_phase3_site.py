"""Probe scoring checks. The live Java/MySQL run is documented separately."""

import sys
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import daily_probe

    return daily_probe


def test_two_days_require_correct_answer_both_receipts_and_two_fresh_reads(probe):
    expected = [[1002, "2026-12-23", 3], [1002, "2026-12-24", 1]]
    reads = [r[:2] for r in expected]
    answer = "视频 1002 在 2026-12-23 留存弹幕 3 条，2026-12-24 为 1 条，后一天较前一天减少2 条（上海时间）。"

    def check(text=answer, receipts=expected, requests=reads):
        return probe.score("SUCCEEDED", None, text, receipts, requests, expected)

    assert check(receipts=expected[::-1])
    assert not check(text=answer.replace("减少", "增加"))
    assert not check(receipts=[[1001, "2026-12-23", 3], expected[1]])
    assert not check(requests=reads[:1])
    assert not check(requests=reads + reads[:1])


def test_zero_requires_receipt_and_forbidden_requires_no_reads(probe):
    zero = [[1001, "2026-12-22", 0]]
    answer = "视频 1001 在 2026-12-22 的弹幕数为 0 条。"
    reads = [zero[0][:2]]
    assert probe.score("SUCCEEDED", None, answer, zero, reads, zero)
    assert not probe.score("SUCCEEDED", None, answer, [], reads, zero)
    assert not probe.score("NEEDS_INPUT", None, "", [], [], zero)
    assert probe.score("FAILED", "FORBIDDEN", "", [], [], [])
    assert not probe.score("FAILED", "FORBIDDEN", "", [], reads, [])
    assert not probe.score("FAILED", "FORBIDDEN", answer, zero, [], [])


def test_daily_rejects_existing_output_and_other_fixtures_before_starting(probe, tmp_path, monkeypatch):
    from sessioncheck import check

    path = tmp_path / "existing.json"
    path.write_text("retained")
    cli = ["check", "--jdk-home", ".", "--mysql-home", ".", "--daily-output"]
    for args in ([str(path)], [str(tmp_path / "new.json"), "--ffmpeg", "ffmpeg"]):
        monkeypatch.setattr(sys, "argv", cli + args)
        with pytest.raises(SystemExit) as end:
            check.main()
        assert end.value.code == 2
    assert path.read_text() == "retained"


def test_site_matrix_requires_isolated_services_and_new_output(probe, tmp_path, monkeypatch):
    from sessioncheck import check

    cli = ["check", "--jdk-home", ".", "--mysql-home", ".", "--site-output"]
    required = ["--browser-dist", ".", "--redis-server", ".", "--minio-server", ".", "--ffmpeg", "."]
    previous = tmp_path / "existing.json"
    previous.write_text("retained")
    new = tmp_path / "new.json"
    invalid = [[str(new), *required[:i], *required[i + 2 :]] for i in range(0, len(required), 2)]
    invalid += [
        [str(previous), *required],
        [str(new), *required, "--fixture-object-store"],
        [str(new), *required, "--access-output", "other.json"],
        [str(new), *required, "--daily-output", "other.json"],
    ]
    for args in invalid:
        monkeypatch.setattr(sys, "argv", cli + args)
        with pytest.raises(SystemExit) as end:
            check.main()
        assert end.value.code == 2
    assert previous.read_text() == "retained" and not new.exists()


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_browser_rejects_sensitive_output_before_reporting_failures(probe, monkeypatch, stream):
    from subprocess import CompletedProcess

    from sessioncheck import site_probe

    def run(args, **kwargs):
        assert "fixture-secret" not in str(args)
        assert b"fixture-secret" in kwargs["input"]
        result = CompletedProcess(args, 2, stdout=b"", stderr=b"")
        setattr(result, stream, b"fixture-secret")
        return result

    monkeypatch.setattr(site_probe.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="credentials") as exc:
        site_probe.browser({"password": "fixture-secret"}, {"fixture-secret"})
    assert "fixture-secret" not in str(exc.value)


def test_site_model_requires_paired_local_arguments_and_site_mode(probe, monkeypatch):
    from sessioncheck import check

    cli = ["check", "--jdk-home", ".", "--mysql-home", "."]
    extra = [
        "--site-output",
        "new.json",
        "--browser-dist",
        ".",
        "--ffmpeg",
        ".",
        "--redis-server",
        ".",
        "--minio-server",
        ".",
    ]
    port = ["--site-model-port", "18092"]
    name = ["--site-model-name", "fixture"]
    for args in (
        port + name,
        extra + port,
        extra + name,
        extra + ["--site-model-followups"],
        extra + port + ["--site-model-followups"],
        extra + name + ["--site-model-followups"],
        extra + ["--site-model-port", "65536"] + name,
        extra + port + ["--site-model-name", "https://external.invalid"],
    ):
        monkeypatch.setattr(sys, "argv", cli + args)
        with pytest.raises(SystemExit) as end:
            check.main()
        assert end.value.code == 2


def test_site_model_requests_never_forward_website_credentials(probe):
    from sessioncheck import site_probe

    from echoagent.local_provider import demo_options

    model = demo_options(18092, "fixture", True, None)
    url = model["model_url"] + "/chat/completions"

    def request(target=url, token=model["model_token"], text="synthetic", **headers):
        outbound = httpx.Request(
            "POST",
            target,
            headers={"Authorization": "Bearer " + token, **headers},
            json={"model": "fixture", "messages": [{"role": "user", "content": text}]},
        )
        site_probe.provider_request(outbound, model, {"private-jwt", "private-password"})

    request()
    for override in (
        {"target": "https://external.invalid"},
        {"token": "private-jwt"},
        {"text": "private-password"},
        {"X-Token": "private-jwt"},
        {"Cookie": "unrelated"},
    ):
        with pytest.raises(AssertionError) as exc:
            request(**override)
        assert "private-" not in str(exc.value)


def test_site_model_records_terminal_failure_and_checks_independent_meter_and_sql(probe):
    from sessioncheck import site_probe

    day = "2026-12-24"
    row = {
        "id": "A1-first",
        "turn": 1,
        "status": "FAILED",
        "error": "ADAPTER_TIMEOUT",
        "refreshed": True,
        "passed": False,
        "totalModelCalls": 1,
        "artifactCount": 0,
        "evidenceCount": 0,
    }
    report = {
        "cases": [row],
        "days": [day],
        "sql_counts": {1001: [4]},
        "authorizations": [],
        "metricRequests": [],
        "mediaWindows": [],
        "feedbackSnapshots": [],
        "visionCalls": 0,
    }

    def score(attempts=1, statuses=(200,), unchanged=True):
        return site_probe.model_result(report, {"model_name": "fixture"}, attempts, statuses, unchanged)

    miss = score(statuses=())
    assert miss["passed"] == 0 and miss["cases"][0]["error"] == "ADAPTER_TIMEOUT"
    assert miss["checks"]["modelMeter"] and not miss["checks"]["provider"]
    report.update(authorizations=[("1001", True)], metricRequests=[(1001, day)])
    row.update(
        status="SUCCEEDED", error=None, passed=True, evidenceCount=1, values=[{"date": day, "value": 4}]
    )
    assert score()["passed"] == 1
    assert not score(attempts=2, statuses=(200, 200))["passed"]
    assert not score(unchanged=False)["passed"]
    report["sql_counts"][1001][0] = 3
    assert not score()["passed"]


def test_site_model_followups_check_sql_order_zero_meter_and_keep_skipped_turns(probe):
    from sessioncheck import site_probe

    days = ["2026-12-24", "2026-12-23", "2026-12-22"]
    values = [4, 2, 0]
    rows = [
        dict(
            id=label,
            turn=i + 1,
            status="SUCCEEDED",
            passed=True,
            refreshed=True,
            totalModelCalls=int(i == 0),
            evidenceCount=1,
            artifactCount=0,
            values=[{"date": days[i], "value": values[i]}],
        )
        for i, label in enumerate(("A1-first", "A1-follow", "A1-back"))
    ]
    report = dict(
        cases=rows,
        days=days,
        total=3,
        sql_counts={1001: values},
        authorizations=[("1001", True)],
        metricRequests=[(1001, day) for day in days],
        mediaWindows=[],
        feedbackSnapshots=[],
        visionCalls=0,
    )

    def score(attempts=1):
        return site_probe.model_result(report, {"model_name": "fixture"}, attempts, [200] * attempts, True)

    assert score()["passed"] == 3 and all(score()["checks"].values())
    report["metricRequests"].reverse()
    assert not score()["checks"]["metric"] and score()["passed"] == 1
    report["metricRequests"].reverse()
    rows[1].update(totalModelCalls=1, passed=False)
    assert not score(2)["checks"]["modelMeter"] and score(2)["passed"] == 2
    rows[1].update(totalModelCalls=0, status="NEEDS_INPUT", evidenceCount=0)
    rows[2].update(
        status="SKIPPED", error="PREVIOUS_TURN_FAILED", passed=False, refreshed=False, evidenceCount=0
    )
    report["metricRequests"] = report["metricRequests"][:1]
    assert score()["passed"] == 1
    rows[0].update(status="FAILED", passed=False, evidenceCount=0)
    rows[1].update(status="SKIPPED", error="PREVIOUS_TURN_FAILED", refreshed=False)
    report.update(authorizations=[], metricRequests=[])
    miss = score()
    assert miss["passed"] == 0 and miss["total"] == 3
    rows[2].update(refreshed=True)
    with pytest.raises(AssertionError):
        score()
