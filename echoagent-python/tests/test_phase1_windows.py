"""A day excluded by the user must never become the day silently queried."""

from datetime import datetime, timedelta

import httpx
import pytest
from test_guard_planning_v7 import demo as demo
from test_provider_v9 import app_for
from test_provider_v9 import run as ask

from echoagent.business import SHANGHAI


@pytest.mark.parametrize(
    "restriction",
    [
        "排除昨天",
        "不要全部历史",
        "昨天除外",
        "不含今天",
        "排除最近三天",
        "不要全部留存",
        "不在昨天",
        "不要 全部 历史",
        "昨天之前",
        "昨天下半天",
    ],
)
async def test_excluded_scope_requires_a_positive_date(demo, restriction):
    run, _, _ = demo
    row = await run(f"查视频1001弹幕，{restriction}")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]


@pytest.mark.parametrize(
    "dates", ["昨天和前天夜间", "昨天和前天深夜", "昨天和前天夜晚", "昨天和前天，排除昨天", "排除昨天和前天"]
)
async def test_comparison_cannot_drop_a_time_limit(demo, dates):
    run, _, _ = demo
    row = await run(f"比较视频1001{dates}的弹幕数")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["tools"] and not row["evidence"]


@pytest.mark.parametrize(
    "message",
    [
        "查视频1001弹幕，排除昨天",
        "查视频1001弹幕，不要全部历史",
        "比较视频1001昨天和前天夜间的弹幕数",
        "比较视频1001排除昨天和前天的弹幕数",
    ],
)
def test_unresolved_filters_are_clarified_before_model_or_data_calls(message):
    def unexpected(_):
        return httpx.Response(400)

    with app_for(unexpected, model_structured=True) as client:
        row, spans = ask(client, message)
    assert row["status"] == "NEEDS_INPUT" and not row["answer"]
    assert row["totalModelCalls"] == 0
    assert not any("tool.name" in span for span in spans)


async def test_clarification_uses_the_corrected_day_not_previous_or_excluded_day(demo):
    run, _, _ = demo
    previous = await run("查视频1001昨天的弹幕数")
    pending = await run("那弹幕排除昨天呢？", sessionId=previous["snapshot"]["sessionId"])
    assert pending["snapshot"]["status"] == "NEEDS_INPUT" and not pending["evidence"]
    result = await run("前天", pending)
    today = datetime.fromisoformat(result["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
    assert result["snapshot"]["status"] == "SUCCEEDED"
    assert result["tools"] == ["query_video_metrics"]
    data = result["evidence"][0]["data"]
    assert data["date"] == str(today - timedelta(days=2)) and data["videoId"] == 1001


async def test_time_restrictions_do_not_turn_into_saved_days_during_video_selection(demo):
    run, _, _ = demo
    pending = await run("比较弹幕数，排除昨天和前天")
    next_turn = await run("1001", pending)
    assert next_turn["snapshot"]["status"] == "NEEDS_INPUT"
    assert not next_turn["tools"] and not next_turn["evidence"]


async def test_complete_period_and_source_exclusion_remain_separate(demo):
    run, _, _ = demo
    row = await run("查视频1001最近三天不含今天的弹幕数")
    now = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI)
    midnight = datetime.combine(now.date(), datetime.min.time())
    scope = row["evidence"][0]["analysis"]["query"]
    assert scope["start"] == (midnight - timedelta(days=3)).isoformat()
    assert scope["end"] == midnight.isoformat()
    row = await run("给视频1001出昨天的反馈报告，不看全部历史的弹幕")
    now = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI)
    midnight = datetime.combine(now.date(), datetime.min.time())
    request = row["evidence"][0]["feedback"]["request"]
    assert request["sources"] == ["COMMENT"]
    assert request["start"] == (midnight - timedelta(days=1)).isoformat()
    assert request["end"] == midnight.isoformat()


@pytest.mark.parametrize("question", ["查我的视频弹幕，排除昨天", "查我的视频昨天的弹幕，排除昨天"])
async def test_catalog_selection_does_not_restore_excluded_day(demo, question):
    run, _, _ = demo
    first = await run(question)
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    assert "1001" in first["snapshot"]["clarification"]
    row = await run("1001", first)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["evidence"] and not row["tools"]


@pytest.mark.parametrize("restriction", ["排除昨天", "不要全部历史", "昨天夜间"])
async def test_catalog_answer_during_a_pending_query_does_not_store_excluded_day(demo, restriction):
    run, _, _ = demo
    first = await run("弹幕数有多少？")
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    candidates = await run(f"查我的视频弹幕，{restriction}", first)
    assert candidates["snapshot"]["status"] == "NEEDS_INPUT"
    assert "1001" in candidates["snapshot"]["clarification"]
    row = await run("1001", candidates)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["evidence"] and not row["tools"]
