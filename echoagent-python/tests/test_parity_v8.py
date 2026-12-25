"""Bind collection windows, page corrections and historical receipts to actual user scope."""

from datetime import datetime, timedelta

import pytest
from test_guard_planning_v7 import demo as demo
from test_windows_v5 import END, TODAY, task

from echoagent import query, windows
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.feedback.scope import parse
from echoagent.feedback.workflow import _range
from echoagent.native_plan import freeze


class Native:
    model = object()
    settings = Settings(model_first=True)


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("一月五号", "2026-01-05"),
        ("十二月三十一日", "2025-12-31"),
        ("1/3", "2026-01-03"),
        ("12-30", "2025-12-30"),
        ("这周二", "2026-01-06"),
        ("本周一", "2026-01-05"),
        ("本礼拜星期三", "2026-01-07"),
    ],
)
async def test_calendar_day_coincides_in_native_metric_and_feedback(text, day):
    t = task(f"查视频1001在{text}的弹幕数")
    plan = await freeze(Native(), t, "query")
    assert plan.kind == "metric" and plan.conditions["dates"] == [day]
    q = _range(t, t.message, "1001")
    assert q["start"] == day + "T00:00:00"
    assert datetime.fromisoformat(q["end"]) - datetime.fromisoformat(q["start"]) == timedelta(days=1)


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("1月3到6号", "2026-01-03", "2026-01-07"),
        ("一月三日到六日", "2026-01-03", "2026-01-07"),
        ("12月31到1月1", "2025-12-31", "2026-01-02"),
        ("十二月三十一日到一月一日", "2025-12-31", "2026-01-02"),
        ("12.31至1.3", "2025-12-31", "2026-01-04"),
        ("12/30~1/1", "2025-12-30", "2026-01-02"),
        ("12-30到01-02", "2025-12-30", "2026-01-03"),
    ],
)
async def test_compact_calendar_intervals_for_both_hosts(text, start, end):
    t = task(f"统计视频1001从{text}的弹幕数")
    plan = await freeze(Native(), t, "query")
    q = _range(t, t.message, "1001")
    assert plan.kind == "overview" and q["sources"] == ["DANMAKU"]
    for key, day in (("start", start), ("end", end)):
        assert plan.conditions[key] == q[key] == day + "T00:00:00"


@pytest.mark.parametrize(
    "text",
    [
        "一月八十日",
        "十三月一日",
        "一月三十二号",
        "这周五",
        "上礼拜一",
        "最近几天",
        "前一阵子",
        "上个月底",
        "本周末",
        "这周三和前天",
        "一月五号和昨天",
        "1月6日至4号",
        "12.31至1.2秒",
        "1/40",
        "32/1",
        "一月初",
        "这两天",
        "三天前",
        "前两天",
        "昨天上午",
        "去年十二月三十一日",
        "昨天8:30",
        "昨天8：30",
        "昨天8点20分",
        "昨天08:00至09:00",
        "视频发布后头两天",
        "本周3",
        "2012-01-01",
    ],
)
async def test_never_fallback_to_seven_days_or_whole_day(text):
    t = task(f"统计视频1001在{text}的弹幕数")
    assert await freeze(Native(), t, "query") is None
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        _range(t, t.message, "1001")


@pytest.mark.parametrize("phrase", ["十二月三十一日", "1月1日至3日", "1/2", "本周二"])
def test_excluded_dated_source_never_sets_window(phrase):
    message = f"给视频1001生成观众反馈报告，不看{phrase}的弹幕"
    assert parse(message).excluded == ("DANMAKU",)
    request = _range(task(message), message, "1001")
    assert request["sources"] == ["COMMENT"]
    assert request["end"] == END.isoformat()
    assert request["start"] == (END - timedelta(days=7)).isoformat()


@pytest.mark.parametrize("follow", ["昨天", "查询视频1002昨天的弹幕数"])
async def test_query_correction_does_not_retarget_video(demo, follow):
    run, _, _ = demo
    first = await run("查视频1001明天的弹幕数")
    assert first["snapshot"]["status"] == "NEEDS_INPUT" and first["meta"]["videoId"] == "1001"
    row = await run(follow, first, context={"videoId": "1002"})
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["evidence"] and not row["tools"]


