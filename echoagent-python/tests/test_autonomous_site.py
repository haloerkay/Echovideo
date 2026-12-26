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


@pytest.mark.parametrize("ids", [[], [1001, 1002]])
def test_extended_no_metric_after_ambiguous_or_empty_catalog(probe, ids):
    page = dict(query="海岸", ids=ids)
    row = dict(
        status="NEEDS_INPUT",
        planning="autonomous",
        error=None,
        answer=False,
        calls=["proposal", "search_my_videos"],
        model_calls=2,
        completed=["catalog"],
        observed=[],
        reads=[],
        catalog=[page],
    )
    prompt = "请指定唯一的视频编号 " + " ".join(map(str, ids))
    assert probe.extended_passed(row, None, page, prompt)
    assert not probe.extended_passed(row, None, page, prompt + " 2001")
    if ids:
        assert not probe.extended_passed(row, None, page, "请指定唯一的视频编号")
    for changed in (
        dict(catalog=[]),
        dict(catalog=[dict(page, ids=[2001])]),
        dict(reads=[[1001, "2026-12-25"]]),
        dict(completed=["catalog", "metric"]),
        dict(calls=row["calls"] + ["query_video_metrics"], model_calls=3),
    ):
        assert not probe.extended_passed({**row, **changed}, None, page, prompt)


def test_extended_unique_requires_correct_order_and_fresh_grant(probe):
    page = dict(query="海岸日落", ids=[1002])
    expected = [[1002, "2026-12-25", 1]]
    row = dict(
        status="SUCCEEDED",
        planning="autonomous",
        error=None,
        answer=True,
        expected=expected,
        calls=["proposal", "search_my_videos", "query_video_metrics"],
        model_calls=3,
        completed=["catalog", "metric"],
        observed=expected,
        reads=[expected[0][:2]],
        creator=[[1002, True]],
        catalog=[page],
    )
    assert probe.extended_passed(row, 1002, page, None)
    for changed in (
        dict(creator=[]),
        dict(calls=["proposal", "query_video_metrics", "search_my_videos"]),
        dict(completed=["catalog"]),
        dict(catalog=[dict(page, ids=[1002, 2001])]),
    ):
        assert not probe.extended_passed({**row, **changed}, 1002, page, None)


@pytest.mark.parametrize("enabled", [False, True])
def test_catalog_relay_rejects_non_owner_without_disclosing_tokens(probe, capsys, enabled):
    from fastapi.testclient import TestClient

    owner = {"Authorization": "Bearer owner-test"}
    other = {"Authorization": "Bearer second-test"}
    rejected, pages = [], []
    app = probe.compare_agents.observer(
        "http://127.0.0.1:1/api", owner, other, [], set(), rejected, catalog=pages if enabled else None
    )
    with TestClient(app) as client:
        result = client.get("/api/internal/agent/my-videos", headers=other)
    assert result.status_code == 403 and not pages and rejected
    captured = capsys.readouterr()
    for token in (owner["Authorization"], other["Authorization"]):
        assert token not in str((captured.out, captured.err, result.text, rejected))
