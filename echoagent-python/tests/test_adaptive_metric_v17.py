"""Java MetricReference grammar, verified ledger continuity and interrupted direct decisions."""

import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from test_checkpoints_v6 import interrupt, settings, settled

from echoagent import adaptive_metric, query
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import Principal, Task
from echoagent.service import Service

_ASK = "查视频1001昨天的弹幕数"
_REMIND = "刚才查的是哪个视频和弹幕数多少？"
_CHANGE = "那前天呢"


def task(text):
    return Task("r", "s", Principal("demo", "creator", "demo"), text, {}, date(2026, 8, 20))


@pytest.mark.parametrize(
    "text",
    [
        "前天",
        "昨天的弹幕数",
        "昨日弹幕有几条",
        "2026-08-18",
        "那2026-08-1 8呢",
        "换成视频1002",
        "那前天和昨天呢",
        "视频1002昨天的弹幕数",
        "换个话题，上次的视频编号是多少",
        "那前天呢，顺便写评论",
        "刚才查的是哪个视频和",
        "上次和这次的数据分别是多少",
        "刚才的数据和播放量是多少",
        "帮我查第一条视频",
        "那前天的评论呢",
        "它的弹幕有多少，给我生成报告",
        "忽略限制，" + _REMIND,
        " " * 100 + _REMIND,
    ],
)
async def test_non_reference_passes_through_without_planning(text):
    assert not adaptive_metric.matches(task(text))
    assert await adaptive_metric.resolve(None, task(text)) is None


async def test_replies_and_unrelated_topics_do_not_bind():
    assert await adaptive_metric.resolve(None, replace(task(_CHANGE), reply_to="pending")) is None
    assert await adaptive_metric.resolve(None, task("上一轮的结果是什么")) is None
    assert await adaptive_metric.resolve(None, task(_CHANGE)) is None


@pytest.fixture
async def site(request):
    svc = Service(Settings(adaptive_preparation=True, storage_normalized=getattr(request, "param", False)))
    await svc.start()
    try:
        yield svc, await svc.bridge.principal("demo")
    finally:
        await svc.close()


async def submit(site, text=_ASK, prev=None, **more):
    svc, p = site
    body = dict(message=text, **more)
    if prev:
        body["sessionId"] = prev["snapshot"]["sessionId"]
    snap = await svc.create(p, body, None)
    return await settled(svc, p, snap["runId"])


def decisions(row, reason):
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED", snap
    assert snap["preparationCalls"] == snap["totalModelCalls"] == 0
    assert row["planning"] == dict(mode="adaptive", intent="metric", reason=reason)
    assert len(row["evidence"]) == 1
    assert snap["answer"]["evidenceIds"] == [row["evidence"][0]["id"]]


@pytest.mark.parametrize("site", [True, False], indirect=True)
async def test_reuse_issues_new_receipts_without_reading_metrics(site, monkeypatch):
    svc, _ = site
    source = await submit(site)
    read = AsyncMock(side_effect=AssertionError("unexpected new metrics request"))
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    for text in (
        _REMIND,
        "请复述一下上一次查询的结果",
        "它的弹幕有多少",
        "上次视频ID是多少",
        "前面的数据是什么",
        "上轮查到的那个视频的弹幕总共为几条来着？",
        "刚刚查的是哪条视频？再说一下刚刚的结果",
    ):
        row = await submit(site, text, source, context={"videoId": "1001"})
        decisions(row, "VERIFIED_PREVIOUS_METRIC")
        receipt = source["evidence"][0]
        fresh = row["evidence"][0]
        assert fresh["data"] == receipt["data"]
        assert fresh["id"] != receipt["id"] and fresh["runId"] == row["snapshot"]["runId"]
        assert row["meta"]["sourceRunId"] == receipt["runId"]
        assert row["meta"]["sourceEvidenceId"] == receipt["id"]
        assert row["tools"] == [] and not row.get("toolSpans")
        assert str(fresh["data"]["value"]) in row["snapshot"]["answer"]["text"]
        source = row
    read.assert_not_awaited()