async def test_short_day_followup_uses_last_authorized_video(demo):
    run, _, _ = demo
    first = await run("查视频1001昨天的弹幕数")
    day = datetime.fromisoformat(first["evidence"][0]["data"]["date"]).date() - timedelta(days=1)
    row = await run(f"那{day.month}/{day.day}呢？", sessionId=first["snapshot"]["sessionId"])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["evidence"][0]["data"]["date"] == day.isoformat()


@pytest.mark.parametrize("use_context", [False, True])
async def test_latest_report_matches_specified_video_and_frozen_receipt(demo, use_context):
    run, _, _ = demo
    first = await run("给视频1001生成昨天的观众反馈报告，只看评论")
    sid = first["snapshot"]["sessionId"]
    later = await run("给视频1002生成昨天的观众反馈报告，只看弹幕", sessionId=sid)
    assert later["snapshot"]["status"] == "SUCCEEDED"
    row = await run(
        "查看上次报告" if use_context else "查看视频1001上次报告",
        sessionId=sid,
        context={"videoId": "1001"} if use_context else {},
    )
    assert row["snapshot"]["status"] == "SUCCEEDED" and row["tools"] == ["read_report"]
    page = row["evidence"][0]["lookup"]["data"]
    assert page["source_run_id"] == first["snapshot"]["runId"]
    assert page["source_evidence_id"] == first["evidence"][0]["id"]
    assert page["request"] == first["evidence"][0]["feedback"]["request"]
    assert page["historical"] and page["freshness"] == "SOURCE_SNAPSHOT_ONLY"


def test_normalizing_absolute_dates_is_idempotent():
    t = "2026-01-02 15:01至2026-01-03 12:03"
    assert windows.normalize(t, TODAY) == t
    assert query.overview_window(task(t), t) == (datetime(2026, 1, 2, 15, 1), datetime(2026, 1, 3, 12, 3))


@pytest.mark.parametrize(
    "words", ["全部评论", "所有来源", "评论弹幕全部一起带上", "评论和弹幕都看", "全部画面和评论"]
)
def test_all_sources_does_not_request_all_time(words):
    message = f"给视频1001做观众反馈报告，{words}"
    request = _range(task(message), message, "1001")
    assert request["start"] == (END - timedelta(days=7)).isoformat()
    assert request["end"] == END.isoformat()


@pytest.mark.parametrize("words", ["全周期", "全部历史", "不限日期", "不限天数", "不限制时间", "全部时间"])
async def test_unambiguous_all_time_and_per_source_exclusion(words):
    t = task(f"统计视频1001在{words}的弹幕数")
    plan = await freeze(Native(), t, "query")
    assert plan.kind == "overview" and plan.conditions["start"] == windows.ALL.isoformat()
    message = f"给视频1001做昨天的观众反馈报告，不看{words}的弹幕"
    request = _range(task(message), message, "1001")
    assert request["start"] == "2026-01-07T00:00:00"
    assert request["sources"] == ["COMMENT"]


@pytest.mark.parametrize(
    "clip", ["第10.5到20.5秒的画面", "画面10.5到20.5秒", "镜头1分12.5秒到1分20.25秒", "片段01:12到01:20"]
)
def test_labeled_playback_does_not_look_like_a_calendar_range(clip):
    message = f"分析视频1001昨天的评论，结合{clip}"
    request = _range(task(message), message, "1001")
    assert request["start"] == "2026-01-07T00:00:00"
    assert request["end"] == "2026-01-08T00:00:00"


async def test_title_literals_do_not_rebind_date_and_target(demo, monkeypatch):
    run, svc, _ = demo
    seen = []

    async def fake_search(principal, query, **kwargs):
        seen.append(query)
        return {"items": [{"videoId": "1001"}], "hasMore": False}

    monkeypatch.setattr(svc.bridge, "search", fake_search)
    row = await run("查询《1月3号的昨天》前天的弹幕数")
    assert seen == ["1月3号的昨天"]
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["evidence"][0]["data"]["videoId"] == 1001


