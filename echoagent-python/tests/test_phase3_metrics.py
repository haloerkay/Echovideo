"""Carry verified calendar constraints, never the old counts, across metric follow-ups."""

from dataclasses import replace
from datetime import date, timedelta

import pytest
from test_checkpoints_v6 import interrupt, settings, settled
from test_guard_planning_v7 import demo as demo
from test_guided_v8 import propose
from test_native_tools import env as env
from test_native_tools import skill
from test_native_v3_dialog import daily
from test_phase2_metrics import admitted_at
from test_phase2_metrics import route as route

from echoagent import query
from echoagent.contracts import Task
from echoagent.service import Service


def idle(row):
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not row["evidence"] and not row["tools"]


def facts(row, video, days):
    snap = row["snapshot"]
    assert snap["status"] == "SUCCEEDED"
    assert row["tools"].count("query_video_metrics") == len(days)
    assert "sourceRunId" not in row["meta"]
    assert [r["id"] for r in row["evidence"]] == snap["answer"]["evidenceIds"]
    assert all(r["runId"] == snap["runId"] for r in row["evidence"])
    assert [(r["data"]["videoId"], r["data"]["date"]) for r in row["evidence"]] == [(video, d) for d in days]
    assert [e["type"] for e in row["events"]].count("DONE") == 1


async def test_previous_day_uses_the_last_receipt_not_the_clock(route):
    mode, run, seen = route
    actions = {"direct": (), "native": (skill("video-metrics"), daily, "完成"), "guided": (propose,)}
    first = await run("查视频1001昨天的弹幕数", *actions[mode])
    today = admitted_at(first).date()
    sid = first["snapshot"]["sessionId"]
    facts(first, 1001, [str(today - timedelta(days=1))])
    for offset, prompt in enumerate(["那前天呢", "再往前一天", "那再往前一天呢？"], 2):
        row = await run(prompt, sessionId=sid)
        facts(row, 1001, [str(today - timedelta(days=offset))])
    assert len(seen) == len(actions[mode])
    recall = await run("上轮弹幕数是多少", sessionId=sid)
    assert recall["evidence"][0]["data"] == row["evidence"][0]["data"] and not recall["tools"]


async def test_switch_reissues_both_days_and_rechecks_ownership(route, env, monkeypatch):
    mode, run, seen = route
    actions = {
        "direct": (),
        "native": (skill("video-metrics"), lambda b: [daily(b), daily(b, 1, "second")], "完成"),
        "guided": (propose, propose, propose),
    }
    first = await run("对比视频1001昨天和前天的弹幕数", *actions[mode])
    sid = first["snapshot"]["sessionId"]
    days = [str(admitted_at(first).date() - timedelta(days=n)) for n in (2, 1)]
    reads = []

    async def count(day):
        reads.append(day)
        return 0 if day == days[0] else 7

    monkeypatch.setattr(env[1].bridge, "demo_metric", count)
    switched = await run("换成视频1002", sessionId=sid)
    facts(switched, 1002, days)
    assert [item["data"]["value"] for item in switched["evidence"]] == [0, 7]
    assert switched["meta"]["comparedDates"] == days
    denied = await run("切到视频2001", sessionId=sid)
    assert denied["snapshot"]["errorCode"] == "FORBIDDEN" and not denied["evidence"]
    idle(await run("再往前一天", sessionId=sid))
    assert reads == days and len(seen) == len(actions[mode])


@pytest.mark.parametrize(
    ("first", "follow", "page"),
    [
        ("查视频1001昨天的弹幕数", "再往前一天", "1002"),
        ("对比视频1001昨天和前天的弹幕数", "再往前一天", None),
        ("对比视频1001昨天和前天的弹幕数", "换成视频1002", "1001"),
        ("对比视频1001昨天和前天的弹幕数", "换成视频1002和1001", None),
        ("查视频1001近三天的弹幕数", "那再往前一天呢？", None),
        ("查视频1001近三天的弹幕数", "换成视频1002", None),
        ("分析视频1001的评论", "往前一天", None),
        ("你能做什么", "换成视频1002", "1002"),
        ("你能做什么", "再往前一天", "1001"),
        ("查视频1001昨天的弹幕数", "不要往前一天", None),
        ("查视频1001昨天的弹幕数", "再往前一天上午", None),
    ],
)
async def test_no_implicit_choice_or_window_fallback(demo, first, follow, page):
    run, _, _ = demo
    start = await run(first)
    assert start["snapshot"]["status"] == "SUCCEEDED"
    ctx = {"context": {"videoId": page}} if page else {}
    idle(await run(follow, sessionId=start["snapshot"]["sessionId"], **ctx))