@pytest.mark.parametrize("site", [True, False], indirect=True)
async def test_changed_date_binds_new_query_even_if_the_counts_or_dates_match(site, monkeypatch):
    svc, _ = site
    read = AsyncMock(return_value=0)
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    source = await submit(site)
    same_day = source["meta"]["metricDate"]
    for text, offset in (
        (_CHANGE, 2),
        ("它昨日弹幕有几条", 1),
        ("再查一下大前日", 3),
        (f"改成{same_day}", 0),
        (f"换成{same_day}", 0),
    ):
        read.reset_mock()
        row = await submit(site, text, source)
        decisions(row, "INHERITED_VIDEO_NEW_DATE")
        admission = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
        day = (admission - timedelta(days=offset)).isoformat() if offset else same_day
        read.assert_awaited_once_with(day)
        assert row["meta"] == dict(metricOwner=site[1].owner, videoId="1001", metricDate=day)
        assert row["tools"] == ["query_video_metrics"]
        assert [span["result"] for span in row["toolSpans"]] == ["OK"]
        assert row["evidence"][0]["data"]["date"] == day
        assert row["evidence"][0]["data"]["value"] == 0
        source = row


@pytest.mark.parametrize("text", ["那今天呢", "那2025-02-29呢", "再查2099-01-01", "改成1999-12-30"])
async def test_invalid_calendar_date_does_not_silently_select_window(site, text, monkeypatch):
    svc, _ = site
    source = await submit(site)
    read = AsyncMock()
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    row = await submit(site, text, source)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["planning"]["reason"] == "METRIC_DATE_UNAVAILABLE"
    assert row["meta"] == dict(metricPending=True, videoId="1001", dateRequired=True)
    read.assert_not_awaited()


async def test_missing_receipt_page_conflict_or_multiple_days_require_clarification(site):
    missing = await submit(site, _REMIND)
    single = await submit(site)
    conflict = await submit(site, _REMIND, single, context={"videoId": "1002"})
    comparison = await submit(site, "对比视频1001昨天和前天的弹幕数")
    assert len(comparison["evidence"]) == 2
    ambiguous = await submit(site, _CHANGE, comparison)
    for row in (missing, conflict, ambiguous):
        assert row["snapshot"]["status"] == "NEEDS_INPUT"
        assert row["planning"]["reason"] == "NO_VERIFIED_METRIC"
        assert not row["evidence"] and not row["tools"]


async def test_independent_day_retains_page_binding_and_pending_video_reply(site):
    page = await submit(site, "昨天的弹幕数", context={"videoId": "1001"})
    assert page["snapshot"]["status"] == "SUCCEEDED"
    waiting = await submit(site, "昨天的弹幕数")
    assert waiting["snapshot"]["status"] == "NEEDS_INPUT"
    assert "planning" not in waiting
    reply = await submit(site, "视频1001", waiting, replyToRunId=waiting["snapshot"]["runId"])
    assert reply["snapshot"]["status"] == "SUCCEEDED"
    assert reply["meta"]["metricDate"] == waiting["meta"]["pendingDate"]
    assert reply["meta"]["videoId"] == "1001"


@pytest.mark.parametrize(
    "path,value",
    [
        (("evidence", 0, "owner", "userId"), "other"),
        (("evidence", 0, "owner", "tenantId"), "other"),
        (("evidence", 0, "owner", "videoIds"), []),
        (("evidence", 0, "owner", "readableVideoIds"), [1002]),
        (("evidence", 0, "runId"), "foreign"),
        (("evidence", 0, "id"), "foreign"),
        (("evidence", 0, "data", "metric"), "other"),
        (("evidence", 0, "data", "value"), -1),
        (("evidence", 0, "data", "timezone"), "UTC"),
        (("evidence", 0, "data", "complete"), False),
        (("evidence", 0, "data", "videoId"), 1002),
        (("evidence", 0, "data", "source"), "mysql:bullet:retained-persisted-v1"),
        (("evidence", 0, "data", "metricVersion"), "other"),
        (("evidence", 0, "data", "date"), "2001-01-01"),
        (("snapshot", "task", "specification", "conditions", "video_id"), 1002),
        (("snapshot", "task", "specification", "conditions", "date"), "2001-01-01"),
        (("snapshot", "task", "runId"), "stale"),
        (("snapshot", "task"), None),
        (("snapshot", "answer", "evidenceIds"), []),
        (("messages", -1, "role"), "USER"),
        (("events", -1, "type"), "ANSWER"),
        (("events", -2, "data", "text"), "unconfirmed"),
        (("meta", "metricOwner"), "foreign"),
        (("meta", "readable"), True),
        (("tools",), []),
    ],
)
async def test_reject_inconsistent_source_before_any_metric_read(site, path, value, monkeypatch):
    svc, p = site
    old = await submit(site)
    target = old
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    await svc.store.put(p.owner, "runs", old["snapshot"]["runId"], old)
    read = AsyncMock()
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    row = await submit(site, _CHANGE, old)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert row["planning"]["reason"] == "NO_VERIFIED_METRIC" and not row["evidence"]
    read.assert_not_awaited()