@pytest.mark.parametrize("scope", ["最近三天", "最近七天"])
async def test_ambiguous_title_keeps_original_collection_window(demo, scope):
    run, _, _ = demo
    pending = await run(f"查询《小鸭》{scope}的弹幕数")
    assert pending["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1002", pending)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    conditions = row["evidence"][0]["analysis"]["query"]
    assert conditions["videoId"] == 1002
    first = datetime.fromisoformat(pending["meta"]["selectionAt"])
    if "七" in scope:
        first = first.replace(hour=0, minute=0, second=0)
    assert datetime.fromisoformat(conditions["end"]) == first
    assert datetime.fromisoformat(conditions["end"]) - datetime.fromisoformat(
        conditions["start"]
    ) == timedelta(days=3 if "三" in scope else 7)


async def test_ambiguous_title_preserves_both_comparison_days(demo):
    run, _, _ = demo
    pending = await run("比较《小鸭》昨天和前天的弹幕数")
    assert pending["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1001", pending)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(row["evidence"]) == 2
    day = datetime.fromisoformat(pending["meta"]["selectionDay"]).date()
    assert [str(day - timedelta(days=i)) for i in (2, 1)] == row["meta"]["comparedDates"]


async def test_ambiguous_title_never_widens_invalid_range(demo):
    run, _, _ = demo
    pending = await run("查询《小鸭》最近三十五天的弹幕数")
    assert pending["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1001", pending)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["evidence"]


async def test_query_reply_can_only_pick_from_title_candidates(demo, monkeypatch):
    run, svc, _ = demo

    async def fake_search(principal, query, **kwargs):
        return {"items": [{"videoId": "1001", "title": "小鸭"}], "hasMore": True}

    monkeypatch.setattr(svc.bridge, "search", fake_search)
    pending = await run("查询《小鸭》昨天的弹幕数")
    assert pending["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1002", pending)
    assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["evidence"]


@pytest.mark.parametrize("initial", ["昨天", "最近三天", "最近七天"])
async def test_candidate_date_correction_overrides_one_time_scope(demo, initial):
    run, _, _ = demo
    pending = await run(f"查询《小鸭》{initial}的弹幕数")
    day = datetime.fromisoformat(pending["meta"]["selectionDay"]).date() - timedelta(days=2)
    row = await run(f"第二条，改查{day.month}/{day.day}", pending)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    data = row["evidence"][0]["data"]
    assert str(data["videoId"]) == pending["meta"]["candidateIds"][1]
    assert data["date"] == str(day)


@pytest.mark.parametrize(
    "period",
    [
        "12/31到1/2",
        "2026-01-01至2026-01-03",
        "2026年1月1日",
        "2026年1月1日到2026年1月2日",
        "2026-01-02 09:00至2026-01-02 11:00",
        "12-30至01-02",
        "前天到昨天",
    ],
)
@pytest.mark.parametrize("limit", ["不看{}的弹幕", "{}的弹幕除外"])
def test_excluding_a_range_cannot_turn_into_exporting_that_range(period, limit):
    text = "分析视频1001的观众反馈，" + limit.format(period)
    scope = parse(text)
    assert scope.excluded == ("DANMAKU",) and scope.sources == ("COMMENT",)
    request = _range(task(text), text, "1001")
    assert request["sources"] == ["COMMENT"]
    assert request["start"] == (END - timedelta(days=7)).isoformat()


@pytest.mark.parametrize("words", ["本周一共", "这周一共", "本周 一共"])
async def test_this_week_total_is_not_monday(words):
    t = task(f"视频1001{words}有多少弹幕")
    plan = await freeze(Native(), t, "query")
    assert plan.kind == "overview"
    assert (plan.conditions["start"], plan.conditions["end"]) == ("2026-01-05T00:00:00", END.isoformat())
