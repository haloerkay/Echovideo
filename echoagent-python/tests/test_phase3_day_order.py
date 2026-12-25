"""Explicit two-day listings preserve the requested order without inverting the delta."""

from datetime import timedelta

import pytest
from test_guided_v8 import propose
from test_native_tools import call, skill
from test_native_tools import env as env
from test_native_v3_dialog import daily, follow
from test_phase2_metrics import admitted_at
from test_phase2_metrics import route as route
from test_phase3_metrics import facts, idle
from test_windows_v5 import task

from echoagent import query
from echoagent.contracts import AgentError
from echoagent.feedback.workflow import collection_window


def actions(mode):
    return {
        "direct": (),
        "native": (skill("video-metrics"), lambda b: [daily(b, 1), daily(b, 0, "second")], "完成"),
        "guided": (propose, propose, propose),
    }[mode]


@pytest.mark.parametrize(
    "prompt,offsets",
    [
        ("把视频1002前天、昨天两天的弹幕数按这个顺序列给我。", (2, 1)),
        ("请依次列出视频1002昨天和前天的弹幕数", (1, 2)),
    ],
)
async def test_ordered_days_across_planners(route, env, monkeypatch, prompt, offsets):
    mode, run, seen = route
    reads = []

    async def count(day):
        reads.append(day)
        return len(reads) * 5

    monkeypatch.setattr(env[1].bridge, "demo_metric", count)
    row = await run(prompt, *actions(mode))
    today = admitted_at(row).date()
    days = [str(today - timedelta(days=n)) for n in offsets]
    facts(row, 1002, days)
    assert sorted(reads) == row["meta"]["comparedDates"] == sorted(days)
    assert len(seen) == len(actions(mode))
    answer = row["snapshot"]["answer"]["text"]
    assert answer.index(days[0]) < answer.index(days[1])
    assert ("增加5 条" if reads == sorted(days) else "减少5 条") in answer
    assert [e["data"]["value"] for e in row["evidence"]] == [(reads.index(d) + 1) * 5 for d in days]


async def test_existing_comparison_keeps_its_chronological_summary(route):
    mode, run, _ = route
    row = await run("对比视频1002昨天和前天的弹幕数。", *actions(mode))
    today = admitted_at(row).date()
    days = [str(today - timedelta(days=n)) for n in (2, 1)]
    facts(row, 1002, days if mode == "direct" else days[::-1])
    answer = row["snapshot"]["answer"]["text"]
    assert answer.index(days[0]) < answer.index(days[1])


async def test_order_survives_target_clarification(route):
    _, run, seen = route
    pending = await run("依次列出昨天和前天的弹幕数")
    idle(pending)
    row = await run("1002", **follow(pending))
    days = [str(admitted_at(pending).date() - timedelta(days=n)) for n in (1, 2)]
    facts(row, 1002, days)
    answer = row["snapshot"]["answer"]["text"]
    assert answer.index(days[0]) < answer.index(days[1])
    assert not seen


async def test_order_survives_provider_clarification(env):
    run, _, _, seen = env
    pending = await run(
        "依次列出视频1002昨天和前天的弹幕数",
        call("ask_clarification", {"question": "请确认视频编号"}),
    )
    assert pending["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1002", **follow(pending))
    days = [str(admitted_at(pending).date() - timedelta(days=n)) for n in (1, 2)]
    facts(row, 1002, days)
    assert len(seen) == 1


async def test_ordered_days_still_require_owner_and_unambiguous_video(route):
    _, run, seen = route
    prompt = "依次列出视频1002昨天和前天的弹幕数"
    idle(await run(prompt, context={"videoId": "1001"}))
    denied = await run(prompt.replace("1002", "2001"))
    assert denied["snapshot"]["errorCode"] == "FORBIDDEN"
    assert not (denied["evidence"] or seen)


@pytest.mark.parametrize(
    "dates",
    [
        "排除昨天和前天",
        "昨天和前天夜间",
        "昨天和前天，最近三天",
        "昨天和今天",
        "昨天和昨天",
        "昨天、前天、2026-01-05",
        "2025-12-08和昨天",
        "2026-01-07和昨天",
    ],
)
def test_incomplete_or_conflicting_dates_do_not_reach_a_default_window(dates):
    scope = query.metric_scope(task(f"按这个顺序列出视频1002{dates}的弹幕数"), demo=True)
    assert scope.problem and not (scope.dates or scope.window)


@pytest.mark.parametrize(
    "prompt",
    [
        "视频1002昨天和前天的弹幕数",
        "不要按这个顺序列出视频1002昨天和前天的弹幕数",
        "请依次列出《昨天和前天》的弹幕数",
        "视频1002昨天和前天的弹幕数，别依次列出",
    ],
)
def test_unqualified_quoted_and_negated_pairs_remain_ambiguous(prompt):
    scope = query.metric_scope(task(prompt), demo=True)
    assert scope.problem and not (scope.dates or scope.window)


async def test_three_days_ago_and_followups(route):
    mode, run, _ = route
    single = {"direct": (), "native": (skill("video-metrics"), daily, "完成"), "guided": (propose,)}
    row = await run("查视频1002大前天的弹幕数", *single[mode])
    today = admitted_at(row).date()
    day = str(today - timedelta(days=3))
    facts(row, 1002, [day])
    sid = row["snapshot"]["sessionId"]
    facts(await run("那前天呢", sessionId=sid), 1002, [str(today - timedelta(days=2))])
    facts(await run("那大前天呢", sessionId=sid), 1002, [day])


async def test_invalid_day_modifiers_stop_before_planning(route):
    _, run, seen = route
    for period in ("大大前天", "大 大前天", "大昨天", "排除大前天", "大前天晚上", "大前天和前天，排除大前天"):
        idle(await run(f"查视频1002{period}的弹幕数"))
    assert not seen


def test_relative_pair_and_feedback_share_the_admission_clock():
    pair = task("依次列出视频1001前天、大前天的弹幕数")
    assert query.metric_scope(pair, demo=True).dates == ("2026-01-06", "2026-01-05")
    question = "分析视频1002大前天的评论"
    assert collection_window(task(question), question) == ("2026-01-05T00:00:00", "2026-01-06T00:00:00")
    assert collection_window(task("大前天8点"), "大前天8点") == ("2026-01-05T08:00:00", "2026-01-05T09:00:00")
    for when in ("大大前天", "大 前天", "大昨天", "排除大前天", "大前天到2026-01-07"):
        with pytest.raises(AgentError):
            collection_window(task(when), when, default_week=True)