def followup(principal, row, message):
    snap = row["snapshot"]
    return Task(
        "next",
        snap["sessionId"],
        principal,
        message,
        {},
        admitted_at(row).date(),
        {**row["meta"], **snap, "evidence": row["evidence"]},
    )


async def test_midnight_and_thirty_day_limit(demo):
    run, _, principal = demo
    first = await run("查视频1001昨天的弹幕数")
    t = followup(principal, first, "那再往前一天呢？")
    last = date.fromisoformat(first["meta"]["metricDate"])
    for age in (2, 29, 30, 31):
        scope = query.metric_scope(replace(t, today=last + timedelta(days=age)), demo=True)
        if age < 30:
            assert scope.valid and scope.dates == (str(last - timedelta(days=1)),)
        else:
            assert scope.problem and not scope.dates and not scope.window


@pytest.mark.parametrize("text, video", [("那昨天呢", "1001"), ("改查视频1002昨天", "1002")])
async def test_expired_day_does_not_discard_the_target_when_a_new_day_is_explicit(demo, text, video):
    run, _, p = demo
    first = await run("查视频1001昨天的弹幕数")
    t = followup(p, first, text)
    today = t.today + timedelta(days=30)
    scope = query.metric_scope(replace(t, today=today), demo=True)
    assert scope.valid and not scope.recall and scope.video_id == video
    assert scope.dates == (str(today - timedelta(days=1)),)


@pytest.mark.parametrize(
    "change", ["owner", "read_only", "dates", "duplicate", "receipt", "run", "range", "demo"]
)
async def test_switch_rejects_stale_or_inconsistent_pairs(demo, change):
    run, _, p = demo
    t = followup(p, await run("对比视频1001昨天和前天的弹幕数"), "换成视频1002")
    first, second = t.previous["evidence"]
    if change == "owner":
        second["owner"]["userId"] = "other"
    elif change == "read_only":
        second["owner"]["videoIds"] = []
    elif change == "dates":
        t.previous["comparedDates"].reverse()
    elif change == "duplicate":
        second["data"]["date"] = first["data"]["date"]
    elif change == "receipt":
        second["data"]["videoId"] = 1002
    elif change == "run":
        second["runId"] = "other"
    elif change == "range":
        t = replace(t, today=t.today + timedelta(days=29))
    else:
        second["data"]["demo"] = False
    scope = query.metric_scope(t, demo=True)
    assert scope.problem and not scope.dates and not scope.window


async def test_revoked_source_cannot_seed_switch(demo, monkeypatch):
    run, svc, _ = demo
    first = await run("对比视频1001昨天和前天的弹幕数")

    async def allowed(p, video_id, readable=False):
        return video_id == "1002"

    monkeypatch.setattr(svc.bridge, "allowed", allowed)
    idle(await run("换成视频1002", sessionId=first["snapshot"]["sessionId"]))


@pytest.mark.parametrize(
    ("start", "message", "video", "offsets"),
    [
        ("查视频1001昨天的弹幕数", "再往前一天", 1001, (2,)),
        ("对比视频1001昨天和前天的弹幕数", "切换到视频1002", 1002, (2, 1)),
    ],
)
async def test_recovered_delivery_does_not_query_twice(tmp_path, monkeypatch, start, message, video, offsets):
    config = settings(tmp_path)
    reads = []

    async def count(day):
        reads.append(day)
        return 5

    svc = Service(config)
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        first = await svc.create(p, {"message": start}, None)
        await svc.inflight[first["runId"]]
        day = admitted_at({"snapshot": first}).date()
        days = [str(day - timedelta(days=n)) for n in offsets]
        monkeypatch.setattr(svc.bridge, "demo_metric", count)
        rid = await interrupt(svc, p, {"sessionId": first["sessionId"], "message": message})
        assert reads == days
    finally:
        await svc.close()

    restored = Service(config)
    monkeypatch.setattr(restored.bridge, "demo_metric", count)
    await restored.start()
    try:
        row = await settled(restored, p, rid)
        facts(row, video, days)
        assert reads == days
    finally:
        await restored.close()
