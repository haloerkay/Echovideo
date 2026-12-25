"""Integration exercises with the same offline provider used for native tools."""

import json
from datetime import datetime, timedelta

import pytest
from test_native_tools import call, conditions, facts, skill
from test_native_tools import env as env

from echoagent.business import SHANGHAI
from echoagent.contracts import AgentError


def daily(body, index=0, cid="ok"):
    c = conditions(body)
    return call(
        "query_video_metrics",
        dict(video_id=c["video_id"], date=c["dates"][index], metric="bullet_count"),
        cid,
    )


def follow(row):
    s = row["snapshot"]
    return {"sessionId": s["sessionId"], "replyToRunId": s["runId"]}


async def test_invalid_schema_does_not_dispatch_any_member_and_can_correct(env, monkeypatch):
    run, svc, _, _ = env
    calls = []

    async def count(day):
        calls.append(day)
        return 0

    monkeypatch.setattr(svc.bridge, "demo_metric", count)

    def fix(body):
        assert not calls
        assert "never-echo-me" not in json.dumps(body)
        assert [m["tool_call_id"] for m in body["messages"][-2:]] == ["ok", "bad"]
        receipt = facts(body)
        assert receipt["error_code"] == "INVALID_ARGUMENTS"
        assert receipt["batch_validation"]["handler_executed"] is False
        return [daily(body), daily(body, 1, "later")]

    result = await run(
        "视频1001昨天和前天弹幕数分别是多少",
        skill("video-metrics"),
        lambda b: [daily(b), call("query_video_metrics", {"never-echo-me": "never-echo-me"}, "bad")],
        fix,
        "done",
    )
    assert len(calls) == 2 and "持平" in result["snapshot"]["answer"]["text"]
    assert result["snapshot"]["totalModelCalls"] == 4


async def test_bounded_corrections_and_no_progress(env):
    run, _, _, _ = env
    bad = call("query_video_metrics", {"video_id": False})
    result = await run("视频1001昨天弹幕数", skill("video-metrics"), bad, bad, bad)
    assert result["snapshot"]["errorCode"] == "TOOL_FAILURE_LIMIT"
    repeat = await run("视频1001昨天弹幕数", skill("video-metrics"), skill("video-metrics"))
    assert repeat["snapshot"]["errorCode"] == "NO_PROGRESS"


async def test_read_timeout_feedback_only_for_failed_member(env, monkeypatch):
    run, svc, _, _ = env
    calls = []

    async def metric(day):
        calls.append(day)
        if len(calls) == 2:
            raise AgentError("BUSINESS_TIMEOUT")
        return 7

    monkeypatch.setattr(svc.bridge, "demo_metric", metric)

    def retry(body):
        assert facts(body)["retryable"] and facts(body, -2)["value"] == 7
        return daily(body, 1)

    result = await run(
        "比较视频1001昨天和前天弹幕数",
        skill("video-metrics"),
        lambda b: [daily(b), daily(b, 1, "m")],
        retry,
        "done",
    )
    assert result["snapshot"]["status"] == "SUCCEEDED"
    assert calls[0] != calls[1] == calls[2]


async def test_select_candidate_then_replace_day(env):
    run, svc, _, _ = env
    first = await run("查《小鸭》昨天有多少弹幕")
    assert first["meta"]["candidateIds"] == ["1002", "1001"]
    second = await run("第二条，改查前天", skill("video-metrics"), daily, "done", **follow(first))
    data = second["evidence"][0]["data"]
    assert data["videoId"] == 1001 and data["date"] == str(datetime.now(SHANGHAI).date() - timedelta(days=2))
    bad = await run("查《小鸭》昨天有多少弹幕")
    invalid = await run("第三条", **follow(bad))
    assert invalid["snapshot"]["status"] == "NEEDS_INPUT" and not invalid["evidence"]


async def test_ambiguous_action_and_compare_resume(env):
    run, _, _, _ = env
    first = await run("视频1001")
    assert first["snapshot"]["status"] == "NEEDS_INPUT"
    again = await run("比较这两天的弹幕数", **follow(first))
    assert again["meta"]["pendingCompare"]
    final = await run("昨天和前天", **follow(again))
    assert len(final["evidence"]) == 2 and final["meta"]["videoId"] == "1001"


async def test_explicit_chat_follow_up_only(env):
    run, _, _, seen = env
    first = await run("给我灵感", call("ask_clarification", {"question": "面向什么观众？"}))
    await run("面向新手", "可以先讲一个小问题。", **follow(first))
    assert "面向什么观众" in str(seen[-1])
    await run("继续说说", "先演示一个步骤。", sessionId=first["snapshot"]["sessionId"])
    assert "小问题" in str(seen[-1])
    await run("继续说说", "想聊什么？")
    assert "小问题" not in str(seen[-1])


@pytest.mark.parametrize(
    "fake", ["已为你发送了评论", "点击[报告](/api/agent/fake)", "你的弹幕数是999条", "请发一下验 证 码"]
)
async def test_refuse_ungrounded_delivery(env, fake):
    run, _, _, _ = env
    row = await run("随便说点什么", fake)
    assert row["snapshot"]["errorCode"] == "INVALID_ANSWER"


async def test_no_blind_retry_after_vision_failure(env, monkeypatch):
    run, _, _, seen = env
    calls = []

    async def vision(*a, **kw):
        calls.append(1)
        raise AgentError("VIDEO_MODEL_TIMEOUT")

    monkeypatch.setattr("echoagent.video.analyze", vision)
    row = await run(
        "视频1001概括视频内容", skill("video-content"), call("analyze_video_content", {"video_id": 1001})
    )
    assert row["snapshot"]["errorCode"] == "VIDEO_MODEL_TIMEOUT" and len(calls) == 1 and len(seen) == 2


async def test_missing_target_explicit_id_preserves_day(env):
    run, _, _, _ = env
    pending = await run("昨天弹幕数")
    data = await run("视频1001", **follow(pending))
    assert data["evidence"][0]["data"]["date"] == pending["meta"]["pendingDate"]


async def test_publication_range_is_not_the_metric_date(env):
    run, _, _, _ = env
    pending = await run("查我上周发布的视频昨天的弹幕数")
    assert pending["meta"]["candidateIds"] == ["1002", "1001"]
    result = await run("第一条", skill("video-metrics"), daily, "done", **follow(pending))
    assert result["evidence"][0]["data"]["videoId"] == 1002
    assert result["evidence"][0]["data"]["date"] == str(datetime.now(SHANGHAI).date() - timedelta(days=1))


async def test_publication_three_days_ago_and_yesterdays_metric_are_independent(env, monkeypatch):
    run, svc, _, _ = env
    searches = []

    async def search(principal, *, query, start, end):
        searches.append((start, end))
        return {"items": [{"videoId": "1001"}], "hasMore": False}

    monkeypatch.setattr(svc.bridge, "search", search)
    row = await run("查我大前天发布的视频昨天的弹幕数", skill("video-metrics"), daily, "完成")
    today = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
    assert searches == [(today - timedelta(days=3), today - timedelta(days=2))]
    assert row["evidence"][0]["data"]["date"] == str(today - timedelta(days=1))


async def test_unsupported_publication_day_does_not_fall_back_to_a_suffix(env, monkeypatch):
    run, svc, _, seen = env
    searches = []

    async def search(*args, **kwargs):
        searches.append(kwargs)
        return {"items": [], "hasMore": False}

    monkeypatch.setattr(svc.bridge, "search", search)
    row = await run("查我大大前天发布的视频昨天的弹幕数")
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not searches and not seen and not row["evidence"]
