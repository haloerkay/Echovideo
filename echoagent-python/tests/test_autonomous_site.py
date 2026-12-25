"""The site gate needs real reads and a metered autonomous plan for every delivery."""

import json
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import autonomous_site

    return autonomous_site


def test_delivery_requires_proposal_and_real_sql(probe):
    expected = [[1001, "2026-12-25", 4]]
    row = dict(
        status="SUCCEEDED",
        error=None,
        answer=True,
        observed=expected,
        expected=expected,
        reads=[expected[0][:2]],
        creator=[[1001, True]],
        planning="autonomous",
        model_calls=2,
        calls=["proposal", "query_video_metrics"],
    )
    assert probe.passed(row, 1001, False)
    for change in (
        dict(planning="host_fallback"),
        dict(model_calls=1),
        dict(calls=["proposal", "proposal", "query_video_metrics"], model_calls=3),
        dict(calls=["proposal", "read_skill"]),
        dict(calls=["read_skill", "query_video_metrics"]),
        dict(reads=[]),
        dict(reads=row["reads"] * 2),
        dict(observed=[[1001, "2026-12-25", 0]]),
        dict(creator=[[1001, False]]),
    ):
        assert not probe.passed({**row, **change}, 1001, False)


def test_forbidden_is_not_a_successful_zero(probe):
    row = dict(
        status="FAILED",
        error="FORBIDDEN",
        answer=False,
        observed=[],
        expected=[],
        reads=[],
        creator=[[2001, False]],
        planning=None,
        model_calls=0,
        calls=[],
    )
    assert probe.passed(row, 2001, False)
    assert not probe.passed({**row, "answer": True}, 2001, False)
    assert not probe.passed({**row, "calls": ["proposal"], "model_calls": 1}, 2001, False)
    assert not probe.passed({**row, "reads": [[2001, "2026-12-25"]]}, 2001, False)
    assert not probe.passed({**row, "calls": ["query_video_metrics"], "model_calls": 1}, 2001, False)


async def test_only_local_relay_and_authorized_reads_may_reach_network(probe, monkeypatch):
    calls = []

    async def record(_, request):
        calls.append(request.url)
        return httpx.Response(200, json={})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", record)
    with pytest.raises(ValueError):
        probe.SiteTransport("https://example.org", set())
    local = "http://127.0.0.1:1234"
    grants = set()
    transport = probe.SiteTransport(local, grants)
    async with httpx.AsyncClient(transport=transport) as client:
        for path in (
            "http://127.0.0.1:5555/api/internal/agent/principal",
            local + "/api/internal/agent/metrics?videoId=1001",
            local + "/api/internal/agent/metrics?videoId=2001",
            probe.MODEL + "/chat/completions",
        ):
            with pytest.raises(httpx.RequestError):
                await client.get(path)
        grants.update({(1001, True), (2001, True)})
        with pytest.raises(httpx.RequestError):
            await client.get(local + "/api/internal/agent/metrics?videoId=2001")
        assert not calls and transport.blocked == 5
        await client.get(local + "/api/internal/agent/metrics?videoId=1001")
        assert len(calls) == 1


def test_report_no_overwrite(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(probe.os, "environ", dict(probe.os.environ))
    monkeypatch.setattr(probe, "run", lambda *args: {"passed": 0, "total": 1, "metric_requests": 0})
    path = tmp_path / "results.json"
    args = [
        part for key in ("jdk-home", "mysql-home", "redis-server") for part in ("--" + key, str(tmp_path))
    ]
    args.extend(["--output", str(path)])
    assert probe.main(args) == 1
    assert json.loads(path.read_bytes())["passed"] == 0
    with pytest.raises(SystemExit):
        probe.main(args)
