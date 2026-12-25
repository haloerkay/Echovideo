"""Regression checks for the disposable site observer and its independent scoring rules."""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import autonomous_catalog_site

    return autonomous_catalog_site


def test_windows_and_fractional_edges(probe):
    start = datetime(2026, 12, 19)
    end = datetime(2026, 12, 26)
    accepted = end + timedelta(hours=8)
    tick = timedelta(microseconds=1)
    bullets = [
        (1, 45, start - tick),
        (1, 45, start),
        (1, 45, start + tick),
        (1, 0, end - tick),
        (1, 55, end),
        (2, 45, end - tick),
        (1, 55, accepted),
    ]
    params, sums = probe.overview(probe.Turn("", "", "complete", 1), accepted, bullets)
    assert params == dict(videoId="1", start=start.isoformat(), end=end.isoformat())
    assert sums == dict(total=3, senders=1, buckets=[2] + [0] * 10 + [1])
    params, sums = probe.overview(probe.Turn("", "", "rolling", 1), accepted, bullets)
    assert params["end"] == accepted.isoformat()
    assert sums == dict(total=2, senders=1, buckets=[0] * 11 + [2])


def test_filter_precedes_pagination_and_uses_both_date_bounds(probe):
    start, end = datetime(2026, 12, 25), datetime(2026, 12, 26)
    videos = {
        7: (43, "海岸", 1, end),
        6: (88, "海岸", 1, start),
        5: (43, "山谷", 1, start),
        4: (43, "海岸甲", 1, end - timedelta(microseconds=1)),
        3: (43, "海岸乙", 1, start),
        2: (43, "海岸丙", 1, start - timedelta(microseconds=1)),
    }
    scope = dict(query="海岸", limit=1, start_date=str(start.date()), end_date=str(end.date()))
    expected = [([4], 1, True), ([3], 2, False), ([], 2, False)]
    for offset, (ids, cursor, more) in enumerate(expected):
        params, matches = probe.page(probe.Turn("", "", dict(scope, offset=offset)), videos)
        assert params["offset"] == str(offset)
        assert matches == dict(ids=ids, nextOffset=cursor, hasMore=more)


def test_site_can_have_more_rows_beyond_agent_cursor_cap(probe):
    principal = SimpleNamespace(owner="owner")
    scope = dict(query="海岸", offset=1000, limit=1)
    expected = dict(ids=[4], nextOffset=1001, hasMore=True)
    videos = {4: (43, "海岸", 1, None)}
    cursor = dict(
        owner="owner", sessionId="session", runId="run", filters=scope, nextOffset=1000, complete=True
    )
    row = dict(
        snapshot=dict(answer={"text": "1. 4 · 海岸"}, sessionId="session", runId="run"),
        meta=dict(candidateIds=["4"], catalogPage=cursor, historyAccess=[dict(videoId="4", readable=False)]),
        evidence=[],
    )
    assert probe.listing_ok(row, principal, scope, expected, videos)
    for change in (
        dict(nextOffset=1001),
        dict(complete=False),
        dict(owner="other"),
        dict(sessionId="different"),
    ):
        row["meta"]["catalogPage"] = {**cursor, **change}
        assert not probe.listing_ok(row, principal, scope, expected, videos)


def test_successful_empty_page_still_needs_real_read_and_admitted_tool(probe):
    scope = dict(query="海岸", offset=3, limit=1)
    case = probe.Turn("empty", "", scope)
    snap = dict(
        status="SUCCEEDED",
        answer={"text": "未找到匹配的视频。"},
        totalModelCalls=3,
        preparationCalls=1,
        errorCode=None,
    )
    tools = ["read_skill", "search_my_videos"]
    row = dict(
        snapshot=snap,
        evidence=[],
        meta={},
        tools=tools,
        planning=dict(mode="autonomous", intent="catalog", reason=None),
        toolSpans=[dict(tool=t, result="OK", skill="resource-discovery") for t in tools],
        observations=[dict(proposal="READY"), {}, {}],
    )
    observer = dict(
        calls=["proposal", *tools],
        args=[dict(name="resource-discovery"), scope],
        reads=[probe.page(case, {})],
        videos={},
        grants=set(),
    )

    def passed(**change):
        audit = SimpleNamespace(**{**observer, **change})
        return probe.grade(case, row, audit, None, [], None)["passed"]

    assert passed()
    assert not passed(reads=[])
    assert not passed(reads=observer["reads"] * 2)
    assert not passed(args=[observer["args"][0], dict(scope, offset=4)])
    assert not passed(calls=["proposal", "proposal", tools[-1]])
    row["toolSpans"][-1]["result"] = "ERROR"
    assert not passed()
    row["toolSpans"][-1]["result"] = "OK"
    row["meta"]["candidateIds"] = ["999"]
    assert not passed()


def test_denial_requires_negative_grant_and_no_business_read(probe):
    case = probe.Turn("denied", "", video=4)
    snap = dict(status="FAILED", answer=None, totalModelCalls=0, errorCode="FORBIDDEN")
    row = dict(snapshot=snap, evidence=[], tools=[], events=[])
    observer = SimpleNamespace(calls=[], reads=[], grants={(4, False)})
    assert probe.grade(case, row, observer, None, [], None)["passed"]
    observer.grants.clear()
    assert not probe.grade(case, row, observer, None, [], None)["passed"]
    observer.grants.add((4, False))
    observer.reads.append(({}, {}))
    assert not probe.grade(case, row, observer, None, [], None)["passed"]


async def test_site_fence_requires_current_actor_grant_and_rejects_writes(probe, monkeypatch):
    sent = []

    async def send(_, request):
        sent.append(request.url.path)
        return httpx.Response(200, json={"videoIds": ["1"]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    site = "http://127.0.0.1:4567/api"
    owner = {"Authorization": "Bearer token-43"}
    peer = {"Authorization": "Bearer token-88"}
    logins = {43: owner, 88: peer}
    with pytest.raises(ValueError):
        probe.SiteReads("https://example.org/api", logins, {})
    gate = probe.SiteReads(site, logins, {1: (43,), 2: (88,)})
    gate.reset(43)
    url = site + "/internal/agent/"
    async with httpx.AsyncClient(transport=gate, headers=owner) as client:
        with pytest.raises(httpx.RequestError):
            await client.get(url + "danmaku-analysis?videoId=1")
        with pytest.raises(httpx.RequestError):
            await client.get(url + "my-videos", headers=peer)
        with pytest.raises(httpx.RequestError):
            await client.get(url.replace("4567", "4568") + "my-videos")
        with pytest.raises(httpx.RequestError):
            await client.post(url + "creator-publications", json={})
        with pytest.raises(httpx.RequestError):
            await client.post(
                probe.MODEL + "/chat/completions",
                headers={"Authorization": "Bearer offline"},
                json={"text": "token-43"},
            )
        assert not sent and gate.publish == 1
        await client.post(url + "authorize", json={"videoIds": [1]})
        assert gate.grants == {(1, True)}
        gate.reset(43)
        with pytest.raises(httpx.RequestError):
            await client.get(url + "danmaku-analysis?videoId=1")
        assert sent == ["/api/internal/agent/authorize"]


def test_must_not_overwrite_reports(probe, tmp_path):
    path = tmp_path / "report.json"
    path.write_text("original", encoding="utf8")
    flags = [
        part for key in ("jdk-home", "mysql-home", "redis-server") for part in ("--" + key, str(tmp_path))
    ]
    with pytest.raises(SystemExit):
        probe.main([*flags, "--output", str(path)])
    assert path.read_text(encoding="utf8") == "original"
