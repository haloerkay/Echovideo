"""Metric requests keep their dates and target across planner modes and clarification."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from test_guided_v8 import propose
from test_native_tools import call, conditions, skill
from test_native_tools import env as env
from test_native_v3_dialog import daily, follow
from test_windows_v5 import task

from echoagent import query
from echoagent.business import SHANGHAI


@pytest.fixture(params=["direct", "native", "guided"])
def route(request, env):
    run, svc, p, seen = env
    svc.settings = svc.ledger.settings = replace(
        svc.settings, model_first=request.param != "direct", model_guided=request.param == "guided"
    )
    return request.param, run, seen


@pytest.mark.parametrize("text", ["分别查视频1001昨天的弹幕数", "视频1001的弹幕数分别是多少"])
async def test_incomplete_comparison_never_runs_a_single_query_or_default_overview(route, text):
    _, run, seen = route
    row = await run(text)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not seen and not row["evidence"] and not row["tools"]


def admitted_at(row):
    return (
        datetime.fromisoformat(row["snapshot"]["createdAt"])
        .astimezone(SHANGHAI)
        .replace(microsecond=0, tzinfo=None)
    )


async def test_same_complete_days_and_target_for_every_route(route):
    mode, run, seen = route
    actions = {
        "direct": (),
        "native": (skill("video-metrics"), lambda b: [daily(b), daily(b, 1, "second")], "完成"),
        "guided": (propose, propose, propose),
    }
    row = await run("对比视频1001昨天和前天的弹幕数", *actions[mode])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(seen) == len(actions[mode])
    today = admitted_at(row).date()
    facts = [receipt["data"] for receipt in row["evidence"]]
    assert len(facts) == 2
    assert {(fact["videoId"], fact["date"]) for fact in facts} == {
        (1001, str(today - timedelta(days=n))) for n in (1, 2)
    }


@pytest.mark.parametrize("period", ["", "近七天"])
async def test_default_window_ends_at_admission_but_seven_whole_days_end_at_midnight(route, period):
    mode, run, seen = route
    actions = {
        "direct": (),
        "native": (skill("danmaku-analysis"), lambda b: call("query_danmaku", conditions(b))),
        "guided": (propose, propose),
    }
    row = await run(f"查视频1001{period}的弹幕数", *actions[mode])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(seen) == len(actions[mode])
    end = admitted_at(row)
    if period:
        end = end.replace(hour=0, minute=0, second=0)
    assert row["evidence"][0]["analysis"]["query"] == {
        "videoId": 1001,
        "start": (end - timedelta(days=7)).isoformat(),
        "end": end.isoformat(),
    }


async def test_target_reply_preserves_saved_window_through_catalog_selection(route):
    _, run, seen = route
    pending = await run("最近三天的弹幕数")
    candidates = await run("查我的视频弹幕", **follow(pending))
    assert candidates["snapshot"]["status"] == "NEEDS_INPUT"
    row = await run("1001", **follow(candidates))
    end = admitted_at(pending)
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert row["evidence"][0]["analysis"]["query"] == {
        "videoId": 1001,
        "start": (end - timedelta(days=3)).isoformat(),
        "end": end.isoformat(),
    }
    assert not seen


async def test_replied_date_must_not_lose_pending_comparison_or_target(route):
    _, run, seen = route
    pending = await run("分别查视频1001昨天的弹幕数")
    rejected = await run("前天", **follow(pending))
    assert rejected["snapshot"]["status"] == "NEEDS_INPUT"
    assert not rejected["evidence"] and not rejected["tools"]
    row = await run("昨天和前天", **follow(rejected))
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(row["evidence"]) == 2 and row["meta"]["videoId"] == "1001"
    assert not seen


async def test_verified_recall_keeps_the_day_and_target_without_a_second_read(route):
    mode, run, seen = route
    actions = {
        "direct": (),
        "native": (skill("video-metrics"), daily, "完成"),
        "guided": (propose,),
    }
    first = await run("查视频1001昨天的弹幕数", *actions[mode])
    row = await run("上轮弹幕数是多少", sessionId=first["snapshot"]["sessionId"])
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert len(seen) == len(actions[mode]) and not row["tools"]
    fact = row["evidence"][0]["data"]
    assert fact == first["evidence"][0]["data"]
    assert fact["videoId"] == 1001 and fact["date"] == str(admitted_at(first).date() - timedelta(days=1))


@pytest.mark.parametrize(
    "saved",
    [
        {"pendingRange": ["2026-01-01T12:00:00", "2026-01-09T12:00:00"]},
        {"pendingRange": ["2026-01-01T12:00:00"]},
        {"pendingOverview": "2025-11-12T02:00:00Z"},
        {"pendingOverview": "invalid"},
        {"pendingDates": []},
        {"pendingDate": 1234},
    ],
)
async def test_invalid_saved_bounds_require_a_new_choice_instead_of_defaulting(env, saved):
    _, svc, p, _ = env
    pending = dict(runId="pending", status="NEEDS_INPUT", metricPending=True, **saved)
    row = await query.execute(svc, replace(task("1001"), principal=p, reply_to="pending", previous=pending))
    assert row.clarification and not row.evidence and not row.tools


async def test_legacy_default_window_is_bound_to_original_request_not_clarification_time(env):
    _, svc, p, _ = env
    pending = dict(
        runId="pending", status="NEEDS_INPUT", metricPending=True, pendingOverview="2026-01-07T18:00:00Z"
    )
    row = await query.execute(svc, replace(task("1001"), principal=p, reply_to="pending", previous=pending))
    assert row.evidence[0]["analysis"]["query"] == {
        "videoId": 1001,
        "start": "2026-01-01T02:00:00",
        "end": "2026-01-08T02:00:00",
    }


async def test_target_conflict_must_not_widen_a_day_to_the_default_week(env):
    _, svc, p, _ = env
    first = await query.execute(svc, replace(task("查视频1001和1002昨天的弹幕数"), principal=p))
    assert first.clarification and not first.evidence
    pending = dict(runId="pending", status="NEEDS_INPUT", **first.meta)
    row = await query.execute(svc, replace(task("1001"), principal=p, reply_to="pending", previous=pending))
    assert row.clarification and not row.evidence and not row.tools
