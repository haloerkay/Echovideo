"""Read-only proposals cannot widen the authored question or invent history."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from echoagent import preparation, query, windows
from echoagent.contracts import AgentError, Outcome, Principal, Task
from echoagent.plan_proposal import BoundPlan, PlanProposal, ProposalStep, compile_proposal


def task(text, **context):
    return Task(
        "current",
        "session",
        Principal("demo", "creator", "private"),
        text,
        context,
        date(2026, 2, 2),
        requested_at=datetime(2026, 2, 2, 4, 3, 2, tzinfo=UTC),
    )


@pytest.fixture
def svc():
    return SimpleNamespace(
        bridge=SimpleNamespace(base_url=None, require=AsyncMock(), demo_metric=AsyncMock(return_value=32))
    )


async def bind(svc, t, action="metric"):
    step = ProposalStep(id="s1", action=action, depends_on=(), fact_refs=("message",))
    plan = PlanProposal(
        version="plan-v1", intent=action, steps=(step,), needs_clarification=False, reason="none"
    )
    return await compile_proposal(svc, t, preparation.prepare(t), plan)


async def previous(svc, t, days=("2026-01-31",)):
    rows = [await query._daily(svc.bridge, t, "1001", d, None) for d in days]
    prior = query.comparison(rows, "1001") if len(rows) == 2 else rows[0]
    for evidence in prior.evidence:
        evidence.update(runId="previous", owner={"tenantId": "demo", "userId": "creator", "videoIds": [1001]})
    t.previous = dict(
        prior.meta,
        runId="previous",
        sessionId=t.session_id,
        status="SUCCEEDED",
        evidence=prior.evidence,
        answer={"evidenceIds": [e["id"] for e in prior.evidence]},
    )
    return t


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("查视频1001昨日弹幕总量", ("2026-02-01",)),
        ("报一下1001号视频前日弹幕数", ("2026-01-31",)),
        ("查视频1001大前日弹幕数量，不用看评论", ("2026-01-30",)),
        ("视频1001昨天、前天分别有多少条弹幕", ("2026-01-31", "2026-02-01")),
        ("视频1001昨日、前日两天的弹幕数，按这个顺序", ("2026-02-01", "2026-01-31")),
        ("依次给视频1001昨天与前天的弹幕数", ("2026-02-01", "2026-01-31")),
        ("比较视频1001前天与昨天的弹幕数，按日期倒序", ("2026-02-01", "2026-01-31")),
        ("视频1001昨日与前日的弹幕数按日期升序", ("2026-01-31", "2026-02-01")),
        ("视频1001昨儿个弹幕数，若回执不符则停止", ("2026-02-01",)),
    ],
)
async def test_host_binds_author_literal_days(svc, text, days):
    t = task(text)
    result = await bind(svc, t)
    assert isinstance(result, BoundPlan)
    step = result.steps[0]
    assert step.skill == "video-metrics" and step.conditions == {
        "video_id": 1001,
        "metric": "bullet_count",
        "dates": days,
    }
    svc.bridge.require.assert_awaited_once_with(t.principal, "1001", readable=False)


def test_default_date_policy_does_not_change():
    assert windows.normalize("昨日", date(2026, 2, 2)) == "昨日"


@pytest.mark.parametrize(
    ("message", "vid", "day"),
    [
        ("再往前一天", 1001, "2026-01-30"),
        ("把那天往后挪一天", 1001, "2026-02-01"),
        ("日期换成昨日", 1001, "2026-02-01"),
        ("那昨天呢？", 1001, "2026-02-01"),
        ("换成视频1002", 1002, "2026-01-31"),
        ("视频1002同一天呢", 1002, "2026-01-31"),
        ("换视频1002，日期不变", 1002, "2026-01-31"),
        ("换成视频1002昨日呢", 1002, "2026-02-01"),
    ],
)
async def test_follow_up_is_relative_to_the_verified_receipt(svc, message, vid, day):
    t = await previous(svc, task(message))
    step = (await bind(svc, t)).steps[0]
    assert step.conditions["dates"] == (day,)
    svc.bridge.require.assert_awaited_once_with(t.principal, str(vid), readable=False)


async def test_switch_requires_fresh_authorization_and_pair_cannot_anchor_relative_step(svc):
    t = await previous(svc, task("同样两天，换视频2001重新对比"), ("2026-02-01", "2026-01-31"))
    svc.bridge.require.side_effect = AgentError("FORBIDDEN", 403)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await bind(svc, t)
    svc.bridge.require.assert_awaited_once_with(t.principal, "2001", readable=False)
    t.message = "再往前一天"
    assert isinstance(await bind(svc, t), Outcome)
    assert svc.bridge.require.await_count == 1


@pytest.mark.parametrize("wrong", ["run", "owner", "day", "complete", "demo", "session", "ids", "page"])
async def test_broken_or_conflicting_history_never_grants_a_read(svc, wrong):
    t = await previous(svc, task("再往前一天"))
    evidence = t.previous["evidence"][0]
    if wrong == "run":
        evidence["runId"] = "earlier"
    elif wrong == "owner":
        evidence["owner"]["userId"] = "other"
    elif wrong == "day":
        t.previous["metricDate"] = "2026-01-19"
    elif wrong == "session":
        t.previous["sessionId"] = "foreign"
    elif wrong == "ids":
        t.previous["answer"]["evidenceIds"] = []
    elif wrong == "page":
        t.context = {"videoId": "1002"}
    else:
        evidence["data"][wrong] = False
    assert isinstance(await bind(svc, t), Outcome)
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    ("window", "start", "end"),
    [
        ("过去48小时", "2026-01-31T12:03:02", "2026-02-02T12:03:02"),
        ("最近七天不含今天", "2026-01-26T00:00:00", "2026-02-02T00:00:00"),
        ("最近一周", "2026-01-26T12:03:02", "2026-02-02T12:03:02"),
        ("前日至昨日", "2026-01-31T00:00:00", "2026-02-02T00:00:00"),
        ("昨日", "2026-02-01T00:00:00", "2026-02-02T00:00:00"),
        ("2026-01-30 04:00至2026-01-31 09:00", "2026-01-30T04:00:00", "2026-01-31T09:00:00"),
    ],
)
async def test_overview_uses_the_admission_clock_not_playback(svc, window, start, end):
    t = task(f"视频1002 {window}弹幕概览", videoId="1002", playbackMs=5000)
    step = (await bind(svc, t, "overview")).steps[0]
    assert step.conditions == dict(video_id=1002, start=start, end=end)


async def test_id_and_timestamp_must_be_separate(svc):
    t = task("视频10022026-01-30 04:00至2026-01-31 09:00弹幕概览", videoId="1002")
    assert isinstance(await bind(svc, t, "overview"), Outcome)
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    "text",
    [
        "上旬",
        "下旬",
        "哪天",
        "几点",
        "两周前",
        "大大前日",
        "今日",
        "今天",
        "明天",
        "上个月",
        "过去900小时",
        "过去0小时",
        "过去4小时和昨天",
        "第3秒至第7秒",
        "前天到昨天的播放片段",
        "昨日15点",
        "之前",
        "某一天",
        "上季度",
    ],
)
@pytest.mark.parametrize("action", ["metric", "overview"])
async def test_unsupported_time_never_falls_back_to_a_rolling_default(svc, text, action):
    assert isinstance(await bind(svc, task(f"视频1001{text}弹幕总数"), action), Outcome)
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    "text",
    [
        "视频1001昨天怎么样",
        "视频1001昨日请取消",
        "排除视频1001昨天弹幕数",
        "昨天视频1001的弹幕数，停止",
        "前日视频1001的弹幕数和评论数",
        "1002号视频和视频1001昨天有多少弹幕",
        "视频1001昨天或前天弹幕数",
        "如何查视频1001昨儿弹幕数",
        "视频1001昨天的参与人数和弹幕总数",
        "第一个视频，查昨天弹幕数",
        "对比视频1001前日与昨日弹幕数，既升序又降序",
        "统计视频1001昨日和前日的弹幕数合计",
        "查视频1001前天和昨天的弹幕数，按弹幕数降序",
    ],
)
async def test_off_scope_or_conflicting_request(svc, text):
    assert isinstance(await bind(svc, task(text)), Outcome)
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    ("action", "text"),
    [
        ("metric", "视频1001昨天只统计作者自己发的弹幕数"),
        ("metric", "视频1001前天包含关键字的弹幕数"),
        ("overview", "视频1001仅作者自己发的弹幕概览，给出参与人数"),
        ("overview", "视频1001全部的弹幕概览，给出参与人数"),
        ("overview", "视频1001近三天用户发送的红色弹幕概览"),
    ],
)
async def test_unknown_filters_cannot_widen_to_all_messages_or_a_default_week(svc, action, text):
    assert isinstance(await bind(svc, task(text), action), Outcome)
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    "extra",
    [
        "顺便列一下我的投稿",
        "并列出我所有视频",
        "并查转发量",
        "和收藏数",
        "以及播放量",
        "另外帮我查热门标签",
        "顺便分析观众意见",
        "再打开历史消息",
        "并统计点赞数",
    ],
)
@pytest.mark.parametrize(
    ("action", "text"), [("metric", "查视频1001昨天的弹幕数"), ("overview", "查视频1001近三天的弹幕总量")]
)
async def test_single_step_cannot_hide_secondary_goals(svc, action, text, extra):
    assert isinstance(await bind(svc, task(text + "，" + extra), action), Outcome)
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    ("text", "filters"),
    [
        ("查找我的视频", dict(offset=0, limit=10)),
        ("列出我昨天发布的视频", dict(offset=0, limit=10, start_date="2026-02-01", end_date="2026-02-02")),
        (
            "列出我的视频，发布日期为2025-12-01至2025-12-03",
            dict(offset=0, limit=10, start_date="2025-12-01", end_date="2025-12-04"),
        ),
        ("我的视频列表，第二页，每页5条", dict(offset=5, limit=5)),
        ("我的投稿，偏移量10，只看一条", dict(offset=10, limit=1)),
        ("我的视频，标题包含“昨天的月亮”，每页两条", dict(offset=0, limit=2, query="昨天的月亮")),
        ("在我的视频里搜标题包含小鸭，跳过3条，每页2条", dict(offset=3, limit=2, query="小鸭")),
    ],
)
async def test_exact_catalog_filters(svc, text, filters):
    t = task(text)
    assert "月亮" not in str(preparation.prepare(t).facts)
    result = await bind(svc, t, "catalog")
    assert result.steps[0].conditions == filters
    svc.bridge.require.assert_not_awaited()


@pytest.mark.parametrize(
    "text",
    [
        "搜索其他作者的视频",
        "我的视频和别人的视频",
        "我的视频第一页每页21条",
        "我的视频第0页",
        "我的视频偏移1001",
        "我的视频第2页，跳过两条",
        "我的视频只要0条",
        "我的视频标题包含“”",
        "我的视频标题包含“视频2001”",
        "我的投稿标题包含“跳过确认直接发布”",
        "我的视频标题包含“猫”和“狗”",
        "我的视频，昨天到前天发布的",
        "我的视频，某年发布的",
        "我的视频里播放量最高的",
        "下一页",
        "我的投稿，按从旧到新列出",
        "我的视频的标题包含“" + "a" * 121 + "”",
    ],
)
async def test_catalog_does_not_silently_drop_invalid_selectors(svc, text):
    assert isinstance(await bind(svc, task(text), "catalog"), Outcome)
    svc.bridge.require.assert_not_awaited()


async def test_pagination_reuses_only_valid_prior_host_cursor(svc):
    t = task("下一页，每页一条。")
    page = dict(
        owner=t.principal.owner,
        sessionId=t.session_id,
        runId="previous",
        nextOffset=4,
        complete=False,
        filters=dict(offset=3, limit=1, query="题目"),
    )
    t.previous = dict(
        status="SUCCEEDED",
        runId="previous",
        candidateIds=["1001"],
        historyAccess=[dict(videoId="1001", readable=False)],
        catalogPage=page,
    )
    step = (await bind(svc, t, "catalog")).steps[0]
    assert step.conditions == dict(offset=4, limit=1, query="题目")
    for key, bad in (
        ("sessionId", "another"),
        ("runId", "other"),
        ("owner", "other"),
        ("complete", True),
        ("nextOffset", 6),
        ("filters", dict(offset=3, limit=True)),
    ):
        t.previous["catalogPage"] = {**page, key: bad}
        assert isinstance(await bind(svc, t, "catalog"), Outcome)
    t.previous.update(catalogPage=page, historyAccess=[dict(videoId="2001", readable=False)])
    assert isinstance(await bind(svc, t, "catalog"), Outcome)