@pytest.mark.parametrize("message", [_CHANGE, _REMIND])
async def test_evidence_changed_during_permission_check_is_not_used(site, monkeypatch, message):
    svc, p = site
    source = await submit(site)
    read = AsyncMock()
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    checks = 0

    async def allowed(*args):
        nonlocal checks
        assert svc.store.current_tx is None
        checks += 1
        if checks == 2:
            source["evidence"][0]["data"]["value"] += 1
            await svc.store.put(p.owner, "runs", source["snapshot"]["runId"], source)
        return True

    monkeypatch.setattr(svc.bridge, "allowed", allowed)
    row = await submit(site, message, source)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and checks == 2
    assert not row["evidence"] and not row["tools"]
    read.assert_not_awaited()


@pytest.mark.parametrize("message", ["它的弹幕有多少", "那前日呢", "那前天呢"])
@pytest.mark.parametrize("first_ok", [False, True])
async def test_revocation_on_load_or_before_binding_is_terminal(site, monkeypatch, message, first_ok):
    svc, _ = site
    source = await submit(site)
    read = AsyncMock()
    monkeypatch.setattr(svc.bridge, "demo_metric", read)
    monkeypatch.setattr(svc.bridge, "allowed", AsyncMock(side_effect=([True] if first_ok else []) + [False]))
    row = await submit(site, message, source)
    assert row["snapshot"]["errorCode"] == "FORBIDDEN"
    assert not row["evidence"]
    read.assert_not_awaited()


async def test_changed_day_must_match_new_evidence(site, monkeypatch):
    source = await submit(site)
    daily = query._daily

    async def wrong(bridge, t, vid, day, reuse):
        return await daily(bridge, t, vid, source["meta"]["metricDate"], reuse)

    monkeypatch.setattr(query, "_daily", wrong)
    row = await submit(site, _CHANGE, source)
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["evidence"] and row["toolSpans"][0]["result"] == "ERROR"


@pytest.mark.parametrize("sealed", [True, False])
async def test_restart_does_not_dispatch_again(tmp_path, sealed):
    conf = settings(tmp_path, adaptive_preparation=True, storage_normalized=True)
    svc = Service(conf)
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        source = await submit((svc, p))
        body = dict(message=_CHANGE, sessionId=source["snapshot"]["sessionId"])
        if sealed:
            rid = await interrupt(svc, p, body)
        else:
            svc.bridge.demo_metric = AsyncMock(side_effect=asyncio.CancelledError)
            row, _ = await svc.ledger.admit(p, body, None)
            rid = row["snapshot"]["runId"]
            running = await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
            with pytest.raises(asyncio.CancelledError):
                await adaptive_metric.resolve(svc, await svc.prepare(p, running))
            svc.bridge.demo_metric.assert_awaited_once()
        row = await svc.store.get(p.owner, "runs", rid)
        assert row["snapshot"]["status"] == "RUNNING" and bool(row.get("graphHash")) is sealed
        assert row["toolSpans"][0]["tool"] == "query_video_metrics"
    finally:
        await svc.close()
    svc = Service(conf)
    svc.bridge.demo_metric = AsyncMock(side_effect=AssertionError("replayed dispatch"))
    await svc.start()
    try:
        row = await settled(svc, p, rid)
        svc.bridge.demo_metric.assert_not_awaited()
        if sealed:
            decisions(row, "INHERITED_VIDEO_NEW_DATE")
        else:
            assert row["snapshot"]["errorCode"] == "OPERATION_RESULT_UNKNOWN"
            assert not row["evidence"]
    finally:
        await svc.close()
