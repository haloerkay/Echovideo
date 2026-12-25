import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from echoagent import interaction, query
from echoagent.business import SHANGHAI, Business
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal, Task
from echoagent.service import Service


@pytest.fixture
async def svc():
    service = Service(Settings())
    await service.start()
    try:
        yield service
    finally:
        await service.close()


async def turn(svc, p, message, **fields):
    snap = await svc.create(p, dict(message=message, **fields), None)
    rid = snap["runId"]
    await svc.inflight[rid]
    return await svc.record(p, rid)


def _raw(day="2026-12-23", **changes):
    return dict(
        {
            "videoId": "1001",
            "date": day,
            "metric": "bullet_count",
            "value": "0",
            "source": "mysql:bullet:retained-persisted-v1",
            "metricVersion": "bullet-retained-created-v1",
            "dataAsOf": "2026-12-24T06:00:00Z",
            "timezone": "Asia/Shanghai",
            "complete": True,
            "demo": False,
        },
        **changes,
    )


async def test_bridge_long_encodings_and_revocation(svc):
    calls = []

    def handle(request):
        assert request.headers["Authorization"] == "Bearer test-token"
        assert request.url.path.startswith("/internal/agent/")
        path = request.url.path.split("/")[-1]
        calls.append(path)
        if path == "principal":
            return httpx.Response(200, json={"tenantId": "site", "userId": "33"})
        if path == "metrics":
            assert dict(request.url.params) == {
                "videoId": "1001",
                "date": "2026-12-23",
                "metric": "bullet_count",
            }
            return httpx.Response(200, json=_raw())
        if path == "authorize":
            assert json.loads(request.content) == {"videoIds": [1001]}
            return httpx.Response(200, json={"videoIds": ["1001"] if calls.count(path) == 1 else []})
        raise AssertionError(path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        svc.bridge = Business("http://bridge.invalid/", client)
        p = await svc.bridge.principal("test-token")
        assert p.user == "33" and "test-token" not in repr(p)
        task = Task("r1", "s", p, "视频1001昨天有多少条弹幕？", {}, date(2026, 12, 24))
        out = await query.execute(svc, task)
        receipt = out.evidence[0]
        assert receipt["data"]["value"] == 0 and receipt["data"]["videoId"] == 1001
        previous = dict(
            out.meta,
            runId="r1",
            status="SUCCEEDED",
            answer={"evidenceIds": [receipt["id"]]},
            evidence=[
                dict(receipt, runId="r1", owner={"tenantId": "site", "userId": "33", "videoIds": [1001]})
            ],
        )
        with pytest.raises(AgentError, match="FORBIDDEN"):
            await query.execute(
                svc, replace(task, run_id="r2", previous=previous, message="刚才的结果是什么？")
            )
        assert calls == ["principal", "authorize", "metrics", "authorize"]


@pytest.mark.parametrize(
    "change",
    [
        {"videoId": "1002"},
        {"date": "2026-12-22"},
        {"timezone": "UTC"},
        {"value": -1},
        {"value": True},
        {"complete": False},
        {"demo": True},
        {"metricVersion": "changed"},
        {"source": "other"},
        {"dataAsOf": None},
    ],
)
def test_metric_failure_cannot_become_zero(change):
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        query._verified(_raw(**change), "1001", "2026-12-23", False)


async def test_transport_bounds_and_error_translation():
    def handle(req):
        if req.url.path.endswith("timeout"):
            raise httpx.ReadTimeout("transport failed")
        if req.url.path.endswith("duplicate"):
            return httpx.Response(200, content=b'{"videoIds":[],"videoIds":[1001]}')
        if req.url.path.endswith("large"):
            return httpx.Response(200, json={"data": "x" * 65536})
        if req.url.path.endswith("redirect"):
            return httpx.Response(302, headers={"Location": "http://elsewhere.invalid/"})
        if req.url.path.endswith("creator-publications"):
            return httpx.Response(422, json={"code": "INVALID_DRAFT"})
        return httpx.Response(200, json={"videoIds": [1001, 1002]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=True) as client:
        bridge = Business("http://bridge.invalid/internal/agent", client)
        p = Principal("site", "33", "test")
        with pytest.raises(AgentError, match="BUSINESS_TIMEOUT"):
            await bridge.request(p, "/timeout")
        for path in ["/duplicate", "/large", "/redirect"]:
            with pytest.raises(AgentError, match="BUSINESS_UNAVAILABLE"):
                await bridge.request(p, path)
        with pytest.raises(AgentError, match="BUSINESS_UNAVAILABLE"):
            await bridge.require(p, "1001")
        with pytest.raises(AgentError, match="INVALID_DRAFT") as error:
            await bridge.publish(p, {})
        assert error.value.status == 400


async def test_followups_reuse_observation_but_reissue_receipt(svc):
    p = await svc.bridge.principal("demo-alice")
    first = await turn(svc, p, "这个视频昨天有多少条弹幕？", context={"videoId": "1001"})
    sid = first["snapshot"]["sessionId"]
    original = first["evidence"][0]
    for msg in ["刚才查的是哪条视频，一共多少条？", "只复述上轮查询结果"]:
        next_row = await turn(svc, p, msg, sessionId=sid)
        receipt = next_row["evidence"][0]
        assert receipt["id"] != original["id"] and receipt["data"] == original["data"]
        assert next_row["meta"]["sourceEvidenceId"] == original["id"]
        assert next_row["tools"] == []
        original = receipt
    changed = await turn(svc, p, "那前天呢？", sessionId=sid)
    assert changed["tools"] == ["query_video_metrics"]
    result = changed["evidence"][0]["data"]
    assert result["value"] == original["data"]["value"] == 128
    assert date.fromisoformat(result["date"]) + timedelta(days=1) == date.fromisoformat(
        original["data"]["date"]
    )
    today = await turn(svc, p, "那今天呢？", sessionId=sid)
    assert today["snapshot"]["status"] == "NEEDS_INPUT" and not today["evidence"]
    corrected = await turn(svc, p, "昨天", sessionId=sid, replyToRunId=today["snapshot"]["runId"])
    assert corrected["evidence"][0]["data"]["date"] == original["data"]["date"]


async def test_missing_target_clarification_and_context_scope(svc):
    p = await svc.bridge.principal("demo")
    pending = await turn(svc, p, "昨天有多少弹幕？")
    snap = pending["snapshot"]
    assert snap["status"] == "NEEDS_INPUT"
    row = await turn(svc, p, "1001", sessionId=snap["sessionId"], replyToRunId=snap["runId"])
    assert row["evidence"][0]["data"]["videoId"] == 1001
    mismatch = await turn(
        svc, p, "刚才的结果是什么？", sessionId=snap["sessionId"], context={"videoId": "1002"}
    )
    assert mismatch["snapshot"]["status"] == "NEEDS_INPUT" and not mismatch["evidence"]
    forbidden = await turn(svc, p, "视频2001昨天有多少条弹幕？")
    assert forbidden["snapshot"]["errorCode"] == "FORBIDDEN"
    assert not forbidden["evidence"] and not forbidden["tools"]
    faq = await turn(svc, p, "你能做什么？")
    assert faq["snapshot"]["faqId"] == "demo-capabilities" and not faq["tools"]


async def test_seven_day_range_frozen_at_admission(svc):
    p = await svc.bridge.principal("demo")
    anchor = datetime(2026, 12, 23, 16, 0, 5, 200, tzinfo=UTC)
    task = Task(
        "r",
        "s",
        p,
        "这个视频有多少弹幕？",
        {"videoId": "1001"},
        anchor.astimezone(SHANGHAI).date(),
        requested_at=anchor,
    )
    result = await query.execute(svc, task)
    window = result.evidence[0]["analysis"]["query"]
    assert window == {"videoId": 1001, "start": "2026-12-17T00:00:05", "end": "2026-12-24T00:00:05"}
    for msg in ["昨天和前天的弹幕数", "2026-11-23弹幕数", "上周弹幕数", "2026-02-30弹幕数"]:
        assert (await query.execute(svc, replace(task, message=msg))).clarification


async def test_video_search_history_scope_and_limits(svc):
    p = await svc.bridge.principal("demo")
    b = svc.bridge
    assert await b.allowed(p, "2001", readable=True) and not await b.allowed(p, "2001")
    page = await b.search(p, query=" 小鸭 ", limit=1)
    assert page["hasMore"] and page["nextOffset"] == 1
    later = await b.search(p, before=page["items"][0]["videoId"])
    assert [item["videoId"] for item in later["items"]] == ["1001"]
    assert not (await b.search(p, before="2001"))["items"]
    for opts in [
        {"offset": 1001},
        {"limit": 21},
        {"query": "🌞" * 61},
        {"before": "01"},
        {"before": "1001", "offset": 1},
    ]:
        with pytest.raises(AgentError, match="INVALID_REQUEST"):
            await b.search(p, **opts)
    with pytest.raises(AgentError, match="UNAUTHORIZED"):
        await b.principal("invalid-demo")


async def test_feedback_draft_sources_and_concurrent_confirm(svc, monkeypatch):
    p = await svc.bridge.principal("demo")
    row = await turn(svc, p, "根据观众反馈为视频1001写评论草稿")
    rid = row["snapshot"]["runId"]
    existing = await svc.store.get(p.owner, "creator_drafts", rid)
    assert existing["state"] == "DRAFT" and existing["receipt"] is None
    assert existing["basis"]["feedbackEvidenceId"] == row["evidence"][1]["id"]
    selected = [dict(existing["items"][1], text="谢谢大家的建议！"), existing["items"][0]]
    calls = []

    async def publish(principal, batch):
        assert (await svc.store.get(principal.owner, "creator_drafts", rid))["state"] == "PUBLISHING"
        await asyncio.sleep(0)
        calls.append(batch)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    results = await asyncio.gather(*(interaction.confirm(svc, p, rid, selected) for _ in range(3)))
    assert len(calls) == 1 and all(result["state"] == "PUBLISHED" for result in results)
    assert len(results[0]["basis"]["itemTopics"]) == 2
    with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
        await interaction.confirm(svc, p, rid, selected[::-1])
    with pytest.raises(AgentError, match="RUN_NOT_FOUND"):
        await interaction.confirm(svc, await svc.bridge.principal("other"), rid, selected)
    assert len(calls) == 1


async def test_lost_response_freezes_payload_for_explicit_retry(svc, monkeypatch):
    p = await svc.bridge.principal("demo")
    row = await turn(svc, p, "给视频1001的第10秒到20秒生成弹幕草稿")
    rid = row["snapshot"]["runId"]
    ref = (p.owner, "creator_drafts", rid)
    items = (await svc.store.get(*ref))["items"]
    assert all(10_000 <= item["playbackMs"] < 20_000 for item in items)
    with pytest.raises(AgentError, match="INVALID_DRAFT"):
        await interaction.confirm(svc, p, rid, [dict(items[0], playbackMs=20_000)])
    calls = []

    async def publish(principal, batch):
        calls.append(batch)
        if len(calls) == 1:
            raise AgentError("BUSINESS_TIMEOUT", 503)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    with pytest.raises(AgentError, match="BUSINESS_TIMEOUT"):
        await interaction.confirm(svc, p, rid, items)
    assert (await svc.store.get(*ref))["state"] == "PUBLISHING"
    with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
        await interaction.confirm(svc, p, rid, [dict(items[0], text="修改后")])
    published = await interaction.confirm(svc, p, rid, items)
    assert published["state"] == "PUBLISHED" and len(calls) == 2 and calls[0] == calls[1]


def test_validation_matches_java_lengths_and_topic_binding():
    facts = {"videoId": 1001, "startMs": 0, "endMs": 12}
    tool = "prepare_creator_interactions"
    ok = {"text": "🌞" * 40, "playback_ms": 11}
    preview = interaction.prepare(tool, "DANMAKU", [ok], facts)
    assert preview["items"][0]["id"].isdecimal()
    for bad in [
        dict(ok, id="123"),
        dict(ok, text="🌞" * 41),
        dict(ok, playback_ms=12),
        dict(ok, text=" a"),
        dict(ok, text="b\tc"),
        dict(ok, feedback_topic_id="unverified"),
    ]:
        with pytest.raises(AgentError, match="INVALID_DRAFT"):
            interaction.prepare(tool, "DANMAKU", [bad], facts)
    with pytest.raises(AgentError, match="INVALID_DRAFT"):
        interaction.prepare(tool, "COMMENT", [{"text": "a b"}, {"text": "AB"}], facts)


async def test_real_publication_opt_in_and_explicit_rejection(monkeypatch):
    from echoagent import video
    from echoagent.video.materials import policy

    submissions = []
    version = "b" * 64

    def handle(req):
        assert req.headers["Authorization"] == "Bearer example-private-token"
        if req.url.path.endswith("/principal"):
            return httpx.Response(200, json={"tenantId": "site", "userId": "42"})
        if req.url.path.endswith(("/authorize", "/authorize-readable")):
            return httpx.Response(200, json={"videoIds": ["1001"]})
        if req.url.path.endswith("/video-source"):
            return httpx.Response(
                200, json={"videoId": "1001", "durationMs": "30000", "sourceVersion": version}
            )
        assert req.method == "POST" and req.url.path.endswith("/creator-publications")
        submissions.append(json.loads(req.content))
        if len(submissions) == 1:
            return httpx.Response(400, json={"code": "INVALID_DRAFT"})
        return httpx.Response(200, json={"published": True})

    async def analyze(*args, **kwargs):
        return {
            "kind": "video-content-v1",
            "model": "test",
            "sampling": policy(),
            "sampledAtMs": [0, 15000],
            "transcript": "",
            "transcriptPrecision": "CLIP",
            "transcriptSegments": [],
            "coverage": "SAMPLED_FRAMES",
            "analyzedAt": datetime.now(UTC).isoformat(),
            "videoId": 1001,
            "startMs": 0,
            "endMs": 30000,
            "moments": [],
            "summary": "晨间散步。",
            "sourceVersion": version,
        }

    monkeypatch.setattr(video, "analyze", analyze)
    svc = Service(Settings(bridge_url="http://bridge.invalid"), transport=httpx.MockTransport(handle))
    await svc.start()
    try:
        p = await svc.bridge.principal("example-private-token")
        row = await turn(svc, p, "给视频1001写评论草稿")
        rid = row["snapshot"]["runId"]
        ref = (p.owner, "creator_drafts", rid)
        draft = await svc.store.get(*ref)
        assert p.token not in json.dumps(row) and p.token not in json.dumps(draft)
        items = draft["items"][:1]
        with pytest.raises(AgentError, match="PUBLICATION_UNAVAILABLE"):
            await interaction.confirm(svc, p, rid, items)
        assert not submissions and (await svc.store.get(*ref))["state"] == "DRAFT"
        svc.allow_publish = True
        with pytest.raises(AgentError, match="INVALID_DRAFT"):
            await interaction.confirm(svc, p, rid, items)
        assert (await svc.store.get(*ref))["state"] == "DRAFT"
        edited = [dict(items[0], text="第三个镜头你喜欢吗？")]
        await interaction.confirm(svc, p, rid, edited)
        assert submissions[-1] == {"kind": "COMMENT", "videoId": "1001", "items": edited}
        final = await svc.store.get(*ref)
        assert final["original"] == draft["items"] and final["receipt"] == {"published": True, "demo": False}
    finally:
        await svc.close()


def test_access_http_contracts():
    from fastapi.testclient import TestClient

    from echoagent.app import build_app

    with TestClient(build_app(Settings()), headers={"Authorization": "Bearer other"}) as web:
        root = "/api/agent"
        assert web.get(root + "/capabilities?videoId=1001").json() == {
            "chat": True,
            "creatorTools": False,
            "videoContext": True,
        }
        assert web.get(root + "/videos/1001/access").status_code == 403
        assert web.get(root + "/videos/2001/access").json() == {"videoId": "2001", "allowed": True}
        assert web.get(root + "/videos/mine?query=晨间").json()["items"][0]["videoId"] == "2001"
        assert web.get(root + "/videos/mine/history?beforeVideoId=2001").json()["items"] == []
        assert web.get(root + "/videos/mine?limit=99").status_code == 400


async def test_retry_denied_is_not_a_reconciliation(svc, monkeypatch):
    p = await svc.bridge.principal("demo")
    row = await turn(svc, p, "给视频1001生成评论草稿")
    rid = row["snapshot"]["runId"]
    ref = (p.owner, "creator_drafts", rid)
    items = (await svc.store.get(*ref))["items"]
    attempts = iter([AgentError("BUSINESS_TIMEOUT", 503), AgentError("FORBIDDEN", 403)])

    async def publish(*args):
        raise next(attempts)

    monkeypatch.setattr(svc.bridge, "publish", publish)
    for code in ("BUSINESS_TIMEOUT", "FORBIDDEN"):
        with pytest.raises(AgentError, match=code):
            await interaction.confirm(svc, p, rid, items)
    locked = await svc.store.get(*ref)
    assert locked["state"] == "PUBLISHING" and locked["items"] == items
    with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
        await svc.ledger.delete_session(p.owner, row["snapshot"]["sessionId"])
